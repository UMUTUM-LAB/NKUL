"""
core/crypto/ecc.py — Chiffrement asymétrique sur courbe elliptique.

SealedBox combine un échange Diffie-Hellman éphémère X25519 et un chiffrement
authentifié XSalsa20-Poly1305 : confidentialité et intégrité en une opération.

Point de vigilance majeur : SealedBox n'authentifie pas l'expéditeur. C'est la
signature Ed25519 apposée sur l'enveloppe complète qui remplit ce rôle (V-02).
Employer SealedBox seul laisserait la porte ouverte à l'usurpation d'identité.
"""

from __future__ import annotations

from nacl.exceptions import CryptoError
from nacl.public import Box, PrivateKey, PublicKey, SealedBox


class DecryptionError(Exception):
    """Le déchiffrement a échoué : mauvaise clé, ou contenu altéré."""


class ECCrypto:
    """
    Enveloppe une paire de clés X25519 et expose les opérations de chiffrement.

    Une instance représente soit l'identité de chiffrement du nœud, soit une clé
    de session éphémère dédiée à un correspondant.
    """

    def __init__(self, private_key: PrivateKey | None = None) -> None:
        self._private_key = private_key if private_key is not None else PrivateKey.generate()

    @property
    def private_key(self) -> PrivateKey:
        return self._private_key

    @property
    def public_key(self) -> PublicKey:
        return self._private_key.public_key

    @property
    def public_bytes(self) -> bytes:
        """Clé publique sérialisée, transmissible sur le réseau."""
        return bytes(self._private_key.public_key)

    # ----------------------------------------------------------- chiffrement

    @staticmethod
    def encrypt_for(plaintext: bytes, recipient_public: PublicKey) -> bytes:
        """
        Chiffre pour un destinataire donné, sans authentifier l'expéditeur.

        Une clé éphémère est générée par SealedBox à chaque appel puis détruite :
        deux chiffrements du même texte pour le même destinataire produisent des
        résultats différents et non corrélables.
        """
        return SealedBox(recipient_public).encrypt(plaintext)

    def decrypt(self, ciphertext: bytes) -> bytes:
        """
        Déchiffre avec la clé privée locale.

        Lève DecryptionError si le contenu a été altéré ou s'il ne nous était pas
        destiné : le MAC est vérifié avant toute restitution, jamais de contenu
        partiel.
        """
        try:
            return SealedBox(self._private_key).decrypt(ciphertext)
        except CryptoError as exc:
            raise DecryptionError("Déchiffrement impossible : contenu altéré ou destinataire incorrect.") from exc

    # ------------------------------------------------- canal bidirectionnel

    def box_with(self, peer_public: PublicKey) -> Box:
        """Établit un canal symétrique dérivé du secret partagé avec un pair."""
        return Box(self._private_key, peer_public)

    def shared_secret(self, peer_public: PublicKey) -> bytes:
        """Secret partagé X25519 brut, utilisable comme clé symétrique."""
        return bytes(Box(self._private_key, peer_public))

    def __repr__(self) -> str:  # pragma: no cover
        return f"<ECCrypto {self.public_bytes.hex()[:16]}…>"
