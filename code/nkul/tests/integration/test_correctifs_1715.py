"""
tests/integration/test_correctifs_1715.py — 17.15 : radio LoRa et Wi-Fi sans
routeur, côté interface (réglages, fenêtre Wi-Fi, menus, console) et côté noyau
(routes de proximité, oignon, délai d'authentification).

    pytest tests/integration/test_correctifs_1715.py -v
"""

from __future__ import annotations

import asyncio
import subprocess
import sys
from pathlib import Path
from types import SimpleNamespace

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from nkul.core.kernel import ConfigManager, Kernel  # noqa: E402

PASS = "phrase-secrete-de-test"
_APP = None


def _app():
    from PyQt5.QtWidgets import QApplication
    global _APP
    _APP = QApplication.instance() or QApplication(["test"])
    return _APP


def _config(port, **extra):
    base = {"network": {"dht_port": port, "transport_port": port + 1000,
                        "transport_host": "127.0.0.1", "enable_dht": False,
                        "enable_lan_discovery": False, "enable_ipfs_discovery": False,
                        "keepalive_interval": 3600, "stun_servers": []},
            "ipfs": {"enabled": False}, "security": {"pow_difficulty": 1},
            "relais": {"adresse_cachee": False, "proches": False}}
    base.update(extra)
    return ConfigManager(base)


def _noyau(tmp_path, port):
    kernel = Kernel(_config(port), tmp_path / "n")
    boucle = asyncio.new_event_loop()
    asyncio.set_event_loop(boucle)
    rapport = boucle.run_until_complete(kernel.boot(PASS))
    return kernel, rapport, boucle


def _faux_nmcli(monkeypatch, appels):
    from nkul.core.network import wifi_local as w
    monkeypatch.setattr(w, "_plateforme", lambda: "linux")
    monkeypatch.setattr(w.shutil, "which", lambda _n: "/usr/bin/nmcli")
    monkeypatch.setattr(w, "_executer", lambda cmd, **_: appels.append(cmd) or
                        subprocess.CompletedProcess(cmd, 0, b"", b""))


# ================================================================ interface

def test_reglages_radio_lora(tmp_path, monkeypatch):
    """Réglages › Réseau : la radio s'active, le port est retenu, un port suspect est écarté."""
    app = _app()
    from nkul.core.network import lora
    from nkul.ui.qt.settings import SettingsDialog
    monkeypatch.setattr(lora, "ports_meshtastic", lambda: [])
    kernel, _r, boucle = _noyau(tmp_path, 19700)
    try:
        d = SettingsDialog(kernel)
        d.show(); app.processEvents()
        assert not d.lora.isChecked() and d.lora_annonce.isChecked()
        d.lora.setChecked(True)
        d.lora_port.setEditText("COM5")
        d.lora_annonce.setChecked(False)
        d._appliquer(); app.processEvents()
        assert kernel.config.get("lora.actif") is True
        assert kernel.config.get("lora.port") == "COM5"
        assert kernel.config.get("lora.annonce") is False
        d.lora_port.setEditText("COM5 & calc")
        d._appliquer()
        assert kernel.config.get("lora.port") == ""
        d.lora_port.setCurrentIndex(0)
        d._appliquer()
        assert kernel.config.get("lora.port") == ""           # « Automatique »
        # Les tâches lancées par l'enregistrement (radio absente) s'achèvent sans exception.
        boucle.run_until_complete(asyncio.sleep(0.3))
        assert kernel.lien_lora() is None
        d.close()
    finally:
        boucle.run_until_complete(kernel.shutdown())
        boucle.close()


def test_fenetre_wifi_ouvrir_fermer(tmp_path, monkeypatch):
    app = _app()
    from nkul.ui.qt.dialogs import DialogueWifi
    appels = []
    _faux_nmcli(monkeypatch, appels)
    kernel, _r, boucle = _noyau(tmp_path, 19704)
    try:
        d = DialogueWifi(kernel)
        d.show(); app.processEvents()
        assert "Aucun réseau" in d.identifiants.text() and not d.bouton_fermer.isEnabled()
        d._ouvrir()
        boucle.run_until_complete(asyncio.sleep(0.2)); app.processEvents()
        ssid = kernel.point_acces().ssid
        assert ssid and ssid in d.identifiants.text() and kernel.point_acces().cle in d.identifiants.text()
        assert d.bouton_fermer.isEnabled() and not d.bouton_ouvrir.isEnabled()
        d._rejoindre()                                    # rien de choisi : message, pas d'exception
        assert "Choisissez" in d.etat.text()
        d._fermer()
        boucle.run_until_complete(asyncio.sleep(0.2)); app.processEvents()
        assert not kernel.point_acces().actif and "Aucun réseau" in d.identifiants.text()
        d.close()
    finally:
        boucle.run_until_complete(kernel.shutdown())
        boucle.close()


def test_menus_outils(tmp_path):
    app = _app()
    from PyQt5.QtWidgets import QMenu
    from nkul.ui.qt.main_window import MainWindow
    kernel, rapport, boucle = _noyau(tmp_path, 19708)
    try:
        f = MainWindow(kernel, PASS, rapport)
        f.show(); app.processEvents()
        textes = {a.text() for m in f.menuBar().findChildren(QMenu) for a in m.actions()}
        assert {"Radio LoRa (Meshtastic)…", "Wi-Fi sans routeur…"} <= textes
        # Rapport de démarrage de la radio : notification, jamais d'exception.
        f._on_proximite_rapport({"lora": "échec : Aucune radio Meshtastic détectée"})
        f._on_proximite_rapport({"lora": "radio !1234abcd prête sur COM5"})
        f.close()
    finally:
        boucle.run_until_complete(kernel.shutdown())
        boucle.close()


# ================================================================== console

@pytest.mark.asyncio
async def test_commandes_console(tmp_path, monkeypatch):
    from nkul.core.network.lora import RadioSimulee
    from nkul.ui.console.commands.reseau_cmds import LoRaCommand, WifiCommand
    from nkul.ui.console.registry import CommandError
    RadioSimulee.reinitialiser()
    appels = []
    _faux_nmcli(monkeypatch, appels)
    k = Kernel(_config(19712, lora={"simule": "console", "intervalle_s": 0.0}), tmp_path / "k")
    await k.boot(PASS)
    await k.start_background()
    ctx = SimpleNamespace(kernel=k)
    texte = await LoRaCommand().execute(ctx, [])
    assert k.lien_lora().noeud in texte and "textes courts" in texte
    assert "Salut diffusé" in await LoRaCommand().execute(ctx, ["annoncer"])
    with pytest.raises(CommandError):
        await LoRaCommand().execute(ctx, ["port", "COM5;calc"])
    await LoRaCommand().execute(ctx, ["non"])
    assert k.lien_lora() is None
    texte = await WifiCommand().execute(ctx, ["creer"])
    assert k.point_acces().ssid in texte and k.point_acces().cle in texte
    assert k.point_acces().ssid in await WifiCommand().execute(ctx, [])
    with pytest.raises(CommandError):
        await WifiCommand().execute(ctx, ["rejoindre", "NKUL-ABCD", "cle\"injectee"])
    assert "fermé" in await WifiCommand().execute(ctx, ["fermer"])
    await k.shutdown()
    RadioSimulee.reinitialiser()


# ==================================================================== noyau

@pytest.mark.asyncio
async def test_routes_de_proximite(tmp_path):
    """Une route Bluetooth n'est pas remplacée par la radio ; l'inverse, si."""
    k = Kernel(_config(19716), tmp_path / "k")
    await k.boot(PASS)
    assert not k._route_proche_preferable("bt://AABBCCDDEEFF/5", "lora://!0000beef")
    assert not k._route_proche_preferable("sim://x", "lora://!0000beef")
    assert k._route_proche_preferable("lora://!0000beef", "bt://AABBCCDDEEFF/5")
    assert k._route_proche_preferable("lora://!0000beef", "lora://!0000cafe")
    assert k._route_proche_preferable("maille://ab", "lora://!0000beef")
    await k.shutdown()


def test_radio_exclue_de_l_oignon_et_relais_generalise():
    from nkul.core.anonymity.onion import select_path
    from nkul.core.network.proximite import est_proche
    from nkul.core.network.registry import PeerRegistry
    from nkul.core.protocol import handshake
    assert est_proche("lora://!0000beef") and not est_proche("127.0.0.1:9000")
    assert handshake.HANDSHAKE_TIMEOUT >= 120             # une authentification par radio tient
    registre = PeerRegistry()
    for i in range(4):
        p = registre.add(f"{i:02x}" * 32, endpoint=f"lora://!0000000{i}", source="lora")
        p.authenticated = True
        p.touch()
    with pytest.raises(Exception):
        select_path(registre, "ff" * 32, "ee" * 32, hops=3)
