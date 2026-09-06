"""Socle cryptographique : identité Ed25519, chiffrement X25519, sessions éphémères."""

from .ecc import DecryptionError, ECCrypto
from .identity import (
    Identity, IdentityError, curve_public_key, fingerprint_of, verify_signature,
)
from .keystore import KeyStore, KeyStoreError, derive_key, fernet_key_from, kdf_name, seal, unseal
from .session import SessionKey, SessionManager

__all__ = ["ECCrypto", "DecryptionError", "Identity", "IdentityError",
           "curve_public_key", "fingerprint_of", "verify_signature",
           "KeyStore", "KeyStoreError", "derive_key", "fernet_key_from",
           "kdf_name", "seal", "unseal", "SessionKey", "SessionManager"]
