"""
core/crypto/keystore.py — Dérivation de clé et scellement de secrets au repos.

Corrige V-01 et V-06 : la clé de chiffrement n'est plus générée aléatoirement à
chaque démarrage mais dérivée de la phrase secrète de l'utilisateur et d'un sel
persisté. Les mêmes identifiants produisent donc toujours la même clé, ce qui
rend la persistance réellement utilisable d'une session à l'autre.
"""

from __future__ import annotations

import base64
import hashlib
import os
from pathlib import Path

import nacl.secret
import nacl.utils
from nacl.exceptions import CryptoError

try:  # Argon2id : préféré, résistant au matériel spécialisé
    from argon2.low_level import Type as _Argon2Type, hash_secret_raw as _argon2_raw
    HAS_ARGON2 = True
except ImportError:  # pragma: no cover - repli documenté
    HAS_ARGON2 = False

SALT_SIZE = 16
KEY_SIZE = 32

# Paramètres Argon2id (cf. dossier §28)
ARGON2_MEMORY_KIB = 65536
ARGON2_ITERATIONS = 3
ARGON2_PARALLELISM = 4

# Paramètres du repli PBKDF2-HMAC-SHA256
PBKDF2_ITERATIONS = 200_000


class KeyStoreError(Exception):
    """Erreur de dérivation, de scellement ou de descellement."""


def new_salt() -> bytes:
    """Produit un sel aléatoire adapté à la dérivation de clé."""
    return os.urandom(SALT_SIZE)


def derive_key(passphrase: str, salt: bytes, *, length: int = KEY_SIZE) -> bytes:
    """
    Dérive une clé symétrique depuis une phrase secrète.

    Argon2id est employé lorsqu'il est disponible ; à défaut, PBKDF2-HMAC-SHA256
    avec un nombre d'itérations élevé. Le choix est déterministe : un même couple
    (phrase, sel) produit toujours la même clé sur la même installation.
    """
    if not isinstance(passphrase, str) or passphrase == "":
        raise KeyStoreError("La phrase secrète ne peut pas être vide.")
    if len(salt) != SALT_SIZE:
        raise KeyStoreError(f"Le sel doit faire {SALT_SIZE} octets.")

    secret = passphrase.encode("utf-8")
    if HAS_ARGON2:
        return _argon2_raw(
            secret=secret,
            salt=salt,
            time_cost=ARGON2_ITERATIONS,
            memory_cost=ARGON2_MEMORY_KIB,
            parallelism=ARGON2_PARALLELISM,
            hash_len=length,
            type=_Argon2Type.ID,
        )
    return hashlib.pbkdf2_hmac("sha256", secret, salt, PBKDF2_ITERATIONS, dklen=length)


def kdf_name() -> str:
    """Nom de la fonction de dérivation effectivement employée."""
    return "argon2id" if HAS_ARGON2 else "pbkdf2-hmac-sha256"


def seal(data: bytes, key: bytes) -> bytes:
    """Scelle des données par XSalsa20-Poly1305 (chiffrement authentifié)."""
    if len(key) != KEY_SIZE:
        raise KeyStoreError("La clé de scellement doit faire 32 octets.")
    box = nacl.secret.SecretBox(key)
    nonce = nacl.utils.random(nacl.secret.SecretBox.NONCE_SIZE)
    return box.encrypt(data, nonce)


def unseal(blob: bytes, key: bytes) -> bytes:
    """
    Descelle des données scellées par `seal`.

    Lève KeyStoreError si la clé est fausse ou si le contenu a été altéré : le
    MAC Poly1305 est vérifié avant tout déchiffrement.
    """
    if len(key) != KEY_SIZE:
        raise KeyStoreError("La clé de scellement doit faire 32 octets.")
    try:
        return nacl.secret.SecretBox(key).decrypt(blob)
    except CryptoError as exc:
        raise KeyStoreError("Descellement impossible : clé incorrecte ou données altérées.") from exc


def fernet_key_from(key: bytes) -> bytes:
    """
    Convertit une clé brute de 32 octets au format attendu par Fernet.

    Fernet exige une clé encodée en base64 URL-safe. Cette conversion permet de
    dériver la clé de la base de données depuis la même phrase secrète que
    l'identité, sans stocker de second secret.
    """
    if len(key) != KEY_SIZE:
        raise KeyStoreError("La clé Fernet doit être dérivée depuis 32 octets.")
    return base64.urlsafe_b64encode(key)


class KeyStore:
    """
    Gère le fichier de sel associé à un répertoire de données.

    Le sel n'est pas un secret : il est stocké en clair. Sa fonction est
    d'empêcher qu'une même phrase secrète produise la même clé sur deux
    installations différentes, ce qui interdit les tables précalculées.
    """

    def __init__(self, salt_path: Path) -> None:
        self.salt_path = Path(salt_path)
        self._salt: bytes | None = None

    @property
    def salt(self) -> bytes:
        """Sel persisté, créé au premier accès s'il n'existe pas encore."""
        if self._salt is None:
            if self.salt_path.exists():
                self._salt = self.salt_path.read_bytes()
                if len(self._salt) != SALT_SIZE:
                    raise KeyStoreError(f"Fichier de sel corrompu : {self.salt_path}")
            else:
                self._salt = new_salt()
                self.salt_path.parent.mkdir(parents=True, exist_ok=True)
                self.salt_path.write_bytes(self._salt)
                _restrict(self.salt_path)
        return self._salt

    def derive(self, passphrase: str, *, length: int = KEY_SIZE) -> bytes:
        """Dérive une clé depuis la phrase secrète et le sel persisté."""
        return derive_key(passphrase, self.salt, length=length)


def _restrict(path: Path) -> None:
    """Restreint les permissions d'un fichier au seul propriétaire (POSIX)."""
    try:
        os.chmod(path, 0o600)
    except (OSError, NotImplementedError):  # pragma: no cover - Windows
        pass
