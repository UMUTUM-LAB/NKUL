"""
nkul/core/media/pipeline.py — Chaîne média d'un appel.

C'est le maillon qui manquait. La session d'appel savait chiffrer, transporter,
mesurer le réseau et réguler le débit ; mais rien n'ouvrait le microphone, ne
nourrissait le haut-parleur, ni ne capturait la caméra. Un appel « actif »
circulait à vide — d'où, à la fin, « zéro paquet émis ».

Deux chaînes, indépendantes :

    Audio : micro → détection de silence → encodage → session.send_frame
            session → décodage → réserve → haut-parleur (avec dissimulation)

    Vidéo : caméra → mise à l'échelle → JPEG → fragments → session.send_frame
            fragments → réassemblage → image complète → interface

Contrainte de conception : les rappels du micro et du haut-parleur, comme la
boucle de capture vidéo, s'exécutent dans des FILS distincts de la boucle
asyncio. Tout ce qui touche au réseau y est donc renvoyé par
`loop.call_soon_threadsafe` : appeler le transport UDP depuis un autre fil
échouerait sans bruit.

Les sources sont injectables : le matériel réel en production, des sources
synthétiques pour éprouver toute la chaîne sans microphone ni caméra.
"""

from __future__ import annotations

import collections
import struct
import sys
import threading
import time

from .devices import (
    AudioCodec, ECHANTILLONS_TRAME, FREQUENCE, HAS_AUDIO, HAS_OPUS,
    LARGEUR_ECHANTILLON, OCTETS_TRAME_MIC, est_silence, niveau_sonore,
)

try:
    import cv2
    HAS_CAMERA_LIB = True
except Exception:                          # pragma: no cover - dépendance facultative
    cv2 = None
    HAS_CAMERA_LIB = False

# ------------------------------------------------------------------ codecs

CODEC_PCM = 0
CODEC_OPUS = 1


def codecs_locaux() -> list[str]:
    """
    Codecs audio que ce nœud sait RÉELLEMENT décoder — annoncés au correspondant.

    Sous Windows, `opuslib` s'importe même lorsque la bibliothèque Opus native
    manque : seul la création du décodeur échoue. Annoncer Opus sur la foi de
    l'import ferait envoyer au nœud une voix qu'il ne sait pas décoder — un
    appel muet. On éprouve donc le décodeur lui-même.
    """
    return ["pcm", "opus"] if AudioCodec().decodeur is not None else ["pcm"]


# ================================================================ audio

class SourceMicro:
    """Microphone réel, via sounddevice (PortAudio)."""

    def __init__(self) -> None:
        self._flux = None

    def demarrer(self, rappel) -> None:        # pragma: no cover - matériel
        import sounddevice

        def _cb(donnees, _trames, _temps, _etat):
            rappel(bytes(donnees))

        self._flux = sounddevice.RawInputStream(
            samplerate=FREQUENCE, channels=1, dtype="int16",
            blocksize=ECHANTILLONS_TRAME, callback=_cb)
        self._flux.start()

    def arreter(self) -> None:                 # pragma: no cover - matériel
        if self._flux is not None:
            try:
                self._flux.stop()
                self._flux.close()
            except Exception:
                pass
            self._flux = None


class SortieHautParleur:
    """Haut-parleur réel : un rappel réclame 20 ms de son à chaque cycle."""

    def __init__(self) -> None:
        self._flux = None

    def demarrer(self, fournir) -> None:       # pragma: no cover - matériel
        import sounddevice

        def _cb(sortie, _trames, _temps, _etat):
            sortie[:] = fournir(len(sortie))

        self._flux = sounddevice.RawOutputStream(
            samplerate=FREQUENCE, channels=1, dtype="int16",
            blocksize=ECHANTILLONS_TRAME, callback=_cb)
        self._flux.start()

    def arreter(self) -> None:                 # pragma: no cover - matériel
        if self._flux is not None:
            try:
                self._flux.stop()
                self._flux.close()
            except Exception:
                pass
            self._flux = None


class AudioPipeline:
    """Micro → réseau → haut-parleur, pour une session d'appel."""

    RESERVE_TRAMES = 15                        # 300 ms au plus en attente de lecture
    SILENCE_TOUTES_LES = 10                    # une trame de confort par 200 ms de silence

    def __init__(self, session, loop, opus_distant: bool,
                 source=None, sortie=None, on_niveau=None) -> None:
        self.session = session
        self.loop = loop
        self.codec = AudioCodec()
        # N'employer Opus que si le correspondant sait le décoder : sinon il
        # prendrait des octets compressés pour du son brut — un bruit strident.
        self.opus_sortant = bool(self.codec.opus is not None and opus_distant)
        self.source = source if source is not None else (SourceMicro() if HAS_AUDIO else None)
        self.sortie = sortie if sortie is not None else (SortieHautParleur() if HAS_AUDIO else None)
        self.on_niveau = on_niveau
        self.muet = False

        self._reserve: collections.deque[bytes] = collections.deque(
            maxlen=self.RESERVE_TRAMES)
        self._verrou = threading.Lock()
        self._precedente: bytes | None = None
        self._dissimulees = 0
        self._silences = 0
        self.stats = {"trames_micro": 0, "trames_envoyees": 0, "trames_jouees": 0,
                      "trames_recues": 0, "codec_incompatible": 0}
        self.micro_ok = False
        self.haut_parleur_ok = False
        self.erreurs: list[str] = []

    # ---------------------------------------------------------- démarrage

    def demarrer(self) -> dict:
        """Ouvre micro et haut-parleur ; chaque échec est rapporté, non levé."""
        if self.source is None:
            self.erreurs.append("Micro indisponible : installez « sounddevice ».")
        else:
            try:
                self.source.demarrer(self._sur_trame_micro)
                self.micro_ok = True
            except Exception as erreur:
                self.erreurs.append(f"Micro inaccessible : {erreur}")
        if self.sortie is None:
            self.erreurs.append("Haut-parleur indisponible : installez « sounddevice ».")
        else:
            try:
                self.sortie.demarrer(self._fournir_son)
                self.haut_parleur_ok = True
            except Exception as erreur:
                self.erreurs.append(f"Haut-parleur inaccessible : {erreur}")
        return self.etat()

    def arreter(self) -> None:
        for organe in (self.source, self.sortie):
            if organe is not None:
                try:
                    organe.arreter()
                except Exception:
                    pass

    def etat(self) -> dict:
        return {"micro": self.micro_ok, "haut_parleur": self.haut_parleur_ok,
                "codec": "opus" if self.opus_sortant else "pcm",
                "erreurs": list(self.erreurs), **self.stats}

    # ------------------------------------------------------------- émission

    def _sur_trame_micro(self, pcm: bytes) -> None:
        """Appelé DANS LE FIL AUDIO : aucun appel réseau direct ici."""
        self.stats["trames_micro"] += 1
        if len(pcm) != OCTETS_TRAME_MIC:
            return
        if self.on_niveau:
            self.loop.call_soon_threadsafe(self.on_niveau, niveau_sonore(pcm))
        if self.muet or est_silence(pcm):
            self._silences += 1
            if self._silences % self.SILENCE_TOUTES_LES == 1:
                self.loop.call_soon_threadsafe(self.session.send_silence)
            return
        self._silences = 0
        if self.opus_sortant:
            charge = bytes([CODEC_OPUS]) + self.codec.encoder(pcm)
        else:
            charge = bytes([CODEC_PCM]) + pcm
        self.loop.call_soon_threadsafe(self._envoyer, charge)

    def _envoyer(self, charge: bytes) -> None:
        if self.session.send_frame(charge):
            self.stats["trames_envoyees"] += 1

    # ------------------------------------------------------------ réception

    def recevoir(self, paquet) -> None:
        """Trame audio sortie du tampon de gigue (fil de la boucle asyncio)."""
        charge = paquet.payload
        if not charge:
            return
        codec, corps = charge[0], charge[1:]
        if codec == CODEC_PCM:
            pcm = corps
        elif codec == CODEC_OPUS and self.codec.decodeur is not None:
            pcm = self.codec.decoder(corps)
        else:
            self.stats["codec_incompatible"] += 1
            return
        if len(pcm) != OCTETS_TRAME_MIC:
            return
        self.stats["trames_recues"] += 1
        with self._verrou:
            self._reserve.append(pcm)

    def _fournir_son(self, nombre_octets: int) -> bytes:
        """Appelé DANS LE FIL AUDIO par le haut-parleur, toutes les 20 ms."""
        with self._verrou:
            pcm = self._reserve.popleft() if self._reserve else None
        if pcm is not None:
            self._precedente, self._dissimulees = pcm, 0
            self.stats["trames_jouees"] += 1
        elif self._precedente is not None and self._dissimulees < 3:
            # Trame manquante : répéter la précédente en l'atténuant vaut mieux
            # qu'un blanc brutal ; au-delà de 60 ms, le silence.
            pcm = AudioCodec.dissimuler(self._precedente)
            self._precedente, self._dissimulees = pcm, self._dissimulees + 1
        else:
            pcm = AudioCodec.silence()
        if len(pcm) < nombre_octets:
            pcm = pcm + b"\x00" * (nombre_octets - len(pcm))
        return pcm[:nombre_octets]


# ================================================================ vidéo

ENTETE_FRAGMENT = struct.Struct(">HBB")       # image, rang, nombre de fragments
TAILLE_FRAGMENT = 1100                         # sous la MTU courante, marge chiffrement


def fragmenter(numero: int, image: bytes) -> list[bytes]:
    """Découpe une image JPEG en fragments qui tiennent dans un datagramme."""
    morceaux = [image[i:i + TAILLE_FRAGMENT]
                for i in range(0, len(image), TAILLE_FRAGMENT)] or [b""]
    if len(morceaux) > 255:
        raise ValueError("Image trop lourde pour être fragmentée.")
    total = len(morceaux)
    return [ENTETE_FRAGMENT.pack(numero & 0xFFFF, rang, total) + morceau
            for rang, morceau in enumerate(morceaux)]


class Reassembleur:
    """
    Reconstitue les images à partir de leurs fragments.

    Une image dont un fragment manque est abandonnée : la suivante arrive dans
    moins de cent millisecondes, et l'attendre retarderait tout le flux.
    """

    def __init__(self, delai_s: float = 1.0) -> None:
        self._en_cours: dict[int, dict] = {}
        self._derniere = -1
        self.delai_s = delai_s
        self.stats = {"images": 0, "abandonnees": 0}

    def ajouter(self, fragment: bytes) -> bytes | None:
        if len(fragment) < ENTETE_FRAGMENT.size:
            return None
        numero, rang, total = ENTETE_FRAGMENT.unpack_from(fragment)
        if total == 0 or rang >= total:
            return None
        maintenant = time.monotonic()
        image = self._en_cours.setdefault(
            numero, {"total": total, "parts": {}, "debut": maintenant})
        image["parts"][rang] = fragment[ENTETE_FRAGMENT.size:]
        self._purger(maintenant)
        if len(image["parts"]) < image["total"]:
            return None
        del self._en_cours[numero]
        self._derniere = numero
        self.stats["images"] += 1
        return b"".join(image["parts"][i] for i in range(image["total"]))

    def _purger(self, maintenant: float) -> None:
        for numero in [n for n, im in self._en_cours.items()
                       if maintenant - im["debut"] > self.delai_s]:
            del self._en_cours[numero]
            self.stats["abandonnees"] += 1


class SourceCamera:
    """Caméra réelle, via OpenCV."""

    def __init__(self, index: int = 0) -> None:
        self.index = index
        self._capture = None

    def ouvrir(self) -> None:                  # pragma: no cover - matériel
        if cv2 is None:
            raise RuntimeError("OpenCV absent : pip install opencv-python-headless")
        # Sous Windows, DirectShow ouvre la caméra en une fraction de seconde,
        # là où le pilote par défaut peut mettre plusieurs secondes.
        pilote = cv2.CAP_DSHOW if sys.platform.startswith("win") else cv2.CAP_ANY
        self._capture = cv2.VideoCapture(self.index, pilote)
        if not self._capture.isOpened():
            self._capture = cv2.VideoCapture(self.index)
        if not self._capture.isOpened():
            raise RuntimeError("Aucune caméra ne répond (index 0).")
        self._capture.set(cv2.CAP_PROP_FRAME_WIDTH, 640)
        self._capture.set(cv2.CAP_PROP_FRAME_HEIGHT, 480)

    def lire(self):                            # pragma: no cover - matériel
        ok, image = self._capture.read()
        return image if ok else None

    def fermer(self) -> None:                  # pragma: no cover - matériel
        if self._capture is not None:
            try:
                self._capture.release()
            except Exception:
                pass
            self._capture = None


def encoder_jpeg(image, largeur: int, qualite: int = 60) -> bytes | None:
    """Met une image à l'échelle et l'encode en JPEG."""
    if cv2 is None or image is None:
        return None
    hauteur_src, largeur_src = image.shape[:2]
    if largeur and largeur_src > largeur:
        hauteur = max(2, int(hauteur_src * largeur / largeur_src))
        image = cv2.resize(image, (largeur, hauteur), interpolation=cv2.INTER_AREA)
    ok, tampon = cv2.imencode(".jpg", image, [int(cv2.IMWRITE_JPEG_QUALITY), qualite])
    return tampon.tobytes() if ok else None


class VideoPipeline:
    """Caméra → réseau → affichage, pour une session d'appel vidéo."""

    def __init__(self, session, loop, source=None, on_local=None,
                 on_distant=None) -> None:
        self.session = session
        self.loop = loop
        self.source = source if source is not None else SourceCamera()
        self.on_local = on_local
        self.on_distant = on_distant
        self.reassembleur = Reassembleur()
        self.coupee = False
        self._fil: threading.Thread | None = None
        self._arret = threading.Event()
        self._numero = 0
        self.camera_ok = False
        self.erreurs: list[str] = []
        self.stats = {"images_capturees": 0, "images_envoyees": 0,
                      "images_recues": 0}

    def demarrer(self) -> dict:
        if cv2 is None:
            self.erreurs.append(
                "Vidéo indisponible : pip install opencv-python-headless")
            return self.etat()
        try:
            self.source.ouvrir()
        except Exception as erreur:
            self.erreurs.append(f"Caméra inaccessible : {erreur}")
            return self.etat()
        self.camera_ok = True
        self._fil = threading.Thread(target=self._boucle, name="nkul-camera",
                                     daemon=True)
        self._fil.start()
        return self.etat()

    def arreter(self) -> None:
        self._arret.set()
        if self._fil is not None:
            self._fil.join(timeout=2.0)
        try:
            self.source.fermer()
        except Exception:
            pass

    def etat(self) -> dict:
        return {"camera": self.camera_ok, "erreurs": list(self.erreurs),
                **self.stats, **self.reassembleur.stats}

    def _boucle(self) -> None:
        """Fil de capture : lit, met à l'échelle, encode, confie à la boucle."""
        dernier_apercu = 0.0
        while not self._arret.is_set():
            palier = self.session.debit.palier(video_demandee=True)
            if palier.video_bps == 0 or self.coupee:
                # Palier « audio seul » : la voix est prioritaire, l'image attend.
                self._arret.wait(0.2)
                continue
            debut = time.monotonic()
            image = self.source.lire()
            if image is None:
                self._arret.wait(0.05)
                continue
            self.stats["images_capturees"] += 1
            jpeg = encoder_jpeg(image, palier.largeur or 426)
            if jpeg:
                fragments = fragmenter(self._numero, jpeg)
                self._numero += 1
                self.loop.call_soon_threadsafe(self._envoyer, fragments)
                if self.on_local and debut - dernier_apercu > 0.1:
                    dernier_apercu = debut
                    self.loop.call_soon_threadsafe(self.on_local, jpeg)
            cadence = max(5, palier.images_s or 12)
            self._arret.wait(max(0.0, 1.0 / cadence - (time.monotonic() - debut)))

    def _envoyer(self, fragments: list[bytes]) -> None:
        envoyes = sum(1 for f in fragments if self.session.send_frame(f, video=True))
        if envoyes == len(fragments):
            self.stats["images_envoyees"] += 1

    def recevoir(self, paquet) -> None:
        """Fragment reçu (fil de la boucle asyncio)."""
        image = self.reassembleur.ajouter(paquet.payload)
        if image is not None:
            self.stats["images_recues"] += 1
            if self.on_distant:
                self.on_distant(image)
