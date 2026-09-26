"""
core/crypto/identity.py — Identité cryptographique de long terme d'un nœud.

L'identité est une paire de clés Ed25519 générée localement. Elle est persistée
scellée par une clé dérivée de la phrase secrète de l'utilisateur (V-06), et sert
exclusivement à prouver « qui je suis ». Le chiffrement du contenu relève des
clés de session éphémères, gérées séparément (cf. session.py).
"""

from __future__ import annotations

import hashlib
from pathlib import Path

from nacl.exceptions import BadSignatureError
from nacl.public import PrivateKey, PublicKey
from nacl.signing import SigningKey, VerifyKey

from .keystore import KeyStore, KeyStoreError, seal, unseal, _restrict


class IdentityError(Exception):
    """Erreur de chargement, de création ou d'usage de l'identité."""


class Identity:
    """
    Détient la clé Ed25519 de long terme et en dérive la clé X25519.

    L'identifiant public du nœud (`peer_id`) est la clé publique Ed25519 en
    hexadécimal. La clé X25519 employée pour le chiffrement en est dérivée
    mathématiquement : une seule identité à sauvegarder, pas deux.
    """

    def __init__(self, signing_key: SigningKey, keyfile: Path | None = None) -> None:
        self._signing_key = signing_key
        self._verify_key = signing_key.verify_key
        self._curve_private: PrivateKey = signing_key.to_curve25519_private_key()
        self.keyfile = Path(keyfile) if keyfile else None

    # ---------------------------------------------------------------- création

    @classmethod
    def generate(cls, keyfile: Path | None = None) -> "Identity":
        """Crée une identité neuve à partir de l'entropie du système."""
        return cls(SigningKey.generate(), keyfile)

    @classmethod
    def load_or_create(cls, keyfile: Path, passphrase: str, keystore: KeyStore) -> tuple["Identity", bool]:
        """
        Charge l'identité existante, ou en crée une si le fichier est absent.

        Retourne le couple (identité, créée) où `créée` vaut True lorsqu'une
        nouvelle identité vient d'être générée — l'appelant peut alors informer
        l'utilisateur qu'il doit sauvegarder son fichier de clé.
        """
        keyfile = Path(keyfile)
        key = keystore.derive(passphrase)

        if keyfile.exists():
            blob = keyfile.read_bytes()
            try:
                raw = unseal(blob, key)
            except KeyStoreError as exc:
                raise IdentityError("Phrase secrète incorrecte ou fichier d'identité altéré.") from exc
            if len(raw) != 32:
                raise IdentityError("Fichier d'identité corrompu.")
            return cls(SigningKey(raw), keyfile), False

        identity = cls.generate(keyfile)
        identity.save(passphrase, keystore)
        return identity, True

    def save(self, passphrase: str, keystore: KeyStore) -> None:
        """Scelle la clé privée et l'écrit sur disque en permissions restreintes."""
        if self.keyfile is None:
            raise IdentityError("Aucun chemin de fichier associé à cette identité.")
        key = keystore.derive(passphrase)
        blob = seal(bytes(self._signing_key), key)
        self.keyfile.parent.mkdir(parents=True, exist_ok=True)
        self.keyfile.write_bytes(blob)
        _restrict(self.keyfile)

    # ------------------------------------------------------------- propriétés

    @property
    def peer_id(self) -> str:
        """Identifiant public du nœud : clé publique Ed25519 en hexadécimal."""
        return self._verify_key.encode().hex()

    @property
    def verify_key(self) -> VerifyKey:
        """Clé publique de signature, à publier."""
        return self._verify_key

    @property
    def signing_key(self) -> SigningKey:
        """Clé privée de signature. Ne doit jamais quitter le processus."""
        return self._signing_key

    @property
    def private_key(self) -> PrivateKey:
        """Clé privée X25519 dérivée, pour le déchiffrement."""
        return self._curve_private

    @property
    def public_key(self) -> PublicKey:
        """Clé publique X25519 dérivée, pour le chiffrement par les pairs."""
        return self._curve_private.public_key

    @property
    def fingerprint(self) -> str:
        """
        Empreinte lisible de la clé publique, destinée à la vérification orale.

        SHA-256 tronqué à 128 bits, présenté par groupes de quatre caractères :
        comparable à voix haute en une vingtaine de secondes.
        """
        return fingerprint_of(self.peer_id)

    # ---------------------------------------------------------------- usages

    def sign(self, payload: bytes) -> bytes:
        """Signe des octets et retourne la signature détachée (64 octets)."""
        return self._signing_key.sign(payload).signature

    def export(self, path: Path, passphrase: str, keystore: KeyStore) -> None:
        """Exporte l'identité scellée vers un fichier destiné au transport."""
        key = keystore.derive(passphrase)
        path = Path(path)
        path.write_bytes(seal(bytes(self._signing_key), key))
        _restrict(path)

    @classmethod
    def import_from(cls, path: Path, passphrase: str, keystore: KeyStore,
                    keyfile: Path | None = None) -> "Identity":
        """Importe une identité depuis un fichier scellé."""
        try:
            raw = unseal(Path(path).read_bytes(), keystore.derive(passphrase))
        except KeyStoreError as exc:
            raise IdentityError("Import impossible : phrase secrète incorrecte ou fichier altéré.") from exc
        return cls(SigningKey(raw), keyfile)

    def __repr__(self) -> str:  # pragma: no cover - confort de débogage
        return f"<Identity {self.peer_id[:16]}…>"


# ------------------------------------------------------------------ fonctions

def verify_signature(peer_id: str, payload: bytes, signature: bytes) -> bool:
    """
    Vérifie une signature Ed25519 à partir de l'identifiant hexadécimal du pair.

    Retourne False en cas de signature invalide ou d'identifiant malformé ;
    ne lève jamais, afin que l'appelant traite tous les rejets de façon uniforme.
    """
    try:
        VerifyKey(bytes.fromhex(peer_id)).verify(payload, signature)
        return True
    except (BadSignatureError, ValueError, TypeError):
        return False


def curve_public_key(peer_id: str) -> PublicKey:
    """Dérive la clé publique X25519 d'un pair depuis son identifiant Ed25519."""
    try:
        return VerifyKey(bytes.fromhex(peer_id)).to_curve25519_public_key()
    except Exception as exc:
        # Un identifiant peut être hexadécimal et bien dimensionné sans être un
        # point valide de la courbe : libsodium remonte alors une erreur brute
        # qu'il faut convertir en erreur du domaine.
        raise IdentityError(f"Identifiant de pair invalide : {peer_id[:24]}…") from exc


def fingerprint_of(peer_id: str) -> str:
    """Empreinte lisible d'un identifiant de pair, pour vérification hors-bande."""
    digest = hashlib.sha256(bytes.fromhex(peer_id)).hexdigest()[:32].upper()
    return " ".join(digest[i:i + 4] for i in range(0, 32, 4))
