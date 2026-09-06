"""
core/network/discovery.py — Découverte des pairs sans annuaire central.

Trois mécanismes s'exécutent en parallèle et alimentent le même registre :
diffusion UDP locale, DHT Kademlia, canal de diffusion IPFS. La conception est
cumulative et non en cascade : l'échec silencieux d'un mécanisme prioritaire ne
retarde jamais les autres.

Un pair trouvé sur le réseau local est simplement marqué comme tel et privilégié,
sa latence étant d'un ordre de grandeur inférieure.
"""

from __future__ import annotations

import asyncio
import contextlib
import json
import socket
import time

BROADCAST_PORT = 37020
ANNOUNCE_INTERVAL = 30
MAGIC = b"P2PCHAT2"


class _BroadcastProtocol(asyncio.DatagramProtocol):
    """Reçoit les annonces de présence émises sur le segment local."""

    def __init__(self, on_announce) -> None:
        self.on_announce = on_announce
        self.transport = None

    def connection_made(self, transport) -> None:
        self.transport = transport

    def datagram_received(self, data: bytes, addr) -> None:
        if not data.startswith(MAGIC):
            return
        try:
            payload = json.loads(data[len(MAGIC):].decode("utf-8"))
        except Exception:
            return
        self.on_announce(payload, addr[0])

    def error_received(self, exc) -> None:  # pragma: no cover
        pass


class PeerDiscovery:
    """Orchestre les trois mécanismes de découverte et le registre des pairs."""

    def __init__(self, *, identity, registry, dht, ipfs=None,
                 transport_port: int = 9468, broadcast_port: int = BROADCAST_PORT,
                 interval: int = ANNOUNCE_INTERVAL, pubsub_topic: str = "p2pchat/peers",
                 enable_lan: bool = True, enable_dht: bool = True,
                 enable_ipfs: bool = True, on_discovered=None) -> None:
        self.identity = identity
        self.registry = registry
        self.dht = dht
        self.ipfs = ipfs
        self.transport_port = transport_port
        self.broadcast_port = broadcast_port
        self.interval = interval
        self.pubsub_topic = pubsub_topic
        self.enable_lan = enable_lan
        self.enable_dht = enable_dht
        self.enable_ipfs = enable_ipfs
        self.on_discovered = on_discovered

        self.public_ip: str | None = None
        self._udp_transport = None
        self._tasks: list[asyncio.Task] = []
        self.counters = {"lan": 0, "dht": 0, "ipfs": 0}

    # ------------------------------------------------------------ démarrage

    async def start(self) -> None:
        if self.enable_lan:
            await self._start_listener()
            self._tasks.append(asyncio.create_task(self._announce_loop()))
        if self.enable_dht:
            self._tasks.append(asyncio.create_task(self._dht_loop()))

    async def stop(self) -> None:
        for task in self._tasks:
            task.cancel()
        self._tasks.clear()
        if self._udp_transport is not None:
            with contextlib.suppress(Exception):
                self._udp_transport.close()
            self._udp_transport = None

    # ------------------------------------------------------ diffusion locale

    async def _start_listener(self) -> None:
        loop = asyncio.get_running_loop()
        try:
            sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
            sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
            with contextlib.suppress(AttributeError, OSError):
                sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEPORT, 1)
            sock.setsockopt(socket.SOL_SOCKET, socket.SO_BROADCAST, 1)
            sock.bind(("", self.broadcast_port))
            sock.setblocking(False)
            self._udp_transport, _ = await loop.create_datagram_endpoint(
                lambda: _BroadcastProtocol(self._on_lan_announce), sock=sock)
        except Exception:
            self._udp_transport = None  # port occupé : découverte locale désactivée

    def _payload(self) -> bytes:
        return MAGIC + json.dumps({
            "peer_id": self.identity.peer_id,
            "port": self.transport_port,
            "ts": int(time.time()),
        }).encode("utf-8")

    def _on_lan_announce(self, payload: dict, ip: str) -> None:
        peer_id = payload.get("peer_id")
        port = payload.get("port")
        if not peer_id or peer_id == self.identity.peer_id or not port:
            return
        known = peer_id in self.registry
        peer = self.registry.add(peer_id, endpoint=f"{ip}:{port}", source="lan")
        peer.touch()
        if not known:
            self.counters["lan"] += 1
            if self.on_discovered:
                self.on_discovered(peer)

    async def _announce_loop(self) -> None:
        """Annonce périodique de présence sur le segment local."""
        while True:
            self.broadcast_once()
            await asyncio.sleep(self.interval)

    def broadcast_once(self) -> bool:
        if self._udp_transport is None:
            return False
        try:
            self._udp_transport.sendto(self._payload(), ("255.255.255.255", self.broadcast_port))
            return True
        except Exception:
            try:  # certains réseaux filtrent la diffusion globale
                self._udp_transport.sendto(self._payload(), ("127.0.0.1", self.broadcast_port))
                return True
            except Exception:
                return False

    # ------------------------------------------------------------------ DHT

    async def _dht_loop(self) -> None:
        """Republie périodiquement notre point de terminaison dans le DHT."""
        while True:
            await self.announce_dht()
            await asyncio.sleep(self.interval * 4)

    async def announce_dht(self) -> bool:
        if not self.dht.available:
            return False
        host = self.public_ip or self._local_ip()
        return await self.dht.announce(self.identity.peer_id, f"{host}:{self.transport_port}")

    async def resolve(self, peer_id: str) -> str | None:
        """Résout le point de terminaison d'un pair via le DHT."""
        endpoint = await self.dht.resolve(peer_id)
        if endpoint:
            known = peer_id in self.registry
            peer = self.registry.add(peer_id, endpoint=endpoint, source="dht")
            if not known:
                self.counters["dht"] += 1
                if self.on_discovered:
                    self.on_discovered(peer)
        return endpoint

    # ----------------------------------------------------------------- IPFS

    async def announce_ipfs(self) -> bool:
        """Publie notre présence sur le canal de diffusion IPFS."""
        if not (self.enable_ipfs and self.ipfs and self.ipfs.available):
            return False
        host = self.public_ip or self._local_ip()
        payload = json.dumps({
            "peer_id": self.identity.peer_id,
            "endpoint": f"{host}:{self.transport_port}",
            "ts": int(time.time()),
        }).encode()
        return await self.ipfs.pubsub_publish(self.pubsub_topic, payload)

    # ------------------------------------------------------------- manuelle

    async def discover_all(self) -> dict:
        """Déclenche une passe de découverte immédiate sur les trois canaux."""
        before = len(self.registry)
        results = {"lan": False, "dht": False, "ipfs": False}
        results["lan"] = self.broadcast_once()
        results["dht"] = await self.announce_dht()
        results["ipfs"] = await self.announce_ipfs()
        await asyncio.sleep(1.2)  # laisser le temps aux réponses locales d'arriver
        results["nouveaux"] = len(self.registry) - before
        return results

    @staticmethod
    def _local_ip() -> str:
        """Adresse locale utilisée pour joindre l'extérieur, sans émettre de paquet."""
        try:
            s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
            s.connect(("8.8.8.8", 80))
            ip = s.getsockname()[0]
            s.close()
            return ip
        except Exception:
            return "127.0.0.1"
