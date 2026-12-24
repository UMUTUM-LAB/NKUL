"""
tests/integration/test_relais_maison.py — Relais à la maison (17.18).

    pytest tests/integration/test_relais_maison.py -v

Le cas réel : un téléphone a rencontré le PC de la maison sur le Wi-Fi
(adresse 192.168…). En données mobiles, cette adresse ne mène plus nulle part.
Le PC, joignable depuis Internet, a annoncé son adresse Internet dans ses
sondes signées : le téléphone s'en sert pour le rejoindre et s'y inscrire.

Sur une seule machine, « Internet » est simulé par le nom « localhost » (le
relais l'annonce comme nom public) et « l'adresse locale devenue inutile » par
un port où rien n'écoute.
"""

from __future__ import annotations

import asyncio
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
sys.path.insert(0, str(Path(__file__).resolve().parent))

from nkul.core.kernel import ConfigManager, Kernel  # noqa: E402
from nkul.core.network import relais as module_relais  # noqa: E402

PASS = "phrase-secrete-de-test"
MORTE = "127.0.0.1:9"          # « adresse du Wi-Fi de la maison », vue depuis le réseau mobile


def _config(port: int, **extra) -> ConfigManager:
    base = {
        "network": {"dht_port": port, "transport_port": port + 1000,
                    "transport_host": "127.0.0.1", "enable_dht": False,
                    "enable_lan_discovery": False, "enable_ipfs_discovery": False,
                    "keepalive_interval": 3600, "stun_servers": [],
                    "ouverture_auto_port": False},
        "ipfs": {"enabled": False}, "security": {"pow_difficulty": 2},
        "relais": {"adresse_cachee": False, "proches": True, "pour_reseau_local": True},
    }
    for section, valeurs in extra.items():
        base.setdefault(section, {}).update(valeurs)
    return ConfigManager(base)


@pytest.fixture
def internet_simule(monkeypatch):
    """« localhost » passe pour une adresse publique, le temps du test."""
    origine = module_relais.adresse_privee
    monkeypatch.setattr(module_relais, "adresse_privee",
                        lambda e: False if e.startswith("localhost") else origine(e))


async def _authentifier(x, y, nom_y):
    p = x.registry.add(y.identity.peer_id, endpoint=f"127.0.0.1:{y.transport.port}", source="manuel")
    x.registry.set_alias(y.identity.peer_id, nom_y)
    x._persist_peer(p)
    await x.connect(nom_y)
    for _ in range(60):
        await asyncio.sleep(0.1)
        if x.registry.resolve(nom_y).authenticated:
            return True
    return False


async def _maison_et_telephone(tmp_path, port):
    pc = Kernel(_config(port), tmp_path / "pc")
    tel = Kernel(_config(port + 2), tmp_path / "tel")
    for k in (pc, tel):
        await k.boot(PASS)
        await k.start_background()
    assert await _authentifier(tel, pc, "maison")
    assert await _authentifier(pc, tel, "telephone")
    return pc, tel


async def _attendre(condition, essais=60):
    for _ in range(essais):
        if condition():
            return True
        await asyncio.sleep(0.1)
    return condition()


@pytest.mark.asyncio
async def test_adresse_internet_apprise_par_les_sondes(tmp_path, internet_simule):
    pc, tel = await _maison_et_telephone(tmp_path, 19800)
    etat = await pc.relais_maison(actif=True, nom_public=f"localhost:{pc.transport.port}")
    assert etat["verdict"] == "pret", etat
    assert etat["carte"] == f"{pc.identity.peer_id}@localhost:{pc.transport.port}"

    await pc.probe_peers()
    fiche = tel.registry.get(pc.identity.peer_id)
    assert await _attendre(lambda: fiche.adresse_internet == f"localhost:{pc.transport.port}")
    # Gardée en base : elle survit au redémarrage du téléphone.
    ligne = tel.peers_repo.find(pc.identity.peer_id)
    assert ligne["adresse_internet"] == f"localhost:{pc.transport.port}"
    for k in (pc, tel):
        await k.shutdown()


@pytest.mark.asyncio
async def test_hors_de_la_maison_le_telephone_rejoint_son_relais(tmp_path, internet_simule):
    pc, tel = await _maison_et_telephone(tmp_path, 19810)
    await pc.relais_maison(actif=True, nom_public=f"localhost:{pc.transport.port}")
    await pc.probe_peers()
    fiche = tel.registry.get(pc.identity.peer_id)
    assert await _attendre(lambda: bool(fiche.adresse_internet))

    # Le téléphone quitte le Wi-Fi : l'adresse locale du PC ne répond plus.
    fiche.endpoint = MORTE
    tel.config.set("relais.adresse_cachee", True)
    etat = await tel.activer_relais()
    assert etat["cachee"], etat
    # Son adresse cachée désigne le relais par son adresse INTERNET.
    assert tel.client_relais.adresse.startswith(
        f"relais:{pc.identity.peer_id}@localhost:{pc.transport.port}/"), tel.client_relais.adresse

    # Et le PC lui écrit par ce relais (lui-même) : remise par la connexion ouverte.
    recus = []
    tel.bus.subscribe("message.received", lambda peer, message, **_: recus.append(message))
    pc.registry.get(tel.identity.peer_id).endpoint = tel.client_relais.adresse
    await pc.send_text("telephone", "Tu me lis depuis le réseau mobile ?")
    assert await _attendre(lambda: bool(recus)), "message remis par le relais de la maison"
    for k in (pc, tel):
        await k.shutdown()


@pytest.mark.asyncio
async def test_message_direct_repli_sur_l_adresse_internet(tmp_path, internet_simule):
    pc, tel = await _maison_et_telephone(tmp_path, 19820)
    await pc.relais_maison(actif=True, nom_public=f"localhost:{pc.transport.port}")
    await pc.probe_peers()
    fiche = tel.registry.get(pc.identity.peer_id)
    assert await _attendre(lambda: bool(fiche.adresse_internet))
    # Plus de connexion ouverte, et l'adresse locale est morte.
    fiche.endpoint = MORTE

    recus = []
    pc.bus.subscribe("message.received", lambda peer, message, **_: recus.append(message))
    await tel.send_text("maison", "Message envoyé hors de la maison")
    assert await _attendre(lambda: bool(recus), 80), "repli sur l'adresse Internet"
    for k in (pc, tel):
        await k.shutdown()


@pytest.mark.asyncio
async def test_tester_relais_et_carte(tmp_path, internet_simule):
    pc, tel = await _maison_et_telephone(tmp_path, 19830)
    etat = await pc.relais_maison(actif=True, nom_public=f"localhost:{pc.transport.port}")
    entree = tel.ajouter_relais("nkul-relais:" + etat["carte"])
    assert tel.config.get("relais.serveurs")[0] == entree

    rapport = await tel.tester_relais()
    assert rapport["ok"], rapport
    assert tel.client_relais.inscrit

    mauvais = await tel.tester_relais(f"{pc.identity.peer_id}@127.0.0.1:9")
    assert not mauvais["ok"] and mauvais["etape"] == "connexion"

    with pytest.raises(ValueError):
        tel.ajouter_relais("n'importe quoi")
    for k in (pc, tel):
        await k.shutdown()


@pytest.mark.asyncio
async def test_inconnu_refuse_par_le_relais_maison(tmp_path, internet_simule):
    pc = Kernel(_config(19840), tmp_path / "pc")
    inconnu = Kernel(_config(19842), tmp_path / "x")
    for k in (pc, inconnu):
        await k.boot(PASS)
        await k.start_background()
    etat = await pc.relais_maison(actif=True, nom_public=f"localhost:{pc.transport.port}")
    rapport = await inconnu.tester_relais(etat["carte"])
    assert not rapport["ok"] and rapport["etape"] == "inscription"
    for k in (pc, inconnu):
        await k.shutdown()


@pytest.mark.asyncio
async def test_verdicts_sans_adresse_publique(tmp_path):
    pc = Kernel(_config(19850), tmp_path / "pc")
    await pc.boot(PASS)
    await pc.start_background()
    pc.etat_box = {"etat": "cgnat", "adresse_externe": "100.64.3.2"}
    etat = await pc.relais_maison(actif=True)
    assert etat["verdict"] == "cgnat" and "CGNAT" in etat["explication"]
    assert etat["carte"] is None
    assert pc.config.get("relais.adresse_cachee") is False   # un relais se joint en direct
    pc.etat_box = {"etat": "fermé"}
    assert "redirection" in pc.etat_relais_maison()["explication"]
    await pc.shutdown()


def test_adresse_publique_valide():
    valide = module_relais.adresse_publique_valide
    assert valide("41.202.207.5:7001") == "41.202.207.5:7001"
    assert valide("maison.duckdns.org:7001") == "maison.duckdns.org:7001"
    assert valide("192.168.1.10:7001") is None
    assert valide("100.64.0.1:7001") is None             # CGNAT : partagé, non routable
    assert valide("relais:" + "a" * 64 + "@1.2.3.4:5/" + "b" * 64) is None
    assert valide("x" * 90) is None
    assert valide(None) is None
