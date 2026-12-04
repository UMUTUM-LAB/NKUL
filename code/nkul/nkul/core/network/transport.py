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
import socket
from abc import ABC, abstractmethod
from typing import Awaitable, Callable

import aiohttp
from aiohttp import web

MessageHandler = Callable[[bytes, str], Awaitable[None]]


class TransportError(Exception):
    """Échec d'émission ou de démarrage du transport."""


def ordonner_adresses(adresses: list[str], locales: set[str]) -> list[str]:
    """
    Ordonne les adresses d'un même pair : celles de notre réseau local d'abord.

    Un pair qui publie son adresse locale et son adresse publique se joint par
    la première s'il est sur notre réseau, par la seconde sinon. On compare les
    trois premiers octets aux nôtres ; le reste de l'ordre est conservé.
    """
    prefixes = {a.rsplit(".", 1)[0] for a in locales if a.count(".") == 3}

    def voisine(adresse: str) -> bool:
        hote = adresse.rsplit(":", 1)[0].strip("[]")
        return hote.count(".") == 3 and hote.rsplit(".", 1)[0] in prefixes

    return sorted(adresses, key=lambda a: 0 if voisine(a) else 1)


def port_occupe(port: int, exc: OSError) -> str:
    """Message d'erreur qui dit quoi faire, et pas seulement ce qui a échoué."""
    return (f"Le port {port} est déjà utilisé ({exc.strerror or exc}). "
            "Deux causes fréquentes : une autre instance de NKUL tourne encore "
            "(icône près de l'horloge — quittez-la par son menu), ou un autre "
            "nœud utilise ce même port. Chaque nœud d'une même machine doit "
            f"avoir son propre port : lancez celui-ci avec, par exemple, "
            f"--transport-port {port + 2}.")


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
    async def send(self, endpoint: str, data: bytes, canal: str | None = None) -> bool: ...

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
        # Canaux de retour : connexions ENTRANTES ouvertes par un pair, et par
        # lesquelles on peut lui répondre. Clé de canal -> connexion ; adresse
        # annoncée par le pair -> clé de canal.
        #
        # Sans eux, toute réponse ouvrait une nouvelle connexion vers l'adresse
        # annoncée — que le pare-feu Windows bloque sur l'interface réseau, même
        # entre deux instances d'une même machine. La connexion ouverte par le
        # pair, elle, a déjà prouvé qu'elle passe.
        self._canaux: dict[str, web.WebSocketResponse] = {}
        # Canaux entrants sur lesquels CE nœud a écrit : il y attend donc des
        # réponses (voir Kernel._connexion_attendue).
        self.canaux_ecrits: set[str] = set()
        # Fonction fournie par le noyau : adresses désignant CETTE machine
        # (adresses locales et IP publique de la box). Une connexion vers l'une
        # d'elles passe par 127.0.0.1 : la box ne renvoie généralement pas vers
        # l'intérieur le trafic adressé à sa propre IP publique.
        self.adresses_propres = None
        # Adresses de repli d'un pair : l'adresse locale et l'adresse publique
        # d'un même nœud. Essayées dans l'ordre après l'adresse principale.
        self.alternatives: dict[str, list[str]] = {}
        self._retours: dict[str, str] = {}
        self._tasks: set[asyncio.Task] = set()
        # Fabrique de connecteur : injectée par la passerelle Tor pour router
        # l'ensemble du trafic sortant via SOCKS5.
        self.connector_factory = connector_factory

    # ------------------------------------------------------------- serveur

    async def start(self) -> None:
        """
        Ouvre le port d'écoute, en EXCLUSIVITÉ.

        L'ancienne ouverture passait `reuse_address=True`. Sous Linux, c'est
        anodin : un second programme ne peut toujours pas ouvrir le même port.
        Sous Windows, SO_REUSEADDR permet au contraire à PLUSIEURS programmes
        d'écouter sur le même port à la fois, sans la moindre erreur — Windows
        remet alors chaque connexion entrante à l'un ou à l'autre, au hasard.
        Deux nœuds lancés avec le même port, ou une ancienne instance restée
        dans la zone de notification, se volaient ainsi leurs connexions : une
        demande d'authentification « vers Eric » arrivait chez Alice elle-même,
        qui ne pouvait pas l'ouvrir et la rejetait en silence.

        Sous Windows, SO_EXCLUSIVEADDRUSE interdit ce partage ; ailleurs,
        SO_REUSEADDR garde son sens inoffensif.
        """
        self._runner = web.AppRunner(self._app, access_log=None)
        await self._runner.setup()
        famille = socket.AF_INET6 if ":" in self.host else socket.AF_INET
        prise = socket.socket(famille, socket.SOCK_STREAM)
        try:
            if hasattr(socket, "SO_EXCLUSIVEADDRUSE"):
                prise.setsockopt(socket.SOL_SOCKET, socket.SO_EXCLUSIVEADDRUSE, 1)
            else:
                prise.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
            prise.bind((self.host, self.port))
            prise.listen(128)
            prise.setblocking(False)
        except OSError as exc:
            prise.close()
            await self._runner.cleanup()
            raise TransportError(port_occupe(self.port, exc)) from exc
        self.port = prise.getsockname()[1]          # port réel si 0 était demandé
        self._site = web.SockSite(self._runner, prise)
        await self._site.start()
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
        canal = f"canal-{id(ws)}"
        self._canaux[canal] = ws
        try:
            async for frame in ws:
                if frame.type is aiohttp.WSMsgType.BINARY and self.on_message:
                    # Le traitement est délégué à une tâche : une trame lente ou
                    # hostile ne bloque jamais la réception des suivantes.
                    task = asyncio.create_task(
                        self._dispatch(frame.data, origin, canal))
                    self._tasks.add(task)
                    task.add_done_callback(self._tasks.discard)
                elif frame.type is aiohttp.WSMsgType.ERROR:
                    break
        except Exception:
            pass
        finally:
            self._inbound.discard(ws)
            self._canaux.pop(canal, None)
            self.canaux_ecrits.discard(canal)
            for adresse in [a for a, c in self._retours.items() if c == canal]:
                self._retours.pop(adresse, None)
        return ws

    async def _dispatch(self, data: bytes, origin: str,
                        canal: str | None = None) -> None:
        try:
            if canal is None:
                await self.on_message(data, origin)
            else:
                await self.on_message(data, origin, canal)
        except Exception as exc:
            # Une trame hostile ne doit jamais interrompre le service ; mais une
            # exception qui arrive jusqu'ici n'est pas une trame rejetée — le
            # noyau les rejette proprement en amont —, c'est un défaut interne.
            from ..erreurs import signaler
            signaler(f"traitement d'une trame reçue de {origin}", exc)

    def associer_retour(self, adresse: str, canal: str) -> None:
        """
        Associe l'adresse annoncée d'un pair à la connexion qu'il a ouverte.

        Appelé par le noyau une fois l'enveloppe ouverte et l'expéditeur
        authentifié par sa signature : on ne répond par ce canal qu'à celui qui
        l'a ouvert.
        """
        if adresse and canal in self._canaux:
            self._retours[adresse] = canal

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
        ws = None
        for cible in self._candidats(endpoint):
            try:
                connector = self.connector_factory() if self.connector_factory else None
                session = aiohttp.ClientSession(connector=connector)
                ws = await session.ws_connect(self._url(cible), timeout=8, heartbeat=30)
                break
            except Exception:
                if session is not None:
                    with contextlib.suppress(Exception):
                        await session.close()
                session, ws = None, None
        if ws is None:
            return None
        self._sessions[endpoint] = session
        self._outbound[endpoint] = ws
        task = asyncio.create_task(self._listen(endpoint, ws))
        self._tasks.add(task)
        task.add_done_callback(self._tasks.discard)
        return ws

    def _candidats(self, endpoint: str) -> list[str]:
        """
        Adresses à essayer, dans l'ordre, pour joindre `endpoint`.

        Si l'hôte désigne cette machine (adresse locale ou IP publique de la
        box), on essaie d'abord 127.0.0.1 sur le même port — sauf s'il s'agit de
        notre propre port, auquel cas l'adresse est un autre ordinateur derrière
        la même box, et on la garde telle quelle.
        """
        replis = [a for a in self.alternatives.get(endpoint, []) if a != endpoint]
        if not self.adresses_propres or endpoint.startswith(("ws://", "wss://")):
            return [endpoint] + replis
        if ":" not in endpoint:
            return [endpoint]
        hote, port = endpoint.rsplit(":", 1)
        hote = hote.strip("[]")
        try:
            propres = self.adresses_propres()
        except Exception:
            return [endpoint]
        if hote in propres and hote != "127.0.0.1":
            # Adresse de CETTE machine, ou de notre box vue d'Internet : la
            # boucle locale d'abord (autre nœud de la même machine), puis les
            # adresses de repli (adresse locale d'un voisin derrière la même
            # box), et seulement en dernier l'adresse publique — que la box ne
            # renvoie souvent pas vers l'intérieur.
            locale = [f"127.0.0.1:{port}"] if port != str(self.port) else []
            return locale + replis + [endpoint]
        return [endpoint] + replis

    def ajouter_alternatives(self, principale: str, autres: list[str]) -> None:
        """Mémorise les adresses de repli d'un pair (au plus quatre)."""
        autres = [a for a in autres if a and a != principale]
        if autres:
            self.alternatives[principale] = autres[:4]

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

    async def send(self, endpoint: str, data: bytes, canal: str | None = None) -> bool:
        """
        Émet une trame binaire. Retourne False si le pair est injoignable.

        Ordre de préférence :
          1. une connexion sortante déjà ouverte vers ce pair ;
          2. le canal de retour qu'il a lui-même ouvert vers nous ;
          3. une nouvelle connexion sortante.

        Le canal de retour passe avant l'ouverture d'une connexion neuve : il a
        déjà prouvé qu'il traverse le réseau, là où une nouvelle connexion peut
        être bloquée par un pare-feu — et, bloquée silencieusement, ne céder
        qu'au bout du délai d'attente.
        """
        # Réponse à une requête : sur la connexion même par laquelle elle est
        # arrivée. C'est là que le demandeur l'attend — et la seule qu'il sache
        # reconnaître avant d'avoir ouvert le sceau.
        if canal is not None:
            demandee = self._canaux.get(canal)
            if demandee is not None and not demandee.closed:
                try:
                    await demandee.send_bytes(data)
                    self.canaux_ecrits.add(canal)
                    return True
                except Exception:
                    pass

        existante = self._outbound.get(endpoint)
        if existante is not None and not existante.closed:
            try:
                await existante.send_bytes(data)
                return True
            except Exception:
                self._outbound.pop(endpoint, None)

        canal = self._retours.get(endpoint)
        retour = self._canaux.get(canal) if canal else None
        if retour is not None and not retour.closed:
            try:
                await retour.send_bytes(data)
                self.canaux_ecrits.add(canal)
                return True
            except Exception:
                self._retours.pop(endpoint, None)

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
        if ws is not None and not ws.closed:
            return True
        retour = self._canaux.get(self._retours.get(endpoint, ""))
        return retour is not None and not retour.closed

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
