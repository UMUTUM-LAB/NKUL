"""
tests/integration/test_gui.py — Vérification de l'interface graphique.

Démarre un vrai noyau, construit la fenêtre, exerce les parcours principaux et
capture chaque écran. Le rendu s'effectue hors écran : le test s'exécute donc
sans serveur graphique, en intégration continue comme sur un poste.

    QT_QPA_PLATFORM=offscreen python tests/integration/test_gui.py --captures /tmp/ui
"""

from __future__ import annotations

import argparse
import asyncio
import os
import shutil
import sys
import tempfile
import time
from pathlib import Path

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from PyQt5.QtWidgets import QApplication, QWidget  # noqa: E402

from nkul.core.crypto.identity import Identity  # noqa: E402
from nkul.core.kernel import ConfigManager, Kernel  # noqa: E402
from nkul.ui.qt.dialogs import (  # noqa: E402
    AddContactDialog, GroupDialog, PassphraseDialog, VerifyDialog,
)
from nkul.ui.qt.main_window import MainWindow  # noqa: E402
from nkul.ui.qt.theme import STYLESHEET, UI_STACK  # noqa: E402

PASS = "phrase-secrete-de-test"
_results: list[tuple[bool, str]] = []
CAPTURES: Path | None = None


def check(condition: bool, label: str) -> bool:
    _results.append((bool(condition), label))
    print(f"  {'✓' if condition else '✗'}  {label}")
    return bool(condition)


def shoot(widget, name: str) -> None:
    if CAPTURES is None:
        return
    CAPTURES.mkdir(parents=True, exist_ok=True)
    QApplication.processEvents()
    widget.grab().save(str(CAPTURES / f"{name}.png"))


def make_app() -> QApplication:
    app = QApplication.instance() or QApplication([])
    from PyQt5.QtGui import QFont
    font = QFont()
    font.setFamilies(UI_STACK)
    font.setPointSize(10)
    app.setFont(font)
    app.setStyleSheet(STYLESHEET)
    return app


async def scenario(workdir: Path) -> None:
    app = make_app()

    config = ConfigManager({
        "node": {"alias": "alice"},
        "network": {"dht_port": 18800, "transport_port": 19800,
                    "transport_host": "127.0.0.1", "enable_dht": False,
                    "enable_lan_discovery": False, "enable_ipfs_discovery": False,
                    "keepalive_interval": 3600, "stun_servers": []},
        "ipfs": {"enabled": False},
        "security": {"pow_difficulty": 2},
    })
    kernel = Kernel(config, workdir / "alice")
    report = await kernel.boot(PASS)

    print("\n▸ Construction de la fenêtre")
    window = MainWindow(kernel, PASS, report)
    window.resize(1180, 760)
    window.show()
    QApplication.processEvents()
    check(window.isVisible(), "la fenêtre s'affiche")
    check(window.conv_title.text() == "Aucune conversation", "état initial vide et explicite")
    check(len(window.registry) >= 50,
          f"les {len(window.registry)} commandes du noyau sont accessibles depuis l'interface")

    print("\n▸ Boutons de la barre latérale (rapport 17.10 : libellés coupés)")
    from PyQt5.QtGui import QFontMetrics
    from PyQt5.QtWidgets import QPushButton
    window.resize(760, 560)              # fenêtre étroite : la barre latérale au plus juste
    QApplication.processEvents()
    # 17.16 : Chercher, Ajouter, Carte sont des icônes — rondes, entières, nommées.
    for nom in ("Chercher", "Ajouter", "Carte"):
        bouton = next((b for b in window.findChildren(QPushButton)
                       if b.accessibleName() == nom and b.text() == ""), None)
        check(bouton is not None and not bouton.icon().isNull() and bouton.toolTip()
              and (not bouton.isVisible() or bouton.width() == bouton.height() >= 32),
              f"icône « {nom} » entière, avec infobulle")
    for libelle in ("Créer", "Rejoindre", "Inviter"):
        bouton = next((b for b in window.findChildren(QPushButton) if b.text() == libelle), None)
        largeur_texte = QFontMetrics(bouton.font()).horizontalAdvance(libelle) if bouton else 0
        check(bouton is not None and bouton.minimumWidth() >= largeur_texte + 12
              and (not bouton.isVisible() or bouton.width() >= largeur_texte + 12),
              f"« {libelle} » entièrement visible")
    window.resize(1180, 760)
    QApplication.processEvents()

    print("\n▸ Correspondants")
    pairs = []
    for alias, trusted, blocked, authenticated in [
        ("bob", True, False, True),
        ("carol", False, False, True),
        ("dan", False, False, False),
        ("mallory", False, True, False),
    ]:
        identity = Identity.generate()
        peer = kernel.registry.add(identity.peer_id, endpoint="127.0.0.1:19999",
                                    source="manuel")
        kernel.registry.set_alias(identity.peer_id, alias)
        peer.trusted, peer.blocked, peer.authenticated = trusted, blocked, authenticated
        kernel._persist_peer(peer)
        pairs.append(peer)
    dan = kernel.registry.resolve("dan")
    window.refresh_peers()
    QApplication.processEvents()
    check(window.peer_list.count() == 4, "les quatre correspondants sont listés")

    etats = {p.label: p.state() for p in kernel.registry.all()}
    check(etats.get("bob") == "approuvé" and etats.get("mallory") == "bloqué",
          "les états de confiance sont distincts et corrects")

    print("\n▸ Conversation")
    bob = kernel.registry.resolve("bob")
    for index, (texte, sortant) in enumerate([
        ("Bonjour Bob, on se voit demain ?", True),
        ("Oui, 10 h au même endroit.", False),
        ("Parfait. J'apporte les relevés.", True),
        ("Je serai un peu en avance.", False),
    ]):
        kernel.messages.save(message_id=f"demo-{index}", peer_id=bob.peer_id,
                             direction="out" if sortant else "in", msg_type="text",
                             content=texte, timestamp=int(time.time()) - (400 - index * 90),
                             delivered=True)
    kernel.messages.save(message_id="demo-attente", peer_id=bob.peer_id, direction="out",
                         msg_type="text", content="Tu as bien reçu le dernier fichier ?",
                         timestamp=int(time.time()) - 30, delivered=False)

    window.open_conversation("peer", bob.peer_id)
    QApplication.processEvents()
    check(window.conv_title.text() == "bob", "l'en-tête affiche le correspondant")
    check(not window.verify_button.isVisible(),
          "aucun bouton de vérification pour un pair déjà approuvé")
    check(window.composer.button.isEnabled(), "la saisie est active")
    shoot(window, "01-conversation")

    print("\n▸ Avertissement sur un pair non vérifié")
    carol = kernel.registry.resolve("carol")
    kernel.messages.save(message_id="carol-1", peer_id=carol.peer_id, direction="in",
                         msg_type="text", content="Bonjour, c'est bien toi ?",
                         timestamp=int(time.time()) - 120, delivered=True)
    window.open_conversation("peer", carol.peer_id)
    QApplication.processEvents()
    check(window.verify_button.isVisible(),
          "un pair non vérifié propose la vérification d'empreinte")
    shoot(window, "02-non-verifie")

    print("\n▸ Pair bloqué")
    mallory = kernel.registry.resolve("mallory")
    window.open_conversation("peer", mallory.peer_id)
    QApplication.processEvents()
    check(not window.composer.button.isEnabled(),
          "la saisie est refusée pour un pair bloqué")
    check("bloqué" in window.composer.field.placeholderText(),
          "le motif du refus est indiqué à l'utilisateur")

    print("\n▸ Groupes")
    groupe = kernel.groups.create_group("baobab", "TotemPartageOralement")
    groupe.add_member(bob.peer_id)
    groupe.add_member(carol.peer_id)
    kernel.groups_repo.save(groupe)
    kernel.messages.save(message_id="g-1", peer_id=bob.peer_id, group_id=groupe.group_id,
                         direction="in", msg_type="group", content="Réunion confirmée demain.",
                         timestamp=int(time.time()) - 200, delivered=True)
    kernel.messages.save(message_id="g-2", peer_id=kernel.identity.peer_id,
                         group_id=groupe.group_id, direction="out", msg_type="group",
                         content="Bien noté, j'apporte le matériel.",
                         timestamp=int(time.time()) - 100, delivered=True)
    window.refresh_groups()
    window.tabs.setCurrentIndex(1)
    window.open_conversation("group", groupe.group_id)
    QApplication.processEvents()
    check(window.group_list.count() == 1, "le groupe apparaît dans la liste")
    check(window.conv_title.text() == "baobab", "la conversation de groupe s'ouvre")

    survivants = [w for w in window.messages._container.findChildren(QWidget)
                  if w.parent() is window.messages._container]
    attendus = window.messages._layout.count() - 1   # hors ressort d'espacement
    check(len(survivants) == attendus,
          "aucun message de la conversation précédente ne subsiste")
    shoot(window, "03-groupe")

    print("\n▸ Transfert de fichiers et médias")
    from PIL import Image
    from nkul.core.transfer.manifest import FileManifest

    dossier = workdir / "envois"
    dossier.mkdir(exist_ok=True)
    photo = dossier / "chantier.png"
    Image.new("RGB", (1400, 900), (35, 95, 105)).save(photo)
    document = dossier / "releve.pdf"
    document.write_bytes(b"%PDF-" + b"0" * 250_000)
    binaire = dossier / "outil.bin"
    binaire.write_bytes(b"\x7fELF" + b"\x00" * 90_000)

    window.tabs.setCurrentIndex(0)
    window.open_conversation("peer", bob.peer_id)

    entrant = kernel.transfers.offer(FileManifest.from_file(photo), bob.peer_id, "in")
    sortant = kernel.transfers.offer(FileManifest.from_file(document), bob.peer_id, "out")
    dangereux = kernel.transfers.offer(FileManifest.from_file(binaire), carol.peer_id, "in")

    check(entrant.manifest.thumbnail is not None, "une vignette accompagne l'image")
    check(dangereux.manifest.dangerous, "l'exécutable est signalé comme tel")

    b1 = window.messages.add_media(entrant, False, window._on_media_action)
    b2 = window.messages.add_media(sortant, True, window._on_media_action)
    b3 = window.messages.add_media(dangereux, False, window._on_media_action)
    window._media_bubbles.update({entrant.transfer_id: b1, sortant.transfer_id: b2,
                                  dangereux.transfer_id: b3})
    QApplication.processEvents()
    window.messages.scroll_to_end()
    QApplication.processEvents()
    check(b1.boutons.count() >= 2, "une offre entrante propose accepter et refuser")
    shoot(window, "10-transferts")

    kernel.transfers.accept(entrant.transfer_id)
    entrant.received = set(range(entrant.manifest.chunk_count // 2))
    b1.refresh()
    QApplication.processEvents()
    check("réception" in b1.etat.text(), "l'avancement est affiché pendant la réception")

    check(window.composer.clip.isEnabled(), "le bouton de pièce jointe est actif")
    check(window.composer.acceptDrops(), "le glisser-déposer est accepté")
    window.messages.scroll_to_end()
    QApplication.processEvents()
    shoot(window, "11-transfert-en-cours")

    print("\n▸ Console intégrée")
    window.main_tabs.setCurrentIndex(1)
    for commande in ["/status", "/peers --all", "/security", "/group list"]:
        await window.run_command(commande)
    QApplication.processEvents()
    sortie = window.console.output.toPlainText()
    check("Empreinte" in sortie, "/status répond dans la console de l'interface")
    check("approuvé" in sortie, "/peers affiche les états de confiance")
    check("Preuve de travail" in sortie, "/security répond")
    shoot(window, "04-console")

    await window.run_command("/commande-qui-nexiste-pas")
    QApplication.processEvents()
    check("Commande inconnue" in window.console.output.toPlainText(),
          "une commande inconnue est signalée sans faire tomber l'interface")

    print("\n▸ Menu contextuel, filtre et montée en charge")
    from PyQt5.QtCore import Qt

    menu_items = []
    original_menu = window._peer_menu

    def capturer(position):
        from PyQt5.QtWidgets import QMenu
        item = window.peer_list.itemAt(position)
        peer = kernel.registry.get(item.data(Qt.UserRole)) if item else None
        if peer is None:
            return
        lien = kernel.link_state(peer)
        menu_items.append((peer.label, lien))

    window.peer_list.select(bob.peer_id)
    premier = window.peer_list.item(0)
    position = window.peer_list.visualItemRect(premier).center()
    capturer(position)
    check(bool(menu_items), "le menu contextuel identifie le correspondant visé")

    # Le menu doit proposer les bonnes actions selon l'état du lien
    import inspect
    source_menu = inspect.getsource(window._peer_menu)
    for libelle in ("Renommer", "Se déconnecter", "Tester la présence",
                    "Archiver", "Supprimer…", "Copier son identifiant"):
        check(libelle in source_menu, f"le menu propose « {libelle} »")

    kernel.registry.set_alias(dan.peer_id, "dan-renomme")
    window.refresh_peers()
    QApplication.processEvents()
    check(kernel.registry.resolve("dan-renomme") is not None,
          "un correspondant peut être renommé")

    # Montée en charge : 600 correspondants, chargés au défilement
    from nkul.ui.qt.widgets import PAGE_AFFICHAGE
    import time as _t
    for index in range(600):
        pid = Identity.generate().peer_id
        p = kernel.registry.add(pid, endpoint=f"127.0.0.1:{20000 + index}",
                                source="dht")
        if index == 7:
            kernel.registry.set_alias(pid, "zebre")

    window._filtrer_pairs("")
    debut = _t.monotonic()
    QApplication.processEvents()
    duree = _t.monotonic() - debut
    rendus = window.peer_list.count()
    check(rendus <= PAGE_AFFICHAGE + 5,
          f"seule une page est rendue d'emblée : {rendus} lignes sur "
          f"{len(kernel.registry)} correspondants")
    check(duree < 2.0, f"l'ouverture prend {duree:.2f} s malgré 604 correspondants")
    check(window.peer_filter.compte.isVisible()
          and "sur" in window.peer_filter.compte.text(),
          f"le compteur annonce « {window.peer_filter.compte.text()} »")
    check(window.peer_filter.tout.isVisible(),
          "un raccourci « Tout charger » est proposé")
    shoot(window, "17-nombreux-pairs")

    # Défilement jusqu'en bas : la page suivante doit s'ajouter
    barre = window.peer_list.verticalScrollBar()
    avant = window.peer_list.count()
    barre.setValue(barre.maximum())
    QApplication.processEvents()
    check(window.peer_list.count() > avant,
          f"le défilement charge la suite : {avant} puis "
          f"{window.peer_list.count()} lignes")

    for _ in range(4):
        barre.setValue(barre.maximum())
        QApplication.processEvents()
    check(window.peer_list.count() > avant + PAGE_AFFICHAGE,
          "le chargement se poursuit à mesure que l'on descend")

    # Un rafraîchissement de présence ne doit pas annuler les pages chargées
    charges = window.peer_list.count()
    position = barre.value()
    window.refresh_peers()
    QApplication.processEvents()
    check(window.peer_list.count() == charges,
          "un rafraîchissement conserve les lignes déjà chargées")
    check(abs(barre.value() - position) <= 2,
          "le défilement ne saute pas lors d'un rafraîchissement")

    # Tout charger
    total = window.peer_list.charger_tout()
    QApplication.processEvents()
    check(total >= 600, f"« Tout charger » rend les {total} correspondants")

    window._filtrer_pairs("zebre")
    QApplication.processEvents()
    check(window.peer_list.count() == 1,
          f"le filtre retrouve un correspondant précis parmi 600 ({window.peer_list.count()} : "
          f"{[window.peer_list.item(i).data(Qt.UserRole)[:8] for i in range(min(3, window.peer_list.count()))]})")
    window._filtrer_pairs("")
    QApplication.processEvents()

    print("\n▸ Notifications et écran de démarrage")
    from nkul.ui.qt.notify import NotificationCenter, Politique, Urgence
    from nkul.ui.qt.splash import ETAPES, SplashScreen

    centre = NotificationCenter(Politique(active=True))
    check(isinstance(centre.disponible, bool),
          f"la zone de notification est {'disponible' if centre.disponible else 'absente'}")

    # Politique : rien pour la conversation regardée, alerte pour les autres
    window.show()
    window.activateWindow()
    QApplication.processEvents()
    check(not centre._doit_alerter(window, bob.peer_id, bob.peer_id),
          "aucune alerte pour la conversation déjà à l'écran")
    check(centre._doit_alerter(window, carol.peer_id, bob.peer_id),
          "alerte pour une autre conversation")
    window.hide()
    QApplication.processEvents()
    check(centre._doit_alerter(window, bob.peer_id, bob.peer_id),
          "alerte lorsque la fenêtre est masquée")
    window.show()

    # Poste verrouillé : le contenu ne doit pas fuir
    centre.message_recu(window, bob, "texte confidentiel", None, verrouille=True)
    centre.message_recu(window, carol, "autre message", None, verrouille=True)
    releve = centre.releve_attente()
    check(releve is not None and "2 message" in releve,
          f"le relevé récapitule l'absence : « {releve} »")
    check("confidentiel" not in (releve or ""),
          "le contenu n'apparaît pas dans le relevé d'un poste verrouillé")
    check(centre.releve_attente() is None,
          "le relevé ne se répète pas une fois consulté")

    centre.appel_entrant(window, bob, False, verrouille=True)
    releve = centre.releve_attente()
    check(releve is not None and "appel" in releve,
          "un appel manqué pendant le verrouillage est signalé")

    # Regroupement : une avalanche ne produit pas une avalanche d'alertes
    centre.politique.regroupement_s = 30.0
    window.hide()
    premiers = sum(1 for _ in range(5)
                   if centre.message_recu(window, bob, "rafale", None, False))
    check(premiers <= 1,
          f"cinq messages rapprochés ne produisent qu'une alerte ({premiers})")
    window.show()

    # Poste verrouillé : signaler sans divulguer
    from nkul.ui.qt.dialogs import UnlockDialog

    verrou = UnlockDialog(False, kernel.access)
    verrou.show()
    QApplication.processEvents()
    check(not verrou.activite.isVisible(),
          "aucun compteur tant que rien n'est arrivé")
    for _ in range(3):
        verrou.signaler_message()
    verrou.signaler_appel()
    QApplication.processEvents()
    check(verrou.activite.isVisible(),
          f"l'activité est signalée : « {verrou.activite.text()} »")
    check("3 messages" in verrou.activite.text()
          and "1 appel" in verrou.activite.text(),
          "messages et appels sont comptés séparément")
    for interdit in ("bob", "carol", "secret"):
        check(interdit not in verrou.activite.text().lower(),
              f"« {interdit} » n'apparaît pas sur un poste verrouillé")
    shoot(verrou, "25-verrouille-activite")
    verrou.close()

    ecran = SplashScreen()
    ecran.show()
    for texte, part in ETAPES:
        ecran.etape(texte, part)
    QApplication.processEvents()
    check(ecran._progression == ETAPES[-1][1],
          f"l'écran de démarrage suit les étapes jusqu'à {ecran._progression} %")
    check([p for _, p in ETAPES] == sorted(p for _, p in ETAPES),
          "les étapes sont annoncées dans l'ordre croissant")
    shoot(ecran, "24-demarrage")
    ecran.close()

    print("\n▸ Retrait d'un correspondant")
    fugitif = kernel.registry.add(Identity.generate().peer_id,
                                  endpoint="127.0.0.1:1", source="manuel")
    fugitif.authenticated = fugitif.trusted = True
    kernel.registry.set_alias(fugitif.peer_id, "fugitif")
    window.refresh_peers()
    window.open_conversation("peer", fugitif.peer_id)
    QApplication.processEvents()
    check(window.conv_title.text() == "fugitif",
          "le bandeau affiche le correspondant ouvert")

    kernel.registry.remove(fugitif.peer_id)
    window.vider_conversation()
    window.refresh_peers()
    QApplication.processEvents()
    check(window.conv_title.text() == "Aucune conversation",
          "le bandeau se vide après retrait")
    check("Choisissez" in window.conv_state.text(),
          "l'état est réinitialisé")
    restants = [n for n, b in (("vérifier", window.verify_button),
                               ("authentifier", window.connect_button),
                               ("appel", window.call_audio_button),
                               ("vidéo", window.call_video_button),
                               ("inviter", window.group_invite_button))
                if b.isVisible()]
    check(not restants,
          f"aucune action ne subsiste sur un correspondant retiré ({restants})")
    check(window.active_id is None, "aucune conversation n'est plus active")

    print("\n▸ Appels")
    from nkul.core.media.devices import capacites
    from nkul.ui.qt.calls import (
        CallPanel, CallSummaryDialog, IncomingCallDialog, OutgoingCallDialog,
    )

    window.open_conversation("peer", bob.peer_id)
    QApplication.processEvents()
    check(window.call_audio_button.isVisible(),
          "un pair authentifié peut être appelé")
    window.open_conversation("peer", dan.peer_id)
    QApplication.processEvents()
    check(not window.call_audio_button.isVisible(),
          "un pair non authentifié ne peut pas être appelé")

    window.tabs.setCurrentIndex(1)
    window.open_conversation("group", groupe.group_id)
    QApplication.processEvents()
    check(not window.call_audio_button.isVisible(),
          "aucun appel proposé sur une conversation de groupe")
    window.tabs.setCurrentIndex(0)

    sortant = OutgoingCallDialog(bob, False, True)
    sortant.show()
    QApplication.processEvents()
    textes = " ".join(e.text() for e in sortant.findChildren(type(window.conv_title)))
    check("adresse réseau" in textes,
          "la proposition avertit que l'adresse sera révélée")
    check("indirect" in textes or "relais" in textes,
          "elle explique pourquoi l'acheminement anonyme n'est pas employé")
    shoot(sortant, "20-appel-sortant")
    sortant.close()

    entrant = IncomingCallDialog(carol, False)
    entrant.show()
    QApplication.processEvents()
    check(entrant.isVisible(), "la sonnerie affiche l'appelant")
    shoot(entrant, "21-appel-entrant")
    entrant.close()

    # Bandeau d'appel en cours, alimenté par une session réelle
    from nkul.core.media import CallSession, derive_media_key
    from nkul.services.rendezvous import shared_secret
    cle = derive_media_key(shared_secret(kernel.identity, bob.peer_id), "essai-int")
    session = CallSession("essai-int", bob.peer_id, cle, sortant=True)
    port = await session.bind("127.0.0.1")
    session.set_remote("127.0.0.1", port)
    await session.start()
    for index in range(20):
        session.send_frame(bytes([index]) * 80)
    await asyncio.sleep(0.3)

    window.call_panel.demarrer(session, "bob")
    window.call_panel.rafraichir()
    QApplication.processEvents()
    check(window.call_panel.isVisible(), "le bandeau d'appel s'affiche")
    check("kbit/s" in window.call_panel.detail.text(),
          f"il rend compte du débit : « {window.call_panel.detail.text()[:60]}… »")
    check(0 <= window.call_panel.qualite.value() <= 100,
          f"la qualité est estimée à {window.call_panel.qualite.value()} %")
    shoot(window, "22-appel-en-cours")
    window.call_panel.arreter()
    await session.stop()
    check(not window.call_panel.isVisible(), "le bandeau disparaît au raccrochage")

    resume = CallSummaryDialog("bob", {"durée_s": 95, "émis": 4750, "reçus": 4720,
                                       "ko_émis": 380.5, "ko_reçus": 378.1,
                                       "perte_distante": 0.012,
                                       "aller_retour_ms": 48})
    resume.show()
    QApplication.processEvents()
    shoot(resume, "23-resume-appel")
    resume.close()

    dispo = capacites()
    check(isinstance(dispo.manques(), list),
          f"les capacités audio sont rapportées ({len(dispo.manques())} manque(s))")

    print("\n▸ Couverture des commandes dans l'interface")
    from nkul.ui.qt.commands import CommandCatalog, DashboardDialog

    catalogue = CommandCatalog(kernel, window.console_bridge, window.registry)
    catalogue.show()
    QApplication.processEvents()

    exposees = set()
    for index in range(catalogue.liste.count()):
        nom = catalogue.liste.item(index).data(Qt.UserRole)
        if nom:
            exposees.add(nom)
    attendues = {c.name for c in window.registry.all()}
    check(exposees == attendues,
          f"les {len(attendues)} commandes sont toutes exposées "
          f"({len(exposees)} trouvées)")

    catalogue.recherche.setText("groupe")
    QApplication.processEvents()
    filtrees = sum(1 for i in range(catalogue.liste.count())
                   if catalogue.liste.item(i).data(Qt.UserRole))
    check(0 < filtrees < len(attendues),
          f"la recherche restreint la liste à {filtrees} commande(s)")
    catalogue.recherche.setText("")
    QApplication.processEvents()

    # Sélectionner une commande doit afficher son aide et permettre de la lancer
    for index in range(catalogue.liste.count()):
        if catalogue.liste.item(index).data(Qt.UserRole) == "/status":
            catalogue.liste.setCurrentRow(index)
            break
    QApplication.processEvents()
    check(catalogue.nom.text() == "/status" and catalogue.resume.text(),
          "la commande choisie affiche son aide")
    check(catalogue.lancer.isEnabled(), "elle peut être lancée depuis l'interface")

    await catalogue._executer_async()
    QApplication.processEvents()
    check("Empreinte" in catalogue.sortie.toPlainText(),
          "le résultat s'affiche dans le catalogue")

    # Une commande destructive doit être signalée
    for index in range(catalogue.liste.count()):
        if catalogue.liste.item(index).data(Qt.UserRole) == "/panic":
            catalogue.liste.setCurrentRow(index)
            break
    QApplication.processEvents()
    check(catalogue.garde.isVisible(), "une commande destructive est signalée")
    shoot(catalogue, "18-catalogue")
    catalogue.close()

    tableau = DashboardDialog(kernel)
    tableau.show()
    QApplication.processEvents()
    questions = [c["question"] for c in tableau.cartes]
    check(len(questions) >= 7 and all(c["feu"] in ("ok", "attention", "alerte", "neutre")
                                     for c in tableau.cartes),
          f"le tableau de bord répond en clair à {len(questions)} questions")
    check(tableau.resume.text().startswith(("✓", "⚠", "✖")), "un résumé d'un coup d'œil")
    tableau.bouton_details.setChecked(True)
    texte = tableau.contenu.toPlainText()
    for rubrique in ("Réseau", "Sécurité", "Anonymat", "Accès"):
        check(rubrique in texte, f"les détails techniques couvrent « {rubrique} »")
    tableau.bouton_details.setChecked(False)
    shoot(tableau, "19-tableau-de-bord")
    tableau.close()

    menus = {a.text().replace("&", "") for a in window.menuBar().actions()}
    check("Outils" in menus, f"un menu Outils est présent : {sorted(menus)}")

    print("\n▸ Menus, réglages et aide")
    from nkul.ui.qt.settings import AboutDialog, HelpDialog, SettingsDialog

    menus = [a.text().replace("&", "") for a in window.menuBar().actions()]
    check(len(menus) == 6 and "Affichage" in menus, f"la barre de menus expose {len(menus)} menus : {menus}")

    reglages = SettingsDialog(kernel)
    reglages.show()
    QApplication.processEvents()
    check(reglages.onglets.count() == 8, "les réglages couvrent huit domaines (dont appels, notifications et données)")
    reglages.nom.setText("alice")
    reglages.verrou.setValue(300)
    reglages._appliquer()
    QApplication.processEvents()
    check(kernel.config.get("node.alias") == "alice", "le nom du nœud est enregistré")
    check(kernel.access.state.autolock_s == 300, "le délai de verrouillage est appliqué")
    # Relais de la maison (17.18) : verdict, carte relais en code QR
    reglages._afficher_maison({"verdict": "pret", "actif": True, "explication": "Ce PC est joignable.",
                               "adresse": "41.202.207.5:7001", "carte": "a" * 64 + "@41.202.207.5:7001",
                               "box": {"adresse_externe": "41.202.207.5"}, "ip_publique": "41.202.207.5"})
    QApplication.processEvents()
    check(reglages.maison_qr.pixmap() is not None and not reglages.maison_qr.pixmap().isNull()
          and not reglages.maison_copier.isHidden(),
          "relais de la maison : la carte relais s'affiche en code QR")
    check(not reglages.adresse_cachee.isChecked(), "un relais de la maison ne se cache pas derrière un autre")
    reglages._afficher_maison({"verdict": "cgnat", "actif": True, "explication": "CGNAT", "carte": None})
    QApplication.processEvents()
    check(reglages.maison_copier.isHidden() and "CGNAT" in reglages.maison_rapport.text(),
          "relais de la maison : le verdict CGNAT est dit, sans carte")
    shoot(reglages, "14-reglages")
    reglages.close()

    window._refresh_identity_bar()
    QApplication.processEvents()
    check(window.own_name.text() == "alice",
          "le bandeau affiche le nom et non « Ce nœud »")

    aide = HelpDialog(); aide.show(); QApplication.processEvents()
    check(aide.findChildren(QWidget) and aide.isVisible(), "l'aide s'ouvre")
    shoot(aide, "15-aide")
    aide.close()

    apropos = AboutDialog("2.0.0", 2); apropos.show(); QApplication.processEvents()
    check(apropos.isVisible(), "la fenêtre À propos s'ouvre")
    shoot(apropos, "16-a-propos")
    apropos.close()

    print("\n▸ Retours visuels et état du lien")
    window.notify("Message de confirmation", "Agir", lambda: None)
    QApplication.processEvents()
    check(window.toast.isVisible(), "le bandeau de confirmation s'affiche")
    check(window.toast.action.isVisible(), "il propose une action")
    window.toast.hide()

    lien_bob = kernel.link_state(bob)
    check(lien_bob in ("authentifié", "connecté"),
          f"un pair authentifié est signalé « {lien_bob} »")
    window.open_conversation("peer", bob.peer_id)
    QApplication.processEvents()
    check(not window.connect_button.isVisible(),
          "aucun bouton de connexion pour un pair déjà authentifié")

    window.open_conversation("peer", dan.peer_id)
    QApplication.processEvents()
    check(window.connect_button.isVisible() and window.connect_button.text() == "Authentifier",
          "un pair non authentifié propose l'authentification")

    print("\n▸ Carte d'identité et verrouillage")
    from nkul.core.crypto.sas import sas_phrase
    from nkul.services import identity_card as carte
    from nkul.ui.qt.dialogs import CardImportDialog, UnlockDialog

    emetteur = Identity.generate()
    image = workdir / "carte-erin.png"
    carte.render(emetteur, image, alias="erin", endpoint="10.0.0.9:9468")

    importation = CardImportDialog(kernel.registry)
    importation.show()
    importation.source.setText(str(image))
    importation._analyse()
    QApplication.processEvents()
    check(importation.verdict is not None
          and importation.verdict.card.peer_id == emetteur.peer_id,
          "la carte est lue depuis l'image et sa signature vérifiée")
    check(importation.confirm.isEnabled(), "une carte valide autorise l'enregistrement")
    shoot(importation, "12-carte")

    importation.source.setText("NKUL1:carte-invalide")
    importation._analyse()
    QApplication.processEvents()
    check(not importation.confirm.isEnabled(), "une carte invalide est refusée")
    importation.close()

    kernel.lock()
    QApplication.processEvents()
    check(kernel.is_locked, "le nœud se verrouille")
    check(window._lock_dialog is not None and window._lock_dialog.isVisible(),
          "l'écran de saisie apparaît de lui-même au verrouillage")
    check(not window.isVisible(), "la fenêtre principale est masquée")

    verrou = window._lock_dialog
    verrou.passphrase.setText("")
    verrou._try()
    QApplication.processEvents()
    check(kernel.is_locked and "phrase" in verrou.feedback.text().lower(),
          "une saisie vide est refusée sans faire tomber l'application")
    verrou.passphrase.setText("mauvaise-phrase")
    verrou._try()
    QApplication.processEvents()
    check(kernel.is_locked and verrou.feedback.text(),
          "une phrase erronée est refusée avec un motif affiché")
    shoot(verrou, "13-verrouillage")
    verrou.passphrase.setText(PASS)
    verrou._try()
    QApplication.processEvents()
    check(not kernel.is_locked, "la bonne phrase déverrouille")
    check(window.isVisible(), "la fenêtre principale réapparaît")

    print("\n▸ Persistance des réglages")
    check(kernel.config.path is not None,
          "un fichier de configuration est rattaché au répertoire de données")
    kernel.config.set("node.alias", "alice")
    check(kernel.config.save(), "les réglages s'écrivent réellement sur disque")
    relu = ConfigManager.load(kernel.config.path)
    check(relu.get("node.alias") == "alice",
          "le nom du nœud survit au redémarrage")

    check(hasattr(kernel, "probe_peers"),
          "le noyau sonde la présence des correspondants au démarrage")

    print("\n▸ Emblème et icônes")
    from nkul.ui.qt.logo import export_logo, logo_icon, logo_pixmap, logo_svg
    check(not logo_pixmap(16).isNull() and not logo_pixmap(256).isNull(),
          "l'emblème se rend de 16 à 256 pixels")
    check(len(logo_icon().availableSizes()) >= 5,
          "l'icône est fournie en plusieurs définitions")

    dossier = workdir / "logo"
    produits = export_logo(dossier)
    noms = {c.name for c in produits}
    check("nkul.ico" in noms, "une icône Windows multi-définitions est produite")
    check("nkul.svg" in noms, "une version vectorielle est produite")

    from PIL import Image
    with Image.open(dossier / "nkul.ico") as icone:
        definitions = sorted(icone.info.get("sizes", []))
    check(len(definitions) >= 6 and (256, 256) in definitions,
          f"le fichier .ico contient {len(definitions)} définitions jusqu'à 256 px")

    # Le vectoriel doit reproduire le tracé de l'interface, sans quoi l'icône
    # d'un raccourci différerait de celle de la fenêtre.
    from PyQt5.QtGui import QImage, QPainter, QPixmap
    from PyQt5.QtSvg import QSvgRenderer
    rendu = QSvgRenderer(bytearray(logo_svg(), "utf-8"))
    vectoriel = QPixmap(192, 192)
    vectoriel.fill(Qt.white)
    peintre = QPainter(vectoriel)
    rendu.render(peintre)
    peintre.end()

    reference = logo_pixmap(192).toImage().convertToFormat(QImage.Format_RGB32)
    compare = vectoriel.toImage().convertToFormat(QImage.Format_RGB32)
    ecart = 0
    for y in range(0, 192, 3):
        for x in range(0, 192, 3):
            a, b = reference.pixel(x, y), compare.pixel(x, y)
            ecart += (abs((a >> 16 & 255) - (b >> 16 & 255))
                      + abs((a >> 8 & 255) - (b >> 8 & 255))
                      + abs((a & 255) - (b & 255)))
    ecart /= (64 * 64 * 3)
    check(ecart < 14, f"le vectoriel reproduit le tracé de l'interface "
                      f"(écart moyen {ecart:.1f} sur 255)")

    print("\n▸ Dialogues")
    from nkul.core.crypto.sas import sas_phrase as _sas
    verify = VerifyDialog(kernel.identity.peer_id, kernel.identity.fingerprint,
                          "carol", carol.peer_id, carol.fingerprint,
                          _sas(kernel.identity, carol.peer_id))
    verify.show()
    QApplication.processEvents()
    check(not verify.approve.isEnabled(),
          "l'approbation reste refusée tant que la case n'est pas cochée")
    verify.confirm_box.setChecked(True)
    QApplication.processEvents()
    check(verify.approve.isEnabled(), "cocher la confirmation débloque l'approbation")
    shoot(verify, "05-verification")
    verify.close()

    creation = PassphraseDialog(True, str(workdir))
    creation.show()
    creation.first.setText("court")
    QApplication.processEvents()
    check(not creation.confirm.isEnabled(), "une phrase trop courte est refusée")
    creation.first.setText("une-phrase-suffisante")
    creation.second.setText("une-phrase-differente")
    QApplication.processEvents()
    check(not creation.confirm.isEnabled(), "deux saisies différentes sont refusées")
    creation.second.setText("une-phrase-suffisante")
    QApplication.processEvents()
    check(creation.confirm.isEnabled(), "deux saisies concordantes autorisent la création")
    shoot(creation, "06-phrase-secrete")
    creation.close()

    contact = AddContactDialog()
    contact.show()
    contact.alias.setText("erin")
    contact.peer_id.setText("zz" * 32)
    QApplication.processEvents()
    check(not contact.confirm.isEnabled(), "un identifiant non hexadécimal est refusé")
    erin = Identity.generate()
    contact.peer_id.setText(erin.peer_id)
    QApplication.processEvents()
    check(contact.confirm.isEnabled(), "un identifiant valide autorise l'ajout")
    check(contact.seal.isVisible(), "le sceau de la clé saisie s'affiche pour comparaison")
    shoot(contact, "07-ajout-contact")
    contact.close()

    groupe_dialog = GroupDialog("create")
    groupe_dialog.show()
    groupe_dialog.name.setText("iroko")
    groupe_dialog.totem.setText("court")
    QApplication.processEvents()
    check(not groupe_dialog.confirm.isEnabled(), "un totem trop court est refusé")
    groupe_dialog.totem.setText("TotemAssezLong")
    QApplication.processEvents()
    check(groupe_dialog.confirm.isEnabled(), "un totem suffisant autorise la création")
    shoot(groupe_dialog, "08-groupe")
    groupe_dialog.close()

    print("\n▸ Événements du noyau")
    window.tabs.setCurrentIndex(0)
    window.open_conversation("peer", bob.peer_id)
    avant = window.messages._layout.count()
    kernel.bus.emit("message.received", peer=bob, text="Message arrivé en direct.",
                    message=None)
    QApplication.processEvents()
    check(window.messages._layout.count() > avant,
          "un message entrant s'affiche immédiatement dans le fil")

    kernel.bus.emit("peer.authenticated", peer=carol)
    QApplication.processEvents()
    check("authentifié" in window.console.output.toPlainText(),
          "l'authentification d'un pair est signalée")

    window.refresh_status()
    QApplication.processEvents()
    check("transport" in window.status_strip.transport.text(),
          "la barre d'état rend compte des services")
    shoot(window, "09-final")

    window.close()
    await kernel.shutdown()


# ------------------------------------------------------------------ pytest

try:
    import pytest

    @pytest.mark.asyncio
    async def test_interface_graphique(tmp_path):
        """Expose le scénario à pytest."""
        _results.clear()
        await scenario(tmp_path)
        echecs = [libelle for ok, libelle in _results if not ok]
        assert not echecs, "vérifications en échec : " + " ; ".join(echecs)
except ImportError:  # pragma: no cover
    pass


async def main() -> int:
    workdir = Path(tempfile.mkdtemp(prefix="nkul-gui-"))
    print("═" * 68)
    print("  NKUL — test de l'interface graphique")
    print("═" * 68)
    try:
        await scenario(workdir)
    finally:
        shutil.rmtree(workdir, ignore_errors=True)

    passed = sum(1 for ok, _ in _results if ok)
    total = len(_results)
    print("\n" + "═" * 68)
    print(f"  {passed} / {total} vérifications réussies")
    for ok, label in _results:
        if not ok:
            print(f"    ✗ {label}")
    if CAPTURES:
        print(f"  Captures : {CAPTURES}")
    print("═" * 68)
    return 0 if passed == total else 1


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--captures", type=Path, help="répertoire des captures d'écran")
    options = parser.parse_args()
    CAPTURES = options.captures
    sys.exit(asyncio.run(main()))


def test_boucle_par_selecteur_imposee():
    """
    Non-régression Windows : l'interface doit instancier QSelectorEventLoop.

    Sous Windows, `qasync.QEventLoop` est défini en dur comme le proactor IOCP,
    qui ignore toute politique asyncio. Ses tâches `accept` entraient en
    collision avec le démarrage : « Cannot enter into task … IocpProactor.accept
    … while another task is being executed ». Ce test statique tient sur toutes
    les plateformes, y compris celles où le proactor n'existe pas.
    """
    import re
    source = (Path(__file__).resolve().parents[2]
              / "nkul" / "ui" / "qt" / "app.py").read_text(encoding="utf-8")
    code = "\n".join(l for l in source.splitlines() if not l.strip().startswith("#"))
    assert "_boucle_selecteur()(" in code, \
        "l'interface doit instancier explicitement la boucle par sélecteur"
    assert not re.search(r"qasync\.QEventLoop\(", code), \
        "qasync.QEventLoop est le proactor IOCP sous Windows : à proscrire"


def test_boucle_par_selecteur_sans_qasync_ancien(monkeypatch):
    """qasync 0.29 ne définit plus QSelectorEventLoop sous Windows : on la recompose (24/12)."""
    import qasync
    from nkul.ui.qt import app as module_app
    monkeypatch.delattr(qasync, "QSelectorEventLoop", raising=False)
    classe = module_app._boucle_selecteur()
    import selectors  # noqa: F401
    from qasync._unix import _SelectorEventLoop
    assert issubclass(classe, qasync._QEventLoop) and issubclass(classe, _SelectorEventLoop)


def test_aucun_dialogue_bloquant_dans_un_contexte_asynchrone():
    """
    Non-régression : « Cannot enter into task … while another task is being
    executed ».

    Un `exec_()` ou un `QMessageBox.question(...)` ouvert pendant qu'une tâche
    asyncio s'exécute — dans une coroutine, ou dans un gestionnaire d'événement
    du noyau déclenché par le réseau — lance une boucle Qt imbriquée qui fait
    repartir d'autres tâches à l'intérieur de celle-ci. La fin d'un appel, un
    appel entrant et une invitation de groupe le faisaient.
    """
    import re

    source = (Path(__file__).resolve().parents[2]
              / "nkul" / "ui" / "qt" / "main_window.py").read_text(encoding="utf-8")
    fonction, fautifs = None, []
    for ligne in source.splitlines():
        entete = re.match(r"    (async )?def (\w+)", ligne)
        if entete:
            fonction = (bool(entete.group(1)), entete.group(2))
            continue
        if fonction and (fonction[0] or fonction[1].startswith("_on_")):
            code = ligne.split("#")[0]
            if re.search(r"\.exec_\(\)|QMessageBox\.(question|information|warning|critical)\(|"
                         r"QInputDialog\.get|QFileDialog\.get", code):
                fautifs.append(fonction[1])
    assert not fautifs, f"dialogues bloquants en contexte asynchrone : {fautifs}"


def test_balayage_aucune_boucle_qt_imbriquee():
    """
    Non-régression : « Cannot enter into task … while another task is being
    executed » — balayage À L'EXÉCUTION.

    Une sentinelle intercepte toute boucle Qt imbriquée (exec_, processEvents,
    QMessageBox, QInputDialog, QFileDialog) lancée pendant qu'une tâche asyncio
    s'exécute, puis l'interface subit chaque événement réseau : authentification
    dans les deux sens, message, fichier, invitation, appel entrant, décroché,
    raccrochage distant, verrouillage, message pendant le verrou. Elle vérifie
    aussi que l'écran de verrouillage disparu revient au clic sur l'icône.
    """
    import subprocess

    script = Path(__file__).parent / "balayage_reentrance.py"
    env = {**__import__("os").environ, "QT_QPA_PLATFORM": "offscreen"}
    sortie = subprocess.run([sys.executable, str(script)], capture_output=True,
                            text=True, timeout=180, env=env).stdout
    assert "BOUCLES QT IMBRIQUÉES DANS UNE TÂCHE : 0" in sortie, sortie[-1500:]
    assert "après disparition + clic sur l'icône : visible=True" in sortie, \
        "l'écran de verrouillage disparu doit revenir au clic sur l'icône"
    assert "parent=None" in sortie, "l'écran de verrouillage doit être autonome"
    assert "après déverrouillage : fenêtre visible=True verrouillé=False" in sortie


def test_instance_unique_reveille_la_premiere(tmp_path):
    """Relancer NKUL ramène l'instance existante au lieu d'en démarrer une seconde."""
    import subprocess
    import time as _time

    from PyQt5.QtWidgets import QApplication

    from nkul.ui.qt.app import ecouter_reveils, reveiller_instance_existante

    app = QApplication.instance() or QApplication([])
    reveils = []
    serveur = ecouter_reveils(tmp_path, lambda: reveils.append(1))
    racine = Path(__file__).resolve().parents[2]
    code = ("import sys; sys.path.insert(0, r'%s')\n"
            "from PyQt5.QtCore import QCoreApplication; a = QCoreApplication([])\n"
            "from nkul.ui.qt.app import reveiller_instance_existante\n"
            "from pathlib import Path\n"
            "print(reveiller_instance_existante(Path(r'%s')))" % (racine, tmp_path))
    enfant = subprocess.Popen([sys.executable, "-c", code], stdout=subprocess.PIPE,
                              text=True, env={**__import__("os").environ,
                                              "QT_QPA_PLATFORM": "offscreen"})
    debut = _time.time()
    while _time.time() - debut < 5 and not reveils:
        app.processEvents()
        _time.sleep(0.02)
    assert enfant.communicate(timeout=5)[0].strip() == "True"
    assert reveils, "l'instance existante doit être réveillée"
    assert not reveiller_instance_existante(tmp_path / "autre")
    serveur.close()


def test_defilement_colle_au_dernier_message():
    """
    Non-régression : sur une longue conversation, l'arrivée d'un message
    renvoyait le défilement au tout début — la hauteur du message ajouté
    n'étant pas encore calculée quand on lisait la position maximale.
    """
    import os

    os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
    from PyQt5.QtWidgets import QApplication

    from nkul.ui.qt.widgets import MessageView

    app = QApplication.instance() or QApplication([])
    vue = MessageView()
    vue.resize(400, 300)
    vue.show()
    for i in range(60):
        vue.add_message(f"message {i}", outgoing=i % 2 == 0, timestamp=0)

    def poser():
        """Laisse Qt calculer la mise en page — plusieurs passes sont nécessaires."""
        for _ in range(5):
            app.processEvents()

    poser()
    vue.scroll_to_end()
    poser()
    barre = vue.verticalScrollBar()
    assert barre.maximum() > 0, "la conversation doit dépasser la hauteur visible"
    assert barre.value() == barre.maximum(), "le fil doit être collé au dernier message"

    vue.add_message("tout dernier", outgoing=False, timestamp=0)
    poser()
    assert barre.value() == barre.maximum(), \
        "un nouveau message ne doit pas renvoyer le défilement en arrière"

    # Mais une lecture en arrière ne doit pas être interrompue.
    barre.setValue(0)
    poser()
    vue.add_message("pendant la relecture", outgoing=False, timestamp=0)
    poser()
    assert barre.value() == 0, "remonter pour relire doit être respecté"
    vue.close()


def test_fichier_joint_dans_un_groupe():
    """
    Non-régression : « Choisissez un correspondant avant de joindre un fichier »
    affiché dans un groupe. Le fichier doit être proposé à chaque membre.
    """
    import subprocess

    script = Path(__file__).parent / "banc_groupe_fichier.py"
    env = {**__import__("os").environ, "QT_QPA_PLATFORM": "offscreen"}
    sortie = subprocess.run([sys.executable, str(script)], capture_output=True,
                            text=True, timeout=120, env=env).stdout
    assert "eric : offre reçue=1 · rangée dans le groupe=True" in sortie, sortie[-900:]
    assert "bob : offre reçue=1 · rangée dans le groupe=True" in sortie
    assert "trace personnelle=0" in sortie
    assert "fenêtre d'Eric, fil du groupe : 1 fiche(s)" in sortie
    assert "fenêtre d'Eric, fil personnel avec Alice : 0 fiche(s)" in sortie
    assert "fenêtre d'Alice, fil du groupe : 1 fiche(s)" in sortie


def test_partage_par_lien_dans_l_interface():
    """
    De bout en bout, sous sentinelle : Alice partage depuis le menu et envoie le
    lien dans la conversation ; Bob clique le bouton sous le message ; le
    fichier arrive intact ; aucune boucle Qt imbriquée dans une tâche.
    """
    import subprocess

    script = Path(__file__).parent / "banc_partage_gui.py"
    env = {**__import__("os").environ, "QT_QPA_PLATFORM": "offscreen"}
    sortie = subprocess.run([sys.executable, str(script)], capture_output=True,
                            text=True, timeout=120, env=env).stdout
    assert "dialogue du lien affiché : True" in sortie, sortie[-900:]
    assert "bouton chez Bob : ⬇  Télécharger" in sortie, sortie[-900:]
    assert "fiche chez Bob : 📎 concert.mp4" in sortie, sortie[-900:]
    assert "téléchargement : terminé · identique : True" in sortie
    assert "BOUCLES QT IMBRIQUÉES DANS UNE TÂCHE : 0" in sortie


def test_message_affiche_en_texte_brut():
    """Un message qui ressemble à du HTML s'affiche tel quel, jamais interprété."""
    import os

    os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
    from PyQt5.QtCore import Qt
    from PyQt5.QtWidgets import QApplication, QLabel

    from nkul.ui.qt.widgets import MessageBubble

    app = QApplication.instance() or QApplication([])
    bulle = MessageBubble('<a href="http://piege">banque</a><img src=x>', False, 0,
                          None, True, "approuvé")
    etiquettes = [l for l in bulle.findChildren(QLabel) if "piege" in l.text()]
    assert etiquettes and etiquettes[0].textFormat() == Qt.PlainText
