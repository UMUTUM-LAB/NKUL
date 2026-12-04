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

PROTOCOL_VERSION = 3
LEGACY_VERSION = 2      # enveloppes d'avant l'expéditeur scellé, encore lues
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
    CALL_OFFER = "call_offer"    # proposition d'appel : adresses et port média
    CALL_ANSWER = "call_answer"  # acceptation ou refus d'un appel
    CALL_END = "call_end"        # raccrochage
    CALL_RINGING = "call_ringing"  # accusé de sonnerie (17.11) : « ça sonne chez moi »
    RELAY = "relay"        # cellule en oignon à faire suivre
    COVER = "cover"        # trafic de couverture, ignoré à la réception
    PARTAGE = "partage"    # partage par lien : requêtes et fragments de l'essaim
    MEDIA = "media"        # flux d'appel relayé par la messagerie, quand l'UDP ne passe pas
    RELAIS = "relais"      # adresse cachée : inscription auprès d'un relais, trames à faire suivre
    MAILLE = "maille"      # réseau de proche en proche (Bluetooth) : trame à propager
    CLIQUET_RAZ = "cliquet_raz"  # sessions à cliquet désaccordées : on repart de zéro (17.11)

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
    # Adresse à laquelle l'émetteur peut être joint, annoncée à l'intérieur du
    # sceau. Sans elle, un correspondant qui nous découvre ne peut pas nous
    # répondre : l'origine d'une connexion entrante est un port éphémère, sur
    # lequel rien n'écoute.
    advertised_endpoint: str | None = None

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
    # Enveloppe scellée : opaque tant que le destinataire ne l'a pas ouverte.
    sealed: bytes = b""
    ouverte: bool = True      # faux tant que le sceau n'a pas été levé
    _depuis_file_locale: bool = False   # relu depuis la file hors-ligne, non du réseau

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

    def inner_bytes(self) -> bytes:
        """
        Corps interne canonique — ce qui est signé, puis scellé.

        Il porte tout ce qui identifie l'échange : expéditeur, destinataire,
        nature et contenu. Rien de cela ne doit rester lisible à l'extérieur.
        """
        h = self.header
        return cbor2.dumps({
            "ep": h.advertised_endpoint,
            "gid": h.group_id,
            "pld": self.payload,
            "rcp": h.recipient,
            "snd": h.sender,
            "typ": h.msg_type.value,
        }, canonical=True)

    def contenu_signe(self) -> bytes:
        """Octets sur lesquels vérifier la signature d'un message reçu."""
        brut = getattr(self, "_interne_brut", None)
        return brut if brut is not None else self.inner_bytes()

    def outer_bytes(self) -> bytes:
        """
        En-tête public — le strict nécessaire pour trier avant déchiffrement.

        Fraîcheur, identifiant et preuve de travail : de quoi rejeter un message
        périmé, rejoué ou sans effort, sans rien apprendre de ses interlocuteurs.
        """
        h = self.header
        return cbor2.dumps({
            "mid": h.message_id,
            "pow": h.pow_nonce,
            "ts": h.timestamp,
            "ttl": h.ttl,
            "v": h.version,
        }, canonical=True)

    def digest_source(self) -> bytes:
        """
        Séquence servant de base au calcul de la preuve de travail.

        Elle ne peut porter que sur des champs publics : la preuve doit être
        vérifiable **avant** d'ouvrir le sceau, sans quoi elle ne protégerait
        plus de rien — un attaquant obligerait le nœud à déchiffrer avant de
        pouvoir rejeter.

        Le condensat du sceau y figure : la preuve est ainsi liée au contenu, et
        ne peut pas être réutilisée pour un autre message.
        """
        import hashlib

        h = self.header
        empreinte = hashlib.sha256(self.sealed or self.payload).digest()
        return f"{h.message_id}{h.timestamp}".encode("utf-8") + empreinte

    # ------------------------------------------------------------ signature

    def sign(self, signing_key) -> "Message":
        """
        Appose la signature Ed25519 sur le corps interne. Retourne self.

        La signature a migré à l'intérieur du sceau : laissée dehors, elle
        identifiait l'expéditeur aussi sûrement que son nom — n'importe qui
        pouvait l'essayer contre les clés publiques qu'il connaît.
        """
        self.signature = signing_key.sign(self.inner_bytes()).signature
        return self

    # ---------------------------------------------------- expéditeur scellé

    def seal(self, recipient_curve_key) -> "Message":
        """
        Scelle l'identité, la nature et le contenu pour le seul destinataire.

        Le scellement emploie une clé éphémère détruite aussitôt : le
        destinataire ouvre avec sa clé statique, sans avoir besoin de savoir
        qui écrit — ce qui est précisément le point, puisqu'il l'ignore encore.
        """
        from nacl.public import SealedBox

        if not self.signature:
            raise ProtocolError("Sceller une enveloppe non signée n'a pas de sens.")
        corps = cbor2.dumps({"b": self.inner_bytes(), "s": self.signature},
                            canonical=True)
        self.sealed = SealedBox(recipient_curve_key).encrypt(corps)
        return self

    def unseal(self, private_key) -> "Message":
        """
        Ouvre le sceau et renseigne l'en-tête. Retourne self.

        Tant que le sceau n'est pas levé, l'enveloppe ne porte ni expéditeur ni
        destinataire : `ouverte` dit si l'on peut s'y fier.
        """
        from nacl.exceptions import CryptoError
        from nacl.public import SealedBox

        if self.ouverte:
            return self
        try:
            clair = SealedBox(private_key).decrypt(self.sealed)
            enveloppe = cbor2.loads(clair)
            # Octets EXACTS que l'émetteur a signés. La signature est vérifiée
            # sur eux, et non sur une reconstruction à partir des champs lus :
            # une reconstruction ignore les champs ajoutés par une version plus
            # récente, et un message légitime était alors rejeté en silence.
            self._interne_brut = bytes(enveloppe["b"])
            interne = cbor2.loads(enveloppe["b"])
            signature = enveloppe["s"]
        except (CryptoError, KeyError, Exception) as exc:
            raise ProtocolError(
                "Sceau impossible à ouvrir : message destiné à un autre, "
                "ou altéré.") from exc

        for requis in ("snd", "rcp", "typ", "pld"):
            if requis not in interne:
                raise ProtocolError(f"Champ interne manquant : {requis}")

        msg_type = MessageType.parse(interne["typ"])
        if msg_type is None:
            raise ProtocolError(f"Type de message inconnu : {interne['typ']!r}")
        if not isinstance(interne["pld"], bytes):
            raise ProtocolError("Charge utile de type incorrect.")

        self.header.sender = str(interne["snd"])
        self.header.recipient = str(interne["rcp"])
        self.header.msg_type = msg_type
        self.header.group_id = interne.get("gid")
        annonce = interne.get("ep")
        self.header.advertised_endpoint = (
            str(annonce) if isinstance(annonce, str) and ":" in annonce else None)
        self.payload = interne["pld"]
        self.signature = signature if isinstance(signature, bytes) else b""
        self.ouverte = True
        return self

    # ---------------------------------------------------- (dé)sérialisation

    def to_bytes(self) -> bytes:
        """
        Sérialise l'enveloppe pour émission.

        En version 3, seul l'en-tête public accompagne le sceau : un observateur
        n'y lit que l'identifiant, l'horodatage et la preuve de travail.
        """
        if not self.signature:
            brut = getattr(self, "_brut", None)
            if brut is not None and not getattr(self, "ouverte", True):
                return brut              # enveloppe scellée relue : elle part comme elle est venue
            raise ProtocolError("Enveloppe non signée : appeler sign() avant to_bytes().")
        if self.header.version >= PROTOCOL_VERSION:
            if not self.sealed:
                # Scellement automatique : la clé du destinataire se dérive de
                # son identifiant, déjà présent dans l'en-tête. Exiger un appel
                # explicite n'apportait rien qu'un oubli possible — et une
                # enveloppe émise sans sceau annulerait toute la protection.
                from ..crypto.identity import curve_public_key
                self.seal(curve_public_key(self.header.recipient))
            return cbor2.dumps({"h": self.outer_bytes(), "seal": self.sealed},
                               canonical=True)
        # Format hérité, conservé pour lire ce qui a été émis avant la bascule.
        return cbor2.dumps({"body": self.body_bytes(), "sig": self.signature},
                           canonical=True)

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

        if not isinstance(container, dict):
            raise ProtocolError("Structure d'enveloppe invalide.")

        if "seal" in container:
            message = cls._from_sealed(container)
            message._brut = raw          # réémission telle quelle (file hors ligne ancienne)
            return message

        if "body" not in container or "sig" not in container:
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

        return cls(header=header, payload=payload, signature=signature,
                   ouverte=True)

    @classmethod
    def _from_sealed(cls, container: dict) -> "Message":
        """
        Décode une enveloppe scellée : en-tête public seul.

        L'expéditeur, le destinataire et la nature du message restent inconnus
        tant que `unseal` n'a pas été appelé — c'est tout l'objet du dispositif.
        """
        entete, sceau = container.get("h"), container.get("seal")
        if not isinstance(entete, bytes) or not isinstance(sceau, bytes):
            raise ProtocolError("En-tête ou sceau de type incorrect.")
        try:
            public = cbor2.loads(entete)
        except Exception as exc:
            raise ProtocolError("En-tête public illisible.") from exc
        if not isinstance(public, dict):
            raise ProtocolError("En-tête public invalide.")

        for requis in ("v", "mid", "ts", "ttl"):
            if requis not in public:
                raise ProtocolError(f"Champ public manquant : {requis}")
        try:
            header = MessageHeader(
                sender="", recipient="",
                version=int(public["v"]),
                message_id=str(public["mid"]),
                timestamp=int(public["ts"]),
                ttl=int(public["ttl"]),
                pow_nonce=int(public.get("pow", 0)),
            )
        except (TypeError, ValueError) as exc:
            raise ProtocolError("Champ public de type incorrect.") from exc

        return cls(header=header, sealed=sceau, ouverte=False)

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
