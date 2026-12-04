"""
nkul/services/port_mapping.py — Ouverture automatique d'un port sur la box.

Un nœud derrière une box domestique ne peut pas recevoir de connexion venue
d'Internet : la box ne sait pas à quel appareil la remettre. Deux protocoles
permettent de le lui demander, sans rien régler à la main :

  • NAT-PMP (RFC 6886) — un seul datagramme UDP vers la box, port 5351.
    Rapide, simple ; proposé par beaucoup de box récentes (et par PCP, son
    successeur, qui y répond en mode de compatibilité).
  • UPnP IGD — découverte par multidiffusion (SSDP), puis requêtes SOAP vers
    la box. Plus lourd, mais c'est le plus répandu.

NAT-PMP est essayé d'abord : s'il répond, on évite toute l'étape UPnP.

Tout ce qui vient du réseau local est traité comme non fiable : n'importe quel
appareil du réseau peut répondre à une découverte SSDP. On n'accepte donc une
description que si elle est servie par l'appareil qui a répondu, sur une
adresse privée ; les documents XML sont bornés en taille et ne peuvent déclarer
aucune entité (pas de « bombe XML »).

Une limite, dite franchement : si l'opérateur applique lui-même une traduction
d'adresses en amont de la box (« CGNAT », fréquent sur les réseaux mobiles et
certaines fibres), ouvrir le port sur la box ne suffit pas. On le détecte —
l'adresse « extérieure » de la box n'est alors pas une adresse publique — et on
le dit, plutôt que d'annoncer une adresse qui ne mène nulle part.
"""

from __future__ import annotations

import asyncio
import ipaddress
import re
import socket
import struct
import subprocess
import sys
import time
from dataclasses import dataclass, field
from urllib.parse import urljoin, urlparse
from xml.etree import ElementTree

PORT_NATPMP = 5351
SSDP_ADRESSE = ("239.255.255.250", 1900)
DUREE_BAIL_S = 3600                 # bail demandé ; renouvelé à mi-parcours
TAILLE_MAX_DOCUMENT = 128 * 1024
DESCRIPTION = "NKUL"

SERVICES_WAN = (
    "urn:schemas-upnp-org:service:WANIPConnection:2",
    "urn:schemas-upnp-org:service:WANIPConnection:1",
    "urn:schemas-upnp-org:service:WANPPPConnection:1",
)
CIBLES_SSDP = (
    "urn:schemas-upnp-org:device:InternetGatewayDevice:1",
    "urn:schemas-upnp-org:device:InternetGatewayDevice:2",
    "urn:schemas-upnp-org:service:WANIPConnection:1",
)


class PortMappingError(Exception):
    """Échec d'ouverture de port, avec une explication destinée à l'utilisateur."""


@dataclass
class Redirection:
    """Un port ouvert sur la box."""

    protocole: str                  # "TCP" | "UDP"
    port_interne: int
    port_externe: int
    adresse_interne: str
    adresse_externe: str | None
    methode: str                    # "NAT-PMP" | "UPnP"
    bail_s: int                     # 0 : permanent (certaines box l'exigent)
    ouverte_le: float = field(default_factory=time.time)

    @property
    def expire_bientot(self) -> bool:
        return self.bail_s > 0 and time.time() - self.ouverte_le > self.bail_s / 2


def est_publique(adresse: str | None) -> bool:
    """
    Adresse joignable depuis Internet ?

    `is_global` écarte aussi l'espace 100.64.0.0/10, celui du CGNAT : une box
    qui s'y voit attribuer une adresse est elle-même derrière l'opérateur.
    """
    try:
        return bool(adresse) and ipaddress.ip_address(adresse).is_global
    except ValueError:
        return False


def est_privee(adresse: str | None) -> bool:
    try:
        ip = ipaddress.ip_address(adresse)
    except (TypeError, ValueError):
        return False
    return ip.is_private or ip.is_link_local


# ----------------------------------------------------- passerelle par défaut

def passerelle_par_defaut() -> str | None:
    """Adresse de la box (passerelle par défaut), selon le système."""
    try:
        if sys.platform.startswith("linux"):
            with open("/proc/net/route", encoding="ascii") as table:
                for ligne in list(table)[1:]:
                    champs = ligne.split()
                    if len(champs) > 2 and champs[1] == "00000000":
                        brut = struct.pack("<L", int(champs[2], 16))
                        return socket.inet_ntoa(brut)
            return None
        if sys.platform.startswith("win"):
            sortie = subprocess.run(
                ["route", "print", "-4", "0.0.0.0"], capture_output=True, text=True,
                timeout=3, creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0)).stdout
            for ligne in sortie.splitlines():
                champs = ligne.split()
                if len(champs) >= 3 and champs[0] == "0.0.0.0" and champs[1] == "0.0.0.0":
                    if re.fullmatch(r"\d+\.\d+\.\d+\.\d+", champs[2]):
                        return champs[2]
            return None
        sortie = subprocess.run(["route", "-n", "get", "default"], capture_output=True,
                                text=True, timeout=3).stdout
        trouve = re.search(r"gateway:\s*(\d+\.\d+\.\d+\.\d+)", sortie)
        return trouve.group(1) if trouve else None
    except Exception:
        return None


def adresse_vers(hote: str, port: int = PORT_NATPMP) -> str | None:
    """Adresse locale par laquelle on joint `hote` (aucun paquet n'est émis)."""
    try:
        with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as sonde:
            sonde.connect((hote, port))
            return sonde.getsockname()[0]
    except OSError:
        return None


# ================================================================ NAT-PMP

class _Datagrammes(asyncio.DatagramProtocol):
    """Recueille les datagrammes, en ne retenant que ceux d'une source donnée."""

    def __init__(self, source: tuple[str, int] | None = None) -> None:
        self.source = source
        self.recus: asyncio.Queue = asyncio.Queue()

    def datagram_received(self, data: bytes, addr) -> None:
        if self.source is None or tuple(addr[:2]) == self.source:
            self.recus.put_nowait((data, addr))


async def _echange_natpmp(passerelle: str, requete: bytes, taille: int,
                          port: int = PORT_NATPMP) -> bytes | None:
    """Envoie une requête NAT-PMP et attend la réponse, avec les relances du RFC."""
    boucle = asyncio.get_running_loop()
    transport, protocole = await boucle.create_datagram_endpoint(
        lambda: _Datagrammes((passerelle, port)), remote_addr=(passerelle, port))
    try:
        delai = 0.25
        for _ in range(3):
            transport.sendto(requete)
            try:
                while True:
                    data, _ = await asyncio.wait_for(protocole.recus.get(), delai)
                    # Réponse = version 0, opcode 128 + opcode demandé.
                    if len(data) >= taille and data[0] == 0 and data[1] == 128 + requete[1]:
                        return data
            except asyncio.TimeoutError:
                delai *= 2
        return None
    finally:
        transport.close()


RESULTATS_NATPMP = {
    1: "version non prise en charge par la box",
    2: "ouverture refusée par la box (option désactivée ?)",
    3: "la box n'est pas connectée à Internet",
    4: "la box n'a plus de ressources disponibles",
    5: "opération inconnue de la box",
}


async def natpmp_adresse_externe(passerelle: str, port: int = PORT_NATPMP) -> str | None:
    reponse = await _echange_natpmp(passerelle, b"\x00\x00", 12, port)
    if reponse is None:
        return None
    resultat = struct.unpack(">H", reponse[2:4])[0]
    if resultat != 0:
        raise PortMappingError(RESULTATS_NATPMP.get(resultat, f"erreur {resultat}"))
    return socket.inet_ntoa(reponse[8:12])


async def natpmp_ouvrir(passerelle: str, protocole: str, port_interne: int,
                        port_externe: int, bail_s: int,
                        port: int = PORT_NATPMP) -> tuple[int, int] | None:
    """Ouvre (ou, avec un bail nul, ferme) un port. Retourne (port externe, bail)."""
    opcode = 2 if protocole == "TCP" else 1
    requete = struct.pack(">BBHHHI", 0, opcode, 0, port_interne, port_externe, bail_s)
    reponse = await _echange_natpmp(passerelle, requete, 16, port)
    if reponse is None:
        return None
    resultat = struct.unpack(">H", reponse[2:4])[0]
    if resultat != 0:
        raise PortMappingError(RESULTATS_NATPMP.get(resultat, f"erreur {resultat}"))
    interne, externe, bail = struct.unpack(">HHI", reponse[8:16])
    if interne != port_interne:
        return None                          # réponse à une autre requête
    return externe, bail


# ================================================================== UPnP

def _lire_xml(texte: str) -> ElementTree.Element:
    """
    Analyse un document XML venu du réseau local.

    Aucune déclaration de type ni d'entité n'est admise : une description ou
    une réponse de box n'en a jamais besoin, et c'est la porte des « bombes
    XML » (expansion exponentielle d'entités).
    """
    if len(texte) > TAILLE_MAX_DOCUMENT:
        raise PortMappingError("document de la box trop volumineux")
    if re.search(r"<!\s*(DOCTYPE|ENTITY)", texte, re.IGNORECASE):
        raise PortMappingError("document de la box refusé (déclaration d'entité)")
    try:
        return ElementTree.fromstring(texte)
    except ElementTree.ParseError as exc:
        raise PortMappingError("document de la box illisible") from exc


def _local(balise: str) -> str:
    return balise.rsplit("}", 1)[-1]


def _texte(racine: ElementTree.Element, nom: str) -> str | None:
    for element in racine.iter():
        if _local(element.tag) == nom:
            return (element.text or "").strip()
    return None


def _echapper(valeur) -> str:
    return (str(valeur).replace("&", "&amp;").replace("<", "&lt;")
            .replace(">", "&gt;").replace('"', "&quot;"))


@dataclass
class ServiceUPnP:
    controle: str                   # URL de contrôle SOAP
    type: str                       # urn du service WAN


def analyser_reponse_ssdp(data: bytes, source: str,
                          reseaux_autorises=est_privee) -> str | None:
    """
    Extrait l'URL de description d'une réponse SSDP, si elle est acceptable.

    Acceptable : servie en HTTP par l'appareil même qui a répondu, sur une
    adresse du réseau local. Un appareil tiers ne peut ainsi ni rediriger vers
    un serveur extérieur, ni se faire passer pour la box à une autre adresse.
    """
    try:
        texte = data[:4096].decode("ascii", "replace")
    except Exception:
        return None
    lieu = None
    for ligne in texte.split("\r\n")[1:]:
        cle, _, valeur = ligne.partition(":")
        if cle.strip().lower() == "location":
            lieu = valeur.strip()
            break
    if not lieu:
        return None
    url = urlparse(lieu)
    if url.scheme != "http" or not url.hostname:
        return None
    if url.hostname != source or not reseaux_autorises(url.hostname):
        return None
    return lieu


async def ssdp_decouvrir(delai_s: float = 2.5, cible: tuple[str, int] = SSDP_ADRESSE,
                         reseaux_autorises=est_privee) -> list[str]:
    """Cherche les box UPnP du réseau local. Retourne leurs URL de description."""
    boucle = asyncio.get_running_loop()
    prise = socket.socket(socket.AF_INET, socket.SOCK_DGRAM, socket.IPPROTO_UDP)
    prise.setsockopt(socket.IPPROTO_IP, socket.IP_MULTICAST_TTL, 2)
    prise.bind(("0.0.0.0", 0))
    prise.setblocking(False)
    transport, protocole = await boucle.create_datagram_endpoint(
        lambda: _Datagrammes(None), sock=prise)
    lieux: list[str] = []
    try:
        for st in CIBLES_SSDP:
            requete = ("M-SEARCH * HTTP/1.1\r\n"
                       f"HOST: {SSDP_ADRESSE[0]}:{SSDP_ADRESSE[1]}\r\n"
                       'MAN: "ssdp:discover"\r\nMX: 2\r\n'
                       f"ST: {st}\r\n\r\n").encode("ascii")
            transport.sendto(requete, cible)
        fin = boucle.time() + delai_s
        while (reste := fin - boucle.time()) > 0:
            try:
                data, addr = await asyncio.wait_for(protocole.recus.get(), reste)
            except asyncio.TimeoutError:
                break
            lieu = analyser_reponse_ssdp(data, addr[0], reseaux_autorises)
            if lieu and lieu not in lieux:
                lieux.append(lieu)
            if lieux and len(lieux) >= 3:
                break
    finally:
        transport.close()
    return lieux


async def _http(session, methode: str, url: str, **options) -> tuple[int, str]:
    import aiohttp

    async with session.request(methode, url, timeout=aiohttp.ClientTimeout(total=4),
                               allow_redirects=False, **options) as reponse:
        corps = await reponse.content.read(TAILLE_MAX_DOCUMENT + 1)
        if len(corps) > TAILLE_MAX_DOCUMENT:
            raise PortMappingError("réponse de la box trop volumineuse")
        return reponse.status, corps.decode("utf-8", "replace")


async def upnp_service(session, lieu: str) -> ServiceUPnP | None:
    """Lit la description de la box et y trouve le service de connexion WAN."""
    statut, texte = await _http(session, "GET", lieu)
    if statut != 200:
        return None
    racine = _lire_xml(texte)
    base = _texte(racine, "URLBase") or lieu
    hote_attendu = urlparse(lieu).hostname
    for service in racine.iter():
        if _local(service.tag) != "service":
            continue
        type_service = _texte(service, "serviceType") or ""
        controle = _texte(service, "controlURL")
        if type_service in SERVICES_WAN and controle:
            url = urljoin(base, controle)
            # La commande doit partir vers la box elle-même, jamais ailleurs.
            if urlparse(url).hostname != hote_attendu or urlparse(url).scheme != "http":
                continue
            return ServiceUPnP(url, type_service)
    return None


async def upnp_action(session, service: ServiceUPnP, action: str,
                      arguments: dict) -> dict:
    """Exécute une action SOAP ; lève PortMappingError sur une faute de la box."""
    corps = "".join(f"<{k}>{_echapper(v)}</{k}>" for k, v in arguments.items())
    enveloppe = (
        '<?xml version="1.0"?>'
        '<s:Envelope xmlns:s="http://schemas.xmlsoap.org/soap/envelope/" '
        's:encodingStyle="http://schemas.xmlsoap.org/soap/encoding/"><s:Body>'
        f'<u:{action} xmlns:u="{service.type}">{corps}</u:{action}>'
        "</s:Body></s:Envelope>")
    statut, texte = await _http(
        session, "POST", service.controle, data=enveloppe.encode("utf-8"),
        headers={"Content-Type": 'text/xml; charset="utf-8"',
                 "SOAPAction": f'"{service.type}#{action}"'})
    racine = _lire_xml(texte) if texte.strip() else None
    if statut != 200:
        code = _texte(racine, "errorCode") if racine is not None else None
        description = _texte(racine, "errorDescription") if racine is not None else None
        erreur = PortMappingError(f"UPnP {action} : erreur {code or statut}"
                                  + (f" ({description})" if description else ""))
        # Le code UPnP numérique voyage en cause de l'erreur : l'appelant en
        # a besoin pour réagir (725 : baux permanents seulement ; 718 : port pris).
        cause = _CodeUPnP(int(code)) if code and code.isdigit() else None
        raise erreur from cause
    reponse = {}
    if racine is not None:
        for element in racine.iter():
            if _local(element.tag).startswith("New"):
                reponse[_local(element.tag)] = (element.text or "").strip()
    return reponse


class _CodeUPnP(Exception):
    def __init__(self, code: int) -> None:
        super().__init__(code)
        self.code = code


def _code(erreur: PortMappingError) -> int | None:
    cause = erreur.__cause__
    return cause.code if isinstance(cause, _CodeUPnP) else None


# ============================================================ orchestration

class PortMapper:
    """
    Ouvre, renouvelle et referme les ports du nœud sur la box.

    Les paramètres réseau sont injectables : les essais se font contre une box
    simulée, sans rien toucher à la vraie.
    """

    def __init__(self, passerelle: str | None = None, *,
                 port_natpmp: int = PORT_NATPMP,
                 cible_ssdp: tuple[str, int] = SSDP_ADRESSE,
                 reseaux_autorises=est_privee,
                 delai_ssdp_s: float = 2.5,
                 bail_s: int = DUREE_BAIL_S) -> None:
        self.passerelle = passerelle
        self.port_natpmp = port_natpmp
        self.cible_ssdp = cible_ssdp
        self.reseaux_autorises = reseaux_autorises
        self.delai_ssdp_s = delai_ssdp_s
        self.bail_s = bail_s
        self.redirections: list[Redirection] = []
        self.methode: str | None = None       # méthode qui a répondu
        self._service: ServiceUPnP | None = None
        self.journal: list[str] = []          # ce qui a été tenté, pour /nat

    # ---------------------------------------------------------- découverte

    async def _passerelle(self) -> str | None:
        if self.passerelle is None:
            self.passerelle = await asyncio.to_thread(passerelle_par_defaut)
        return self.passerelle

    async def _session(self):
        import aiohttp
        # Jamais de mandataire pour parler à la box : elle est sur le réseau local.
        return aiohttp.ClientSession(trust_env=False)

    # ------------------------------------------------------------ ouverture

    async def ouvrir(self, port: int, protocole: str = "TCP") -> Redirection:
        """
        Ouvre `port` sur la box, avec le même numéro à l'extérieur.

        Le même numéro, et pas un autre : c'est ce port que le nœud annonce à
        ses correspondants. Si la box le réserve déjà à un autre appareil, on
        échoue en le disant, plutôt que d'annoncer une adresse incohérente.
        """
        protocole = protocole.upper()
        erreurs: list[str] = []

        passerelle = await self._passerelle()
        if passerelle and self.methode in (None, "NAT-PMP"):
            try:
                redirection = await self._ouvrir_natpmp(passerelle, port, protocole)
                if redirection is not None:
                    return self._retenir(redirection)
                self.journal.append(f"NAT-PMP : pas de réponse de {passerelle}")
            except PortMappingError as erreur:
                erreurs.append(f"NAT-PMP : {erreur}")
                self.journal.append(erreurs[-1])
        elif not passerelle:
            self.journal.append("passerelle par défaut introuvable")

        if self.methode in (None, "UPnP"):
            try:
                redirection = await self._ouvrir_upnp(port, protocole)
                if redirection is not None:
                    return self._retenir(redirection)
                self.journal.append("UPnP : aucune box ne s'est manifestée")
            except PortMappingError as erreur:
                erreurs.append(f"UPnP : {erreur}")
                self.journal.append(erreurs[-1])

        raise PortMappingError(
            "La box n'a pas ouvert le port " f"{port}/{protocole}. "
            + ("; ".join(erreurs) + ". " if erreurs else "")
            + "Vérifiez que l'option UPnP (ou NAT-PMP) est activée dans les "
              "réglages de la box, ou ouvrez ce port à la main.")

    def _retenir(self, redirection: Redirection) -> Redirection:
        self.methode = redirection.methode
        self.redirections = [r for r in self.redirections
                             if (r.protocole, r.port_interne) !=
                             (redirection.protocole, redirection.port_interne)]
        self.redirections.append(redirection)
        self.journal.append(
            f"{redirection.methode} : {redirection.protocole} {redirection.port_externe} "
            f"ouvert vers {redirection.adresse_interne}")
        return redirection

    async def _ouvrir_natpmp(self, passerelle: str, port: int,
                             protocole: str) -> Redirection | None:
        externe = await natpmp_adresse_externe(passerelle, self.port_natpmp)
        if externe is None:
            return None
        resultat = await natpmp_ouvrir(passerelle, protocole, port, port,
                                       self.bail_s, self.port_natpmp)
        if resultat is None:
            return None
        port_externe, bail = resultat
        if port_externe != port:
            # La box a choisi un autre numéro : on le lui rend aussitôt.
            await natpmp_ouvrir(passerelle, protocole, port, 0, 0, self.port_natpmp)
            raise PortMappingError(
                f"la box réserve déjà le port {port} (elle proposait {port_externe})")
        return Redirection(protocole, port, port_externe,
                           adresse_vers(passerelle, self.port_natpmp) or "",
                           externe, "NAT-PMP", bail)

    async def _trouver_service(self, session) -> ServiceUPnP | None:
        if self._service is not None:
            return self._service
        for lieu in await ssdp_decouvrir(self.delai_ssdp_s, self.cible_ssdp,
                                         self.reseaux_autorises):
            try:
                service = await upnp_service(session, lieu)
            except Exception as erreur:
                self.journal.append(f"UPnP : description illisible à {lieu} ({erreur})")
                continue
            if service is not None:
                self._service = service
                return service
        return None

    async def _ouvrir_upnp(self, port: int, protocole: str) -> Redirection | None:
        session = await self._session()
        try:
            service = await self._trouver_service(session)
            if service is None:
                return None
            hote = urlparse(service.controle).hostname
            interne = adresse_vers(hote, urlparse(service.controle).port or 80) or ""
            arguments = {
                "NewRemoteHost": "", "NewExternalPort": port, "NewProtocol": protocole,
                "NewInternalPort": port, "NewInternalClient": interne, "NewEnabled": 1,
                "NewPortMappingDescription": DESCRIPTION, "NewLeaseDuration": self.bail_s,
            }
            bail = self.bail_s
            try:
                await upnp_action(session, service, "AddPortMapping", arguments)
            except PortMappingError as erreur:
                code = _code(erreur)
                if code == 725:                       # baux permanents uniquement
                    arguments["NewLeaseDuration"] = bail = 0
                    await upnp_action(session, service, "AddPortMapping", arguments)
                elif code == 718:
                    raise PortMappingError(
                        f"la box réserve déjà le port {port} à un autre appareil") from None
                else:
                    raise
            try:
                externe = (await upnp_action(session, service, "GetExternalIPAddress", {})
                           ).get("NewExternalIPAddress") or None
            except PortMappingError:
                externe = None
            return Redirection(protocole, port, port, interne, externe, "UPnP", bail)
        finally:
            await session.close()

    # ------------------------------------------------ renouvellement, fermeture

    async def renouveler(self) -> int:
        """Renouvelle les baux arrivés à mi-parcours. Retourne le nombre renouvelé."""
        renouveles = 0
        for redirection in list(self.redirections):
            if not redirection.expire_bientot:
                continue
            try:
                await self.ouvrir(redirection.port_interne, redirection.protocole)
                renouveles += 1
            except PortMappingError as erreur:
                self.journal.append(f"renouvellement impossible : {erreur}")
        return renouveles

    async def fermer(self, protocole: str, port: int, delai_s: float = 3.0) -> None:
        """Referme un seul port — celui d'un appel terminé, par exemple."""
        gardees = [r for r in self.redirections
                   if (r.protocole, r.port_interne) != (protocole.upper(), port)]
        a_fermer = [r for r in self.redirections if r not in gardees]
        self.redirections = a_fermer
        try:
            await asyncio.wait_for(self._fermer(), delai_s)
        except Exception:
            pass
        self.redirections = gardees

    async def fermer_tout(self, delai_s: float = 3.0) -> None:
        """Referme les ports ouverts. Ne lève jamais : l'arrêt ne doit pas bloquer."""
        try:
            await asyncio.wait_for(self._fermer(), delai_s)
        except Exception:
            pass
        self.redirections.clear()

    async def _fermer(self) -> None:
        for redirection in list(self.redirections):
            try:
                if redirection.methode == "NAT-PMP" and self.passerelle:
                    await natpmp_ouvrir(self.passerelle, redirection.protocole,
                                        redirection.port_interne, 0, 0, self.port_natpmp)
                elif redirection.methode == "UPnP" and self._service is not None:
                    session = await self._session()
                    try:
                        await upnp_action(session, self._service, "DeletePortMapping", {
                            "NewRemoteHost": "", "NewExternalPort": redirection.port_externe,
                            "NewProtocol": redirection.protocole})
                    finally:
                        await session.close()
            except Exception:
                continue

    # --------------------------------------------------------------- bilan

    def diagnostic(self, ip_stun: str | None) -> dict:
        """
        Ce que l'ouverture permet réellement.

        L'adresse que la box croit être la sienne n'est une adresse publique
        que si l'opérateur n'ajoute pas sa propre traduction d'adresses. On la
        compare aussi à celle vue par STUN : si elles diffèrent, un second
        niveau de traduction existe entre la box et Internet.
        """
        externe = next((r.adresse_externe for r in self.redirections
                        if r.adresse_externe), None)
        if not self.redirections:
            etat = "fermé"
        elif not est_publique(externe):
            etat = "cgnat"
        elif ip_stun and externe != ip_stun:
            etat = "double"
        else:
            etat = "ouvert"
        return {"etat": etat, "adresse_externe": externe, "ip_stun": ip_stun,
                "methode": self.methode,
                "ports": [(r.protocole, r.port_externe, r.bail_s) for r in self.redirections]}


EXPLICATIONS = {
    "ouvert": "port ouvert : le nœud est joignable depuis Internet",
    "cgnat": ("port ouvert sur la box, mais l'opérateur ajoute sa propre traduction "
              "d'adresses (CGNAT) : le nœud reste injoignable depuis Internet. "
              "Utilisez Tor, ou demandez une adresse publique à l'opérateur"),
    "double": ("port ouvert sur la box, mais un second équipement traduit les "
               "adresses entre la box et Internet : le nœud reste probablement "
               "injoignable. Utilisez Tor"),
    "fermé": "aucun port ouvert automatiquement",
}
