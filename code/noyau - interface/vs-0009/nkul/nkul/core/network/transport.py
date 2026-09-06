"""
core/network/transport.py — Couche de transport.

`Transport` est l'abstraction pivot de l'extensibilité réseau : aucune couche
supérieure ne connaît l'implémentation employée. C'est ce qui permet au module
Tor de se substituer au transport direct sans qu'une ligne du noyau ne change.

WebSocket est préféré à TCP brut : il franchit les pare-feu et mandataires HTTP,
il est bidirectionnel, et son écosystème asynchrone est mature.
"""

from __future__ import annotations

import asyncio
import contextlib
from abc import ABC, abstractmethod
from typing import Awaitable, Callable

import aiohttp
from aiohttp import web

MessageHandler = Callable[[bytes, str], Awaitable[None]]


class TransportError(Exception):
    """Échec d'émission ou de démarrage du transport."""


class Transport(ABC):
    """Contrat commun à toutes les implémentations de transport."""

    def __init__(self, host: str = "0.0.0.0", port: int = 9468) -> None:
        self.host = host
        self.port = port
        self.on_message: MessageHandler | None = None
        self.running = False

    @abstractmethod
    async def start(self) -> None: ...

    @abstractmethod
    async def stop(self) -> None: ...

    @abstractmethod
    async def send(self, endpoint: str, data: bytes) -> bool: ...

    @abstractmethod
    def is_connected(self, endpoint: str) -> bool: ...


class WebSocketTransport(Transport):
    """
    Serveur et client WebSocket sur une même boucle asyncio.

    Les connexions sortantes sont mises en cache : un échange soutenu avec un
    pair réutilise la même connexion plutôt que d'en rouvrir une à chaque message.
    """

    def __init__(self, host: str = "0.0.0.0", port: int = 9468,
                 connector_factory: Callable[[], object] | None = None) -> None:
        super().__init__(host, port)
        self._app = web.Application(client_max_size=2 * 1024 * 1024)
        self._app.add_routes([web.get("/ws", self._handle_ws)])
        self._runner: web.AppRunner | None = None
        self._site: web.TCPSite | None = None
        self._outbound: dict[str, aiohttp.ClientWebSocketResponse] = {}
        self._sessions: dict[str, aiohttp.ClientSession] = {}
        self._inbound: set[web.WebSocketResponse] = set()
        self._tasks: set[asyncio.Task] = set()
        # Fabrique de connecteur : injectée par la passerelle Tor pour router
        # l'ensemble du trafic sortant via SOCKS5.
        self.connector_factory = connector_factory

    # ------------------------------------------------------------- serveur

    async def start(self) -> None:
        self._runner = web.AppRunner(self._app, access_log=None)
        await self._runner.setup()
        self._site = web.TCPSite(self._runner, self.host, self.port, reuse_address=True)
        try:
            await self._site.start()
        except OSError as exc:
            raise TransportError(f"Port {self.port} indisponible : {exc}") from exc
        self.running = True

    async def stop(self) -> None:
        self.running = False
        for ws in list(self._outbound.values()):
            with contextlib.suppress(Exception):
                await ws.close()
        for session in list(self._sessions.values()):
            with contextlib.suppress(Exception):
                await session.close()
        for ws in list(self._inbound):
            with contextlib.suppress(Exception):
                await ws.close()
        for task in list(self._tasks):
            task.cancel()
        self._outbound.clear()
        self._sessions.clear()
        self._inbound.clear()
        await asyncio.sleep(0)  # laisser aiohttp libérer ses connecteurs
        if self._runner is not None:
            with contextlib.suppress(Exception):
                await self._runner.cleanup()

    async def _handle_ws(self, request: web.Request) -> web.WebSocketResponse:
        ws = web.WebSocketResponse(max_msg_size=2 * 1024 * 1024, heartbeat=30)
        await ws.prepare(request)
        self._inbound.add(ws)
        origin = request.remote or "?"
        try:
            async for frame in ws:
                if frame.type is aiohttp.WSMsgType.BINARY and self.on_message:
                    # Le traitement est délégué à une tâche : une trame lente ou
                    # hostile ne bloque jamais la réception des suivantes.
                    task = asyncio.create_task(self._dispatch(frame.data, origin))
                    self._tasks.add(task)
                    task.add_done_callback(self._tasks.discard)
                elif frame.type is aiohttp.WSMsgType.ERROR:
                    break
        except Exception:
            pass
        finally:
            self._inbound.discard(ws)
        return ws

    async def _dispatch(self, data: bytes, origin: str) -> None:
        try:
            await self.on_message(data, origin)
        except Exception:
            pass  # une trame hostile ne doit jamais interrompre le service

    # --------------------------------------------------------------- client

    @staticmethod
    def _url(endpoint: str) -> str:
        if endpoint.startswith(("ws://", "wss://")):
            return endpoint if endpoint.endswith("/ws") else endpoint.rstrip("/") + "/ws"
        return f"ws://{endpoint}/ws"

    async def _open(self, endpoint: str) -> aiohttp.ClientWebSocketResponse | None:
        existing = self._outbound.get(endpoint)
        if existing is not None and not existing.closed:
            return existing
        self._outbound.pop(endpoint, None)
        old = self._sessions.pop(endpoint, None)
        if old is not None:
            with contextlib.suppress(Exception):
                await old.close()
        session = None
        try:
            connector = self.connector_factory() if self.connector_factory else None
            session = aiohttp.ClientSession(connector=connector)
            ws = await session.ws_connect(self._url(endpoint), timeout=8, heartbeat=30)
        except Exception:
            if session is not None:
                with contextlib.suppress(Exception):
                    await session.close()
            return None
        self._sessions[endpoint] = session
        self._outbound[endpoint] = ws
        task = asyncio.create_task(self._listen(endpoint, ws))
        self._tasks.add(task)
        task.add_done_callback(self._tasks.discard)
        return ws

    async def _listen(self, endpoint: str, ws) -> None:
        """
        Écoute les réponses arrivant sur une connexion sortante.

        La session HTTP est fermée en même temps que la connexion : la laisser
        ouverte accumulerait des descripteurs de fichier à chaque pair devenu
        injoignable.
        """
        try:
            async for frame in ws:
                if frame.type is aiohttp.WSMsgType.BINARY and self.on_message:
                    await self._dispatch(frame.data, endpoint)
        except asyncio.CancelledError:
            raise
        except Exception:
            pass
        finally:
            self._outbound.pop(endpoint, None)
            session = self._sessions.pop(endpoint, None)
            if session is not None:
                with contextlib.suppress(Exception):
                    await session.close()

    async def send(self, endpoint: str, data: bytes) -> bool:
        """Émet une trame binaire. Retourne False si le pair est injoignable."""
        ws = await self._open(endpoint)
        if ws is None:
            return False
        try:
            await ws.send_bytes(data)
            return True
        except Exception:
            self._outbound.pop(endpoint, None)
            return False

    def is_connected(self, endpoint: str) -> bool:
        ws = self._outbound.get(endpoint)
        return ws is not None and not ws.closed

    async def disconnect(self, endpoint: str) -> bool:
        ws = self._outbound.pop(endpoint, None)
        session = self._sessions.pop(endpoint, None)
        for obj in (ws, session):
            if obj is not None:
                with contextlib.suppress(Exception):
                    await obj.close()
        return ws is not None

    def connections(self) -> list[str]:
        return [e for e, ws in self._outbound.items() if not ws.closed]
