"""
Appels 17.11 — rapport 17.10 de l'auteur : « Les appels vidéos et audios ne
passent plus. Quand je lance l'appel, l'autre nœud ne reçoit rien ! »

On vérifie : l'accusé de sonnerie, la relance, l'arrêt « injoignable » au lieu
de 30 s dans le vide, la compatibilité avec un poste plus ancien, la tolérance
d'horloge, et le journal de signalisation écrit des DEUX côtés.
"""
from __future__ import annotations

import asyncio
import sys
import types
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from nkul.core import erreurs  # noqa: E402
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
    alice = Kernel(_config(port), tmp_path / "alice")
    bob = Kernel(_config(port + 2), tmp_path / "bob")
    await alice.boot(PASS)
    await bob.boot(PASS)
    for source, cible, nom in ((alice, bob, "bob"), (bob, alice, "alice")):
        peer = source.registry.add(cible.identity.peer_id,
                                   endpoint=f"127.0.0.1:{cible.transport.port}", source="manuel")
        peer.trusted = True
        source.registry.set_alias(cible.identity.peer_id, nom)
        source._persist_peer(peer)
    for k in (alice, bob):
        await k.start_background()
    await alice.connect("bob")
    for _ in range(40):
        await asyncio.sleep(0.1)
        if alice.registry.resolve("bob").authenticated and bob.registry.resolve("alice").authenticated:
            break
    return alice, bob


async def _attendre(condition, delai=4.0):
    for _ in range(int(delai / 0.05)):
        if condition():
            return True
        await asyncio.sleep(0.05)
    return condition()


@pytest.fixture
def journal(tmp_path, monkeypatch):
    # Chaque noyau fixe le dossier du journal à son démarrage : on le garde ici.
    monkeypatch.setattr(erreurs, "configurer",
                        lambda dossier, abonne=None: erreurs.chemin_journal())
    monkeypatch.setattr(erreurs, "_dossier", tmp_path)
    return tmp_path / "nkul-appels.log"


@pytest.mark.asyncio
async def test_accuse_de_sonnerie_et_journal_des_deux_cotes(tmp_path, journal):
    alice, bob = await _paire(tmp_path, 19620)
    etapes = []
    alice.bus.subscribe("call.progress", lambda **kw: etapes.append(kw["etape"]))
    entrants = []
    bob.bus.subscribe("call.incoming", lambda **kw: entrants.append(kw))
    await alice.place_call("bob")
    assert await _attendre(lambda: "sonne" in etapes), f"accusé de sonnerie reçu ({etapes})"
    assert etapes[0] == "remis" and len(entrants) == 1
    texte = journal.read_text(encoding="utf-8")
    for ligne in ("proposition remise (direct) — adresses annoncées", "proposition d'appel audio reçue",
                  "le poste sonne", "le poste du correspondant sonne"):
        assert ligne in texte, f"« {ligne} » dans nkul-appels.log"
    # Pas de relance quand l'accusé est arrivé.
    await asyncio.sleep(0.3)
    assert "relance" not in etapes
    await alice.end_call()
    assert await _attendre(lambda: not bob.calls)
    assert "fin annoncée par le correspondant" in journal.read_text(encoding="utf-8")
    await alice.shutdown()
    await bob.shutdown()


@pytest.mark.asyncio
async def test_proposition_perdue_relance_puis_injoignable(tmp_path, journal):
    """La proposition arrive mais rien ne sonne : avant, 30 s de sonnerie dans le vide."""
    alice, bob = await _paire(tmp_path, 19630)

    async def perdu(peer, msg):            # le poste de Bob avale la proposition
        perdu.recues += 1
    perdu.recues = 0
    bob._on_call_offer = perdu
    alice._surveiller_accuse = types.MethodType(
        lambda self, cid: Kernel._surveiller_accuse(self, cid, 0.4), alice)
    etapes, historique = [], []
    alice.bus.subscribe("call.progress", lambda **kw: etapes.append(kw["etape"]))
    alice.bus.subscribe("call.historique", lambda **kw: historique.append(kw["issue"]))
    await alice.place_call("bob")
    assert await _attendre(lambda: historique, 4.0)
    assert etapes[:2] == ["remis", "relance"], etapes
    assert perdu.recues == 2, "la proposition a été renvoyée une fois"
    assert historique == ["injoignable"]
    assert await _attendre(lambda: any("essayé de vous joindre" in m.content
                                       for m in bob.messages.conversation(alice.identity.peer_id, 5)))
    assert not alice.calls
    assert "aucun accusé : appel arrêté (injoignable)" in journal.read_text(encoding="utf-8")
    await alice.shutdown()
    await bob.shutdown()


@pytest.mark.asyncio
async def test_correspondant_ancien_sans_accuse_l_appel_continue(tmp_path, journal):
    alice, bob = await _paire(tmp_path, 19640)
    bob._on_call_offer = types.MethodType(lambda self, peer, msg: asyncio.sleep(0), bob)
    alice.registry.resolve("bob").version = "17.10"       # ne sait pas accuser
    alice._surveiller_accuse = types.MethodType(
        lambda self, cid: Kernel._surveiller_accuse(self, cid, 0.3), alice)
    etapes = []
    alice.bus.subscribe("call.progress", lambda **kw: etapes.append(kw["etape"]))
    await alice.place_call("bob")
    assert await _attendre(lambda: "sans_accuse" in etapes)
    assert alice.calls, "l'appel continue de sonner chez un poste ancien"
    await alice.end_call()
    await alice.shutdown()
    await bob.shutdown()


@pytest.mark.asyncio
async def test_relance_ne_fait_pas_sonner_deux_fois(tmp_path, journal):
    alice, bob = await _paire(tmp_path, 19650)
    entrants, etapes = [], []
    bob.bus.subscribe("call.incoming", lambda **kw: entrants.append(kw))
    alice.bus.subscribe("call.progress", lambda **kw: etapes.append(kw["etape"]))
    accuser = bob._accuser_sonnerie
    perdus = []

    async def accuse_perdu(peer, cid):      # le premier accusé se perd en route
        if not perdus:
            perdus.append(cid)
            return
        await accuser(peer, cid)
    bob._accuser_sonnerie = accuse_perdu
    alice._surveiller_accuse = types.MethodType(
        lambda self, cid: Kernel._surveiller_accuse(self, cid, 0.4), alice)
    await alice.place_call("bob")
    assert await _attendre(lambda: "sonne" in etapes)
    assert etapes[:3] == ["remis", "relance", "sonne"], etapes
    assert len(entrants) == 1, "une seule sonnerie malgré la relance"
    await alice.end_call()
    await alice.shutdown()
    await bob.shutdown()


@pytest.mark.asyncio
async def test_horloges_decalees_de_deux_minutes(tmp_path, journal, monkeypatch):
    """Avant 17.11 : au-delà de 30 s d'écart, plus d'authentification ; de 60 s, plus d'appel."""
    import nkul.core.protocol.validator as validateur
    vrai = validateur.time
    monkeypatch.setattr(validateur, "time",
                        types.SimpleNamespace(time=lambda: vrai.time() + 120))
    alice, bob = await _paire(tmp_path, 19660)
    assert alice.registry.resolve("bob").authenticated
    entrants = []
    bob.bus.subscribe("call.incoming", lambda **kw: entrants.append(kw))
    await alice.place_call("bob")
    assert await _attendre(lambda: entrants)
    await alice.end_call()
    await alice.shutdown()
    await bob.shutdown()


@pytest.mark.asyncio
async def test_sans_sanction_signifie_sans_sanction(tmp_path):
    """Un 0.0 explicite valait « barème » : −5 pour un message simplement désynchronisé."""
    k = Kernel(_config(19670), tmp_path / "k")
    await k.boot(PASS)
    pair = "f" * 64
    bannis = []
    k.bus.subscribe("peer.banni", lambda **kw: bannis.append(kw["peer_id"]))
    for _ in range(5):
        k._reject("DECRYPT_FAIL", pair, "", 0.0)
    assert k.security.reputation.score(pair) == 0.0
    k._reject("DECRYPT_FAIL", pair, "")                     # barème : −5
    k._reject("DECRYPT_FAIL", pair, "")
    assert k.security.reputation.is_banned(pair)
    assert bannis == [pair], "la mise à l'écart est annoncée, une fois"
    await k.shutdown()


# ============================== file hors ligne et invitations (rapport 17.10)

async def _paire_hors_ligne(tmp_path, port):
    """Alice croit Bob joignable à une adresse morte : tout part en file."""
    alice = Kernel(_config(port), tmp_path / "alice")
    bob = Kernel(_config(port + 2), tmp_path / "bob")
    await alice.boot(PASS)
    await bob.boot(PASS)
    p = alice.registry.add(bob.identity.peer_id, endpoint="127.0.0.1:1", source="manuel")
    alice.registry.set_alias(bob.identity.peer_id, "bob")
    p.trusted = True
    alice._persist_peer(p)
    q = bob.registry.add(alice.identity.peer_id, endpoint=f"127.0.0.1:{alice.transport.port}",
                         source="manuel")
    bob.registry.set_alias(alice.identity.peer_id, "alice")
    q.trusted = True
    bob._persist_peer(q)
    for k in (alice, bob):
        await k.start_background()
    return alice, bob, p


@pytest.mark.asyncio
async def test_file_hors_ligne_remet_un_message_vieux_de_deux_heures(tmp_path, monkeypatch):
    """
    La file locale ne remettait rien : l'enveloppe gardée, scellée, ne se
    réémettait pas (erreur « non signée ») — et passée l'heure, elle aurait
    été refusée comme expirée.
    """
    import nkul.core.protocol.message as module_message
    alice, bob, p = await _paire_hors_ligne(tmp_path, 19680)
    vrai = module_message.time
    monkeypatch.setattr(module_message, "time",
                        types.SimpleNamespace(time=lambda: vrai.time() - 2 * 3600))
    resultat = await alice.send_text("bob", "écrit pendant ton absence")
    monkeypatch.setattr(module_message, "time", vrai)
    assert not resultat["delivered"]
    remis = []
    alice.bus.subscribe("message.delivered", lambda message_id, peer: remis.append(message_id))
    p.endpoint = f"127.0.0.1:{bob.transport.port}"            # Bob revient
    assert await alice.flush_offline("bob") == 1
    assert await _attendre(lambda: any(m.content == "écrit pendant ton absence"
                                       for m in bob.messages.conversation(alice.identity.peer_id, 5)))
    assert remis == [resultat["message_id"]]
    assert not bob.security.snapshot()["rejections"]
    assert alice.offline.pending_count(bob.identity.peer_id) == 0
    await alice.shutdown()
    await bob.shutdown()


@pytest.mark.asyncio
async def test_invitation_de_groupe_a_un_invite_hors_ligne(tmp_path):
    alice, bob, p = await _paire_hors_ligne(tmp_path, 19690)
    groupe = alice.groups.create_group("Famille", "totem-de-test-assez-long")
    alice.groups_repo.save(groupe)
    bilan = await alice.inviter_au_groupe(groupe.group_id, [bob.identity.peer_id])
    assert bilan == {"remises": [], "en_attente": ["bob"]}
    invites, remises = [], []
    bob.bus.subscribe("group.invited", lambda peer, name: invites.append(name))
    alice.bus.subscribe("group.invite_delivered", lambda **kw: remises.append(kw["name"]))
    p.endpoint = f"127.0.0.1:{bob.transport.port}"
    await alice.flush_offline("bob")
    assert await _attendre(lambda: invites)
    assert invites == ["Famille"] and remises == ["Famille"]
    await alice.shutdown()
    await bob.shutdown()


# ============================ config.json modifié hors de NKUL (rapport 17.10)

@pytest.mark.asyncio
async def test_config_modifiee_hors_nkul_detectee_neutralisee_puis_decidee(tmp_path):
    import json
    from nkul.core.storage import integrite_config as integrite
    fichier = tmp_path / "config.json"

    async def demarrer():
        config = ConfigManager.load(fichier) if fichier.exists() else _config(19700)
        config.attach(fichier)
        k = Kernel(config, tmp_path / "noeud")
        return k, await k.boot(PASS)

    k, rapport = await demarrer()
    assert "config_modifiee" not in rapport
    k.config.set("ui.theme", "sombre")
    k.config.save()                                   # écrit par NKUL : copie témoin à jour
    await k.shutdown()
    k, rapport = await demarrer()
    assert "config_modifiee" not in rapport, "un enregistrement fait par NKUL n'est pas suspect"
    await k.shutdown()

    # Quelqu'un réécrit le fichier : un relais à lui, et un détail anodin.
    donnees = json.loads(fichier.read_text(encoding="utf-8"))
    pirate = "e" * 64 + "@203.0.113.66:9468"
    donnees["relais"]["serveurs"] = [pirate]
    donnees["ui"]["echelle_texte"] = 1.2
    fichier.write_text(json.dumps(donnees), encoding="utf-8")

    k, rapport = await demarrer()
    ecart = rapport["config_modifiee"]
    assert {c["cle"]: c["sensible"] for c in ecart["changements"]} == {
        "relais.serveurs": True, "ui.echelle_texte": False}
    assert ecart["neutralisees"] == ["relais.serveurs"]
    assert k.config.get("relais.serveurs") == [], "le relais pirate n'est pas employé"
    assert k.config.get("ui.echelle_texte") == 1.2
    k.decider_config(False)                           # « ce n'est pas moi »
    assert json.loads(fichier.read_text(encoding="utf-8"))["relais"]["serveurs"] == []
    await k.shutdown()
    k, rapport = await demarrer()
    assert "config_modifiee" not in rapport

    # Pendant le fonctionnement : comparaison au fichier sur le disque.
    donnees = json.loads(fichier.read_text(encoding="utf-8"))
    donnees["network"]["bootstrap_nodes"] = [["203.0.113.66", 8468]]
    fichier.write_text(json.dumps(donnees), encoding="utf-8")
    ecart = integrite.comparer(k.db, k.config, fichier=True)
    assert [c["cle"] for c in ecart["changements"]] == ["network.bootstrap_nodes"]
    k.decider_config(True)                            # « c'est moi »
    assert k.config.get("network.bootstrap_nodes") == [["203.0.113.66", 8468]]
    assert integrite.comparer(k.db, k.config, fichier=True) is None
    await k.shutdown()


def test_fenetre_config_modifiee():
    import os
    os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
    from PyQt5.QtWidgets import QApplication
    _app = QApplication.instance() or QApplication([])  # noqa: F841 - gardée vivante
    from nkul.ui.qt.protection import ConfigModifieeDialog
    d = ConfigModifieeDialog({"changements": [
        {"cle": "relais.serveurs", "avant": [], "apres": ["x@1.2.3.4:5"], "sensible": True},
        {"cle": "ui.theme", "avant": "auto", "apres": "sombre", "sensible": False}],
        "sensibles": 1}, au_demarrage=True)
    assert d.table.rowCount() == 2 and d.table.item(0, 0).text().startswith("⚠")
    d.done(d.ANNULER)
    assert d.result() == ConfigModifieeDialog.ANNULER


# ================== réseau local SANS Internet (rapport du 30/10, 17.11.1)

@pytest.mark.asyncio
async def test_appel_sur_un_reseau_local_sans_internet(tmp_path, journal, monkeypatch):
    """
    nkul-appels.log de l'auteur : « proposition d'appel reçue mais écartée :
    Aucune adresse candidate ». Sans route vers Internet, l'adresse locale
    restait inconnue et la proposition partait vide ; l'appelé l'écartait en
    silence, l'appelant concluait « injoignable ».
    """
    import socket as module_socket
    vrai_connect = module_socket.socket.connect

    class SansInternet(module_socket.socket):
        def connect(self, adresse):
            if isinstance(adresse, tuple) and adresse[0] == "8.8.8.8":
                raise OSError(101, "Network is unreachable")
            return vrai_connect(self, adresse)
    monkeypatch.setattr(module_socket, "socket", SansInternet)
    alice, bob = await _paire(tmp_path, 19720)
    for k in (alice, bob):
        k.config.set("network.transport_host", "0.0.0.0")      # le réglage par défaut
        k.public_ip = None
    assert alice._adresse_locale() is not None or alice._adresse_locale("127.0.0.1") is None
    entrants = []
    bob.bus.subscribe("call.incoming", lambda **kw: entrants.append(kw))
    etapes = []
    alice.bus.subscribe("call.progress", lambda **kw: etapes.append(kw["etape"]))
    await alice.place_call("bob")
    assert await _attendre(lambda: entrants and "sonne" in etapes), etapes
    assert "écartée" not in journal.read_text(encoding="utf-8")
    await alice.end_call()
    await alice.shutdown()
    await bob.shutdown()


@pytest.mark.asyncio
async def test_proposition_sans_adresse_d_un_poste_17_11_est_acceptee(tmp_path, journal):
    """Compatibilité : un poste 17.11 non corrigé envoie une liste vide ; on se rabat sur son adresse."""
    from nkul.core.media import call as module_appel
    alice, bob = await _paire(tmp_path, 19730)
    vraie = module_appel.nouvelle_proposition

    def vide(call_id, video, port, adresses, **kw):
        return vraie(call_id, video, port, [], **kw)
    import nkul.core.kernel.kernel as module_noyau
    original = getattr(module_noyau, "nouvelle_proposition", None)
    module_noyau.nouvelle_proposition = vide
    try:
        entrants = []
        bob.bus.subscribe("call.incoming", lambda **kw: entrants.append(kw))
        await alice.place_call("bob")
        assert await _attendre(lambda: entrants)
        session = next(iter(bob.calls.values()))
        assert session.candidats and session.candidats[0][0] == "127.0.0.1"
    finally:
        if original is not None:
            module_noyau.nouvelle_proposition = original
    await alice.end_call()
    await alice.shutdown()
    await bob.shutdown()


@pytest.mark.asyncio
async def test_proposition_illisible_l_appelant_est_prevenu(tmp_path, journal, monkeypatch):
    from nkul.core.media import call as module_appel
    alice, bob = await _paire(tmp_path, 19740)

    def refuse(_brut):
        raise module_appel.CallError("Port média invalide.")
    import nkul.core.kernel.kernel as module_noyau
    monkeypatch.setattr(module_noyau, "lire_proposition", refuse)
    refus = []
    alice.bus.subscribe("call.rejected", lambda **kw: refus.append(kw["motif"]))
    await alice.place_call("bob")
    assert await _attendre(lambda: refus)
    assert "illisible" in refus[0]
    assert bob.security.reputation.score(alice.identity.peer_id) >= 0, "sans sanction"
    await alice.shutdown()
    await bob.shutdown()
