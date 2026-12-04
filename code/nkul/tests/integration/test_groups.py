"""
tests/integration/test_groups.py — Cycle complet d'un groupe tribal.

Ce test reproduit le parcours qui échouait : Alice crée un groupe, Bob ne le
trouve nulle part, et rien dans l'interface ne permet de l'inviter. L'invitation
est l'opération décisive — sans elle, le groupe existe chez son créateur et chez
personne d'autre.

    pytest tests/integration/test_groups.py -v
"""

from __future__ import annotations

import asyncio
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from nkul.core.kernel import ConfigManager, Kernel
from nkul.core.protocol.groups import (
    GroupError, generate_totem, totem_entropy_bits,
)

PASS = "phrase-secrete-de-test"


def _config(port: int) -> ConfigManager:
    return ConfigManager({
        "network": {"dht_port": port, "transport_port": port + 1000,
                    "transport_host": "127.0.0.1", "enable_dht": False,
                    "enable_lan_discovery": False, "enable_ipfs_discovery": False,
                    "keepalive_interval": 3600, "stun_servers": []},
        "ipfs": {"enabled": False}, "security": {"pow_difficulty": 1},
    })


async def _paire(tmp_path, port: int):
    alice = Kernel(_config(port), tmp_path / "alice")
    bob = Kernel(_config(port + 2), tmp_path / "bob")
    await alice.boot(PASS)
    await bob.boot(PASS)
    for source, cible, nom in ((alice, bob, "bob"), (bob, alice, "alice")):
        peer = source.registry.add(cible.identity.peer_id,
                                   endpoint=f"127.0.0.1:{cible.transport.port}",
                                   source="manuel")
        peer.authenticated = peer.trusted = True
        source.registry.set_alias(cible.identity.peer_id, nom)
    return alice, bob


# ================================================================ totem engendré

def test_totem_engendre_est_solide_et_dictable():
    totem = generate_totem()
    morceaux = totem.split("-")
    assert len(morceaux) == 4
    assert totem_entropy_bits(totem) == 32
    # Des mots prononçables, non une suite de caractères à épeler.
    assert all(m.isalpha() and 3 <= len(m) <= 12 for m in morceaux)


def test_totems_engendres_tous_differents():
    assert len({generate_totem() for _ in range(200)}) > 190


def test_totem_saisi_a_la_main_non_mesurable():
    assert totem_entropy_bits("monmotdepasse") == 0


# ==================================================== cycle complet à deux nœuds

@pytest.mark.asyncio
async def test_invitation_rend_le_groupe_utilisable(tmp_path):
    """
    Sans invitation, un groupe n'existe que pour son créateur.

    C'est le parcours qui échouait : Alice créait « baobab » et Bob ne pouvait
    le retrouver d'aucune façon.
    """
    alice, bob = await _paire(tmp_path, 18500)
    totem = generate_totem()

    groupe = alice.groups.create_group("baobab", totem)
    alice.groups_repo.save(groupe)
    assert bob.groups.get("baobab") is None, \
        "un groupe ne doit pas apparaître chez un tiers sans invitation"

    # Bob ne peut pas rejoindre, même avec le bon totem, tant qu'il n'a pas la clé.
    with pytest.raises(GroupError):
        bob.groups.join_group("baobab", totem)

    # Alice invite : l'invitation porte la clé scellée pour Bob.
    invitation = alice.groups.build_invite("baobab", bob.identity.peer_id)
    alice.security.prepare_outbound(invitation, alice.identity.signing_key)
    assert await alice.transport.send(f"127.0.0.1:{bob.transport.port}",
                                      invitation.to_bytes())
    await asyncio.sleep(1.2)

    # Un totem erroné reste refusé, sans indication du motif.
    with pytest.raises(GroupError):
        bob.groups.join_group("baobab", generate_totem())

    rejoint = bob.groups.join_group("baobab", totem)
    bob.groups_repo.save(rejoint)
    assert rejoint.group_id == groupe.group_id
    assert bob.groups.get("baobab") is not None

    await alice.shutdown()
    await bob.shutdown()


@pytest.mark.asyncio
async def test_diffusion_apres_adhesion(tmp_path):
    """Une fois le groupe rejoint, les messages circulent dans les deux sens."""
    alice, bob = await _paire(tmp_path, 18510)
    totem = generate_totem()

    groupe = alice.groups.create_group("iroko", totem)
    invitation = alice.groups.build_invite("iroko", bob.identity.peer_id)
    alice.security.prepare_outbound(invitation, alice.identity.signing_key)
    await alice.transport.send(f"127.0.0.1:{bob.transport.port}", invitation.to_bytes())
    await asyncio.sleep(1.0)
    bob.groups.join_group("iroko", totem)

    resultat = await alice.send_group("iroko", "Réunion demain à 10 h.")
    await asyncio.sleep(1.2)
    assert resultat["delivered"] >= 1
    recus = bob.messages.group_history(groupe.group_id, 10)
    assert any("Réunion demain" in m.content for m in recus)

    retour = await bob.send_group("iroko", "Bien noté.")
    await asyncio.sleep(1.2)
    assert retour["delivered"] >= 1
    assert any("Bien noté" in m.content
               for m in alice.messages.group_history(groupe.group_id, 10))

    await alice.shutdown()
    await bob.shutdown()


@pytest.mark.asyncio
async def test_groupe_survit_au_redemarrage(tmp_path):
    """Le groupe et sa clé sont retrouvés après redémarrage des deux nœuds."""
    alice, bob = await _paire(tmp_path, 18520)
    totem = generate_totem()
    groupe = alice.groups.create_group("kapok", totem)
    alice.groups_repo.save(groupe)
    invitation = alice.groups.build_invite("kapok", bob.identity.peer_id)
    alice.security.prepare_outbound(invitation, alice.identity.signing_key)
    await alice.transport.send(f"127.0.0.1:{bob.transport.port}", invitation.to_bytes())
    await asyncio.sleep(1.0)
    bob.groups_repo.save(bob.groups.join_group("kapok", totem))

    await alice.shutdown()
    await bob.shutdown()

    bob2 = Kernel(_config(18524), tmp_path / "bob")
    await bob2.boot(PASS)
    restaure = bob2.groups.get("kapok")
    assert restaure is not None, "le groupe doit être rechargé depuis la base"
    assert restaure.group_key == groupe.group_key, "la clé doit être conservée"
    await bob2.shutdown()


# ============================================================ interface graphique

@pytest.mark.asyncio
async def test_parcours_graphique_complet(tmp_path):
    """
    Le cycle doit être réalisable sans jamais recourir à la console.

    C'était l'essentiel du reproche : créer un groupe était possible, inviter ne
    l'était pas, et rien ne le signalait.
    """
    import os
    os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
    from PyQt5.QtWidgets import QApplication

    from nkul.ui.qt.groups import (
        GroupCreateDialog, GroupInviteDialog, GroupJoinDialog, GroupMembersDialog,
    )
    from nkul.ui.qt.main_window import MainWindow

    application = QApplication.instance() or QApplication([])
    alice, bob = await _paire(tmp_path, 18530)
    fenetre = MainWindow(alice, PASS, {})
    fenetre.show()   # sans affichage, isVisible() est faux pour tout descendant
    QApplication.processEvents()

    # Création : le totem est engendré d'emblée, sans saisie.
    creation = GroupCreateDialog()
    assert creation.totem.valide, "un totem doit être proposé à l'ouverture"
    assert totem_entropy_bits(creation.totem.valeur) == 32
    totem = creation.totem.valeur
    creation.nom.setText("baobab")
    QApplication.processEvents()
    assert creation.confirm.isEnabled()
    creation.close()

    groupe = alice.groups.create_group("baobab", totem)
    alice.groups_repo.save(groupe)
    fenetre.refresh_groups()
    QApplication.processEvents()
    assert fenetre.group_list.count() == 1

    # L'en-tête de conversation de groupe doit proposer inviter et membres.
    fenetre.open_conversation("group", groupe.group_id)
    QApplication.processEvents()
    assert fenetre.group_invite_button.isVisible()
    assert fenetre.group_members_button.isVisible()
    assert not fenetre.connect_button.isVisible()

    # Invitation depuis l'interface.
    invitation = GroupInviteDialog(groupe, alice.registry.all())
    assert bob.identity.peer_id in invitation._cases, \
        "les correspondants non membres doivent être proposés"
    invitation._cases[bob.identity.peer_id].setChecked(True)
    QApplication.processEvents()
    assert invitation.confirm.isEnabled()
    await fenetre._envoyer_invitations(groupe, invitation.selection)
    await asyncio.sleep(1.2)
    invitation.close()

    rejoint = bob.groups.join_group("baobab", totem)
    assert rejoint.group_id == groupe.group_id

    membres = GroupMembersDialog(alice.groups.get("baobab"), alice.registry,
                                 alice.identity.peer_id)
    membres.close()

    adhesion = GroupJoinDialog(["baobab"])
    adhesion.nom.setText("baobab")
    adhesion.totem.champ.setText(totem)
    QApplication.processEvents()
    assert adhesion.confirm.isEnabled()
    adhesion.close()

    fenetre.close()
    await alice.shutdown()
    await bob.shutdown()


@pytest.mark.asyncio
async def test_fil_ordonne_chronologiquement(tmp_path):
    """
    Un message envoyé après un fichier doit s'afficher après lui.

    Les deux natures étaient rendues l'une après l'autre : tous les fichiers se
    retrouvaient en bas du fil, quel que soit leur moment d'envoi.
    """
    import os
    import time

    os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
    from PyQt5.QtWidgets import QApplication

    from nkul.core.transfer.manifest import FileManifest
    from nkul.ui.qt.main_window import MainWindow
    from nkul.ui.qt.widgets import MediaBubble

    application = QApplication.instance() or QApplication([])
    alice, bob = await _paire(tmp_path, 18540)
    fenetre = MainWindow(alice, PASS, {})
    pair = alice.registry.resolve("bob")

    base = int(time.time()) - 600
    alice.messages.save(message_id="m1", peer_id=pair.peer_id, direction="out",
                        msg_type="text", content="avant le fichier",
                        timestamp=base, delivered=True)

    fichier = tmp_path / "releve.pdf"
    fichier.write_bytes(b"%PDF-" + b"0" * 5000)
    manifeste = FileManifest.from_file(fichier)
    manifeste.created_at = base + 100
    alice.transfers.offer(manifeste, pair.peer_id, "out")

    alice.messages.save(message_id="m2", peer_id=pair.peer_id, direction="out",
                        msg_type="text", content="après le fichier",
                        timestamp=base + 200, delivered=True)

    fenetre.open_conversation("peer", pair.peer_id)
    QApplication.processEvents()

    ordre = []
    disposition = fenetre.messages._layout
    for index in range(disposition.count()):
        widget = disposition.itemAt(index).widget()
        if widget is None:
            continue
        if widget.findChildren(MediaBubble):
            ordre.append("fichier")
            continue
        textes = [e.text() for e in widget.findChildren(type(fenetre.conv_title))]
        for texte in textes:
            if "avant le fichier" in texte:
                ordre.append("avant")
            elif "après le fichier" in texte:
                ordre.append("après")

    assert ordre == ["avant", "fichier", "après"], \
        f"ordre affiché incorrect : {ordre}"

    fenetre.close()
    await alice.shutdown()
    await bob.shutdown()


# ================================================ fichiers joints dans un groupe

async def _trio_en_groupe(tmp_path, base):
    """Alice crée un groupe ; Eric et Bob le rejoignent par invitation et totem."""
    def config(port):
        return ConfigManager({
            "network": {"dht_port": port, "transport_port": port + 1000,
                        "transport_host": "127.0.0.1", "enable_dht": False,
                        "enable_lan_discovery": False, "enable_ipfs_discovery": False,
                        "keepalive_interval": 3600, "stun_servers": []},
            "ipfs": {"enabled": False}, "security": {"pow_difficulty": 1}})

    noeuds = {nom: Kernel(config(base + 2 * i), tmp_path / nom)
              for i, nom in enumerate(("alice", "eric", "bob"))}
    for noeud in noeuds.values():
        await noeud.boot(PASS)
        await noeud.start_background()
    for nom, k in noeuds.items():
        for autre, j in noeuds.items():
            if nom != autre:
                k.registry.add(j.identity.peer_id,
                               endpoint=f"127.0.0.1:{j.transport.port}", source="manuel")
                k.registry.set_alias(j.identity.peer_id, autre)
    alice = noeuds["alice"]
    alice.groups.create_group("famille", "TotemAssezLong")
    for membre in ("eric", "bob"):
        invitation = alice.groups.build_invite("famille", noeuds[membre].identity.peer_id)
        alice.security.prepare_outbound(invitation, alice.identity.signing_key)
        await alice.transport.send(f"127.0.0.1:{noeuds[membre].transport.port}",
                                   invitation.to_bytes())
    await asyncio.sleep(0.8)
    for membre in ("eric", "bob"):
        noeuds[membre].groups.join_group("famille", "TotemAssezLong")
    return noeuds, alice.groups.get("famille").group_id


@pytest.mark.asyncio
async def test_fichier_de_groupe_range_dans_le_groupe(tmp_path):
    """
    Non-régression : un fichier joint dans un groupe tombait dans la
    conversation PERSONNELLE de chaque membre avec l'expéditeur.
    """
    import os

    noeuds, gid = await _trio_en_groupe(tmp_path, 18990)
    alice, eric = noeuds["alice"], noeuds["eric"]
    fichier = tmp_path / "photo.jpg"
    fichier.write_bytes(os.urandom(150_000))
    resultat = await alice.send_file_to_group("famille", fichier)
    assert sorted(resultat["proposes"]) == ["bob", "eric"]
    await asyncio.sleep(1.0)

    for nom in ("eric", "bob"):
        k = noeuds[nom]
        recus = [t for t in k.transfers.all() if t.direction == "in"]
        assert recus and recus[0].manifest.groupe_id == gid, f"{nom} : hors du groupe"
        assert [m for m in k.messages.group_history(gid, 10) if m.msg_type == "file"]
        assert not [m for m in k.messages.conversation(alice.identity.peer_id, 10)
                    if m.msg_type == "file"], f"{nom} : trace dans le fil personnel"
    # Chez l'expéditeur, une seule trace pour un envoi à deux membres.
    assert len([m for m in alice.messages.group_history(gid, 10)
                if m.msg_type == "file"]) == 1

    # Accepté, il se télécharge jusqu'au bout.
    transfert = [t for t in eric.transfers.all() if t.direction == "in"][0]
    await eric.respond_to_offer(transfert.transfer_id, True)
    for _ in range(40):
        await asyncio.sleep(0.25)
        if transfert.state == "complet":
            break
    assert transfert.state == "complet"
    for k in noeuds.values():
        await k.shutdown()


@pytest.mark.asyncio
async def test_membre_inconnu_de_la_liste_prouve_son_appartenance(tmp_path):
    """
    Eric ne connaît pas Bob comme membre : seul Alice l'a invité. Un fichier de
    Bob doit pourtant entrer dans le groupe — il prouve détenir la clé —, et
    Eric doit apprendre que Bob en est membre.
    """
    import os

    noeuds, gid = await _trio_en_groupe(tmp_path, 19010)
    eric, bob = noeuds["eric"], noeuds["bob"]
    assert bob.identity.peer_id not in eric.groups.get(gid).members

    bob.groups.get(gid).members.add(eric.identity.peer_id)   # Bob connaît Eric
    fichier = tmp_path / "note.txt"
    fichier.write_bytes(os.urandom(5000))
    await bob.send_file_to_group(gid, fichier)
    await asyncio.sleep(1.0)

    recus = [t for t in eric.transfers.all() if t.direction == "in"]
    assert recus and recus[0].manifest.groupe_id == gid
    assert bob.identity.peer_id in eric.groups.get(gid).members, \
        "Eric doit apprendre que Bob est membre"
    for k in noeuds.values():
        await k.shutdown()


@pytest.mark.asyncio
async def test_intrus_ne_peut_pas_joindre_un_fichier_au_groupe(tmp_path):
    """Sans la clé du groupe, un fichier ne peut pas s'y faire ranger."""
    import os

    from nkul.core.transfer.manifest import FileManifest

    noeuds, gid = await _trio_en_groupe(tmp_path, 19030)
    eric = noeuds["eric"]
    intrus = Kernel(ConfigManager({
        "network": {"dht_port": 19040, "transport_port": 20040,
                    "transport_host": "127.0.0.1", "enable_dht": False,
                    "enable_lan_discovery": False, "enable_ipfs_discovery": False,
                    "keepalive_interval": 3600, "stun_servers": []},
        "ipfs": {"enabled": False}, "security": {"pow_difficulty": 1}}),
        tmp_path / "intrus")
    await intrus.boot(PASS)
    intrus.registry.add(eric.identity.peer_id,
                        endpoint=f"127.0.0.1:{eric.transport.port}", source="manuel")
    intrus.registry.set_alias(eric.identity.peer_id, "eric")

    fichier = tmp_path / "piege.txt"
    fichier.write_bytes(os.urandom(4000))
    # L'intrus annonce le groupe, avec une « preuve » qu'il ne peut que forger.
    original = FileManifest.from_file

    def falsifie(chemin):
        manifeste = original(chemin)
        manifeste.groupe_id = gid
        manifeste.groupe_preuve = os.urandom(64)
        return manifeste

    FileManifest.from_file = staticmethod(falsifie)
    try:
        await intrus.send_file("eric", fichier)
    finally:
        FileManifest.from_file = staticmethod(original)
    await asyncio.sleep(1.0)

    recus = [t for t in eric.transfers.all() if t.direction == "in"]
    assert recus, "l'offre doit arriver — comme envoi personnel"
    assert recus[0].manifest.groupe_id is None, "elle ne doit pas entrer dans le groupe"
    assert intrus.identity.peer_id not in eric.groups.get(gid).members
    assert not [m for m in eric.messages.group_history(gid, 10) if m.msg_type == "file"]
    await intrus.shutdown()
    for k in noeuds.values():
        await k.shutdown()


@pytest.mark.asyncio
async def test_message_vocal_dans_un_groupe(tmp_path):
    """
    Rapport du 06/11 : « je n'arrive pas à envoyer de message vocal dans un
    groupe. Même chose pour les messages vidéo. »
    """
    pytest.importorskip("av")
    from test_calls import _FauxMicro
    from nkul.core.media import messages_media

    noeuds, gid = await _trio_en_groupe(tmp_path, 19030)
    alice, eric = noeuds["alice"], noeuds["eric"]
    for k in noeuds.values():                 # proches authentifiés : vocal accepté d'office
        for p in k.registry.all():
            p.authenticated = p.trusted = True
            k._persist_peer(p)
    chemin = tmp_path / "vocal.ogg"
    enregistreur = messages_media.EnregistreurVocal(chemin, source=_FauxMicro(440))
    enregistreur.demarrer()
    await asyncio.sleep(1.5)
    enregistreur.arreter()
    bilan = await alice.envoyer_message_media_groupe("famille", chemin, "vocal")
    assert sorted(bilan["proposes"]) == ["bob", "eric"]
    for _ in range(40):
        await asyncio.sleep(0.25)
        recus = [t for t in eric.transfers.all() if t.direction == "in"]
        if recus and recus[0].state == "complet":
            break
    recu = recus[0]
    assert recu.state == "complet", "accepté d'office, comme un vocal personnel"
    assert recu.manifest.groupe_id == gid and recu.manifest.nature == "vocal"
    trace = [m for m in eric.messages.group_history(gid, 10) if m.msg_type == "file"]
    assert trace and trace[0].nature == "vocal" and trace[0].content.startswith("[message vocal]")
    assert [m for m in alice.messages.group_history(gid, 10) if m.nature == "vocal"]
    # Après un redémarrage, le vocal reste un vocal, et reste DANS le groupe.
    recharge = {t.transfer_id: t for t in eric.transfers.repo.all()}[recu.transfer_id]
    assert recharge.manifest.groupe_id == gid and recharge.manifest.nature == "vocal"
    for k in noeuds.values():
        await k.shutdown()
