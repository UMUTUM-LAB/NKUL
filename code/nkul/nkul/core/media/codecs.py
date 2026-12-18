"""
nkul/core/media/codecs.py — Codecs modernes de la voix et de l'image.

Tout passe par PyAV, qui embarque FFmpeg et ses bibliothèques — y compris sous
Windows, sans aucune DLL à installer à part :

    voix   : Opus (libopus)          — le codec de la téléphonie sur Internet
    image  : VP9 (libvpx)            — libre de droits, conçu pour le temps réel
             H.264 (libx264)         — le plus léger pour le processeur
             H.265 (libx265)         — plus efficace qu'H.264, plus coûteux
             JPEG                    — repli, et dialogue avec les versions < 17.3

AV1 n'est pas proposé : son encodeur logiciel (SVT-AV1) ne tient pas le temps
réel sur un ordinateur ordinaire — mesuré, il ne produisait pas une image en
plusieurs minutes avec les réglages basse latence. Le décodeur (dav1d) est
présent ; l'encodage viendra avec les encodeurs matériels.

Chaque codec est ÉPROUVÉ au premier usage — encoder puis décoder une petite
image — avant d'être annoncé au correspondant : une bibliothèque qui s'importe
n'est pas une bibliothèque qui fonctionne (leçon d'opuslib sous Windows).

Le débit est TENU : l'encodeur reçoit le débit décidé par le régulateur, en
mode débit constant (minimum = maximum), et il est recréé quand le palier
change. Avant la 17.3, l'image partait en JPEG de qualité fixe, quel que soit
l'état du réseau — souvent dix fois le débit annoncé.
"""

from __future__ import annotations

import threading
import time
from fractions import Fraction

try:
    import av
    import numpy as np
    HAS_AV = True
except Exception:                          # pragma: no cover - dépendance facultative
    av = np = None
    HAS_AV = False

try:
    import cv2
except Exception:                          # pragma: no cover
    cv2 = None


# ----------------------------------------------------------- identifiants

# Premier octet d'une image reçue (protocole vidéo « v2 », 17.3+).
CODEC_JPEG, CODEC_VP9, CODEC_H264, CODEC_H265 = 0, 1, 2, 3
NOMS_VIDEO = {CODEC_JPEG: "jpeg", CODEC_VP9: "vp9", CODEC_H264: "h264", CODEC_H265: "h265"}
IDS_VIDEO = {v: k for k, v in NOMS_VIDEO.items()}
DRAPEAU_CLE = 0x01                          # image clé : décodable seule

# Préférence par défaut : VP9 (qualité, libre), puis H.264 (léger), puis H.265.
PREFERENCE_VIDEO = ("vp9", "h264", "h265", "jpeg")

_ENCODEURS = {
    "vp9": ("libvpx-vp9", {"deadline": "realtime", "cpu-used": "8", "lag-in-frames": "0",
                           "error-resilient": "1", "row-mt": "1", "static-thresh": "0"}),
    "h264": ("libx264", {"preset": "ultrafast", "tune": "zerolatency",
                         "x264-params": "log-level=error:repeat-headers=1"}),
    "h265": ("libx265", {"preset": "ultrafast", "tune": "zerolatency",
                         "x265-params": "log-level=error:repeat-headers=1"}),
}
_DECODEURS = {"vp9": ("vp9", "libvpx-vp9"), "h264": ("h264",), "h265": ("hevc",)}


# ------------------------------------------------------------- inventaire

# L'hôte encode et décode le JPEG lui-même (Android : caméra et affichage en
# Kotlin) : la vidéo « jpeg » est alors annoncée sans OpenCV.
JPEG_HOTE = False

_verrou = threading.Lock()
_inventaire: dict[str, bool] | None = None


def _eprouver_video(nom: str) -> bool:
    """Encode puis décode deux images : le codec fonctionne-t-il vraiment ?"""
    try:
        encodeur = EncodeurVideo(nom, 128, 96, 120_000, 15)
        decodeur = DecodeurVideo(nom)
        image = np.zeros((96, 128, 3), np.uint8)
        image[20:60, 30:90] = (40, 180, 220)
        decodees = 0
        for i in range(3):
            for donnees, _cle in encodeur.encoder(image, forcer_cle=(i == 0)):
                if decodeur.decoder(donnees) is not None:
                    decodees += 1
        return decodees > 0
    except Exception:
        return False


def _eprouver_opus() -> bool:
    try:
        import math
        import struct
        encodeur, decodeur = EncodeurOpus(), DecodeurOpus()
        pcm = struct.pack("<320h", *(int(math.sin(i * 0.2) * 8000) for i in range(320)))
        sortie = b""
        for _ in range(3):
            trame = encodeur.encoder(pcm)
            if trame:
                sortie = decodeur.decoder(trame) or sortie
        return len(sortie) == 640
    except Exception:
        return False


def inventaire() -> dict[str, bool]:
    """Codecs qui fonctionnent réellement sur cette machine (éprouvés une fois)."""
    global _inventaire
    with _verrou:
        if _inventaire is None:
            resultat = {"opus": False, "jpeg": cv2 is not None or JPEG_HOTE}
            if not HAS_AV and BIBLIOTHEQUE_OPUS:
                resultat["opus"] = _eprouver_opus()      # libopus fournie par l'hôte
            if HAS_AV:
                resultat["opus"] = _eprouver_opus()
                for nom in _ENCODEURS:
                    resultat[nom] = _eprouver_video(nom)
            _inventaire = resultat
        return dict(_inventaire)


def codecs_video_locaux() -> list[str]:
    """Codecs vidéo à annoncer, du préféré au moins bon."""
    dispo = inventaire()
    return [n for n in PREFERENCE_VIDEO if dispo.get(n)]


def choisir_video(locaux: list[str], distants: list[str], prefere: str = "auto") -> str:
    """
    Codec vidéo commun aux deux extrémités.

    Une préférence de l'utilisateur l'emporte si les deux la partagent ; sinon
    l'ordre de préférence de l'APPELANT tranche — les deux côtés appliquent la
    même règle sur les mêmes listes et choisissent donc le même codec.
    """
    communs = [c for c in locaux if c in distants]
    if prefere and prefere != "auto" and prefere in communs:
        return prefere
    for nom in PREFERENCE_VIDEO:
        if nom in communs:
            return nom
    return "jpeg"


# ===================================================================== voix

FREQUENCE_OPUS = 16_000
ECHANTILLONS_OPUS = 320                     # 20 ms


class _EncodeurOpusAv:
    """Opus en mode voix, débit réglable en cours d'appel."""

    def __init__(self, debit: int = 24_000) -> None:
        self.debit = 0
        self._ctx = None
        self._pts = 0
        self.regler_debit(debit)

    def _ouvrir(self) -> None:
        ctx = av.CodecContext.create("libopus", "w")
        ctx.sample_rate = FREQUENCE_OPUS
        ctx.layout = "mono"
        ctx.format = "s16"
        ctx.bit_rate = self.debit
        ctx.time_base = Fraction(1, FREQUENCE_OPUS)
        # application=voip : réglages pour la parole ; frame_duration=20 ms.
        ctx.options = {"application": "voip", "frame_duration": "20", "vbr": "on",
                       "packet_loss": "10"}
        self._ctx = ctx

    def regler_debit(self, debit: int) -> None:
        debit = max(6_000, min(64_000, int(debit)))
        if abs(debit - self.debit) < 2_000 and self._ctx is not None:
            return
        self.debit = debit
        self._ouvrir()                          # un encodeur Opus se recrée sans coût

    def encoder(self, pcm: bytes) -> bytes:
        trame = av.AudioFrame.from_ndarray(
            np.frombuffer(pcm, dtype="<i2").reshape(1, -1), format="s16", layout="mono")
        trame.sample_rate = FREQUENCE_OPUS
        trame.pts = self._pts
        self._pts += ECHANTILLONS_OPUS
        paquets = self._ctx.encode(trame)
        return b"".join(bytes(p) for p in paquets)


class _DecodeurOpusAv:
    def __init__(self) -> None:
        self._ctx = av.CodecContext.create("libopus", "r")
        self._ctx.sample_rate = FREQUENCE_OPUS
        self._ctx.layout = "mono"

    def decoder(self, trame: bytes) -> bytes | None:
        try:
            images = self._ctx.decode(av.Packet(trame))
        except Exception:
            return None
        if not images:
            return None
        echantillons = images[0].to_ndarray()
        if echantillons.dtype != np.int16:
            echantillons = np.clip(echantillons * 32767, -32768, 32767).astype(np.int16)
        return echantillons.reshape(-1)[:ECHANTILLONS_OPUS].astype("<i2").tobytes()


# --------------------------------------------------- Opus par libopus native

#: Bibliothèque Opus fournie par l'hôte quand PyAV est absent — l'application
#: Android embarque sa propre libopus (« libopus.so »). Mêmes paquets Opus que
#: PyAV : un téléphone et un PC s'échangent de l'Opus sans le savoir.
BIBLIOTHEQUE_OPUS: str | None = None
_libopus = None

_OPUS_APPLICATION_VOIP = 2048
_OPUS_SET_BITRATE = 4002
_OPUS_SET_VBR = 4006
_OPUS_SET_INBAND_FEC = 4012
_OPUS_SET_PACKET_LOSS_PERC = 4014
_OPUS_SET_SIGNAL = 4024
_OPUS_SIGNAL_VOICE = 3001


def _opus_natif():
    global _libopus
    if _libopus is None:
        import ctypes
        lib = ctypes.CDLL(BIBLIOTHEQUE_OPUS)
        p, i, i32 = ctypes.c_void_p, ctypes.c_int, ctypes.c_int32
        lib.opus_encoder_create.restype = p
        lib.opus_encoder_create.argtypes = [i32, i, i, ctypes.POINTER(i)]
        lib.opus_encode.restype = i32
        lib.opus_encode.argtypes = [p, ctypes.c_char_p, i, ctypes.c_char_p, i32]
        lib.opus_encoder_destroy.argtypes = [p]
        lib.opus_decoder_create.restype = p
        lib.opus_decoder_create.argtypes = [i32, i, ctypes.POINTER(i)]
        lib.opus_decode.restype = i
        lib.opus_decode.argtypes = [p, ctypes.c_char_p, i32, ctypes.c_char_p, i, i]
        lib.opus_decoder_destroy.argtypes = [p]
        lib.opus_encoder_ctl.restype = i
        _libopus = lib
    return _libopus


class _EncodeurOpusNatif:
    """Mêmes réglages que par PyAV : voix, 20 ms, débit variable, pertes 10 %."""

    def __init__(self, debit: int = 24_000) -> None:
        import ctypes
        self._c = ctypes
        lib = _opus_natif()
        erreur = ctypes.c_int(0)
        self._enc = lib.opus_encoder_create(FREQUENCE_OPUS, 1, _OPUS_APPLICATION_VOIP, ctypes.byref(erreur))
        if not self._enc or erreur.value != 0:
            raise OSError(f"opus_encoder_create : erreur {erreur.value}")
        for requete, valeur in ((_OPUS_SET_VBR, 1), (_OPUS_SET_INBAND_FEC, 1),
                                (_OPUS_SET_PACKET_LOSS_PERC, 10), (_OPUS_SET_SIGNAL, _OPUS_SIGNAL_VOICE)):
            lib.opus_encoder_ctl(ctypes.c_void_p(self._enc), ctypes.c_int(requete), ctypes.c_int(valeur))
        self._sortie = ctypes.create_string_buffer(1500)
        self.debit = 0
        self.regler_debit(debit)

    def regler_debit(self, debit: int) -> None:
        debit = max(6_000, min(64_000, int(debit)))
        if abs(debit - self.debit) < 2_000 and self.debit:
            return
        self.debit = debit
        _opus_natif().opus_encoder_ctl(self._c.c_void_p(self._enc), self._c.c_int(_OPUS_SET_BITRATE),
                                       self._c.c_int(debit))

    def encoder(self, pcm: bytes) -> bytes:
        n = _opus_natif().opus_encode(self._enc, pcm, ECHANTILLONS_OPUS, self._sortie, 1500)
        return self._sortie.raw[:n] if n > 0 else b""

    def __del__(self) -> None:
        if getattr(self, "_enc", None):
            _opus_natif().opus_encoder_destroy(self._enc)
            self._enc = None


class _DecodeurOpusNatif:
    def __init__(self) -> None:
        import ctypes
        erreur = ctypes.c_int(0)
        self._dec = _opus_natif().opus_decoder_create(FREQUENCE_OPUS, 1, ctypes.byref(erreur))
        if not self._dec or erreur.value != 0:
            raise OSError(f"opus_decoder_create : erreur {erreur.value}")
        self._pcm = ctypes.create_string_buffer(ECHANTILLONS_OPUS * 2 * 6)    # jusqu'à 120 ms

    def decoder(self, trame: bytes) -> bytes | None:
        n = _opus_natif().opus_decode(self._dec, trame, len(trame), self._pcm, ECHANTILLONS_OPUS * 6, 0)
        if n <= 0:
            return None
        return self._pcm.raw[:min(n, ECHANTILLONS_OPUS) * 2]

    def __del__(self) -> None:
        if getattr(self, "_dec", None):
            _opus_natif().opus_decoder_destroy(self._dec)
            self._dec = None


def EncodeurOpus(debit: int = 24_000):  # noqa: N802 — garde le nom de la classe d'avant
    """Encodeur Opus : PyAV s'il est là, sinon la libopus de l'hôte."""
    return _EncodeurOpusAv(debit) if HAS_AV else _EncodeurOpusNatif(debit)


def DecodeurOpus():  # noqa: N802
    return _DecodeurOpusAv() if HAS_AV else _DecodeurOpusNatif()


# ==================================================================== image

class EncodeurVideo:
    """
    Encodeur temps réel à débit tenu.

    Le débit et la taille sont fixés à la création ; changer de palier recrée
    l'encodeur (la première image est alors une image clé, ce qui est de toute
    façon nécessaire quand la taille change).
    """

    def __init__(self, nom: str, largeur: int, hauteur: int, debit: int,
                 images_s: int) -> None:
        self.nom = nom
        self.largeur, self.hauteur = largeur - largeur % 2, hauteur - hauteur % 2
        self.debit = int(debit)
        self.images_s = max(1, int(images_s))
        self._pts = 0
        self.qualite_jpeg = 70
        self._ctx = None
        if nom != "jpeg":
            encodeur, options = _ENCODEURS[nom]
            ctx = av.CodecContext.create(encodeur, "w")
            ctx.width, ctx.height = self.largeur, self.hauteur
            ctx.pix_fmt = "yuv420p"
            ctx.time_base = Fraction(1, 1000)
            ctx.framerate = Fraction(self.images_s, 1)
            ctx.bit_rate = self.debit
            ctx.gop_size = self.images_s * 10   # une image clé spontanée toutes les 10 s
            ctx.max_b_frames = 0                # pas d'images B : elles retardent
            ctx.options = {**options, "maxrate": str(self.debit),
                           "minrate": str(self.debit), "bufsize": str(max(self.debit // 2, 40_000))}
            self._ctx = ctx

    def encoder(self, image, forcer_cle: bool = False) -> list[tuple[bytes, bool]]:
        """Image BGR (numpy) → liste de (données, est_clé)."""
        if image.shape[1] != self.largeur or image.shape[0] != self.hauteur:
            image = cv2.resize(image, (self.largeur, self.hauteur),
                               interpolation=cv2.INTER_AREA) if cv2 is not None else image
        if self.nom == "jpeg":
            return [(self._jpeg(image), True)]
        trame = av.VideoFrame.from_ndarray(image, format="bgr24").reformat(format="yuv420p")
        trame.pts = self._pts
        self._pts += 1000 // self.images_s
        if forcer_cle:
            trame.pict_type = av.video.frame.PictureType.I
        return [(bytes(p), bool(p.is_keyframe)) for p in self._ctx.encode(trame)]

    def _jpeg(self, image) -> bytes:
        """JPEG dont la qualité s'ajuste pour tenir le débit visé."""
        cible = max(1500, self.debit // 8 // self.images_s)
        ok, tampon = cv2.imencode(".jpg", image, [int(cv2.IMWRITE_JPEG_QUALITY), self.qualite_jpeg])
        donnees = tampon.tobytes() if ok else b""
        if len(donnees) > cible * 1.15 and self.qualite_jpeg > 20:
            self.qualite_jpeg -= 5
        elif len(donnees) < cible * 0.7 and self.qualite_jpeg < 85:
            self.qualite_jpeg += 2
        return donnees


class DecodeurVideo:
    """Décodeur ; rend une image BGR, ou None si la trame est inexploitable."""

    def __init__(self, nom: str) -> None:
        self.nom = nom
        self._ctx = None
        if nom != "jpeg":
            for candidat in _DECODEURS[nom]:
                try:
                    self._ctx = av.CodecContext.create(candidat, "r")
                    break
                except Exception:
                    continue
            if self._ctx is None:
                raise RuntimeError(f"Aucun décodeur {nom}.")

    def decoder(self, donnees: bytes):
        if self.nom == "jpeg":
            if cv2 is None or not donnees:
                return None
            try:
                return cv2.imdecode(np.frombuffer(donnees, np.uint8), 1)
            except Exception:
                return None                     # JPEG tronqué ou forgé
        try:
            images = self._ctx.decode(av.Packet(donnees))
        except Exception:
            return None
        return images[-1].to_ndarray(format="bgr24") if images else None


# --------------------------------------------------------- amélioration

class Ameliorateur:
    """
    Lumière et netteté, avant l'encodage.

    Une pièce sombre ou un contre-jour donnent un visage terne : on égalise la
    luminance localement (CLAHE, sur la seule clarté, pour ne pas fausser les
    couleurs) quand l'image est sombre. Aux petites tailles, une légère
    accentuation compense le flou de la réduction. Coût mesuré : quelques
    millisecondes en 720p.
    """

    SEUIL_SOMBRE = 95                       # luminance moyenne (0-255)

    def __init__(self) -> None:
        self._clahe = cv2.createCLAHE(clipLimit=2.0, tileGridSize=(8, 8)) if cv2 is not None else None
        self._luminance = 128.0

    def appliquer(self, image, largeur_cible: int):
        if self._clahe is None or image is None:
            return image
        petite = image[::8, ::8]
        self._luminance = 0.9 * self._luminance + 0.1 * float(petite.mean())
        if self._luminance < self.SEUIL_SOMBRE:
            lab = cv2.cvtColor(image, cv2.COLOR_BGR2LAB)
            lab[:, :, 0] = self._clahe.apply(lab[:, :, 0])
            image = cv2.cvtColor(lab, cv2.COLOR_LAB2BGR)
        if largeur_cible and largeur_cible <= 640:
            flou = cv2.GaussianBlur(image, (0, 0), 1.0)
            image = cv2.addWeighted(image, 1.35, flou, -0.35, 0)
        return image


def maintenant_ms() -> int:
    return int(time.monotonic() * 1000)
