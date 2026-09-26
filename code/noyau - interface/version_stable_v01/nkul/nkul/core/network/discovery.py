"""
core/network/discovery.py — Découverte des pairs sans annuaire central.

Trois mécanismes s'exécutent en parallèle et alimentent le même registre :
diffusion UDP locale, DHT Kademlia, rendez-vous IPFS par paire. La conception est
cumulative et non en cascade : l'échec silencieux d'un mécanisme prioritaire ne
retarde jamais les autres.

Un pair trouvé sur le réseau local est simplement marqué comme tel et privilégié,
sa latence étant d'un ordre de grandeur inférieure.

Deux corrections de confidentialité par rapport à la version initiale.

Les annonces locales sont désormais **signées** et horodatées. Elles circulaient
en clair et sans signature : n'importe qui sur le segment pouvait annoncer une
adresse au nom d'un tiers, ou rejouer une annonce ancienne.

La visibilité locale est **réglable**. La diffusion rend visible de tous les
nœuds du segment, ce qui est le but recherché sur un réseau de confiance et
indésirable sur un réseau partagé. Trois modes : annoncer et écouter, écouter
seulement, ou rien du tout.
"""

from __future__ import annotations

import asyncio
import contextlib
import json
import socket
import time

import cbor2

from ..crypto.identity import verify_signature

BROADCAST_PORT = 37020
ANNOUNCE_INTERVAL = 30
MAGIC = b"NKUL1"
ANNOUNCE_MAX_DRIFT = 90     # secondes : au-delà, l'annonce est tenue pour rejouée

# Modes de visibilité sur le réseau local
VISIBILITY_ANNOUNCE = "announce"   # annoncer et écouter
VISIBILITY_LISTEN = "listen"       # écouter sans se signaler
VISIBILITY_OFF = "off"             # ni l'un ni l'autre
VISIBILITY_MODES = (VISIBILITY_ANNOUNCE, VISIBILITY_LISTEN, VISIBILITY_OFF)


def adresses_locales() -> set[str]:
    """
    Adresses IPv4 de cette machine, mises en cache.

    Sert à reconnaître une annonce émise par une autre instance de NKUL sur la
    même machine.
    """
    global _ADRESSES_LOCALES
    if _ADRESSES_LOCALES is None:
        import socket
        trouvees = {"127.0.0.1"}
        try:
            trouvees.update(socket.gethostbyname_ex(socket.gethostname())[2])
        except Exception:
            pass
        try:
            with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as sonde:
                sonde.connect(("8.8.8.8", 80))
                trouvees.add(sonde.getsockname()[0])
        except Exception:
            pass
        _ADRESSES_LOCALES = trouvees
    return _ADRESSES_LOCALES


_ADRESSES_LOCALES: set[str] | None = None


class _BroadcastProtocol(asyncio.DatagramProtocol):
    """
    Reçoit les annonces de présence émises sur le segment local.

    La signature est vérifiée ici, au plus près de la trame : une annonce dont
    la signature ne correspond pas à l'identifiant qu'elle revendique est
    écartée avant d'atteindre le registre.
    """

    def __init__(self, on_announce, on_rejected=None) -> None:
        self.on_announce = on_announce
        self.on_rejected = on_rejected
        self.transport = None

    def connection_made(self, transport) -> None:
        self.transport = transport

    def datagram_received(self, data: bytes, addr) -> None:
        if not data.startswith(MAGIC):
            return
        try:
            envelope = cbor2.loads(data[len(MAGIC):])
            body_raw, signature = envelope["body"], envelope["sig"]
            payload = cbor2.loads(body_raw)
            peer_id = payload["peer_id"]
        except Exception:
            return

        if not verify_signature(peer_id, body_raw, signature):
            if self.on_rejected:
                self.on_rejected()
            return
        self.on_announce(payload, addr[0])

    def error_received(self, exc) -> None:  # pragma: no cover
        pass


class PeerDiscovery:
    """Orchestre les trois mécanismes de découverte et le registre des pairs."""

    def __init__(self, *, identity, registry, dht, ipfs=None,
                 transport_port: int = 9468, broadcast_port: int = BROADCAST_PORT,
                 interval: int = ANNOUNCE_INTERVAL,
                 enable_lan: bool = True, enable_dht: bool = True,
                 enable_ipfs: bool = True, on_discovered=None,
                 visibility: str = VISIBILITY_ANNOUNCE) -> None:
        self.identity = identity
        self.registry = registry
        self.dht = dht
        self.ipfs = ipfs
        self.transport_port = transport_port
        self.broadcast_port = broadcast_port
        self.interval = interval
        self.enable_lan = enable_lan
        self.enable_dht = enable_dht
        self.enable_ipfs = enable_ipfs
        self.on_discovered = on_discovered
        self.visibility = visibility if visibility in VISIBILITY_MODES else VISIBILITY_ANNOUNCE
        # Dernier horodatage accepté par pair : bloque le rejeu d'une annonce.
        self._last_announce: dict[str, int] = {}
        self.rejected_announces = 0

        self.public_ip: str | None = None
        self._udp_transport = None
        self._tasks: list[asyncio.Task] = []
        self.counters = {"lan": 0, "dht": 0, "ipfs": 0}

    # ------------------------------------------------------------ démarrage

    async def start(self) -> None:
        if self.enable_lan and self.visibility != VISIBILITY_OFF:
            await self._start_listener()
            if self.visibility == VISIBILITY_ANNOUNCE:
                self._tasks.append(
                    asyncio.create_task(self._announce_loop(), name="annonce-lan"))
        if self.enable_dht:
            self._tasks.append(asyncio.create_task(self._dht_loop()))

    async def set_visibility(self, mode: str) -> bool:
        """
        Change le mode de visibilité locale sans redémarrer le nœud.

        Passer en « listen » ou « off » doit prendre effet immédiatement : c'est
        typiquement ce qu'on fait en arrivant sur un réseau que l'on ne connaît
        pas, et attendre un redémarrage n'aurait aucun sens.
        """
        if mode not in VISIBILITY_MODES:
            return False
        self.visibility = mode

        for task in list(self._tasks):
            if task.get_name() == "annonce-lan":
                task.cancel()
                self._tasks.remove(task)

        if mode == VISIBILITY_OFF:
            if self._udp_transport is not None:
                with contextlib.suppress(Exception):
                    self._udp_transport.close()
                self._udp_transport = None
            return True

        if self._udp_transport is None and self.enable_lan:
            await self._start_listener()
        if mode == VISIBILITY_ANNOUNCE:
            task = asyncio.create_task(self._announce_loop(), name="annonce-lan")
            self._tasks.append(task)
        return True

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
                lambda: _BroadcastProtocol(self._on_lan_announce, self._count_rejected),
                sock=sock)
        except Exception:
            self._udp_transport = None  # port occupé : découverte locale désactivée

    def _count_rejected(self) -> None:
        self.rejected_announces += 1

    def _payload(self) -> bytes:
        """
        Annonce signée.

        Le corps est encodé en CBOR canonique afin que la séquence signée soit
        reproductible à l'octet près, condition sans laquelle la vérification
        échouerait de façon intermittente.
        """
        body = cbor2.dumps({
            "peer_id": self.identity.peer_id,
            "port": self.transport_port,
            "ts": int(time.time()),
        }, canonical=True)
        return MAGIC + cbor2.dumps(
            {"body": body, "sig": self.identity.sign(body)}, canonical=True)

    def _on_lan_announce(self, payload: dict, ip: str) -> None:
        """
        Traite une annonce locale après en avoir vérifié l'authenticité.

        Sans ces contrôles, un nœud du segment pouvait annoncer n'importe quelle
        adresse au nom de n'importe quel identifiant, et détourner ainsi le
        trafic destiné à un tiers.
        """
        peer_id = payload.get("peer_id")
        port = payload.get("port")
        timestamp = payload.get("ts")
        if not peer_id or peer_id == self.identity.peer_id or not port:
            return
        if not isinstance(port, int) or not (1 <= port <= 65535):
            return
        if not isinstance(timestamp, int):
            return

        now = int(time.time())
        if abs(now - timestamp) > ANNOUNCE_MAX_DRIFT:
            self.rejected_announces += 1
            return
        if timestamp <= self._last_announce.get(peer_id, 0):
            self.rejected_announces += 1   # annonce rejouée ou hors séquence
            return
        self._last_announce[peer_id] = timestamp

        known = peer_id in self.registry
        # Une annonce émise par une autre instance de CETTE machine arrive
        # depuis l'adresse réseau local : la joindre par là obligerait à
        # traverser le pare-feu, qui la filtre souvent. La boucle locale, elle,
        # passe toujours.
        if ip in adresses_locales():
            ip = "127.0.0.1"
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
        if self._udp_transport is None or self.visibility != VISIBILITY_ANNOUNCE:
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
        host = self._local_ip()   # l'IP publique ne mène au nœud que si un port est ouvert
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

    async def announce_rendezvous(self) -> int:
        """
        Publie notre point de terminaison sur le rendez-vous de chaque contact.

        Remplace l'annonce sur un sujet global. Cette annonce était doublement
        défectueuse : elle exposait notre identifiant et notre adresse à
        quiconque s'abonnait au sujet, et aucun abonnement n'ayant jamais été
        implémenté, elle n'apportait rien en retour.

        Ici, seul un correspondant possédant déjà notre clé publique peut
        calculer le sujet, donc l'observer.
        """
        if not (self.enable_ipfs and self.ipfs and self.ipfs.available):
            return 0
        from ...services.rendezvous import rendezvous_topic

        host = self._local_ip()   # l'IP publique ne mène au nœud que si un port est ouvert
        body = cbor2.dumps({
            "peer_id": self.identity.peer_id,
            "endpoint": f"{host}:{self.transport_port}",
            "ts": int(time.time()),
        }, canonical=True)
        payload = cbor2.dumps(
            {"body": body, "sig": self.identity.sign(body)}, canonical=True)

        published = 0
        for peer in self.registry.all():
            if peer.blocked:
                continue
            try:
                topic = rendezvous_topic(self.identity, peer.peer_id)
            except Exception:
                continue
            if await self.ipfs.pubsub_publish(topic, payload):
                published += 1
        return published

    async def collect_rendezvous(self, window: float = 2.0) -> int:
        """
        Écoute les rendez-vous de nos contacts pour y relever leur adresse.

        Chaque sujet est propre à une paire : on ne peut y lire que ce qu'un
        correspondant connu y a déposé, jamais l'annuaire de tout le réseau.
        """
        if not (self.enable_ipfs and self.ipfs and self.ipfs.available):
            return 0
        from ...services.rendezvous import rendezvous_topic

        found = 0
        for peer in self.registry.all():
            if peer.blocked:
                continue
            try:
                topic = rendezvous_topic(self.identity, peer.peer_id)
            except Exception:
                continue
            for raw in await self.ipfs.pubsub_collect(topic, window):
                if self._absorb_rendezvous(raw, peer.peer_id):
                    found += 1
        return found

    def _absorb_rendezvous(self, raw: bytes, expected_peer: str) -> bool:
        """Valide une annonce de rendez-vous et met le registre à jour."""
        try:
            envelope = cbor2.loads(raw)
            body_raw, signature = envelope["body"], envelope["sig"]
            payload = cbor2.loads(body_raw)
        except Exception:
            return False

        peer_id = payload.get("peer_id")
        endpoint = payload.get("endpoint")
        timestamp = payload.get("ts")
        if peer_id != expected_peer or not endpoint or not isinstance(timestamp, int):
            return False
        if abs(int(time.time()) - timestamp) > 3600:
            return False
        if not verify_signature(peer_id, body_raw, signature):
            return False

        peer = self.registry.add(peer_id, endpoint=endpoint, source="rendez-vous")
        peer.touch()
        self.counters["ipfs"] += 1
        return True

    # ------------------------------------------------------------- manuelle

    async def discover_all(self) -> dict:
        """Déclenche une passe de découverte immédiate sur les trois canaux."""
        before = len(self.registry)
        results = {"lan": False, "dht": False, "ipfs": False}
        results["lan"] = self.broadcast_once()
        results["dht"] = await self.announce_dht()
        results["ipfs"] = bool(await self.announce_rendezvous())
        await self.collect_rendezvous()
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
