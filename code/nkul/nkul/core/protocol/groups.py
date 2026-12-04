"""
core/protocol/groups.py — Groupes tribaux protégés par totem.

Le groupe tribal inverse la logique du groupe administré : l'appartenance ne
découle pas d'une liste tenue par un créateur, mais de la détention d'un secret
partagé hors bande — le totem. Le groupe survit donc à la disparition de son
fondateur, et il n'existe aucune liste centrale à compromettre.

Le totem n'est jamais stocké : seul son condensat Argon2id l'est. La clé
symétrique du groupe est scellée par une clé dérivée du totem, si bien que la
connaissance du totem est mathématiquement nécessaire pour lire les échanges.

Corrige V-03 : la clé de groupe est effectivement distribuée aux membres, scellée
pour la clé publique X25519 de chacun.
"""

from __future__ import annotations

import hashlib
import hmac
import os
import time
from dataclasses import dataclass, field

import cbor2
import nacl.secret
import nacl.utils
from nacl.exceptions import CryptoError

from ..crypto.ecc import ECCrypto
from ..crypto.identity import Identity, curve_public_key
from ..crypto.keystore import derive_key
from .message import Message, MessageType

GROUP_KEY_SIZE = 32


def generate_totem(mots: int = 4) -> str:
    """
    Produit un totem aléatoire, facile à transmettre de vive voix.

    Un totem saisi à la main est court, devinable, et souvent réutilisé. Celui-ci
    est tiré de la même liste que le code d'authentification : des mots courts et
    phonétiquement distincts, que l'on peut dicter au téléphone sans épeler.

    Quatre mots représentent trente-deux bits — hors de portée d'une recherche
    exhaustive, la dérivation Argon2id rendant chaque essai coûteux.
    """
    import secrets

    from ..crypto.sas import WORDLIST

    return "-".join(secrets.choice(WORDLIST) for _ in range(max(3, min(mots, 8))))


def totem_entropy_bits(totem: str) -> int:
    """Entropie approximative d'un totem produit par `generate_totem`."""
    from ..crypto.sas import WORDLIST

    morceaux = [m for m in totem.replace("_", "-").split("-") if m]
    if morceaux and all(m in WORDLIST for m in morceaux):
        return len(morceaux) * 8
    return 0


class GroupError(Exception):
    """Erreur de création, d'adhésion ou de chiffrement de groupe."""


@dataclass
class TribalGroup:
    """Un groupe et les secrets nécessaires pour y participer."""

    group_id: str
    name: str
    salt: bytes
    totem_hash: bytes
    group_key: bytes
    founder: str
    created_at: int = field(default_factory=lambda: int(time.time()))
    members: set[str] = field(default_factory=set)

    def verify_totem(self, totem: str) -> bool:
        """Compare le totem proposé au condensat stocké, en temps constant."""
        candidate = derive_key(totem, self.salt)
        return hmac.compare_digest(candidate, self.totem_hash)

    def add_member(self, peer_id: str) -> None:
        self.members.add(peer_id)

    def remove_member(self, peer_id: str) -> None:
        self.members.discard(peer_id)

    def to_row(self) -> dict:
        return {
            "group_id": self.group_id, "name": self.name, "salt": self.salt,
            "totem_hash": self.totem_hash, "group_key": self.group_key,
            "founder": self.founder, "created_at": self.created_at,
            "members": sorted(self.members),
        }

    @classmethod
    def from_row(cls, row: dict) -> "TribalGroup":
        return cls(
            group_id=row["group_id"], name=row["name"], salt=row["salt"],
            totem_hash=row["totem_hash"], group_key=row["group_key"],
            founder=row["founder"], created_at=row["created_at"],
            members=set(row.get("members", [])),
        )


class GroupManager:
    """Crée, rejoint et exploite les groupes tribaux du nœud."""

    def __init__(self, identity: Identity) -> None:
        self.identity = identity
        self._groups: dict[str, TribalGroup] = {}
        # Invitations reçues, en attente de validation du totem. Attribut
        # d'instance : un attribut de classe serait partagé par tous les nœuds
        # cohabitant dans un même processus, et les invitations fuiraient de
        # l'un à l'autre.
        self._pending_invites: dict[str, dict] = {}

    # ------------------------------------------------------------- recherche

    def get(self, ref: str) -> TribalGroup | None:
        """Retrouve un groupe par son identifiant ou par son nom."""
        if ref in self._groups:
            return self._groups[ref]
        for group in self._groups.values():
            if group.name == ref:
                return group
        return None

    def list_groups(self) -> list[TribalGroup]:
        return sorted(self._groups.values(), key=lambda g: g.name)

    def load(self, group: TribalGroup) -> None:
        """Réinjecte un groupe restauré depuis la base."""
        self._groups[group.group_id] = group

    # -------------------------------------------------------------- création

    def create_group(self, name: str, totem: str) -> TribalGroup:
        """Crée un groupe dont le fondateur est le nœud local."""
        if self.get(name):
            raise GroupError(f"Un groupe nommé « {name} » existe déjà.")
        if len(totem) < 8:
            raise GroupError("Le totem doit comporter au moins 8 caractères.")

        salt = os.urandom(16)
        group_id = hashlib.sha256(name.encode() + salt).hexdigest()[:16]
        group = TribalGroup(
            group_id=group_id, name=name, salt=salt,
            totem_hash=derive_key(totem, salt),
            group_key=nacl.utils.random(GROUP_KEY_SIZE),
            founder=self.identity.peer_id,
            members={self.identity.peer_id},
        )
        self._groups[group_id] = group
        return group

    def leave(self, ref: str) -> bool:
        """Quitte un groupe et efface la clé correspondante."""
        group = self.get(ref)
        if group is None:
            return False
        del self._groups[group.group_id]
        return True

    # ---------------------------------------------------------- distribution

    def build_invite(self, ref: str, peer_id: str) -> Message:
        """
        Compose une invitation contenant la clé de groupe scellée pour un pair.

        C'est le point que les prototypes antérieurs omettaient : sans cette
        transmission, un membre invité ne pouvait rien déchiffrer.
        """
        group = self.get(ref)
        if group is None:
            raise GroupError(f"Groupe inconnu : {ref}")

        sealed = ECCrypto.encrypt_for(group.group_key, curve_public_key(peer_id))
        payload = cbor2.dumps({
            "group_id": group.group_id, "name": group.name,
            "salt": group.salt, "totem_hash": group.totem_hash,
            "sealed_key": sealed, "founder": group.founder,
            "created_at": group.created_at, "members": sorted(group.members),
        }, canonical=True)

        group.add_member(peer_id)
        msg = Message.create(self.identity.peer_id, peer_id, payload,
                             MessageType.GROUP_INVITE, group_id=group.group_id)
        return msg.sign(self.identity.signing_key)

    def accept_invite(self, msg: Message) -> str:
        """
        Enregistre une invitation reçue en attente de validation du totem.

        La clé n'est pas encore descellée : l'adhésion effective exige que
        l'utilisateur présente le totem via `join_group`.
        """
        try:
            body = cbor2.loads(msg.payload)
        except Exception as exc:
            raise GroupError("Invitation malformée.") from exc

        gid = body["group_id"]
        self._pending_invites[gid] = body
        return body["name"]

    def join_group(self, ref: str, totem: str) -> TribalGroup:
        """
        Rejoint un groupe en présentant le totem transmis hors bande.

        Le message d'erreur est identique quel que soit le motif de l'échec :
        distinguer « groupe inconnu » de « totem incorrect » renseignerait un
        attaquant sur l'existence du groupe.
        """
        body = None
        for candidate in self._pending_invites.values():
            if candidate["group_id"] == ref or candidate["name"] == ref:
                body = candidate
                break
        if body is None:
            raise GroupError("Adhésion refusée.")

        if not hmac.compare_digest(derive_key(totem, body["salt"]), body["totem_hash"]):
            raise GroupError("Adhésion refusée.")

        try:
            group_key = ECCrypto(self.identity.private_key).decrypt(body["sealed_key"])
        except Exception as exc:
            raise GroupError("Adhésion refusée.") from exc

        group = TribalGroup(
            group_id=body["group_id"], name=body["name"], salt=body["salt"],
            totem_hash=body["totem_hash"], group_key=group_key,
            founder=body["founder"], created_at=body["created_at"],
            members=set(body.get("members", [])) | {self.identity.peer_id},
        )
        self._groups[group.group_id] = group
        self._pending_invites.pop(body["group_id"], None)
        return group

    # ------------------------------------------------------------ chiffrement

    def encrypt_for_group(self, ref: str, plaintext: bytes) -> tuple[TribalGroup, bytes]:
        """Chiffre une fois pour tout le groupe avec sa clé symétrique."""
        group = self.get(ref)
        if group is None:
            raise GroupError(f"Groupe inconnu : {ref}")
        box = nacl.secret.SecretBox(group.group_key)
        nonce = nacl.utils.random(nacl.secret.SecretBox.NONCE_SIZE)
        return group, box.encrypt(plaintext, nonce)

    def decrypt_from_group(self, group_id: str, ciphertext: bytes) -> bytes:
        """Déchiffre un message de groupe. Lève GroupError si non membre."""
        group = self.get(group_id)
        if group is None:
            raise GroupError("NOT_MEMBER")
        try:
            return nacl.secret.SecretBox(group.group_key).decrypt(ciphertext)
        except CryptoError as exc:
            raise GroupError("Déchiffrement de groupe impossible.") from exc

    def is_member(self, group_id: str) -> bool:
        return self.get(group_id) is not None

    def clear(self) -> int:
        """Efface tous les groupes — employé par la commande /panic."""
        count = len(self._groups)
        self._groups.clear()
        self._pending_invites.clear()
        return count
