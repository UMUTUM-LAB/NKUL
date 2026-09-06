"""
ui/qt/main_window.py — Fenêtre principale.

L'interface ne réimplémente aucune logique : elle appelle le noyau, exactement
comme la console. Le découplage passe par l'EventBus — le noyau publie des
événements nommés, la fenêtre s'y abonne. C'est ce qui permet aux deux
interfaces de coexister sans jamais diverger.

Grâce à qasync, Qt et asyncio partagent une seule boucle et un seul fil
d'exécution : les rappels du noyau peuvent donc toucher les widgets directement,
sans passer par une file inter-fils.
"""

from __future__ import annotations

import asyncio
import time
from pathlib import Path

from PyQt5.QtCore import Qt, QTimer
from PyQt5.QtGui import QFont
from PyQt5.QtWidgets import (
    QAction, QFrame, QHBoxLayout, QLabel, QMainWindow, QMenu, QMessageBox,
    QPushButton, QTabWidget, QVBoxLayout, QWidget,
)

from ...core.kernel.kernel import KernelError, PeerNotFoundError
from ...core.protocol.groups import GroupError
from ..console.registry import CommandContext, CommandError
from ..console.registry import CommandRegistry
from ..console.commands import ALL_COMMANDS
from .dialogs import (
    AddContactDialog, CardImportDialog, GroupDialog, UnlockDialog, VerifyDialog,
)
from .logo import logo_icon, logo_pixmap
from .settings import AboutDialog, HelpDialog, SettingsDialog
from .seal import SealWidget
from .theme import style_button, C, mono_font, trust_color, trust_hint, ui_font
from .widgets import (
    Composer, ConsolePanel, MessageView, PeerFilter, PeerList, StatusStrip, Toast,
)


class _ConsoleBridge:
    """
    Adaptateur minimal permettant aux commandes de s'exécuter depuis l'interface.

    Les commandes attendent un objet « console » exposant quelques attributs.
    Plutôt que de les modifier, on leur en fournit un.
    """

    def __init__(self, window: "MainWindow") -> None:
        self.window = window
        self.registry = window.registry
        self.passphrase = window.passphrase
        self.active_peer = None
        self.debug = False
        self.log_buffer: list[str] = []

    def stop(self) -> None:
        self.window.request_close()


class MainWindow(QMainWindow):
    """Fenêtre principale : identité, correspondants, conversation, console."""

    def __init__(self, kernel, passphrase: str, boot_report: dict) -> None:
        super().__init__()
        self.kernel = kernel
        self.passphrase = passphrase
        self.boot_report = boot_report
        self.registry = CommandRegistry()
        self.registry.register_all(ALL_COMMANDS)
        self.console_bridge = _ConsoleBridge(self)

        self.active_kind: str | None = None
        self.active_id: str | None = None
        # Bulles de transfert affichées, pour les actualiser sans reconstruire
        # tout le fil à chaque fragment reçu.
        self._media_bubbles: dict[str, object] = {}
        self._lock_dialog = None
        self._closing = False

        self.setWindowTitle("NKUL — le tambour qui parle")
        self.setWindowIcon(logo_icon())
        self.resize(1180, 760)
        self.setMinimumSize(940, 600)

        self._build()
        self._build_menus()
        self._subscribe()
        self.refresh_all()
        self._announce_boot()

        self._timer = QTimer(self)
        self._timer.timeout.connect(self.refresh_status)
        self._timer.start(4000)

        # Le noyau mesurait l'inactivité sur les commandes de la console. En
        # interface graphique, aucune activité n'était jamais signalée : le
        # verrouillage se déclenchait en pleine utilisation, et des fenêtres
        # filles se refermaient sans que l'écran de saisie n'apparaisse.
        from PyQt5.QtWidgets import QApplication
        QApplication.instance().installEventFilter(self)
        self.kernel.access.touch()

    def eventFilter(self, obj, event):  # noqa: N802 - API Qt
        """Toute action de l'utilisateur repousse le verrouillage automatique."""
        from PyQt5.QtCore import QEvent
        if event.type() in (QEvent.KeyPress, QEvent.MouseButtonPress,
                            QEvent.Wheel, QEvent.MouseMove):
            if not self.kernel.is_locked:
                self.kernel.access.touch()
        return super().eventFilter(obj, event)

    # ------------------------------------------------------------ construction

    def _build(self) -> None:
        root = QWidget()
        outer = QVBoxLayout(root)
        outer.setContentsMargins(0, 0, 0, 0)
        outer.setSpacing(0)

        outer.addWidget(self._identity_bar())

        body = QHBoxLayout()
        body.setContentsMargins(0, 0, 0, 0)
        body.setSpacing(0)
        body.addWidget(self._sidebar(), 0)
        body.addWidget(self._main_area(), 1)
        container = QWidget()
        container.setLayout(body)
        outer.addWidget(container, 1)

        self.toast = Toast(self)
        outer.addWidget(self.toast)

        self.status_strip = StatusStrip()
        outer.addWidget(self.status_strip)
        self.setCentralWidget(root)

    def notify(self, texte: str, action: str = "", on_action=None,
               duree_ms: int = 4500) -> None:
        """Confirme visiblement une action de l'utilisateur."""
        self.toast.show_message(texte, duree_ms, action, on_action)

    def _build_menus(self) -> None:
        """
        Barre de menus.

        L'interface n'exposait aucun réglage : il fallait passer par la console
        ou éditer un fichier JSON. Tout ce qui se pilotait par commande est
        désormais atteignable ici.
        """
        barre = self.menuBar()

        fichier = barre.addMenu("&Fichier")
        self._action(fichier, "Ma carte d'identité…", self.export_card,
                     "Produire l'image à envoyer à vos correspondants")
        self._action(fichier, "Charger une carte reçue…", self.import_card)
        fichier.addSeparator()
        self._action(fichier, "Copier mon identifiant", self._copy_identity)
        fichier.addSeparator()
        self._action(fichier, "Verrouiller", self.lock_node, raccourci="Ctrl+L")
        self._action(fichier, "Quitter", self.request_close, raccourci="Ctrl+Q")

        correspondants = barre.addMenu("&Correspondants")
        self._action(correspondants, "Chercher sur le réseau",
                     lambda: asyncio.ensure_future(self.discover()), raccourci="Ctrl+R")
        self._action(correspondants, "Ajouter manuellement…", self.add_contact)
        correspondants.addSeparator()
        self._action(correspondants, "Créer un groupe…", self.create_group)
        self._action(correspondants, "Rejoindre un groupe…",
                     lambda: self.join_group())

        configuration = barre.addMenu("Config&uration")
        self._action(configuration, "Réglages…", self.open_settings,
                     "Identité, réseau, confidentialité, sécurité",
                     raccourci="Ctrl+,")
        configuration.addSeparator()
        self.action_visibilite = self._action(
            configuration, "Me signaler sur le réseau local",
            self._basculer_visibilite, cochable=True)
        self.action_anonymat = self._action(
            configuration, "Acheminement indirect",
            self._basculer_anonymat, cochable=True)

        aide = barre.addMenu("&Aide")
        self._action(aide, "Aide de NKUL…", self.open_help, raccourci="F1")
        aide.addSeparator()
        self._action(aide, "À propos de NKUL…", self.open_about)
        self._action(aide, "À propos de Qt…", self.open_about_qt)
        self._sync_menus()

    def _action(self, menu, libelle: str, rappel, astuce: str = "",
                raccourci: str = "", cochable: bool = False):
        action = QAction(libelle, self)
        if astuce:
            action.setStatusTip(astuce)
            action.setToolTip(astuce)
        if raccourci:
            action.setShortcut(raccourci)
        if cochable:
            action.setCheckable(True)
        action.triggered.connect(lambda: rappel())
        menu.addAction(action)
        return action

    def _sync_menus(self) -> None:
        """Aligne les cases des menus sur l'état réel du noyau."""
        visibilite = self.kernel.config.get("network.lan_visibility", "announce")
        self.action_visibilite.setChecked(visibilite == "announce")
        self.action_anonymat.setChecked(self.kernel.anonymity_enabled)

    def _basculer_visibilite(self) -> None:
        mode = "announce" if self.action_visibilite.isChecked() else "listen"
        self.kernel.config.set("network.lan_visibility", mode)
        if self.kernel.discovery is not None:
            asyncio.ensure_future(self.kernel.discovery.set_visibility(mode))
        self.notify("Vous vous signalez sur le réseau local." if mode == "announce"
                    else "Vous n'êtes plus visible sur le réseau local ; "
                         "vous voyez toujours les autres.")

    def _basculer_anonymat(self) -> None:
        actif = self.action_anonymat.isChecked()
        if actif:
            disponibles = len([p for p in self.kernel.registry.alive()
                               if p.endpoint and p.authenticated])
            if disponibles < self.kernel.hops:
                self.action_anonymat.setChecked(False)
                self.notify(
                    f"Il faut au moins {self.kernel.hops} correspondants vérifiés "
                    f"et joignables ; vous en avez {disponibles}.", "Réglages",
                    self.open_settings, duree_ms=7000)
                return
        self.kernel.anonymity_enabled = actif
        self.kernel.mixer.config.enabled = actif
        self.kernel.config.set("anonymity.enabled", actif)
        self.notify("Acheminement indirect activé : vos messages passeront par "
                    f"{self.kernel.hops} correspondants." if actif else
                    "Acheminement indirect désactivé.")

    def open_settings(self) -> None:
        dialog = SettingsDialog(self.kernel, self)
        if dialog.exec_() == SettingsDialog.Accepted:
            self._refresh_identity_bar()
            self._sync_menus()
            self.refresh_all()
            self.notify("Réglages enregistrés.")

    def open_help(self) -> None:
        HelpDialog(self).exec_()

    def open_about(self) -> None:
        import nkul
        AboutDialog(nkul.__version__, nkul.__protocol__, self).exec_()

    def open_about_qt(self) -> None:
        from PyQt5.QtWidgets import QApplication
        QApplication.aboutQt()

    def _identity_bar(self) -> QWidget:
        bar = QWidget()
        bar.setObjectName("IdentityBar")
        bar.setFixedHeight(64)
        layout = QHBoxLayout(bar)
        layout.setContentsMargins(16, 0, 16, 0)
        layout.setSpacing(13)

        identity = self.kernel.identity
        self.own_seal = SealWidget(identity.peer_id, 40, "approuvé")
        layout.addWidget(self.own_seal, 0, Qt.AlignVCenter)

        column = QVBoxLayout()
        column.setSpacing(1)
        # Sans nom configuré, l'interface affichait « Ce nœud » — ce qui ne dit
        # rien à l'utilisateur et n'apprend rien à ses correspondants.
        self.own_name = QLabel()
        self.own_name.setObjectName("IdentityName")
        self.own_name.setFont(ui_font(11, QFont.DemiBold))
        self.own_name.setCursor(Qt.PointingHandCursor)
        self.own_name.setToolTip("Cliquez sur Réglages pour choisir votre nom")
        column.addWidget(self.own_name)
        fingerprint = QLabel(identity.fingerprint)
        fingerprint.setObjectName("IdentityFingerprint")
        fingerprint.setFont(mono_font(8, spacing=0.8))
        fingerprint.setTextInteractionFlags(Qt.TextSelectableByMouse)
        fingerprint.setToolTip(
            "Votre empreinte. Communiquez-la de vive voix pour que vos "
            "correspondants puissent vous vérifier.")
        column.addWidget(fingerprint)
        layout.addLayout(column)
        layout.addStretch(1)

        copy = QPushButton("Copier mon identifiant")
        copy.setFont(ui_font(9))
        copy.setCursor(Qt.PointingHandCursor)
        copy.setStyleSheet(
            f"QPushButton {{ background: transparent; color: #DDEBEE;"
            f" border: 1px solid #4E8792; border-radius: 4px; padding: 6px 13px; }}"
            f"QPushButton:hover {{ background: {C['petrolDeep']};"
            f" border-color: #7FB6C0; color: {C['white']}; }}"
            f"QPushButton:pressed {{ background: #072A32; padding-top: 7px;"
            f" padding-bottom: 5px; }}")
        copy.clicked.connect(self._copy_identity)
        layout.addWidget(copy)

        carte_btn = QPushButton("Ma carte")
        carte_btn.setFont(ui_font(9))
        carte_btn.setStyleSheet(copy.styleSheet())
        carte_btn.setToolTip("Produire une image à envoyer à vos correspondants")
        carte_btn.clicked.connect(self.export_card)
        layout.addWidget(carte_btn)

        verrou = QPushButton("Verrouiller")
        verrou.setFont(ui_font(9))
        verrou.setStyleSheet(copy.styleSheet())
        verrou.clicked.connect(self.lock_node)
        layout.addWidget(verrou)
        self._refresh_identity_bar()
        return bar

    def _refresh_identity_bar(self) -> None:
        """Reflète le nom choisi, ou invite à en choisir un."""
        nom = (self.kernel.config.get("node.alias") or "").strip()
        self.own_name.setText(nom or "Sans nom — cliquez sur Configuration › Réglages")
        self.own_name.setStyleSheet(
            "" if nom else "color: #C9DDE1; font-style: italic;")

    def _sidebar(self) -> QWidget:
        panel = QWidget()
        panel.setObjectName("Sidebar")
        panel.setFixedWidth(320)
        layout = QVBoxLayout(panel)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(0)

        header = QWidget()
        header.setObjectName("SidebarHeader")
        header.setFixedHeight(48)
        # Les trois commandes occupent toute la largeur : l'intitulé de colonne
        # qui les précédait les comprimait au point de tronquer leur libellé,
        # et les onglets « Pairs / Groupes » identifient déjà ce panneau.
        head_layout = QHBoxLayout(header)
        head_layout.setContentsMargins(10, 9, 10, 9)
        head_layout.setSpacing(7)

        discover = QPushButton("Chercher")
        style_button(discover, "quiet")
        discover.setFont(ui_font(9, QFont.DemiBold))
        discover.setMinimumHeight(30)
        discover.setToolTip("Chercher des correspondants sur le réseau local "
                            "et dans l'annuaire distribué  (Ctrl+R)")
        discover.clicked.connect(lambda: asyncio.ensure_future(self.discover()))
        head_layout.addWidget(discover, 1)

        add = QPushButton("Ajouter")
        style_button(add, "quiet")
        add.setFont(ui_font(9, QFont.DemiBold))
        add.setMinimumHeight(30)
        add.setToolTip("Ajouter un correspondant par son identifiant")
        add.clicked.connect(self.add_contact)
        head_layout.addWidget(add, 1)

        carte_btn = QPushButton("Carte")
        style_button(carte_btn, "quiet")
        carte_btn.setFont(ui_font(9, QFont.DemiBold))
        carte_btn.setMinimumHeight(30)
        carte_btn.setToolTip("Charger la carte d'identité reçue d'un correspondant")
        carte_btn.clicked.connect(self.import_card)
        head_layout.addWidget(carte_btn, 1)

        layout.addWidget(header)

        self.tabs = QTabWidget()

        page_pairs = QWidget()
        pairs_layout = QVBoxLayout(page_pairs)
        pairs_layout.setContentsMargins(0, 8, 0, 0)
        pairs_layout.setSpacing(0)
        self.peer_filter = PeerFilter()
        self.peer_filter.changed.connect(self._filtrer_pairs)
        pairs_layout.addWidget(self.peer_filter)

        self.peer_list = PeerList("peer")
        self.peer_list.counts.connect(self.peer_filter.set_counts)
        self.peer_filter.tout.clicked.connect(self._charger_tous_les_pairs)
        self.peer_list.selected.connect(self.open_conversation)
        self.peer_list.setContextMenuPolicy(Qt.CustomContextMenu)
        self.peer_list.customContextMenuRequested.connect(self._peer_menu)
        pairs_layout.addWidget(self.peer_list, 1)
        self.tabs.addTab(page_pairs, "Correspondants")

        group_page = QWidget()
        group_layout = QVBoxLayout(group_page)
        group_layout.setContentsMargins(0, 0, 0, 0)
        group_layout.setSpacing(0)
        self.group_list = PeerList("group")
        self.group_list.selected.connect(self.open_conversation)
        group_layout.addWidget(self.group_list, 1)
        actions = QHBoxLayout()
        actions.setContentsMargins(10, 8, 10, 10)
        create = QPushButton("Créer un groupe")
        create.clicked.connect(self.create_group)
        actions.addWidget(create)
        join = QPushButton("Rejoindre")
        join.clicked.connect(self.join_group)
        actions.addWidget(join)
        group_layout.addLayout(actions)
        self.tabs.addTab(group_page, "Groupes")
        layout.addWidget(self.tabs, 1)
        return panel

    def _main_area(self) -> QWidget:
        self.main_tabs = QTabWidget()

        # --- conversation
        conversation = QWidget()
        conversation.setObjectName("Conversation")
        layout = QVBoxLayout(conversation)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(0)

        self.conv_header = QWidget()
        self.conv_header.setObjectName("ConversationHeader")
        self.conv_header.setFixedHeight(62)
        head = QHBoxLayout(self.conv_header)
        head.setContentsMargins(20, 0, 16, 0)
        head.setSpacing(12)
        self.conv_seal = SealWidget("", 34, "découvert")
        head.addWidget(self.conv_seal, 0, Qt.AlignVCenter)
        column = QVBoxLayout()
        column.setSpacing(1)
        self.conv_title = QLabel("Aucune conversation")
        self.conv_title.setFont(ui_font(11, QFont.DemiBold))
        column.addWidget(self.conv_title)
        self.conv_state = QLabel("Choisissez un correspondant à gauche")
        self.conv_state.setFont(mono_font(8))
        self.conv_state.setStyleSheet(f"color: {C['slate']};")
        column.addWidget(self.conv_state)
        head.addLayout(column)
        head.addStretch(1)

        self.verify_button = QPushButton("Vérifier l'empreinte")
        self.verify_button.setFont(ui_font(9))
        self.verify_button.clicked.connect(self.verify_peer)
        self.verify_button.setVisible(False)
        head.addWidget(self.verify_button)

        self.connect_button = QPushButton("Se connecter")
        self.connect_button.setFont(ui_font(9))
        self.connect_button.clicked.connect(
            lambda: asyncio.ensure_future(self.connect_peer()))
        self.connect_button.setVisible(False)
        head.addWidget(self.connect_button)
        layout.addWidget(self.conv_header)

        self.messages = MessageView()
        layout.addWidget(self.messages, 1)

        self.composer = Composer()
        self.composer.send.connect(lambda text: asyncio.ensure_future(self.send(text)))
        self.composer.attach.connect(
            lambda chemin: asyncio.ensure_future(self.send_file(chemin)))
        self.composer.set_enabled(False, "Choisissez un correspondant pour écrire")
        layout.addWidget(self.composer)
        self.main_tabs.addTab(conversation, "Conversation")

        # --- console
        self.console = ConsolePanel()
        self.console.command.connect(
            lambda line: asyncio.ensure_future(self.run_command(line)))
        self.main_tabs.addTab(self.console, "Console")

        return self.main_tabs

    # -------------------------------------------------------------- événements

    def _subscribe(self) -> None:
        bus = self.kernel.bus
        bus.subscribe("message.received", self._on_message)
        bus.subscribe("group.message", self._on_group_message)
        bus.subscribe("group.invited", self._on_invited)
        bus.subscribe("peer.discovered", lambda peer: self.refresh_peers())
        bus.subscribe("peer.authenticated", self._on_authenticated)
        bus.subscribe("peer.auth_failed", self._on_auth_failed)
        bus.subscribe("transfer.offered", self._on_transfer_event)
        bus.subscribe("transfer.accepted", self._on_transfer_event)
        bus.subscribe("transfer.progress", self._on_transfer_event)
        bus.subscribe("transfer.finished", self._on_transfer_event)
        bus.subscribe("transfer.rejected", self._on_transfer_event)
        bus.subscribe("message.delivered", self._on_delivered)
        bus.subscribe("peer.pong", lambda peer: self._on_presence(peer))
        bus.subscribe("peers.probed", lambda count: None)
        bus.subscribe("access.locked", lambda raison="": self.show_lock_screen())

    def _on_message(self, peer, text, message=None) -> None:
        if self.active_kind == "peer" and self.active_id == peer.peer_id:
            self.messages.add_message(text, False, int(time.time()),
                                      state=peer.state())
            self.messages.scroll_to_end()
            self.kernel.messages.mark_read(peer.peer_id)
        self.refresh_peers()

    def _on_group_message(self, peer, group, text) -> None:
        if self.active_kind == "group" and self.active_id == group.group_id:
            self.messages.add_message(text, False, int(time.time()),
                                      author=peer.label, state=peer.state())
            self.messages.scroll_to_end()

    def _on_invited(self, peer, name) -> None:
        self.console.append(f"  {peer.label} vous invite au groupe « {name} ».",
                            C["pending"])
        answer = QMessageBox.question(
            self, "Invitation",
            f"{peer.label} vous invite au groupe « {name} ».\n\n"
            "Pour le rejoindre, il vous faut le totem, transmis de vive voix.\n"
            "Le saisir maintenant ?",
            QMessageBox.Yes | QMessageBox.No)
        if answer == QMessageBox.Yes:
            self.join_group(name)

    def _on_authenticated(self, peer, sans_nom: bool = False) -> None:
        self.refresh_peers()
        if self.active_kind == "peer" and self.active_id == peer.peer_id:
            self.refresh_conversation_header(peer)
            self.messages.add_notice(
                f"{peer.label} est authentifié. Vérifiez son empreinte avant "
                "d'échanger quoi que ce soit de sensible.")
        self.console.append(f"  {peer.label} authentifié.", C["verified"])

        if sans_nom:
            # Un correspondant sans nom n'apparaît que sous son identifiant
            # abrégé, illisible : autant proposer de le nommer tout de suite.
            self.notify(f"{peer.label} authentifié — donnez-lui un nom",
                        "Nommer", lambda: self._nommer(peer.peer_id), 9000)
        else:
            self.notify(f"{peer.label} est authentifié.", "Vérifier",
                        lambda: (self.open_conversation("peer", peer.peer_id),
                                 self.verify_peer()))

    def _nommer(self, peer_id: str) -> None:
        """Attribue un nom court à un correspondant."""
        from PyQt5.QtWidgets import QInputDialog

        peer = self.kernel.registry.get(peer_id)
        if peer is None:
            return
        nom, valide = QInputDialog.getText(
            self, "Nommer ce correspondant",
            f"Sous quel nom souhaitez-vous voir ce correspondant ?\n\n"
            f"Empreinte : {peer.fingerprint}",
            text=peer.alias or "")
        if not valide or not nom.strip():
            return
        self.kernel.registry.set_alias(peer_id, nom.strip())
        self.kernel._persist_peer(peer)
        self.refresh_peers()
        if self.active_id == peer_id:
            self.refresh_conversation_header(peer)
        self.notify(f"Correspondant enregistré sous « {nom.strip()} ».")

    def _on_auth_failed(self, peer) -> None:
        self.console.append(f"  Échec d'authentification avec {peer.label}.", C["danger"])

    def _on_presence(self, peer) -> None:
        """Un correspondant vient de répondre : son état est à jour."""
        self.refresh_peers()
        if self.active_kind == "peer" and self.active_id == peer.peer_id:
            self.refresh_conversation_header(peer)

    def _on_delivered(self, message_id: str, peer=None) -> None:
        """
        Un message parti en file hors-ligne vient d'être remis.

        Sans ce rappel, la bulle restait marquée « en attente » indéfiniment et
        l'expéditeur ne savait jamais si son message était arrivé.
        """
        if self.active_kind == "peer" and peer is not None \
                and self.active_id == peer.peer_id:
            self.open_conversation("peer", peer.peer_id)
        nom = peer.label if peer is not None else "votre correspondant"
        self.notify(f"Message remis à {nom}.")
        self.refresh_peers()

    def _on_transfer_event(self, transfer, peer=None, automatique=False) -> None:
        """
        Reflète l'avancement d'un transfert dans le fil.

        La bulle existante est actualisée plutôt que recréée : reconstruire le
        fil à chaque fragment le ferait sauter en permanence sous les yeux de
        l'utilisateur.
        """
        bulle = self._media_bubbles.get(transfer.transfer_id)
        if bulle is not None:
            try:
                bulle.refresh()
            except RuntimeError:
                self._media_bubbles.pop(transfer.transfer_id, None)
            return

        if self.active_kind == "peer" and self.active_id == transfer.peer_id:
            nouvelle = self.messages.add_media(
                transfer, transfer.direction == "out", self._on_media_action)
            self._media_bubbles[transfer.transfer_id] = nouvelle
            self.messages.scroll_to_end()

        from ...core.transfer.manager import COMPLET, OFFERT
        if transfer.state == OFFERT and transfer.direction == "in":
            nom = peer.label if peer else transfer.peer_id[:12] + "…"
            self.console.append(
                f"  {nom} propose « {transfer.manifest.name} » — "
                f"/accept {transfer.transfer_id[:8]}", C["pending"])
        elif transfer.state == COMPLET:
            self.console.append(
                f"  Transfert terminé : {transfer.manifest.name}", C["verified"])
        self.refresh_peers()

    def _on_media_action(self, action: str, transfer_id: str) -> None:
        """Traite un clic sur une bulle de transfert."""
        if action in ("accept", "reject"):
            asyncio.ensure_future(self._respond_transfer(transfer_id,
                                                          action == "accept"))
            return
        if action == "reveal":
            transfer = self.kernel.transfers.get(transfer_id)
            if transfer is None or not transfer.path:
                return
            from PyQt5.QtCore import QUrl
            from PyQt5.QtGui import QDesktopServices
            QDesktopServices.openUrl(QUrl.fromLocalFile(str(transfer.path.parent)))

    async def _respond_transfer(self, transfer_id: str, accept: bool) -> None:
        from ...core.kernel.kernel import KernelError
        try:
            await self.kernel.respond_to_offer(transfer_id, accept)
        except KernelError as error:
            self.messages.add_notice(f"Transfert : {error}")
            return
        bulle = self._media_bubbles.get(transfer_id)
        if bulle is not None:
            try:
                bulle.refresh()
            except RuntimeError:
                pass

    async def send_file(self, chemin: str) -> None:
        """Propose un fichier au correspondant courant."""
        from ...core.kernel.kernel import KernelError
        from ...core.transfer.media import human_size

        if self.active_kind != "peer" or not self.active_id:
            self.messages.add_notice(
                "Choisissez un correspondant avant de joindre un fichier.")
            return
        try:
            resultat = await self.kernel.send_file(self.active_id, Path(chemin))
        except KernelError as error:
            self.messages.add_notice(f"Envoi impossible : {error}")
            self.messages.scroll_to_end()
            return

        transfer = self.kernel.transfers.get(resultat["transfer_id"])
        if transfer is not None:
            bulle = self.messages.add_media(transfer, True, self._on_media_action)
            self._media_bubbles[transfer.transfer_id] = bulle
        m = resultat["manifest"]
        self.messages.add_notice(
            f"Proposé : {m.name} ({human_size(m.size)}). "
            "L'envoi démarrera dès acceptation.")
        self.messages.scroll_to_end()

    # --------------------------------------------------------------- rendu
    # --------------------------------------------------------------- rendu

    def refresh_all(self) -> None:
        self.refresh_peers()
        self.refresh_groups()
        self.refresh_status()

    def refresh_peers(self) -> None:
        unread = dict(self.kernel.messages.unread_summary())

        def rang(peer):
            """
            Ordre d'affichage : ce qui demande une action d'abord, ce qui est
            écarté en dernier. Trier par date de dernier contact ferait remonter
            un pair bloqué en tête de liste, ce qui n'a aucun sens à l'usage.
            """
            return (
                0 if unread.get(peer.peer_id) else 1,
                2 if peer.blocked else (0 if peer.is_alive() else 1),
                -peer.last_seen,
            )

        self.peer_list.sync_peers(sorted(self.kernel.registry.all(), key=rang), unread)
        if self.active_kind == "peer" and self.active_id:
            self.peer_list.select(self.active_id)
        self.refresh_status()

    def refresh_groups(self) -> None:
        self.group_list.sync_groups(self.kernel.groups.list_groups(),
                                    self.kernel.identity.peer_id)

    def refresh_status(self) -> None:
        if not self._closing:
            self.status_strip.update_status(self.kernel.status())

    def refresh_conversation_header(self, peer) -> None:
        """
        En-tête de conversation.

        Le bouton de connexion restait affiché même une fois le pair
        authentifié. Il ne s'affiche désormais que lorsqu'une action est
        réellement possible, et son intitulé dit laquelle.
        """
        lien = self.kernel.link_state(peer)
        self.conv_seal.set_peer(peer.peer_id, peer.state())
        self.conv_title.setText(peer.label)

        detail = {
            "connecté": "connecté — session ouverte",
            "authentifié": "authentifié — prêt à recevoir",
            "joignable": "pas encore authentifié",
            "sans adresse": "adresse inconnue — utilisez Chercher, ou sa carte",
            "bloqué": "bloqué — ses messages sont rejetés",
        }.get(lien, lien)
        if peer.trusted and lien in ("connecté", "authentifié"):
            detail += " · empreinte vérifiée"
        self.conv_state.setText(detail)
        self.conv_state.setStyleSheet(f"color: {trust_color(peer.state())};")

        self.verify_button.setVisible(not peer.trusted and not peer.blocked)
        besoin = lien in ("joignable", "sans adresse") and not peer.blocked
        self.connect_button.setVisible(besoin)
        self.connect_button.setEnabled(lien == "joignable")
        self.connect_button.setText("Authentifier")
        self.connect_button.setToolTip(
            "Échanger une preuve de possession de clé avec ce correspondant"
            if lien == "joignable" else
            "Adresse inconnue : cherchez-le sur le réseau ou chargez sa carte")

    def open_conversation(self, kind: str, identifier: str) -> None:
        self.active_kind, self.active_id = kind, identifier
        self.messages.clear()
        self._media_bubbles.clear()
        self.main_tabs.setCurrentIndex(0)

        if kind == "peer":
            peer = self.kernel.registry.get(identifier)
            if peer is None:
                return
            self.refresh_conversation_header(peer)
            self.composer.set_enabled(
                not peer.blocked,
                "Ce pair est bloqué — débloquez-le pour lui écrire" if peer.blocked else "")
            for stored in self.kernel.messages.conversation(identifier, 60):
                self.messages.add_message(
                    stored.content, stored.direction == "out", stored.timestamp,
                    delivered=stored.delivered, state=peer.state())
            if not peer.trusted and not peer.blocked:
                self.messages.add_notice(
                    "L'empreinte de ce correspondant n'a pas été vérifiée. "
                    "Le contenu est chiffré, mais rien ne garantit encore à qui.")
            for transfer in self.kernel.transfers.all():
                if transfer.peer_id == identifier:
                    bulle = self.messages.add_media(
                        transfer, transfer.direction == "out", self._on_media_action)
                    self._media_bubbles[transfer.transfer_id] = bulle
            self.kernel.messages.mark_read(identifier)
            self.refresh_peers()
        else:
            group = self.kernel.groups.get(identifier)
            if group is None:
                return
            self.conv_seal.set_peer(group.group_id, "approuvé")
            self.conv_title.setText(group.name)
            self.conv_state.setText(f"{len(group.members)} membres · chiffré par totem")
            self.conv_state.setStyleSheet(f"color: {C['slate']};")
            self.verify_button.setVisible(False)
            self.connect_button.setVisible(False)
            self.composer.set_enabled(True)
            for stored in self.kernel.messages.group_history(identifier, 60):
                author = None
                if stored.direction == "in":
                    sender = self.kernel.registry.get(stored.peer_id)
                    author = sender.label if sender else stored.peer_id[:12] + "…"
                self.messages.add_message(
                    stored.content, stored.direction == "out", stored.timestamp,
                    author=author, delivered=stored.delivered)
        self.messages.scroll_to_end()

    # -------------------------------------------------------------- actions

    async def send(self, text: str) -> None:
        if not self.active_id:
            return
        try:
            if self.active_kind == "peer":
                result = await self.kernel.send_text(self.active_id, text)
                self.messages.add_message(text, True, int(time.time()),
                                          delivered=result["delivered"])
                if not result["delivered"]:
                    self.messages.add_notice(
                        "Correspondant injoignable — le message part dès qu'il revient."
                        if not result["cid"] else
                        "Correspondant injoignable — message déposé hors-ligne.")
            else:
                result = await self.kernel.send_group(self.active_id, text)
                self.messages.add_message(text, True, int(time.time()), delivered=True)
                if result["queued"]:
                    self.messages.add_notice(
                        f"{result['delivered']} membre(s) joint(s), "
                        f"{result['queued']} injoignable(s).")
            self.messages.scroll_to_end()
            self.refresh_peers()
        except (KernelError, GroupError) as error:
            self.messages.add_notice(f"Envoi impossible : {error}")
            self.messages.scroll_to_end()

    async def connect_peer(self) -> None:
        if self.active_kind != "peer" or not self.active_id:
            return
        try:
            result = await self.kernel.connect(self.active_id)
        except PeerNotFoundError as error:
            self.messages.add_notice(str(error))
            return
        except KernelError as error:
            self.messages.add_notice(f"Connexion impossible : {error}")
            return
        self.messages.add_notice(
            f"Authentification engagée avec {result['peer']} ({result['endpoint']}).")
        self.messages.scroll_to_end()

    async def discover(self) -> None:
        """Cherche des correspondants, en rendant compte de chaque étape."""
        if self.kernel.discovery is None:
            self.notify("Le service de recherche n'est pas actif.")
            return
        self.notify("Recherche en cours sur le réseau local et l'annuaire…", duree_ms=0)
        result = await self.kernel.discovery.discover_all()
        self.refresh_peers()
        self.console.append(
            f"  Découverte : {result['nouveaux']} nouveau(x) correspondant(s).",
            C["verified"])

        nouveaux = result["nouveaux"]
        if nouveaux:
            self.notify(f"{nouveaux} nouveau(x) correspondant(s) trouvé(s).")
            return
        canaux = [nom for nom, actif in
                  (("réseau local", result["lan"]), ("annuaire", result["dht"]),
                   ("rendez-vous", result["ipfs"])) if actif]
        if canaux:
            self.notify(
                f"Aucun nouveau correspondant. Recherche effectuée via : "
                f"{', '.join(canaux)}.", "Ajouter manuellement", self.add_contact,
                duree_ms=7000)
        else:
            self.notify(
                "Aucun moyen de recherche disponible : ni réseau local, ni "
                "annuaire. Ajoutez un correspondant par son identifiant.",
                "Ajouter", self.add_contact, duree_ms=8000)

    def add_contact(self) -> None:
        dialog = AddContactDialog(self)
        if dialog.exec_() != AddContactDialog.Accepted:
            return
        alias, peer_id, endpoint = dialog.values
        peer = self.kernel.registry.add(peer_id, endpoint=endpoint or None,
                                        source="manuel")
        self.kernel.registry.set_alias(peer_id, alias)
        self.kernel._persist_peer(peer)
        self.refresh_peers()
        self.open_conversation("peer", peer_id)
        self.notify(f"« {alias} » ajouté."
                    + ("" if endpoint else " Adresse inconnue : cherchez-le sur "
                                           "le réseau pour pouvoir lui écrire."))

    def verify_peer(self) -> None:
        if self.active_kind != "peer" or not self.active_id:
            return
        peer = self.kernel.registry.get(self.active_id)
        if peer is None:
            return
        from ...core.crypto.sas import sas_phrase
        try:
            code = sas_phrase(self.kernel.identity, peer.peer_id)
        except Exception:
            code = None
        dialog = VerifyDialog(self.kernel.identity.peer_id,
                              self.kernel.identity.fingerprint,
                              peer.label, peer.peer_id, peer.fingerprint, code, self)
        outcome = dialog.exec_()
        if outcome == VerifyDialog.Accepted:
            peer.trusted = True
            self.kernel._persist_peer(peer)
            self.messages.add_notice(f"{peer.label} est approuvé.")
            self.notify(f"{peer.label} est approuvé — son identité est vérifiée.")
        elif outcome == 2:
            peer.blocked = True
            peer.trusted = False
            self.kernel.security.block(peer.peer_id)
            self.kernel._persist_peer(peer)
            self.messages.add_notice(f"{peer.label} est bloqué.")
            self.notify(f"{peer.label} est bloqué : ses messages seront rejetés.")
        self.refresh_peers()
        self.refresh_conversation_header(peer)
        self.composer.set_enabled(not peer.blocked)

    def create_group(self) -> None:
        dialog = GroupDialog("create", parent=self)
        if dialog.exec_() != GroupDialog.Accepted:
            return
        name, totem = dialog.values
        try:
            group = self.kernel.groups.create_group(name, totem)
        except GroupError as error:
            QMessageBox.warning(self, "Création impossible", str(error))
            return
        self.kernel.groups_repo.save(group)
        self.refresh_groups()
        self.tabs.setCurrentIndex(1)
        self.open_conversation("group", group.group_id)
        self.messages.add_notice(
            "Groupe créé. Transmettez le totem de vive voix, puis invitez vos "
            "correspondants depuis la console : /group invite "
            f"{group.name} <pair>")

    def join_group(self, known_name: str = "") -> None:
        dialog = GroupDialog("join", known_name=known_name or "", parent=self)
        if dialog.exec_() != GroupDialog.Accepted:
            return
        name, totem = dialog.values
        try:
            group = self.kernel.groups.join_group(name, totem)
        except GroupError:
            QMessageBox.warning(
                self, "Adhésion refusée",
                "Le totem ne correspond pas, ou aucune invitation n'a été reçue "
                "pour ce groupe.")
            return
        self.kernel.groups_repo.save(group)
        self.refresh_groups()
        self.tabs.setCurrentIndex(1)
        self.open_conversation("group", group.group_id)

    def _filtrer_pairs(self, motif: str) -> None:
        self.peer_list.filtre = motif.strip()
        self.peer_list._rendus = 0     # un nouveau filtre repart de la première page
        self.refresh_peers()

    def _charger_tous_les_pairs(self) -> None:
        """Rend l'intégralité de la liste, sur demande explicite."""
        total = self.peer_list.charger_tout()
        self.notify(f"{total} correspondants affichés.")

    def _peer_menu(self, position) -> None:
        """
        Menu contextuel d'un correspondant.

        Il ne proposait ni de renommer ni de se déconnecter : deux gestes
        courants qui n'étaient accessibles que par la console.
        """
        item = self.peer_list.itemAt(position)
        if item is None:
            return
        peer = self.kernel.registry.get(item.data(Qt.UserRole))
        if peer is None:
            return
        lien = self.kernel.link_state(peer)

        menu = QMenu(self)
        ouvrir = QAction("Ouvrir la conversation", self)
        ouvrir.triggered.connect(
            lambda: self.open_conversation("peer", peer.peer_id))
        menu.addAction(ouvrir)
        menu.addSeparator()

        renommer = QAction("Renommer…", self)
        renommer.triggered.connect(lambda: self._nommer(peer.peer_id))
        menu.addAction(renommer)

        verifier = QAction("Vérifier l'empreinte…", self)
        verifier.triggered.connect(lambda: (self.open_conversation("peer", peer.peer_id),
                                            self.verify_peer()))
        menu.addAction(verifier)

        if peer.trusted:
            retirer = QAction("Retirer l'approbation", self)
            retirer.triggered.connect(lambda: self._set_trusted(peer, False))
            menu.addAction(retirer)
        menu.addSeparator()

        if lien in ("connecté", "authentifié"):
            deconnecter = QAction("Se déconnecter", self)
            deconnecter.setStatusTip(
                "Ferme la session avec ce correspondant sans l'oublier")
            deconnecter.triggered.connect(lambda: asyncio.ensure_future(
                self._deconnecter(peer.peer_id)))
            menu.addAction(deconnecter)
        elif lien == "joignable":
            connecter = QAction("Authentifier", self)
            connecter.triggered.connect(lambda: asyncio.ensure_future(
                self._connect_specific(peer.peer_id)))
            menu.addAction(connecter)

        sonder = QAction("Tester la présence", self)
        sonder.triggered.connect(lambda: asyncio.ensure_future(
            self._sonder(peer.peer_id)))
        menu.addAction(sonder)

        copier = QAction("Copier son identifiant", self)
        copier.triggered.connect(lambda: self._copier_identifiant(peer))
        menu.addAction(copier)
        menu.addSeparator()

        if peer.blocked:
            unblock = QAction("Débloquer", self)
            unblock.triggered.connect(lambda: self._set_blocked(peer, False))
            menu.addAction(unblock)
        else:
            block = QAction("Bloquer", self)
            block.triggered.connect(lambda: self._set_blocked(peer, True))
            menu.addAction(block)

        oublier = QAction("Retirer de la liste", self)
        oublier.setStatusTip("Oublie ce correspondant ; l'historique est conservé")
        oublier.triggered.connect(lambda: self._oublier(peer))
        menu.addAction(oublier)
        menu.exec_(self.peer_list.mapToGlobal(position))

    async def _deconnecter(self, peer_id: str) -> None:
        """Ferme la session avec un correspondant, sans l'oublier."""
        peer = self.kernel.registry.get(peer_id)
        if peer is None:
            return
        if peer.endpoint and self.kernel.transport is not None:
            await self.kernel.transport.disconnect(peer.endpoint)
        # L'authentification porte sur la session : elle tombe avec elle.
        peer.authenticated = False
        self.kernel.sessions.drop(peer_id)
        self.kernel._persist_peer(peer)
        self.refresh_peers()
        if self.active_id == peer_id:
            self.refresh_conversation_header(peer)
        self.notify(f"Session fermée avec {peer.label}. "
                    "Il reste dans votre liste.")

    async def _sonder(self, peer_id: str) -> None:
        peer = self.kernel.registry.get(peer_id)
        if peer is None or not peer.endpoint:
            self.notify("Adresse inconnue : impossible de tester la présence.")
            return
        self.notify(f"Test de présence vers {peer.label}…", duree_ms=0)
        latence = await self.kernel.ping(peer_id)
        self.refresh_peers()
        self.notify(f"{peer.label} répond en {latence:.0f} ms." if latence
                    else f"{peer.label} ne répond pas — probablement hors ligne.")

    def _copier_identifiant(self, peer) -> None:
        from PyQt5.QtWidgets import QApplication
        QApplication.clipboard().setText(peer.peer_id)
        self.notify(f"Identifiant de {peer.label} copié.")

    def _set_trusted(self, peer, trusted: bool) -> None:
        peer.trusted = trusted
        self.kernel._persist_peer(peer)
        self.refresh_peers()
        if self.active_id == peer.peer_id:
            self.refresh_conversation_header(peer)
        self.notify(f"Approbation retirée pour {peer.label}." if not trusted
                    else f"{peer.label} est approuvé.")

    def _oublier(self, peer) -> None:
        from PyQt5.QtWidgets import QMessageBox
        reponse = QMessageBox.question(
            self, "Retirer de la liste",
            f"Retirer {peer.label} de vos correspondants ?\n\n"
            "L'historique de vos échanges est conservé. Vous pourrez le "
            "réajouter par son identifiant ou sa carte.",
            QMessageBox.Yes | QMessageBox.No, QMessageBox.No)
        if reponse != QMessageBox.Yes:
            return
        libelle = peer.label
        self.kernel.registry.remove(peer.peer_id)
        if self.kernel.peers_repo is not None:
            self.kernel.peers_repo.delete(peer.peer_id)
        if self.active_id == peer.peer_id:
            self.active_kind = self.active_id = None
            self.messages.clear()
            self.conv_title.setText("Aucune conversation")
            self.conv_state.setText("Choisissez un correspondant à gauche")
            self.composer.set_enabled(False, "Choisissez un correspondant")
        self.refresh_peers()
        self.notify(f"{libelle} retiré de la liste.")

    async def _connect_specific(self, peer_id: str) -> None:
        self.open_conversation("peer", peer_id)
        await self.connect_peer()

    def _set_blocked(self, peer, blocked: bool) -> None:
        peer.blocked = blocked
        if blocked:
            peer.trusted = False
            self.kernel.security.block(peer.peer_id)
        else:
            self.kernel.security.unblock(peer.peer_id)
        self.kernel._persist_peer(peer)
        self.refresh_peers()
        if self.active_id == peer.peer_id:
            self.refresh_conversation_header(peer)
            self.composer.set_enabled(not blocked)

    def lock_node(self) -> None:
        self.kernel.lock()  # l'événement déclenche l'écran de verrouillage

    def show_lock_screen(self) -> None:
        """
        Affiche l'écran de verrouillage.

        Deux précautions. Les dialogues encore ouverts sont refermés, sans quoi
        ils restaient visibles — et modaux — devant l'écran de saisie, qui ne
        recevait alors jamais le clavier. Et la fenêtre principale est masquée :
        laisser la conversation visible derrière ne verrouillerait rien.
        """
        if getattr(self, "_lock_dialog", None) is not None:
            self._lock_dialog.raise_()
            self._lock_dialog.activateWindow()
            return

        from PyQt5.QtWidgets import QApplication, QDialog
        for widget in QApplication.instance().topLevelWidgets():
            if isinstance(widget, QDialog) and widget.isVisible():
                widget.reject()

        self.setVisible(False)
        dialog = UnlockDialog(self.kernel.access.has_totp, self.kernel.access, self)
        dialog.setWindowIcon(logo_icon())
        self._lock_dialog = dialog
        dialog.finished.connect(self._on_lock_closed)
        dialog.open()
        dialog.raise_()
        dialog.activateWindow()

    def _on_lock_closed(self, issue: int) -> None:
        self._lock_dialog = None
        if issue == UnlockDialog.Accepted:
            self.setVisible(True)
            self.raise_()
            self.activateWindow()
            self.kernel.access.touch()
            self.kernel.bus.emit("access.unlocked")
            self.refresh_all()
            self.notify("Nœud déverrouillé.")
        else:
            self.request_close()

    def export_card(self) -> None:
        """Produit l'image de carte à envoyer aux correspondants."""
        from PyQt5.QtWidgets import QFileDialog

        from ...core.crypto.sas import sas_phrase
        from ...services import identity_card as carte

        defaut = (self.kernel.config.get("node.alias") or "ma") + "-carte.png"
        chemin, _ = QFileDialog.getSaveFileName(
            self, "Enregistrer ma carte", defaut, "Image PNG (*.png)")
        if not chemin:
            return

        code = None
        if self.active_kind == "peer" and self.active_id:
            try:
                code = sas_phrase(self.kernel.identity, self.active_id)
            except Exception:
                code = None
        hote = self.kernel.public_ip or "127.0.0.1"
        point = (f"{hote}:{self.kernel.transport.port}"
                 if self.kernel.transport else None)
        onion = self.kernel.tor.hidden.onion_address if self.kernel.tor else None
        try:
            produite = carte.render(
                self.kernel.identity, Path(chemin),
                alias=self.kernel.config.get("node.alias") or "",
                endpoint=point, onion=onion, sas=code)
        except Exception as error:
            QMessageBox.warning(self, "Carte", f"Production impossible : {error}")
            return
        QMessageBox.information(
            self, "Carte enregistrée",
            f"{produite}\n\nVous pouvez l'envoyer par courriel ou messagerie.\n\n"
            "Rappel : une carte reçue par un canal interceptable ne prouve pas "
            "qui vous écrit. Seul le code court, comparé de vive voix, le prouve.")

    def import_card(self) -> None:
        """Charge la carte d'un correspondant et l'enregistre après confirmation."""
        dialog = CardImportDialog(self.kernel.registry, self)
        if dialog.exec_() != CardImportDialog.Accepted or dialog.verdict is None:
            return
        card = dialog.verdict.card
        peer = self.kernel.registry.add(card.peer_id, endpoint=card.endpoint,
                                        onion_address=card.onion, source="carte")
        if card.alias and not peer.alias:
            self.kernel.registry.set_alias(card.peer_id, card.alias)
        self.kernel._persist_peer(peer)
        self.refresh_peers()
        self.open_conversation("peer", card.peer_id)
        self.messages.add_notice(
            f"{peer.label} enregistré depuis sa carte. Comparez maintenant le code "
            "court de vive voix : bouton « Vérifier l'empreinte ».")

    def _copy_identity(self) -> None:
        from PyQt5.QtWidgets import QApplication
        QApplication.clipboard().setText(self.kernel.identity.peer_id)
        self.console.append("  Identifiant copié dans le presse-papiers.", C["verified"])
        self.notify(
            "Identifiant copié. Collez-le dans un courriel ou un message pour "
            "que votre correspondant vous ajoute.", "Envoyer plutôt ma carte",
            self.export_card, duree_ms=8000)

    # --------------------------------------------------------------- console

    async def run_command(self, line: str) -> None:
        """Exécute une commande du registre, la même que celle de la console."""
        if not line.startswith("/"):
            self.console.append("  Les commandes commencent par « / ». Tapez /help.",
                                C["pending"])
            return
        import shlex
        try:
            tokens = shlex.split(line)
        except ValueError:
            tokens = line.split()

        command = self.registry.resolve(tokens[0])
        if command is None:
            suggestion = self.registry.suggest(tokens[0])
            self.console.append(f"  Commande inconnue : {tokens[0]}", C["danger"])
            if suggestion:
                self.console.append(f"  Vouliez-vous dire {suggestion} ?", C["slate"])
            return

        context = CommandContext(kernel=self.kernel, console=self.console_bridge, raw=line)
        try:
            command.check(tokens[1:])
            output = await command.execute(context, tokens[1:])
        except CommandError as error:
            self.console.append(f"  {error}", C["danger"])
            return
        except Exception as error:  # une commande fautive ne doit pas tuer l'interface
            self.console.append(f"  Erreur interne : {error}", C["danger"])
            return
        if output:
            self.console.append(output)
        self.refresh_all()

    def _announce_boot(self) -> None:
        report = self.boot_report
        self.console.append("  Nœud démarré.", C["verified"])
        self.console.append(f"  Transport : {report.get('transport', '—')}")
        for warning in report.get("warnings", []):
            self.console.append(f"  · {warning}", C["pending"])
        if report.get("identity_created"):
            self.console.append(
                "  Nouvelle identité créée. Sauvegardez identity.key : sa perte est "
                "définitive.", C["pending"])
        if report.get("offline_collected"):
            self.console.append(
                f"  {report['offline_collected']} message(s) différé(s) relevé(s).",
                C["verified"])

    # ------------------------------------------------------------------ arrêt

    def request_close(self) -> None:
        self._closing = True
        self.close()

    def closeEvent(self, event) -> None:  # noqa: N802 - API Qt
        self._closing = True
        self._timer.stop()
        event.accept()
