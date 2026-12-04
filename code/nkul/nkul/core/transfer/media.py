"""
core/transfer/media.py — Reconnaissance des médias et vignettes.

Deux services rendus au transfert de fichiers. D'abord identifier la nature du
contenu, afin que l'interface sache s'il faut proposer un aperçu ou un simple
lien. Ensuite produire une vignette pour les images, transmise avec l'offre :
le destinataire voit ce qu'on lui propose avant d'accepter des mégaoctets.

Le type est déduit des octets de tête plutôt que de l'extension. Une extension
est déclarative et donc falsifiable ; les octets de tête ne le sont pas. Cela
évite qu'un exécutable renommé en `.jpg` soit présenté comme une image.
"""

from __future__ import annotations

import mimetypes
from pathlib import Path

try:
    from PIL import Image
    HAS_PILLOW = True
except ImportError:  # pragma: no cover - les vignettes restent optionnelles
    HAS_PILLOW = False

THUMBNAIL_SIZE = (240, 240)
THUMBNAIL_MAX_BYTES = 24_000

# Signatures d'en-tête. Le type réel prime sur l'extension déclarée.
SIGNATURES: list[tuple[bytes, str]] = [
    (b"\xff\xd8\xff", "image/jpeg"),
    (b"\x89PNG\r\n\x1a\n", "image/png"),
    (b"GIF87a", "image/gif"),
    (b"GIF89a", "image/gif"),
    (b"BM", "image/bmp"),
    (b"%PDF-", "application/pdf"),
    (b"PK\x03\x04", "application/zip"),
    (b"\x1f\x8b", "application/gzip"),
    (b"OggS", "audio/ogg"),
    (b"fLaC", "audio/flac"),
    (b"ID3", "audio/mpeg"),
    (b"\x00\x00\x01\xba", "video/mpeg"),
    (b"\x1a\x45\xdf\xa3", "video/webm"),        # Matroska / WebM (messages vidéo)
    (b"\xff\xfb", "audio/mpeg"), (b"\xff\xf3", "audio/mpeg"), (b"\xff\xf2", "audio/mpeg"),
    (b"\x7fELF", "application/x-executable"),
    (b"MZ", "application/x-msdownload"),
]

FAMILIES = {
    "image": "image", "audio": "son", "video": "vidéo",
    "text": "texte", "application": "document",
}


def detect_mime(path: Path) -> str:
    """Type MIME d'un fichier, déduit de son contenu puis de son extension."""
    path = Path(path)
    try:
        with open(path, "rb") as handle:
            head = handle.read(16)
    except OSError:
        head = b""

    for signature, mime in SIGNATURES:
        if head.startswith(signature):
            return mime
    if head[4:12] in (b"ftypisom", b"ftypmp42", b"ftypM4V ", b"ftypqt  ", b"ftypmp41",
                      b"ftypavc1", b"ftyp3gp4", b"ftyp3gp5"):
        return "video/mp4"
    if head[4:12] in (b"ftypM4A ", b"ftypM4B "):
        return "audio/mp4"
    if head.startswith(b"RIFF") and head[8:12] == b"WAVE":
        return "audio/wav"
    if head.startswith(b"RIFF") and head[8:12] == b"WEBP":
        return "image/webp"

    guessed, _ = mimetypes.guess_type(str(path))
    return guessed or "application/octet-stream"


def family(mime: str) -> str:
    """Famille lisible d'un type MIME : image, son, vidéo, texte, document."""
    return FAMILIES.get(mime.split("/", 1)[0], "fichier")


def is_image(mime: str) -> bool:
    return mime.startswith("image/")


def is_media(mime: str) -> bool:
    return mime.split("/", 1)[0] in ("image", "audio", "video")


def is_executable(mime: str) -> bool:
    """
    Signale un contenu exécutable.

    Le nœud ne bloque pas ces fichiers — ce n'est pas son rôle — mais l'interface
    doit avertir : accepter un exécutable d'un correspondant non vérifié est une
    décision d'une tout autre portée qu'accepter une photographie.
    """
    return mime in ("application/x-executable", "application/x-msdownload",
                    "application/x-sh", "application/x-msi")


def make_thumbnail(path: Path, mime: str) -> bytes | None:
    """
    Vignette JPEG d'une image, ou None si impossible.

    Elle accompagne l'offre de transfert afin que le destinataire voie ce qu'on
    lui propose avant d'accepter le fichier entier. Sa taille est bornée : une
    vignette volumineuse ferait perdre l'intérêt du procédé.
    """
    if not (HAS_PILLOW and is_image(mime)):
        return None
    try:
        import io
        with Image.open(path) as image:
            image = image.convert("RGB")
            image.thumbnail(THUMBNAIL_SIZE)
            for qualite in (70, 55, 40, 25):
                tampon = io.BytesIO()
                image.save(tampon, format="JPEG", quality=qualite, optimize=True)
                donnees = tampon.getvalue()
                if len(donnees) <= THUMBNAIL_MAX_BYTES:
                    return donnees
        return None
    except Exception:
        return None


def image_dimensions(path: Path) -> tuple[int, int] | None:
    """Dimensions d'une image, si elles sont lisibles."""
    if not HAS_PILLOW:
        return None
    try:
        with Image.open(path) as image:
            return image.size
    except Exception:
        return None


def human_size(octets: int) -> str:
    """Taille lisible, en unités décimales."""
    valeur = float(octets)
    for unite in ("o", "Kio", "Mio", "Gio"):
        if valeur < 1024 or unite == "Gio":
            return f"{valeur:.0f} {unite}" if unite == "o" else f"{valeur:.1f} {unite}"
        valeur /= 1024
    return f"{valeur:.1f} Gio"
