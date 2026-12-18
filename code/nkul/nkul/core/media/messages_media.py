"""
nkul/core/media/messages_media.py — Messages vocaux et vidéo.

Un message vocal est un fichier Ogg/Opus (16 kHz, environ 24 kbit/s : une
minute pèse moins de 200 Ko) ; un message vidéo, un fichier WebM VP9 + Opus
(640×360, 20 images/s). Ils voyagent comme des fichiers — chiffrés de bout en
bout, par fragments — mais sont présentés comme des messages : lecture sur
place, durée affichée.

La voix enregistrée traverse la même réduction de bruit et le même gain
automatique que celle des appels (pas d'annulation d'écho : rien ne joue
pendant l'enregistrement).

Enregistreurs et décodeurs prennent des sources injectables : micro et caméra
réels en usage, sources synthétiques dans les essais.
"""

from __future__ import annotations

import threading
import time
from fractions import Fraction
from pathlib import Path

try:
    import av
    import numpy as np
    HAS_AV = True
except Exception:                          # pragma: no cover
    av = np = None
    HAS_AV = False

from .devices import ECHANTILLONS_TRAME, FREQUENCE, niveau_sonore
try:
    from .traitement import TraitementVoix
except ImportError:                        # numpy absent (Android) : enregistrement par l'hôte
    TraitementVoix = None

DUREE_MAX_VOCAL_S = 180
DUREE_MAX_VIDEO_S = 60
TAILLE_MAX_AUTO = 25 * 1024 * 1024         # accepté d'office d'un correspondant connu


class MessageMediaError(Exception):
    """Enregistrement ou lecture impossible."""


# ============================================================ enregistrement

class EnregistreurVocal:
    """
    Enregistre la voix en Ogg/Opus, au fil de l'eau.

        enregistreur = EnregistreurVocal(chemin)
        enregistreur.demarrer()      # le micro s'ouvre
        …
        duree = enregistreur.arreter()
    """

    def __init__(self, chemin: Path, source=None, on_niveau=None,
                 duree_max_s: float = DUREE_MAX_VOCAL_S, on_brut=None, musique: bool = False,
                 reduire_bruit: bool = False) -> None:
        if not HAS_AV:
            raise MessageMediaError("Enregistrement impossible : pip install av")
        self.chemin = Path(chemin)
        self.chemin.parent.mkdir(parents=True, exist_ok=True)
        # Mode « Musique » (17.17.2) : la chaîne de la voix — réduction de bruit,
        # gain qui suit la parole — prend une note tenue pour du bruit et
        # l'écrase (−20 dB mesurés sur un accord). Pour juger d'un son, d'une
        # musique, d'une ambiance : 48 kHz, aucun traitement, Opus à 96 kbit/s.
        self.musique = bool(musique)
        if source is None:
            from .pipeline import SourceMicro
            source = SourceMicro(frequence=48_000 if self.musique else FREQUENCE)
        self.source = source
        # « echantillonnage » : nom choisi pour ne pas confondre avec la fréquence d'un son d'essai.
        self.frequence = int(getattr(source, "echantillonnage", FREQUENCE) or FREQUENCE)
        self.taille_trame = self.frequence * 20 // 1000
        self.on_niveau = on_niveau
        self.on_brut = on_brut              # son du micro AVANT traitement : jauge et spectre
        self._vers_16k = None
        if self.frequence != FREQUENCE:
            from .peripheriques import Reechantillonneur
            self._vers_16k, self._reste_16k = Reechantillonneur(self.frequence, FREQUENCE), np.zeros(0, np.float32)
        self.duree_max_s = duree_max_s
        # Voix : amplification seule par défaut ; la réduction de bruit (lieu
        # bruyant) se demande — elle peut rendre la voix métallique (17.17.3).
        self.traitement = None if self.musique else TraitementVoix(
            echo=False, bruit=bool(reduire_bruit), gain=True, micro=getattr(source, "peripherique", None))
        self._verrou = threading.Lock()
        self._conteneur = av.open(str(self.chemin), "w", format="ogg")
        self._flux = self._conteneur.add_stream("libopus", rate=self.frequence)
        self._flux.layout = "mono"
        self._flux.bit_rate = 96_000 if self.musique else 24_000
        if self.musique:
            self._flux.codec_context.options = {"application": "audio"}
        self._echantillons = 0
        self.actif = False
        self.limite_atteinte = False

    @property
    def duree_s(self) -> float:
        return self._echantillons / self.frequence

    def demarrer(self) -> None:
        self.actif = True
        self.source.demarrer(self._sur_trame)

    def _brut(self, pcm: bytes) -> None:
        """Jauge et spectre de l'interface : toujours en trames de 20 ms à 16 kHz."""
        if self._vers_16k is None:
            self.on_brut(pcm)
            return
        signal = self._vers_16k.convertir(np.frombuffer(pcm, "<i2").astype(np.float32))
        self._reste_16k = np.concatenate([self._reste_16k, signal])
        while self._reste_16k.size >= ECHANTILLONS_TRAME:
            trame, self._reste_16k = self._reste_16k[:ECHANTILLONS_TRAME], self._reste_16k[ECHANTILLONS_TRAME:]
            self.on_brut(np.clip(np.round(trame), -32768, 32767).astype("<i2").tobytes())

    def _sur_trame(self, pcm: bytes) -> None:
        """Fil du micro."""
        if not self.actif or len(pcm) != self.taille_trame * 2:
            return
        if self.on_brut:
            try:
                self._brut(pcm)
            except Exception:
                pass
        if self.traitement is not None:
            try:
                pcm = self.traitement.capter(pcm)
            except Exception:
                pass
        if self.on_niveau:
            self.on_niveau(niveau_sonore(pcm))
        with self._verrou:
            if not self.actif:
                return
            trame = av.AudioFrame.from_ndarray(
                np.frombuffer(pcm, dtype="<i2").reshape(1, -1), format="s16", layout="mono")
            trame.sample_rate = self.frequence
            trame.pts = self._echantillons
            self._echantillons += self.taille_trame
            for paquet in self._flux.encode(trame):
                self._conteneur.mux(paquet)
            if self.duree_s >= self.duree_max_s:
                self.limite_atteinte = True
                self.actif = False

    def arreter(self) -> float:
        """Ferme le micro et le fichier ; retourne la durée enregistrée."""
        self.actif = False
        if self.traitement is not None:
            self.traitement.retenir()
        try:
            self.source.arreter()
        except Exception:
            pass
        with self._verrou:
            if self._conteneur is not None:
                for paquet in self._flux.encode(None):
                    self._conteneur.mux(paquet)
                self._conteneur.close()
                self._conteneur = None
        return self.duree_s

    def annuler(self) -> None:
        self.arreter()
        from ..kernel.donnees import effacer_fichier
        effacer_fichier(self.chemin)


class EnregistreurVideo:
    """Caméra + micro → WebM (VP9 + Opus), 640×360 à 20 images/s."""

    LARGEUR, HAUTEUR, CADENCE = 640, 360, 20

    def __init__(self, chemin: Path, camera=None, micro=None, on_apercu=None,
                 duree_max_s: float = DUREE_MAX_VIDEO_S, on_brut=None) -> None:
        if not HAS_AV:
            raise MessageMediaError("Enregistrement impossible : pip install av")
        import cv2
        self._cv2 = cv2
        self.chemin = Path(chemin)
        self.chemin.parent.mkdir(parents=True, exist_ok=True)
        if camera is None:
            from .pipeline import SourceCamera
            camera = SourceCamera(largeur=1280)
        if micro is None:
            from .pipeline import SourceMicro
            micro = SourceMicro()
        self.camera, self.micro = camera, micro
        self.on_apercu = on_apercu
        self.on_brut = on_brut
        self.duree_max_s = duree_max_s
        self.traitement = TraitementVoix(echo=False, bruit=False, gain=True,
                                         micro=getattr(micro, "peripherique", None))
        self._verrou = threading.Lock()
        self._conteneur = av.open(str(self.chemin), "w", format="webm")
        self._video = self._conteneur.add_stream("libvpx-vp9", rate=self.CADENCE)
        self._video.width, self._video.height = self.LARGEUR, self.HAUTEUR
        self._video.pix_fmt = "yuv420p"
        self._video.bit_rate = 700_000
        self._video.options = {"deadline": "realtime", "cpu-used": "8", "row-mt": "1",
                               "lag-in-frames": "0"}
        self._audio = self._conteneur.add_stream("libopus", rate=48_000)
        self._audio.layout = "mono"
        self._audio.bit_rate = 32_000
        self._reechantillonneur = av.AudioResampler(format="s16", layout="mono", rate=48_000)
        self._images = 0
        self._echantillons = 0
        self._debut = 0.0
        self._fil = None
        self.actif = False
        self.limite_atteinte = False

    @property
    def duree_s(self) -> float:
        return self._images / self.CADENCE

    def demarrer(self) -> None:
        self.camera.ouvrir()
        self.actif = True
        self._debut = time.monotonic()
        self.micro.demarrer(self._sur_son)
        self._fil = threading.Thread(target=self._boucle, name="nkul-video-message", daemon=True)
        self._fil.start()

    def _sur_son(self, pcm: bytes) -> None:
        if not self.actif or len(pcm) != ECHANTILLONS_TRAME * 2:
            return
        if self.on_brut:
            self.on_brut(pcm)
        try:
            pcm = self.traitement.capter(pcm)
        except Exception:
            pass
        trame = av.AudioFrame.from_ndarray(
            np.frombuffer(pcm, dtype="<i2").reshape(1, -1), format="s16", layout="mono")
        trame.sample_rate = FREQUENCE
        trame.pts = None
        with self._verrou:
            if not self.actif or self._conteneur is None:
                return
            for converti in self._reechantillonneur.resample(trame):
                converti.pts = self._echantillons
                self._echantillons += converti.samples
                for paquet in self._audio.encode(converti):
                    self._conteneur.mux(paquet)

    def _boucle(self) -> None:
        cv2 = self._cv2
        intervalle = 1.0 / self.CADENCE
        while self.actif:
            from .pipeline import image_bgr
            image = image_bgr(self.camera.lire())
            if image is None:
                time.sleep(0.02)
                continue
            # Le temps réel fait foi : une caméra lente ne ralentit pas le film.
            attendues = int((time.monotonic() - self._debut) * self.CADENCE) + 1
            image = cv2.resize(image, (self.LARGEUR, self.HAUTEUR), interpolation=cv2.INTER_AREA)
            with self._verrou:
                if not self.actif or self._conteneur is None:
                    return
                while self._images < attendues:
                    trame = av.VideoFrame.from_ndarray(image, format="bgr24")
                    trame.pts = self._images
                    trame.time_base = Fraction(1, self.CADENCE)
                    self._images += 1
                    for paquet in self._video.encode(trame):
                        self._conteneur.mux(paquet)
            if self.on_apercu:
                self.on_apercu(image)
            if self.duree_s >= self.duree_max_s:
                self.limite_atteinte = True
                self.actif = False
                return
            time.sleep(max(0.0, intervalle * 0.5))

    def arreter(self) -> float:
        self.actif = False
        self.traitement.retenir()
        try:
            self.micro.arreter()
        except Exception:
            pass
        if self._fil is not None:
            self._fil.join(timeout=2.0)
        try:
            self.camera.fermer()
        except Exception:
            pass
        with self._verrou:
            if self._conteneur is not None:
                for flux in (self._video, self._audio):
                    for paquet in flux.encode(None):
                        self._conteneur.mux(paquet)
                self._conteneur.close()
                self._conteneur = None
        return self.duree_s

    def annuler(self) -> None:
        self.arreter()
        from ..kernel.donnees import effacer_fichier
        effacer_fichier(self.chemin)


# ================================================================== lecture

def decoder_son(chemin: Path, frequence: int = FREQUENCE):
    """Tout le son d'un fichier, en PCM 16 bits mono (numpy int16)."""
    if not HAS_AV:
        raise MessageMediaError("Lecture impossible : pip install av")
    try:
        conteneur = av.open(str(chemin))
    except Exception as exc:
        raise MessageMediaError(f"Fichier illisible : {exc}") from exc
    morceaux = []
    with conteneur:
        if not conteneur.streams.audio:
            return np.zeros(0, np.int16)
        reechantillonneur = av.AudioResampler(format="s16", layout="mono", rate=frequence)
        for trame in conteneur.decode(audio=0):
            for convertie in reechantillonneur.resample(trame):
                morceaux.append(convertie.to_ndarray().reshape(-1))
        for convertie in reechantillonneur.resample(None):
            morceaux.append(convertie.to_ndarray().reshape(-1))
    return np.concatenate(morceaux).astype(np.int16) if morceaux else np.zeros(0, np.int16)


def duree(chemin: Path) -> float:
    if not HAS_AV:
        return 0.0
    try:
        with av.open(str(chemin)) as conteneur:
            if conteneur.duration:
                return conteneur.duration / 1_000_000
            flux = conteneur.streams[0]
            return float(flux.duration * flux.time_base) if flux.duration else 0.0
    except Exception:
        return 0.0


def vignette(chemin: Path, largeur: int = 320) -> bytes | None:
    """Première image d'une vidéo, en JPEG — pour l'aperçu du message."""
    if not HAS_AV:
        return None
    try:
        import cv2
        with av.open(str(chemin)) as conteneur:
            for trame in conteneur.decode(video=0):
                image = trame.to_ndarray(format="bgr24")
                quarts = round((getattr(trame, "rotation", 0) or 0) / 90) % 4
                if quarts:                       # vidéo de téléphone, filmée couchée
                    image = np.ascontiguousarray(np.rot90(image, quarts))
                hauteur = max(2, image.shape[0] * largeur // image.shape[1])
                image = cv2.resize(image, (largeur, hauteur), interpolation=cv2.INTER_AREA)
                ok, tampon = cv2.imencode(".jpg", image, [int(cv2.IMWRITE_JPEG_QUALITY), 75])
                return tampon.tobytes() if ok else None
    except Exception:
        return None
    return None


def images_video(chemin: Path):
    """Itère (horodatage en s, image BGR) sur une vidéo."""
    with av.open(str(chemin)) as conteneur:
        flux = conteneur.streams.video[0]
        for trame in conteneur.decode(flux):
            moment = float(trame.pts * flux.time_base) if trame.pts is not None else 0.0
            yield moment, trame.to_ndarray(format="bgr24")


def format_duree(secondes: float) -> str:
    secondes = int(round(secondes))
    return f"{secondes // 60}:{secondes % 60:02d}"
