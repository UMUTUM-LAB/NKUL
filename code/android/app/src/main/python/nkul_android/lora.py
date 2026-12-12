"""
nkul_android.lora — La radio LoRa Meshtastic, reliée au téléphone en Bluetooth
basse consommation (BLE), comme le fait l'application Meshtastic officielle.

Le lien LoRa du noyau (core/network/lora.py) reste le même : fragments de 233
octets, salut signé diffusé, maillage. Seule change la « radio » : au lieu de
la bibliothèque `meshtastic` sur un port USB, une liaison BLE tenue par le
moteur Kotlin (RadioBle.kt), et ce petit traducteur du protocole Meshtastic.

Protocole BLE de Meshtastic (service 6ba1b218-…) :
  * on écrit des messages ToRadio dans la caractéristique « toRadio » ;
  * on lit des messages FromRadio dans « fromRadio » jusqu'à ce qu'elle soit
    vide, à chaque notification de « fromNum » ;
  * au départ, ToRadio{want_config_id} : la radio répond par sa configuration,
    dont MyNodeInfo (notre numéro de nœud).

Seuls les champs utiles sont codés (protobuf écrit à la main, sans dépendance).
Nos données voyagent sur le port applicatif privé (256), chiffrées et signées
par NKUL ; le chiffrement du canal Meshtastic s'y ajoute.

Auteur : Metsiem Éric Gabriel
"""

from __future__ import annotations

import secrets
import struct
import threading

PORT_PRIVE = 256
DIFFUSION = 0xFFFFFFFF
MTU_RADIO = 233


# ============================================================ protobuf minimal

def _varint(n: int) -> bytes:
    n &= (1 << 64) - 1
    sortie = bytearray()
    while True:
        octet = n & 0x7F
        n >>= 7
        if n:
            sortie.append(octet | 0x80)
        else:
            sortie.append(octet)
            return bytes(sortie)


def _cle(numero: int, type_fil: int) -> bytes:
    return _varint((numero << 3) | type_fil)


def _champ_varint(numero: int, valeur: int) -> bytes:
    return _cle(numero, 0) + _varint(valeur)


def _champ_octets(numero: int, valeur: bytes) -> bytes:
    return _cle(numero, 2) + _varint(len(valeur)) + valeur


def _champ_fixed32(numero: int, valeur: int) -> bytes:
    return _cle(numero, 5) + struct.pack("<I", valeur & 0xFFFFFFFF)


def lire_champs(donnees: bytes) -> dict[int, list]:
    """Message protobuf → {numéro de champ: [valeurs]} (varint, fixed32/64, octets)."""
    champs: dict[int, list] = {}
    i, n = 0, len(donnees)
    while i < n:
        cle, i = _lire_varint(donnees, i)
        numero, type_fil = cle >> 3, cle & 7
        if type_fil == 0:
            valeur, i = _lire_varint(donnees, i)
        elif type_fil == 1:
            valeur = struct.unpack_from("<Q", donnees, i)[0]
            i += 8
        elif type_fil == 2:
            longueur, i = _lire_varint(donnees, i)
            valeur = bytes(donnees[i:i + longueur])
            i += longueur
        elif type_fil == 5:
            valeur = struct.unpack_from("<I", donnees, i)[0]
            i += 4
        else:
            raise ValueError(f"type protobuf {type_fil} non pris en charge")
        champs.setdefault(numero, []).append(valeur)
    return champs


def _lire_varint(donnees: bytes, i: int) -> tuple[int, int]:
    resultat, decalage = 0, 0
    while True:
        octet = donnees[i]
        i += 1
        resultat |= (octet & 0x7F) << decalage
        if not octet & 0x80:
            return resultat, i
        decalage += 7


def toradio_config(identifiant: int) -> bytes:
    """ToRadio{want_config_id} : « envoie-moi ta configuration »."""
    return _champ_varint(3, identifiant)


def toradio_paquet(destination: int, charge: bytes, accuse: bool, identifiant: int | None = None) -> bytes:
    """ToRadio{packet: MeshPacket{to, id, want_ack, decoded: Data{portnum 256, payload}}}."""
    data = _champ_varint(1, PORT_PRIVE) + _champ_octets(2, charge)
    paquet = (_champ_fixed32(2, destination)
              + _champ_octets(4, data)
              + _champ_fixed32(6, identifiant if identifiant is not None else secrets.randbits(32) or 1)
              + (_champ_varint(10, 1) if accuse else b""))
    return _champ_octets(1, paquet)


def lire_fromradio(donnees: bytes) -> dict:
    """
    FromRadio → {"mon_noeud": int} | {"paquet": (origine, destination, charge)}
              | {"config_finie": id} | {}.
    """
    champs = lire_champs(donnees)
    if 3 in champs:                                     # my_info
        info = lire_champs(champs[3][0])
        if 1 in info:
            return {"mon_noeud": int(info[1][0])}
    if 7 in champs:
        return {"config_finie": int(champs[7][0])}
    if 2 in champs:                                     # packet
        paquet = lire_champs(champs[2][0])
        if 4 not in paquet:                             # chiffré pour un autre canal : rien à lire
            return {}
        data = lire_champs(paquet[4][0])
        if int((data.get(1) or [0])[0]) != PORT_PRIVE:
            return {}
        return {"paquet": (int((paquet.get(1) or [0])[0]), int((paquet.get(2) or [DIFFUSION])[0]),
                           bytes((data.get(2) or [b""])[0]))}
    return {}


# ================================================================ la radio

def _ble():
    from java import jclass
    return jclass("cm.umutum.nkul.RadioBle")


class RadioBleAndroid:
    """La radio Meshtastic, vue par le lien LoRa du noyau."""

    def __init__(self, adresse: str | None = None) -> None:
        self.port = (adresse or "").strip().upper() or None     # adresse BLE de la radio
        self.mtu = MTU_RADIO
        self.noeud: str | None = None
        self.on_perte = None
        self._rappel = None
        self._pret = threading.Event()
        self._numero: int | None = None
        self.stats = {"recus": 0, "emis": 0, "ignores": 0}

    def ouvrir(self, rappel) -> str:
        if not self.port:
            raise OSError("Aucune radio choisie : Réglages › Radio LoRa › Choisir la radio.")
        global RADIO_ACTIVE
        RADIO_ACTIVE = self
        self._rappel = rappel
        ble = _ble()
        message = str(ble.ouvrir(self.port) or "")
        if message:
            raise OSError(f"Radio {self.port} injoignable : {message}")
        # La radio répond à want_config par sa configuration, MyNodeInfo d'abord.
        ble.ecrire(toradio_config(secrets.randbits(31) or 1))
        if not self._pret.wait(25) or self._numero is None:
            ble.fermer()
            raise OSError("La radio n'a pas répondu (est-ce bien une Meshtastic ? code d'appairage par défaut : 123456).")
        self.noeud = f"!{self._numero & 0xFFFFFFFF:08x}"
        return self.noeud

    def recevoir(self, donnees: bytes) -> None:
        """Appelé par le moteur BLE pour chaque FromRadio lu."""
        try:
            m = lire_fromradio(donnees)
        except Exception:  # noqa: BLE001
            self.stats["ignores"] += 1
            return
        if "mon_noeud" in m:
            self._numero = m["mon_noeud"]
            self._pret.set()
        elif "paquet" in m:
            origine, destination, charge = m["paquet"]
            self.stats["recus"] += 1
            if self._rappel is not None and charge:
                self._rappel(f"!{origine & 0xFFFFFFFF:08x}", charge, destination == DIFFUSION)

    def envoyer(self, destination: str | None, paquet: bytes) -> None:
        if self.noeud is None:
            raise OSError("radio fermée")
        cible = DIFFUSION if destination is None else int(destination[1:], 16)
        _ble().ecrire(toradio_paquet(cible, bytes(paquet), accuse=destination is not None))
        self.stats["emis"] += 1

    def perdue(self) -> None:
        if self.on_perte is not None:
            try:
                self.on_perte()
            except Exception:  # noqa: BLE001
                pass

    def fermer(self) -> None:
        global RADIO_ACTIVE
        self.noeud = None
        if RADIO_ACTIVE is self:
            RADIO_ACTIVE = None
        try:
            _ble().fermer()
        except Exception:  # noqa: BLE001
            pass


RADIO_ACTIVE: RadioBleAndroid | None = None


def depuis_radio(donnees) -> None:
    radio = RADIO_ACTIVE
    if radio is not None:
        radio.recevoir(bytes(donnees))


def radio_perdue() -> None:
    radio = RADIO_ACTIVE
    if radio is not None:
        radio.perdue()


def brancher(noyau) -> None:
    noyau._fabrique_radio = RadioBleAndroid
