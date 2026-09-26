"""
core/tor/gateway.py — Anonymat réseau optionnel par Tor.

Ce module illustre le bénéfice de l'architecture en couches : il s'insère sans
qu'aucune ligne du noyau, du protocole ou de la cryptographie ne soit modifiée.
Son absence n'empêche ni l'importation, ni le démarrage du nœud.

Deux modes :
  · socks5         — tout le trafic sortant transite par le proxy Tor local ;
  · hidden_service — le nœud publie en outre une adresse .onion.

Contrainte structurelle : Tor ne relaie que le protocole TCP. Le DHT Kademlia,
natif en UDP, est donc désactivé dès l'activation, au profit de la découverte
locale et des points de terminaison .onion explicitement échangés.
"""

from __future__ import annotations

import asyncio
import contextlib
import socket

from .native import (
    TorControl, TorControlError, make_connector, port_ouvert, trouver_tor,
)

# Conservés pour compatibilité : SOCKS5 et le protocole de contrôle sont
# désormais implémentés dans native.py, sans dépendance tierce.
HAS_SOCKS = True
HAS_STEM = True


class TorError(Exception):
    """Le mode Tor n'a pas pu être activé."""


class TorConfig:
    """Paramètres du module Tor, avec validation."""

    def __init__(self, data: dict | None = None) -> None:
        data = data or {}
        self.enabled: bool = bool(data.get("enabled", False))
        self.mode: str = data.get("mode", "socks5")
        self.socks_host: str = data.get("socks_host", "127.0.0.1")
        self.socks_port: int = int(data.get("socks_port", 9050))
        self.control_port: int = int(data.get("control_port", 9051))
        self.control_password = data.get("control_password")
        self.hidden_service_port: int = int(data.get("hidden_service_port", 8468))

    @property
    def proxy_url(self) -> str:
        # socks5h : la résolution de noms passe aussi par Tor, ce qui évite la
        # fuite de requêtes DNS vers le fournisseur d'accès — erreur classique.
        return f"socks5h://{self.socks_host}:{self.socks_port}"

    def validate(self) -> list[str]:
        errors = []
        if self.mode not in ("socks5", "hidden_service"):
            errors.append("tor.mode doit valoir « socks5 » ou « hidden_service »")
        for label, port in (("socks_port", self.socks_port),
                            ("control_port", self.control_port)):
            if not (1 <= port <= 65535):
                errors.append(f"tor.{label} : port invalide")
        return errors


class TorSocks5Proxy:
    """Fabrique de connecteurs aiohttp routés par le proxy SOCKS5 de Tor."""

    def __init__(self, config: TorConfig) -> None:
        self.config = config

    def connector(self):
        """Nouveau connecteur SOCKS5 — un par session aiohttp."""
        return make_connector(self.config.socks_host, self.config.socks_port)

    async def check(self) -> bool:
        """Vérifie que le démon Tor écoute effectivement sur son port SOCKS5."""
        return await port_ouvert(self.config.socks_host, self.config.socks_port)


class TorHiddenService:
    """Crée et publie un service caché éphémère via le port de contrôle."""

    def __init__(self, config: TorConfig) -> None:
        self.config = config
        self._controle: TorControl | None = None
        self.service_id: str | None = None

    @property
    def onion_address(self) -> str | None:
        return f"{self.service_id}.onion" if self.service_id else None

    async def start(self, local_port: int, timeout: float = 45.0) -> str:
        """
        Publie un service caché éphémère et retourne son adresse.

        L'attente de publication est délibérément abandonnée. Elle bloquait le
        démarrage du nœud pendant une à deux minutes, sans le moindre signe :
        l'utilisateur voyait l'application figée. L'adresse est disponible
        immédiatement ; le service devient joignable quelques dizaines de
        secondes plus tard, une fois l'annonce propagée.
        """
        controle = TorControl(self.config.socks_host, self.config.control_port,
                              self.config.control_password)
        try:
            await asyncio.wait_for(controle.connect(), timeout=timeout)
            self.service_id = await asyncio.wait_for(
                controle.add_onion(self.config.hidden_service_port, local_port),
                timeout=timeout)
        except asyncio.TimeoutError as exc:
            await controle.close()
            raise TorError(
                f"Le port de contrôle n'a pas répondu en {timeout:.0f} s.") from exc
        except TorControlError as exc:
            await controle.close()
            raise TorError(str(exc)) from exc
        self._controle = controle
        return self.onion_address

    async def stop(self) -> None:
        if self._controle is None:
            return
        if self.service_id:
            await self._controle.del_onion(self.service_id)
        await self._controle.close()
        self._controle = None
        self.service_id = None


# Diagnostic : chaque point est soit satisfait, soit accompagné du geste exact
# qui le corrige. Un message du type « Tor indisponible » n'aide personne.
INSTALLATION_TOR = {
    "win32": "Téléchargez le navigateur Tor sur torproject.org, installez-le, "
             "puis lancez-le et laissez-le ouvert. NKUL détectera son démon.",
    "darwin": "Installez le navigateur Tor depuis torproject.org et laissez-le "
              "ouvert, ou installez le service : brew install tor, "
              "puis brew services start tor",
    "linux": "Installez Tor : sudo apt install tor, puis sudo systemctl start tor. "
             "À défaut, le navigateur Tor de torproject.org convient aussi.",
}


def conseil_installation() -> str:
    """
    Marche à suivre pour obtenir un démon Tor, selon le système.

    Le navigateur Tor est privilégié dans le conseil : il embarque son propre
    démon, s'installe sans droits d'administrateur, et c'est l'installation de
    loin la plus répandue.
    """
    import sys
    for prefixe, conseil in INSTALLATION_TOR.items():
        if sys.platform.startswith(prefixe):
            return conseil
    return INSTALLATION_TOR["linux"]


class TorGateway:
    """Point d'entrée unique du module : active, désactive, rend compte."""

    def __init__(self, config: dict, kernel) -> None:
        self.config = TorConfig(config)
        self.kernel = kernel
        self.proxy = TorSocks5Proxy(self.config)
        self.hidden = TorHiddenService(self.config)
        self.active = False
        self._dht_was_enabled = False

    async def diagnose(self) -> list[dict]:
        """
        Contrôle chaque condition nécessaire à Tor, une par une.

        Cocher une case et ne rien constater est la pire expérience possible :
        l'utilisateur ignore si le réglage a été pris en compte, si le logiciel
        est en cause, ou s'il manque quelque chose sur sa machine. Chaque point
        est donc vérifié séparément, et son échec s'accompagne du geste qui le
        corrige.
        """
        points: list[dict] = []

        binaire = trouver_tor()
        points.append({
            "nom": "Logiciel Tor installé",
            "ok": binaire is not None,
            "detail": str(binaire) if binaire else "",
            "remede": "" if binaire else conseil_installation(),
        })

        joignable = await self.proxy.check()
        points.append({
            "nom": f"Démon Tor à l'écoute sur "
                   f"{self.config.socks_host}:{self.config.socks_port}",
            "ok": joignable,
            "remede": "" if joignable else (
                "Lancez le navigateur Tor et laissez-le ouvert."
                if binaire else conseil_installation()),
        })

        if self.config.mode == "hidden_service":
            ouvert = await port_ouvert(self.config.socks_host,
                                       self.config.control_port)
            points.append({
                "nom": f"Port de contrôle {self.config.control_port}",
                "ok": ouvert,
                "remede": "" if ouvert else
                          "Ajoutez « ControlPort 9051 » à votre fichier torrc, "
                          "puis redémarrez Tor.",
            })
        return points

    async def activate(self) -> dict:
        """
        Active le routage anonyme.

        Retourne un rapport plutôt que de lever : l'indisponibilité de Tor ne
        doit pas empêcher le nœud de démarrer en mode clair si l'utilisateur
        l'accepte.
        """
        report: dict = {"actif": False, "mode": self.config.mode, "onion": None, "erreurs": []}

        points = await self.diagnose()
        report["diagnostic"] = points
        manquants = [p for p in points if not p["ok"]]
        if manquants:
            report["erreurs"] = [
                f"{p['nom']} — {p['remede']}" if p["remede"] else p["nom"]
                for p in manquants]
            return report

        # Le transport sortant est encapsulé : aucune ligne du noyau ne change.
        if self.kernel.transport is not None:
            self.kernel.transport.connector_factory = self.proxy.connector

        # Tor ne relaie pas UDP : le DHT Kademlia devient inopérant.
        self._dht_was_enabled = self.kernel.dht.available
        if self._dht_was_enabled:
            await self.kernel.dht.stop()
            report["dht"] = "désactivé (Tor ne relaie que TCP)"

        if self.config.mode == "hidden_service":
            try:
                report["onion"] = await self.hidden.start(self.kernel.transport.port)
                report["publication"] = (
                    "Adresse créée. Elle devient joignable une fois l'annonce "
                    "propagée sur le réseau Tor, en général sous une minute.")
            except TorError as exc:
                report["erreurs"].append(str(exc))

        self.active = True
        report["actif"] = True
        return report

    async def deactivate(self) -> bool:
        """Rétablit le transport direct et, le cas échéant, le DHT."""
        if not self.active:
            return False
        if self.kernel.transport is not None:
            self.kernel.transport.connector_factory = None
        await self.hidden.stop()
        if self._dht_was_enabled:
            with contextlib.suppress(Exception):
                await self.kernel.dht.listen()
                await self.kernel.dht.bootstrap()
        self.active = False
        return True

    async def new_identity(self) -> bool:
        """Demande au démon Tor l'établissement de nouveaux circuits."""
        controle = TorControl(self.config.socks_host, self.config.control_port,
                              self.config.control_password)
        try:
            await controle.connect()
            return await controle.new_identity()
        except (TorError, TorControlError, OSError):
            return False
        finally:
            await controle.close()

    def status(self) -> dict:
        return {
            "actif": self.active,
            "mode": self.config.mode,
            "socks": f"{self.config.socks_host}:{self.config.socks_port}",
            "onion": self.hidden.onion_address,
            "binaire": str(trouver_tor() or ""),
        }
