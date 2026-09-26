"""
nkul/core/tor/native.py — SOCKS5 et protocole de contrôle, sans dépendance.

Le module Tor reposait sur deux bibliothèques tierces : `aiohttp-socks` pour
router le trafic et `stem` pour piloter le démon. Leur absence était la cause la
plus fréquente d'échec — l'utilisateur cochait Tor et rien ne se passait, faute
de deux paquets qu'il ne savait pas devoir installer.

Les deux protocoles employés sont simples et stables : SOCKS5 tient dans la
RFC 1928, et le protocole de contrôle de Tor est un dialogue de lignes de texte.
Les implémenter ici supprime deux dépendances, deux causes de panne, et rend le
comportement entièrement lisible dans ce fichier.

Ce que cela ne supprime pas : le démon Tor lui-même. Réimplémenter le protocole
oignon serait un projet à part entière, et le faire mal offrirait un anonymat
illusoire. NKUL détecte donc une installation existante, y compris celle du
navigateur Tor, qui est de loin la plus répandue.
"""

from __future__ import annotations

import asyncio
import os
import socket
from pathlib import Path

# Codes de la RFC 1928
SOCKS_VERSION = 0x05
AUTH_NONE = 0x00
AUTH_USERPASS = 0x02
CMD_CONNECT = 0x01
ADDR_IPV4 = 0x01
ADDR_DOMAIN = 0x03
ADDR_IPV6 = 0x04

ERREURS_SOCKS = {
    0x01: "défaillance du serveur mandataire",
    0x02: "connexion refusée par les règles du mandataire",
    0x03: "réseau inaccessible",
    0x04: "hôte inaccessible",
    0x05: "connexion refusée par l'hôte distant",
    0x06: "délai d'expiration dépassé",
    0x07: "commande non prise en charge",
    0x08: "type d'adresse non pris en charge",
}


class SocksError(Exception):
    """Échec du dialogue SOCKS5."""


class TorControlError(Exception):
    """Échec du dialogue avec le port de contrôle."""


# ---------------------------------------------------------------------- SOCKS5

async def socks5_handshake(reader: asyncio.StreamReader, writer: asyncio.StreamWriter,
                           host: str, port: int,
                           username: str | None = None,
                           password: str | None = None) -> None:
    """
    Négocie une connexion sortante à travers un mandataire SOCKS5.

    Le nom d'hôte est transmis tel quel au mandataire, jamais résolu localement :
    une résolution locale enverrait une requête DNS en clair au fournisseur
    d'accès et trahirait la destination — c'est l'erreur classique, et elle
    annule l'intérêt de Tor.
    """
    methodes = bytes([AUTH_USERPASS]) if username else bytes([AUTH_NONE])
    writer.write(bytes([SOCKS_VERSION, len(methodes)]) + methodes)
    await writer.drain()

    reponse = await reader.readexactly(2)
    if reponse[0] != SOCKS_VERSION:
        raise SocksError("Le mandataire ne parle pas SOCKS5.")
    if reponse[1] == 0xFF:
        raise SocksError("Aucune méthode d'authentification acceptée.")

    if reponse[1] == AUTH_USERPASS:
        identifiant = (username or "").encode()
        secret = (password or "").encode()
        writer.write(bytes([0x01, len(identifiant)]) + identifiant
                     + bytes([len(secret)]) + secret)
        await writer.drain()
        if (await reader.readexactly(2))[1] != 0x00:
            raise SocksError("Identifiants refusés par le mandataire.")

    cible = host.encode("idna") if not _est_adresse(host) else host.encode()
    if _est_ipv4(host):
        adresse = bytes([ADDR_IPV4]) + socket.inet_aton(host)
    elif _est_ipv6(host):
        adresse = bytes([ADDR_IPV6]) + socket.inet_pton(socket.AF_INET6, host)
    else:
        if len(cible) > 255:
            raise SocksError("Nom d'hôte trop long pour SOCKS5.")
        adresse = bytes([ADDR_DOMAIN, len(cible)]) + cible

    writer.write(bytes([SOCKS_VERSION, CMD_CONNECT, 0x00]) + adresse
                 + port.to_bytes(2, "big"))
    await writer.drain()

    entete = await reader.readexactly(4)
    if entete[1] != 0x00:
        raise SocksError(
            f"Connexion refusée : {ERREURS_SOCKS.get(entete[1], 'motif inconnu')}.")

    # L'adresse liée est lue puis ignorée : seule sa longueur nous importe pour
    # laisser le flux au bon endroit.
    if entete[3] == ADDR_IPV4:
        await reader.readexactly(4)
    elif entete[3] == ADDR_IPV6:
        await reader.readexactly(16)
    elif entete[3] == ADDR_DOMAIN:
        longueur = (await reader.readexactly(1))[0]
        await reader.readexactly(longueur)
    await reader.readexactly(2)


def _est_ipv4(hote: str) -> bool:
    try:
        socket.inet_aton(hote)
        return hote.count(".") == 3
    except OSError:
        return False


def _est_ipv6(hote: str) -> bool:
    try:
        socket.inet_pton(socket.AF_INET6, hote)
        return True
    except OSError:
        return False


def _est_adresse(hote: str) -> bool:
    return _est_ipv4(hote) or _est_ipv6(hote)


def make_connector(socks_host: str, socks_port: int):
    """
    Connecteur aiohttp routant toutes les connexions par le mandataire.

    Le point d'insertion est `_wrap_create_connection` : aiohttp y confie
    l'ouverture du canal, ce qui permet d'intercaler le dialogue SOCKS5 avant de
    rendre la socket négociée à la pile HTTP.
    """
    import aiohttp

    class _SocksConnector(aiohttp.TCPConnector):
        async def _wrap_create_connection(self, protocol_factory, host=None,
                                          port=None, **kwargs):
            kwargs.pop("local_addr", None)
            kwargs.pop("happy_eyeballs_delay", None)
            kwargs.pop("interleave", None)
            reader, writer = await asyncio.open_connection(socks_host, socks_port)
            try:
                await socks5_handshake(reader, writer, host, port)
            except Exception:
                writer.close()
                raise
            sock = writer.get_extra_info("socket").dup()
            writer.transport.pause_reading()
            writer.close()
            return await asyncio.get_running_loop().create_connection(
                protocol_factory, sock=sock,
                ssl=kwargs.get("ssl"), server_hostname=kwargs.get("server_hostname"))

    return _SocksConnector()


async def socks5_open_connection(socks_host: str, socks_port: int,
                                 host: str, port: int):
    """Ouvre un flux vers une destination à travers le mandataire."""
    reader, writer = await asyncio.open_connection(socks_host, socks_port)
    try:
        await socks5_handshake(reader, writer, host, port)
    except Exception:
        writer.close()
        raise
    return reader, writer


# ----------------------------------------------------- protocole de contrôle

class TorControl:
    """
    Dialogue avec le port de contrôle du démon Tor.

    Le protocole est un échange de lignes de texte terminées par CRLF, décrit
    par la spécification de contrôle de Tor. Les trois opérations dont NKUL a
    besoin — s'authentifier, publier un service caché, demander de nouveaux
    circuits — tiennent en quelques lignes.
    """

    def __init__(self, host: str = "127.0.0.1", port: int = 9051,
                 password: str | None = None) -> None:
        self.host = host
        self.port = port
        self.password = password
        self._reader: asyncio.StreamReader | None = None
        self._writer: asyncio.StreamWriter | None = None

    async def connect(self, timeout: float = 10.0) -> None:
        try:
            self._reader, self._writer = await asyncio.wait_for(
                asyncio.open_connection(self.host, self.port), timeout=timeout)
        except Exception as exc:
            raise TorControlError(
                f"Port de contrôle injoignable sur {self.host}:{self.port}. "
                "Ajoutez « ControlPort 9051 » à votre torrc.") from exc
        await self._authenticate()

    async def _authenticate(self) -> None:
        """
        S'authentifie auprès du démon.

        Trois méthodes sont acceptées par Tor : un fichier témoin, un mot de
        passe, ou aucune authentification. La première est la plus répandue et
        ne demande rien à l'utilisateur, à condition de pouvoir lire le fichier.
        """
        methodes = await self._protocol_info()

        if "COOKIE" in methodes or "SAFECOOKIE" in methodes:
            chemin = methodes.get("COOKIEFILE")
            if chemin and Path(chemin).exists():
                try:
                    temoin = Path(chemin).read_bytes().hex()
                    await self._commande(f"AUTHENTICATE {temoin}")
                    return
                except (OSError, TorControlError):
                    pass  # fichier illisible : on tente les autres méthodes

        if self.password:
            secret = self.password.replace('"', '\\"')
            await self._commande(f'AUTHENTICATE "{secret}"')
            return

        await self._commande("AUTHENTICATE")

    async def _protocol_info(self) -> dict:
        """Interroge le démon sur les méthodes d'authentification acceptées."""
        lignes = await self._commande("PROTOCOLINFO 1", tolerant=True)
        methodes: dict = {}
        for ligne in lignes:
            if "AUTH METHODS=" not in ligne:
                continue
            fragment = ligne.split("AUTH METHODS=", 1)[1]
            noms, _, reste = fragment.partition(" ")
            for nom in noms.split(","):
                methodes[nom.strip()] = True
            if "COOKIEFILE=" in reste:
                chemin = reste.split("COOKIEFILE=", 1)[1].strip().strip('"')
                methodes["COOKIEFILE"] = chemin
        return methodes

    async def _commande(self, ligne: str, tolerant: bool = False) -> list[str]:
        """Émet une commande et retourne les lignes de la réponse."""
        if self._writer is None or self._reader is None:
            raise TorControlError("Aucune connexion au port de contrôle.")

        self._writer.write((ligne + "\r\n").encode("utf-8"))
        await self._writer.drain()

        reponses: list[str] = []
        while True:
            brut = await asyncio.wait_for(self._reader.readline(), timeout=30)
            if not brut:
                raise TorControlError("Le démon a fermé la connexion.")
            texte = brut.decode("utf-8", errors="replace").rstrip("\r\n")
            code, separateur, contenu = texte[:3], texte[3:4], texte[4:]
            if code and not code.startswith("2") and not tolerant:
                raise TorControlError(f"Tor a répondu : {texte}")
            reponses.append(contenu)
            if separateur == " ":
                break
        return reponses

    async def add_onion(self, port_service: int, port_local: int) -> str:
        """
        Publie un service caché éphémère et retourne son identifiant.

        La publication n'est pas attendue : elle prend de trente secondes à deux
        minutes, et bloquer le démarrage pendant ce temps donnerait l'impression
        d'une application figée.
        """
        lignes = await self._commande(
            f"ADD_ONION NEW:ED25519-V3 Port={port_service},127.0.0.1:{port_local}")
        for ligne in lignes:
            if ligne.startswith("ServiceID="):
                return ligne.split("=", 1)[1].strip()
        raise TorControlError("Le démon n'a pas retourné d'identifiant de service.")

    async def del_onion(self, service_id: str) -> bool:
        try:
            await self._commande(f"DEL_ONION {service_id}")
            return True
        except TorControlError:
            return False

    async def new_identity(self) -> bool:
        """Demande l'établissement de nouveaux circuits."""
        try:
            await self._commande("SIGNAL NEWNYM")
            return True
        except TorControlError:
            return False

    async def close(self) -> None:
        if self._writer is not None:
            try:
                self._writer.write(b"QUIT\r\n")
                await self._writer.drain()
            except Exception:
                pass
            self._writer.close()
        self._reader = self._writer = None


# ------------------------------------------------------- détection du démon

def emplacements_probables() -> list[Path]:
    """
    Emplacements où un démon Tor est couramment installé.

    Le navigateur Tor embarque son propre démon : c'est de loin l'installation
    la plus répandue, et la plus simple à obtenir pour qui n'est pas
    administrateur de sa machine.
    """
    import sys

    maison = Path.home()
    if sys.platform.startswith("win"):
        return [
            maison / "Desktop/Tor Browser/Browser/TorBrowser/Tor/tor.exe",
            maison / "OneDrive/Desktop/Tor Browser/Browser/TorBrowser/Tor/tor.exe",
            Path("C:/Program Files/Tor Browser/Browser/TorBrowser/Tor/tor.exe"),
            Path("C:/Program Files (x86)/Tor Browser/Browser/TorBrowser/Tor/tor.exe"),
            Path("C:/Tor/tor.exe"),
        ]
    if sys.platform == "darwin":
        return [
            Path("/Applications/Tor Browser.app/Contents/MacOS/Tor/tor"),
            Path("/opt/homebrew/bin/tor"),
            Path("/usr/local/bin/tor"),
        ]
    return [
        Path("/usr/bin/tor"),
        Path("/usr/sbin/tor"),
        Path("/usr/local/bin/tor"),
        maison / ".local/share/torbrowser/tbb/x86_64/tor-browser_en-US/Browser"
                 "/TorBrowser/Tor/tor",
    ]


def trouver_tor() -> Path | None:
    """Chemin du démon Tor s'il est installé, sinon None."""
    import shutil

    trouve = shutil.which("tor")
    if trouve:
        return Path(trouve)
    for chemin in emplacements_probables():
        if chemin.exists():
            return chemin
    return None


async def port_ouvert(host: str, port: int, timeout: float = 3.0) -> bool:
    """Un service écoute-t-il sur ce port ?"""
    try:
        _, writer = await asyncio.wait_for(
            asyncio.open_connection(host, port), timeout=timeout)
        writer.close()
        return True
    except Exception:
        return False
