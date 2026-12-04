"""
tests/integration/test_donnees.py — Suppression, corbeille, archives, orphelins,
sauvegarde et restauration (lot 3, 17.4).

    pytest tests/integration/test_donnees.py -v
"""

from __future__ import annotations

import asyncio
import os
import sys
import time
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from nkul.core.kernel import ConfigManager, Kernel  # noqa: E402
from nkul.core.storage import sauvegarde  # noqa: E402
from nkul.core.storage.database import DatabaseError  # noqa: E402

PASS = "phrase-secrete-de-test"


def _config(port: int, **donnees) -> ConfigManager:
    return ConfigManager({
        "network": {"dht_port": port, "transport_port": port + 1000,
                    "transport_host": "127.0.0.1", "enable_dht": False,
                    "enable_lan_discovery": False, "enable_ipfs_discovery": False,
                    "keepalive_interval": 3600, "stun_servers": []},
        "ipfs": {"enabled": False}, "security": {"pow_difficulty": 1},
        "donnees": donnees})


async def _paire(tmp_path, port, **donnees):
    alice = Kernel(_config(port, **donnees), tmp_path / "alice")
    bob = Kernel(_config(port + 2, **donnees), tmp_path / "bob")
    await alice.boot(PASS)
    await bob.boot(PASS)
    for source, cible, nom in ((alice, bob, "bob"), (bob, alice, "alice")):
        peer = source.registry.add(cible.identity.peer_id,
                                   endpoint=f"127.0.0.1:{cible.transport.port}", source="manuel")
        peer.authenticated = peer.trusted = True
        source.registry.set_alias(cible.identity.peer_id, nom)
        source._persist_peer(peer)
    return alice, bob


async def _echanges(alice, bob, tmp_path):
    """Messages dans les deux sens, un fichier reçu par Alice, un appel."""
    await alice.send_text("bob", "Message secret d'Alice : le code est 4471.")
    await bob.send_text("alice", "Réponse secrète de Bob : rendez-vous au port.")
    await asyncio.sleep(0.6)
    fichier = tmp_path / "plan-confidentiel.pdf"
    fichier.write_bytes(os.urandom(150_000))
    await bob.send_file("alice", fichier)
    for _ in range(50):
        await asyncio.sleep(0.1)
        recus = [t for t in alice.transfers.all() if t.direction == "in"]
        if recus and recus[0].state == "complet":
            break
    # Un appel terminé, inscrit dans l'historique.
    from nkul.core.media import CallSession
    appel = CallSession("abcdef0123456789", bob.identity.peer_id, b"k" * 32, sortant=True)
    alice.enregistrer_appel(appel)
    return fichier


def _lignes(noeud, table, colonne, peer_id) -> int:
    return noeud.db.query_one(f"SELECT COUNT(*) AS n FROM {table} WHERE {colonne} = ?",
                              (peer_id,))["n"]


# ====================================================== effacement définitif

@pytest.mark.asyncio
async def test_effacement_definitif_ne_laisse_rien(tmp_path):
    alice, bob = await _paire(tmp_path, 19400)
    await _echanges(alice, bob, tmp_path)
    bob_id = bob.identity.peer_id
    recu = next(t for t in alice.transfers.all() if t.direction == "in")
    assert recu.path.exists()
    inventaire = alice.donnees.inventaire(bob_id)
    assert inventaire["messages"] >= 2 and inventaire["fichiers"] == 1 and inventaire["appels"] == 1

    # Ce qu'un outil de récupération chercherait : le chiffré tel qu'il est stocké.
    chiffre = alice.db.query_one("SELECT content FROM messages WHERE peer_id = ?", (bob_id,))["content"]
    alice.db.execute("PRAGMA wal_checkpoint(FULL)")
    disque = b"".join(p.read_bytes() for p in (tmp_path / "alice").glob("nkul.db*"))
    assert chiffre[1:60] in disque, "banc invalide : le chiffré doit d'abord être sur le disque"

    rapport = alice.donnees.effacer_definitivement(bob_id)
    assert rapport["cle_detruite"] and rapport["fichiers_effaces"] == 1

    for table, colonne in (("messages", "peer_id"), ("transfers", "peer_id"), ("appels", "peer_id"),
                           ("ratchet_sessions", "peer_id"), ("security_log", "peer_id"),
                           ("peers", "peer_id"), ("cles_contenu", "peer_id"),
                           ("offline_queue", "recipient")):
        assert _lignes(alice, table, colonne, bob_id) == 0, table
    assert not recu.path.exists(), "le fichier reçu doit avoir disparu"
    assert alice.registry.get(bob_id) is None

    # Sur le disque : plus aucune trace du chiffré, ni dans la base ni dans son journal.
    disque = b"".join(p.read_bytes() for p in (tmp_path / "alice").glob("nkul.db*"))
    assert chiffre[1:60] not in disque, "le contenu chiffré ne doit plus figurer dans le fichier"
    # Les messages de Bob sont effacés ; ceux des autres restent lisibles.
    await alice.shutdown()
    await bob.shutdown()


@pytest.mark.asyncio
async def test_effacement_cryptographique(tmp_path):
    """
    Une copie de la base faite AVANT l'effacement (image disque, ancien secteur
    de SSD) ne permet plus de lire les messages : leur clé n'existe plus.
    """
    alice, bob = await _paire(tmp_path, 19410)
    await alice.send_text("bob", "Ce message doit devenir illisible.")
    bob_id = bob.identity.peer_id
    chiffre = alice.db.query_one("SELECT content FROM messages WHERE peer_id = ?", (bob_id,))["content"]
    assert alice.db.dechiffrer_de(bob_id, chiffre) == b"Ce message doit devenir illisible."

    alice.donnees.effacer_definitivement(bob_id)
    with pytest.raises(DatabaseError):
        alice.db.dechiffrer_de(bob_id, chiffre)
    await alice.shutdown()
    await bob.shutdown()


def test_fichier_recouvert_avant_suppression(tmp_path):
    from nkul.core.kernel.donnees import effacer_fichier

    chemin = tmp_path / "secret.txt"
    chemin.write_bytes(b"CONFIDENTIEL " * 1000)
    vus = []
    reel_replace = os.replace

    def espion(src, dst):
        vus.append(Path(src).read_bytes())
        reel_replace(src, dst)
    os.replace = espion
    try:
        assert effacer_fichier(chemin)
    finally:
        os.replace = reel_replace
    assert not chemin.exists()
    assert vus and b"CONFIDENTIEL" not in vus[0], "le contenu est recouvert avant la suppression"


# ================================================================ corbeille

@pytest.mark.asyncio
async def test_corbeille_restaurable_puis_echue(tmp_path):
    alice, bob = await _paire(tmp_path, 19420, corbeille_jours=5)
    await bob.send_text("alice", "Avant la corbeille.")
    await asyncio.sleep(0.6)
    bob_id = bob.identity.peer_id
    alice.donnees.mettre_a_la_corbeille(bob_id)

    corbeille = alice.donnees.corbeille()
    assert [e["peer_id"] for e in corbeille] == [bob_id]
    assert 4 * 86400 < corbeille[0]["reste_s"] <= 5 * 86400
    assert alice.registry.get(bob_id).etat == "corbeille"

    # Muet pendant ce temps : ce qu'il envoie ne recrée pas de données.
    await bob.send_text("alice", "Pendant la corbeille.")
    await asyncio.sleep(0.5)
    assert not any("Pendant" in m.content for m in alice.messages.conversation(bob_id, 20))

    # Restauration d'un clic : tout est là.
    assert alice.donnees.restaurer(bob_id)
    assert alice.registry.get(bob_id).etat == ""
    assert any("Avant la corbeille" in m.content for m in alice.messages.conversation(bob_id, 20))

    # Échéance : effacé définitivement.
    alice.donnees.mettre_a_la_corbeille(bob_id)
    alice.db.execute("UPDATE peers SET etat_depuis = ? WHERE peer_id = ?",
                     (int(time.time()) - 6 * 86400, bob_id))
    assert alice.donnees.purger_corbeille() == 1
    assert _lignes(alice, "messages", "peer_id", bob_id) == 0
    assert alice.donnees.corbeille() == []
    await alice.shutdown()
    await bob.shutdown()


@pytest.mark.asyncio
async def test_corbeille_survit_au_redemarrage(tmp_path):
    alice, bob = await _paire(tmp_path, 19430)
    bob_id = bob.identity.peer_id
    alice.donnees.mettre_a_la_corbeille(bob_id)
    await alice.shutdown()
    alice = Kernel(_config(19430), tmp_path / "alice")
    await alice.boot(PASS)
    assert alice.registry.get(bob_id).etat == "corbeille"
    assert bob_id in alice.security.blocked
    await alice.shutdown()
    await bob.shutdown()


# ================================================================== archives

@pytest.mark.asyncio
async def test_archive_masque_et_revient_s_il_ecrit(tmp_path):
    alice, bob = await _paire(tmp_path, 19440)
    bob_id = bob.identity.peer_id
    alice.donnees.archiver(bob_id)
    assert [a["peer_id"] for a in alice.donnees.archives()] == [bob_id]
    await bob.send_text("alice", "Je reviens !")
    await asyncio.sleep(0.6)
    assert alice.registry.get(bob_id).etat == "", "un archivé qui écrit revient dans la liste"
    assert alice.donnees.archives() == []
    await alice.shutdown()
    await bob.shutdown()


# ================================================================= orphelins

@pytest.mark.asyncio
async def test_orphelins_nettoyes_et_vivants_epargnes(tmp_path):
    """
    Ce que laissait « Retirer de la liste » avant la 17.4 : des messages sans
    correspondant. Ils sont nettoyés ; ceux des correspondants présents, non.
    """
    alice, bob = await _paire(tmp_path, 19450)
    await bob.send_text("alice", "Je suis toujours là.")
    await asyncio.sleep(0.6)
    fantome = "ab" * 32
    alice.messages.save(message_id="m-fantome", peer_id=fantome, direction="in",
                        msg_type="text", content="Message d'un correspondant retiré.")
    alice.db.execute("INSERT INTO appels (call_id, peer_id, sortant, video, debut, duree_s, issue) "
                     "VALUES ('x', ?, 1, 0, 0, 0, 'manqué')", (fantome,))
    alice.messages.save(message_id="m-groupe", peer_id=bob.identity.peer_id, direction="in",
                        msg_type="text", content="Groupe disparu.", group_id="groupe-inexistant")

    apercu = alice.donnees.nettoyer_orphelins(simulation=True)
    assert apercu["messages"] == 1 and apercu["appels"] == 1 and apercu["messages_de_groupe"] == 1
    alice.donnees.nettoyer_orphelins()
    assert _lignes(alice, "messages", "peer_id", fantome) == 0
    assert _lignes(alice, "appels", "peer_id", fantome) == 0
    assert any("toujours là" in m.content
               for m in alice.messages.conversation(bob.identity.peer_id, 10))
    assert not any(alice.donnees.nettoyer_orphelins(simulation=True).values())
    await alice.shutdown()
    await bob.shutdown()


# ======================================================= historique des appels

@pytest.mark.asyncio
async def test_appels_inscrits_dans_l_historique(tmp_path):
    from test_calls import _paire as paire_appel  # noqa: F401

    alice, bob = await _paire(tmp_path, 19460)
    entrants = []
    bob.bus.subscribe("call.incoming", lambda peer, session, video: entrants.append(session))
    resultat = await alice.place_call("bob")
    await asyncio.sleep(0.8)
    await bob.answer_call(entrants[0].call_id, True)
    await asyncio.sleep(1.2)
    await alice.end_call(resultat["call_id"])
    await asyncio.sleep(0.6)
    historique = alice.historique_appels(bob.identity.peer_id)
    assert historique and historique[0]["issue"] == "terminé" and historique[0]["sortant"] == 1
    assert historique[0]["duree_s"] >= 1
    chez_bob = bob.historique_appels(alice.identity.peer_id)
    assert chez_bob and chez_bob[0]["sortant"] == 0
    await alice.shutdown()
    await bob.shutdown()


# ===================================================== sauvegarde et restauration

@pytest.mark.asyncio
async def test_sauvegarde_puis_restauration(tmp_path):
    alice, bob = await _paire(tmp_path, 19470)
    await _echanges(alice, bob, tmp_path)
    cible = tmp_path / "sauvegardes" / "alice.nkulsave"
    bilan = alice.sauvegarder(cible, phrase="phrase de la sauvegarde")
    assert bilan["fichiers"] == 1
    brut = cible.read_bytes()
    assert b"Message secret" not in brut and b"plan-confidentiel" not in brut
    assert bytes.fromhex(alice.identity.peer_id) not in brut, "pas même l'identifiant du nœud"

    assert sauvegarde.lire_manifeste(cible, "phrase de la sauvegarde")["noeud"] == alice.identity.peer_id
    with pytest.raises(sauvegarde.SauvegardeError, match="Phrase incorrecte"):
        sauvegarde.lire_manifeste(cible, "mauvaise phrase")

    # Après la sauvegarde : un nouveau message, et Bob est effacé.
    bob_id = bob.identity.peer_id
    alice.donnees.effacer_definitivement(bob_id)
    await alice.restaurer(cible, "phrase de la sauvegarde")
    # 17.11 : la préparation ne touche pas au nœud, qui reste pleinement utilisable.
    assert alice.messages.conversation(bob_id, 5) == [] and alice.db is not None
    await alice.shutdown()
    rapport = sauvegarde.appliquer_restauration_en_attente(tmp_path / "alice")   # au lancement suivant
    assert rapport["ancien_dossier"] and Path(rapport["ancien_dossier"]).exists()

    restauree = Kernel(_config(19470), tmp_path / "alice")
    await restauree.boot(PASS)
    assert restauree.identity.peer_id == alice.identity.peer_id
    assert restauree.registry.get(bob_id) is None, "un effacé ne revient pas avec une sauvegarde"
    assert _lignes(restauree, "messages", "peer_id", bob_id) == 0
    assert not (tmp_path / "alice" / "effacements-a-appliquer.json").exists()
    await restauree.shutdown()
    await bob.shutdown()


@pytest.mark.asyncio
async def test_restauration_complete_d_un_noeud(tmp_path):
    """Sans effacement entre-temps : la restauration rend messages et fichiers."""
    alice, bob = await _paire(tmp_path, 19480)
    await _echanges(alice, bob, tmp_path)
    cible = tmp_path / "alice.nkulsave"
    alice.sauvegarder(cible)                          # phrase du nœud (clé dérivée au démarrage)
    await alice.send_text("bob", "Écrit après la sauvegarde.")
    await alice.restaurer(cible, PASS)
    await alice.shutdown()
    from nkul.core.storage import sauvegarde
    assert sauvegarde.appliquer_restauration_en_attente(tmp_path / "alice")["ancien_dossier"]
    restauree = Kernel(_config(19480), tmp_path / "alice")
    await restauree.boot(PASS)
    conversation = [m.content for m in restauree.messages.conversation(bob.identity.peer_id, 20)]
    assert any("code est 4471" in c for c in conversation)
    assert not any("après la sauvegarde" in c for c in conversation)
    recu = next(t for t in restauree.transfers.all() if t.direction == "in")
    assert recu.path.exists() and recu.path.stat().st_size == 150_000
    await restauree.shutdown()
    await bob.shutdown()


@pytest.mark.asyncio
async def test_sauvegarde_alteree_ou_tronquee_refusee(tmp_path):
    alice, bob = await _paire(tmp_path, 19490)
    cible = tmp_path / "a.nkulsave"
    alice.sauvegarder(cible, phrase="p")
    brut = bytearray(cible.read_bytes())
    altere = tmp_path / "altere.nkulsave"
    brut[len(brut) // 2] ^= 0x40
    altere.write_bytes(bytes(brut))
    tronque = tmp_path / "tronque.nkulsave"
    tronque.write_bytes(cible.read_bytes()[:-200])
    for fichier in (altere, tronque):
        with pytest.raises(sauvegarde.SauvegardeError):
            sauvegarde.restaurer(fichier, "p", tmp_path / f"cible-{fichier.stem}")
        assert not (tmp_path / f"cible-{fichier.stem}").exists(), "rien n'est restauré à moitié"
    await alice.shutdown()
    await bob.shutdown()


@pytest.mark.asyncio
async def test_sauvegardes_automatiques(tmp_path):
    alice, bob = await _paire(tmp_path, 19500, sauvegarde_auto_jours=1,
                              sauvegarde_dossier=str(tmp_path / "auto"))
    for _ in range(4):
        assert alice._sauvegarde_auto_si_due() is not None
        for f in sauvegarde.sauvegardes_existantes(tmp_path / "auto"):
            os.utime(f, (time.time() - 2 * 86400, time.time() - 2 * 86400))
        await asyncio.sleep(1.1)                       # noms horodatés à la seconde
    existantes = sauvegarde.sauvegardes_existantes(tmp_path / "auto")
    assert len(existantes) == 3, "les trois dernières sont gardées"
    assert alice._sauvegarde_auto_si_due() is not None   # dues : antidatées
    assert alice._sauvegarde_auto_si_due() is None       # la dernière est fraîche
    assert sauvegarde.lire_manifeste(existantes[-1], PASS)["noeud"] == alice.identity.peer_id
    await alice.shutdown()
    await bob.shutdown()


# ================================================================ interface

def test_dialogues_de_donnees(tmp_path):
    """Suppression, corbeille, sauvegarde : les dialogues s'ouvrent et disent l'essentiel."""
    import subprocess

    code = r"""
import os, sys
os.environ["QT_QPA_PLATFORM"] = "offscreen"
sys.path.insert(0, %r)
from PyQt5.QtWidgets import QApplication
app = QApplication([])
from nkul.ui.qt.donnees import RestaurationDialog, SauvegardeDialog, SuppressionDialog
inventaire = {"messages": 152, "messages_de_groupe": 3, "transferts": 4, "fichiers": 4,
              "octets": 12 * 1048576, "appels": 7, "journal": 2, "en_attente": 0, "session": 1}
d = SuppressionDialog("bob", inventaire, 5)
assert d.mode == "corbeille" and d.ok.isEnabled()
d.choix.button(2).setChecked(True)
d._mettre_a_jour()
assert d.mode == "definitif" and not d.ok.isEnabled(), "l'irréversible exige une confirmation"
d.confirmation.setChecked(True)
assert d.ok.isEnabled()
s = SauvegardeDialog(%r)
s.phrase_autre.setChecked(True)
s.phrase.setText("courte")
s._valider()
assert "courte" in s.erreur.text()
r = RestaurationDialog()
r.chemin.setText(%r)
r._verifier()
assert not r.ok.isEnabled()
print("DIALOGUES OK")
""" % (str(Path(__file__).resolve().parents[2]), str(tmp_path / "x.nkulsave"),
       str(tmp_path / "absent.nkulsave"))
    sortie = subprocess.run([sys.executable, "-c", code], capture_output=True, text=True, timeout=60)
    assert "DIALOGUES OK" in sortie.stdout, sortie.stderr[-1500:]



@pytest.mark.asyncio
async def test_restauration_ratee_laisse_le_noeud_intact(tmp_path, monkeypatch):
    """
    Rapport 17.10 : après une restauration ratée, « Cannot operate on a closed
    database » à chaque action. Désormais : un échec ne touche à rien, et un
    échange de dossiers impossible (fichier verrouillé sous Windows) remet tout en place.
    """
    import os
    from nkul.core.storage import sauvegarde
    alice, bob = await _paire(tmp_path, 19500)
    cible = tmp_path / "a.nkulsave"
    alice.sauvegarder(cible, phrase="bonne phrase")
    with pytest.raises(sauvegarde.SauvegardeError):
        await alice.restaurer(cible, "mauvaise phrase")
    # Le nœud fonctionne : base ouverte, messages échangés.
    await alice.send_text("bob", "Toujours là après l'échec.")
    assert any("Toujours là" in m.content for m in alice.messages.conversation(bob.identity.peer_id, 5))
    assert not sauvegarde.restauration_en_attente(tmp_path / "alice")

    await alice.restaurer(cible, "bonne phrase")
    await alice.shutdown()
    vrai_replace = os.replace

    def verrouille(src, dst):                    # Windows : dossier encore tenu ouvert
        if str(src).endswith(".restauration-en-attente"):
            raise PermissionError("[WinError 32] fichier utilisé par un autre processus")
        return vrai_replace(src, dst)
    monkeypatch.setattr(os, "replace", verrouille)
    bilan = sauvegarde.appliquer_restauration_en_attente(tmp_path / "alice")
    assert "non appliquée" in bilan["erreur"]
    assert (tmp_path / "alice" / "identity.key").exists(), "le dossier d'origine est remis en place"
    assert sauvegarde.restauration_en_attente(tmp_path / "alice"), "on réessaiera au prochain lancement"
    monkeypatch.setattr(os, "replace", vrai_replace)
    assert sauvegarde.appliquer_restauration_en_attente(tmp_path / "alice")["ancien_dossier"]
    await bob.shutdown()


@pytest.mark.asyncio
async def test_correspondant_supprime_puis_rajoute_les_messages_redeviennent_lisibles(tmp_path):
    """
    Rapport 17.10 : « J'ai supprimé un nœud et je l'ai reconnecté. Quand j'envoie
    un message vers le nœud en question, il est rejeté car indéchiffrable. »
    Celui qui supprime (D) a oublié sa session à cliquet ; l'autre (O) a gardé la
    sienne et, prioritaire au départage, refuse la session neuve de D.
    Désormais : demande de resynchronisation, réémission rechiffrée, message lu.
    """
    x, y = await _paire(tmp_path, 19520)
    # O garde la priorité au départage (identifiant le plus petit) : le cas qui échouait.
    o, d = (x, y) if x.identity.peer_id < y.identity.peer_id else (y, x)
    nom_o = "bob" if o is y else "alice"
    for k in (o, d):
        await k.start_background()
    await d.connect(nom_o)
    await asyncio.sleep(0.8)
    nom_d = "alice" if nom_o == "bob" else "bob"
    await o.send_text(nom_d, "Bonjour.")                  # O ouvre la session
    await asyncio.sleep(0.5)
    await d.send_text(nom_o, "Bonjour à toi.")
    await asyncio.sleep(0.5)
    o_id = o.identity.peer_id
    d.donnees.effacer_definitivement(o_id)                # D supprime O…
    assert d.ratchets.session(o_id) is None
    peer = d.registry.add(o_id, endpoint=f"127.0.0.1:{o.transport.port}", source="manuel")
    d.registry.set_alias(o_id, nom_o)                     # … puis le rajoute
    peer.authenticated = peer.trusted = True
    d._persist_peer(peer)
    await d.connect(nom_o)
    await asyncio.sleep(0.8)
    assert o.ratchets.session(d.identity.peer_id) is not None, "O a gardé sa session"
    resynchros = []
    o.bus.subscribe("cliquet.resynchro", lambda **kw: resynchros.append(kw))

    await d.send_text(nom_o, "Tu me lis encore ?")        # le message du rapport
    await d.send_text(nom_o, "Allô ?")                    # … et l'insistance qui suivait :
    await d.send_text(nom_o, "Tu es là ?")                # trois messages illisibles = banni
    for _ in range(80):
        await asyncio.sleep(0.1)
        if any("me lis encore" in m.content for m in o.messages.conversation(d.identity.peer_id, 10)):
            break
    assert resynchros and resynchros[0]["demandee"], "O a demandé une resynchronisation"
    assert any("me lis encore" in m.content for m in o.messages.conversation(d.identity.peer_id, 10)), \
        "le message réémis dans une session neuve est lu"
    assert not o.security.reputation.is_banned(d.identity.peer_id)
    # Et la conversation continue dans les deux sens.
    await o.send_text(nom_d, "Oui, parfaitement.")
    await d.send_text(nom_o, "Parfait.")
    await asyncio.sleep(1.0)
    assert any("parfaitement" in m.content for m in d.messages.conversation(o_id, 10))
    assert any(m.content == "Parfait." for m in o.messages.conversation(d.identity.peer_id, 10))
    assert any("Tu es là" in m.content for m in o.messages.conversation(d.identity.peer_id, 10))
    # Rapport 17.10 : « les appels ne passent plus » — conséquence du bannissement.
    entrants = []
    o.bus.subscribe("call.incoming", lambda **kw: entrants.append(kw))
    await d.place_call(nom_o)
    for _ in range(40):
        await asyncio.sleep(0.1)
        if entrants:
            break
    assert entrants, "l'appel sonne chez le correspondant"
    await d.end_call()
    await o.shutdown()
    await d.shutdown()
