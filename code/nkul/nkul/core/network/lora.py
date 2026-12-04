"""
nkul/core/network/lora.py — Radio LoRa (Meshtastic) : des textes courts à
plusieurs kilomètres, sans Internet ni réseau mobile (17.15).

Une radio Meshtastic (T-Beam, Heltec, RAK…) branchée en USB devient un lien de
proximité de plus, à côté du Bluetooth : mêmes trames NKUL, chiffrées et
signées de bout en bout, même salut signé, même maillage de proche en proche.
La radio ne voit que des octets opaques sur le port applicatif privé (256) ;
le chiffrement du canal Meshtastic s'y ajoute, il ne le remplace pas.

Trois contraintes de la radio dictent la forme :

  * **233 octets par paquet** : une trame NKUL (≈ 500 octets pour un texte) est
    découpée en fragments numérotés, puis réassemblée à l'arrivée ;
  * **un débit d'environ 1 kbit/s** : les fragments partent un à un, espacés
    (`lora.intervalle_s`), et une trame de plus de `TAILLE_MAX_LORA` octets est
    refusée — fichiers, appels et images restent au Bluetooth, au Wi-Fi ou à
    Internet ; la radio porte les textes courts, les accusés et les poignées
    de main ;
  * **un canal partagé** : le salut est diffusé à tous (au démarrage, puis
    toutes les `lora.annonce_s` secondes) ; tout le reste part vers UNE radio,
    avec accusé radio (Meshtastic répète un paquet non accusé).

Format d'un fragment (8 octets d'en-tête, puis les données) :

    « N » | drapeaux (bit 0 : diffusé) | n° de trame (4) | rang (1) | total (1)

Adresses :  lora://!a1b2c3d4   — la radio Meshtastic d'un voisin (son n° de nœud)
"""

from __future__ import annotations

import asyncio
import contextlib
import re
import secrets
import struct
import threading
import time
from collections import OrderedDict

from .proximite import MAGIC_SALUT, _LienBase, journal_bt, lire_salut

PREFIXE = "lora://"
DIFFUSION = "lora://*"

MTU_RADIO = 233                  # mesh_pb2.Constants.DATA_PAYLOAD_LEN
EN_TETE = 8
MAGIC_FRAGMENT = b"N"
FRAGMENTS_MAX = 16               # au-delà, la trame n'a rien à faire sur la radio
TAILLE_MAX_LORA = FRAGMENTS_MAX * (MTU_RADIO - EN_TETE)      # 3 600 octets
FILE_MAX_FRAGMENTS = 48          # ≈ 2 min 30 d'émission en attente, pas plus
REASSEMBLAGE_S = 180             # une trame incomplète est oubliée après 3 min
ASSEMBLAGES_MAX = 32             # trames incomplètes gardées, toutes radios confondues
ASSEMBLAGES_PAR_RADIO = 6
VOISIN_S = 1800                  # une radio entendue il y a moins de 30 min est « à portée »
REPONSE_SALUT_S = 60             # on répond à un salut diffusé au plus une fois par minute
REPONSES_PAR_MINUTE = 6          # … et à six radios différentes par minute, en tout
INTERVALLE_S = 3.0               # espacement d'un fragment plein (≈ 2 s d'antenne en LongFast)
ANNONCE_S = 600
PORT_PRIVE = 256                 # PortNum.PRIVATE_APP de Meshtastic

_NOEUD = re.compile(r"^![0-9a-f]{8}$")


# ================================================================= adresses

def lire_lora(adresse: str | None) -> str | None:
    """« lora://!A1B2C3D4 » → « !a1b2c3d4 » ; toute autre forme → None."""
    if not isinstance(adresse, str) or not adresse.startswith(PREFIXE):
        return None
    noeud = adresse[len(PREFIXE):].strip().lower()
    if not noeud.startswith("!"):
        noeud = "!" + noeud
    return noeud if _NOEUD.match(noeud) else None


def ecrire_lora(noeud: str | int) -> str:
    """N° de nœud Meshtastic (entier ou « !xxxxxxxx ») → « lora://!xxxxxxxx »."""
    if isinstance(noeud, int):
        noeud = f"!{noeud & 0xFFFFFFFF:08x}"
    lu = lire_lora(PREFIXE + str(noeud))
    if lu is None:
        raise ValueError(f"numéro de radio invalide : {noeud!r}")
    return PREFIXE + lu


# ============================================================ fragmentation

def fragmenter(trame: bytes, mtu: int = MTU_RADIO, diffusee: bool = False,
               ident: int | None = None) -> list[bytes]:
    """Découpe une trame en fragments d'au plus `mtu` octets (en-tête compris)."""
    utile = mtu - EN_TETE
    if utile < 16:
        raise ValueError("MTU trop petit")
    total = max(1, -(-len(trame) // utile))
    if total > FRAGMENTS_MAX:
        raise ValueError(f"trame trop longue pour la radio ({len(trame)} octets)")
    ident = secrets.randbits(32) if ident is None else ident
    drapeaux = 1 if diffusee else 0
    return [MAGIC_FRAGMENT + struct.pack(">BIBB", drapeaux, ident, rang, total)
            + trame[rang * utile:(rang + 1) * utile] for rang in range(total)]


def lire_fragment(paquet: bytes) -> tuple[bool, int, int, int, bytes] | None:
    """Fragment → (diffusé, n° de trame, rang, total, données) ; malformé → None."""
    if not isinstance(paquet, (bytes, bytearray)) or len(paquet) < EN_TETE + 1 \
            or paquet[:1] != MAGIC_FRAGMENT or len(paquet) > MTU_RADIO:
        return None
    drapeaux, ident, rang, total = struct.unpack(">BIBB", paquet[1:EN_TETE])
    if not 1 <= total <= FRAGMENTS_MAX or rang >= total:
        return None
    return bool(drapeaux & 1), ident, rang, total, bytes(paquet[EN_TETE:])


class Reassembleur:
    """
    Recolle les fragments, trame par trame, sous des plafonds stricts : une
    radio hostile qui n'envoie que des débuts de trames ne peut garder plus de
    `ASSEMBLAGES_PAR_RADIO` trames ouvertes, ni le tout plus de
    `ASSEMBLAGES_MAX` ; une trame incomplète est oubliée au bout de
    `REASSEMBLAGE_S` secondes.
    """

    def __init__(self) -> None:
        self._en_cours: OrderedDict[tuple[str, int], dict] = OrderedDict()
        self.stats = {"completes": 0, "abandonnees": 0, "rejetes": 0}

    def __len__(self) -> int:
        return len(self._en_cours)

    def purger(self, maintenant: float | None = None) -> None:
        maintenant = time.monotonic() if maintenant is None else maintenant
        for cle, etat in list(self._en_cours.items()):
            if maintenant - etat["t"] > REASSEMBLAGE_S:
                self._en_cours.pop(cle, None)
                self.stats["abandonnees"] += 1

    def ajouter(self, origine: str, paquet: bytes) -> tuple[bytes, bool] | None:
        """Un fragment arrive : (trame complète, diffusée) quand elle l'est, sinon None."""
        lu = lire_fragment(paquet)
        if lu is None:
            self.stats["rejetes"] += 1
            return None
        diffusee, ident, rang, total, donnees = lu
        if total == 1:
            self.stats["completes"] += 1
            return donnees, diffusee
        self.purger()
        cle = (origine, ident)
        etat = self._en_cours.get(cle)
        if etat is None:
            if sum(1 for o, _ in self._en_cours if o == origine) >= ASSEMBLAGES_PAR_RADIO:
                # On sacrifie la plus ancienne trame de CETTE radio, pas celles des autres.
                plus_vieille = next(c for c in self._en_cours if c[0] == origine)
                self._en_cours.pop(plus_vieille, None)
                self.stats["abandonnees"] += 1
            while len(self._en_cours) >= ASSEMBLAGES_MAX:
                self._en_cours.popitem(last=False)
                self.stats["abandonnees"] += 1
            etat = {"total": total, "parts": {}, "t": time.monotonic(), "diffusee": diffusee}
            self._en_cours[cle] = etat
        elif etat["total"] != total:
            self.stats["rejetes"] += 1              # incohérent : on n'en tient pas compte
            return None
        etat["parts"].setdefault(rang, donnees)     # un doublon (répétition radio) ne remplace rien
        if len(etat["parts"]) < total:
            return None
        self._en_cours.pop(cle, None)
        self.stats["completes"] += 1
        return b"".join(etat["parts"][i] for i in range(total)), etat["diffusee"]


# =================================================================== radios
#
# Contrat d'une radio :  ouvrir(rappel) -> n° de nœud « !xxxxxxxx » (bloquant) ;
# envoyer(destination | None, paquet) ; fermer().  `rappel(origine, paquet,
# diffuse)` peut être appelé depuis n'importe quel fil.

class RadioSimulee:
    """
    L'air, en mémoire, pour les essais : chaque radio a un nom ; deux radios ne
    s'entendent que si elles ont été déclarées à portée. Pertes réglables.
    """

    _air: dict[str, "RadioSimulee"] = {}
    _portee: set[frozenset] = set()
    perte = 0.0                    # proportion de paquets perdus (0 à 1)

    def __init__(self, nom: str) -> None:
        self.nom = nom
        import hashlib
        self.noeud = "!" + hashlib.sha256(b"nkul-lora:" + nom.encode()).hexdigest()[:8]
        self.mtu = MTU_RADIO
        self._rappel = None
        self.emis: list[tuple[str | None, int]] = []      # (destination, taille), pour les essais

    @classmethod
    def a_portee(cls, a: str, b: str, oui: bool = True) -> None:
        (cls._portee.add if oui else cls._portee.discard)(frozenset((a, b)))

    @classmethod
    def reinitialiser(cls) -> None:
        cls._air.clear()
        cls._portee.clear()
        cls.perte = 0.0

    def ouvrir(self, rappel) -> str:
        self._rappel = rappel
        self._air[self.nom] = self
        return self.noeud

    def envoyer(self, destination: str | None, paquet: bytes) -> None:
        import random
        if len(paquet) > self.mtu:
            raise ValueError("paquet plus long que le MTU de la radio")
        self.emis.append((destination, len(paquet)))
        for nom, autre in list(self._air.items()):
            if autre is self or frozenset((self.nom, nom)) not in self._portee:
                continue
            if destination is not None and autre.noeud != destination:
                continue
            if self.perte and random.random() < self.perte:
                continue
            if autre._rappel is not None:
                autre._rappel(self.noeud, bytes(paquet), destination is None)

    def fermer(self) -> None:
        self._air.pop(self.nom, None)
        self._rappel = None


def ports_meshtastic() -> list[str]:
    """Ports série où une radio Meshtastic est probablement branchée (sans exception)."""
    try:
        import meshtastic.util
        return list(meshtastic.util.findPorts(True))
    except Exception:
        return []


def meshtastic_disponible() -> bool:
    try:
        import meshtastic.serial_interface  # noqa: F401
        import pubsub  # noqa: F401
        return True
    except Exception:
        return False


class RadioMeshtastic:
    """
    Une radio Meshtastic sur un port série (USB), par la bibliothèque
    `meshtastic` (pip install meshtastic). Port vide : détection automatique —
    il faut alors une seule radio branchée.
    """

    def __init__(self, port: str | None = None) -> None:
        self.port = (port or "").strip() or None
        self.mtu = MTU_RADIO
        self.noeud: str | None = None
        self._interface = None
        self._rappel = None
        self.on_perte = None             # rappel() : la radio a été débranchée

    def ouvrir(self, rappel) -> str:
        try:
            import meshtastic.serial_interface
            from pubsub import pub
        except Exception as exc:
            raise OSError("La bibliothèque « meshtastic » manque : pip install meshtastic") from exc
        port = self.port
        if port is None:
            ports = ports_meshtastic()
            if not ports:
                raise OSError("Aucune radio Meshtastic détectée : branchez-la en USB "
                              "(et installez son pilote série — CP210x ou CH9102).")
            if len(ports) > 1:
                raise OSError(f"Plusieurs ports série ({', '.join(ports)}) : choisissez "
                              "celui de la radio dans Réglages › Réseau › LoRa.")
            port = ports[0]
        try:
            interface = meshtastic.serial_interface.SerialInterface(devPath=port, timeout=30)
        except BaseException as exc:      # la bibliothèque appelle parfois sys.exit()
            if isinstance(exc, KeyboardInterrupt):
                raise
            raise OSError(f"Ouverture de la radio sur {port} impossible : {exc}") from None
        info = getattr(interface, "myInfo", None)
        numero = getattr(info, "my_node_num", None)
        if numero is None:
            with contextlib.suppress(Exception):
                interface.close()
            raise OSError(f"La radio sur {port} n'a pas répondu (est-ce bien une Meshtastic ?)")
        self._interface, self._rappel, self.port = interface, rappel, port
        self.noeud = f"!{int(numero) & 0xFFFFFFFF:08x}"
        pub.subscribe(self._recu, "meshtastic.receive")
        pub.subscribe(self._perdue, "meshtastic.connection.lost")
        return self.noeud

    def _recu(self, packet, interface=None) -> None:
        """Rappel de la bibliothèque (son fil de lecture) : ne garde que NOS paquets."""
        if interface is not None and interface is not self._interface:
            return
        try:
            decode = packet.get("decoded") or {}
            port = decode.get("portnum")
            if port not in ("PRIVATE_APP", PORT_PRIVE):
                return
            charge = decode.get("payload")
            origine = packet.get("from")
            if not isinstance(charge, (bytes, bytearray)) or not isinstance(origine, int):
                return
            diffuse = packet.get("to") in (0xFFFFFFFF, None)
            if self._rappel is not None:
                self._rappel(f"!{origine & 0xFFFFFFFF:08x}", bytes(charge), diffuse)
        except Exception:
            pass

    def _perdue(self, interface=None) -> None:
        if interface is not None and interface is not self._interface:
            return
        journal_bt("LoRa : liaison série avec la radio perdue")
        if self.on_perte is not None:
            with contextlib.suppress(Exception):
                self.on_perte()

    def envoyer(self, destination: str | None, paquet: bytes) -> None:
        if self._interface is None:
            raise OSError("radio fermée")
        if destination is None:
            self._interface.sendData(bytes(paquet), destinationId="^all", portNum=PORT_PRIVE,
                                     wantAck=False)
        else:
            self._interface.sendData(bytes(paquet), destinationId=int(destination[1:], 16),
                                     portNum=PORT_PRIVE, wantAck=True)

    def fermer(self) -> None:
        interface, self._interface = self._interface, None
        with contextlib.suppress(Exception):
            from pubsub import pub
            pub.unsubscribe(self._recu, "meshtastic.receive")
            pub.unsubscribe(self._perdue, "meshtastic.connection.lost")
        if interface is not None:
            with contextlib.suppress(Exception):
                interface.close()


# ===================================================================== lien

class LienLoRa(_LienBase):
    """Lien de proximité par radio LoRa : fragmentation, cadence, voisins entendus."""

    prefixe = PREFIXE

    def __init__(self, radio, intervalle_s: float = INTERVALLE_S, annonce_s: float = ANNONCE_S,
                 annoncer: bool = True) -> None:
        super().__init__()
        self.radio = radio
        self.intervalle_s = max(0.0, float(intervalle_s))
        self.annonce_s = max(30.0, float(annonce_s))
        self.annoncer = bool(annoncer)
        self.canal = 0
        self.noeud: str | None = None
        self._entendus: dict[str, float] = {}          # adresse → dernière trame entendue
        self._reponses: dict[str, float] = {}          # adresse → dernier salut renvoyé
        self._file: asyncio.Queue | None = None
        self._en_file = 0
        self._verrou = threading.Lock()
        self._taches: list[asyncio.Task] = []
        self._boucle: asyncio.AbstractEventLoop | None = None
        self._reassembleur = Reassembleur()
        self.stats = {"trames_emises": 0, "trames_recues": 0, "fragments_emis": 0,
                      "fragments_recus": 0, "refusees_trop_longues": 0, "refusees_file_pleine": 0,
                      "echecs_radio": 0}

    @property
    def adresse(self) -> str | None:
        return PREFIXE + self.noeud if self.noeud else None

    async def start(self) -> None:
        self._boucle = asyncio.get_running_loop()
        try:
            self.noeud = await self._boucle.run_in_executor(None, self.radio.ouvrir, self._depuis_radio)
        except OSError as exc:
            journal_bt(f"LoRa : ÉCHEC d'ouverture — {exc}")
            raise
        if hasattr(self.radio, "on_perte"):
            self.radio.on_perte = lambda: self._boucle.call_soon_threadsafe(self._radio_perdue)
        self._file = asyncio.Queue()
        self.actif = True
        journal_bt(f"LoRa : radio {self.noeud} ouverte "
                   f"({getattr(self.radio, 'port', None) or type(self.radio).__name__})")
        self._taches = [asyncio.ensure_future(self._emetteur())]
        if self.annoncer:
            self._taches.append(asyncio.ensure_future(self._annonces()))

    def _radio_perdue(self) -> None:
        self.actif = False
        journal_bt("LoRa : radio débranchée — le lien est coupé")

    # ------------------------------------------------------------ réception

    def _depuis_radio(self, origine: str, paquet: bytes, diffuse: bool) -> None:
        """Fil de la radio → boucle : rien n'est traité hors de la boucle."""
        boucle = self._boucle
        if boucle is not None and not boucle.is_closed():
            with contextlib.suppress(RuntimeError):
                boucle.call_soon_threadsafe(self._paquet, origine, paquet, diffuse)

    def _paquet(self, origine: str, paquet: bytes, diffuse: bool) -> None:
        if not self.actif or not _NOEUD.match(origine or "") or origine == self.noeud:
            return
        self.stats["fragments_recus"] += 1
        adresse = PREFIXE + origine
        resultat = self._reassembleur.ajouter(adresse, paquet)
        if resultat is None:
            return
        trame, diffusee = resultat
        nouveau = adresse not in self._entendus or \
            time.monotonic() - self._entendus[adresse] > VOISIN_S
        self._entendus[adresse] = time.monotonic()
        self.stats["trames_recues"] += 1
        nature = "salut" if trame.startswith(MAGIC_SALUT) else "trame"
        journal_bt(f"LoRa ← {nature} de {adresse} ({len(trame)} octets"
                   f"{', diffusé' if diffusee or diffuse else ''})")
        if nouveau and self.on_voisin is not None:
            with contextlib.suppress(Exception):
                self.on_voisin(adresse)
        asyncio.ensure_future(self._traiter(trame, adresse, diffusee or diffuse))

    async def _traiter(self, trame: bytes, adresse: str, diffuse: bool) -> None:
        if trame.startswith(MAGIC_SALUT):
            contenu = lire_salut(trame)
            if contenu is None:
                return
            if self.on_salut is not None:
                with contextlib.suppress(Exception):
                    self.on_salut(contenu, adresse)
            # Salut diffusé : on répond à cette radio seule (au plus une fois par minute).
            # Salut reçu en réponse : on ne répond pas — pas de ping-pong sur l'antenne.
            # Le n° de radio se falsifie (micrologiciel modifié) : le plafond
            # par minute vaut pour toutes les radios réunies.
            maintenant = time.monotonic()
            dernier = self._reponses.get(adresse, -1e9)
            recentes = sum(1 for t in self._reponses.values() if maintenant - t <= 60)
            if diffuse and maintenant - dernier > REPONSE_SALUT_S and recentes < REPONSES_PAR_MINUTE:
                self._reponses[adresse] = maintenant
                if len(self._reponses) > 512:
                    self._reponses = {a: t for a, t in self._reponses.items() if maintenant - t <= 60}
                await self.saluer(adresse)
            return
        if self.on_message is not None:
            with contextlib.suppress(Exception):
                await self.on_message(trame, adresse)

    # ------------------------------------------------------------- émission

    async def send(self, adresse: str, donnees: bytes) -> bool:
        """Met la trame en file d'émission ; False si elle ne peut pas partir par radio."""
        if not self.actif or self._file is None:
            return False
        diffusion = adresse == DIFFUSION
        destination = None if diffusion else lire_lora(adresse)
        if not diffusion and destination is None:
            return False
        if len(donnees) > TAILLE_MAX_LORA:
            self.stats["refusees_trop_longues"] += 1
            journal_bt(f"LoRa : trame de {len(donnees)} octets refusée (radio : "
                       f"{TAILLE_MAX_LORA} au plus — textes courts seulement)")
            return False
        fragments = fragmenter(donnees, getattr(self.radio, "mtu", MTU_RADIO), diffusee=diffusion)
        if self._en_file + len(fragments) > FILE_MAX_FRAGMENTS:
            self.stats["refusees_file_pleine"] += 1
            journal_bt("LoRa : file d'émission pleine — trame refusée")
            return False
        self._en_file += len(fragments)
        for fragment in fragments:
            self._file.put_nowait((destination, fragment))
        self.stats["trames_emises"] += 1
        nature = "salut" if donnees.startswith(MAGIC_SALUT) else "trame"
        journal_bt(f"LoRa → {nature} vers {adresse} ({len(donnees)} octets, "
                   f"{len(fragments)} fragment(s))")
        return True

    async def _emetteur(self) -> None:
        """Un fragment à la fois, espacés : la radio ne doit jamais déborder."""
        boucle = asyncio.get_running_loop()
        while True:
            try:
                destination, fragment = await self._file.get()
            except asyncio.CancelledError:
                return
            self._en_file = max(0, self._en_file - 1)
            if not self.actif:
                continue
            try:
                await boucle.run_in_executor(None, self._envoyer_bloquant, destination, fragment)
                self.stats["fragments_emis"] += 1
            except asyncio.CancelledError:
                return
            except Exception as exc:
                self.stats["echecs_radio"] += 1
                journal_bt(f"LoRa : ÉCHEC d'émission — {exc!r}")
            try:
                await asyncio.sleep(self.intervalle_s * len(fragment) / MTU_RADIO)
            except asyncio.CancelledError:
                return

    def _envoyer_bloquant(self, destination, fragment) -> None:
        with self._verrou:
            self.radio.envoyer(destination, fragment)

    async def annoncer_maintenant(self) -> bool:
        """Diffuse notre salut signé : les NKUL à portée de radio nous découvrent."""
        if self.salut is None:
            return False
        return await self.send(DIFFUSION, self.salut())

    async def _annonces(self) -> None:
        while self.actif:
            with contextlib.suppress(Exception):
                await self.annoncer_maintenant()
            try:
                await asyncio.sleep(self.annonce_s)
            except asyncio.CancelledError:
                return

    async def connecter(self, adresse: str) -> bool:
        return await self.saluer(adresse)

    # --------------------------------------------------------------- état

    def is_connected(self, adresse: str) -> bool:
        vu = self._entendus.get(adresse)
        return vu is not None and time.monotonic() - vu <= VOISIN_S

    def voisins(self) -> list[str]:
        maintenant = time.monotonic()
        return [a for a, vu in self._entendus.items() if maintenant - vu <= VOISIN_S]

    def etat(self) -> dict:
        return {"noeud": self.noeud, "port": getattr(self.radio, "port", None),
                "voisins": len(self.voisins()), "en_file": self._en_file,
                "incompletes": len(self._reassembleur), **self.stats}

    async def stop(self) -> None:
        self.actif = False
        for tache in self._taches:
            tache.cancel()
        self._taches = []
        await asyncio.get_running_loop().run_in_executor(None, self.radio.fermer)
        journal_bt("LoRa : radio fermée")
