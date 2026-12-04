"""
tests/integration/test_wifi_17_17.py — « Windows n'a pas pu ouvrir le réseau Wi-Fi
Direct », alors que le Wi-Fi est allumé (27/11). « Il faut que NKUL puisse
régler cela seul : il fera face à plusieurs versions de carte réseau. »

Windows n'est pas disponible ici : netsh et PowerShell sont simulés à partir de
sorties réelles (Intel AX201 en anglais, Realtek en français). On vérifie :

  * le diagnostic de la carte (pilote, réseau hébergé, radio coupée) ;
  * l'enchaînement des méthodes jusqu'à la première qui marche ;
  * que la méthode gagnante est retenue et essayée d'abord ensuite ;
  * un message final qui dit quoi faire, et le journal nkul-wifi.log ;
  * une fermeture propre (le Point d'accès mobile ne reste pas allumé).

    pytest tests/integration/test_wifi_17_17.py -v
"""

from __future__ import annotations

import base64
import io
import os
import subprocess
import sys
import threading
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from nkul.core import erreurs  # noqa: E402
from nkul.core.network import wifi_local as w  # noqa: E402

PILOTES_INTEL = """
Interface name: Wi-Fi

    Driver                    : Intel(R) Wi-Fi 6 AX201 160MHz
    Vendor                    : Intel Corporation
    Provider                  : Intel
    Date                      : 9/22/2021
    Version                   : 22.80.1.1
    Type                      : Native Wi-Fi Driver
    Radio types supported     : 802.11b 802.11g 802.11n 802.11a 802.11ac 802.11ax
    FIPS 140-2 mode supported : Yes
    Hosted network supported  : No
    Authentication and cipher supported in infrastructure mode:
                                Open            None
    Wireless Display Supported: Yes (Graphics Driver: Yes, Wi-Fi Driver: Yes)
"""

PILOTES_REALTEK_FR = """
Nom de l'interface : Wi-Fi

    Pilote                    : Realtek RTL8188EU Wireless LAN 802.11n USB 2.0
    Fournisseur               : Realtek Semiconductor Corp.
    Version                   : 1030.38.712.2019
    Types de radios pris en charge : 802.11b 802.11g 802.11n
    Réseau hébergé pris en charge  : Oui
"""

INTERFACES = """
There is 1 interface on the system:

    Name                   : Wi-Fi
    Description            : Intel(R) Wi-Fi 6 AX201 160MHz
    State                  : disconnected
    Radio status           : Hardware On
                             Software On
"""

INTERFACES_COUPEE = INTERFACES.replace("Software On", "Software Off")


def _fausse_netsh(pilotes, interfaces, appels, refus_heberge=False):
    def executer(commande, **_):
        appels.append(commande)
        if commande[:4] == ["netsh", "wlan", "show", "drivers"]:
            sortie = pilotes
        elif commande[:4] == ["netsh", "wlan", "show", "interfaces"]:
            sortie = interfaces
        elif commande[:3] == ["netsh", "wlan", "start"] and refus_heberge:
            return subprocess.CompletedProcess(commande, 1, b"The hosted network couldn't be started.\r\n"
                                               b"The group or resource is not in the correct state.", b"")
        else:
            sortie = ""
        return subprocess.CompletedProcess(commande, 0, sortie.encode("utf-8"), b"")
    return executer


class _FauxPowerShell:
    """Un PowerShell qui répond selon le script qu'on lui donne."""

    reponses: dict = {}
    lances: list = []

    def __init__(self, commande, env=None, **_):
        script = base64.b64decode(commande[-1]).decode("utf-16-le")
        self.methode = next(m for m, s in w.SCRIPTS_WINDOWS.items() if s == script)
        _FauxPowerShell.lances.append((self.methode, env))
        self.env = env
        self.code = None
        r, ecrit = os.pipe()
        os.write(ecrit, (self.reponses[self.methode] + "\n").encode())
        self._ecrit = ecrit
        self.stdout = io.BufferedReader(io.FileIO(r, "rb"))
        if not self.reponses[self.methode].startswith("PRET"):
            os.close(ecrit)
            self.code = 1

    def poll(self):
        return self.code

    def wait(self, delai=None):
        # Le script vérifie le fichier d'arrêt : on le simule.
        if self.code is None and os.path.exists(self.env.get("NKUL_WIFI_STOP", "")):
            self.fermer(0)
        return self.code

    def fermer(self, code):
        if self.code is None:
            self.code = code
            os.close(self._ecrit)

    def kill(self):
        self.fermer(-9)

    terminate = kill


@pytest.fixture
def windows(monkeypatch, tmp_path):
    monkeypatch.setattr(w, "_plateforme", lambda: "windows")
    monkeypatch.setattr(w.subprocess, "Popen", _FauxPowerShell)
    monkeypatch.setattr(erreurs, "_dossier", tmp_path)
    _FauxPowerShell.lances = []
    appels: list = []
    yield appels, tmp_path


def test_diagnostic_des_cartes():
    intel = w.analyser_netsh_pilotes(PILOTES_INTEL)
    assert intel["cartes"] == 1 and intel["heberge"] is False
    assert intel["pilote"].startswith("Intel(R) Wi-Fi 6") and "802.11ax" in intel["types_radio"]
    realtek = w.analyser_netsh_pilotes(PILOTES_REALTEK_FR)
    assert realtek["heberge"] is True and realtek["fabricant"].startswith("Realtek")
    assert not w.analyser_netsh_interfaces(INTERFACES)["radio_coupee"]
    assert w.analyser_netsh_interfaces(INTERFACES_COUPEE)["radio_coupee"]
    # Réseau hébergé : essayé seulement si la carte ne dit pas « non ».
    assert w.ordre_methodes({"pilotes": intel}) == ["wifi_direct", "point_acces_mobile"]
    assert w.ordre_methodes({"pilotes": realtek}, "reseau_heberge")[0] == "reseau_heberge"


def test_wifi_direct_refuse_le_point_d_acces_mobile_prend_le_relais(windows, monkeypatch):
    appels, dossier = windows
    monkeypatch.setattr(w, "_executer", _fausse_netsh(PILOTES_INTEL, INTERFACES, appels))
    _FauxPowerShell.reponses = {"wifi_direct": "ERREUR statut=Aborted erreur=RadioNotAvailable",
                                "point_acces_mobile": "PRET profil=Ethernet"}
    point = w.PointAcces()
    etat = point.creer("NKUL-TEST", "abcdefgh2345")
    assert etat["actif"] and etat["methode"] == "point_acces_mobile"
    assert [m for m, _env in _FauxPowerShell.lances] == ["wifi_direct", "point_acces_mobile"]
    assert "radio" in dict(etat["tentatives"])["wifi_direct"]
    # Le nom et la clé passent par l'environnement, jamais par le script.
    env = _FauxPowerShell.lances[-1][1]
    assert env["NKUL_WIFI_SSID"] == "NKUL-TEST" and env["NKUL_WIFI_CLE"] == "abcdefgh2345"
    journal = (dossier / "nkul-wifi.log").read_text(encoding="utf-8")
    assert "Intel(R) Wi-Fi 6 AX201" in journal and "[wifi_direct] échec" in journal \
        and "[point_acces_mobile] réseau ouvert" in journal
    # Fermeture : le script est prié de refermer (fichier d'arrêt), pas tué net.
    processus = point._processus
    assert point.arreter() and processus.code == 0 and not point.actif


def test_reseau_heberge_en_dernier_recours(windows, monkeypatch):
    appels, _ = windows
    monkeypatch.setattr(w, "_executer", _fausse_netsh(PILOTES_REALTEK_FR, INTERFACES, appels))
    _FauxPowerShell.reponses = {"wifi_direct": "ERREUR Unable to find type [Windows.Devices.WiFiDirect]",
                                "point_acces_mobile": "ERREUR aucun-profil"}
    point = w.PointAcces()
    assert point.creer("NKUL-TEST", "abcdefgh2345")["methode"] == "reseau_heberge"
    assert ["netsh", "wlan", "start", "hostednetwork"] in appels
    assert point.arreter()
    assert appels[-1] == ["netsh", "wlan", "stop", "hostednetwork"]


def test_methode_retenue_essayee_d_abord(windows, monkeypatch):
    appels, _ = windows
    monkeypatch.setattr(w, "_executer", _fausse_netsh(PILOTES_INTEL, INTERFACES, appels))
    _FauxPowerShell.reponses = {"wifi_direct": "PRET", "point_acces_mobile": "PRET profil=Wi-Fi"}
    point = w.PointAcces(preferee="point_acces_mobile")
    assert point.creer("NKUL-TEST", "abcdefgh2345")["methode"] == "point_acces_mobile"
    assert [m for m, _e in _FauxPowerShell.lances] == ["point_acces_mobile"]
    point.arreter()


def test_aucune_methode_message_utile(windows, monkeypatch):
    appels, dossier = windows
    monkeypatch.setattr(w, "_executer", _fausse_netsh(PILOTES_REALTEK_FR, INTERFACES, appels,
                                                      refus_heberge=True))
    _FauxPowerShell.reponses = {"wifi_direct": "ERREUR statut=Aborted erreur=ResourceInUse",
                                "point_acces_mobile": "ERREUR aucun-profil"}
    with pytest.raises(w.ErreurWifi) as erreur:
        w.PointAcces().creer("NKUL-TEST", "abcdefgh2345")
    texte = str(erreur.value)
    for attendu in ("Wi-Fi Direct", "Point d'accès mobile", "Réseau hébergé", "Rejoindre",
                    "téléphone", "nkul-wifi.log", "déjà occupée", "relié à un réseau"):
        assert attendu in texte, attendu
    assert "aucune méthode" in (dossier / "nkul-wifi.log").read_text(encoding="utf-8")


def test_radio_coupee_et_carte_absente(windows, monkeypatch):
    appels, _ = windows
    monkeypatch.setattr(w, "_executer", _fausse_netsh(PILOTES_INTEL, INTERFACES_COUPEE, appels))
    with pytest.raises(w.ErreurWifi, match="radio Wi-Fi est coupée"):
        w.PointAcces().creer("NKUL-TEST", "abcdefgh2345")
    monkeypatch.setattr(w, "_executer", _fausse_netsh("", "There is 0 interface on the system:", appels))
    with pytest.raises(w.ErreurWifi, match="Aucune carte Wi-Fi"):
        w.PointAcces().creer("NKUL-TEST", "abcdefgh2345")
    assert not _FauxPowerShell.lances                  # rien n'est tenté pour rien


def test_scripts_sans_valeur_ecoute_apres_ouverture():
    for script in w.SCRIPTS_WINDOWS.values():
        assert "$env:NKUL_WIFI_SSID" in script and "$env:NKUL_WIFI_CLE" in script
        assert "NKUL_WIFI_STOP" in script
    # 17.15 : l'écoute WinRT, posée avant l'ouverture, faisait tout échouer ;
    # elle vient désormais APRÈS « PRET », dans son propre try.
    wd = w.SCRIPT_WINDOWS
    assert wd.index('Dire "PRET"') < wd.index("Register-ObjectEvent") and "AVERT ecoute" in wd
    assert "StopTetheringAsync" in w.SCRIPT_POINT_ACCES_MOBILE


@pytest.mark.asyncio
async def test_noyau_retient_la_methode(tmp_path, monkeypatch):
    from nkul.core.kernel import ConfigManager, Kernel
    monkeypatch.setattr(w, "_plateforme", lambda: "windows")
    monkeypatch.setattr(w.subprocess, "Popen", _FauxPowerShell)
    monkeypatch.setattr(w, "_executer", _fausse_netsh(PILOTES_INTEL, INTERFACES, []))
    _FauxPowerShell.lances = []
    _FauxPowerShell.reponses = {"wifi_direct": "ERREUR statut=Aborted erreur=RadioNotAvailable",
                                "point_acces_mobile": "PRET profil=Ethernet"}
    k = Kernel(ConfigManager({}), tmp_path)
    k.noter_acces = lambda *a, **kw: None
    k.discovery = None
    etat = await k.creer_wifi("NKUL-TEST", "abcdefgh2345")
    assert etat["methode"] == "point_acces_mobile" and k.config.get("wifi.methode") == "point_acces_mobile"
    assert k.point_acces().preferee == "point_acces_mobile"
    await k.fermer_wifi()
