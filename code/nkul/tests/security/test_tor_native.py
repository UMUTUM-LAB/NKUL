"""
tests/security/test_tor_native.py — SOCKS5 et protocole de contrôle natifs.

Le module Tor dépendait de deux bibliothèques tierces — `aiohttp-socks` et
`stem` — dont l'absence était la cause la plus fréquente d'échec : l'utilisateur
cochait Tor et rien ne se produisait, faute de deux paquets qu'il ne savait pas
devoir installer. Les deux protocoles sont désormais implémentés dans le projet.

SOCKS5 est éprouvé contre un mandataire de test écrit ici : le comportement est
ainsi vérifié sans dépendre d'un démon Tor ni d'un accès au réseau. Le protocole
de contrôle est éprouvé contre un démon simulé, fidèle au dialogue réel.

    pytest tests/security/test_tor_native.py -v
"""

from __future__ import annotations

import asyncio
import socket
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from nkul.core.tor.native import (
    ADDR_DOMAIN, ADDR_IPV4, SocksError, TorControl, TorControlError,
    port_ouvert, socks5_handshake, socks5_open_connection, trouver_tor,
)


# ======================================================= mandataire de test

class MandataireSocks:
    """
    Mandataire SOCKS5 minimal, conforme à la RFC 1928.

    Il enregistre la destination demandée, ce qui permet de vérifier que le nom
    d'hôte est bien transmis au mandataire plutôt que résolu localement — la
    résolution locale enverrait une requête DNS en clair et trahirait la
    destination.
    """

    def __init__(self, refuser: int = 0x00, exiger_identifiants: bool = False) -> None:
        self.refuser = refuser
        self.exiger_identifiants = exiger_identifiants
        self.demandes: list[tuple[str, int]] = []
        self.serveur: asyncio.AbstractServer | None = None
        self.port = 0

    async def demarrer(self) -> int:
        self.serveur = await asyncio.start_server(self._servir, "127.0.0.1", 0)
        self.port = self.serveur.sockets[0].getsockname()[1]
        return self.port

    async def arreter(self) -> None:
        if self.serveur is not None:
            self.serveur.close()
            await self.serveur.wait_closed()

    async def _servir(self, reader: asyncio.StreamReader,
                      writer: asyncio.StreamWriter) -> None:
        try:
            entete = await reader.readexactly(2)
            methodes = await reader.readexactly(entete[1])
            choix = 0x02 if self.exiger_identifiants else 0x00
            if choix == 0x02 and 0x02 not in methodes:
                writer.write(bytes([0x05, 0xFF]))
                await writer.drain()
                return
            writer.write(bytes([0x05, choix]))
            await writer.drain()

            if choix == 0x02:
                await reader.readexactly(1)
                longueur = (await reader.readexactly(1))[0]
                await reader.readexactly(longueur)
                longueur = (await reader.readexactly(1))[0]
                await reader.readexactly(longueur)
                writer.write(bytes([0x01, 0x00]))
                await writer.drain()

            requete = await reader.readexactly(4)
            if requete[3] == ADDR_DOMAIN:
                longueur = (await reader.readexactly(1))[0]
                hote = (await reader.readexactly(longueur)).decode()
            elif requete[3] == ADDR_IPV4:
                hote = socket.inet_ntoa(await reader.readexactly(4))
            else:
                hote = "ipv6"
                await reader.readexactly(16)
            port = int.from_bytes(await reader.readexactly(2), "big")
            self.demandes.append((hote, port))

            writer.write(bytes([0x05, self.refuser, 0x00, ADDR_IPV4])
                         + socket.inet_aton("127.0.0.1") + (0).to_bytes(2, "big"))
            await writer.drain()

            if self.refuser == 0x00:
                writer.write(b"BONJOUR")     # charge utile de contrôle
                await writer.drain()
        except Exception:
            pass
        finally:
            writer.close()


@pytest.mark.asyncio
async def test_socks5_transmet_le_nom_sans_le_resoudre():
    """
    Le nom d'hôte doit partir tel quel vers le mandataire.

    Le résoudre localement enverrait une requête DNS en clair au fournisseur
    d'accès : c'est l'erreur classique, et elle annule l'intérêt de Tor.
    """
    mandataire = MandataireSocks()
    port = await mandataire.demarrer()

    reader, writer = await socks5_open_connection(
        "127.0.0.1", port, "exemple.onion", 9468)
    assert mandataire.demandes == [("exemple.onion", 9468)]
    assert await reader.read(7) == b"BONJOUR"
    writer.close()
    await mandataire.arreter()


@pytest.mark.asyncio
async def test_socks5_accepte_une_adresse_numerique():
    mandataire = MandataireSocks()
    port = await mandataire.demarrer()
    _, writer = await socks5_open_connection("127.0.0.1", port, "203.0.113.7", 443)
    assert mandataire.demandes == [("203.0.113.7", 443)]
    writer.close()
    await mandataire.arreter()


@pytest.mark.asyncio
async def test_socks5_gere_l_authentification():
    mandataire = MandataireSocks(exiger_identifiants=True)
    port = await mandataire.demarrer()

    reader, writer = await asyncio.open_connection("127.0.0.1", port)
    await socks5_handshake(reader, writer, "exemple.onion", 9468,
                           username="nkul", password="secret")
    assert mandataire.demandes == [("exemple.onion", 9468)]
    writer.close()
    await mandataire.arreter()


@pytest.mark.asyncio
async def test_socks5_signale_un_refus_de_maniere_lisible():
    """Chaque code de refus de la RFC doit produire un motif compréhensible."""
    for code, fragment in ((0x05, "refusée"), (0x04, "inaccessible"),
                           (0x06, "délai")):
        mandataire = MandataireSocks(refuser=code)
        port = await mandataire.demarrer()
        with pytest.raises(SocksError, match=fragment):
            await socks5_open_connection("127.0.0.1", port, "exemple.onion", 9468)
        await mandataire.arreter()


@pytest.mark.asyncio
async def test_socks5_rejette_un_mandataire_non_conforme():
    async def _servir(reader, writer):
        await reader.readexactly(2)
        writer.write(bytes([0x04, 0x00]))    # mauvaise version
        await writer.drain()
        writer.close()

    serveur = await asyncio.start_server(_servir, "127.0.0.1", 0)
    port = serveur.sockets[0].getsockname()[1]
    with pytest.raises(SocksError, match="SOCKS5"):
        await socks5_open_connection("127.0.0.1", port, "exemple.onion", 9468)
    serveur.close()
    await serveur.wait_closed()


# ============================================= protocole de contrôle simulé

class ControleSimule:
    """
    Démon Tor simulé, limité au dialogue de contrôle.

    Il reproduit les réponses réelles : PROTOCOLINFO, AUTHENTICATE, ADD_ONION,
    SIGNAL et DEL_ONION. Cela permet d'éprouver notre client sans exiger un
    démon, et de provoquer des refus qu'un démon réel ne produirait pas à la
    demande.
    """

    def __init__(self, refuser_authentification: bool = False) -> None:
        self.refuser = refuser_authentification
        self.commandes: list[str] = []
        self.serveur: asyncio.AbstractServer | None = None
        self.port = 0
        self.services: set[str] = set()

    async def demarrer(self) -> int:
        self.serveur = await asyncio.start_server(self._servir, "127.0.0.1", 0)
        self.port = self.serveur.sockets[0].getsockname()[1]
        return self.port

    async def arreter(self) -> None:
        if self.serveur is not None:
            self.serveur.close()
            await self.serveur.wait_closed()

    async def _servir(self, reader, writer) -> None:
        try:
            while True:
                brut = await reader.readline()
                if not brut:
                    break
                ligne = brut.decode().strip()
                self.commandes.append(ligne)

                if ligne.startswith("PROTOCOLINFO"):
                    writer.write(b'250-PROTOCOLINFO 1\r\n'
                                 b'250-AUTH METHODS=NULL\r\n'
                                 b'250 OK\r\n')
                elif ligne.startswith("AUTHENTICATE"):
                    writer.write(b"515 Authentication failed\r\n" if self.refuser
                                 else b"250 OK\r\n")
                elif ligne.startswith("ADD_ONION"):
                    identifiant = "abcdefghijklmnop" * 3 + "qrst"
                    self.services.add(identifiant)
                    writer.write(f"250-ServiceID={identifiant}\r\n"
                                 "250 OK\r\n".encode())
                elif ligne.startswith("DEL_ONION"):
                    self.services.discard(ligne.split()[-1])
                    writer.write(b"250 OK\r\n")
                elif ligne.startswith("SIGNAL"):
                    writer.write(b"250 OK\r\n")
                elif ligne.startswith("QUIT"):
                    writer.write(b"250 closing connection\r\n")
                    await writer.drain()
                    break
                else:
                    writer.write(b"510 Unrecognized command\r\n")
                await writer.drain()
        except Exception:
            pass
        finally:
            writer.close()


@pytest.mark.asyncio
async def test_controle_cycle_complet():
    """Authentification, publication, rotation de circuits, retrait."""
    demon = ControleSimule()
    port = await demon.demarrer()

    controle = TorControl("127.0.0.1", port)
    await controle.connect()
    assert any(c.startswith("AUTHENTICATE") for c in demon.commandes)

    identifiant = await controle.add_onion(8468, 19468)
    assert identifiant in demon.services
    assert any("ADD_ONION NEW:ED25519-V3 Port=8468,127.0.0.1:19468" in c
               for c in demon.commandes)

    assert await controle.new_identity()
    assert any(c == "SIGNAL NEWNYM" for c in demon.commandes)

    assert await controle.del_onion(identifiant)
    assert identifiant not in demon.services

    await controle.close()
    await demon.arreter()


@pytest.mark.asyncio
async def test_controle_signale_un_refus_d_authentification():
    demon = ControleSimule(refuser_authentification=True)
    port = await demon.demarrer()
    controle = TorControl("127.0.0.1", port)
    with pytest.raises(TorControlError):
        await controle.connect()
    await controle.close()
    await demon.arreter()


@pytest.mark.asyncio
async def test_controle_signale_un_port_ferme():
    controle = TorControl("127.0.0.1", 1)
    with pytest.raises(TorControlError, match="injoignable"):
        await controle.connect()


# ============================================================ détection locale

def test_detection_du_demon_ne_leve_jamais():
    """La détection doit répondre, installé ou non, sans jamais échouer."""
    resultat = trouver_tor()
    assert resultat is None or resultat.exists()


@pytest.mark.asyncio
async def test_port_ouvert_repond_faux_sans_service():
    assert await port_ouvert("127.0.0.1", 1, timeout=1.0) is False


def test_plus_aucune_dependance_tierce():
    """
    Non-régression : le module ne doit plus importer aiohttp-socks ni stem.

    Leur absence était la cause la plus fréquente d'échec d'activation.
    """
    source = (Path(__file__).resolve().parents[2]
              / "nkul/core/tor").rglob("*.py")
    for fichier in source:
        texte = fichier.read_text(encoding="utf-8")
        assert "import aiohttp_socks" not in texte
        assert "from aiohttp_socks" not in texte
        assert "from stem" not in texte
        assert "import stem" not in texte
