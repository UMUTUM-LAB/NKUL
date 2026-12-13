"""
nkul_android.bluetooth — Le Bluetooth de NKUL sur Android.

Le lien Bluetooth du noyau (core/network/proximite.py) parle RFCOMM par les
sockets de Python : `AF_BLUETOOTH`, absent d'Android. Ici, la même classe est
conservée — même format de trames (longueur sur 4 octets, puis la trame), même
salut signé, même maillage — mais ses « prises » enveloppent les
`BluetoothSocket` du système, appelés directement depuis Python par Chaquopy.

Compatibilité :
  * entre téléphones : service RFCOMM enregistré sous l'UUID de NKUL ;
  * vers un PC (canal RFCOMM fixe, 5 par défaut) : connexion directe au canal ;
  * depuis un PC : écoute aussi sur le canal fixe, quand le système l'autorise.

Les connexions sont « non sécurisées » au sens Bluetooth (sans appairage
imposé) : la sécurité est celle de NKUL — trames chiffrées et signées de bout
en bout, salut signé, comparaison des six mots.

Auteur : Metsiem Éric Gabriel
"""

from __future__ import annotations

import queue
import threading

from nkul.core.network import proximite

UUID_NKUL = proximite.UUID_NKUL                         # même service que le noyau
NOM_SERVICE = "NKUL"


def _java():
    from java import jclass
    return jclass


def _contexte():
    from com.chaquo.python import Python
    return Python.getPlatform().getApplication()


def adaptateur():
    """L'adaptateur Bluetooth du téléphone, ou None."""
    try:
        jclass = _java()
        Context = jclass("android.content.Context")
        gestionnaire = _contexte().getSystemService(Context.BLUETOOTH_SERVICE)
        return gestionnaire.getAdapter() if gestionnaire is not None else None
    except Exception:  # noqa: BLE001
        return None


def disponible() -> bool:
    a = adaptateur()
    try:
        return a is not None and bool(a.isEnabled())
    except Exception:  # noqa: BLE001
        return False


def _uuid():
    return _java()("java.util.UUID").fromString(UUID_NKUL)


def _octets(tableau, n: int) -> bytes:
    """byte[] Java → bytes (tampon direct si possible, sinon élément par élément)."""
    try:
        return bytes(tableau)[:n]
    except Exception:  # noqa: BLE001
        return bytes((b & 0xFF) for b in tableau[:n])


class PriseAndroid:
    """Une connexion RFCOMM, avec l'interface de socket qu'attend LienBluetooth."""

    def __init__(self, bt_socket=None) -> None:
        self._prise = bt_socket
        self._entree = None
        self._sortie = None
        self._serveurs: list = []
        self._acceptees: queue.Queue = queue.Queue()
        self._ferme = False
        if bt_socket is not None:
            self._ouvrir_flux()

    def _ouvrir_flux(self) -> None:
        self._entree = self._prise.getInputStream()
        self._sortie = self._prise.getOutputStream()

    # ---------------------------------------------------------------- serveur

    def bind(self, adresse) -> None:
        self._canal = int(adresse[1]) if isinstance(adresse, tuple) and len(adresse) > 1 else proximite.CANAL_BLUETOOTH

    def listen(self, _n: int = 4) -> None:
        a = adaptateur()
        if a is None or not a.isEnabled():
            raise OSError("Bluetooth éteint ou absent.")
        # 1. Le service NKUL (entre téléphones)
        try:
            self._serveurs.append(a.listenUsingInsecureRfcommWithServiceRecord(NOM_SERVICE, _uuid()))
        except Exception as e:  # noqa: BLE001
            raise OSError(f"Écoute Bluetooth refusée : {e}") from None
        # 2. Le canal fixe des PC (API cachée d'Android : au mieux)
        try:
            jclass = _java()
            entier = jclass("java.lang.Integer").TYPE
            methode = a.getClass().getMethod("listenUsingInsecureRfcommOn", entier)
            self._serveurs.append(methode.invoke(a, jclass("java.lang.Integer")(self._canal)))
        except Exception:  # noqa: BLE001
            pass
        for serveur in self._serveurs:
            threading.Thread(target=self._accepter, args=(serveur,), daemon=True,
                             name="nkul-bt-android-accepter").start()

    def _accepter(self, serveur) -> None:
        while not self._ferme:
            try:
                bt = serveur.accept()
            except Exception:  # noqa: BLE001
                if not self._ferme:
                    self._acceptees.put(None)
                return
            self._acceptees.put(bt)

    def accept(self):
        bt = self._acceptees.get()
        if bt is None or self._ferme:
            raise OSError("Écoute Bluetooth fermée.")
        mac = str(bt.getRemoteDevice().getAddress()).upper()
        return PriseAndroid(bt), (mac, getattr(self, "_canal", proximite.CANAL_BLUETOOTH))

    # ---------------------------------------------------------------- client

    def settimeout(self, _delai) -> None:
        pass                                    # BluetoothSocket.connect a son propre délai

    def connect(self, cible) -> None:
        mac, canal = cible
        a = adaptateur()
        if a is None or not a.isEnabled():
            raise OSError("Bluetooth éteint ou absent.")
        try:
            a.cancelDiscovery()                 # la recherche ralentit toute connexion
        except Exception:  # noqa: BLE001
            pass
        appareil = a.getRemoteDevice(mac)
        erreurs = []
        # Un téléphone NKUL : par l'UUID du service
        try:
            bt = appareil.createInsecureRfcommSocketToServiceRecord(_uuid())
            bt.connect()
            self._prise = bt
            self._ouvrir_flux()
            return
        except Exception as e:  # noqa: BLE001
            erreurs.append(f"service : {e}")
        # Un PC NKUL : par le canal fixe
        try:
            jclass = _java()
            entier = jclass("java.lang.Integer").TYPE
            methode = appareil.getClass().getMethod("createInsecureRfcommSocket", entier)
            bt = methode.invoke(appareil, jclass("java.lang.Integer")(int(canal)))
            bt.connect()
            self._prise = bt
            self._ouvrir_flux()
            return
        except Exception as e:  # noqa: BLE001
            erreurs.append(f"canal {canal} : {e}")
        raise OSError("Connexion Bluetooth impossible (" + " ; ".join(erreurs)[:300] + ")")

    # --------------------------------------------------------------- échanges

    def recv(self, n: int) -> bytes:
        if self._entree is None:
            raise OSError("Prise Bluetooth fermée.")
        from java import jarray, jbyte
        tampon = jarray(jbyte)(min(int(n), 65536))
        try:
            lus = self._entree.read(tampon)
        except Exception as e:  # noqa: BLE001
            raise OSError(str(e)) from None
        if lus is None or lus < 0:
            return b""
        return _octets(tampon, lus)

    def sendall(self, donnees: bytes) -> None:
        if self._sortie is None:
            raise OSError("Prise Bluetooth fermée.")
        try:
            self._sortie.write(donnees)
            self._sortie.flush()
        except Exception as e:  # noqa: BLE001
            raise OSError(str(e)) from None

    def shutdown(self, _comment=None) -> None:
        self.close()

    def close(self) -> None:
        self._ferme = True
        for objet in [self._prise] + self._serveurs:
            if objet is not None:
                try:
                    objet.close()
                except Exception:  # noqa: BLE001
                    pass
        self._acceptees.put(None)


class LienBluetooth(proximite.LienBluetooth):
    """
    Le lien Bluetooth du noyau, avec les prises d'Android. Il porte le même nom
    de classe que celui du noyau : la console et les écrans le reconnaissent
    ainsi sans autre adaptation.
    """

    def _nouvelle_prise(self):
        return PriseAndroid()

    async def start(self) -> None:
        if not disponible():
            proximite.journal_bt("Bluetooth éteint ou absent sur ce téléphone")
            raise OSError("Bluetooth éteint : allumez-le dans les réglages du téléphone.")
        await super().start()


def appareils(_recherche_s: float = 0.0) -> list[dict]:
    """Appareils appairés au téléphone : ceux que NKUL essaie de joindre."""
    a = adaptateur()
    if a is None:
        return []
    liste = []
    try:
        for appareil in a.getBondedDevices().toArray():
            mac = str(appareil.getAddress()).upper()
            try:
                nom = str(appareil.getName() or mac)
            except Exception:  # noqa: BLE001
                nom = mac
            liste.append({"mac": mac, "nom": nom})
    except Exception:  # noqa: BLE001
        pass
    return liste


def brancher(noyau) -> None:
    noyau._fabrique_bluetooth = LienBluetooth
    noyau._appareils_bluetooth = appareils
