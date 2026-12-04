"""
tests/integration/test_wifi_local.py — Wi-Fi sans routeur (17.15).

Créer un point d'accès exige une carte Wi-Fi : on vérifie ici tout ce qui ne
dépend pas d'elle — commandes construites, sorties de netsh et de nmcli
analysées, contrôles contre l'injection, cycle ouvrir/fermer avec un faux nmcli.

    pytest tests/integration/test_wifi_local.py -v
"""

from __future__ import annotations

import base64
import subprocess
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from nkul.core.network import wifi_local as w  # noqa: E402

NETSH_FR = """
Nom de l'interface : Wi-Fi
Il existe actuellement 3 réseaux visibles.

SSID 1 : NKUL-7KQ2
    Type de réseau          : Infrastructure
    Authentification        : WPA2 - Personnel
    Chiffrement             : CCMP
    BSSID 1                 : 02:11:22:33:44:55
         Signal             : 86%
         Type de radio      : 802.11n
SSID 2 : Livebox-1234
    Type de réseau          : Infrastructure
    Authentification        : Ouvrir
    Chiffrement             : Aucun
    BSSID 1                 : 0a:11:22:33:44:66
         Signal             : 40%
    BSSID 2                 : 0a:11:22:33:44:67
         Signal             : 55%
SSID 3 :
    Type de réseau          : Infrastructure
"""

NETSH_EN = """
Interface name : Wi-Fi
There are 1 networks currently visible.

SSID 1 : NKUL-AB23
    Network type            : Infrastructure
    Authentication          : WPA2-Personal
    Encryption              : CCMP
    BSSID 1                 : 02:aa:bb:cc:dd:ee
         Signal             : 71%
"""

NMCLI = ("NKUL-7KQ2:82:WPA2\n"
         "Bureau\\:2e étage:60:WPA1 WPA2\n"
         "NKUL-7KQ2:90:WPA2\n"
         ":30:--\n"
         "Café:45:--\n")


def test_reseau_genere_valide():
    for _ in range(50):
        ssid, cle = w.generer_reseau()
        assert ssid.startswith("NKUL-") and len(ssid) == 9
        assert w.ssid_valide(ssid) and w.cle_valide(cle) and len(cle) == 12
        assert not set(cle) & set("0o1li")


@pytest.mark.parametrize("ssid", ['NKUL"; rm -rf /', "NKUL-$(calc)", "NKUL-`x`", "a" * 33, "",
                                  " NKUL", "NKUL\n-x", "NKUL-<b>", "NKUL&x", "NKUL|x", "NKUL%PATH%"])
def test_noms_dangereux_refuses(ssid):
    assert not w.ssid_valide(ssid)
    with pytest.raises(w.ErreurWifi):
        w.controler(ssid, "abcdefgh23")


@pytest.mark.parametrize("cle", ["court", "a" * 64, "abc def gh", 'abcd"efgh', "abcd'efgh",
                                 "abcd<efgh", "abcd&efgh", "abcd%efgh", "abcd^efgh", "abcd$efgh",
                                 "abcd`efgh", "abcd\\efgh", "abcdéfghij", "abcd\nefgh"])
def test_cles_dangereuses_refusees(cle):
    assert not w.cle_valide(cle)
    with pytest.raises(w.ErreurWifi):
        w.commandes_rejoindre("NKUL-ABCD", cle, "linux")


def test_netsh_francais_et_anglais():
    fr = w.analyser_netsh_reseaux(NETSH_FR)
    assert [(r["ssid"], r["signal"], r["securise"]) for r in fr] == [
        ("NKUL-7KQ2", 86, True), ("Livebox-1234", 55, False)]
    en = w.analyser_netsh_reseaux(NETSH_EN)
    assert en == [{"ssid": "NKUL-AB23", "signal": 71, "securise": True}]


def test_nmcli_echappements_et_doublons():
    reseaux = {r["ssid"]: r for r in w.analyser_nmcli_reseaux(NMCLI)}
    assert set(reseaux) == {"NKUL-7KQ2", "Bureau:2e étage", "Café"}
    assert reseaux["NKUL-7KQ2"]["signal"] == 90                  # le meilleur signal
    assert reseaux["Café"]["securise"] is False


def test_reseaux_visibles_filtre_nkul(monkeypatch):
    monkeypatch.setattr(w, "_plateforme", lambda: "linux")
    monkeypatch.setattr(w.shutil, "which", lambda _n: "/usr/bin/nmcli")
    monkeypatch.setattr(w, "_executer", lambda cmd, **_: subprocess.CompletedProcess(
        cmd, 0, NMCLI.encode(), b""))
    assert [r["ssid"] for r in w.reseaux_visibles()] == ["NKUL-7KQ2"]
    assert w.reseaux_visibles(tous=True)[0]["ssid"] == "NKUL-7KQ2"     # NKUL d'abord

    def _panne(*_a, **_k):
        raise subprocess.TimeoutExpired("nmcli", 20)
    monkeypatch.setattr(w, "_executer", _panne)
    assert w.reseaux_visibles() == []                               # jamais d'exception


def test_profil_windows_echappe():
    profil = w.profil_windows("NKUL-AB.C_D", "abcdefgh23")
    assert "<name>NKUL-AB.C_D</name>" in profil and "<keyMaterial>abcdefgh23</keyMaterial>" in profil
    assert "WPA2PSK" in profil and "<protected>false</protected>" in profil
    import xml.dom.minidom
    xml.dom.minidom.parseString(profil)                             # XML bien formé


def test_commandes_rejoindre_sans_interpreteur():
    win = w.commandes_rejoindre("NKUL-ABCD", "abcdefgh23", "windows")
    assert win[0][:4] == ["netsh", "wlan", "add", "profile"]
    assert "filename=nkul-profil.xml" in win[0]                     # chemin relatif : pas d'espace
    assert win[1] == ["netsh", "wlan", "connect", "name=NKUL-ABCD", "ssid=NKUL-ABCD"]
    assert all("abcdefgh23" not in arg for cmd in win for arg in cmd)   # la clé reste dans le profil
    assert w.commandes_rejoindre("NKUL-ABCD", "abcdefgh23", "linux") == [
        ["nmcli", "device", "wifi", "connect", "NKUL-ABCD", "password", "abcdefgh23"]]
    with pytest.raises(w.ErreurWifi):
        w.commandes_rejoindre("NKUL-ABCD", "abcdefgh23", "autre")


def test_script_windows_ne_contient_aucune_valeur():
    commande = w.commande_windows()
    assert commande[0] == "powershell" and "-EncodedCommand" in commande
    script = base64.b64decode(commande[-1]).decode("utf-16-le")
    assert script == w.SCRIPT_WINDOWS
    assert "$env:NKUL_WIFI_SSID" in script and "$env:NKUL_WIFI_CLE" in script
    assert "IsAutonomousGroupOwnerEnabled" in script and "LegacySettings" in script
    # 17.17 : l'écoute des demandes Wi-Fi Direct est facultative, après l'ouverture.
    assert script.index('Dire "PRET"') < script.index("Register-ObjectEvent")
    assert "PRET" in script


def test_point_acces_linux(monkeypatch):
    appels = []

    def _faux(cmd, **_):
        appels.append(cmd)
        return subprocess.CompletedProcess(cmd, 0, b"", b"")
    monkeypatch.setattr(w, "_plateforme", lambda: "linux")
    monkeypatch.setattr(w.shutil, "which", lambda _n: "/usr/bin/nmcli")
    monkeypatch.setattr(w, "_executer", _faux)
    pa = w.PointAcces()
    assert not pa.actif and pa.etat()["actif"] is False
    e = pa.creer()
    assert e["actif"] and e["ssid"].startswith("NKUL-") and w.cle_valide(e["cle"])
    assert appels[-1][:4] == ["nmcli", "device", "wifi", "hotspot"]
    assert e["ssid"] in appels[-1] and e["cle"] in appels[-1]
    assert pa.creer()["ssid"] == e["ssid"]                          # un seul réseau à la fois
    assert len(appels) == 1
    assert pa.arreter() and not pa.actif
    assert appels[-1] == ["nmcli", "connection", "down", w.CONNEXION_LINUX]
    assert not pa.arreter()

    monkeypatch.setattr(w, "_executer", lambda cmd, **_: subprocess.CompletedProcess(
        cmd, 10, b"", b"Error: no Wi-Fi device found"))
    with pytest.raises(w.ErreurWifi, match="no Wi-Fi device"):
        w.PointAcces().creer()
    monkeypatch.setattr(w.shutil, "which", lambda _n: None)
    with pytest.raises(w.ErreurWifi, match="nmcli"):
        w.PointAcces().creer()
    monkeypatch.setattr(w, "_plateforme", lambda: "autre")
    with pytest.raises(w.ErreurWifi, match="téléphone"):
        w.PointAcces().creer()


@pytest.mark.asyncio
async def test_noyau_ferme_le_reseau_en_s_arretant(tmp_path, monkeypatch):
    from nkul.core.kernel import ConfigManager, Kernel
    appels = []
    monkeypatch.setattr(w, "_plateforme", lambda: "linux")
    monkeypatch.setattr(w.shutil, "which", lambda _n: "/usr/bin/nmcli")
    monkeypatch.setattr(w, "_executer", lambda cmd, **_: appels.append(cmd) or
                        subprocess.CompletedProcess(cmd, 0, b"", b""))
    k = Kernel(ConfigManager({
        "network": {"dht_port": 19960, "transport_port": 20960, "transport_host": "127.0.0.1",
                    "enable_dht": False, "enable_lan_discovery": False,
                    "enable_ipfs_discovery": False, "keepalive_interval": 3600, "stun_servers": []},
        "ipfs": {"enabled": False}, "security": {"pow_difficulty": 1},
        "relais": {"adresse_cachee": False, "proches": False}}), tmp_path / "k")
    await k.boot("phrase-secrete-de-test")
    e = await k.creer_wifi()
    assert k.point_acces().actif and e["ssid"]
    texte = await k.rejoindre_wifi("NKUL-ABCD", "abcdefgh23")
    assert "NKUL-ABCD" in texte
    with pytest.raises(w.ErreurWifi):
        await k.rejoindre_wifi("NKUL-ABCD", 'x"; calc; "')
    await k.shutdown()
    assert not k.point_acces().actif
    assert appels[-1] == ["nmcli", "connection", "down", w.CONNEXION_LINUX]
