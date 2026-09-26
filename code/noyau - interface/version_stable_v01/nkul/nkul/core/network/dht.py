"""
core/network/dht.py — Annuaire distribué Kademlia.

Le DHT publie le couple identifiant / point de terminaison de chaque nœud et
permet de résoudre l'un depuis l'autre en O(log₂ N) sauts, sans annuaire central.

L'absence de la bibliothèque `kademlia`, ou l'échec de l'amorçage, ne sont pas
des erreurs bloquantes : le nœud passe en mode dégradé et se rabat sur la
découverte locale, conformément au principe d'absence de point central.
"""

from __future__ import annotations

import asyncio
import contextlib
import logging

try:
    from kademlia.network import Server as _KademliaServer
    HAS_KADEMLIA = True
except ImportError:  # pragma: no cover
    _KademliaServer = None
    HAS_KADEMLIA = False

logging.getLogger("kademlia").setLevel(logging.CRITICAL)

DEFAULT_BOOTSTRAP = [
    ("router.utorrent.com", 6881),
    ("router.bittorrent.com", 6881),
    ("dht.transmissionbt.com", 6881),
]

# La clé d'annuaire est désormais un condensat, produit par services.rendezvous :
# une clé lisible permettait de moissonner l'annuaire et d'identifier le trafic.


class DHTService:
    """Enveloppe le serveur Kademlia et masque son indisponibilité."""

    def __init__(self, port: int = 8468, bootstrap_nodes: list | None = None) -> None:
        self.port = port
        self.bootstrap_nodes = [tuple(n) for n in (bootstrap_nodes or DEFAULT_BOOTSTRAP)]
        self.server = None
        self.listening = False
        self.bootstrapped = False

    @property
    def available(self) -> bool:
        return HAS_KADEMLIA and self.listening

    async def listen(self, port: int | None = None) -> bool:
        """Démarre le service DHT. Retourne False si indisponible."""
        if not HAS_KADEMLIA:
            return False
        self.port = port or self.port
        try:
            self.server = _KademliaServer()
            await self.server.listen(self.port)
            self.listening = True
            return True
        except Exception:
            self.server = None
            self.listening = False
            return False

    async def bootstrap(self, nodes: list | None = None, timeout: float = 8.0) -> bool:
        """
        Rejoint le réseau via des nœuds connus.

        Un échec est fréquent et bénin : hors connexion Internet, ou derrière un
        pare-feu restrictif. Le nœud reste alors pleinement utilisable en local.
        """
        if not self.available:
            return False
        targets = [tuple(n) for n in nodes] if nodes else self.bootstrap_nodes
        try:
            found = await asyncio.wait_for(self.server.bootstrap(targets), timeout=timeout)
            self.bootstrapped = bool(found)
            return self.bootstrapped
        except Exception:
            self.bootstrapped = False
            return False

    async def set(self, key: str, value: str) -> bool:
        if not self.available:
            return False
        try:
            await asyncio.wait_for(self.server.set(key, value), timeout=6.0)
            return True
        except Exception:
            return False

    async def get(self, key: str) -> str | None:
        if not self.available:
            return None
        try:
            return await asyncio.wait_for(self.server.get(key), timeout=6.0)
        except Exception:
            return None

    # ------------------------------------------------- conventions de clés

    async def announce(self, peer_id: str, endpoint: str) -> bool:
        """
        Publie notre point de terminaison sous une clé opaque, valeur chiffrée.

        Ni la clé ni la valeur ne révèlent quoi que ce soit à un nœud qui les
        stockerait : la première est un condensat, la seconde est scellée par
        une clé dérivée de l'identifiant. Seul qui connaît déjà l'identifiant
        peut retrouver l'adresse.
        """
        from ...services.rendezvous import peer_key, seal_endpoint
        try:
            return await self.set(peer_key(peer_id), seal_endpoint(peer_id, endpoint))
        except Exception:
            return False

    async def resolve(self, peer_id: str) -> str | None:
        """Résout le point de terminaison d'un pair depuis son identifiant."""
        from ...services.rendezvous import peer_key, unseal_endpoint
        try:
            valeur = await self.get(peer_key(peer_id))
        except Exception:
            return None
        return unseal_endpoint(peer_id, valeur) if valeur else None

    async def put_inbox(self, box_key: str, payload: str) -> bool:
        """
        Dépose l'annonce de messages différés sous une clé de boîte dérivée.

        La clé n'est plus l'identifiant du destinataire mais une valeur calculée
        à partir du secret partagé entre les deux correspondants (cf.
        services/rendezvous.py). On ne peut donc plus sonder une boîte
        arbitraire pour savoir si telle personne a du courrier en attente.
        """
        return await self.set(box_key, payload)

    async def get_inbox(self, box_key: str) -> str | None:
        return await self.get(box_key)

    async def stop(self) -> None:
        if self.server is not None:
            with contextlib.suppress(Exception):
                self.server.stop()
        self.server = None
        self.listening = False
        self.bootstrapped = False

    def status(self) -> dict:
        return {
            "disponible": HAS_KADEMLIA,
            "écoute": self.listening,
            "amorcé": self.bootstrapped,
            "port": self.port,
            "nœuds_amorçage": len(self.bootstrap_nodes),
        }
