"""
core/protocol/message.py — Enveloppe applicative et encodage CBOR canonique.

L'enveloppe sépare un en-tête lisible sans déchiffrement et une charge utile
chiffrée. Cette séparation permet de router, contrôler la fraîcheur et rejeter un
message avant toute opération cryptographique coûteuse.

L'encodage est canonique (RFC 8949 §4.2) : clés triées, entiers de longueur
minimale. Sans cette propriété, deux sérialisations du même contenu produiraient
des signatures différentes et la signature deviendrait malléable.
"""

from __future__ import annotations

import time
import uuid
from dataclasses import dataclass, field
from enum import Enum

import cbor2

PROTOCOL_VERSION = 2
DEFAULT_TTL = 3600
MAX_MESSAGE_SIZE = 1_048_576  # 1 Mio


class MessageType(str, Enum):
    """Types de messages du protocole (dossier §26)."""

    TEXT = "text"
    FILE = "file"
    GROUP = "group"
    HANDSHAKE_INIT = "handshake_init"
    HANDSHAKE_RESP = "handshake_resp"
    ACK = "ack"
    PING = "ping"
    PONG = "pong"
    KEY_OFFER = "key_offer"
    GROUP_INVITE = "group_invite"
    FILE_CHUNK = "file_chunk"    # fragment de fichier
    FILE_REPLY = "file_reply"    # acceptation ou refus d'une offre
    RELAY = "relay"        # cellule en oignon à faire suivre
    COVER = "cover"        # trafic de couverture, ignoré à la réception

    @classmethod
    def parse(cls, value: str) -> "MessageType | None":
        try:
            return cls(value)
        except ValueError:
            return None


class ProtocolError(Exception):
    """Enveloppe malformée, illisible ou non conforme au protocole."""


@dataclass
class MessageHeader:
    """En-tête de routage, transmis en clair et couvert par la signature."""

    sender: str
    recipient: str
    msg_type: MessageType = MessageType.TEXT
    version: int = PROTOCOL_VERSION
    message_id: str = field(default_factory=lambda: str(uuid.uuid4()))
    timestamp: int = field(default_factory=lambda: int(time.time()))
    ttl: int = DEFAULT_TTL
    group_id: str | None = None
    pow_nonce: int = 0

    def expires_at(self) -> int:
        return self.timestamp + self.ttl

    def is_expired(self, now: int | None = None) -> bool:
        return (now if now is not None else int(time.time())) > self.expires_at()


@dataclass
class Message:
    """
    Enveloppe complète : en-tête, charge utile chiffrée et signature détachée.

    La signature couvre le corps CBOR entier — en-tête et charge utile réunis.
    Modifier un seul octet de l'un ou de l'autre l'invalide.
    """

    header: MessageHeader
    payload: bytes = b""
    signature: bytes = b""

    # --------------------------------------------------------------- création

    @classmethod
    def create(cls, sender: str, recipient: str, payload: bytes,
               msg_type: MessageType = MessageType.TEXT,
               group_id: str | None = None, ttl: int = DEFAULT_TTL) -> "Message":
        """Compose une enveloppe non encore signée."""
        return cls(
            header=MessageHeader(
                sender=sender, recipient=recipient, msg_type=msg_type,
                group_id=group_id, ttl=ttl,
            ),
            payload=payload,
        )

    # ------------------------------------------------------------ canonique

    def body_bytes(self) -> bytes:
        """
        Corps CBOR canonique : c'est exactement cette séquence qui est signée.

        `canonical=True` impose le tri des clés et la représentation minimale des
        entiers, garantissant qu'un même contenu produit toujours les mêmes octets.
        """
        h = self.header
        return cbor2.dumps({
            "gid": h.group_id,
            "mid": h.message_id,
            "pld": self.payload,
            "pow": h.pow_nonce,
            "rcp": h.recipient,
            "snd": h.sender,
            "ts": h.timestamp,
            "ttl": h.ttl,
            "typ": h.msg_type.value,
            "v": h.version,
        }, canonical=True)

    def digest_source(self) -> bytes:
        """Séquence servant de base au calcul de la preuve de travail."""
        h = self.header
        return f"{h.message_id}{h.sender}{h.recipient}{h.timestamp}".encode("utf-8")

    # ------------------------------------------------------------ signature

    def sign(self, signing_key) -> "Message":
        """Appose la signature Ed25519 sur le corps canonique. Retourne self."""
        self.signature = signing_key.sign(self.body_bytes()).signature
        return self

    # ---------------------------------------------------- (dé)sérialisation

    def to_bytes(self) -> bytes:
        """Sérialise l'enveloppe complète pour émission sur le réseau."""
        if not self.signature:
            raise ProtocolError("Enveloppe non signée : appeler sign() avant to_bytes().")
        return cbor2.dumps({"body": self.body_bytes(), "sig": self.signature}, canonical=True)

    @classmethod
    def from_bytes(cls, raw: bytes) -> "Message":
        """
        Décode une enveloppe reçue, sans vérifier la signature.

        La vérification relève de MessageValidator : le décodage doit rester une
        opération purement syntaxique afin que l'appelant maîtrise l'ordre des
        contrôles, du moins coûteux au plus coûteux.
        """
        if len(raw) > MAX_MESSAGE_SIZE:
            raise ProtocolError("Enveloppe supérieure à la taille maximale admise.")
        try:
            container = cbor2.loads(raw)
        except Exception as exc:
            raise ProtocolError("Décodage CBOR impossible.") from exc

        if not isinstance(container, dict) or "body" not in container or "sig" not in container:
            raise ProtocolError("Structure d'enveloppe invalide.")

        body_raw, signature = container["body"], container["sig"]
        if not isinstance(body_raw, bytes) or not isinstance(signature, bytes):
            raise ProtocolError("Corps ou signature de type incorrect.")

        try:
            body = cbor2.loads(body_raw)
        except Exception as exc:
            raise ProtocolError("Corps CBOR illisible.") from exc
        if not isinstance(body, dict):
            raise ProtocolError("Corps d'enveloppe invalide.")

        for required in ("v", "mid", "ts", "ttl", "typ", "snd", "rcp", "pld"):
            if required not in body:
                raise ProtocolError(f"Champ obligatoire manquant : {required}")

        msg_type = MessageType.parse(body["typ"])
        if msg_type is None:
            raise ProtocolError(f"Type de message inconnu : {body['typ']!r}")

        try:
            header = MessageHeader(
                sender=str(body["snd"]),
                recipient=str(body["rcp"]),
                msg_type=msg_type,
                version=int(body["v"]),
                message_id=str(body["mid"]),
                timestamp=int(body["ts"]),
                ttl=int(body["ttl"]),
                group_id=body.get("gid"),
                pow_nonce=int(body.get("pow", 0)),
            )
        except (TypeError, ValueError) as exc:
            raise ProtocolError("Champ d'en-tête de type incorrect.") from exc

        payload = body["pld"]
        if not isinstance(payload, bytes):
            raise ProtocolError("Charge utile de type incorrect.")

        return cls(header=header, payload=payload, signature=signature)

    # ------------------------------------------------------------- confort

    @property
    def message_id(self) -> str:
        return self.header.message_id

    @property
    def sender(self) -> str:
        return self.header.sender

    @property
    def msg_type(self) -> MessageType:
        return self.header.msg_type

    def __repr__(self) -> str:  # pragma: no cover
        return (f"<Message {self.header.msg_type.value} "
                f"{self.header.sender[:8]}…→{self.header.recipient[:8]}… "
                f"{self.header.message_id[:8]}>")
