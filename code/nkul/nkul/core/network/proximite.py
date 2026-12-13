"""
nkul/core/network/proximite.py — Sans Internet : Bluetooth et relais de proche
en proche (maillage).

Deux briques :

  * des **liens de proximité** — Bluetooth RFCOMM (socket standard de Python,
    sous Windows et Linux), ou un lien simulé en mémoire pour les essais —
    qui transportent les mêmes trames NKUL que le WebSocket, chiffrées et
    signées de bout en bout ;

  * un **maillage** : une trame destinée à un correspondant hors de portée est
    confiée aux voisins, qui la confient aux leurs (au plus `SAUTS_MAX` fois).
    Chaque voisin ne voit qu'une enveloppe scellée pour le destinataire final :
    il ne peut ni la lire, ni savoir qui l'a écrite. Une trame déjà vue est
    ignorée (pas de boucle), et les trames récentes sont gardées une demi-heure
    pour être remises aux voisins qui arrivent ensuite — un message peut ainsi
    traverser un marché ou un campus de poche en poche.

Adresses :  bt://AABBCCDDEEFF[/canal]   — un voisin Bluetooth
            sim://nom                    — un lien simulé (essais)
            lora://!a1b2c3d4             — une radio LoRa Meshtastic (17.15, voir lora.py)
            maille://<id du pair>        — « par le maillage »
"""

from __future__ import annotations

import asyncio
import contextlib
import secrets
import socket
import struct
import sys
import time
from collections import OrderedDict

import cbor2

SAUTS_MAX = 5
GARDE_S = 1800                 # trames gardées pour les voisins qui arrivent
MAX_GARDEES = 300
MAX_VUES = 5000
TAILLE_MAX_TRAME = 2 * 1024 * 1024
CANAL_BLUETOOTH = 5
#: Service Bluetooth de NKUL (l'application Android l'enregistre ; son canal
#: RFCOMM est attribué par Android, et se retrouve par SDP).
UUID_NKUL = "6e6b756c-0000-4e4b-554c-424c55455431"

PREFIXES = ("bt://", "sim://", "lora://", "maille://")

# Passerelle LoRa (17.17). Un nœud muni d'une radio LoRa sert de pont à tout son
# réseau local (Wi-Fi, câble) : les postes sans radio lui confient leurs trames,
# il les émet par radio ; la passerelle d'en face les remet aux postes de SON
# réseau. Les trames qui empruntent ce chemin sont « scellées » (version 2) :
# chiffrées pour le destinataire (boîte scellée X25519), sans destinataire en
# clair — ni les passerelles ni une oreille sur la radio ne savent à qui elles
# vont. Le destinataire se reconnaît en ouvrant la boîte.
VERSION_SCELLEE = 2
CLIENTS_MAX = 64                 # postes du réseau local servis par une passerelle
CLIENT_VALIDITE_S = 900          # un client se réinscrit toutes les 5 min
PASSERELLE_VALIDITE_S = 900      # une passerelle s'annonce toutes les 30 s


def est_proche(endpoint: str | None) -> bool:
    return bool(endpoint) and endpoint.startswith(PREFIXES)


def bluetooth_disponible() -> bool:
    return hasattr(socket, "AF_BLUETOOTH") and hasattr(socket, "BTPROTO_RFCOMM")


def lire_bt(endpoint: str) -> tuple[str, int] | None:
    """« bt://AABBCCDDEEFF/5 » → (« AA:BB:CC:DD:EE:FF », 5)."""
    if not endpoint.startswith("bt://"):
        return None
    reste = endpoint[5:]
    adresse, _, canal = reste.partition("/")
    adresse = adresse.replace(":", "").replace("-", "").upper()
    if len(adresse) != 12 or any(c not in "0123456789ABCDEF" for c in adresse):
        return None
    mac = ":".join(adresse[i:i + 2] for i in range(0, 12, 2))
    return mac, int(canal) if canal.isdigit() else CANAL_BLUETOOTH


def ecrire_bt(mac: str, canal: int = CANAL_BLUETOOTH) -> str:
    return f"bt://{mac.replace(':', '').upper()}/{canal}"


# ===================================================================== liens

# ============================================================== salut signé (17.8)
#
# Deux appareils reliés par Bluetooth ne savent pas encore QUI est au bout. Dès
# qu'un lien s'ouvre, chacun envoie un salut signé — même forme que l'annonce
# du réseau local : identifiant, horodatage, signature Ed25519. Un salut dont
# la signature ne correspond pas à l'identifiant revendiqué est ignoré : nul ne
# peut se faire passer pour un correspondant en approchant son téléphone.

MAGIC_SALUT = b"NKULSALUT1"
DERIVE_SALUT_S = 300


def nom_propre(nom) -> str:
    """Nom annoncé : texte simple, une ligne, 40 caractères au plus."""
    if not isinstance(nom, str):
        return ""
    nom = "".join(c for c in nom if c.isprintable()).strip()
    return nom[:40]


def fabriquer_salut(identite, canal: int = CANAL_BLUETOOTH, nom: str = "") -> bytes:
    contenu = {"peer_id": identite.peer_id, "ts": int(time.time()), "canal": canal}
    if nom_propre(nom):
        contenu["nom"] = nom_propre(nom)            # signé avec le reste : non modifiable en route
    corps = cbor2.dumps(contenu, canonical=True)
    return MAGIC_SALUT + cbor2.dumps({"body": corps, "sig": identite.sign(corps)}, canonical=True)


def lire_salut(trame: bytes) -> dict | None:
    """Salut vérifié (signature, fraîcheur) → son contenu ; sinon None."""
    if not trame.startswith(MAGIC_SALUT):
        return None
    try:
        enveloppe = cbor2.loads(trame[len(MAGIC_SALUT):])
        corps, signature = enveloppe["body"], enveloppe["sig"]
        contenu = cbor2.loads(corps)
        pair_id = contenu["peer_id"]
        horodatage = int(contenu["ts"])
    except Exception:
        return None
    from ..crypto.identity import verify_signature
    if not verify_signature(pair_id, corps, signature):
        return None
    if abs(time.time() - horodatage) > DERIVE_SALUT_S:
        return None
    return contenu


class _LienBase:
    """Contrat commun : `on_message(donnees, origine)` à l'arrivée ; `send(adresse, donnees)`."""

    prefixe = ""

    def __init__(self) -> None:
        self.on_message = None
        self.on_voisin = None          # rappel(adresse) : un voisin vient d'apparaître
        self.salut = None              # fabrique() -> octets : notre salut signé
        self.on_salut = None           # rappel(contenu, adresse) : un voisin s'est présenté
        self._salues: set[str] = set()
        self.actif = False

    async def _livrer(self, donnees: bytes, origine: str) -> None:
        if donnees.startswith(MAGIC_SALUT):
            contenu = lire_salut(donnees)
            if contenu is not None:
                if self.on_salut is not None:
                    with contextlib.suppress(Exception):
                        self.on_salut(contenu, origine)
                if origine not in self._salues:          # on répond une fois
                    await self.saluer(origine)
            return
        if self.on_message is not None:
            with contextlib.suppress(Exception):
                await self.on_message(donnees, origine)

    async def saluer(self, adresse: str) -> bool:
        """Se présente au voisin (une fois par connexion)."""
        if self.salut is None:
            return False
        self._salues.add(adresse)
        try:
            return await self.send(adresse, self.salut())
        except Exception:
            return False

    async def connecter(self, adresse: str) -> bool:
        """Ouvre le lien vers un appareil et se présente : True si un NKUL répond au bout."""
        self._salues.discard(adresse)
        return await self.saluer(adresse)


def journal_bt(evenement: str) -> None:
    """
    Journal du Bluetooth, étape par étape (17.14) : nkul-bluetooth.log.

    Rapport du 13/11 : « personne n'a pu envoyer ou recevoir de message » par
    Bluetooth — sans aucune trace de ce qui avait échoué. Chaque ouverture,
    connexion, salut et trame y est noté, avec l'erreur exacte de Windows.
    """
    try:
        from .. import erreurs
        chemin = erreurs.chemin_journal()
        if chemin is None:
            return
        fichier = chemin.with_name("nkul-bluetooth.log")
        if fichier.exists() and fichier.stat().st_size > 512_000:
            fichier.replace(fichier.with_suffix(".log.ancien"))
        with open(fichier, "a", encoding="utf-8") as sortie:
            sortie.write(f"{time.strftime('%Y-%m-%d %H:%M:%S')}  {evenement}\n")
    except Exception:
        pass


class LienBluetooth(_LienBase):
    """
    RFCOMM : un serveur sur un canal, des connexions sortantes gardées ouvertes.

    17.14 — les échanges se font dans des FILS dédiés, sockets bloquantes, et
    non plus par la boucle asyncio : sous Windows, la boucle de l'interface
    (sélecteur) surveille mal les sockets Bluetooth, et rien ne passait. Les
    trames reçues sont remises à la boucle par `run_coroutine_threadsafe`.
    """

    prefixe = "bt://"

    def __init__(self, canal: int = CANAL_BLUETOOTH) -> None:
        super().__init__()
        self.canal = canal
        self._serveur: socket.socket | None = None
        self._connexions: dict[str, socket.socket] = {}
        self._verrous: dict[str, "threading.Lock"] = {}
        self._boucle: asyncio.AbstractEventLoop | None = None
        self.stats = {"connexions_entrantes": 0, "connexions_sortantes": 0, "echecs_connexion": 0,
                      "trames_recues": 0, "trames_emises": 0}

    # Points d'adaptation : les essais remplacent le Bluetooth par TCP.
    def _nouvelle_prise(self) -> socket.socket:
        return socket.socket(socket.AF_BLUETOOTH, socket.SOCK_STREAM, socket.BTPROTO_RFCOMM)

    def _adresse_ecoute(self):
        return (getattr(socket, "BDADDR_ANY", "00:00:00:00:00:00"), self.canal)

    def _cible(self, adresse: str):
        return lire_bt(adresse)

    def _adresse_de(self, distant) -> str:
        return ecrire_bt(distant[0], self.canal)

    async def start(self) -> None:
        if not bluetooth_disponible() and type(self) is LienBluetooth:
            journal_bt("Bluetooth indisponible : ce Python n'offre pas les sockets RFCOMM")
            raise OSError("Bluetooth indisponible : ce système ou cette version de Python "
                          "n'offre pas les sockets RFCOMM.")
        import threading
        self._boucle = asyncio.get_running_loop()
        try:
            prise = self._nouvelle_prise()
            prise.bind(self._adresse_ecoute())
            prise.listen(4)
        except OSError as exc:
            journal_bt(f"ÉCHEC de l'écoute sur le canal {self.canal} : {exc!r}")
            raise
        self._serveur = prise
        self.actif = True
        journal_bt(f"écoute ouverte : canal {self.canal}")
        threading.Thread(target=self._fil_accepter, name="nkul-bt-accepter", daemon=True).start()

    # ------------------------------------------------------------- fils

    def _fil_accepter(self) -> None:
        while self.actif and self._serveur is not None:
            try:
                prise, distant = self._serveur.accept()
            except OSError as exc:
                if self.actif:
                    journal_bt(f"écoute interrompue : {exc!r}")
                return
            adresse = self._adresse_de(distant)
            self.stats["connexions_entrantes"] += 1
            journal_bt(f"connexion entrante de {adresse}")
            self._adopter(adresse, prise, entrante=True)

    def _adopter(self, adresse: str, prise: socket.socket, entrante: bool) -> None:
        import threading
        ancienne = self._connexions.get(adresse)
        if ancienne is not None and ancienne is not prise:
            with contextlib.suppress(OSError):
                ancienne.close()
        self._connexions[adresse] = prise
        self._verrous.setdefault(adresse, threading.Lock())
        threading.Thread(target=self._fil_lire, args=(adresse, prise),
                         name="nkul-bt-lire", daemon=True).start()
        if entrante and self._boucle is not None:
            def _annoncer():
                self._salues.discard(adresse)
                if self.on_voisin:
                    self.on_voisin(adresse)
                asyncio.ensure_future(self.saluer(adresse))
            self._boucle.call_soon_threadsafe(_annoncer)

    def _fil_lire(self, adresse: str, prise: socket.socket) -> None:
        tampon = b""
        try:
            while self.actif:
                morceau = prise.recv(65536)
                if not morceau:
                    break
                tampon += morceau
                while len(tampon) >= 4:
                    taille = struct.unpack(">I", tampon[:4])[0]
                    if taille > TAILLE_MAX_TRAME:
                        journal_bt(f"flux corrompu de {adresse} (trame de {taille} octets)")
                        return
                    if len(tampon) < 4 + taille:
                        break
                    trame, tampon = tampon[4:4 + taille], tampon[4 + taille:]
                    self.stats["trames_recues"] += 1
                    nature = "salut" if trame.startswith(MAGIC_SALUT) else "trame"
                    journal_bt(f"← {nature} de {adresse} ({len(trame)} octets)")
                    if self._boucle is not None and not self._boucle.is_closed():
                        asyncio.run_coroutine_threadsafe(self._livrer(trame, adresse), self._boucle)
        except OSError as exc:
            if self.actif:
                journal_bt(f"liaison avec {adresse} rompue : {exc!r}")
        finally:
            if self._connexions.get(adresse) is prise:
                self._connexions.pop(adresse, None)
                self._salues.discard(adresse)
            with contextlib.suppress(OSError):
                prise.close()
            journal_bt(f"liaison avec {adresse} fermée")

    # ----------------------------------------------------------- émission

    def _connecter_bloquant(self, adresse: str, cible, delai_s: float) -> socket.socket:
        try:
            return self._connecter_canal(cible, delai_s)
        except OSError:
            # Un téléphone Android n'écoute pas sur le canal fixe des PC : son
            # service NKUL a un canal attribué par le système, qu'on lui demande
            # par SDP (sous Linux, où Python ouvre le L2CAP).
            if not sys.platform.startswith("linux") or hasattr(sys, "getandroidapilevel"):
                raise
            canal = canal_sdp(cible[0], UUID_NKUL)
            if canal is None or canal == cible[1]:
                raise
            journal_bt(f"Bluetooth : {cible[0]} — service NKUL trouvé par SDP, canal {canal}")
            return self._connecter_canal((cible[0], canal), delai_s)

    def _connecter_canal(self, cible, delai_s: float) -> socket.socket:
        prise = self._nouvelle_prise()
        prise.settimeout(delai_s)
        try:
            prise.connect(cible)
        except OSError:
            with contextlib.suppress(OSError):
                prise.close()
            raise
        prise.settimeout(None)
        return prise

    def _envoyer_bloquant(self, adresse: str, prise: socket.socket, donnees: bytes) -> None:
        import threading
        with self._verrous.setdefault(adresse, threading.Lock()):
            prise.sendall(struct.pack(">I", len(donnees)) + donnees)

    async def send(self, adresse: str, donnees: bytes, delai_s: float = 10) -> bool:
        if not self.actif:
            return False
        boucle = asyncio.get_running_loop()
        prise = self._connexions.get(adresse)
        cible = self._cible(adresse) if prise is None else None
        if prise is None and cible is None:
            return False
        if prise is None:
            journal_bt(f"connexion vers {adresse} (canal {cible[1]})…")
            try:
                prise = await boucle.run_in_executor(
                    None, self._connecter_bloquant, adresse, cible, delai_s)
            except OSError as exc:
                self.stats["echecs_connexion"] += 1
                journal_bt(f"ÉCHEC de connexion vers {adresse} : {exc!r}")
                return False
            self.stats["connexions_sortantes"] += 1
            journal_bt(f"connecté à {adresse}")
            self._adopter(adresse, prise, entrante=False)
            if not donnees.startswith(MAGIC_SALUT) and adresse not in self._salues:
                await self.saluer(adresse)              # se présenter avant tout
        try:
            await boucle.run_in_executor(None, self._envoyer_bloquant, adresse, prise, donnees)
            self.stats["trames_emises"] += 1
            nature = "salut" if donnees.startswith(MAGIC_SALUT) else "trame"
            journal_bt(f"→ {nature} vers {adresse} ({len(donnees)} octets)")
            return True
        except OSError as exc:
            journal_bt(f"ÉCHEC d'envoi vers {adresse} : {exc!r}")
            if self._connexions.get(adresse) is prise:
                self._connexions.pop(adresse, None)
            with contextlib.suppress(OSError):
                prise.close()
            return False

    def is_connected(self, adresse: str) -> bool:
        return adresse in self._connexions

    def voisins(self) -> list[str]:
        return list(self._connexions)

    async def connecter(self, adresse: str, delai_s: float = 6) -> bool:
        """Connexion courte (appareil éteint ou sans NKUL : on n'attend pas 10 s)."""
        if self.is_connected(adresse):
            return True
        self._salues.discard(adresse)
        if self.salut is None:
            return False
        self._salues.add(adresse)
        return await self.send(adresse, self.salut(), delai_s=delai_s)

    async def stop(self) -> None:
        self.actif = False
        for prise in list(self._connexions.values()) + ([self._serveur] if self._serveur else []):
            # shutdown d'abord : sous Linux, close() seul ne débloque pas le fil
            # resté dans accept() ou recv().
            with contextlib.suppress(OSError):
                prise.shutdown(socket.SHUT_RDWR)
            with contextlib.suppress(OSError):
                prise.close()
        self._connexions.clear()
        journal_bt("Bluetooth arrêté")


# ------------------------------------------------------------------ SDP

def _element_sdp(donnees: bytes, i: int):
    """Un élément de données SDP → (type, valeur, position suivante)."""
    entete = donnees[i]
    type_, taille = entete >> 3, entete & 7
    i += 1
    if type_ == 0:
        return 0, None, i
    if taille < 5:
        n = (1, 2, 4, 8, 16)[taille]
    else:
        largeur = (1, 2, 4)[taille - 5]
        n = int.from_bytes(donnees[i:i + largeur], "big")
        i += largeur
    corps = donnees[i:i + n]
    i += n
    if type_ in (6, 7):                                  # séquence, alternative
        elements, j = [], 0
        while j < len(corps):
            t, v, j = _element_sdp(corps, j)
            elements.append((t, v))
        return type_, elements, i
    if type_ in (1, 2, 3):                               # entier, UUID
        return type_, int.from_bytes(corps, "big"), i
    return type_, bytes(corps), i


def requete_sdp_canal(uuid_service: str, transaction: int = 1) -> bytes:
    """ServiceSearchAttributeRequest : le ProtocolDescriptorList (0x0004) du service."""
    uuid = bytes.fromhex(uuid_service.replace("-", ""))
    motif = b"\x35\x11\x1c" + uuid                       # séquence { UUID 128 bits }
    attributs = b"\x35\x03\x09\x00\x04"                   # séquence { attribut 0x0004 }
    parametres = motif + b"\xff\xff" + attributs + b"\x00"
    return struct.pack(">BHH", 0x06, transaction, len(parametres)) + parametres


def lire_reponse_sdp_canal(reponse: bytes) -> int | None:
    """Canal RFCOMM tiré d'une ServiceSearchAttributeResponse, ou None."""
    if len(reponse) < 7 or reponse[0] != 0x07:
        return None
    longueur = struct.unpack(">H", reponse[5:7])[0]
    listes = reponse[7:7 + longueur]
    if not listes:
        return None
    _t, enregistrements, _i = _element_sdp(listes, 0)

    def chercher(elements):
        for t, v in elements or []:
            if t == 6:
                # { UUID 0x0003 (RFCOMM), entier canal }
                if len(v) >= 2 and v[0][0] == 3 and v[0][1] == 0x0003 and v[1][0] == 1:
                    return int(v[1][1])
                trouve = chercher(v)
                if trouve is not None:
                    return trouve
        return None
    return chercher(enregistrements)


def canal_sdp(mac: str, uuid_service: str, delai_s: float = 6) -> int | None:
    """Demande à l'appareil le canal RFCOMM d'un service (Linux : L2CAP, PSM 1)."""
    try:
        prise = socket.socket(socket.AF_BLUETOOTH, socket.SOCK_SEQPACKET, socket.BTPROTO_L2CAP)
    except (AttributeError, OSError):
        return None
    try:
        prise.settimeout(delai_s)
        prise.connect((mac, 1))
        prise.send(requete_sdp_canal(uuid_service))
        return lire_reponse_sdp_canal(prise.recv(4096))
    except OSError:
        return None
    finally:
        with contextlib.suppress(OSError):
            prise.close()


class LienSimule(_LienBase):
    """
    Lien de proximité en mémoire, pour les essais : chaque nœud a un nom ; deux
    nœuds ne se joignent que s'ils ont été déclarés voisins (portée radio).
    """

    prefixe = "sim://"
    _annuaire: dict[str, "LienSimule"] = {}
    _portee: set[frozenset] = set()

    def __init__(self, nom: str) -> None:
        super().__init__()
        self.nom = nom

    @classmethod
    def a_portee(cls, a: str, b: str, oui: bool = True) -> None:
        paire = frozenset((a, b))
        if oui:
            cls._portee.add(paire)
            for x, y in ((a, b), (b, a)):
                lien = cls._annuaire.get(x)
                if lien is not None and lien.on_voisin:
                    lien.on_voisin(f"sim://{y}")
        else:
            cls._portee.discard(paire)

    @classmethod
    def reinitialiser(cls) -> None:
        cls._annuaire.clear()
        cls._portee.clear()

    async def start(self) -> None:
        self._annuaire[self.nom] = self
        self.actif = True

    async def send(self, adresse: str, donnees: bytes) -> bool:
        autre = self._annuaire.get(adresse[len("sim://"):])
        if autre is None or not autre.actif or not self.is_connected(adresse):
            return False
        asyncio.ensure_future(autre._livrer(bytes(donnees), f"sim://{self.nom}"))
        return True

    @classmethod
    def appareils(cls, nom: str) -> list[dict]:
        """Appareils « appairés » vus de `nom` : les autres liens simulés à portée."""
        return [{"mac": n, "nom": n, "adresse": f"sim://{n}"} for paire in cls._portee
                if nom in paire for n in paire if n != nom]

    def is_connected(self, adresse: str) -> bool:
        return frozenset((self.nom, adresse[len("sim://"):])) in self._portee

    def voisins(self) -> list[str]:
        return [f"sim://{n}" for paire in self._portee if self.nom in paire
                for n in paire if n != self.nom and n in self._annuaire]

    async def stop(self) -> None:
        self.actif = False
        self._annuaire.pop(self.nom, None)


# ===================================================================== maillage

class Maillage:
    """Propagation de proche en proche, sans doublon ni boucle."""

    def __init__(self, noyau) -> None:
        self.noyau = noyau
        self.liens: list[_LienBase] = []
        self.voisins: dict[str, str] = {}          # id du pair voisin -> adresse de proximité
        self._vues: OrderedDict[str, float] = OrderedDict()
        self._gardees: OrderedDict[str, dict] = OrderedDict()
        self.ponts: dict[str, float] = {}           # pair passerelle → dernière trame reçue
        self.passerelles: dict[str, float] = {}     # passerelles LoRa de notre réseau local
        self.clients: dict[str, float] = {}         # postes servis, si nous sommes passerelle
        self.stats = {"emises": 0, "relayees": 0, "recues": 0, "doublons": 0, "remises_tardives": 0,
                      "pontees": 0, "scellees_emises": 0, "scellees_recues": 0,
                      "vers_radio": 0, "vers_clients": 0, "inscriptions": 0}

    @property
    def actif(self) -> bool:
        return any(l.actif for l in self.liens) or bool(self.passerelles_actives())

    # ------------------------------------------------------------ passerelle LoRa

    def radio_active(self) -> bool:
        return any(l.actif and l.prefixe == "lora://" for l in self.liens)

    def est_passerelle(self) -> bool:
        """Toute radio LoRa active fait de ce nœud une passerelle (réglage lora.passerelle)."""
        return self.radio_active() and bool(self.noyau.config.get("lora.passerelle", True))

    def passerelles_actives(self) -> list[str]:
        maintenant = time.time()
        for pid, vu in list(self.passerelles.items()):
            if maintenant - vu > PASSERELLE_VALIDITE_S:
                self.passerelles.pop(pid, None)
        return list(self.passerelles)

    def clients_actifs(self) -> list[str]:
        maintenant = time.time()
        for pid, vu in list(self.clients.items()):
            if maintenant - vu > CLIENT_VALIDITE_S:
                self.clients.pop(pid, None)
        return list(self.clients)

    def noter_passerelle(self, pair_id: str) -> None:
        """Annonce locale d'une passerelle : on s'y inscrit (aussitôt si elle est nouvelle)."""
        if pair_id == self.noyau.identity.peer_id or self.radio_active():
            return                               # nous avons notre propre radio
        nouvelle = pair_id not in self.passerelles
        self.passerelles[pair_id] = time.time()
        if nouvelle:
            asyncio.ensure_future(self.inscrire(pair_id))

    async def inscrire(self, passerelle: str) -> bool:
        """« Remettez-moi les trames de la radio » — rien d'autre : ni qui l'on est pour d'autres, ni qui l'on attend."""
        corps = {"v": VERSION_SCELLEE, "inscription": 1, "id": secrets.token_hex(12)}
        return await self._vers_pair(passerelle, corps)

    async def inscrire_partout(self) -> int:
        n = 0
        for pid in self.passerelles_actives():
            n += bool(await self.inscrire(pid))
        return n

    def sceller(self, destinataire: str, brut: bytes) -> dict | None:
        """Trame chiffrée pour le destinataire, sans son identifiant (version 2)."""
        from nacl.public import SealedBox
        from ..crypto.identity import curve_public_key
        try:
            boite = SealedBox(curve_public_key(destinataire)).encrypt(brut)
        except Exception:
            return None
        return {"v": VERSION_SCELLEE, "id": secrets.token_hex(12), "ttl": SAUTS_MAX, "s": boite}

    def _ouvrir(self, boite: bytes) -> bytes | None:
        from nacl.public import SealedBox
        try:
            return SealedBox(self.noyau.identity.private_key).decrypt(boite)
        except Exception:
            return None

    def _scellee_attendue(self) -> bool:
        """Une radio ou une passerelle est sur le chemin : on scelle."""
        return self.radio_active() or bool(self.passerelles_actives())

    def lien_pour(self, adresse: str):
        return next((l for l in self.liens if l.actif and adresse.startswith(l.prefixe)), None)

    def adresses_voisines(self) -> list[str]:
        vues = []
        for lien in self.liens:
            if lien.actif:
                vues += lien.voisins()
        return list(dict.fromkeys(vues))

    def ajouter(self, lien: _LienBase) -> None:
        lien.on_message = self._arrivee
        lien.on_voisin = self._nouveau_voisin
        self.liens.append(lien)

    # ------------------------------------------------------------ réception

    async def _arrivee(self, donnees: bytes, origine: str) -> None:
        """Trame d'un lien de proximité : elle suit le chemin normal du noyau."""
        await self.noyau.handle_raw(donnees, origine, None)

    def noter_voisin(self, pair_id: str, adresse: str) -> None:
        if est_proche(adresse) and not adresse.startswith("maille://"):
            nouveau = self.voisins.get(pair_id) != adresse
            self.voisins[pair_id] = adresse
            if nouveau:
                self._remettre_gardees(adresse)

    def _nouveau_voisin(self, adresse: str) -> None:
        self._remettre_gardees(adresse)

    def _remettre_gardees(self, adresse: str) -> None:
        """Un voisin arrive : on lui confie les trames récentes encore en route."""
        maintenant = time.time()
        for ident, garde in list(self._gardees.items()):
            if maintenant - garde["t"] > GARDE_S:
                self._gardees.pop(ident, None)
                continue
            if adresse in garde["remis"] or garde["ttl"] <= 1:
                continue
            asyncio.ensure_future(self._remettre_une(adresse, garde))

    async def _remettre_une(self, adresse: str, garde: dict) -> None:
        """
        Remise tardive d'une trame gardée. L'adresse n'est marquée « servie »
        qu'en cas de succès (17.13) : un voisin qui apparaît avant de s'être
        présenté ne peut pas encore la recevoir ; marqué trop tôt, il ne la
        recevait jamais, même une fois identifié.
        """
        if adresse in garde["remis"]:
            return
        if await self._envoyer_a(adresse, garde["corps"]):
            garde["remis"].add(adresse)
            self.stats["remises_tardives"] += 1

    # ------------------------------------------------------------ émission

    async def emettre(self, destinataire: str, brut: bytes) -> bool:
        """Confie au maillage une trame (déjà scellée pour `destinataire`)."""
        if self._scellee_attendue() and self.noyau.config.get("proximite.sceller", True):
            corps = self.sceller(destinataire, brut)
            if corps is not None:
                self._marquer_vue(corps["id"])
                self.stats["emises"] += 1
                self.stats["scellees_emises"] += 1
                return await self._propager_scellee(corps, origine=None, emetteur=None)
        corps = {"id": secrets.token_hex(12), "dest": destinataire, "ttl": SAUTS_MAX, "d": brut}
        self._marquer_vue(corps["id"])
        self.stats["emises"] += 1
        return await self._propager(corps, exclure=None)

    async def _propager(self, corps: dict, exclure: str | None) -> bool:
        voisin_direct = self.voisins.get(corps["dest"])
        cibles = [voisin_direct] if voisin_direct and self.lien_pour(voisin_direct) \
            and self.lien_pour(voisin_direct).is_connected(voisin_direct) else \
            [a for a in self.adresses_voisines() if a != exclure]
        remis = set()
        for adresse in cibles:
            if await self._envoyer_a(adresse, corps):
                remis.add(adresse)
        if not remis and exclure is None:
            # Aucun voisin : un pont récent (≤ 30 min) ramène la trame dans sa
            # maille — c'est ainsi que l'accusé retrouve l'expéditeur (17.13).
            for pont, depuis in list(self.ponts.items()):
                if time.time() - depuis > GARDE_S:
                    self.ponts.pop(pont, None)
                elif await self._vers_pont(pont, corps):
                    remis.add(f"pont:{pont}")
        if corps["dest"] not in self.voisins or not remis:
            self._garder(corps, remis)
        return bool(remis) or bool(self._gardees.get(corps["id"]))

    async def _propager_scellee(self, corps: dict, origine: str | None, emetteur: str | None) -> bool:
        """
        Sans destinataire en clair, une trame scellée va partout où elle peut être
        utile : aux voisins de proximité (radio, Bluetooth), aux passerelles de
        notre réseau si nous sommes un poste sans radio, et — si nous sommes
        passerelle et qu'elle arrive de la radio — à chaque poste de notre réseau.
        """
        remis: set = set()
        for adresse in self.adresses_voisines():
            if adresse != origine and await self._envoyer_a(adresse, corps):
                remis.add(adresse)
                if adresse.startswith("lora://"):
                    self.stats["vers_radio"] += 1
        depuis_proche = origine is not None and est_proche(origine)
        if origine is None or depuis_proche:
            for pid in self.passerelles_actives():
                if pid != emetteur and await self._vers_pair(pid, corps):
                    remis.add(f"passerelle:{pid}")
        if self.est_passerelle() and depuis_proche:
            for pid in self.clients_actifs():
                if pid != emetteur and await self._vers_pair(pid, corps):
                    remis.add(f"client:{pid}")
                    self.stats["vers_clients"] += 1
        self._garder(corps, remis)
        return bool(remis) or bool(self._gardees.get(corps["id"]))

    async def _vers_pair(self, pair_id: str, corps: dict) -> bool:
        """Enveloppe « maille » vers un poste du réseau local (passerelle ou client)."""
        pair = self.noyau.registry.get(pair_id)
        point = getattr(pair, "endpoint", None) if pair is not None else None
        if not point or est_proche(point) or getattr(self.noyau, "transport", None) is None:
            return False
        from ..protocol.message import Message, MessageType
        msg = Message.create(self.noyau.identity.peer_id, pair_id,
                             cbor2.dumps(corps, canonical=True), MessageType.MAILLE, ttl=GARDE_S)
        await self.noyau.security.preparer(msg, self.noyau.identity.signing_key)
        try:
            return await self.noyau.transport.send(point, msg.to_bytes())
        except Exception:
            return False

    async def _recevoir_scellee(self, emetteur: str, corps: dict, origine: str,
                                retour: str | None = None) -> None:
        if corps.get("inscription"):
            # Un poste de notre réseau local demande les trames de la radio.
            if self.est_passerelle() and not est_proche(origine) \
                    and not (origine or "").startswith("maille:"):
                if emetteur in self.clients or len(self.clients_actifs()) < CLIENTS_MAX:
                    self.clients[emetteur] = time.time()
                    self.stats["inscriptions"] += 1
                    pair = self.noyau.registry.get(emetteur)
                    if retour and not est_proche(retour) and (pair is None or not pair.endpoint):
                        # Client « discret » (il ne s'annonce pas) : son adresse de retour suffit.
                        self.noyau.registry.add(emetteur, endpoint=retour, source="lan")
            return
        if not isinstance(corps.get("id"), str) or not isinstance(corps.get("s"), bytes) \
                or len(corps["s"]) > TAILLE_MAX_TRAME:
            return
        if est_proche(origine):
            self.noter_voisin(emetteur, origine)
        elif emetteur in self.clients:
            self.clients[emetteur] = time.time()
        if not self._marquer_vue(corps["id"]):
            self.stats["doublons"] += 1
            return
        brut = self._ouvrir(corps["s"])
        if brut is not None:
            self.stats["recues"] += 1
            self.stats["scellees_recues"] += 1
            await self.noyau.handle_raw(brut, f"maille:{emetteur}", None)
            return
        if not self.noyau.config.get("proximite.relayer", True):
            return
        try:
            ttl = min(int(corps.get("ttl", 0)), SAUTS_MAX) - 1
        except (TypeError, ValueError):
            return
        depuis_client = not est_proche(origine) and emetteur in self.clients
        # Un client confie sa trame à SA passerelle : elle part à la radio même au
        # dernier saut autorisé ; ailleurs, le compte des sauts s'applique.
        if ttl < 1 and not depuis_client:
            return
        self.stats["relayees"] += 1
        await self._propager_scellee({**corps, "ttl": max(ttl, 1)}, origine, emetteur)

    def _garder(self, corps: dict, remis: set) -> None:
        self._gardees[corps["id"]] = {"corps": corps, "t": time.time(), "ttl": corps["ttl"],
                                      "remis": set(remis)}
        while len(self._gardees) > MAX_GARDEES:
            self._gardees.popitem(last=False)

    async def _envoyer_a(self, adresse: str, corps: dict) -> bool:
        from ..protocol.message import Message, MessageType
        if adresse.startswith("lora://") and corps.get("v") != VERSION_SCELLEE \
                and self.noyau.config.get("proximite.sceller", True):
            # Sur la radio, que n'importe qui écoute, le destinataire ne voyage
            # jamais en clair : la trame est scellée à l'entrée.
            scellee = self.sceller(corps["dest"], corps["d"])
            if scellee is not None:
                corps = {**scellee, "id": corps["id"], "ttl": corps["ttl"]}
        lien = self.lien_pour(adresse)
        if lien is None:
            return False
        voisin = next((p for p, a in self.voisins.items() if a == adresse), None)
        if voisin is None:
            # Voisin pas encore identifié : la trame lui est confiée sous l'enveloppe
            # « maille » adressée… à personne en particulier n'est pas possible
            # (tout est scellé pour un destinataire). On attend qu'il se présente.
            return False
        msg = Message.create(self.noyau.identity.peer_id, voisin,
                             cbor2.dumps(corps, canonical=True), MessageType.MAILLE, ttl=GARDE_S)
        msg.header.advertised_endpoint = adresse_maille(self.noyau.identity.peer_id)
        # Preuve de travail COMPLÈTE à chaque saut : c'est ce qui rend coûteuse
        # l'inondation d'un maillage par un voisin hostile.
        await self.noyau.security.preparer(msg, self.noyau.identity.signing_key)
        return await lien.send(adresse, msg.to_bytes())

    # ------------------------------------------------------------ relais

    def _marquer_vue(self, ident: str) -> bool:
        if ident in self._vues:
            return False
        self._vues[ident] = time.time()
        while len(self._vues) > MAX_VUES:
            self._vues.popitem(last=False)
        return True

    async def recevoir(self, emetteur: str, charge: bytes, origine: str, retour: str | None = None) -> None:
        """Enveloppe « maille » d'un voisin : pour nous, ou à faire suivre."""
        try:
            corps = cbor2.loads(charge)
        except Exception:
            return
        if isinstance(corps, dict) and corps.get("v") == VERSION_SCELLEE:
            await self._recevoir_scellee(emetteur, corps, origine, retour)
            return
        if not isinstance(corps, dict) or not isinstance(corps.get("d"), bytes) \
                or not isinstance(corps.get("id"), str) or not isinstance(corps.get("dest"), str):
            return
        if est_proche(origine):
            self.noter_voisin(emetteur, origine)
        elif not (origine or "").startswith("maille:"):
            # Trame du maillage arrivée par Internet : son émetteur est un pont,
            # par lequel nos réponses (accusés) peuvent regagner sa maille.
            self.ponts[emetteur] = time.time()
        if not self._marquer_vue(corps["id"]):
            self.stats["doublons"] += 1
            return
        if corps["dest"] == self.noyau.identity.peer_id:
            self.stats["recues"] += 1
            await self.noyau.handle_raw(corps["d"], f"maille:{emetteur}", None)
            return
        if not self.noyau.config.get("proximite.relayer", True):
            return
        try:
            # Un voisin hostile ne doit pas étendre la portée d'une trame : plafond.
            ttl = min(int(corps.get("ttl", 0)), SAUTS_MAX) - 1
        except (TypeError, ValueError):
            return
        if ttl < 1 or len(corps["d"]) > TAILLE_MAX_TRAME:
            return
        corps = {**corps, "ttl": ttl}
        self.stats["relayees"] += 1
        if await self._ponter(corps):
            return
        await self._propager(corps, exclure=origine)

    async def _vers_pont(self, pont: str, corps: dict) -> bool:
        pair = self.noyau.registry.get(pont)
        point = getattr(pair, "endpoint", None) if pair is not None else None
        if not point or est_proche(point):
            return False
        from ..protocol.message import Message, MessageType
        msg = Message.create(self.noyau.identity.peer_id, pont,
                             cbor2.dumps(corps, canonical=True), MessageType.MAILLE, ttl=GARDE_S)
        await self.noyau.security.preparer(msg, self.noyau.identity.signing_key)
        try:
            return await self.noyau.transport.send(point, msg.to_bytes())
        except Exception:
            return False

    async def _ponter(self, corps: dict) -> bool:
        """
        Pont vers Internet (17.13) : ce nœud connaît le destinataire et peut le
        joindre par le réseau ? La trame lui part directement, sous l'enveloppe
        « maille » (scellée pour lui, toujours illisible du pont). Sans quoi
        deux îlots Bluetooth ne communiquaient que si quelqu'un passait de l'un
        à l'autre, même quand un relais avait Internet.
        """
        if not self.noyau.config.get("proximite.pont", True):
            return False
        pair = self.noyau.registry.get(corps["dest"])
        point = getattr(pair, "endpoint", None) if pair is not None else None
        if not point or est_proche(point) or getattr(self.noyau, "transport", None) is None:
            return False
        from ..protocol.message import Message, MessageType
        msg = Message.create(self.noyau.identity.peer_id, corps["dest"],
                             cbor2.dumps(corps, canonical=True), MessageType.MAILLE, ttl=GARDE_S)
        await self.noyau.security.preparer(msg, self.noyau.identity.signing_key)
        try:
            ok = await self.noyau.transport.send(point, msg.to_bytes())
        except Exception:
            ok = False
        if ok:
            self.stats["pontees"] = self.stats.get("pontees", 0) + 1
        return ok

    def etat(self) -> dict:
        return {"actif": self.actif, "liens": [type(l).__name__ for l in self.liens if l.actif],
                "passerelle": self.est_passerelle(), "clients": len(self.clients_actifs()),
                "passerelles": len(self.passerelles_actives()),
                "voisins": len(self.adresses_voisines()), "voisins_identifies": len(self.voisins),
                "en_attente": len(self._gardees), **self.stats}


def adresse_maille(pair_id: str) -> str:
    return f"maille://{pair_id}"


# ====================================================== appareils du système (17.8)
#
# NKUL ne fait pas l'appairage lui-même : il exige une confirmation (code à
# comparer) que seul le système sait présenter. NKUL lit donc les appareils que
# le système connaît — appairés sous Windows, connus de BlueZ sous Linux — et
# essaie chacun : un appareil qui répond par un salut NKUL signé est un nœud.

def appareils_systeme(recherche_s: float = 0.0) -> list[dict]:
    """[{"mac": "AA:BB:…", "nom": "Téléphone de Bachir"}] — jamais d'exception."""
    import sys
    try:
        if sys.platform.startswith("win"):
            return _appareils_windows()
        if sys.platform.startswith("linux"):
            return _appareils_linux(recherche_s)
    except Exception:
        pass
    return []


def _appareils_windows() -> list[dict]:            # pragma: no cover - Windows
    import winreg
    liste = []
    chemin = r"SYSTEM\CurrentControlSet\Services\BTHPORT\Parameters\Devices"
    with winreg.OpenKey(winreg.HKEY_LOCAL_MACHINE, chemin) as cle:
        for i in range(winreg.QueryInfoKey(cle)[0]):
            brut = winreg.EnumKey(cle, i)
            if len(brut) != 12:
                continue
            mac = ":".join(brut[j:j + 2] for j in range(0, 12, 2)).upper()
            nom = mac
            try:
                with winreg.OpenKey(cle, brut) as appareil:
                    valeur, _type = winreg.QueryValueEx(appareil, "Name")
                    if isinstance(valeur, bytes):
                        nom = valeur.split(b"\x00", 1)[0].decode("utf-8", "replace") or mac
                    elif valeur:
                        nom = str(valeur)
            except OSError:
                pass
            liste.append({"mac": mac, "nom": nom})
    return liste


def _appareils_linux(recherche_s: float = 0.0) -> list[dict]:
    import re
    import shutil
    import subprocess
    if shutil.which("bluetoothctl") is None:
        return []
    if recherche_s > 0:                              # recherche active, quelques secondes
        with contextlib.suppress(Exception):
            subprocess.run(["bluetoothctl", "--timeout", str(int(recherche_s)), "scan", "on"],
                           capture_output=True, timeout=recherche_s + 5)
    sortie = subprocess.run(["bluetoothctl", "devices"], capture_output=True, text=True,
                            timeout=8).stdout
    return analyser_bluetoothctl(sortie)


def analyser_bluetoothctl(sortie: str) -> list[dict]:
    """« Device AA:BB:CC:DD:EE:FF Nom » → liste d'appareils (sans doublon)."""
    import re
    vus, liste = set(), []
    for ligne in sortie.splitlines():
        m = re.match(r"\s*Device\s+([0-9A-Fa-f:]{17})\s*(.*)$", ligne)
        if m and m.group(1).upper() not in vus:
            vus.add(m.group(1).upper())
            liste.append({"mac": m.group(1).upper(), "nom": m.group(2).strip() or m.group(1).upper()})
    return liste


def ouvrir_reglages_bluetooth() -> bool:
    """Ouvre la page Bluetooth du système, pour appairer un nouvel appareil."""
    import os
    import shutil
    import subprocess
    import sys
    try:
        if sys.platform.startswith("win"):
            os.startfile("ms-settings:bluetooth")   # type: ignore[attr-defined]
            return True
        if sys.platform == "darwin":
            subprocess.Popen(["open", "x-apple.systempreferences:com.apple.preferences.Bluetooth"])
            return True
        for commande in (["gnome-control-center", "bluetooth"], ["blueman-manager"],
                         ["systemsettings", "kcm_bluetooth"]):
            if shutil.which(commande[0]):
                subprocess.Popen(commande)
                return True
    except Exception:
        pass
    return False
