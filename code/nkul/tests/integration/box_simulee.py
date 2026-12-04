"""
tests/integration/box_simulee.py — Une box domestique simulée.

Répond en NAT-PMP (UDP) et en UPnP (SSDP en unicast, description XML, SOAP),
comme le ferait une vraie box, et tient la table de ses redirections. Des
réglages reproduisent les cas difficiles : UPnP seul, port déjà réservé,
baux permanents exigés, adresse extérieure en CGNAT, description hostile.
"""

from __future__ import annotations

import asyncio
import socket
import struct

from aiohttp import web


class BoxSimulee:
    def __init__(self, *, natpmp: bool = True, upnp: bool = True,
                 adresse_externe: str = "41.202.100.7",
                 ports_reserves: set[int] | None = None,
                 baux_permanents: bool = False,
                 description_hostile: str | None = None) -> None:
        self.natpmp = natpmp
        self.upnp = upnp
        self.adresse_externe = adresse_externe
        self.ports_reserves = ports_reserves or set()
        self.baux_permanents = baux_permanents
        self.description_hostile = description_hostile
        self.table: dict[tuple[str, int], dict] = {}     # (protocole, port) -> entrée
        self.port_natpmp = 0
        self.port_ssdp = 0
        self.port_http = 0
        self._transports = []
        self._runner = None

    # --------------------------------------------------------------- NAT-PMP

    class _NatPmp(asyncio.DatagramProtocol):
        def __init__(self, box):
            self.box = box

        def connection_made(self, transport):
            self.transport = transport

        def datagram_received(self, data, addr):
            box = self.box
            if not box.natpmp or len(data) < 2 or data[0] != 0:
                return
            opcode = data[1]
            if opcode == 0:
                self.transport.sendto(struct.pack(">BBHI", 0, 128, 0, 1)
                                      + socket.inet_aton(box.adresse_externe), addr)
                return
            if opcode in (1, 2) and len(data) >= 12:
                _, _, _, interne, externe, bail = struct.unpack(">BBHHHI", data[:12])
                protocole = "TCP" if opcode == 2 else "UDP"
                if bail == 0:
                    box.table.pop((protocole, interne), None)
                    attribue = 0
                elif interne in box.ports_reserves:
                    attribue = interne + 1          # la box propose un autre port
                    box.table[(protocole, interne)] = {"externe": attribue, "bail": bail}
                else:
                    attribue = externe or interne
                    box.table[(protocole, interne)] = {"externe": attribue, "bail": bail,
                                                       "client": addr[0]}
                self.transport.sendto(struct.pack(">BBHIHHI", 0, 128 + opcode, 0, 1,
                                                  interne, attribue, bail), addr)

    # ------------------------------------------------------------------ SSDP

    class _Ssdp(asyncio.DatagramProtocol):
        def __init__(self, box):
            self.box = box

        def connection_made(self, transport):
            self.transport = transport

        def datagram_received(self, data, addr):
            if not self.box.upnp or not data.startswith(b"M-SEARCH"):
                return
            reponse = ("HTTP/1.1 200 OK\r\nCACHE-CONTROL: max-age=120\r\n"
                       f"LOCATION: http://127.0.0.1:{self.box.port_http}/desc.xml\r\n"
                       "ST: urn:schemas-upnp-org:device:InternetGatewayDevice:1\r\n\r\n")
            self.transport.sendto(reponse.encode("ascii"), addr)

    # ------------------------------------------------------------ HTTP / SOAP

    DESCRIPTION = """<?xml version="1.0"?>
<root xmlns="urn:schemas-upnp-org:device-1-0"><device>
 <deviceType>urn:schemas-upnp-org:device:InternetGatewayDevice:1</deviceType>
 <deviceList><device><deviceList><device>
  <serviceList><service>
   <serviceType>urn:schemas-upnp-org:service:WANIPConnection:1</serviceType>
   <controlURL>/ctl/IPConn</controlURL>
  </service></serviceList>
 </device></deviceList></device></deviceList>
</device></root>"""

    async def _description(self, _requete):
        return web.Response(text=self.description_hostile or self.DESCRIPTION,
                            content_type="text/xml")

    @staticmethod
    def _valeur(corps: str, nom: str) -> str:
        debut = corps.find(f"<{nom}>")
        fin = corps.find(f"</{nom}>")
        return corps[debut + len(nom) + 2:fin] if debut >= 0 and fin > debut else ""

    def _faute(self, code: int, texte: str):
        return web.Response(status=500, content_type="text/xml", text=(
            '<?xml version="1.0"?><s:Envelope xmlns:s="http://schemas.xmlsoap.org/soap/'
            'envelope/"><s:Body><s:Fault><detail><UPnPError xmlns="urn:schemas-upnp-org:'
            f'control-1-0"><errorCode>{code}</errorCode><errorDescription>{texte}'
            '</errorDescription></UPnPError></detail></s:Fault></s:Body></s:Envelope>'))

    def _reponse(self, action: str, contenu: str = ""):
        return web.Response(content_type="text/xml", text=(
            '<?xml version="1.0"?><s:Envelope xmlns:s="http://schemas.xmlsoap.org/soap/'
            f'envelope/"><s:Body><u:{action}Response xmlns:u="urn:schemas-upnp-org:'
            f'service:WANIPConnection:1">{contenu}</u:{action}Response></s:Body>'
            '</s:Envelope>'))

    async def _controle(self, requete):
        action = requete.headers.get("SOAPAction", "").strip('"').rsplit("#", 1)[-1]
        corps = await requete.text()
        if action == "GetExternalIPAddress":
            return self._reponse(action, f"<NewExternalIPAddress>{self.adresse_externe}"
                                         "</NewExternalIPAddress>")
        if action == "AddPortMapping":
            port = int(self._valeur(corps, "NewExternalPort"))
            protocole = self._valeur(corps, "NewProtocol")
            bail = int(self._valeur(corps, "NewLeaseDuration") or 0)
            if port in self.ports_reserves:
                return self._faute(718, "ConflictInMappingEntry")
            if self.baux_permanents and bail != 0:
                return self._faute(725, "OnlyPermanentLeasesSupported")
            self.table[(protocole, port)] = {
                "externe": port, "bail": bail,
                "client": self._valeur(corps, "NewInternalClient")}
            return self._reponse(action)
        if action == "DeletePortMapping":
            self.table.pop((self._valeur(corps, "NewProtocol"),
                            int(self._valeur(corps, "NewExternalPort"))), None)
            return self._reponse(action)
        return self._faute(401, "Invalid Action")

    # ------------------------------------------------------------ cycle de vie

    async def demarrer(self) -> "BoxSimulee":
        boucle = asyncio.get_running_loop()
        app = web.Application()
        app.router.add_get("/desc.xml", self._description)
        app.router.add_post("/ctl/IPConn", self._controle)
        self._runner = web.AppRunner(app, access_log=None)
        await self._runner.setup()
        site = web.TCPSite(self._runner, "127.0.0.1", 0)
        await site.start()
        self.port_http = site._server.sockets[0].getsockname()[1]

        t, _ = await boucle.create_datagram_endpoint(
            lambda: self._NatPmp(self), local_addr=("127.0.0.1", 0))
        self.port_natpmp = t.get_extra_info("sockname")[1]
        self._transports.append(t)
        t, _ = await boucle.create_datagram_endpoint(
            lambda: self._Ssdp(self), local_addr=("127.0.0.1", 0))
        self.port_ssdp = t.get_extra_info("sockname")[1]
        self._transports.append(t)
        return self

    async def arreter(self) -> None:
        for t in self._transports:
            t.close()
        if self._runner is not None:
            await self._runner.cleanup()

    def mapper(self, **options):
        """Un PortMapper tourné vers cette box plutôt que vers la vraie."""
        from nkul.services.port_mapping import PortMapper
        return PortMapper("127.0.0.1", port_natpmp=self.port_natpmp,
                          cible_ssdp=("127.0.0.1", self.port_ssdp),
                          reseaux_autorises=lambda h: h == "127.0.0.1",
                          delai_ssdp_s=0.6, **options)
