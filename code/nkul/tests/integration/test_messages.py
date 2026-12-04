"""
tests/integration/test_messages.py — Messages éphémères, accusés de lecture,
recherche, catégories, sonnerie limitée, messages vocaux et vidéo (lot 4, 17.5).

    pytest tests/integration/test_messages.py -v
"""

from __future__ import annotations

import asyncio
import sys
import time
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
sys.path.insert(0, str(Path(__file__).resolve().parent))

from nkul.core.kernel import ConfigManager, Kernel  # noqa: E402

PASS = "phrase-secrete-de-test"


def _config(port: int) -> ConfigManager:
    return ConfigManager({
        "network": {"dht_port": port, "transport_port": port + 1000,
                    "transport_host": "127.0.0.1", "enable_dht": False,
                    "enable_lan_discovery": False, "enable_ipfs_discovery": False,
                    "keepalive_interval": 3600, "stun_servers": []},
        "ipfs": {"enabled": False}, "security": {"pow_difficulty": 1}})


async def _paire(tmp_path, port):
    """Deux nœuds réellement authentifiés : la version de chacun est connue de l'autre."""
    alice = Kernel(_config(port), tmp_path / "alice")
    bob = Kernel(_config(port + 2), tmp_path / "bob")
    for k in (alice, bob):
        await k.boot(PASS)
        await k.start_background()
    for source, cible, nom in ((alice, bob, "bob"), (bob, alice, "alice")):
        p = source.registry.add(cible.identity.peer_id,
                                endpoint=f"127.0.0.1:{cible.transport.port}", source="manuel")
        source.registry.set_alias(cible.identity.peer_id, nom)
        source._persist_peer(p)
    await alice.connect("bob")
    for _ in range(50):
        await asyncio.sleep(0.1)
        if alice.registry.resolve("bob").authenticated and bob.registry.resolve("alice").authenticated:
            break
    return alice, bob


# ================================================================ éphémères

@pytest.mark.asyncio
async def test_messages_ephemeres_effaces_des_deux_cotes(tmp_path):
    alice, bob = await _paire(tmp_path, 19600)
    reglages = []
    bob.bus.subscribe("conversation.ephemere", lambda peer, secondes, par_moi: reglages.append(secondes))
    resultat = await alice.regler_ephemere("bob", 3600)
    await asyncio.sleep(0.5)
    assert resultat["partage"] and reglages == [3600], "Bob est prévenu du réglage d'Alice"
    # 17.12 (rapport du 06/11) : chacun règle SES messages ; Bob garde le sien.
    assert bob.registry.resolve("alice").ephemere_s == 0

    envoi = await alice.send_text("bob", "Ce message s'effacera.")
    await asyncio.sleep(0.5)
    assert envoi["ephemere_s"] == 3600
    a_id, b_id = alice.identity.peer_id, bob.identity.peer_id
    chez_bob = [m for m in bob.messages.conversation(a_id, 10) if "s'effacera" in m.content]
    chez_alice = [m for m in alice.messages.conversation(b_id, 10) if "s'effacera" in m.content]
    assert chez_bob and chez_bob[0].expire_a > time.time() + 3500
    assert chez_alice and chez_alice[0].expire_a > time.time() + 3500

    plus_tard = int(time.time()) + 3700
    assert bob.messages.expirer(plus_tard) == [a_id]
    assert alice.messages.expirer(plus_tard) == [b_id]
    assert not any("s'effacera" in m.content for m in bob.messages.conversation(a_id, 10))
    assert not any("s'effacera" in m.content for m in alice.messages.conversation(b_id, 10))
    # Bob ne peut plus désactiver les messages éphémères d'Alice…
    await bob.regler_ephemere("alice", 0)
    await asyncio.sleep(0.5)
    assert alice.registry.resolve("bob").ephemere_s == 3600, "le réglage d'Alice tient"
    envoi = await alice.send_text("bob", "Toujours éphémère.")
    assert envoi["ephemere_s"] == 3600
    # … et ses propres messages, eux, restent permanents chez les deux.
    envoi_bob = await bob.send_text("alice", "Celui de Bob reste.")
    await asyncio.sleep(0.5)
    assert envoi_bob["ephemere_s"] == 0
    assert all(m.expire_a == 0 for m in alice.messages.conversation(b_id, 20)
               if "Bob reste" in m.content)
    assert any("Bob reste" in m.content for m in alice.messages.conversation(b_id, 20))
    # Alice revient au permanent pour ses messages : c'est elle qui décide.
    await alice.regler_ephemere("bob", 0)
    envoi = await alice.send_text("bob", "Celui-ci reste.")
    assert envoi["ephemere_s"] == 0
    await alice.shutdown()
    await bob.shutdown()


@pytest.mark.asyncio
async def test_ephemere_refuse_a_une_version_anterieure(tmp_path):
    alice, bob = await _paire(tmp_path, 19610)
    alice.registry.resolve("bob").version = "17.4"
    envoi = await alice.send_text("bob", "Texte ordinaire.", ephemere_s=600)
    await asyncio.sleep(0.4)
    assert envoi["ephemere_s"] == 0 and "avertissement" in envoi
    assert any(m.content == "Texte ordinaire." for m in
               bob.messages.conversation(alice.identity.peer_id, 5)), "il lit le texte, pas une structure"
    await alice.shutdown()
    await bob.shutdown()


# ======================================================== accusés de lecture

@pytest.mark.asyncio
async def test_accuse_de_lecture(tmp_path):
    alice, bob = await _paire(tmp_path, 19620)
    lus = []
    alice.bus.subscribe("message.lu", lambda peer, ids: lus.extend(ids))
    envoi = await alice.send_text("bob", "Tu as lu ?")
    await asyncio.sleep(0.4)
    assert await bob.marquer_lu(alice.identity.peer_id) == 1
    await asyncio.sleep(0.4)
    assert envoi["message_id"] in lus
    message = alice.messages.find(envoi["message_id"])
    assert message.lu_par_pair and message.delivered
    # Désactivé : rien ne part.
    bob.config.set("messages.accuses_lecture", False)
    envoi2 = await alice.send_text("bob", "Et celui-ci ?")
    await asyncio.sleep(0.4)
    await bob.marquer_lu(alice.identity.peer_id)
    await asyncio.sleep(0.4)
    assert not alice.messages.find(envoi2["message_id"]).lu_par_pair
    await alice.shutdown()
    await bob.shutdown()


# ================================================================= recherche

@pytest.mark.asyncio
async def test_recherche_sans_casse_ni_accents(tmp_path):
    alice, bob = await _paire(tmp_path, 19630)
    for texte in ("La réunion est à Douala demain.", "Apporte le dossier ÉLÈVE.", "Rien à voir."):
        await bob.send_text("alice", texte)
    await asyncio.sleep(0.6)
    trouves = alice.rechercher("eleve")
    assert [m.content for m in trouves] == ["Apporte le dossier ÉLÈVE."]
    assert len(alice.rechercher("douala", peer_id=bob.identity.peer_id)) == 1
    assert alice.rechercher("introuvable") == []
    await alice.shutdown()
    await bob.shutdown()


# ================================================================ catégories

@pytest.mark.asyncio
async def test_categories_de_correspondants(tmp_path):
    alice, bob = await _paire(tmp_path, 19640)
    alice.ranger(bob.identity.peer_id, "Famille")
    assert alice.peers_repo.categories() == ["Famille"]
    await alice.shutdown()
    alice = Kernel(_config(19640), tmp_path / "alice")
    await alice.boot(PASS)
    assert alice.registry.get(bob.identity.peer_id).categorie == "Famille"
    await alice.shutdown()
    await bob.shutdown()


# ====================================================== sonnerie limitée

@pytest.mark.asyncio
async def test_appel_sans_reponse_s_arrete(tmp_path, monkeypatch):
    import nkul.core.media.call as module_appel
    monkeypatch.setattr(module_appel, "EXPIRATION_SONNERIE_S", 1.5)
    alice, bob = await _paire(tmp_path, 19650)
    sonneries, fins = [], []
    bob.bus.subscribe("call.incoming", lambda peer, session, video: sonneries.append(session))
    bob.bus.subscribe("call.ended", lambda peer, session, resume: fins.append(session))
    await alice.place_call("bob")
    await asyncio.sleep(2.5)
    assert sonneries and fins, "le poste de Bob cesse de sonner"
    assert not alice.calls and not bob.calls
    assert alice.historique_appels()[0]["issue"] == "sans réponse"
    assert bob.historique_appels()[0]["issue"] == "manqué"
    await alice.shutdown()
    await bob.shutdown()


# ===================================================== messages vocaux et vidéo

@pytest.mark.asyncio
async def test_message_vocal_enregistre_envoye_ecoute(tmp_path):
    pytest.importorskip("av")
    from test_calls import _FauxMicro
    from nkul.core.media import messages_media

    alice, bob = await _paire(tmp_path, 19660)
    chemin = tmp_path / "vocal.ogg"
    enregistreur = messages_media.EnregistreurVocal(chemin, source=_FauxMicro(440))
    enregistreur.demarrer()
    await asyncio.sleep(3.0)
    duree = enregistreur.arreter()
    assert 2.5 <= duree <= 3.5
    assert chemin.stat().st_size < 20_000, "Opus : quelques Ko par seconde"

    recus = []
    bob.bus.subscribe("transfer.accepted", lambda peer, transfer, automatique=False: recus.append(transfer))
    resultat = await alice.envoyer_message_media("bob", chemin, "vocal")
    for _ in range(50):
        await asyncio.sleep(0.1)
        if recus and recus[0].state == "complet":
            break
    assert recus and recus[0].state == "complet", "un message vocal d'un proche est accepté d'office"
    son = messages_media.decoder_son(recus[0].path)
    assert 2.5 * 16000 <= len(son) <= 3.6 * 16000
    message = next(m for m in bob.messages.conversation(alice.identity.peer_id, 5) if m.nature)
    assert message.nature == "vocal" and message.content.startswith("[message vocal] 0:0")

    # Rapport 17.10 : « les audios n'ont pas le statut de lecture des messages ».
    ecoutes = []
    alice.bus.subscribe("media.lu", lambda peer, transfer: ecoutes.append(transfer.transfer_id))
    tid = recus[0].transfer_id
    assert await bob.marquer_media_lu(tid)
    assert not await bob.marquer_media_lu(tid), "une seule fois"
    for _ in range(30):
        await asyncio.sleep(0.1)
        if ecoutes:
            break
    assert ecoutes == [tid]
    assert alice.transfers.get(tid).lu_a and bob.transfers.get(tid).lu_a
    # La nature et l'écoute survivent au redémarrage (le vocal redevenait un fichier).
    rechargees = {t.transfer_id: t for t in alice.transfers.repo.all()}
    assert rechargees[tid].manifest.nature == "vocal" and rechargees[tid].lu_a
    assert rechargees[tid].manifest.duree_s > 2.0
    await alice.shutdown()
    await bob.shutdown()


@pytest.mark.asyncio
async def test_message_video(tmp_path):
    pytest.importorskip("av")
    from test_calls import _FauxMicro, _FausseCamera
    from nkul.core.media import messages_media

    alice, bob = await _paire(tmp_path, 19670)
    chemin = tmp_path / "video.webm"
    enregistreur = messages_media.EnregistreurVideo(chemin, camera=_FausseCamera((30, 120, 220)),
                                                    micro=_FauxMicro(330))
    enregistreur.demarrer()
    await asyncio.sleep(2.0)
    duree = enregistreur.arreter()
    assert 1.5 <= duree <= 2.6
    assert 1.5 <= messages_media.duree(chemin) <= 2.8
    images = list(messages_media.images_video(chemin))
    assert len(images) >= 30 and images[0][1].shape == (360, 640, 3)
    assert len(messages_media.decoder_son(chemin)) > 16000, "la piste son est présente"

    recus = []
    bob.bus.subscribe("transfer.accepted", lambda peer, transfer, automatique=False: recus.append(transfer))
    await alice.envoyer_message_media("bob", chemin, "video")
    for _ in range(80):
        await asyncio.sleep(0.1)
        if recus and recus[0].state == "complet":
            break
    assert recus and recus[0].state == "complet"
    assert recus[0].manifest.thumbnail, "une vignette accompagne le message vidéo"
    await alice.shutdown()
    await bob.shutdown()


# ================================================= commandes de la console

@pytest.mark.asyncio
async def test_commandes_console_du_lot_4(tmp_path):
    from types import SimpleNamespace
    from nkul.ui.console.commands import chat_cmds as cc

    alice, bob = await _paire(tmp_path, 19680)
    ctx = SimpleNamespace(kernel=alice)
    assert "1 heure" in (await cc.EphemereCommand().execute(ctx, ["bob", "1h"])) or \
        alice.registry.resolve("bob").ephemere_s == 3600
    assert alice.registry.resolve("bob").ephemere_s == 3600
    await cc.EphemereCommand().execute(ctx, ["bob", "off"])
    assert alice.registry.resolve("bob").ephemere_s == 0
    await alice.send_text("bob", "Rendez-vous à Yaoundé")
    sortie = await cc.ChercherCommand().execute(ctx, ["yaounde"])
    assert "Yaoundé" in sortie
    assert "Famille" in await cc.CategorieCommand().execute(ctx, ["bob", "Famille"])
    assert "Aucun appel" in await cc.AppelsCommand().execute(ctx, [])
    sortie = await cc.SyncCommand().execute(ctx, ["bob"])
    assert "authentifié : oui" in sortie
    vus = []
    alice.bus.subscribe("notifications.silence", lambda actif: vus.append(actif))
    assert "activé" in await cc.SilenceCommand().execute(ctx, ["on"])
    assert vus == [True] and alice.config.get("notifications.silencieux") is True
    with pytest.raises(cc.CommandError):
        cc._duree_saisie("demain")
    assert cc._duree_saisie("1j") == 86400 and cc._duree_saisie("1s") == 604800
    await alice.shutdown()
    await bob.shutdown()
