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

try:
    from aiohttp_socks import ProxyConnector
    HAS_SOCKS = True
except ImportError:  # pragma: no cover
    ProxyConnector = None
    HAS_SOCKS = False

try:
    from stem.control import Controller
    HAS_STEM = True
except ImportError:  # pragma: no cover
    Controller = None
    HAS_STEM = False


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
        if self.mode == "hidden_service" and not HAS_STEM:
            errors.append("le mode service caché exige la bibliothèque « stem »")
        if not HAS_SOCKS:
            errors.append("le routage SOCKS5 exige la bibliothèque « aiohttp-socks »")
        return errors


class TorSocks5Proxy:
    """Fabrique de connecteurs aiohttp routés par le proxy SOCKS5 de Tor."""

    def __init__(self, config: TorConfig) -> None:
        self.config = config

    def connector(self):
        """Nouveau connecteur SOCKS5 — un par session aiohttp."""
        if not HAS_SOCKS:
            raise TorError("Bibliothèque « aiohttp-socks » absente.")
        return ProxyConnector.from_url(self.config.proxy_url)

    async def check(self) -> bool:
        """Vérifie que le démon Tor écoute effectivement sur son port SOCKS5."""
        def _probe() -> bool:
            try:
                with socket.create_connection(
                        (self.config.socks_host, self.config.socks_port), timeout=3):
                    return True
            except OSError:
                return False
        return await asyncio.get_running_loop().run_in_executor(None, _probe)


class TorHiddenService:
    """Crée et publie un service caché éphémère via le port de contrôle."""

    def __init__(self, config: TorConfig) -> None:
        self.config = config
        self._controller = None
        self.service_id: str | None = None

    @property
    def onion_address(self) -> str | None:
        return f"{self.service_id}.onion" if self.service_id else None

    async def start(self, local_port: int) -> str:
        if not HAS_STEM:
            raise TorError("Bibliothèque « stem » absente.")

        def _start() -> str:
            controller = Controller.from_port(port=self.config.control_port)
            controller.authenticate(password=self.config.control_password)
            result = controller.create_ephemeral_hidden_service(
                {self.config.hidden_service_port: local_port},
                await_publication=True)
            self._controller = controller
            return result.service_id

        try:
            self.service_id = await asyncio.get_running_loop().run_in_executor(None, _start)
        except Exception as exc:
            raise TorError(f"Publication du service caché impossible : {exc}") from exc
        return self.onion_address

    async def stop(self) -> None:
        if self._controller is None:
            return

        def _stop() -> None:
            with contextlib.suppress(Exception):
                if self.service_id:
                    self._controller.remove_ephemeral_hidden_service(self.service_id)
                self._controller.close()

        await asyncio.get_running_loop().run_in_executor(None, _stop)
        self._controller = None
        self.service_id = None


class TorGateway:
    """Point d'entrée unique du module : active, désactive, rend compte."""

    def __init__(self, config: dict, kernel) -> None:
        self.config = TorConfig(config)
        self.kernel = kernel
        self.proxy = TorSocks5Proxy(self.config)
        self.hidden = TorHiddenService(self.config)
        self.active = False
        self._dht_was_enabled = False

    async def activate(self) -> dict:
        """
        Active le routage anonyme.

        Retourne un rapport plutôt que de lever : l'indisponibilité de Tor ne
        doit pas empêcher le nœud de démarrer en mode clair si l'utilisateur
        l'accepte.
        """
        report: dict = {"actif": False, "mode": self.config.mode, "onion": None, "erreurs": []}

        errors = self.config.validate()
        if errors:
            report["erreurs"] = errors
            return report

        if not await self.proxy.check():
            report["erreurs"].append(
                f"Démon Tor injoignable sur {self.config.socks_host}:{self.config.socks_port}")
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
                onion = await self.hidden.start(self.kernel.transport.port)
                report["onion"] = onion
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
        if not HAS_STEM:
            return False

        def _signal() -> bool:
            from stem import Signal
            with contextlib.suppress(Exception):
                with Controller.from_port(port=self.config.control_port) as c:
                    c.authenticate(password=self.config.control_password)
                    c.signal(Signal.NEWNYM)
                    return True
            return False

        return await asyncio.get_running_loop().run_in_executor(None, _signal)

    def status(self) -> dict:
        return {
            "actif": self.active,
            "mode": self.config.mode,
            "socks": f"{self.config.socks_host}:{self.config.socks_port}",
            "onion": self.hidden.onion_address,
            "socks_disponible": HAS_SOCKS,
            "stem_disponible": HAS_STEM,
        }
