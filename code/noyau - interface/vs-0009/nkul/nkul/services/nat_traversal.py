"""
services/nat_traversal.py — Découverte de l'adresse publique par STUN.

Implémentation minimale du protocole STUN (RFC 5389) : une requête de liage est
émise vers un serveur public, qui renvoie l'adresse telle qu'il la voit. Seul
l'attribut XOR-MAPPED-ADDRESS est exploité, le seul dont nous ayons besoin.

L'échec est un cas nominal, pas une erreur : sans réponse STUN, le nœud annonce
son adresse locale et fonctionne en mode LAN.
"""

from __future__ import annotations

import asyncio
import os
import socket
import struct

MAGIC_COOKIE = 0x2112A442
BINDING_REQUEST = 0x0001
XOR_MAPPED_ADDRESS = 0x0020
MAPPED_ADDRESS = 0x0001


class NATTraverser:
    """Interroge successivement les serveurs STUN configurés."""

    def __init__(self, servers: list | None = None, timeout: float = 2.5) -> None:
        self.servers = [tuple(s) for s in (servers or [("stun.l.google.com", 19302)])]
        self.timeout = timeout
        self.public_ip: str | None = None
        self.public_port: int | None = None

    async def get_public_ip(self) -> str | None:
        """
        Retourne l'adresse publique, ou None si aucun serveur ne répond.

        Les serveurs sont interrogés en parallèle : hors connexion, une requête
        séquentielle imposerait au démarrage la somme de tous les délais
        d'attente, ce qui se remarque immédiatement à l'usage.
        """
        if not self.servers:
            return None
        loop = asyncio.get_running_loop()
        tasks = [loop.run_in_executor(None, self._query, host, port)
                 for host, port in self.servers]
        try:
            results = await asyncio.wait_for(
                asyncio.gather(*tasks, return_exceptions=True),
                timeout=self.timeout + 1.0)
        except asyncio.TimeoutError:
            return None
        for result in results:
            if isinstance(result, tuple):
                self.public_ip, self.public_port = result
                return self.public_ip
        return None

    def _query(self, host: str, port: int) -> tuple[str, int] | None:
        """Requête STUN synchrone, exécutée hors de la boucle asyncio."""
        transaction = os.urandom(12)
        request = struct.pack(">HHI", BINDING_REQUEST, 0, MAGIC_COOKIE) + transaction
        sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        sock.settimeout(self.timeout)
        try:
            sock.sendto(request, (host, port))
            data, _ = sock.recvfrom(2048)
        except (socket.timeout, OSError):
            return None
        finally:
            sock.close()

        if len(data) < 20 or data[8:20] != transaction:
            return None
        return self._parse(data)

    @staticmethod
    def _parse(data: bytes) -> tuple[str, int] | None:
        """Extrait l'adresse de la réponse, en gérant la variante XOR."""
        length = struct.unpack(">H", data[2:4])[0]
        offset, end = 20, 20 + length
        while offset + 4 <= end and offset + 4 <= len(data):
            attr_type, attr_len = struct.unpack(">HH", data[offset:offset + 4])
            value = data[offset + 4: offset + 4 + attr_len]
            if attr_type in (XOR_MAPPED_ADDRESS, MAPPED_ADDRESS) and len(value) >= 8:
                family = value[1]
                if family == 0x01:  # IPv4
                    raw_port = struct.unpack(">H", value[2:4])[0]
                    raw_ip = value[4:8]
                    if attr_type == XOR_MAPPED_ADDRESS:
                        raw_port ^= (MAGIC_COOKIE >> 16)
                        raw_ip = bytes(b ^ c for b, c in
                                       zip(raw_ip, struct.pack(">I", MAGIC_COOKIE)))
                    return socket.inet_ntoa(raw_ip), raw_port
            offset += 4 + attr_len + ((4 - attr_len % 4) % 4)  # padding sur 4 octets
        return None
