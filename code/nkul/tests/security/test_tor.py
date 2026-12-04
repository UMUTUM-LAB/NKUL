"""
tests/security/test_tor.py — Module Tor : diagnostic et dégradation.

Le module ne peut pas être éprouvé de bout en bout sans démon Tor, ce qui n'est
pas garanti en intégration continue. Ces tests portent donc sur ce qui compte le
plus à l'usage : lorsque Tor ne peut pas s'activer, l'utilisateur doit
l'apprendre et savoir quoi faire.

C'est précisément ce qui manquait : cocher Tor n'agissait sur rien, et l'échec
d'activation n'était affiché nulle part.

    pytest tests/security/test_tor.py -v
"""

from __future__ import annotations

import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from nkul.core.kernel import ConfigManager, Kernel
from nkul.core.tor.gateway import TorConfig, TorGateway, conseil_installation

PASS = "phrase-secrete-de-test"


class _NoyauFactice:
    """Noyau minimal : le diagnostic ne touche ni au transport ni au DHT."""

    transport = None
    dht = None


@pytest.mark.asyncio
async def test_diagnostic_enumere_chaque_condition():
    """
    Le diagnostic couvre les conditions restantes, chacune actionnable.

    Elles se sont réduites depuis que SOCKS5 et le protocole de contrôle sont
    implémentés dans le projet : il ne reste que l'installation du démon et son
    écoute, plus le port de contrôle en mode service caché.
    """
    passerelle = TorGateway({"enabled": True, "mode": "socks5"}, _NoyauFactice())
    points = await passerelle.diagnose()

    assert len(points) >= 2
    assert all({"nom", "ok"} <= set(p) for p in points)
    # Chaque point en échec doit dire quoi faire, sans exception.
    for point in points:
        if not point["ok"]:
            assert point.get("remede"), f"aucun remède pour « {point['nom']} »"
            assert len(point["remede"]) > 15, \
                f"remède trop vague pour « {point['nom']} »"


@pytest.mark.asyncio
async def test_diagnostic_couvre_le_mode_service_cache():
    """Le mode service caché exige un port de contrôle, l'autre non."""
    socks = await TorGateway({"mode": "socks5"}, _NoyauFactice()).diagnose()
    cache = await TorGateway({"mode": "hidden_service"}, _NoyauFactice()).diagnose()
    assert len(cache) >= len(socks)


@pytest.mark.asyncio
async def test_activation_impossible_rend_des_erreurs_exploitables():
    """
    Une activation qui échoue doit produire des messages actionnables.

    Auparavant, `activate()` retournait un rapport que personne n'affichait.
    """
    passerelle = TorGateway({"enabled": True, "mode": "socks5",
                             "socks_port": 9999}, _NoyauFactice())
    rapport = await passerelle.activate()

    assert not rapport["actif"]
    assert rapport["erreurs"], "l'échec doit être motivé"
    assert "diagnostic" in rapport
    # Chaque message doit porter le motif et le geste qui le corrige, séparés
    # par un tiret : « ce qui manque — ce qu'il faut faire ».
    for erreur in rapport["erreurs"]:
        assert "—" in erreur, f"message sans marche à suivre : {erreur}"
        _, _, remede = erreur.partition("—")
        assert len(remede.strip()) > 15, f"marche à suivre trop vague : {erreur}"


def test_conseil_adapte_au_systeme():
    conseil = conseil_installation()
    assert conseil and len(conseil) > 20
    # Le navigateur Tor doit être mentionné : il s'installe sans droits
    # d'administrateur, ce qui en fait la voie la plus accessible.
    assert "navigateur Tor" in conseil or "torproject" in conseil


def test_plus_aucune_dependance_a_installer():
    """
    Non-régression : Tor ne doit plus exiger le moindre paquet Python.

    C'était la cause la plus fréquente d'échec d'activation.
    """
    from nkul.core.tor.gateway import HAS_SOCKS, HAS_STEM
    assert HAS_SOCKS and HAS_STEM, \
        "SOCKS5 et le contrôle sont désormais implémentés dans le projet"


def test_configuration_tor_validee():
    assert TorConfig({"mode": "socks5"}).validate() is not None
    assert any("mode" in e for e in TorConfig({"mode": "n-importe-quoi"}).validate())
    assert any("port" in e for e in TorConfig({"socks_port": 0}).validate())


@pytest.mark.asyncio
async def test_echec_tor_signale_dans_le_rapport_de_demarrage(tmp_path):
    """
    Tor demandé mais indisponible doit apparaître dans les avertissements.

    C'est le défaut d'origine : l'utilisateur cochait Tor, redémarrait, et rien
    ne lui indiquait que l'activation avait échoué.
    """
    config = ConfigManager({
        "network": {"dht_port": 18700, "transport_port": 19700,
                    "transport_host": "127.0.0.1", "enable_dht": False,
                    "enable_lan_discovery": False, "enable_ipfs_discovery": False,
                    "keepalive_interval": 3600, "stun_servers": []},
        "ipfs": {"enabled": False},
        "security": {"pow_difficulty": 1},
        # Port volontairement faux : aucun démon ne peut répondre.
        "tor": {"enabled": True, "mode": "socks5", "socks_port": 9999},
    })
    kernel = Kernel(config, tmp_path / "noeud")
    rapport = await kernel.boot(PASS)

    assert any("Tor" in avertissement for avertissement in rapport["warnings"]), \
        f"l'échec de Tor n'est pas signalé : {rapport['warnings']}"
    assert kernel.tor is None, "le noyau ne doit pas prétendre disposer de Tor"
    assert not kernel.status()["tor"]["actif"]
    assert kernel.status()["tor_demande"], \
        "l'interface doit pouvoir distinguer « demandé » de « non demandé »"

    await kernel.shutdown()


@pytest.mark.asyncio
async def test_le_noeud_fonctionne_sans_tor(tmp_path):
    """L'indisponibilité de Tor ne doit jamais empêcher le nœud de servir."""
    config = ConfigManager({
        "network": {"dht_port": 18704, "transport_port": 19704,
                    "transport_host": "127.0.0.1", "enable_dht": False,
                    "enable_lan_discovery": False, "enable_ipfs_discovery": False,
                    "keepalive_interval": 3600, "stun_servers": []},
        "ipfs": {"enabled": False},
        "security": {"pow_difficulty": 1},
        "tor": {"enabled": True, "socks_port": 9999},
    })
    kernel = Kernel(config, tmp_path / "noeud")
    await kernel.boot(PASS)

    assert kernel.running
    assert kernel.transport is not None and kernel.transport.running
    await kernel.shutdown()


@pytest.mark.asyncio
async def test_configuration_relue_au_redemarrage(tmp_path):
    """
    Non-régression : les réglages étaient écrits mais jamais relus.

    Le fichier du répertoire de données n'était chargé que si l'utilisateur
    passait « --config ». Tout réglage fait depuis l'interface — nom du nœud,
    activation de Tor — disparaissait donc au redémarrage.
    """
    dossier = tmp_path / "noeud"
    config = ConfigManager({
        "network": {"dht_port": 18708, "transport_port": 19708,
                    "transport_host": "127.0.0.1", "enable_dht": False,
                    "enable_lan_discovery": False, "enable_ipfs_discovery": False,
                    "keepalive_interval": 3600, "stun_servers": []},
        "ipfs": {"enabled": False}, "security": {"pow_difficulty": 1},
    })
    kernel = Kernel(config, dossier)
    await kernel.boot(PASS)

    assert (dossier / "config.json").exists(), \
        "le fichier de configuration doit être écrit dès le premier démarrage"

    kernel.config.set("node.alias", "alice")
    kernel.config.set("tor.enabled", True)
    assert kernel.config.save()
    await kernel.shutdown()

    relu = ConfigManager.load(dossier / "config.json")
    assert relu.get("node.alias") == "alice"
    assert relu.get("tor.enabled") is True
