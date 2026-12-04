"""
nkul/core/media/devices.py — Capture, encodage et restitution.

Cette couche est la seule du projet que je n'ai pas pu éprouver : la machine de
développement n'a ni microphone, ni haut-parleur, ni caméra. Elle est donc
écrite pour se déclarer indisponible plutôt que pour échouer en cours d'appel,
et l'interface interroge `capacites()` avant de proposer quoi que ce soit.

Le choix des dépendances suit un principe constant dans ce projet : rien
d'obligatoire. Sans `sounddevice`, l'appel reste possible entre deux nœuds qui
s'échangent des trames produites autrement ; sans `opuslib`, les trames partent
en MIC linéaire — trois fois plus lourdes, mais parfaitement intelligibles sur
un réseau local.

Le transport et la régulation, eux, sont éprouvés indépendamment : c'est là que
se joue la qualité perçue d'un appel, bien plus que dans le codec.
"""

from __future__ import annotations

try:
    import audioop                     # retiré de Python 3.13 : repli numpy plus bas
except Exception:                      # pragma: no cover - selon la version de Python
    audioop = None
import struct
from dataclasses import dataclass

# Paramètres de la voix. Seize kilohertz en monophonie est le compromis retenu
# par la téléphonie large bande : la voix y est nettement plus intelligible
# qu'en huit kilohertz, pour un débit encore modeste.
FREQUENCE = 16_000
CANAUX = 1
LARGEUR_ECHANTILLON = 2          # 16 bits signés
TRAME_MS = 20
ECHANTILLONS_TRAME = FREQUENCE * TRAME_MS // 1000
OCTETS_TRAME_MIC = ECHANTILLONS_TRAME * LARGEUR_ECHANTILLON

try:
    import sounddevice
    HAS_AUDIO = True
except Exception:                # pragma: no cover - dépend du matériel
    sounddevice = None
    HAS_AUDIO = False

try:
    import opuslib
    HAS_OPUS = True
except Exception:                # pragma: no cover - dépendance facultative
    opuslib = None
    HAS_OPUS = False

try:
    import av                    # noqa: F401
    HAS_VIDEO = True
except Exception:                # pragma: no cover - dépendance facultative
    HAS_VIDEO = False


@dataclass
class Capacites:
    """Ce que la machine sait faire, et ce qui lui manque."""

    audio: bool
    opus: bool
    video: bool
    entrees: int = 0
    sorties: int = 0

    @property
    def appel_audio(self) -> bool:
        return self.audio and self.entrees > 0 and self.sorties > 0

    @property
    def appel_video(self) -> bool:
        return self.appel_audio and self.video

    def manques(self) -> list[str]:
        """Ce qu'il faut installer, formulé comme une marche à suivre."""
        besoins = []
        if not self.audio:
            besoins.append("Capture et restitution du son : pip install sounddevice")
        elif not self.entrees:
            besoins.append("Aucun microphone détecté sur cette machine.")
        elif not self.sorties:
            besoins.append("Aucune sortie audio détectée sur cette machine.")
        if not self.opus:
            besoins.append(
                "Compression de la voix et vidéo moderne : pip install av — sans "
                "elle, la voix part non compressée (dix fois plus lourde) et "
                "l'image en JPEG.")
        return besoins


def capacites() -> Capacites:
    """
    Inventaire du matériel et des bibliothèques disponibles.

    L'interface s'en sert pour proposer ou griser l'appel, et pour dire ce qui
    manque — plutôt que de laisser un bouton échouer au moment du clic.
    """
    entrees = sorties = 0
    if HAS_AUDIO:
        try:                     # pragma: no cover - dépend du matériel
            for appareil in sounddevice.query_devices():
                entrees += 1 if appareil.get("max_input_channels", 0) > 0 else 0
                sorties += 1 if appareil.get("max_output_channels", 0) > 0 else 0
        except Exception:
            pass
    try:
        from .codecs import inventaire
        opus = HAS_OPUS or bool(inventaire().get("opus"))
    except Exception:
        opus = HAS_OPUS
    try:
        import cv2  # noqa: F401
        video = True                       # caméra par OpenCV ; codecs par PyAV ou JPEG
    except Exception:
        video = False
    return Capacites(audio=HAS_AUDIO, opus=opus, video=video,
                     entrees=entrees, sorties=sorties)


# ------------------------------------------------------------------- encodage

class AudioCodec:
    """
    Encodage de la voix, avec repli sur du MIC linéaire.

    Opus lorsqu'il est disponible ; sinon les échantillons partent tels quels.
    Le repli n'est pas un pis-aller inutile : sur un réseau local, deux cent
    cinquante-six kilobits par seconde ne posent aucune difficulté, et une voix
    non compressée vaut mieux qu'un appel impossible.
    """

    def __init__(self, bitrate: int = 24_000) -> None:
        self.bitrate = bitrate
        self.opus = None
        self.decodeur = None
        if HAS_OPUS:             # pragma: no cover - dépendance facultative
            try:
                self.opus = opuslib.Encoder(FREQUENCE, CANAUX, opuslib.APPLICATION_VOIP)
                self.opus.bitrate = bitrate
                self.decodeur = opuslib.Decoder(FREQUENCE, CANAUX)
            except Exception:
                self.opus = self.decodeur = None

    @property
    def nom(self) -> str:
        return "opus" if self.opus is not None else "mic-linéaire"

    def regler_debit(self, bitrate: int) -> None:
        """Ajuste le débit sur décision du régulateur."""
        self.bitrate = bitrate
        if self.opus is not None:    # pragma: no cover - dépendance facultative
            with_suppress = getattr(self.opus, "bitrate", None)
            if with_suppress is not None:
                try:
                    self.opus.bitrate = max(6_000, min(64_000, bitrate))
                except Exception:
                    pass

    def encoder(self, pcm: bytes) -> bytes:
        if self.opus is not None:    # pragma: no cover - dépendance facultative
            try:
                return self.opus.encode(pcm, ECHANTILLONS_TRAME)
            except Exception:
                pass
        return pcm

    def decoder(self, trame: bytes) -> bytes:
        if self.decodeur is not None:   # pragma: no cover - dépendance facultative
            try:
                return self.decodeur.decode(trame, ECHANTILLONS_TRAME)
            except Exception:
                pass
        return trame

    @staticmethod
    def silence() -> bytes:
        return b"\x00" * OCTETS_TRAME_MIC

    @staticmethod
    def dissimuler(precedente: bytes | None) -> bytes:
        """
        Remplace une trame perdue.

        Répéter la précédente en l'atténuant vaut mieux qu'un blanc : l'oreille
        perçoit un silence brusque de vingt millisecondes bien plus nettement
        qu'une légère répétition.
        """
        if not precedente:
            return AudioCodec.silence()
        if audioop is not None:
            return audioop.mul(precedente, LARGEUR_ECHANTILLON, 0.6)
        import numpy as np
        return (np.frombuffer(precedente, dtype="<i2") * 0.6).astype("<i2").tobytes()


def niveau_sonore(pcm: bytes) -> float:
    """Niveau d'une trame, entre zéro et un — pour l'indicateur de l'interface."""
    if not pcm:
        return 0.0
    try:
        if audioop is not None:
            return min(1.0, audioop.rms(pcm, LARGEUR_ECHANTILLON) / 12_000)
        import numpy as np
        x = np.frombuffer(pcm, dtype="<i2").astype(np.float64)
        return min(1.0, float(np.sqrt(np.mean(x * x))) / 12_000) if x.size else 0.0
    except Exception:
        return 0.0


def est_silence(pcm: bytes, seuil: float = 0.005) -> bool:
    """
    Détecte un silence, afin de n'émettre qu'une trame de confort.

    Une conversation comporte environ soixante pour cent de silence : ne pas
    l'exploiter reviendrait à doubler la consommation pour ne transporter que
    du bruit de fond.
    """
    # Seuil 0,005 ≈ −55 dBFS (0,02 ≈ −43 dBFS jusqu'en 17.15 : la voix d'un
    # micro de portable, traitement désactivé, était jetée comme silence).
    return niveau_sonore(pcm) < seuil


# -------------------------------------------------------- flux d'entrée-sortie

class AudioStream:
    """
    Capture et restitution, si la machine le permet.

    L'ouverture échoue proprement plutôt que de lever en cours d'appel : un
    appel sans son est un échec qu'il faut annoncer avant de sonner.
    """

    def __init__(self, on_frame=None) -> None:
        self.on_frame = on_frame
        self._entree = None
        self._sortie = None
        self.ouvert = False

    def ouvrir(self) -> bool:    # pragma: no cover - dépend du matériel
        if not HAS_AUDIO:
            return False
        try:
            self._entree = sounddevice.RawInputStream(
                samplerate=FREQUENCE, channels=CANAUX, dtype="int16",
                blocksize=ECHANTILLONS_TRAME, callback=self._capture)
            self._sortie = sounddevice.RawOutputStream(
                samplerate=FREQUENCE, channels=CANAUX, dtype="int16",
                blocksize=ECHANTILLONS_TRAME)
            from .peripheriques import retenir
            retenir(self._entree)
            retenir(self._sortie)
            self._entree.start()
            self._sortie.start()
            self.ouvert = True
            return True
        except Exception:
            self.fermer()
            return False

    def _capture(self, donnees, trames, horodatage, etat) -> None:  # pragma: no cover
        if self.on_frame:
            self.on_frame(bytes(donnees))

    def jouer(self, pcm: bytes) -> None:   # pragma: no cover - dépend du matériel
        if self._sortie is not None:
            try:
                self._sortie.write(pcm)
            except Exception:
                pass

    def fermer(self) -> None:    # pragma: no cover - dépend du matériel
        for flux in (self._entree, self._sortie):
            if flux is not None:
                try:
                    flux.stop()
                    flux.close()
                except Exception:
                    pass
                from .peripheriques import relacher
                relacher(flux)
        self._entree = self._sortie = None
        self.ouvert = False


def tonalite(frequence_hz: int = 440, duree_ms: int = TRAME_MS,
             amplitude: float = 0.3) -> bytes:
    """
    Trame synthétique, pour éprouver un appel sans microphone.

    C'est ce qui a permis de valider transport, tampon de gigue et régulation de
    débit sur une machine dépourvue de matériel audio.
    """
    import math

    echantillons = FREQUENCE * duree_ms // 1000
    return b"".join(
        struct.pack("<h", int(amplitude * 32767 *
                              math.sin(2 * math.pi * frequence_hz * i / FREQUENCE)))
        for i in range(echantillons))
