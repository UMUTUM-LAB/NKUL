"""
core/storage/offline.py — Messagerie différée par stockage distribué.

Corrige V-10. Tout contenu déposé sur IPFS est accessible à quiconque connaît son
identifiant, et cet identifiant circule dans le DHT, donc publiquement. Un
message publié en clair serait donc lisible par tous.

Double scellement appliqué ici :
  1. le message, déjà chiffré pour son destinataire, est scellé par une clé
     symétrique jetable avant publication sur IPFS ;
  2. cette clé jetable est elle-même scellée pour la clé publique X25519 du
     destinataire, puis annoncée dans le DHT avec l'identifiant de contenu.

Sans la clé privée du destinataire, le blob récupérable sur IPFS est
indistinguable d'octets aléatoires.
"""

from __future__ import annotations

import contextlib
import json
import time

import cbor2
import nacl.secret
import nacl.utils

from ..crypto.ecc import ECCrypto
from ..crypto.identity import curve_public_key
from ..protocol.message import Message

DEFAULT_TTL_DAYS = 7


def contextlib_suppress():
    """Ignore l'expiration du délai : une fenêtre d'écoute close est normale."""
    import asyncio
    return contextlib.suppress(asyncio.TimeoutError)


class IPFSStorage:
    """
    Client minimal de l'API HTTP d'un démon IPFS local.

    L'absence du démon n'est pas une erreur : elle désactive simplement la
    messagerie différée, conformément au principe de dégradation contrôlée.
    """

    def __init__(self, endpoint: str = "http://127.0.0.1:5001/api/v0/",
                 timeout: float = 10.0) -> None:
        self.endpoint = endpoint.rstrip("/") + "/"
        self.timeout = timeout
        self.available = False

    async def probe(self) -> bool:
        """Teste la disponibilité du démon. Met à jour `available`."""
        try:
            import aiohttp
            async with aiohttp.ClientSession() as s:
                async with s.post(self.endpoint + "version",
                                  timeout=aiohttp.ClientTimeout(total=3)) as r:
                    self.available = r.status == 200
        except Exception:
            self.available = False
        return self.available

    async def add_bytes(self, data: bytes) -> str | None:
        """Publie des octets et retourne leur identifiant de contenu."""
        try:
            import aiohttp
            form = aiohttp.FormData()
            form.add_field("file", data, filename="blob")
            async with aiohttp.ClientSession() as s:
                async with s.post(self.endpoint + "add", data=form,
                                  timeout=aiohttp.ClientTimeout(total=self.timeout)) as r:
                    return (await r.json()).get("Hash")
        except Exception:
            return None

    async def cat(self, cid: str) -> bytes | None:
        """Récupère le contenu associé à un identifiant."""
        try:
            import aiohttp
            async with aiohttp.ClientSession() as s:
                async with s.post(self.endpoint + f"cat?arg={cid}",
                                  timeout=aiohttp.ClientTimeout(total=self.timeout)) as r:
                    return await r.read() if r.status == 200 else None
        except Exception:
            return None

    async def pin(self, cid: str) -> bool:
        """Épingle un contenu afin d'en garantir la conservation locale."""
        try:
            import aiohttp
            async with aiohttp.ClientSession() as s:
                async with s.post(self.endpoint + f"pin/add?arg={cid}",
                                  timeout=aiohttp.ClientTimeout(total=self.timeout)) as r:
                    return r.status == 200
        except Exception:
            return False

    async def unpin(self, cid: str) -> bool:
        try:
            import aiohttp
            async with aiohttp.ClientSession() as s:
                async with s.post(self.endpoint + f"pin/rm?arg={cid}",
                                  timeout=aiohttp.ClientTimeout(total=self.timeout)) as r:
                    return r.status == 200
        except Exception:
            return False

    async def pins(self) -> list[str]:
        try:
            import aiohttp
            async with aiohttp.ClientSession() as s:
                async with s.post(self.endpoint + "pin/ls?type=recursive",
                                  timeout=aiohttp.ClientTimeout(total=self.timeout)) as r:
                    return list((await r.json()).get("Keys", {}).keys())
        except Exception:
            return []

    @staticmethod
    def _topic_arg(topic: str) -> str:
        """
        Encode un nom de sujet au format attendu par l'API IPFS.

        Kubo exige un encodage base64 URL sans remplissage pour les sujets de
        diffusion ; un nom transmis tel quel est refusé.
        """
        import base64
        return base64.urlsafe_b64encode(topic.encode("utf-8")).decode().rstrip("=")

    async def pubsub_collect(self, topic: str, window: float = 2.0) -> list[bytes]:
        """
        Écoute un sujet pendant une fenêtre courte et retourne les messages reçus.

        L'abonnement était absent de la version initiale : le nœud publiait sur
        un canal sans jamais rien y lire. Le flux étant continu, on borne
        l'écoute dans le temps plutôt que de bloquer indéfiniment.
        """
        import asyncio
        import base64
        import json

        messages: list[bytes] = []
        try:
            import aiohttp
            async with aiohttp.ClientSession() as session:
                url = self.endpoint + f"pubsub/sub?arg={self._topic_arg(topic)}"
                async with session.post(url, timeout=aiohttp.ClientTimeout(
                        total=window + 2)) as response:
                    if response.status != 200:
                        return messages

                    async def _read() -> None:
                        async for line in response.content:
                            if not line.strip():
                                continue
                            try:
                                entry = json.loads(line)
                                raw = entry.get("data", "")
                                padding = "=" * (-len(raw) % 4)
                                messages.append(base64.urlsafe_b64decode(raw + padding))
                            except Exception:
                                continue

                    with contextlib_suppress():
                        await asyncio.wait_for(_read(), timeout=window)
        except Exception:
            return messages
        return messages

    async def pubsub_publish(self, topic: str, data: bytes) -> bool:
        try:
            import aiohttp
            form = aiohttp.FormData()
            form.add_field("file", data)
            async with aiohttp.ClientSession() as s:
                async with s.post(
                        self.endpoint + f"pubsub/pub?arg={self._topic_arg(topic)}", data=form,
                                  timeout=aiohttp.ClientTimeout(total=self.timeout)) as r:
                    return r.status == 200
        except Exception:
            return False


class OfflineQueue:
    """
    File des messages destinés à des pairs injoignables.

    Les messages sont toujours conservés localement, même sans IPFS : la
    publication distribuée est une amélioration, pas une condition. Sans démon
    IPFS, le nœud retentera simplement l'envoi direct.
    """

    def __init__(self, db, ipfs: IPFSStorage, identity, ttl_days: int = DEFAULT_TTL_DAYS) -> None:
        self.db = db
        self.ipfs = ipfs
        self.identity = identity
        self.ttl = ttl_days * 86400

    async def enqueue(self, recipient: str, msg: Message,
                      brut_differe: bytes | None = None) -> str | None:
        """
        Met un message en file et tente sa publication distribuée.

        Retourne l'identifiant de contenu si la publication a réussi, None sinon.
        """
        raw = msg.to_bytes()
        now = int(time.time())
        cid = None
        sealed_key = None

        if self.ipfs.available:
            throwaway = nacl.utils.random(nacl.secret.SecretBox.KEY_SIZE)
            nonce = nacl.utils.random(nacl.secret.SecretBox.NONCE_SIZE)
            blob = nacl.secret.SecretBox(throwaway).encrypt(brut_differe or raw, nonce)
            cid = await self.ipfs.add_bytes(blob)
            if cid:
                await self.ipfs.pin(cid)
                try:
                    sealed_key = ECCrypto.encrypt_for(throwaway, curve_public_key(recipient))
                except Exception:
                    cid, sealed_key = None, None

        interne = None
        if getattr(msg, "ouverte", True) and msg.payload is not None:
            import cbor2
            interne = self.db.encrypt(cbor2.dumps({
                "t": msg.header.msg_type.value, "p": msg.payload,
                "g": msg.header.group_id or ""}, canonical=True))
        self.db.execute(
            "INSERT INTO offline_queue (message_id, recipient, ipfs_cid, sealed_key, "
            "payload, created_at, expires_at, attempts, interne) VALUES (?,?,?,?,?,?,?,0,?)",
            (msg.message_id, recipient, cid, sealed_key,
             self.db.encrypt(raw), now, now + self.ttl, interne))
        return cid

    def announcement(self, recipient: str) -> str | None:
        """
        Composition de l'annonce à publier dans le DHT sous « inbox:<pair> ».

        L'annonce ne contient que des identifiants de contenu et des clés
        scellées : elle est publique sans être exploitable.
        """
        rows = self.db.query(
            "SELECT ipfs_cid, sealed_key, expires_at FROM offline_queue "
            "WHERE recipient = ? AND ipfs_cid IS NOT NULL AND expires_at > ?",
            (recipient, int(time.time())))
        if not rows:
            return None
        entries = [{"cid": r["ipfs_cid"], "key": (r["sealed_key"] or b"").hex(),
                    "exp": r["expires_at"]} for r in rows]
        return json.dumps(entries)

    async def collect(self, entries: list[dict]) -> list[Message]:
        """
        Récupère et déscelle les messages annoncés dans notre boîte distribuée.

        Chaque étape peut échouer sans compromettre les suivantes : un blob
        corrompu ou une clé illisible sont simplement ignorés.
        """
        ecc = ECCrypto(self.identity.private_key)
        collected: list[Message] = []
        for entry in entries:
            cid = entry.get("cid")
            key_hex = entry.get("key") or ""
            if not cid or not key_hex:
                continue
            try:
                throwaway = ecc.decrypt(bytes.fromhex(key_hex))
                blob = await self.ipfs.cat(cid)
                if blob is None:
                    continue
                raw = nacl.secret.SecretBox(throwaway).decrypt(blob)
                collected.append(Message.from_bytes(raw))
                await self.ipfs.unpin(cid)
            except Exception:
                continue
        return collected

    def pending(self, recipient: str | None = None) -> list:
        if recipient:
            return self.db.query(
                "SELECT * FROM offline_queue WHERE recipient = ? ORDER BY created_at",
                (recipient,))
        return self.db.query("SELECT * FROM offline_queue ORDER BY created_at")

    def pending_count(self, recipient: str) -> int:
        """Nombre de messages en attente pour un pair, sans les déchiffrer."""
        return self.db.query_one(
            "SELECT COUNT(*) AS n FROM offline_queue WHERE recipient = ?",
            (recipient,))["n"]

    def take_pending_messages(self, recipient: str) -> list[Message]:
        """
        Restitue les messages en file pour un pair redevenu joignable.

        Correctif 17.11 — la file locale ne remettait RIEN : l'enveloppe gardée
        était scellée, et une enveloppe scellée relue n'a pas de signature
        visible ; sa réémission levait une erreur. Et même réémise, elle aurait
        été refusée une fois sa durée de vie (1 h) écoulée. Le message est donc
        reconstruit sous une enveloppe NEUVE (même identifiant, même contenu
        chiffré, horodatage du jour), à signer et sceller avant l'envoi :
        ``_a_resigner`` le signale à l'appelant.
        """
        from ..protocol.message import MessageType
        out = []
        for row in self.pending(recipient):
            try:
                interne = row["interne"] if "interne" in row.keys() else None
                if interne:
                    corps = cbor2.loads(self.db.decrypt(interne))
                    msg = Message.create(self.identity.peer_id, recipient, corps["p"],
                                         MessageType(corps["t"]), group_id=corps.get("g") or None)
                    msg.header.message_id = row["message_id"]
                    msg._a_resigner = True
                else:
                    msg = Message.from_bytes(self.db.decrypt(row["payload"]))
                out.append(msg)
            except Exception:
                continue
        return out

    def remove(self, message_id: str) -> bool:
        return self.db.execute(
            "DELETE FROM offline_queue WHERE message_id = ?", (message_id,)).rowcount > 0

    def purge_expired(self) -> int:
        return self.db.execute(
            "DELETE FROM offline_queue WHERE expires_at < ?", (int(time.time()),)).rowcount

    def count(self) -> int:
        return self.db.query_one("SELECT COUNT(*) AS n FROM offline_queue")["n"]
