"""
core/transfer/manifest.py — Description d'un fichier et découpage en fragments.

Le transfert précédent chargeait le fichier entier en mémoire, le chiffrait d'un
bloc et le publiait sur IPFS. Trois conséquences : sans démon IPFS aucun
transfert n'était possible, un fichier volumineux saturait la mémoire, et rien
ne permettait de suivre l'avancement ni de reprendre après une coupure.

Le fichier est désormais découpé en fragments de taille fixe, chiffrés
séparément avec la même clé mais des nonces distincts. Chaque fragment voyage
dans une enveloppe ordinaire du protocole : le transfert emprunte donc le même
chemin que les messages, chiffrement de bout en bout et routage en oignon
compris.

Le manifeste décrit le fichier et voyage en premier. Il porte le condensat
SHA-256 de l'original, ce qui permet au destinataire de vérifier l'intégrité de
ce qu'il a reconstitué — un fragment corrompu ou manquant est détecté.
"""

from __future__ import annotations

import hashlib
import time
import uuid
from dataclasses import dataclass, field
from pathlib import Path

import cbor2
import nacl.secret
import nacl.utils
from nacl.exceptions import CryptoError

from .media import detect_mime, image_dimensions, is_executable, make_thumbnail

# 64 Kio : bien en deçà du plafond d'enveloppe (1 Mio), ce qui laisse la place
# au chiffrement, à la signature et à l'encodage sans risque de dépassement.
CHUNK_SIZE = 65_536
MAX_FILE_SIZE = 512 * 1024 * 1024


class TransferError(Exception):
    """Fichier illisible, manifeste invalide ou intégrité rompue."""


@dataclass
class FileManifest:
    """Description complète d'un fichier proposé au transfert."""

    transfer_id: str
    name: str
    size: int
    mime: str
    sha256: bytes
    key: bytes
    chunk_size: int = CHUNK_SIZE
    chunk_count: int = 0
    thumbnail: bytes | None = None
    width: int = 0
    height: int = 0
    created_at: int = field(default_factory=lambda: int(time.time()))
    # Groupe auquel le fichier est destiné, s'il a été joint dans un groupe.
    # Facultatif : absent, le fichier est un envoi personnel ; une version
    # antérieure l'ignore et le traite comme tel.
    groupe_id: str | None = None
    # Identifiant du transfert chiffré avec la clé du groupe : seul un membre —
    # c'est-à-dire un détenteur de la clé — peut la produire. C'est la règle
    # des messages de groupe, appliquée aux fichiers.
    groupe_preuve: bytes | None = None
    # Nature d'un fichier qui est en fait un message : « vocal », « video »,
    # « repondeur » (message laissé après un appel sans réponse). Vide : fichier.
    nature: str = ""
    duree_s: float = 0.0

    # ------------------------------------------------------------- fabrication

    @classmethod
    def from_file(cls, path: Path, chunk_size: int = CHUNK_SIZE) -> "FileManifest":
        """Construit le manifeste d'un fichier local."""
        path = Path(path)
        if not path.exists() or not path.is_file():
            raise TransferError(f"Fichier introuvable : {path}")
        size = path.stat().st_size
        if size == 0:
            raise TransferError("Fichier vide : rien à transmettre.")
        if size > MAX_FILE_SIZE:
            raise TransferError(
                f"Fichier de {size} octets : maximum {MAX_FILE_SIZE // (1024 * 1024)} Mio.")

        digest = hashlib.sha256()
        with open(path, "rb") as handle:
            for bloc in iter(lambda: handle.read(1024 * 1024), b""):
                digest.update(bloc)

        mime = detect_mime(path)
        dimensions = image_dimensions(path) or (0, 0)
        return cls(
            transfer_id=str(uuid.uuid4()),
            name=path.name,
            size=size,
            mime=mime,
            sha256=digest.digest(),
            key=nacl.utils.random(nacl.secret.SecretBox.KEY_SIZE),
            chunk_size=chunk_size,
            chunk_count=(size + chunk_size - 1) // chunk_size,
            thumbnail=make_thumbnail(path, mime),
            width=dimensions[0],
            height=dimensions[1],
        )

    # ---------------------------------------------------------- sérialisation

    def to_bytes(self) -> bytes:
        return cbor2.dumps({
            "tid": self.transfer_id, "name": self.name, "size": self.size,
            "mime": self.mime, "sha": self.sha256, "key": self.key,
            "cs": self.chunk_size, "cc": self.chunk_count,
            "thumb": self.thumbnail, "w": self.width, "h": self.height,
            "ts": self.created_at,
            **({"grp": self.groupe_id} if self.groupe_id else {}),
            **({"gpr": self.groupe_preuve} if self.groupe_preuve else {}),
            **({"nat": self.nature, "dur": round(float(self.duree_s), 1)} if self.nature else {}),
        }, canonical=True)

    @classmethod
    def from_bytes(cls, raw: bytes) -> "FileManifest":
        """
        Relit un manifeste reçu, en contrôlant chaque champ.

        Le manifeste vient du réseau : sa cohérence conditionne l'allocation
        mémoire et l'écriture disque qui suivront. Un nombre de fragments ou une
        taille aberrants doivent être écartés avant d'engager quoi que ce soit.
        """
        try:
            body = cbor2.loads(raw)
        except Exception as exc:
            raise TransferError("Manifeste illisible.") from exc
        if not isinstance(body, dict):
            raise TransferError("Manifeste malformé.")

        for champ in ("tid", "name", "size", "mime", "sha", "key", "cs", "cc"):
            if champ not in body:
                raise TransferError(f"Manifeste incomplet : {champ} manquant.")

        size, chunk_size, chunk_count = body["size"], body["cs"], body["cc"]
        if not all(isinstance(v, int) for v in (size, chunk_size, chunk_count)):
            raise TransferError("Dimensions de manifeste de type incorrect.")
        if not (0 < size <= MAX_FILE_SIZE):
            raise TransferError("Taille annoncée hors limites.")
        if not (1024 <= chunk_size <= 1_048_576):
            raise TransferError("Taille de fragment hors limites.")
        if chunk_count != (size + chunk_size - 1) // chunk_size:
            raise TransferError("Nombre de fragments incohérent avec la taille.")
        if len(body["sha"]) != 32 or len(body["key"]) != 32:
            raise TransferError("Condensat ou clé de dimension incorrecte.")

        vignette = body.get("thumb")
        if vignette is not None and (not isinstance(vignette, bytes)
                                     or len(vignette) > 64_000):
            vignette = None   # vignette suspecte : ignorée, jamais bloquante

        return cls(
            transfer_id=str(body["tid"]), name=safe_name(str(body["name"])),
            size=size, mime=str(body["mime"]), sha256=body["sha"], key=body["key"],
            chunk_size=chunk_size, chunk_count=chunk_count, thumbnail=vignette,
            width=int(body.get("w", 0) or 0), height=int(body.get("h", 0) or 0),
            groupe_id=(body["grp"] if isinstance(body.get("grp"), str)
                       and 0 < len(body["grp"]) <= 80 else None),
            groupe_preuve=(body["gpr"] if isinstance(body.get("gpr"), bytes)
                           and len(body["gpr"]) <= 512 else None),
            created_at=int(body.get("ts", time.time())),
            nature=(body["nat"] if body.get("nat") in ("vocal", "video", "repondeur") else ""),
            duree_s=(float(body["dur"]) if isinstance(body.get("dur"), (int, float))
                     and 0 <= body["dur"] <= 3600 else 0.0),
        )

    # ---------------------------------------------------------------- confort

    @property
    def dangerous(self) -> bool:
        return is_executable(self.mime)

    def summary(self) -> str:
        from .media import family, human_size
        return f"{self.name} — {family(self.mime)}, {human_size(self.size)}"


def safe_name(nom: str) -> str:
    """
    Neutralise un nom de fichier reçu du réseau.

    Un nom contenant des séparateurs de chemin ou des remontées de répertoire
    permettrait d'écrire hors du dossier de réception. C'est la vulnérabilité
    classique du transfert de fichiers, et elle se corrige ici, à l'entrée.
    """
    nom = nom.replace("\\", "/").split("/")[-1]
    nom = nom.replace("\x00", "").strip()
    while nom.startswith("."):
        nom = nom[1:]
    nom = "".join(c for c in nom if c.isprintable())
    return nom[:180] or "fichier"


# ------------------------------------------------------------------ fragments

def encrypt_chunk(data: bytes, key: bytes, index: int) -> bytes:
    """
    Chiffre un fragment.

    Le nonce dérive de l'index : deux fragments d'un même fichier ne peuvent
    donc jamais réutiliser le même, ce qui serait catastrophique pour un
    chiffrement à flux.
    """
    nonce = index.to_bytes(nacl.secret.SecretBox.NONCE_SIZE, "big")
    return nacl.secret.SecretBox(key).encrypt(data, nonce)


def decrypt_chunk(blob: bytes, key: bytes, index: int) -> bytes:
    """Déchiffre un fragment et vérifie son authenticité."""
    try:
        clair = nacl.secret.SecretBox(key).decrypt(blob)
    except CryptoError as exc:
        raise TransferError(f"Fragment {index} altéré ou clé incorrecte.") from exc
    attendu = index.to_bytes(nacl.secret.SecretBox.NONCE_SIZE, "big")
    if blob[:nacl.secret.SecretBox.NONCE_SIZE] != attendu:
        raise TransferError(f"Fragment {index} : indice incohérent avec le nonce.")
    return clair


def read_chunk(path: Path, index: int, chunk_size: int) -> bytes:
    """Lit un fragment sans charger le fichier entier en mémoire."""
    with open(path, "rb") as handle:
        handle.seek(index * chunk_size)
        return handle.read(chunk_size)


def verify(path: Path, expected: bytes) -> bool:
    """Contrôle le condensat SHA-256 d'un fichier reconstitué."""
    digest = hashlib.sha256()
    with open(path, "rb") as handle:
        for bloc in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(bloc)
    return digest.digest() == expected
