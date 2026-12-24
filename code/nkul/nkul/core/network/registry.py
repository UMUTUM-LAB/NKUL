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
    etat: str = ""                   # '' | 'archive' | 'corbeille' (masqué de la liste)
    ephemere_s: int = 0              # durée de vie des messages envoyés (0 : permanents)
    categorie: str = ""              # Famille, Travail, Amis… (rangement de la liste)
    nom_annonce: str = ""            # nom que le pair s'est donné (salut signé) — non vérifié
    # Adresse Internet (17.18) : celle où ce pair se joint hors de notre réseau
    # local — sa box a un port ouvert, ou il a un nom fixe. Apprise de sa carte,
    # de ses sondes signées ou de son relais ; elle sert de repli quand
    # l'adresse principale (souvent locale, 192.168…) ne mène plus nulle part.
    adresse_internet: str = ""

    @property
    def short(self) -> str:
        return self.peer_id[:16] + "…"

    @property
    def label(self) -> str:
        """
        Nom affiché : l'alias que VOUS avez donné ; à défaut, le nom que le pair
        s'est donné lui-même, marqué « annoncé » (n'importe qui peut se dire
        « Mbarga » : seule la vérification d'identité le prouve) ; sinon
        l'identifiant abrégé.
        """
        if self.alias:
            return self.alias
        if self.nom_annonce:
            return f"{self.nom_annonce} (annoncé)"
        return self.short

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
        # Sonde de vivacité fournie par le noyau (transport.is_connected). Tant
        # qu'une adresse porte une connexion vivante, aucune source — annonce
        # locale, DHT, message reçu — ne peut la remplacer.
        self.est_vivante = None

    # ------------------------------------------------------------ résolution

    def resolve(self, ref: str) -> Peer | None:
        """
        Retrouve un pair par alias, identifiant complet ou préfixe non ambigu.

        Le préfixe évite d'avoir à saisir 64 caractères hexadécimaux ; il n'est
        accepté que s'il désigne un pair unique.
        """
        if not ref:
            return None
        candidats = self.candidates(ref)
        return candidats[0] if len(candidats) == 1 else None

    def candidates(self, ref: str) -> list[Peer]:
        """
        Tous les pairs que cette référence pourrait désigner.

        La résolution par alias retournait auparavant le premier venu. Sur un
        carnet de quelques contacts, deux homonymes sont improbables ; sur un
        réseau d'un million de nœuds, ils sont certains — et un message
        confidentiel adressé au mauvais « bob » est une faute qu'aucun
        chiffrement ne rattrape.

        Une référence ambiguë ne désigne donc personne, et l'appelant dispose de
        la liste pour demander à l'utilisateur de trancher.
        """
        if not ref:
            return []
        if ref in self._peers:
            return [self._peers[ref]]

        homonymes = [p for p in self._peers.values() if p.alias == ref]
        if homonymes:
            return homonymes

        if len(ref) >= 6:
            return [p for p in self._peers.values() if p.peer_id.startswith(ref)]
        return []

    def ambiguous(self, ref: str) -> bool:
        """La référence désigne-t-elle plusieurs correspondants ?"""
        return len(self.candidates(ref)) > 1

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

        if endpoint and endpoint != peer.endpoint:
            # Une adresse qui porte une connexion vivante n'est pas remplacée :
            # c'est ainsi qu'une annonce locale périodique faisait basculer un
            # pair joint par 127.0.0.1 vers son adresse réseau, filtrée par le
            # pare-feu — et chaque message partait en file pour une minute.
            vivante = (peer.endpoint and self.est_vivante is not None
                       and self.est_vivante(peer.endpoint))
            if not vivante:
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

    def alias_libre(self, alias: str, sauf: str = "") -> bool:
        """
        Ce nom est-il déjà porté par un autre correspondant ?

        Permet d'avertir au moment du nommage. Un nom ne peut désigner qu'un
        seul correspondant : l'attribuer à un second le retire au premier, et
        l'utilisateur doit le savoir avant de confirmer — non le découvrir en
        constatant qu'un contact a perdu son nom.
        """
        return not any(p.alias == alias and p.peer_id != sauf
                       for p in self._peers.values())

    def porteur(self, alias: str) -> Peer | None:
        """Correspondant portant actuellement ce nom, s'il existe."""
        return next((p for p in self._peers.values() if p.alias == alias), None)

    def set_alias(self, peer_id: str, alias: str | None) -> list[str]:
        """
        Attribue un nom court, et retourne les pairs qui l'ont perdu.

        Retournait auparavant un simple booléen : le déplacement du nom était
        donc invisible à l'appelant, qui ne pouvait pas en informer
        l'utilisateur.
        """
        peer = self._peers.get(peer_id)
        if peer is None:
            return []
        depossedes = []
        if alias:
            for other in self._peers.values():
                if other.alias == alias and other.peer_id != peer_id:
                    other.alias = None
                    depossedes.append(other.peer_id)
        peer.alias = alias
        return depossedes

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
