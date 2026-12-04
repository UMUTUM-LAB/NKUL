"""Protocole applicatif : enveloppe CBOR signée, validation, authentification, groupes."""

from .groups import (
    GroupError, GroupManager, TribalGroup, generate_totem, totem_entropy_bits,
)
from .handshake import Handshake, HandshakeError
from .message import (
    DEFAULT_TTL, MAX_MESSAGE_SIZE, PROTOCOL_VERSION,
    Message, MessageHeader, MessageType, ProtocolError,
)
from .validator import MessageValidator, REJECTIONS, ValidationResult, reject

__all__ = ["Message", "MessageHeader", "MessageType", "ProtocolError",
           "PROTOCOL_VERSION", "DEFAULT_TTL", "MAX_MESSAGE_SIZE",
           "MessageValidator", "ValidationResult", "reject", "REJECTIONS",
           "Handshake", "HandshakeError",
           "GroupManager", "TribalGroup", "GroupError",
           "generate_totem", "totem_entropy_bits"]
