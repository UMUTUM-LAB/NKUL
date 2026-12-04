"""
tests/integration/test_protection.py — Liste blanche, journal des accès,
statistiques (lot 6, 17.7).

    pytest tests/integration/test_protection.py -v
"""

from __future__ import annotations

import asyncio
import sys
import time
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from nkul.core.crypto.identity import Identity  # noqa: E402
from nkul.core.kernel import ConfigManager, Kernel  # noqa: E402

PASS = "phrase-secrete-de-test"


def _config(port):
    return ConfigManager({
        "network": {"dht_port": port, "transport_port": port + 1000,
                    "transport_host": "127.0.0.1", "enable_dht": False,
                    "enable_lan_discovery": False, "enable_ipfs_discovery": False,
                    "keepalive_interval": 3600, "stun_servers": []},
        "ipfs": {"enabled": False}, "security": {"pow_difficulty": 1},
        "relais": {"adresse_cachee": False, "proches": False}})


async def _noeuds(tmp_path, port, n=2):
    noeuds = [Kernel(_config(port + 2 * i), tmp_path / f"n{i}") for i in range(n)]
    for k in noeuds:
        await k.boot(PASS)
        await k.start_background()
    return noeuds


async def _connaitre(x, y, nom):
    p = x.registry.add(y.identity.peer_id, endpoint=f"127.0.0.1:{y.transport.port}", source="manuel")
    x.registry.set_alias(y.identity.peer_id, nom)
    x._persist_peer(p)


@pytest.mark.asyncio
async def test_liste_blanche_contacts(tmp_path):
    alice, bob, eve = await _noeuds(tmp_path, 19900, 3)
    alice.config.set("securite.liste_blanche", "contacts")
    await _connaitre(alice, bob, "bob")
    await _connaitre(bob, alice, "alice")
    await _connaitre(eve, alice, "alice")            # Eve connaît Alice ; Alice ne la connaît pas
    await bob.connect("alice")
    await eve.connect("alice")
    await asyncio.sleep(1.5)
    assert bob.registry.resolve("alice").authenticated, "un contact passe"
    assert not eve.registry.resolve("alice").authenticated, "une inconnue est arrêtée"
    assert eve.identity.peer_id not in alice.registry, "l'inconnue n'est même pas inscrite"
    journal = alice.journal_acces()
    assert any(l["evenement"].startswith("refusé (liste blanche)") for l in journal)
    assert any(l["evenement"] == "authentification réussie" and l["nom"] == "bob" for l in journal)
    for k in (alice, bob, eve):
        await k.shutdown()


@pytest.mark.asyncio
async def test_liste_blanche_approuves_laisse_verifier(tmp_path):
    """Mode « approuvés » : un contact non vérifié peut s'authentifier (pour être vérifié), pas écrire."""
    alice, bob = await _noeuds(tmp_path, 19910)
    alice.config.set("securite.liste_blanche", "approuves")
    await _connaitre(alice, bob, "bob")
    await _connaitre(bob, alice, "alice")
    await bob.connect("alice")
    await asyncio.sleep(1.2)
    assert bob.registry.resolve("alice").authenticated
    await bob.send_text("alice", "Tu me lis ?")
    await asyncio.sleep(0.6)
    assert not alice.messages.conversation(bob.identity.peer_id, 5), "pas encore approuvé : refusé"
    alice.registry.resolve("bob").trusted = True
    await bob.send_text("alice", "Et maintenant ?")
    await asyncio.sleep(0.6)
    assert [m.content for m in alice.messages.conversation(bob.identity.peer_id, 5)] == ["Et maintenant ?"]
    for k in (alice, bob):
        await k.shutdown()


@pytest.mark.asyncio
async def test_journal_des_acces_chiffre_et_borne(tmp_path):
    (alice,) = await _noeuds(tmp_path, 19920, 1)
    for i in range(5):
        alice.noter_acces("trame rejetée : REPLAY", "x" * 64, "203.0.113.7:9468", "alerte")
    lignes = [l for l in alice.journal_acces() if l["evenement"] == "trame rejetée : REPLAY"]
    assert len(lignes) == 1, "une rafale ne laisse qu'une ligne par minute"
    assert lignes[0]["adresse"] == "203.0.113.7:9468"
    brut = alice.db.query_one("SELECT adresse FROM acces WHERE evenement = 'trame rejetée : REPLAY'")
    assert b"203.0.113.7" not in bytes(brut["adresse"]), "l'adresse est chiffrée en base"
    with pytest.raises(Exception):
        alice.unlock("mauvaise phrase")
    assert any("déverrouillage refusé" in l["evenement"] for l in alice.journal_acces())
    vieux = int(time.time()) - 40 * 86400
    alice.db.execute("INSERT INTO acces (ts, evenement, peer_id, gravite) VALUES (?, 'ancien', '', 'info')", (vieux,))
    assert alice.purger_acces() >= 1
    assert not any(l["evenement"] == "ancien" for l in alice.journal_acces())
    await alice.shutdown()


@pytest.mark.asyncio
async def test_statistiques(tmp_path):
    alice, bob = await _noeuds(tmp_path, 19930)
    await _connaitre(alice, bob, "bob")
    await _connaitre(bob, alice, "alice")
    await alice.connect("bob")
    await asyncio.sleep(1.0)
    for i in range(3):
        await alice.send_text("bob", f"message {i}")
    await asyncio.sleep(0.6)
    stats = alice.statistiques(7)
    assert stats["messages"]["envoyes"] == 3
    assert stats["principaux"][0]["nom"] == "bob"
    assert sum(j["envoyes"] for j in stats["messages_par_jour"].values()) == 3
    assert stats["reseau"]["correspondants"] == 1 and "relais" in stats
    assert bob.statistiques(7)["messages"]["recus"] == 3
    for k in (alice, bob):
        await k.shutdown()
