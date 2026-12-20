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
    global _ADRESSES_LOCALES, _ADRESSES_DEPUIS
    # Rafraîchies chaque minute (17.14) : rejoindre un point d'accès APRÈS le
    # lancement de NKUL donne une nouvelle adresse, qui était ignorée.
    if _ADRESSES_LOCALES is None or time.monotonic() - _ADRESSES_DEPUIS > 60:
        _ADRESSES_DEPUIS = time.monotonic()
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


def _diffusion(adresse: str, prefixe: int) -> str:
    """Adresse de diffusion du réseau adresse/prefixe."""
    import ipaddress
    return str(ipaddress.IPv4Network(f"{adresse}/{prefixe}", strict=False).broadcast_address)


_MASQUES: dict[str, int] | None = None
_MASQUES_DEPUIS = 0.0


def masques_locaux() -> dict[str, int]:
    """
    Longueur de préfixe de chaque adresse IPv4 locale, lue par getifaddrs
    (Linux, Android, macOS). Vide si le système ne l'offre pas (Windows).
    """
    global _MASQUES, _MASQUES_DEPUIS
    if _MASQUES is not None and time.monotonic() - _MASQUES_DEPUIS < 60:
        return _MASQUES
    _MASQUES_DEPUIS = time.monotonic()
    resultat: dict[str, int] = {}
    try:
        import ctypes
        import socket
        import sys

        class _Sockaddr(ctypes.Structure):
            _fields_ = ([("sa_len", ctypes.c_uint8), ("sa_family", ctypes.c_uint8)]
                        if sys.platform == "darwin" else [("sa_family", ctypes.c_uint16)]) + \
                       [("sa_data", ctypes.c_uint8 * 14)]

        class _Ifaddrs(ctypes.Structure):
            pass
        _Ifaddrs._fields_ = [("ifa_next", ctypes.POINTER(_Ifaddrs)), ("ifa_name", ctypes.c_char_p),
                             ("ifa_flags", ctypes.c_uint), ("ifa_addr", ctypes.POINTER(_Sockaddr)),
                             ("ifa_netmask", ctypes.POINTER(_Sockaddr))]
        if sys.platform.startswith("win"):
            raise OSError("getifaddrs indisponible")
        libc = ctypes.CDLL(None)
        tete = ctypes.POINTER(_Ifaddrs)()
        if libc.getifaddrs(ctypes.byref(tete)) != 0:
            raise OSError("getifaddrs")
        try:
            courant = tete
            while courant:
                i = courant.contents
                if i.ifa_addr and i.ifa_netmask and i.ifa_addr.contents.sa_family == socket.AF_INET:
                    ip = socket.inet_ntoa(bytes(i.ifa_addr.contents.sa_data[2:6]))
                    masque = int.from_bytes(bytes(i.ifa_netmask.contents.sa_data[2:6]), "big")
                    resultat[ip] = bin(masque).count("1")
                courant = i.ifa_next
        finally:
            libc.freeifaddrs(tete)
    except Exception:  # noqa: BLE001 — pas de masque : on se rabat sur les tailles courantes
        resultat = {}
    _MASQUES = resultat
    return resultat


_ADRESSES_LOCALES: set[str] | None = None
_ADRESSES_DEPUIS = 0.0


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
        import secrets as _secrets
        self.instance = _secrets.token_hex(6)
        self.on_clone = None
        self.est_passerelle = None              # 17.17 : rappel du noyau (radio LoRa active ?)
        self.on_passerelle = None
        self._clones_signales: set[str] = set()
        self._reponses: dict[str, float] = {}
        self.visibility = visibility if visibility in VISIBILITY_MODES else VISIBILITY_ANNOUNCE
        # Dernier horodatage accepté par pair : bloque le rejeu d'une annonce.
        self._last_announce: dict[str, int] = {}
        self.rejected_announces = 0

        self.public_ip: str | None = None
        # Adresse joignable depuis Internet, connue seulement si la box a
        # réellement ouvert le port (voir services/port_mapping.py).
        self.adresse_publique: str | None = None
        # Rappel du noyau : mémorise les adresses de repli d'un pair.
        self.enregistrer_alternatives = None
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
        corps = {
            "peer_id": self.identity.peer_id,
            "port": self.transport_port,
            "ts": int(time.time()),
            # Jeton propre à ce lancement (17.14) : une annonce portant NOTRE
            # identifiant mais un autre jeton vient d'un CLONE (dossier copié
            # sur une autre machine), non de notre propre écho.
            "inst": self.instance,
        }
        with contextlib.suppress(Exception):
            if self.est_passerelle is not None and self.est_passerelle():
                corps["pass"] = 1               # passerelle LoRa pour ce réseau (17.17)
        body = cbor2.dumps(corps, canonical=True)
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
        if peer_id == self.identity.peer_id and payload.get("inst") \
                and payload.get("inst") != self.instance:
            # Même identité, autre lancement : le dossier de données a été copié
            # sur une autre machine. Les deux postes s'ignoraient mutuellement
            # (chacun prenait l'autre pour lui-même) — rapport du 13/11.
            if self.on_clone is not None and ip not in self._clones_signales:
                self._clones_signales.add(ip)
                with contextlib.suppress(Exception):
                    self.on_clone(ip)
            return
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
        self._repondre(ip, nouveau=not known)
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
        if payload.get("pass") == 1 and self.on_passerelle is not None:
            # L'annonce est signée : nul ne se fait passer pour la passerelle d'un autre.
            with contextlib.suppress(Exception):
                self.on_passerelle(peer_id)

    async def _announce_loop(self) -> None:
        """
        Annonce de présence sur le segment local.

        Au démarrage, une rafale (0, 2, 5, 10 s) : un nœud qui arrive se fait
        voir tout de suite, au lieu d'attendre le tour suivant (30 s).
        """
        for attente in (2, 3, 5):
            self.broadcast_once()
            await asyncio.sleep(attente)
        while True:
            self.broadcast_once()
            await asyncio.sleep(self.interval)

    @staticmethod
    def destinations_diffusion() -> list[str]:
        """
        Où diffuser : l'adresse de diffusion générale, PLUS celle de chaque
        réseau de la machine (en /24, le cas des box et des points d'accès).

        Sous Windows, 255.255.255.255 ne part que par UNE carte réseau — celle
        de la route par défaut, souvent une carte virtuelle (VPN, VirtualBox,
        Hyper-V) — et jamais sur le Wi-Fi du point d'accès : certains postes
        « ne voyaient » personne, ou très tard. Rapport du 13/11.
        """
        cibles = ["255.255.255.255"]
        masques = masques_locaux()
        for adresse in sorted(adresses_locales() | set(masques)):
            if adresse.startswith(("127.", "169.254.")) or adresse.count(".") != 3:
                continue
            cibles.append(adresse.rsplit(".", 1)[0] + ".255")
            # Réseau d'entreprise (rapport du 20/12) : un sous-réseau plus grand
            # qu'un /24 (/22, /20, /16…) n'entend pas la diffusion « .255 » du
            # /24 voisin. Avec le vrai masque, on vise la bonne adresse ; sans
            # lui (Windows), on vise aussi les tailles courantes.
            prefixes = [masques[adresse]] if adresse in masques else [23, 22, 21, 20, 16]
            for prefixe in prefixes:
                if 8 <= prefixe < 24:
                    cibles.append(_diffusion(adresse, prefixe))
        return list(dict.fromkeys(cibles))

    def broadcast_once(self) -> bool:
        if self._udp_transport is None or self.visibility != VISIBILITY_ANNOUNCE:
            return False
        charge, envoye = self._payload(), False
        for cible in self.destinations_diffusion():
            try:
                self._udp_transport.sendto(charge, (cible, self.broadcast_port))
                envoye = True
            except Exception:
                continue
        if not envoye:
            try:  # certains réseaux filtrent toute diffusion
                self._udp_transport.sendto(charge, ("127.0.0.1", self.broadcast_port))
                envoye = True
            except Exception:
                pass
        return envoye

    def _repondre(self, ip: str, nouveau: bool) -> None:
        """
        Réponse directe à une annonce (17.14) : celui qui vient d'arriver nous
        découvre aussitôt, sans attendre notre prochaine diffusion. Au plus une
        réponse toutes les 20 s par adresse — jamais d'écho sans fin.
        """
        if self._udp_transport is None or self.visibility != VISIBILITY_ANNOUNCE \
                or ip in ("127.0.0.1",):
            return
        maintenant = time.monotonic()
        if not nouveau and maintenant - self._reponses.get(ip, -1e9) < 120:
            return
        if maintenant - self._reponses.get(ip, -1e9) < 20:
            return
        self._reponses[ip] = maintenant
        with contextlib.suppress(Exception):
            self._udp_transport.sendto(self._payload(), (ip, self.broadcast_port))

    # ------------------------------------------------------------------ DHT

    async def _dht_loop(self) -> None:
        """Republie périodiquement notre point de terminaison dans le DHT."""
        while True:
            await self.announce_dht()
            await asyncio.sleep(self.interval * 4)

    async def announce_dht(self) -> bool:
        if not self.dht.available:
            return False
        if getattr(self, "adresse_relais", None):
            # Adresse cachée : l'annuaire ne publie que l'adresse du relais.
            return await self.dht.announce(self.identity.peer_id, self.adresse_relais)
        host = self._local_ip()   # l'IP publique ne mène au nœud que si un port est ouvert
        locale = f"{host}:{self.transport_port}"
        # Port ouvert sur la box : on publie aussi l'adresse publique. Chaque
        # lecteur choisira celle qui lui convient (voir resolve).
        valeur = f"{locale},{self.adresse_publique}" if self.adresse_publique else locale
        return await self.dht.announce(self.identity.peer_id, valeur)

    async def resolve(self, peer_id: str) -> str | None:
        """Résout le point de terminaison d'un pair via le DHT."""
        valeur = await self.dht.resolve(peer_id)
        endpoint = None
        if valeur:
            from .transport import ordonner_adresses
            adresses = [a.strip() for a in valeur.split(",") if a.strip()][:4]
            adresses = ordonner_adresses(adresses, adresses_locales())
            endpoint = adresses[0] if adresses else None
            if endpoint and len(adresses) > 1 and self.enregistrer_alternatives:
                self.enregistrer_alternatives(endpoint, adresses[1:])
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
            "endpoint": getattr(self, "adresse_relais", None) or f"{host}:{self.transport_port}",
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
            pass
        # Réseau local sans Internet (17.11.1) : pas de route vers 8.8.8.8,
        # mais la machine a bien une adresse sur ce réseau.
        try:
            for ip in socket.gethostbyname_ex(socket.gethostname())[2]:
                if not ip.startswith(("127.", "169.254.")):
                    return ip
        except Exception:
            pass
        return "127.0.0.1"
