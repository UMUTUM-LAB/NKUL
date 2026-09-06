"""
core/network/registry.py — Registre en mémoire des pairs connus.

Le registre distingue trois qualités de relation, qu'il ne faut pas confondre :
  · découvert     — une annonce a été reçue, rien n'est prouvé ;
  · authentifié   — le pair a prouvé détenir la clé privée annoncée ;
  · approuvé      — l'utilisateur a comparé l'empreinte hors bande.

Les deux premières sont des propriétés cryptographiques automatiques ; la
troisième est une décision humaine que le protocole ne peut pas prendre.
"""

from __future__ import annotations

import time
from dataclasses import dataclass, field

from ..crypto.identity import fingerprint_of

ALIVE_TIMEOUT = 180  # secondes sans signe de vie avant de considérer un pair hors-ligne


@dataclass
class Peer:
    """Fiche d'un correspondant."""

    peer_id: str
    endpoint: str | None = None
    alias: str | None = None
    onion_address: str | None = None
    source: str = "inconnu"          # lan | dht | ipfs | manuel | entrant
    first_seen: float = field(default_factory=time.time)
    last_seen: float = field(default_factory=time.time)
    latency_ms: float | None = None
    authenticated: bool = False
    trusted: bool = False
    blocked: bool = False
    reputation: float = 0.0

    @property
    def short(self) -> str:
        return self.peer_id[:16] + "…"

    @property
    def label(self) -> str:
        """Nom affiché : l'alias s'il existe, sinon l'identifiant abrégé."""
        return self.alias or self.short

    @property
    def fingerprint(self) -> str:
        return fingerprint_of(self.peer_id)

    def is_alive(self, timeout: int = ALIVE_TIMEOUT) -> bool:
        return (time.time() - self.last_seen) < timeout

    def touch(self) -> None:
        self.last_seen = time.time()

    def state(self) -> str:
        if self.blocked:
            return "bloqué"
        if not self.is_alive():
            return "hors-ligne"
        if self.trusted:
            return "approuvé"
        if self.authenticated:
            return "authentifié"
        return "découvert"


class PeerRegistry:
    """Index des pairs, adressables par identifiant, alias ou préfixe."""

    def __init__(self) -> None:
        self._peers: dict[str, Peer] = {}

    # ------------------------------------------------------------ résolution

    def resolve(self, ref: str) -> Peer | None:
        """
        Retrouve un pair par alias, identifiant complet ou préfixe non ambigu.

        Le préfixe évite d'avoir à saisir 64 caractères hexadécimaux ; il n'est
        accepté que s'il désigne un pair unique.
        """
        if not ref:
            return None
        if ref in self._peers:
            return self._peers[ref]
        for peer in self._peers.values():
            if peer.alias == ref:
                return peer
        if len(ref) >= 6:
            matches = [p for p in self._peers.values() if p.peer_id.startswith(ref)]
            if len(matches) == 1:
                return matches[0]
        return None

    def get(self, peer_id: str) -> Peer | None:
        return self._peers.get(peer_id)

    # -------------------------------------------------------------- écriture

    def add(self, peer_id: str, *, endpoint: str | None = None, source: str | None = None,
            alias: str | None = None, onion_address: str | None = None) -> Peer:
        """Ajoute ou actualise un pair. Retourne la fiche à jour."""
        peer = self._peers.get(peer_id)
        if peer is None:
            peer = Peer(peer_id=peer_id, endpoint=endpoint,
                        source=source or "inconnu", alias=alias,
                        onion_address=onion_address)
            self._peers[peer_id] = peer
            return peer

        if endpoint:
            peer.endpoint = endpoint
        if source:
            peer.source = source
        if alias is not None:
            peer.alias = alias
        if onion_address:
            peer.onion_address = onion_address
        peer.touch()
        return peer

    def remove(self, peer_id: str) -> bool:
        return self._peers.pop(peer_id, None) is not None

    def set_alias(self, peer_id: str, alias: str | None) -> bool:
        peer = self._peers.get(peer_id)
        if peer is None:
            return False
        if alias:
            for other in self._peers.values():
                if other.alias == alias and other.peer_id != peer_id:
                    other.alias = None
        peer.alias = alias
        return True

    # -------------------------------------------------------------- lecture

    def all(self) -> list[Peer]:
        return sorted(self._peers.values(), key=lambda p: p.last_seen, reverse=True)

    def alive(self) -> list[Peer]:
        return [p for p in self.all() if p.is_alive() and not p.blocked]

    def blocked(self) -> list[Peer]:
        return [p for p in self.all() if p.blocked]

    def contacts(self) -> list[Peer]:
        return sorted((p for p in self._peers.values() if p.alias), key=lambda p: p.alias)

    def with_endpoint(self) -> list[Peer]:
        return [p for p in self.all() if p.endpoint and not p.blocked]

    def forget_stale(self, days: int = 30) -> int:
        """Oublie les pairs sans signe de vie depuis longtemps."""
        cutoff = time.time() - days * 86400
        stale = [pid for pid, p in self._peers.items()
                 if p.last_seen < cutoff and not p.trusted and not p.alias]
        for pid in stale:
            del self._peers[pid]
        return len(stale)

    def __len__(self) -> int:
        return len(self._peers)

    def __contains__(self, peer_id: str) -> bool:
        return peer_id in self._peers

    def __bool__(self) -> bool:
        """
        Un conteneur vide reste un objet valide.

        Sans cette méthode, Python déduit la véracité de `__len__` et un
        registre vide devient falsy : une écriture aussi banale que
        `registre or Registre()` en fabrique alors silencieusement un second.
        """
        return True
