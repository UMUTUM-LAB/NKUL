"""
core/kernel/kernel.py — Orchestrateur central.

Le noyau n'implémente aucune logique métier propre : il assemble les composants,
ordonne le démarrage et l'arrêt, et route les messages. C'est le seul point de
contact entre l'interface et le reste du système.

Séquence de démarrage (dossier §23.2) : configuration, identité, base, transport,
DHT, découverte, relève des messages différés, entrée en service.
"""

from __future__ import annotations

import asyncio
import base64
import contextlib
import time
from pathlib import Path

import cbor2

from ..crypto.ecc import DecryptionError, ECCrypto
from ..crypto.identity import Identity, IdentityError, curve_public_key
from ..crypto.keystore import KeyStore, _restrict as _restrict_file
from ..crypto.session import SessionManager
from ..network.dht import DHTService
from ..network.discovery import PeerDiscovery
from ..network.registry import PeerRegistry
from ..network.transport import WebSocketTransport
from ..protocol.groups import GroupError, GroupManager, TribalGroup
from ..protocol.handshake import Handshake, HandshakeError
from ..protocol.message import Message, MessageType
from ..protocol.validator import MessageValidator, reject
from ..security.manager import SecurityManager
from ..storage.database import EncryptedDB
from ..storage.offline import IPFSStorage, OfflineQueue
from ..storage.repositories import (
    GroupRepository, LogRepository, MessageRepository, PeerRepository,
)
from .events import ConfigManager, EventBus


class KernelError(Exception):
    """Erreur de démarrage ou d'exploitation du noyau."""


class PeerNotFoundError(KernelError):
    """Le correspondant désigné n'a pu être ni résolu ni découvert."""


class Kernel:
    """Assemble et pilote l'ensemble des composants du nœud."""

    def __init__(self, config: ConfigManager, data_dir: Path | None = None) -> None:
        self.config = config
        self.data_dir = Path(data_dir or ".").resolve()
        self.bus = EventBus()

        self.identity: Identity | None = None
        self.db: EncryptedDB | None = None
        self.messages: MessageRepository | None = None
        self.peers_repo: PeerRepository | None = None
        self.groups_repo: GroupRepository | None = None
        self.log: LogRepository | None = None

        self.registry = PeerRegistry()
        self.sessions = SessionManager(config.get("security.session_rotation", 86400))
        self.security = SecurityManager(
            pow_difficulty=config.get("security.pow_difficulty", 4),
            rate_capacity=config.get("security.rate_limit_capacity", 50),
            rate_refill=config.get("security.rate_limit_refill", 0.83),
            replay_ttl=config.get("security.replay_cache_ttl", 3600),
            replay_max=config.get("security.replay_cache_max", 100000),
            ban_threshold=config.get("security.ban_threshold", -10.0),
            max_message_size=config.get("security.max_message_size", 1048576),
        )
        self.groups: GroupManager | None = None
        self.handshake: Handshake | None = None
        self.validator: MessageValidator | None = None

        self.transport: WebSocketTransport | None = None
        self.dht = DHTService(config.get("network.dht_port", 8468),
                              config.get("network.bootstrap_nodes") or None)
        self.ipfs = IPFSStorage(config.get("ipfs.api", "http://127.0.0.1:5001/api/v0/"))
        self.discovery: PeerDiscovery | None = None
        self.offline: OfflineQueue | None = None
        self.tor = None

        self.running = False
        self.started_at = 0.0
        self.public_ip: str | None = None
        self.last_peer: str | None = None
        self.stats = {"envoyés": 0, "reçus": 0, "rejetés": 0, "différés": 0}
        # Clés symétriques des fichiers reçus, indexées par identifiant IPFS.
        self._file_keys: dict[str, bytes] = {}
        self._tasks: list[asyncio.Task] = []

    # ================================================================ démarrage

    async def boot(self, passphrase: str) -> dict:
        """
        Démarre le nœud et retourne un rapport de démarrage.

        Aucun service externe n'est indispensable : chaque indisponibilité est
        signalée dans le rapport et le nœud poursuit en mode restreint.
        """
        report: dict = {"warnings": []}
        errors = self.config.validate()
        if errors:
            raise KernelError("Configuration invalide : " + " ; ".join(errors))

        # --- identité et persistance locale
        self.data_dir.mkdir(parents=True, exist_ok=True)
        keystore = KeyStore(self.data_dir / self.config.get("node.salt_file", "keystore.salt"))
        keyfile = self.data_dir / self.config.get("node.identity_file", "identity.key")
        try:
            self.identity, created = Identity.load_or_create(keyfile, passphrase, keystore)
        except IdentityError as exc:
            raise KernelError(str(exc)) from exc
        report["identity_created"] = created

        self.db = EncryptedDB.open(
            self.data_dir / self.config.get("node.database", "p2pchat.db"), passphrase, keystore)
        self.messages = MessageRepository(self.db)
        self.peers_repo = PeerRepository(self.db)
        self.groups_repo = GroupRepository(self.db)
        self.log = LogRepository(self.db)

        # --- composants applicatifs
        self.groups = GroupManager(self.identity)
        self.handshake = Handshake(self.identity)
        self.validator = MessageValidator(
            self.security.replay, self.identity.peer_id,
            self.config.get("security.max_clock_drift", 300))
        self.offline = OfflineQueue(self.db, self.ipfs, self.identity,
                                    self.config.get("ipfs.offline_ttl_days", 7))

        self._restore_state()
        report["peers_restored"] = len(self.registry)
        report["groups_restored"] = len(self.groups.list_groups())

        # --- transport
        self.transport = WebSocketTransport(
            self.config.get("network.transport_host", "0.0.0.0"),
            self.config.get("network.transport_port", 9468))
        self.transport.on_message = self.handle_raw
        await self.transport.start()
        report["transport"] = f"ws://{self.transport.host}:{self.transport.port}/ws"

        # --- Tor, s'il est demandé
        if self.config.get("tor.enabled", False):
            report["tor"] = await self._activate_tor()

        # --- adresse publique
        if not self.config.get("tor.enabled", False):
            from ...services.nat_traversal import NATTraverser
            nat = NATTraverser(self.config.get("network.stun_servers"))
            self.public_ip = await nat.get_public_ip()
            report["public_ip"] = self.public_ip
            if self.public_ip is None:
                report["warnings"].append("STUN injoignable — annonce en adresse locale.")

        # --- IPFS
        if self.config.get("ipfs.enabled", True):
            if not await self.ipfs.probe():
                report["warnings"].append("Démon IPFS absent — messagerie différée désactivée.")
        report["ipfs"] = self.ipfs.available

        # --- DHT
        if self.config.get("network.enable_dht", True):
            if await self.dht.listen():
                await self.dht.bootstrap()
                if not self.dht.bootstrapped:
                    report["warnings"].append("Amorçage DHT sans réponse — mode local.")
            else:
                report["warnings"].append("DHT indisponible — découverte locale seulement.")
        report["dht"] = self.dht.status()

        # --- découverte
        self.discovery = PeerDiscovery(
            identity=self.identity, registry=self.registry, dht=self.dht, ipfs=self.ipfs,
            transport_port=self.transport.port,
            broadcast_port=self.config.get("network.broadcast_port", 37020),
            interval=self.config.get("network.announce_interval", 30),
            enable_lan=self.config.get("network.enable_lan_discovery", True),
            enable_dht=self.config.get("network.enable_dht", True),
            enable_ipfs=self.config.get("network.enable_ipfs_discovery", True),
            visibility=self.config.get("network.lan_visibility", "announce"),
            on_discovered=self._on_discovered)
        self.discovery.public_ip = self.public_ip
        await self.discovery.start()

        # --- relève des messages différés
        report["offline_collected"] = await self.collect_offline()

        self.running = True
        self.started_at = time.time()
        self._tasks.append(asyncio.create_task(self._maintenance_loop()))
        self.log.log("info", "NODE_START", None, port=self.transport.port)
        self.bus.emit("node.started", report=report)
        return report

    def _restore_state(self) -> None:
        """Recharge pairs et groupes depuis la base."""
        for row in self.peers_repo.all():
            peer = self.registry.add(
                row["peer_id"], endpoint=row["endpoint"], alias=row["alias"],
                onion_address=row["onion_address"], source=row["source"] or "base")
            peer.trusted = bool(row["trusted"])
            peer.blocked = bool(row["blocked"])
            peer.reputation = row["reputation"] or 0.0
            peer.last_seen = row["last_seen"]
            peer.first_seen = row["first_seen"]
            if peer.blocked:
                self.security.block(peer.peer_id)
        for row in self.groups_repo.all_rows():
            self.groups.load(TribalGroup.from_row(row))

    async def _activate_tor(self) -> dict:
        from ..tor.gateway import TorGateway
        self.tor = TorGateway(self.config.section("tor"), self)
        return await self.tor.activate()

    # ================================================================== envoi

    async def send_text(self, ref: str, text: str) -> dict:
        """Chiffre, signe et remet un message texte à un correspondant."""
        peer = self.registry.resolve(ref)
        if peer is None:
            endpoint = await self._try_resolve(ref)
            if endpoint is None:
                raise PeerNotFoundError(f"Pair introuvable : {ref}")
            peer = self.registry.resolve(ref)
        if peer.blocked:
            raise KernelError(f"Le pair {peer.label} est bloqué localement.")

        try:
            recipient_key = curve_public_key(peer.peer_id)
        except IdentityError as exc:
            raise KernelError(f"Clé publique inexploitable pour {peer.label} : {exc}") from exc
        payload = ECCrypto.encrypt_for(text.encode("utf-8"), recipient_key)
        msg = Message.create(self.identity.peer_id, peer.peer_id, payload, MessageType.TEXT)
        return await self._dispatch(peer, msg, text)

    async def send_file(self, ref: str, path: Path) -> dict:
        """Publie un fichier chiffré sur IPFS et en transmet la référence."""
        peer = self.registry.resolve(ref)
        if peer is None:
            raise PeerNotFoundError(f"Pair introuvable : {ref}")
        path = Path(path)
        if not path.exists() or not path.is_file():
            raise KernelError(f"Fichier introuvable : {path}")
        if not self.ipfs.available:
            raise KernelError("Démon IPFS indisponible — transfert de fichier impossible.")

        import nacl.secret
        import nacl.utils
        key = nacl.utils.random(nacl.secret.SecretBox.KEY_SIZE)
        nonce = nacl.utils.random(nacl.secret.SecretBox.NONCE_SIZE)
        blob = nacl.secret.SecretBox(key).encrypt(path.read_bytes(), nonce)
        cid = await self.ipfs.add_bytes(blob)
        if cid is None:
            raise KernelError("Publication IPFS échouée.")
        await self.ipfs.pin(cid)

        descriptor = cbor2.dumps({"name": path.name, "size": path.stat().st_size,
                                  "cid": cid, "key": key}, canonical=True)
        payload = ECCrypto.encrypt_for(descriptor, curve_public_key(peer.peer_id))
        msg = Message.create(self.identity.peer_id, peer.peer_id, payload, MessageType.FILE)
        result = await self._dispatch(peer, msg, f"[fichier] {path.name} ({cid})")
        result["cid"] = cid
        return result

    async def send_group(self, ref: str, text: str) -> dict:
        """Chiffre une fois pour le groupe et diffuse à chaque membre actif."""
        group, ciphertext = self.groups.encrypt_for_group(ref, text.encode("utf-8"))
        delivered, queued = 0, 0
        for member in group.members:
            if member == self.identity.peer_id:
                continue
            peer = self.registry.get(member)
            if peer is None or peer.blocked:
                continue
            msg = Message.create(self.identity.peer_id, member, ciphertext,
                                 MessageType.GROUP, group_id=group.group_id)
            self.security.prepare_outbound(msg).sign(self.identity.signing_key)
            if peer.endpoint and await self.transport.send(peer.endpoint, msg.to_bytes()):
                delivered += 1
            else:
                queued += 1
        self.messages.save(message_id=f"g-{int(time.time()*1000)}-{group.group_id}",
                           peer_id=self.identity.peer_id, group_id=group.group_id,
                           direction="out", msg_type="group", content=text, delivered=True)
        self.stats["envoyés"] += delivered
        return {"group": group.name, "delivered": delivered, "queued": queued,
                "members": len(group.members)}

    async def _dispatch(self, peer, msg: Message, plaintext: str) -> dict:
        """Signe, émet, et bascule en file hors-ligne si le pair est injoignable."""
        self.security.prepare_outbound(msg).sign(self.identity.signing_key)
        raw = msg.to_bytes()

        sent = False
        if peer.endpoint:
            sent = await self.transport.send(peer.endpoint, raw)
        if not sent and peer.onion_address:
            sent = await self.transport.send(peer.onion_address, raw)

        cid = None
        if not sent:
            cid = await self.offline.enqueue(peer.peer_id, msg)
            announcement = self.offline.announcement(peer.peer_id)
            if announcement:
                from ...services.rendezvous import inbox_key
                await self.dht.put_inbox(inbox_key(self.identity, peer.peer_id),
                                         announcement)
            self.stats["différés"] += 1
        else:
            self.stats["envoyés"] += 1
            peer.touch()

        self.messages.save(message_id=msg.message_id, peer_id=peer.peer_id,
                           direction="out", msg_type=msg.msg_type.value,
                           content=plaintext, delivered=sent, ipfs_cid=cid)
        self.last_peer = peer.peer_id
        return {"message_id": msg.message_id, "delivered": sent, "cid": cid, "peer": peer.label}

    # ================================================================ réception

    async def handle_raw(self, raw: bytes, origin: str) -> None:
        """
        Point d'entrée unique des trames entrantes.

        L'ordre des contrôles est celui du dossier §21.2 : du moins coûteux au
        plus coûteux, de sorte qu'une inondation soit arrêtée avant d'imposer le
        moindre calcul cryptographique.
        """
        if not self.security.check_size(raw):
            self._reject("SIZE_EXCEEDED", None, origin)
            return
        try:
            msg = Message.from_bytes(raw)
        except Exception:
            self._reject("MALFORMED", None, origin)
            return

        sender = msg.header.sender
        code = self.security.check_inbound(sender, msg)
        if code:
            self._reject(code, sender, origin)
            return

        result = self.validator.validate(msg)
        if not result:
            self._reject(result.code, sender, origin, result.reputation_delta)
            return

        self.security.record_acceptance(sender)
        peer = self.registry.add(sender, endpoint=self._endpoint_from(origin), source="entrant")
        peer.touch()
        self.stats["reçus"] += 1

        try:
            await self._route(msg, peer)
        except Exception:
            self._reject("DECRYPT_FAIL", sender, origin, -5.0)

    async def _route(self, msg: Message, peer) -> None:
        """Aiguille un message validé vers son traitement applicatif."""
        kind = msg.header.msg_type

        if kind is MessageType.TEXT:
            try:
                text = ECCrypto(self.identity.private_key).decrypt(msg.payload).decode("utf-8")
            except DecryptionError:
                self._reject("DECRYPT_FAIL", peer.peer_id, "", -5.0)
                return
            self.messages.save(message_id=msg.message_id, peer_id=peer.peer_id,
                               direction="in", msg_type="text", content=text,
                               timestamp=msg.header.timestamp, delivered=True)
            self.last_peer = peer.peer_id
            await self._ack(peer, msg.message_id)
            self.bus.emit("message.received", peer=peer, text=text, message=msg)

        elif kind is MessageType.FILE:
            try:
                desc = cbor2.loads(ECCrypto(self.identity.private_key).decrypt(msg.payload))
            except Exception:
                self._reject("DECRYPT_FAIL", peer.peer_id, "", -5.0)
                return
            label = f"[fichier] {desc.get('name')} — /get {desc.get('cid')}"
            self.messages.save(message_id=msg.message_id, peer_id=peer.peer_id,
                               direction="in", msg_type="file", content=label,
                               timestamp=msg.header.timestamp, delivered=True,
                               ipfs_cid=desc.get("cid"))
            self._file_keys[desc.get("cid")] = desc.get("key")
            await self._ack(peer, msg.message_id)
            self.bus.emit("file.received", peer=peer, descriptor=desc)

        elif kind is MessageType.GROUP:
            gid = msg.header.group_id
            if not self.groups.is_member(gid or ""):
                self._reject("NOT_MEMBER", peer.peer_id, "", -1.0)
                return
            try:
                text = self.groups.decrypt_from_group(gid, msg.payload).decode("utf-8")
            except GroupError:
                self._reject("DECRYPT_FAIL", peer.peer_id, "", -5.0)
                return
            group = self.groups.get(gid)
            self.messages.save(message_id=msg.message_id, peer_id=peer.peer_id,
                               group_id=gid, direction="in", msg_type="group",
                               content=text, timestamp=msg.header.timestamp, delivered=True)
            self.bus.emit("group.message", peer=peer, group=group, text=text)

        elif kind is MessageType.GROUP_INVITE:
            name = self.groups.accept_invite(msg)
            self.bus.emit("group.invited", peer=peer, name=name)

        elif kind is MessageType.HANDSHAKE_INIT:
            resp = self.handshake.respond(msg)
            await self._reply(peer, resp)

        elif kind is MessageType.HANDSHAKE_RESP:
            try:
                ack = self.handshake.finalize(msg)
            except HandshakeError:
                self.bus.emit("peer.auth_failed", peer=peer)
                return
            await self._reply(peer, ack)
            peer.authenticated = True
            self._persist_peer(peer)
            self.bus.emit("peer.authenticated", peer=peer)

        elif kind is MessageType.ACK:
            if self.handshake.confirm(msg):
                peer.authenticated = True
                self._persist_peer(peer)
                self.bus.emit("peer.authenticated", peer=peer)
            else:
                try:
                    acked = cbor2.loads(msg.payload).get("ack")
                    if acked:
                        self.messages.mark_delivered(acked)
                except Exception:
                    pass

        elif kind is MessageType.PING:
            pong = Message.create(self.identity.peer_id, peer.peer_id,
                                  msg.payload, MessageType.PONG)
            await self._reply(peer, pong)

        elif kind is MessageType.PONG:
            try:
                sent_at = cbor2.loads(msg.payload).get("t", 0)
                peer.latency_ms = max(0.0, (time.time() - sent_at) * 1000)
            except Exception:
                pass
            self.bus.emit("peer.pong", peer=peer)

    async def _ack(self, peer, message_id: str) -> None:
        ack = Message.create(self.identity.peer_id, peer.peer_id,
                             cbor2.dumps({"ack": message_id}, canonical=True), MessageType.ACK)
        await self._reply(peer, ack)

    async def _reply(self, peer, msg: Message) -> bool:
        """Émet une réponse sans preuve de travail coûteuse ni mise en file."""
        self.security.prepare_outbound(msg).sign(self.identity.signing_key)
        if not peer.endpoint:
            return False
        return await self.transport.send(peer.endpoint, msg.to_bytes())

    def _reject(self, code: str, peer_id: str | None, origin: str, delta: float = 0.0) -> None:
        """Journalise un rejet. Aucun code n'est jamais renvoyé à l'émetteur."""
        from ..protocol.validator import REJECTIONS
        if delta == 0.0:
            delta = REJECTIONS.get(code, ("", 0.0))[1]
        self.security.record_rejection(code, peer_id, delta)
        self.stats["rejetés"] += 1
        if self.log:
            self.log.log("warn", code, peer_id, origin=origin)
        self.bus.emit("security.rejected", code=code, peer_id=peer_id)

    @staticmethod
    def _endpoint_from(origin: str) -> str | None:
        """Déduit un point de terminaison exploitable de l'origine d'une trame."""
        if not origin or origin == "?":
            return None
        return origin if ":" in origin else None

    # ============================================================== opérations

    async def connect(self, ref: str, endpoint: str | None = None) -> dict:
        """
        Établit une connexion et lance l'authentification mutuelle.

        Le point de terminaison peut être fourni explicitement : c'est
        indispensable sur un réseau où ni le DHT ni la diffusion locale ne sont
        disponibles, cas fréquent derrière un pare-feu restrictif.
        """
        peer = self.registry.resolve(ref)
        if peer is None:
            if ":" in ref and not ref.startswith("ws"):
                raise KernelError(
                    "Un point de terminaison seul ne suffit pas : l'identifiant du pair "
                    "est nécessaire pour vérifier sa signature. "
                    "Utilisez /add <alias> <identifiant> <hôte:port>.")
            resolved = await self._try_resolve(ref)
            if resolved is None:
                raise PeerNotFoundError(f"Pair introuvable : {ref}")
            peer = self.registry.resolve(ref)

        if endpoint:
            peer.endpoint = endpoint
        if not peer.endpoint:
            raise KernelError(
                f"Aucun point de terminaison connu pour {peer.label}. "
                f"Précisez-le : /connect {ref} <hôte:port>")

        init = self.handshake.initiate(peer.peer_id)
        self.security.prepare_outbound(init).sign(self.identity.signing_key)
        if not await self.transport.send(peer.endpoint, init.to_bytes()):
            raise KernelError(f"Connexion impossible vers {peer.endpoint}.")
        self._persist_peer(peer)
        return {"peer": peer.label, "endpoint": peer.endpoint,
                "fingerprint": peer.fingerprint}

    async def ping(self, ref: str) -> float | None:
        """Mesure la latence applicative vers un pair."""
        peer = self.registry.resolve(ref)
        if peer is None or not peer.endpoint:
            raise PeerNotFoundError(f"Pair injoignable : {ref}")
        msg = Message.create(self.identity.peer_id, peer.peer_id,
                             cbor2.dumps({"t": time.time()}, canonical=True), MessageType.PING)
        self.security.prepare_outbound(msg).sign(self.identity.signing_key)
        start = time.time()
        if not await self.transport.send(peer.endpoint, msg.to_bytes()):
            return None
        for _ in range(40):  # attente active brève, 2 s au maximum
            await asyncio.sleep(0.05)
            if peer.latency_ms is not None and time.time() - start < 2.5:
                return peer.latency_ms
        return None

    async def _try_resolve(self, ref: str) -> str | None:
        """Tente de résoudre un identifiant complet via le DHT."""
        if len(ref) != 64:
            return None
        return await self.discovery.resolve(ref) if self.discovery else None

    async def collect_offline(self) -> int:
        """
        Relève les messages différés déposés à notre intention.

        La boîte n'étant plus indexée par notre identifiant public, il faut
        interroger une clé par correspondant connu. C'est la contrepartie
        assumée du masquage : un inconnu absolu ne peut plus nous laisser de
        message différé, ce qui est précisément l'effet recherché.
        """
        if not (self.ipfs.available and self.dht.available):
            return 0
        import json

        from ...services.rendezvous import own_inbox_keys

        known = [peer.peer_id for peer in self.registry.all() if not peer.blocked]
        collected = 0
        for box_key, sender_id in own_inbox_keys(self.identity, known).items():
            raw = await self.dht.get_inbox(box_key)
            if not raw:
                continue
            try:
                entries = json.loads(raw)
            except Exception:
                continue
            for msg in await self.offline.collect(entries):
                try:
                    if msg.header.sender != sender_id:
                        continue  # boîte détournée : l'émetteur ne correspond pas
                    if self.validator.validate(msg):
                        peer = self.registry.add(msg.header.sender, source="différé")
                        await self._route(msg, peer)
                        collected += 1
                except Exception:
                    continue
        return collected

    async def flush_offline(self, ref: str | None = None) -> int:
        """Réémet les messages en attente vers les pairs redevenus joignables."""
        targets = ([self.registry.resolve(ref)] if ref else self.registry.alive())
        sent = 0
        for peer in targets:
            if peer is None or not peer.endpoint:
                continue
            for msg in self.offline.take_pending_messages(peer.peer_id):
                if await self.transport.send(peer.endpoint, msg.to_bytes()):
                    self.offline.remove(msg.message_id)
                    self.messages.mark_delivered(msg.message_id)
                    sent += 1
        return sent

    def rotate_identity(self, passphrase: str) -> dict:
        """
        Remplace l'identité de long terme du nœud.

        L'identifiant étant un pseudonyme permanent, une seule corrélation
        réussie suivait l'utilisateur indéfiniment. La rotation était annoncée
        dans l'interface mais n'existait pas : la commande se contentait
        d'expliquer comment faire à la main.

        L'ancienne clé est archivée plutôt que détruite : sans elle, l'historique
        chiffré pour l'ancienne identité deviendrait illisible. La base et les
        messages sont conservés — ils dépendent de la phrase secrète, pas de
        l'identité.
        """
        from ..crypto.keystore import KeyStore, _restrict as _restrict_file

        ancienne = self.identity.peer_id
        keystore = KeyStore(self.data_dir / self.config.get("node.salt_file",
                                                            "keystore.salt"))
        keyfile = self.data_dir / self.config.get("node.identity_file", "identity.key")
        archive = keyfile.with_suffix(f".key.old-{int(time.time())}")
        if keyfile.exists():
            archive.write_bytes(keyfile.read_bytes())
            _restrict_file(archive)

        nouvelle = Identity.generate(keyfile)
        nouvelle.save(passphrase, keystore)
        self.identity = nouvelle

        # Rebrancher tous les composants qui portaient l'ancienne identité.
        self.sessions.clear()
        self.groups.identity = nouvelle
        self.handshake = Handshake(nouvelle)
        self.validator = MessageValidator(
            self.security.replay, nouvelle.peer_id,
            self.config.get("security.max_clock_drift", 300))
        self.offline.identity = nouvelle
        if self.discovery is not None:
            self.discovery.identity = nouvelle

        for peer in self.registry.all():
            peer.authenticated = False   # l'authentification portait sur l'ancienne clé

        self.log.log("warn", "IDENTITY_ROTATED", None, ancienne=ancienne[:16])
        self.bus.emit("identity.rotated", ancien=ancienne, nouveau=nouvelle.peer_id)
        return {"ancien": ancienne, "nouveau": nouvelle.peer_id,
                "archive": archive.name, "empreinte": nouvelle.fingerprint}

    def rotate_keys(self, ref: str | None = None) -> int:
        peer = self.registry.resolve(ref) if ref else None
        return self.sessions.rotate(peer.peer_id if peer else None)

    # ------------------------------------------------------------ persistance

    def _persist_peer(self, peer) -> None:
        if self.peers_repo is None:
            return
        self.peers_repo.upsert(
            peer.peer_id, endpoint=peer.endpoint, alias=peer.alias,
            onion_address=peer.onion_address, source=peer.source,
            trusted=peer.trusted, blocked=peer.blocked,
            reputation=self.security.reputation.score(peer.peer_id))

    def persist_all(self) -> None:
        for peer in self.registry.all():
            self._persist_peer(peer)
        if self.groups:
            for group in self.groups.list_groups():
                self.groups_repo.save(group)

    def _on_discovered(self, peer) -> None:
        self._persist_peer(peer)
        self.bus.emit("peer.discovered", peer=peer)

    # ------------------------------------------------------------- entretien

    async def _maintenance_loop(self) -> None:
        """Tâches périodiques : sondes, purges, rotation, persistance."""
        interval = self.config.get("network.keepalive_interval", 60)
        last_rotation = time.time()
        rotation_period = self.config.get("security.session_rotation", 86400)
        while self.running:
            try:
                await asyncio.sleep(interval)
                self.security.replay.purge()
                self.sessions.purge_expired()
                self.handshake.purge_expired()
                self.offline.purge_expired()
                await self.flush_offline()
                self.persist_all()
                if time.time() - last_rotation > rotation_period:
                    rotated = self.sessions.rotate()
                    last_rotation = time.time()
                    if rotated:
                        self.bus.emit("keys.rotated", count=rotated)
            except asyncio.CancelledError:
                break
            except Exception:
                continue

    # ---------------------------------------------------------------- rapport

    def status(self) -> dict:
        uptime = int(time.time() - self.started_at) if self.started_at else 0
        return {
            "peer_id": self.identity.peer_id if self.identity else "—",
            "fingerprint": self.identity.fingerprint if self.identity else "—",
            "uptime": uptime,
            "transport": (f"ws://{self.transport.host}:{self.transport.port}"
                          if self.transport else "arrêté"),
            "connexions": len(self.transport.connections()) if self.transport else 0,
            "dht": self.dht.status(),
            "ipfs": self.ipfs.available,
            "tor": self.tor.status() if self.tor else {"actif": False},
            "public_ip": self.public_ip,
            "pairs": len(self.registry),
            "pairs_actifs": len(self.registry.alive()),
            "groupes": len(self.groups.list_groups()) if self.groups else 0,
            "sessions": len(self.sessions),
            "file_hors_ligne": self.offline.count() if self.offline else 0,
            "stats": dict(self.stats),
        }

    # ------------------------------------------------------------------ arrêt

    async def shutdown(self) -> None:
        """Arrêt ordonné : vidage, fermeture, persistance."""
        self.running = False
        for task in self._tasks:
            task.cancel()
        self._tasks.clear()

        with contextlib.suppress(Exception):
            await self.flush_offline()
        if self.discovery:
            await self.discovery.stop()
        if self.tor:
            with contextlib.suppress(Exception):
                await self.tor.deactivate()
        if self.transport:
            await self.transport.stop()
        await self.dht.stop()

        with contextlib.suppress(Exception):
            self.persist_all()
            self.log.log("info", "NODE_STOP")
        self.sessions.clear()
        if self.db:
            self.db.close()
        self.bus.emit("node.stopped")

    def panic(self) -> dict:
        """Effacement immédiat des secrets déchiffrables (commande /panic)."""
        counts = {
            "sessions": self.sessions.clear(),
            "groupes": self.groups.clear() if self.groups else 0,
            "messages": self.messages.clear() if self.messages else 0,
            "journal": self.log.clear() if self.log else 0,
        }
        if self.groups_repo:
            self.groups_repo.clear()
        if self.db:
            self.db.vacuum()
        return counts
