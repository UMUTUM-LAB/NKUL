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
import contextlib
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
from .calls import (
    CallPanel, CallSummaryDialog, IncomingCallDialog, OutgoingCallDialog,
    verifier_capacites,
)
from .commands import CommandCatalog, DashboardDialog
from .groups import (
    GroupCreateDialog, GroupInviteDialog, GroupJoinDialog, GroupMembersDialog,
)
from .logo import logo_icon, logo_pixmap
from .notify import NotificationCenter, Politique, Urgence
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
        self.passphrase = None       # jamais conservée — voir MainWindow
        self.active_peer = None
        self.debug = False
        self.log_buffer: list[str] = []

    def stop(self) -> None:
        self.window.request_close()


class MainWindow(QMainWindow):
    """Fenêtre principale : identité, correspondants, conversation, console."""

    def __init__(self, kernel, passphrase: str, boot_report: dict) -> None:
        """
        La phrase secrète est reçue mais **délibérément non conservée**.

        Une chaîne Python ne peut pas être effacée, et elle est susceptible
        d'être internée : la garder en attribut la laissait lisible dans la
        mémoire du processus pendant toute la session, pour un usage rare. Les
        opérations qui en ont besoin la redemandent.

        L'argument subsiste pour ne pas rompre la signature avec l'appelant, qui
        vient de la saisir.
        """
        super().__init__()
        self.kernel = kernel
        self.passphrase = None
        del passphrase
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

        self.notifications = NotificationCenter(Politique(
            active=kernel.config.get("ui.notifications", True),
            contenu_visible=kernel.config.get("ui.notification_contenu", True),
            son=kernel.config.get("ui.notification_son", True)), self)
        self.notifications.ouvrir_demande.connect(self._reveler)
        self.notifications.conversation_demande.connect(
            lambda pid: self.open_conversation("peer", pid))
        self.notifications.verrouiller_demande.connect(self.lock_node)
        self.notifications.quitter_demande.connect(self.request_close)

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
        correspondants.addSeparator()
        self._action(correspondants, "Appeler…",
                     lambda: asyncio.ensure_future(self.place_call(False)))
        self._action(correspondants, "Appel vidéo…",
                     lambda: asyncio.ensure_future(self.place_call(True)))
        self._action(correspondants, "Raccrocher",
                     lambda: asyncio.ensure_future(self.hang_up()))
        correspondants.addSeparator()
        self._action(correspondants, "Inviter dans le groupe…", self.invite_to_group)
        self._action(correspondants, "Membres du groupe…", self.show_group_members)

        outils = barre.addMenu("&Outils")
        self._action(outils, "Tableau de bord…", self.open_dashboard,
                     "Réseau, sécurité, anonymat, transferts", raccourci="Ctrl+D")
        self._action(outils, "Catalogue des commandes…", self.open_catalog,
                     "Les 65 capacités du nœud, avec leur aide", raccourci="Ctrl+K")
        outils.addSeparator()
        self._action(outils, "Transferts en cours…",
                     lambda: self._executer_commande("/transfers"))
        self._action(outils, "Journal de sécurité…",
                     lambda: self._executer_commande("/audit 30"))
        self._action(outils, "Messages en attente…",
                     lambda: self._executer_commande("/queue"))
        self._action(outils, "Base de données…",
                     lambda: self._executer_commande("/db stats"))
        self._action(outils, "État du stockage distribué…",
                     lambda: self._executer_commande("/ipfs status"))
        outils.addSeparator()
        self._action(outils, "Vérifier Tor…", lambda: self._executer_commande("/tor check"))
        self._action(outils, "Renouveler mes clés de session",
                     lambda: self._executer_commande("/rotate"))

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

    def open_catalog(self) -> None:
        """Catalogue complet : aucune capacité du noyau n'est hors de portée."""
        CommandCatalog(self.kernel, self.console_bridge, self.registry, self).exec_()
        self.refresh_all()

    def open_dashboard(self) -> None:
        DashboardDialog(self.kernel, self).exec_()

    def _executer_commande(self, ligne: str) -> None:
        """
        Lance une commande et affiche son résultat dans l'onglet Console.

        Les entrées de menu qui n'ont pas de fenêtre dédiée passent par là :
        l'utilisateur obtient le même résultat qu'en console, sans avoir à
        connaître la syntaxe.
        """
        self.main_tabs.setCurrentIndex(1)
        asyncio.ensure_future(self.run_command(ligne))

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
        self.group_list.setContextMenuPolicy(Qt.CustomContextMenu)
        self.group_list.customContextMenuRequested.connect(self._group_menu)
        group_layout.addWidget(self.group_list, 1)
        actions = QHBoxLayout()
        actions.setContentsMargins(10, 8, 10, 10)
        actions.setSpacing(7)
        create = QPushButton("Créer")
        style_button(create, "quiet")
        create.setMinimumHeight(30)
        create.setToolTip("Créer un groupe protégé par un totem")
        create.clicked.connect(self.create_group)
        actions.addWidget(create, 1)
        join = QPushButton("Rejoindre")
        style_button(join, "quiet")
        join.setMinimumHeight(30)
        join.setToolTip("Rejoindre un groupe dont on vous a dicté le totem")
        join.clicked.connect(lambda: self.join_group())
        actions.addWidget(join, 1)
        self.group_invite = QPushButton("Inviter")
        style_button(self.group_invite, "quiet")
        self.group_invite.setMinimumHeight(30)
        self.group_invite.setToolTip("Transmettre la clé du groupe à des correspondants")
        self.group_invite.clicked.connect(self.invite_to_group)
        self.group_invite.setEnabled(False)
        actions.addWidget(self.group_invite, 1)
        group_layout.addLayout(actions)
        self.group_list.selected.connect(
            lambda kind, gid: self.group_invite.setEnabled(True))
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

        self.call_audio_button = QPushButton("Appeler")
        self.call_audio_button.setFont(ui_font(9))
        self.call_audio_button.setToolTip(
            "Appel audio — liaison directe, votre adresse sera visible")
        self.call_audio_button.clicked.connect(
            lambda: asyncio.ensure_future(self.place_call(False)))
        self.call_audio_button.setVisible(False)
        head.addWidget(self.call_audio_button)

        self.call_video_button = QPushButton("Vidéo")
        self.call_video_button.setFont(ui_font(9))
        self.call_video_button.setToolTip("Appel vidéo")
        self.call_video_button.clicked.connect(
            lambda: asyncio.ensure_future(self.place_call(True)))
        self.call_video_button.setVisible(False)
        head.addWidget(self.call_video_button)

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

        self.group_invite_button = QPushButton("Inviter")
        self.group_invite_button.setFont(ui_font(9))
        self.group_invite_button.setToolTip(
            "Transmettre la clé du groupe à des correspondants")
        self.group_invite_button.clicked.connect(self.invite_to_group)
        self.group_invite_button.setVisible(False)
        head.addWidget(self.group_invite_button)

        self.group_members_button = QPushButton("Membres")
        self.group_members_button.setFont(ui_font(9))
        self.group_members_button.clicked.connect(self.show_group_members)
        self.group_members_button.setVisible(False)
        head.addWidget(self.group_members_button)
        layout.addWidget(self.conv_header)

        self.call_panel = CallPanel()
        self.call_panel.raccrocher.clicked.connect(
            lambda: asyncio.ensure_future(self.hang_up()))
        layout.addWidget(self.call_panel)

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
        bus.subscribe("call.incoming", self._on_call_incoming)
        bus.subscribe("call.active", self._on_call_active)
        bus.subscribe("call.media", self._on_call_media)
        bus.subscribe("call.refused_untrusted", self._on_appel_inconnu_refuse)
        bus.subscribe("security.rejected", self._on_rejet)
        from ...core.erreurs import abonner
        abonner(lambda entree: QTimer.singleShot(0, lambda: self._on_erreur_interne(entree)))
        bus.subscribe("peer.version", self._on_version_differente)
        bus.subscribe("call.video_remote", self._on_video_distante)
        bus.subscribe("call.video_local", self._on_video_locale)
        bus.subscribe("call.rejected", self._on_call_rejected)
        bus.subscribe("call.ended", self._on_call_ended)
        bus.subscribe("peer.pong", lambda peer: self._on_presence(peer))
        bus.subscribe("peers.probed", lambda count: None)
        bus.subscribe("access.locked", lambda raison="": self.show_lock_screen())

    def _on_message(self, peer, text, message=None) -> None:
        if self.kernel.is_locked and getattr(self, "_lock_dialog", None) is not None:
            self._lock_dialog.signaler_message()
        self.notifications.message_recu(
            self, peer, text,
            self.active_id if self.active_kind == "peer" else None,
            self.kernel.is_locked)
        if self.active_kind == "peer" and self.active_id == peer.peer_id:
            self.messages.add_message(text, False, int(time.time()),
                                      state=peer.state())
            self.messages.scroll_to_end()
            self.kernel.messages.mark_read(peer.peer_id)
        self.refresh_peers()

    def _on_group_message(self, peer, group, text) -> None:
        self.notifications.message_groupe(
            self, peer, group, text,
            self.active_id if self.active_kind == "group" else None,
            self.kernel.is_locked)
        if self.active_kind == "group" and self.active_id == group.group_id:
            self.messages.add_message(text, False, int(time.time()),
                                      author=peer.label, state=peer.state())
            self.messages.scroll_to_end()

    async def _attendre_dialogue(self, dialog) -> int:
        """
        Ouvre un dialogue modal et ATTEND sa réponse, sans boucle imbriquée.

        `exec_()` lance une boucle d'événements Qt imbriquée. Appelé pendant
        qu'une tâche asyncio s'exécute — dans une coroutine, ou dans un
        gestionnaire d'événement du noyau déclenché par le réseau — il fait
        repartir d'autres tâches à l'intérieur de celle-ci : « Cannot enter into
        task … while another task is being executed ». `open()` rend la main
        aussitôt ; la réponse arrive par le signal `finished`.
        """
        futur = asyncio.get_running_loop().create_future()

        def _fin(resultat: int) -> None:
            if not futur.done():
                futur.set_result(resultat)

        dialog.finished.connect(_fin)
        dialog.open()
        return await futur

    def _on_invited(self, peer, name) -> None:
        self.console.append(f"  {peer.label} vous invite au groupe « {name} ».",
                            C["pending"])
        # Ouvert sans boucle imbriquée : ce gestionnaire s'exécute au milieu du
        # traitement réseau de l'invitation.
        question = QMessageBox(
            QMessageBox.Question, "Invitation",
            f"{peer.label} vous invite au groupe « {name} ».\n\n"
            "Pour le rejoindre, il vous faut le totem, transmis de vive voix.\n"
            "Le saisir maintenant ?",
            QMessageBox.Yes | QMessageBox.No, self)
        question.setAttribute(Qt.WA_DeleteOnClose)
        question.finished.connect(
            lambda r: QTimer.singleShot(0, lambda: self.join_group(name))
            if r == QMessageBox.Yes else None)
        question.open()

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
        nom = nom.strip()

        porteur = self.kernel.registry.porteur(nom)
        if porteur is not None and porteur.peer_id != peer_id:
            # Un nom ne désigne qu'un seul correspondant : le réattribuer le
            # retire au précédent. L'utilisateur doit le savoir avant, non le
            # découvrir en voyant un contact perdre son nom.
            reponse = QMessageBox.question(
                self, "Ce nom est déjà pris",
                f"« {nom} » désigne déjà un autre correspondant "
                f"(empreinte {porteur.fingerprint}).\n\n"
                "Continuer le lui retirera : il n'apparaîtra plus que sous son "
                "identifiant.",
                QMessageBox.Yes | QMessageBox.No, QMessageBox.No)
            if reponse != QMessageBox.Yes:
                return

        depossedes = self.kernel.registry.set_alias(peer_id, nom)
        self.kernel._persist_peer(peer)
        self.refresh_peers()
        if self.active_id == peer_id:
            self.refresh_conversation_header(peer)
        self.notify(f"Correspondant enregistré sous « {nom} »."
                    + (f" Le nom a été retiré à {len(depossedes)} autre(s)."
                       if depossedes else ""))

    def _on_auth_failed(self, peer) -> None:
        self.console.append(f"  Échec d'authentification avec {peer.label}.", C["danger"])

    # ------------------------------------------------------------- appels

    async def place_call(self, video: bool = False) -> None:
        """Propose un appel au correspondant de la conversation ouverte."""
        from ...core.kernel.kernel import KernelError

        if self.active_kind != "peer" or not self.active_id:
            return
        peer = self.kernel.registry.get(self.active_id)
        if peer is None or not verifier_capacites(self):
            return

        confirmation = OutgoingCallDialog(peer, video,
                                          self.kernel.anonymity_enabled, self)
        if await self._attendre_dialogue(confirmation) != OutgoingCallDialog.Accepted:
            return
        try:
            await self.kernel.place_call(peer.peer_id, video)
        except KernelError as erreur:
            self.notify(f"Appel impossible : {erreur}", duree_ms=7000)
            return
        self.notify(f"Appel en cours vers {peer.label}…", duree_ms=0)

    def _on_call_incoming(self, peer, session, video) -> None:
        """Fait sonner, et laisse l'utilisateur décider."""
        if self.kernel.is_locked and getattr(self, "_lock_dialog", None) is not None:
            self._lock_dialog.signaler_appel()
        self.notifications.appel_entrant(self, peer, video, self.kernel.is_locked)
        if not self.kernel.is_locked:
            self._reveler()
        # La sonnerie s'ouvre SANS boucle imbriquée : ce gestionnaire s'exécute
        # au milieu du traitement réseau de la proposition d'appel.
        dialog = IncomingCallDialog(peer, video, self)
        dialog.setAttribute(Qt.WA_DeleteOnClose)

        def _decision(resultat: int) -> None:
            accepte = resultat == IncomingCallDialog.Accepted
            asyncio.ensure_future(
                self.kernel.answer_call(session.call_id, accepte))
            if not accepte:
                self.notify(f"Appel de {peer.label} refusé.")

        dialog.finished.connect(_decision)
        dialog.open()

    # Rejets qu'il faut porter à la connaissance de l'utilisateur : ils
    # signalent presque toujours une incompatibilité, jamais un simple aléa.
    _REJETS_EXPLIQUES = {
        "BAD_SIGNATURE": "signature jugée invalide",
        "UNSUPPORTED_VERSION": "version de protocole inconnue",
        "DOWNGRADE": "format de message trop ancien",
        "DECRYPT_FAIL": "message indéchiffrable",
        "NOT_FOR_US": "message destiné à un AUTRE nœud",
    }

    def _on_rejet(self, code, peer_id=None) -> None:
        """
        Rend visible un rejet qui, autrement, passerait inaperçu.

        Un message rejeté ne renvoie aucun code à son émetteur — c'est voulu,
        pour ne rien apprendre à un attaquant. Mais côté destinataire, se taire
        laissait l'utilisateur devant une authentification qui « ne donne
        rien ». Un avis par correspondant et par cause, au plus une fois par
        minute.
        """
        import time as _time

        if code not in self._REJETS_EXPLIQUES:
            return
        cle = (code, peer_id)
        dernier = getattr(self, "_avis_rejets", {}).get(cle, 0.0)
        if _time.monotonic() - dernier < 60:
            return
        self._avis_rejets = {**getattr(self, "_avis_rejets", {}), cle: _time.monotonic()}
        peer = self.kernel.registry.get(peer_id) if peer_id else None
        nom = peer.label if peer else "un correspondant"
        import nkul
        if code == "NOT_FOR_US":
            # Une trame qu'on ne peut pas ouvrir parce qu'elle vise quelqu'un
            # d'autre : presque toujours, deux nœuds partagent la même adresse.
            texte = (f"Reçu un message destiné à un autre nœud, sur votre port "
                     f"{self.kernel.transport.port}. Deux nœuds utilisent sans "
                     "doute le même port, ou une ancienne instance de NKUL tourne "
                     "encore : chaque nœud doit avoir son propre port.")
        else:
            texte = (f"Message de {nom} rejeté : {self._REJETS_EXPLIQUES[code]}. "
                     f"Vérifiez que vous utilisez tous deux la même version de NKUL "
                     f"(celle-ci : {nkul.__version__}).")
        self.console.append(f"  {texte}", C["pending"])
        self.notify(texte, duree_ms=9000)

    def _on_erreur_interne(self, entree: dict) -> None:
        """Annonce une erreur interne ; le détail est dans le journal et /erreurs."""
        import time as _time

        cle = (entree["contexte"], entree["type"])
        if _time.monotonic() - getattr(self, "_avis_erreurs", {}).get(cle, 0.0) < 60:
            return
        self._avis_erreurs = {**getattr(self, "_avis_erreurs", {}), cle: _time.monotonic()}
        texte = (f"Erreur interne pendant : {entree['contexte']} — "
                 f"{entree['type']}: {entree['message'][:120]}. "
                 "Tapez /erreurs dans la console pour le détail à transmettre.")
        self.console.append(f"  ⚠ {texte}", C["danger"])
        self.notify(texte, duree_ms=12000)

    def _on_version_differente(self, peer, version, locale) -> None:
        texte = (f"{peer.label} utilise NKUL {version}, vous {locale}. "
                 "Des versions différentes peuvent ne pas se comprendre : "
                 "installez la même version des deux côtés.")
        self.console.append(f"  {texte}", C["pending"])
        self.notify(texte, duree_ms=10000)

    def _on_appel_inconnu_refuse(self, peer, connu) -> None:
        """Un appel écarté ne doit plus l'être en silence."""
        if connu:
            texte = (f"Appel de {peer.label} refusé : la ré-authentification "
                     "n'a pas abouti. Vérifiez que son nœud est joignable.")
        else:
            texte = (f"Appel refusé d'un correspondant inconnu ({peer.label}). "
                     "Pour recevoir ses appels, authentifiez-le et donnez-lui "
                     "un nom.")
        self.console.append(f"  {texte}", C["pending"])
        self.notify(texte, duree_ms=9000)

    def _on_call_media(self, session, etat) -> None:
        """État des organes de l'appel : micro, haut-parleur, caméra."""
        if self.call_panel.session is session:
            self.call_panel.afficher_etat_media(etat)

    def _on_video_distante(self, session, image) -> None:
        if self.call_panel.session is session:
            self.call_panel.afficher_distante(image)

    def _on_video_locale(self, session, image) -> None:
        if self.call_panel.session is session:
            self.call_panel.afficher_locale(image)

    def _on_call_active(self, peer, session) -> None:
        self.call_panel.demarrer(session, peer.label if peer else "correspondant")
        etat = getattr(session, "media_etat", None)
        if etat:
            self.call_panel.afficher_etat_media(etat)
        self.toast.hide()
        if self.active_kind == "peer" and peer is not None \
                and self.active_id == peer.peer_id:
            self.messages.add_notice("Appel en cours.")
            self.messages.scroll_to_end()

    def _on_call_rejected(self, peer, session, motif) -> None:
        self.call_panel.arreter()
        nom = peer.label if peer else "le correspondant"
        self.notify(f"{nom} n'a pas pris l'appel — {motif}.", duree_ms=6000)

    def _on_call_ended(self, peer, session, resume) -> None:
        self.call_panel.arreter()
        nom = peer.label if peer else "correspondant"
        if resume.get("durée_s", 0) >= 2:
            resume_appel = CallSummaryDialog(nom, resume, self)
            resume_appel.setAttribute(Qt.WA_DeleteOnClose)
            resume_appel.open()          # sans boucle imbriquée : voir _attendre_dialogue
        else:
            self.notify(f"Appel terminé avec {nom}.")

    async def hang_up(self) -> None:
        await self.kernel.end_call()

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

        gid = transfer.manifest.groupe_id
        if gid:
            # Fichier de groupe : sa place est dans le fil du groupe.
            if (self.active_kind == "group"
                    and self._groupe_id(self.active_id) == gid
                    and transfer in self._transferts_du_groupe(gid)):
                nouvelle = self.messages.add_media(
                    transfer, transfer.direction == "out", self._on_media_action)
                self._media_bubbles[transfer.transfer_id] = nouvelle
                self.messages.scroll_to_end()
        elif self.active_kind == "peer" and self.active_id == transfer.peer_id:
            nouvelle = self.messages.add_media(
                transfer, transfer.direction == "out", self._on_media_action)
            self._media_bubbles[transfer.transfer_id] = nouvelle
            self.messages.scroll_to_end()

        from ...core.transfer.manager import COMPLET, OFFERT
        if transfer.state == OFFERT and transfer.direction == "in":
            nom = peer.label if peer else transfer.peer_id[:12] + "…"
            groupe = self.kernel.groups.get(gid) if gid else None
            ou = f" dans le groupe « {groupe.name} »" if groupe else ""
            self.console.append(
                f"  {nom} propose « {transfer.manifest.name} »{ou} — "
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

        if self.active_kind == "group" and self.active_id:
            await self._envoyer_fichier_au_groupe(chemin)
            return
        if self.active_kind != "peer" or not self.active_id:
            self.messages.add_notice(
                "Ouvrez une conversation — avec un correspondant ou un groupe — "
                "avant de joindre un fichier.")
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

    async def _envoyer_fichier_au_groupe(self, chemin: str) -> None:
        """
        Joint un fichier dans le groupe courant.

        Il apparaît chez chaque membre DANS ce groupe — non dans sa
        conversation personnelle avec l'expéditeur —, et chacun l'accepte ou le
        refuse librement.
        """
        from ...core.kernel.kernel import KernelError
        from ...core.transfer.media import human_size

        try:
            resultat = await self.kernel.send_file_to_group(self.active_id, Path(chemin))
        except KernelError as erreur:
            self.messages.add_notice(f"Envoi impossible : {erreur}")
            self.messages.scroll_to_end()
            return

        manifeste = resultat["manifest"]
        if manifeste is not None:
            for transfer in self._transferts_du_groupe(manifeste.groupe_id):
                if (transfer.manifest.sha256 == manifeste.sha256
                        and transfer.transfer_id not in self._media_bubbles):
                    self._media_bubbles[transfer.transfer_id] = self.messages.add_media(
                        transfer, True, self._on_media_action)
            self.messages.add_notice(
                f"Joint au groupe : {manifeste.name} ({human_size(manifeste.size)}), "
                f"proposé à {', '.join(resultat['proposes'])}.")
        if resultat["echecs"]:
            self.messages.add_notice(
                "Non proposé à : " + " ; ".join(f"{n} ({e})" for n, e in resultat["echecs"]))
        self.messages.scroll_to_end()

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
        self.notifications.majuscule_non_lus(sum(unread.values()))
        if self.active_kind == "peer" and self.active_id:
            self.peer_list.select(self.active_id)
        self.refresh_status()

    def refresh_groups(self) -> None:
        self.group_list.sync_groups(self.kernel.groups.list_groups(),
                                    self.kernel.identity.peer_id)

    def refresh_status(self) -> None:
        # Le minuteur peut encore sonner pendant l'arrêt du nœud : la base est
        # alors fermée, et une exception levée dans un rappel Qt fait avorter
        # tout le programme. Rien à rafraîchir sur un nœud arrêté.
        if self._closing or not getattr(self.kernel, "running", True):
            return
        etat = self.kernel.status()
        self.status_strip.update_status(etat)
        self.notifications.majuscule_etat(
            "verrouillé" if self.kernel.is_locked
            else f"{etat['pairs_actifs']} correspondant(s) joignable(s)")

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

        self.group_invite_button.setVisible(False)
        self.group_members_button.setVisible(False)
        # L'appel exige une authentification : il révèle l'adresse réseau.
        appelable = lien in ("connecté", "authentifié") and not peer.blocked
        self.call_audio_button.setVisible(appelable)
        self.call_video_button.setVisible(appelable)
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
            if not peer.trusted and not peer.blocked:
                self.messages.add_notice(
                    "L'empreinte de ce correspondant n'a pas été vérifiée. "
                    "Le contenu est chiffré, mais rien ne garantit encore à qui.")
            self._remplir_fil(identifier, peer)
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
            self.call_audio_button.setVisible(False)
            self.call_video_button.setVisible(False)
            self.group_invite_button.setVisible(True)
            self.group_members_button.setVisible(True)
            self.composer.set_enabled(True)
            self._remplir_fil_groupe(identifier)
        self.messages.scroll_to_end()

    def _remplir_fil(self, peer_id: str, peer) -> None:
        """
        Compose le fil en ordre chronologique, messages et fichiers mêlés.

        Les deux natures étaient rendues l'une après l'autre : tous les fichiers
        se retrouvaient en bas du fil, et un message envoyé après un fichier
        s'affichait au-dessus de lui. L'ordre affiché ne correspondait donc pas
        à l'ordre réel des échanges.

        Les entrées textuelles de type « fichier » sont écartées : la fiche de
        transfert porte déjà l'information, et les afficher toutes deux
        dédoublerait chaque envoi.
        """
        entrees: list[tuple[int, str, object]] = []

        for stored in self.kernel.messages.conversation(peer_id, 60):
            if stored.msg_type == "file":
                continue
            entrees.append((stored.timestamp, "message", stored))

        for transfer in self.kernel.transfers.all():
            # Un fichier joint dans un groupe s'affiche dans le groupe, pas ici.
            if transfer.peer_id == peer_id and not transfer.manifest.groupe_id:
                entrees.append((transfer.manifest.created_at, "fichier", transfer))

        entrees.sort(key=lambda e: e[0])

        for _, nature, element in entrees:
            if nature == "message":
                self.messages.add_message(
                    element.content, element.direction == "out", element.timestamp,
                    delivered=element.delivered, state=peer.state())
            else:
                bulle = self.messages.add_media(
                    element, element.direction == "out", self._on_media_action)
                self._media_bubbles[element.transfer_id] = bulle

    def _groupe_id(self, reference: str) -> str | None:
        groupe = self.kernel.groups.get(reference)
        return groupe.group_id if groupe else None

    def _transferts_du_groupe(self, gid: str) -> list:
        """
        Transferts d'un groupe, un seul par envoi.

        L'expéditeur a une proposition par membre ; les afficher toutes
        répéterait le même fichier autant de fois qu'il y a de membres.
        """
        vus, resultat = set(), []
        for transfer in self.kernel.transfers.all():
            if transfer.manifest.groupe_id != gid:
                continue
            if transfer.direction == "out":
                cle = (transfer.manifest.sha256, transfer.manifest.name)
                if cle in vus:
                    continue
                vus.add(cle)
            resultat.append(transfer)
        return resultat

    def _remplir_fil_groupe(self, reference: str) -> None:
        """Fil d'un groupe : messages et fichiers mêlés, en ordre chronologique."""
        gid = self._groupe_id(reference) or reference
        entrees: list[tuple[int, str, object]] = []
        for stored in self.kernel.messages.group_history(gid, 60):
            if stored.msg_type == "file":
                continue            # la fiche de transfert porte l'information
            entrees.append((stored.timestamp, "message", stored))
        for transfer in self._transferts_du_groupe(gid):
            entrees.append((transfer.manifest.created_at, "fichier", transfer))
        entrees.sort(key=lambda e: e[0])

        for _, nature, element in entrees:
            if nature == "message":
                auteur = None
                if element.direction == "in":
                    expediteur = self.kernel.registry.get(element.peer_id)
                    auteur = (expediteur.label if expediteur
                              else element.peer_id[:12] + "…")
                self.messages.add_message(
                    element.content, element.direction == "out", element.timestamp,
                    author=auteur, delivered=element.delivered)
            else:
                bulle = self.messages.add_media(
                    element, element.direction == "out", self._on_media_action)
                self._media_bubbles[element.transfer_id] = bulle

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
        # Bouton désactivé le temps de l'échange : un second clic n'apporte
        # rien, et invite à croire que le premier n'a pas été pris en compte.
        self.connect_button.setEnabled(False)
        self.connect_button.setText("Authentification…")
        from PyQt5.QtCore import QTimer
        QTimer.singleShot(8000, self._reactiver_bouton_connexion)
        try:
            result = await self.kernel.connect(self.active_id)
        except PeerNotFoundError as error:
            self._reactiver_bouton_connexion()
            self.messages.add_notice(str(error))
            return
        except KernelError as error:
            self._reactiver_bouton_connexion()
            self.messages.add_notice(f"Connexion impossible : {error}")
            return
        self.messages.add_notice(
            f"Authentification engagée avec {result['peer']} ({result['endpoint']}).")
        self.messages.scroll_to_end()

    def _reactiver_bouton_connexion(self) -> None:
        """
        Rend le bouton de nouveau utilisable — et, si l'échange n'a pas abouti,
        dit pourquoi et quoi faire, au lieu d'un silence.
        """
        self.connect_button.setEnabled(True)
        self.connect_button.setText("Authentifier")
        if self.active_kind == "peer" and self.active_id:
            peer = self.kernel.registry.get(self.active_id)
            if peer is not None:
                self.refresh_conversation_header(peer)
                if not peer.authenticated:
                    from ...core.erreurs import recentes
                    piste = (" Une erreur interne a été consignée : tapez /erreurs."
                             if recentes(1) else "")
                    texte = (f"{peer.label} n'a pas répondu à l'authentification.{piste} "
                             f"Pour diagnostiquer : /diag {peer.label} dans la console, "
                             "sur les deux nœuds.")
                    self.messages.add_notice(texte)
                    self.console.append(f"  {texte}", C["pending"])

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
        """Crée un groupe et enchaîne aussitôt sur l'invitation."""
        from ...core.protocol.groups import GroupError

        dialog = GroupCreateDialog(self)
        if dialog.exec_() != GroupCreateDialog.Accepted:
            return
        nom, totem = dialog.valeurs
        try:
            groupe = self.kernel.groups.create_group(nom, totem)
        except GroupError as erreur:
            QMessageBox.warning(self, "Création impossible", str(erreur))
            return

        self.kernel.groups_repo.save(groupe)
        self.refresh_groups()
        self.tabs.setCurrentIndex(1)
        self.open_conversation("group", groupe.group_id)
        self.messages.add_notice(
            f"Groupe « {groupe.name} » créé. Dictez le totem de vive voix aux "
            "personnes à inviter, puis transmettez-leur la clé avec « Inviter ».")
        self.notify(f"Groupe « {groupe.name} » créé — invitez vos correspondants.",
                    "Inviter", self.invite_to_group, 9000)

    def join_group(self, nom_connu: str = "") -> None:
        """Rejoint un groupe dont on a reçu l'invitation et le totem."""
        from ...core.protocol.groups import GroupError

        attentes = [corps.get("name", "") for corps
                    in getattr(self.kernel.groups, "_pending_invites", {}).values()]
        dialog = GroupJoinDialog(attentes, nom_connu or "", self)
        while dialog.exec_() == GroupJoinDialog.Accepted:
            nom, totem = dialog.valeurs
            try:
                groupe = self.kernel.groups.join_group(nom, totem)
            except GroupError:
                # Le motif n'est volontairement pas détaillé par le noyau :
                # distinguer « groupe inconnu » de « totem faux » renseignerait
                # un tiers sur l'existence du groupe.
                dialog.echec(
                    "Adhésion refusée. Vérifiez le nom et le totem, et "
                    "assurez-vous qu'un membre vous a bien invité.")
                continue
            self.kernel.groups_repo.save(groupe)
            self.refresh_groups()
            self.tabs.setCurrentIndex(1)
            self.open_conversation("group", groupe.group_id)
            self.notify(f"Vous êtes membre de « {groupe.name} ».")
            return

    def invite_to_group(self) -> None:
        """Transmet la clé du groupe aux correspondants choisis."""
        groupe = self._groupe_courant()
        if groupe is None:
            self.notify("Choisissez d'abord un groupe dans l'onglet Groupes.")
            return

        dialog = GroupInviteDialog(groupe, self.kernel.registry.all(), self)
        if dialog.exec_() != GroupInviteDialog.Accepted:
            return
        asyncio.ensure_future(self._envoyer_invitations(groupe, dialog.selection))

    async def _envoyer_invitations(self, groupe, destinataires: list[str]) -> None:
        """
        Émet une invitation par destinataire.

        L'invitation porte la clé du groupe, scellée pour la clé publique de
        chacun : c'est elle qui rend le groupe utilisable. Un destinataire
        injoignable est signalé plutôt que silencieusement ignoré.
        """
        from ...core.protocol.groups import GroupError
        from ...core.protocol.message import Message

        envoyees, injoignables = 0, []
        for peer_id in destinataires:
            peer = self.kernel.registry.get(peer_id)
            if peer is None:
                continue
            try:
                invitation = self.kernel.groups.build_invite(groupe.group_id, peer_id)
            except GroupError:
                continue
            self.kernel.security.prepare_outbound(
                invitation, self.kernel.identity.signing_key)
            remis = bool(peer.endpoint) and await self.kernel.transport.send(
                peer.endpoint, invitation.to_bytes())
            if remis:
                envoyees += 1
            else:
                injoignables.append(peer.label)

        self.kernel.groups_repo.save(self.kernel.groups.get(groupe.group_id))
        self.refresh_groups()

        if envoyees:
            self.messages.add_notice(
                f"{envoyees} invitation(s) envoyée(s). Chaque destinataire doit "
                "maintenant saisir le totem que vous lui aurez dicté.")
        if injoignables:
            self.messages.add_notice(
                "Injoignables pour l'instant : " + ", ".join(injoignables)
                + ". Réessayez lorsqu'ils seront en ligne.")
        self.messages.scroll_to_end()
        self.notify(f"{envoyees} invitation(s) envoyée(s)."
                    + (f" {len(injoignables)} injoignable(s)." if injoignables else ""))

    def show_group_members(self) -> None:
        groupe = self._groupe_courant()
        if groupe is None:
            return
        GroupMembersDialog(groupe, self.kernel.registry,
                           self.kernel.identity.peer_id, self).exec_()

    def leave_group(self) -> None:
        """Quitte un groupe et efface la clé correspondante."""
        groupe = self._groupe_courant()
        if groupe is None:
            return
        reponse = QMessageBox.question(
            self, "Quitter le groupe",
            f"Quitter « {groupe.name} » ?\n\nLa clé du groupe sera effacée. "
            "Vous ne pourrez y revenir qu'avec une nouvelle invitation et le totem.",
            QMessageBox.Yes | QMessageBox.No, QMessageBox.No)
        if reponse != QMessageBox.Yes:
            return
        nom = groupe.name
        self.kernel.groups.leave(groupe.group_id)
        self.kernel.groups_repo.delete(groupe.group_id)
        if self.active_kind == "group" and self.active_id == groupe.group_id:
            self.vider_conversation()
        self.refresh_groups()
        self.notify(f"Groupe « {nom} » quitté.")

    def _group_menu(self, position) -> None:
        """Menu contextuel d'un groupe : inviter, membres, quitter."""
        item = self.group_list.itemAt(position)
        if item is None:
            return
        groupe = self.kernel.groups.get(item.data(Qt.UserRole))
        if groupe is None:
            return
        self.group_list.select(groupe.group_id)

        menu = QMenu(self)
        for libelle, rappel in (
                ("Ouvrir la conversation",
                 lambda: self.open_conversation("group", groupe.group_id)),
                ("Inviter des correspondants…", self.invite_to_group),
                ("Voir les membres…", self.show_group_members)):
            action = QAction(libelle, self)
            action.triggered.connect(rappel)
            menu.addAction(action)
        menu.addSeparator()
        quitter = QAction("Quitter le groupe…", self)
        quitter.triggered.connect(self.leave_group)
        menu.addAction(quitter)
        menu.exec_(self.group_list.mapToGlobal(position))

    def _groupe_courant(self):
        """Groupe de la conversation ouverte, ou celui sélectionné dans la liste."""
        if self.active_kind == "group" and self.active_id:
            return self.kernel.groups.get(self.active_id)
        identifiant = self.group_list.current_id()
        return self.kernel.groups.get(identifiant) if identifiant else None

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
            self.vider_conversation()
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

    def vider_conversation(self) -> None:
        """
        Remet le bandeau de conversation à zéro.

        Deux endroits le faisaient partiellement — retrait d'un correspondant,
        départ d'un groupe — en oubliant le sceau et les boutons d'action. Le
        bandeau continuait donc d'afficher l'identité d'un correspondant qui
        n'existait plus, et proposait de l'appeler. Un seul point de remise à
        zéro supprime la possibilité d'en oublier un.
        """
        self.active_kind = self.active_id = None
        self.messages.clear()
        self.conv_seal.set_peer("", "inconnu")
        self.conv_title.setText("Aucune conversation")
        self.conv_state.setText("Choisissez un correspondant à gauche")
        self.conv_state.setStyleSheet(f"color: {C['slate']};")
        for bouton in (self.verify_button, self.connect_button,
                       self.call_audio_button, self.call_video_button,
                       self.group_invite_button, self.group_members_button):
            bouton.setVisible(False)
        self.composer.set_enabled(False, "Choisissez un correspondant")
        self.peer_list.clearSelection()
        self.group_list.clearSelection()

    def _reveler(self) -> None:
        """Ramène la fenêtre au premier plan depuis la zone de notification."""
        if self.kernel.is_locked:
            self.show_lock_screen()
            return
        self.setVisible(True)
        self.showNormal()
        self.raise_()
        self.activateWindow()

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
            # `raise_()` seul ne rend pas visible une fenêtre masquée : l'écran
            # de verrouillage disparu (fenêtre réduite, bureau affiché, veille
            # de l'ordinateur) restait alors introuvable, et l'icône de la zone
            # de notification ne le ramenait pas.
            self._lock_dialog.showNormal()
            self._lock_dialog.show()
            self._lock_dialog.raise_()
            self._lock_dialog.activateWindow()
            return

        from PyQt5.QtWidgets import QApplication, QDialog
        for widget in QApplication.instance().topLevelWidgets():
            if isinstance(widget, QDialog) and widget.isVisible():
                widget.reject()

        self.setVisible(False)
        # La fenêtre disparaît, l'icône de zone de notification reste : c'est
        # elle qui portera les alertes tant que le poste est verrouillé.
        if self.notifications.tray is not None:
            self.notifications.tray.show()
            self.notifications.majuscule_etat("verrouillé")

        # Fenêtre AUTONOME, sans parent : rattachée à la fenêtre principale —
        # que l'on vient de masquer —, Windows pouvait la masquer avec elle.
        dialog = UnlockDialog(self.kernel.access.has_totp, self.kernel.access, None)
        dialog.setWindowIcon(logo_icon())
        dialog.setWindowModality(Qt.ApplicationModal)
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
            releve = self.notifications.releve_attente()
            self.notify(f"Déverrouillé — pendant votre absence : {releve}"
                        if releve else "Nœud déverrouillé.",
                        duree_ms=9000 if releve else 4500)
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
        point = self.kernel.adresse_a_partager()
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

        tor = report.get("tor")
        if tor is not None and not tor.get("actif"):
            # Signalé au premier plan : l'utilisateur a explicitement demandé Tor.
            for point in tor.get("diagnostic", []):
                if not point["ok"]:
                    self.console.append(
                        f"    ✗ {point['nom']}"
                        + (f"  →  {point['remede']}" if point.get("remede") else ""),
                        C["danger"])
            QTimer.singleShot(1200, lambda: self.notify(
                "Tor est demandé mais n'a pas pu être activé. Vos messages "
                "restent chiffrés, sans anonymat réseau.",
                "Diagnostiquer", self.open_settings, 12000))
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
        """
        Fermer la fenêtre ARRÊTE le nœud, sauf choix contraire explicite.

        L'inverse — continuer en arrière-plan — était le comportement par
        défaut. Il laissait des instances actives à l'insu de l'utilisateur :
        ports occupés, données ouvertes, et une authentification qui échoue
        parce qu'un ancien nœud répond à la place du nouveau. Le maintien en
        arrière-plan reste possible, mais il se demande.
        """
        if self._closing:
            self._arreter_proprement(event)
            return

        arriere_plan = self.kernel.config.get("ui.arriere_plan", None)
        if arriere_plan is None and self.notifications.disponible:
            arriere_plan = self._demander_arriere_plan()

        if arriere_plan and self.notifications.disponible:
            event.ignore()
            self.hide()
            self.notifications.notifier(
                "NKUL continue en arrière-plan",
                "Vos messages et appels continuent d'arriver. Quittez depuis "
                "l'icône près de l'horloge.", Urgence.BASSE)
            return

        self._closing = True
        self._arreter_proprement(event)

    def _arreter_proprement(self, event) -> None:
        self._timer.stop()
        self.notifications.fermer()
        event.accept()

    def _demander_arriere_plan(self) -> bool:
        """
        Demande, une fois pour toutes, ce que doit faire la fermeture.

        Le choix est enregistré ; il reste modifiable dans les réglages.
        """
        question = QMessageBox(QMessageBox.Question, "Fermer NKUL",
                               "Que doit faire la fermeture de cette fenêtre ?", 
                               QMessageBox.NoButton, self)
        quitter = question.addButton("Arrêter NKUL", QMessageBox.AcceptRole)
        question.addButton("Continuer en arrière-plan", QMessageBox.RejectRole)
        question.setInformativeText(
            "En arrière-plan, le nœud continue de recevoir messages et appels, "
            "et reste accessible par l'icône près de l'horloge. Ce choix sera "
            "conservé ; vous pourrez le changer dans Configuration › Réglages.")
        question.exec_()          # appelé depuis un événement Qt, hors de toute tâche
        choix = question.clickedButton() is not quitter
        self.kernel.config.set("ui.arriere_plan", bool(choix))
        with contextlib.suppress(Exception):
            self.kernel.config.save()
        return bool(choix)
