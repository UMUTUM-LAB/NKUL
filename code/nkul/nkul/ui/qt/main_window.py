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

from PyQt5.QtCore import QObject, QPoint, Qt, QTimer, pyqtSignal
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
from .theme import bouton_compact, style_button, C, mono_font, trust_color, trust_hint, ui_font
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


class _RelaisFil(QObject):
    """Porte un objet de n'importe quel fil jusqu'au fil de l'interface."""

    signal = pyqtSignal(object)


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
        # Petits écrans (netbook 1024×600, écran à 150 %) : la fenêtre descend
        # à 720×480 ; la liste des correspondants se resserre puis se replie
        # (Ctrl+B la rappelle).
        self.setMinimumSize(720, 480)

        self.notifications = NotificationCenter(Politique(
            active=kernel.config.get("ui.notifications", True),
            contenu_visible=kernel.config.get("ui.notification_contenu", True),
            son=kernel.config.get("ui.notification_son", True)), self)
        self.notifications.ouvrir_demande.connect(self._reveler)
        self.notifications.conversation_demande.connect(
            lambda pid: self.open_conversation("peer", pid))
        self.notifications.verrouiller_demande.connect(self.lock_node)
        self.notifications.quitter_demande.connect(self.request_close)
        self.notifications.silence_demande.connect(self._silence_depuis_icone)
        self.notifications.regler_silence(bool(kernel.config.get("notifications.silencieux", False)))

        self._build()
        self._build_menus()
        self.action_silence.setChecked(self.notifications.silencieux)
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

    # Types d'événements qui signalent une présence (KeyPress, MouseButtonPress,
    # MouseMove, Wheel). Ensemble d'entiers figé : ce filtre voit passer TOUS les
    # événements de l'application (des centaines de milliers lors d'un grand
    # réaffichage) ; il doit en écarter l'immense majorité au moindre coût.
    _ACTIVITE = frozenset((6, 2, 5, 31))
    _dernier_contact = 0.0

    def eventFilter(self, obj, event):  # noqa: N802 - API Qt
        """Toute action de l'utilisateur repousse le verrouillage automatique."""
        if event.type() in self._ACTIVITE:
            maintenant = time.monotonic()
            # Une fois par seconde suffit : un mouvement de souris en émet des dizaines.
            if maintenant - self._dernier_contact > 1.0:
                self._dernier_contact = maintenant
                if not self.kernel.is_locked:
                    self.kernel.access.touch()
        return False

    # ------------------------------------------------------------ construction

    def _build(self) -> None:
        root = QWidget()
        outer = QVBoxLayout(root)
        outer.setContentsMargins(0, 0, 0, 0)
        outer.setSpacing(0)

        # Colonne des discussions ajustable à la souris (28/11) : on tire la
        # séparation ; la largeur choisie est retenue d'une session à l'autre.
        from PyQt5.QtWidgets import QSplitter
        self.separation = QSplitter(Qt.Horizontal)
        self.separation.setObjectName("Separation")
        self.separation.setHandleWidth(3)
        self.separation.setChildrenCollapsible(False)
        self.barre_laterale = self._sidebar()
        self.separation.addWidget(self.barre_laterale)
        self.separation.addWidget(self._main_area())
        self.separation.setStretchFactor(0, 0)
        self.separation.setStretchFactor(1, 1)
        largeur = int(self.kernel.config.get("ui.largeur_liste", 320) or 320)
        self.separation.setSizes([max(self.LISTE_MIN, min(self.LISTE_MAX, largeur)), 900])
        self.separation.splitterMoved.connect(self._retenir_largeur_liste)
        outer.addWidget(self.separation, 1)

        self.toast = Toast(self)
        outer.addWidget(self.toast)

        self.status_strip = StatusStrip()
        outer.addWidget(self.status_strip)
        self.setCentralWidget(root)
        QTimer.singleShot(0, self._focus_initial)

    def _focus_initial(self) -> None:
        try:
            self.peer_filter.champ.setFocus()
        except RuntimeError:                # fenêtre déjà détruite
            pass

    def notify(self, texte: str, action: str = "", on_action=None,
               duree_ms: int = 4500, niveau: str | None = None) -> None:
        """
        Confirme visiblement une action, avec son niveau (info, attention,
        alerte, erreur) ; chaque notification est consignée dans
        nkul-messages.log et consultable : Outils › Messages récents (17.11).
        """
        from ...core.erreurs import consigner_message, niveau_probable
        niveau = niveau or niveau_probable(texte)
        consigner_message(texte, niveau)
        if niveau in ("alerte", "erreur"):
            duree_ms = max(duree_ms, 8000)            # le temps de lire
        self.toast.show_message(texte, duree_ms, action, on_action, niveau=niveau)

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
        self._action(fichier, "Partager un fichier par lien…", self.partager_fichier,
                     "Quiconque aura le lien pourra le télécharger")
        self._action(fichier, "Ouvrir un lien de partage…", lambda: self.ouvrir_lien_partage(""))
        fichier.addSeparator()
        self._action(fichier, "Copier mon identifiant", self._copy_identity)
        fichier.addSeparator()
        self._action(fichier, "Sauvegarder…", self.sauvegarder,
                     "Copie chiffrée de votre identité, de vos correspondants et messages")
        self._action(fichier, "Restaurer une sauvegarde…", self.restaurer_sauvegarde)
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
        self._action(correspondants, "Historique des appels…", lambda: self.ouvrir_historique_appels())
        correspondants.addSeparator()
        self._action(correspondants, "Archives…", lambda: self.ouvrir_corbeille("archive"))
        self._action(correspondants, "Corbeille…", lambda: self.ouvrir_corbeille("corbeille"))

        outils = barre.addMenu("&Outils")
        self._action(outils, "Rechercher dans les messages…",
                     lambda: self.ouvrir_recherche(None), raccourci="Ctrl+Shift+F")
        self._action(outils, "Rechercher dans la conversation…",
                     lambda: self.ouvrir_recherche(self.active_id if self.active_kind == "peer" else None),
                     raccourci="Ctrl+F")
        self.action_silence = self._action(outils, "Ne pas déranger", self._basculer_silence,
                                           "Ni son ni fenêtre surgissante ; les appels sonnent en silence",
                                           cochable=True)
        outils.addSeparator()
        self._action(outils, "Tableau de bord…", self.open_dashboard,
                     "Réseau, sécurité, anonymat, transferts", raccourci="Ctrl+D")
        self._action(outils, "Catalogue des commandes…", self.open_catalog,
                     "Toutes les capacités du nœud, avec leur aide", raccourci="Ctrl+K")
        outils.addSeparator()
        self._action(outils, "Transferts en cours…",
                     lambda: self._executer_commande("/transfers"))
        self._action(outils, "Journal de sécurité…",
                     lambda: self._executer_commande("/audit 30"))
        self._action(outils, "Journal des accès…", self.ouvrir_journal_acces,
                     "Authentifications, refus, déverrouillages — trente jours")
        self._action(outils, "Statistiques…", self.ouvrir_statistiques,
                     "Messages, appels, fichiers, sécurité")
        self._action(outils, "Messages récents…", self.ouvrir_messages_recents,
                     "Toutes les notifications : information, attention, alerte, erreur")
        self._action(outils, "Adresse cachée (relais)…", lambda: self._executer_commande("/relais"))
        self._action(outils, "Bluetooth et maillage…", lambda: self._executer_commande("/bluetooth"))
        self._action(outils, "Radio LoRa (Meshtastic)…", lambda: self._executer_commande("/lora"),
                     "Textes courts à plusieurs kilomètres, sans réseau")
        self._action(outils, "Wi-Fi sans routeur…", self.ouvrir_wifi_local,
                     "Ouvrir un réseau Wi-Fi depuis ce poste, ou rejoindre celui d'un autre")
        self._action(outils, "Messages en attente…",
                     lambda: self._executer_commande("/queue"))
        self._action(outils, "Base de données…",
                     lambda: self._executer_commande("/db stats"))
        self._action(outils, "Nettoyer les données orphelines", self.nettoyer_donnees,
                     "Efface messages, fichiers et appels dont le correspondant n'existe plus")
        self._action(outils, "État du stockage distribué…",
                     lambda: self._executer_commande("/ipfs status"))
        outils.addSeparator()
        self._action(outils, "Vérifier Tor…", lambda: self._executer_commande("/tor check"))
        self._action(outils, "Renouveler mes clés de session",
                     lambda: self._executer_commande("/rotate"))

        affichage = barre.addMenu("&Affichage")
        menu_theme = affichage.addMenu("Thème")
        from PyQt5.QtWidgets import QActionGroup
        from . import theme as _theme
        self.groupe_themes = QActionGroup(self)
        self.actions_themes = {}
        for cle, nom in [("auto", "Automatique — suit le système")] + \
                [(c, p["nom"]) for c, p in _theme.PALETTES.items()]:
            action = self._action(menu_theme, nom, lambda c=cle: self.choisir_theme(c), cochable=True)
            self.groupe_themes.addAction(action)
            self.actions_themes[cle] = action
        affichage.addSeparator()
        self._action(affichage, "Agrandir le texte", lambda: self.changer_taille_texte(+1),
                     raccourci="Ctrl++")
        self._action(affichage, "Réduire le texte", lambda: self.changer_taille_texte(-1),
                     raccourci="Ctrl+-")
        self._action(affichage, "Taille normale", lambda: self.changer_taille_texte(0),
                     raccourci="Ctrl+0")
        self._action(affichage, "Afficher ou masquer la liste", self.basculer_liste,
                     "Pour les petits écrans", raccourci="Ctrl+B")
        affichage.addSeparator()
        self._action(affichage, "Ouvrir un fichier…", self.ouvrir_fichier_local,
                     "Image, PDF, son, vidéo ou texte, dans le lecteur intégré", raccourci="Ctrl+O")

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
        self._action(aide, "Raccourcis clavier…", self.ouvrir_raccourcis, raccourci="Ctrl+/")
        aide.addSeparator()
        self._action(aide, "À propos de NKUL…", self.open_about)
        self._action(aide, "À propos de Qt…", self.open_about_qt)
        self._sync_menus()
        self._sync_theme()
        from PyQt5.QtCore import QTimer
        self._minuteur_theme = QTimer(self)
        self._minuteur_theme.setInterval(60_000)
        self._minuteur_theme.timeout.connect(self._veiller_theme_systeme)
        self._minuteur_theme.start()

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
            if getattr(self, "_sons", None) is not None:
                self._sons.oublier()
            self._silence_depuis_icone(bool(self.kernel.config.get("notifications.silencieux", False)))
            self._activer_orthographe()
            self._sync_theme()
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
        """
        Votre identité, en tête de la colonne des conversations (17.16) : sceau,
        nom, empreinte abrégée (entière dans l'infobulle), et trois icônes —
        copier l'identifiant, produire sa carte, verrouiller.
        """
        from . import icones
        from .widgets import TexteElide
        bar = QWidget()
        bar.setObjectName("IdentityBar")
        bar.setFixedHeight(66)
        layout = QHBoxLayout(bar)
        layout.setContentsMargins(14, 0, 8, 0)
        layout.setSpacing(10)

        identity = self.kernel.identity
        self.own_seal = SealWidget(identity.peer_id, 38, "approuvé")
        layout.addWidget(self.own_seal, 0, Qt.AlignVCenter)

        column = QVBoxLayout()
        column.setSpacing(1)
        column.setContentsMargins(0, 0, 0, 0)
        # Sans nom configuré, l'interface affichait « Ce nœud » — ce qui ne dit
        # rien à l'utilisateur et n'apprend rien à ses correspondants.
        self.own_name = TexteElide()
        self.own_name.setObjectName("IdentityName")
        self.own_name.setFont(ui_font(11, QFont.DemiBold))
        self.own_name.setCursor(Qt.PointingHandCursor)
        self.own_name.setToolTip("Cliquez sur Réglages pour choisir votre nom")
        column.addStretch(1)
        column.addWidget(self.own_name)
        fingerprint = TexteElide(identity.fingerprint)
        fingerprint.setObjectName("IdentityFingerprint")
        fingerprint.setFont(mono_font(8, spacing=0.6))
        fingerprint.setToolTip(
            f"Votre empreinte : {identity.fingerprint}\n"
            "Communiquez-la de vive voix pour que vos correspondants puissent vous vérifier.")
        column.addWidget(fingerprint)
        column.addStretch(1)
        layout.addLayout(column, 1)

        reglages = dict(role="barText", taille=32, icone_px=18, survol="petrolDeep",
                        enfonce="petrolPress", focus="barLineHover")
        copy = icones.bouton_icone("copier", "Copier mon identifiant", **reglages)
        copy.clicked.connect(self._copy_identity)
        layout.addWidget(copy)
        carte_btn = icones.bouton_icone(
            "qr", "Ma carte  (une image à envoyer à vos correspondants)", **reglages)
        carte_btn.setAccessibleName("Ma carte")
        carte_btn.clicked.connect(self.export_card)
        layout.addWidget(carte_btn)
        verrou = icones.bouton_icone("verrou", "Verrouiller  (la phrase de passe sera redemandée)",
                                     **reglages)
        verrou.setAccessibleName("Verrouiller")
        verrou.clicked.connect(self.lock_node)
        layout.addWidget(verrou)
        self._refresh_identity_bar()
        return bar

    def _refresh_identity_bar(self) -> None:
        """Reflète le nom choisi, ou invite à en choisir un."""
        nom = (self.kernel.config.get("node.alias") or "").strip()
        self.own_name._nkul_brut = bool(nom)          # votre nom ne se traduit pas
        self.own_name.setText(nom or "Sans nom — Configuration › Réglages")
        self.own_name.setStyleSheet(
            "" if nom else f"color: {C['barMute']}; font-style: italic;")

    def resizeEvent(self, evenement) -> None:     # noqa: N802 - API Qt
        super().resizeEvent(evenement)
        barre = getattr(self, "barre_laterale", None)
        if barre is None:
            return
        largeur = self.width()
        repliee = largeur < 860 and not getattr(self, "_liste_forcee", False)
        if repliee != getattr(self, "_liste_repliee", False):
            self._liste_repliee = repliee
            barre.setVisible(not repliee)

    LISTE_MIN, LISTE_MAX = 240, 560

    def _retenir_largeur_liste(self, _position: int = 0, _index: int = 0) -> None:
        """La largeur choisie est enregistrée (après un court délai : on tire en continu)."""
        if not hasattr(self, "_minuteur_largeur"):
            self._minuteur_largeur = QTimer(self)
            self._minuteur_largeur.setSingleShot(True)
            self._minuteur_largeur.setInterval(600)
            self._minuteur_largeur.timeout.connect(self._enregistrer_largeur_liste)
        self._minuteur_largeur.start()

    def _enregistrer_largeur_liste(self) -> None:
        try:
            largeur = self.barre_laterale.width()
            if self.barre_laterale.isVisible() and largeur >= self.LISTE_MIN:
                self.kernel.config.set("ui.largeur_liste", int(largeur))
                self.kernel.config.save()
        except Exception:
            pass

    def basculer_liste(self) -> None:
        """Ctrl+B : affiche ou masque la liste des correspondants (petits écrans)."""
        barre = self.barre_laterale
        visible = not barre.isVisible()
        self._liste_forcee = visible
        barre.setVisible(visible)

    def _sidebar(self) -> QWidget:
        panel = QWidget()
        panel.setObjectName("Sidebar")
        panel.setMinimumWidth(self.LISTE_MIN)
        panel.setMaximumWidth(self.LISTE_MAX)
        layout = QVBoxLayout(panel)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(0)

        layout.addWidget(self._identity_bar())

        from . import icones
        header = QWidget()
        header.setObjectName("SidebarHeader")
        header.setFixedHeight(50)
        head_layout = QHBoxLayout(header)
        head_layout.setContentsMargins(16, 6, 8, 6)
        head_layout.setSpacing(2)
        titre = QLabel("Discussions")
        titre.setObjectName("TitreColonne")
        titre.setFont(ui_font(13, QFont.DemiBold))
        head_layout.addWidget(titre, 1)

        discover = icones.bouton_icone(
            "reseau", "Chercher des correspondants sur le réseau local et dans "
            "l'annuaire distribué  (Ctrl+R)", role="accentText")
        discover.setAccessibleName("Chercher")
        discover.clicked.connect(lambda: asyncio.ensure_future(self.discover()))
        head_layout.addWidget(discover)

        add = icones.bouton_icone("ajouter", "Ajouter un correspondant par son identifiant",
                                  role="accentText")
        add.setAccessibleName("Ajouter")
        add.clicked.connect(self.add_contact)
        head_layout.addWidget(add)

        carte_btn = icones.bouton_icone(
            "carte", "Carte : charger la carte d'identité reçue d'un correspondant",
            role="accentText")
        carte_btn.setAccessibleName("Carte")
        carte_btn.clicked.connect(self.import_card)
        head_layout.addWidget(carte_btn)
        self.boutons_colonne = (discover, add, carte_btn)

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
        bouton_compact(create)
        actions.addWidget(create, 1)
        join = QPushButton("Rejoindre")
        style_button(join, "quiet")
        join.setMinimumHeight(30)
        join.setToolTip("Rejoindre un groupe dont on vous a dicté le totem")
        join.clicked.connect(lambda: self.join_group())
        bouton_compact(join)
        actions.addWidget(join, 1)
        self.group_invite = QPushButton("Inviter")
        style_button(self.group_invite, "quiet")
        self.group_invite.setMinimumHeight(30)
        self.group_invite.setToolTip("Transmettre la clé du groupe à des correspondants")
        self.group_invite.clicked.connect(self.invite_to_group)
        self.group_invite.setEnabled(False)
        bouton_compact(self.group_invite)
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
        column.setSpacing(2)
        column.addStretch(1)
        self.conv_title = QLabel("Aucune conversation")
        self.conv_title.setFont(ui_font(11, QFont.DemiBold))
        column.addWidget(self.conv_title)
        self.conv_state = QLabel("Choisissez un correspondant à gauche")
        self.conv_state.setFont(mono_font(8))
        self.conv_state.setStyleSheet(f"color: {C['slate']};")
        column.addWidget(self.conv_state)
        column.addStretch(1)
        head.addLayout(column)
        head.addStretch(1)

        from . import icones
        self.recherche_button = icones.bouton_icone(
            "chercher", "Rechercher dans cette conversation  (Ctrl+F)")
        self.recherche_button.setAccessibleName("Rechercher dans cette conversation")
        self.recherche_button.clicked.connect(
            lambda: self.ouvrir_recherche(self.active_id if self.active_kind == "peer" else None))
        head.addWidget(self.recherche_button)

        self.ephemere_button = icones.bouton_icone(
            "sablier", "Messages éphémères : effacés des deux côtés après un délai")
        self.ephemere_button.setAccessibleName("Messages éphémères")
        self.ephemere_button.clicked.connect(self._menu_ephemere)
        self.ephemere_button.setVisible(False)
        head.addWidget(self.ephemere_button)

        # UN bouton d'appel (27/11) : il propose l'audio ou la vidéo.
        self.call_audio_button = icones.bouton_icone(
            "telephone", "Appeler — audio ou vidéo  (liaison directe : votre adresse sera visible)",
            role="accentText")
        self.call_audio_button.setAccessibleName("Appeler")
        self.call_audio_button.clicked.connect(self._menu_appel)
        self.call_audio_button.setVisible(False)
        head.addWidget(self.call_audio_button)
        # Conservé pour les raccourcis et l'ancien code : jamais affiché.
        self.call_video_button = QPushButton("Vidéo")
        self.call_video_button.clicked.connect(
            lambda: asyncio.ensure_future(self.place_call(True)))
        self.call_video_button.setVisible(False)

        self.group_invite_button = icones.bouton_icone(
            "ajouter", "Inviter : transmettre la clé du groupe à des correspondants",
            role="accentText")
        self.group_invite_button.setAccessibleName("Inviter")
        self.group_invite_button.clicked.connect(self.invite_to_group)
        self.group_invite_button.setVisible(False)
        head.addWidget(self.group_invite_button)

        self.group_members_button = icones.bouton_icone("groupe", "Membres du groupe",
                                                        role="accentText")
        self.group_members_button.setAccessibleName("Membres")
        self.group_members_button.clicked.connect(self.show_group_members)
        self.group_members_button.setVisible(False)
        head.addWidget(self.group_members_button)

        # Vérifier reste un bouton À LIBELLÉ : c'est l'acte de sécurité central.
        self.verify_button = QPushButton("Vérifier")
        style_button(self.verify_button, "quiet")
        icones.poser(self.verify_button, "bouclier", "accentText", 17)
        self.verify_button.setToolTip("Vérifier l'empreinte de ce correspondant, de vive voix")
        self.verify_button.setFont(ui_font(9, QFont.DemiBold))
        self.verify_button.clicked.connect(self.verify_peer)
        self.verify_button.setVisible(False)
        head.addWidget(self.verify_button)

        self.connect_button = QPushButton("Se connecter")
        style_button(self.connect_button, "primary")
        self.connect_button.setFont(ui_font(9))
        self.connect_button.clicked.connect(
            lambda: asyncio.ensure_future(self.connect_peer()))
        self.connect_button.setVisible(False)
        head.addWidget(self.connect_button)
        layout.addWidget(self.conv_header)

        self.call_panel = CallPanel()
        self.call_panel.raccrocher.clicked.connect(
            lambda: asyncio.ensure_future(self.hang_up()))
        layout.addWidget(self.call_panel)

        # Barre de sélection (20/12) : supprimer plusieurs messages ou fichiers
        # de CET ordinateur, comme sur Android.
        self.barre_selection = QFrame()
        self.barre_selection.setStyleSheet(f"QFrame {{ background: {C['surface']}; border-bottom: 1px solid {C['line']}; }}")
        rangee_sel = QHBoxLayout(self.barre_selection)
        rangee_sel.setContentsMargins(16, 6, 16, 6)
        self.compte_selection = QLabel("")
        self.compte_selection.setFont(ui_font(10, QFont.DemiBold))
        rangee_sel.addWidget(self.compte_selection, 1)
        for libelle, action, genre in (("Copier", self._copier_selection, "quiet"),
                                       ("Tout sélectionner", lambda: self.messages.tout_selectionner(), "quiet"),
                                       ("Supprimer", lambda: self._supprimer_elements(list(self.messages.choisies)), "danger"),
                                       ("Annuler", lambda: self.messages.annuler_selection(), "quiet")):
            bouton = QPushButton(libelle)
            style_button(bouton, genre)
            bouton.setFont(ui_font(9))
            bouton.clicked.connect(action)
            rangee_sel.addWidget(bouton)
        self.barre_selection.hide()
        layout.addWidget(self.barre_selection)

        self.messages = MessageView()
        self.messages.sur_selection = self._sur_selection
        self.messages.sur_supprimer = self._supprimer_elements
        layout.addWidget(self.messages, 1)

        self.composer = Composer()
        self.composer.send.connect(lambda text: asyncio.ensure_future(self.send(text)))
        self.composer.attach.connect(
            lambda chemin: asyncio.ensure_future(self.send_file(chemin)))
        self.composer.attach_liste.connect(
            lambda chemins: asyncio.ensure_future(self.envoyer_fichiers(chemins)))
        self.composer.vocal.connect(lambda: self.enregistrer_message(video=False))
        self.composer.video.connect(lambda: self.enregistrer_message(video=True))
        self.composer.config = self.kernel.config
        self.composer.set_enabled(False, "Choisissez un correspondant pour écrire")
        self._activer_orthographe()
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
        bus.subscribe("proximite.voisin", self._on_voisin_proche)
        # Archive, corbeille, effacement : depuis la console comme depuis l'entretien.
        bus.subscribe("peer.etat", lambda peer_id, etat: self.refresh_peers())
        bus.subscribe("message.lu", self._on_lu)
        bus.subscribe("media.lu", self._on_media_lu)
        bus.subscribe("group.invite_delivered", self._on_invitation_remise)
        bus.subscribe("identite.dupliquee", self._on_identite_dupliquee)
        bus.subscribe("proximite.rapport", self._on_proximite_rapport)
        bus.subscribe("config.modifiee", lambda ecart, au_demarrage=False: self.alerte_config(ecart))
        bus.subscribe("messages.expires", self._on_expires)
        bus.subscribe("conversation.ephemere", self._on_ephemere)
        bus.subscribe("call.historique", self._on_historique_appel)
        bus.subscribe("notifications.silence", self._silence_depuis_console)
        bus.subscribe("relais.etat", lambda etat: self.refresh_status())
        bus.subscribe("peer.efface", lambda peer_id, rapport: self.refresh_peers())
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
        bus.subscribe("nat.box", self._on_etat_box)
        bus.subscribe("partage.termine", self._on_partage_termine)
        bus.subscribe("partage.echec", self._on_partage_echec)
        bus.subscribe("partage.progres", self._on_partage_progres)
        from .widgets import MessageBubble
        MessageBubble.sur_lien_partage = self.ouvrir_lien_partage
        bus.subscribe("security.rejected", self._on_rejet)
        # Les erreurs naissent souvent hors du fil Qt (micro, caméra, décodage) :
        # un signal les y ramène. QTimer.singleShot, appelé d'un autre fil, ne
        # se déclenchait jamais — ces erreurs restaient invisibles (17.8).
        from ...core.erreurs import abonner
        self._relais_erreurs = _RelaisFil(self)
        self._relais_erreurs.signal.connect(self._on_erreur_interne)
        abonner(self._relais_erreurs.signal.emit)
        bus.subscribe("peer.version", self._on_version_differente)
        bus.subscribe("call.video_remote", self._on_video_distante)
        bus.subscribe("call.video_local", self._on_video_locale)
        bus.subscribe("call.rejected", self._on_call_rejected)
        bus.subscribe("call.ended", self._on_call_ended)
        bus.subscribe("call.progress", self._on_call_progress)
        bus.subscribe("call.micro_muet", lambda session, muet: (
            self.call_panel.session is session and self.call_panel.signaler_micro_muet(muet)))
        bus.subscribe("call.micro_change", self._on_micro_change)
        bus.subscribe("peer.banni", self._on_peer_banni)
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
            stocke = self.kernel.messages.find(message.message_id) if message is not None else None
            self.messages.add_message(text, False, int(time.time()), state=peer.state(),
                                      expire_a=stocke.expire_a if stocke else 0)
            self.messages.scroll_to_end()
            self.kernel.lire_conversation(peer.peer_id)
        else:
            self.sons_jouer("message")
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

        cachee = self.kernel._appel_masque(peer)
        confirmation = OutgoingCallDialog(peer, video, self.kernel.anonymity_enabled, self,
                                          adresse_cachee=cachee,
                                          relais=self.kernel.etat_relais().get("relais"))
        if await self._attendre_dialogue(confirmation) != OutgoingCallDialog.Accepted:
            return
        try:
            await self.kernel.place_call(peer.peer_id, video)
        except KernelError as erreur:
            self.notify(f"Appel impossible : {erreur}", duree_ms=7000, niveau="erreur")
            return
        # Le bandeau suit ensuite l'appel : voir _on_call_progress.

    # Ce que l'appelant voit, étape par étape (17.11) : « l'autre nœud ne
    # reçoit rien » — encore fallait-il pouvoir le savoir de son côté.
    ETAPES_APPEL = {
        "remis": ("Appel vers {nom} : proposition remise à son poste, en attente de la sonnerie…",
                  "info"),
        "relance": ("Appel vers {nom} : son poste n'a pas encore répondu, nouvel essai…",
                    "attention"),
        "sonne": ("Ça sonne chez {nom}…", "info"),
        "sans_accuse": ("Appel vers {nom} : son poste (version plus ancienne) ne dit pas s'il "
                        "sonne. Patientez, ou laissez-lui un message.", "attention"),
    }

    def _on_call_progress(self, session, etape, peer=None) -> None:
        modele = self.ETAPES_APPEL.get(etape)
        if modele is None or session.call_id not in self.kernel.calls:
            return
        nom = peer.label if peer is not None else "votre correspondant"
        texte, niveau = modele
        texte = texte.format(nom=nom)
        from ...core.erreurs import consigner_message
        consigner_message(texte, niveau)
        call_id, peer_id = session.call_id, session.peer_id

        def raccrocher():
            asyncio.ensure_future(self.kernel.end_call(call_id))

        def laisser_message():
            # Plus besoin d'attendre la fin de la sonnerie pour laisser un message.
            asyncio.ensure_future(self.kernel.end_call(call_id, "message laissé"))
            self.enregistrer_message(
                False, peer_id, "repondeur",
                f"Parlez après le signal : {nom} trouvera votre message dans la conversation.")

        self.toast.show_message(texte, 0, "Laisser un message", laisser_message,
                                niveau=niveau, sur_fermer=raccrocher, raccrocher=True,
                                fermer_aide="Raccrocher")

    def _on_peer_banni(self, peer=None, peer_id="", code="") -> None:
        nom = peer.label if peer is not None else peer_id[:16]
        self.notify(f"{nom} est mis à l'écart : trop de messages illisibles ou suspects. "
                    "Ses messages et ses appels sont ignorés. Reconnectez-vous à lui "
                    "(Se connecter) pour lever la mise à l'écart.",
                    duree_ms=15000, niveau="alerte")

    def _on_call_incoming(self, peer, session, video) -> None:
        """Fait sonner, et laisse l'utilisateur décider."""
        if self.kernel.is_locked and getattr(self, "_lock_dialog", None) is not None:
            self._lock_dialog.signaler_appel()
        self.notifications.appel_entrant(self, peer, video, self.kernel.is_locked)
        if not self.kernel.is_locked:
            self._reveler()
        # La sonnerie s'ouvre SANS boucle imbriquée : ce gestionnaire s'exécute
        # au milieu du traitement réseau de la proposition d'appel.
        dialog = IncomingCallDialog(peer, video, self,
                                    adresse_cachee=self.kernel._appel_masque(peer))
        dialog.setAttribute(Qt.WA_DeleteOnClose)
        self.sons_jouer("video" if video else "appel", boucle=True)
        self._dialogue_sonnerie = (session.call_id, dialog)

        def _decision(resultat: int) -> None:
            self.sons_arreter()
            self._dialogue_sonnerie = None
            if session.state.value in ("terminé", "échoué"):
                return                     # l'appelant a raccroché, ou la sonnerie a expiré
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

    def _on_voisin_proche(self, peer, adresse, nouveau=False) -> None:
        """Un appareil NKUL s'est présenté par Bluetooth ou par radio (signature vérifiée)."""
        self.refresh_peers()
        if nouveau:
            par = " (radio LoRa)" if str(adresse).startswith("lora://") else ""
            self.notify(f"Appareil NKUL à proximité{par} : {peer.label}. Il figure dans vos "
                        "découvertes ; vérifiez son identité avant de lui faire confiance.",
                        duree_ms=9000)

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

    # ------------------------------------------------------ partage par lien

    def partager_fichier(self) -> None:
        from PyQt5.QtWidgets import QFileDialog
        chemin, _ = QFileDialog.getOpenFileName(self, "Fichier à partager par lien")
        if chemin:
            asyncio.ensure_future(self._creer_partage(chemin))

    async def _creer_partage(self, chemin: str) -> None:
        from ...core.transfer.essaim import PartageError
        from ...core.transfer.media import human_size
        from .partage import LienPartageDialog

        self.notify("Préparation du partage…", duree_ms=3000)
        try:
            partage = await self.kernel.essaim.creer(Path(chemin))
        except PartageError as erreur:
            self.notify(f"Partage impossible : {erreur}", duree_ms=8000)
            return
        lien = partage.lien.texte()
        self.console.append(f"  Partagé : {partage.nom} — {lien}", C["verified"])
        dialogue = LienPartageDialog(partage.nom, human_size(partage.description.taille),
                                     lien, bool(self.active_id), self)
        dialogue.setAttribute(Qt.WA_DeleteOnClose)

        def _fin(_resultat: int) -> None:
            if dialogue.envoyer_demande and self.active_id:
                asyncio.ensure_future(self.send(lien))

        dialogue.finished.connect(_fin)
        dialogue.open()                 # sans boucle imbriquée : nous sommes dans une tâche

    def ouvrir_lien_partage(self, texte: str = "") -> None:
        """Demande confirmation, puis lance le téléchargement d'un lien."""
        from ...core.transfer.essaim import PartageError
        from .partage import OuvrirLienDialog

        dialogue = OuvrirLienDialog(texte, self)
        if dialogue.exec_() != OuvrirLienDialog.Accepted:
            return
        try:
            partage = self.kernel.essaim.ouvrir(dialogue.lien, dialogue.devenir_source)
        except PartageError as erreur:
            self.notify(f"Lien refusé : {erreur}", duree_ms=8000)
            return
        texte = (f"Téléchargement de « {partage.nom} » lancé"
                 + (" — vous en resterez source." if partage.source else "."))
        self.console.append(f"  {texte}  (/partage liste pour l'avancement)", C["pending"])
        self.notify(texte, duree_ms=6000)

    def _on_partage_progres(self, partage) -> None:
        import time as _time
        if _time.monotonic() - getattr(self, "_dernier_progres", 0.0) < 1.0:
            return
        self._dernier_progres = _time.monotonic()
        self.statusBar().showMessage(
            f"Téléchargement « {partage.nom} » : {partage.avancement * 100:.0f} %", 3000)

    def _on_partage_termine(self, partage) -> None:
        texte = f"Téléchargement terminé : « {partage.nom} » — {partage.chemin}"
        self.statusBar().showMessage(texte, 8000)
        self.console.append(f"  {texte}", C["verified"])
        self.notify(texte, duree_ms=9000)

    def _on_partage_echec(self, partage, erreur) -> None:
        texte = f"Partage « {partage.nom} » : {erreur}"
        self.console.append(f"  {texte}", C["danger"])
        self.notify(texte, duree_ms=9000)

    def _on_etat_box(self, etat) -> None:
        """Dit ce que l'ouverture du port sur la box permet — ou ne permet pas."""
        if etat.get("etat") == "ouvert":
            texte = (f"Port ouvert sur la box ({etat.get('methode')}) : vous êtes "
                     f"joignable depuis Internet à {self.kernel.adresse_publique}.")
            couleur = C["verified"]
        elif etat.get("etat") in ("cgnat", "double"):
            texte = "Box : " + etat.get("explication", "") + "."
            couleur = C["pending"]
        else:
            return          # aucune box compatible : rien d'utile à signaler ici
        self.console.append(f"  {texte}", couleur)
        self.notify(texte, duree_ms=9000)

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
        self.sons_arreter()
        sonnerie = getattr(self, "_dialogue_sonnerie", None)
        if sonnerie is not None and sonnerie[0] == session.call_id:
            # L'appelant a raccroché (ou la sonnerie a expiré) : la sonnerie se ferme.
            self._dialogue_sonnerie = None
            with contextlib.suppress(RuntimeError):
                sonnerie[1].reject()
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
            bulle = self.messages.bulles.get(message_id)
            if bulle is not None:
                with contextlib.suppress(RuntimeError):
                    bulle.maj_statut(delivered=True)
            else:
                self.rafraichir_conversation()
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

    # ------------------------------------------------------------ sélection

    def _sur_selection(self, nombre: int) -> None:
        self.barre_selection.setVisible(nombre > 0)
        self.compte_selection.setText(f"{nombre} sélectionné(s)")

    def _copier_selection(self) -> None:
        from PyQt5.QtWidgets import QApplication
        QApplication.clipboard().setText(self.messages.texte_selection())
        self.notify("Copié.")
        self.messages.annuler_selection()

    def _supprimer_elements(self, cles: list) -> None:
        """Supprime de CET ordinateur des messages et des fichiers ; le correspondant garde les siens."""
        if not cles:
            return
        reponse = QMessageBox.question(
            self, "Supprimer",
            f"Supprimer {len(cles)} élément(s) de cet ordinateur ?\n\n"
            "Votre correspondant garde les siens. Les fichiers reçus sont effacés du dossier de NKUL ; "
            "un fichier envoyé reste où vous l'aviez pris.")
        if reponse != QMessageBox.Yes:
            return
        faits = []
        for cle in cles:
            genre, _, ident = cle.partition(":")
            ok = (self.kernel.transfers.supprimer(ident) if genre == "fichier"
                  else self.kernel.messages.supprimer(ident))
            if ok:
                faits.append(cle)
                if genre == "fichier":
                    getattr(self, "_media_bubbles", {}).pop(ident, None)
                else:
                    self.messages.bulles.pop(ident, None)
        self.messages.retirer(cles)
        self.notify(f"{len(faits)} élément(s) supprimé(s).")

    def _on_media_action(self, action: str, transfer_id: str) -> None:
        """Traite un clic sur une bulle de transfert."""
        if action in ("accept", "reject"):
            asyncio.ensure_future(self._respond_transfer(transfer_id,
                                                          action == "accept"))
            return
        if action == "ecoute":
            asyncio.ensure_future(self._media_ecoute(transfer_id))
            return
        if action == "play":
            transfer = self.kernel.transfers.get(transfer_id)
            if transfer is None or not transfer.path:
                return
            if transfer.direction == "in":
                asyncio.ensure_future(self._media_ecoute(transfer_id))
            from .lecteur import LecteurVideo
            lecteur = LecteurVideo(transfer.path, "Message vidéo", parent=self)
            lecteur.setAttribute(Qt.WA_DeleteOnClose)
            lecteur.open()
            return
        if action == "voir":
            transfer = self.kernel.transfers.get(transfer_id)
            from ...core.transfer.manager import COMPLET
            if transfer is None or not transfer.path or transfer.state != COMPLET:
                return
            if transfer.direction == "in" and not transfer.lu_a:
                # Ouvert = lu (20/12) : l'expéditeur voit ✓✓ ouvert, comme pour un texte.
                asyncio.ensure_future(self._media_ecoute(transfer_id))
            self.ouvrir_fichier(transfer.path)
            return
        if action == "reveal":
            transfer = self.kernel.transfers.get(transfer_id)
            if transfer is None or not transfer.path:
                return
            from PyQt5.QtCore import QUrl
            from PyQt5.QtGui import QDesktopServices
            QDesktopServices.openUrl(QUrl.fromLocalFile(str(transfer.path.parent)))

    def ouvrir_fichier(self, chemin) -> None:
        """Lecteur intégré : image, PDF, son, vidéo, texte."""
        from .visionneuse import Visionneuse
        fenetre = Visionneuse(chemin, parent=self)
        fenetre.setAttribute(Qt.WA_DeleteOnClose)
        fenetre.open()                    # sans boucle imbriquée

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

    async def envoyer_fichiers(self, chemins: list) -> None:
        """Plusieurs fichiers d'un coup (27/11) : proposés l'un après l'autre, dans l'ordre."""
        cible = (self.active_kind, self.active_id)
        for chemin in chemins:
            if (self.active_kind, self.active_id) != cible:
                self.notify("Conversation changée : les fichiers restants n'ont pas été envoyés.",
                            niveau="attention")
                return
            await self.send_file(chemin)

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

        # Archivés et correspondants à la corbeille n'apparaissent pas dans la liste.
        visibles = [p for p in self.kernel.registry.all() if not getattr(p, "etat", "")]
        categorie = self.peer_filter.categorie.currentData() if hasattr(self, "peer_filter") else ""
        if categorie:
            visibles = [p for p in visibles if getattr(p, "categorie", "") == categorie]

        self.peer_list.sync_peers(sorted(visibles, key=rang), unread)
        # Catégories : la liste déroulante n'est touchée que si elles changent
        # (la modifier redimensionne le panneau, et la liste se recharge).
        if self.kernel.peers_repo is not None:
            categories = self.kernel.peers_repo.categories()
            if categories != getattr(self, "_categories_affichees", None):
                self._categories_affichees = categories
                self.peer_filter.set_categories(categories)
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
        self.conv_title._nkul_brut = True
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
        self.call_video_button.setVisible(False)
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
        self._plus_ancien = None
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
            self.kernel.lire_conversation(identifier)
            self.ephemere_button.setVisible(True)
            from . import icones
            icones.poser(self.ephemere_button, "sablier", "accentText" if peer.ephemere_s else "slate")
            self.ephemere_button.setToolTip(
                "Messages éphémères : " + ("ACTIVÉS — " if peer.ephemere_s else "désactivés — ")
                + "effacés des deux côtés après un délai")
            self.refresh_peers()
        else:
            group = self.kernel.groups.get(identifier)
            if group is None:
                return
            self.conv_seal.set_peer(group.group_id, "approuvé")
            self.conv_title._nkul_brut = True
            self.conv_title.setText(group.name)
            self.conv_state.setText(f"{len(group.members)} membres · chiffré par totem")
            self.conv_state.setStyleSheet(f"color: {C['slate']};")
            self.verify_button.setVisible(False)
            self.connect_button.setVisible(False)
            self.call_audio_button.setVisible(False)
            self.call_video_button.setVisible(False)
            self.group_invite_button.setVisible(True)
            self.group_members_button.setVisible(True)
            self.ephemere_button.setVisible(False)
            self.composer.set_enabled(True)
            self._remplir_fil_groupe(identifier)
        self.messages.scroll_to_end()

    PAGE_FIL = 40          # 17.14 : 60 bulles coûtaient ≈ 0,2 s ; « Charger les précédents » suit

    def _remplir_fil(self, peer_id: str, peer, avant: tuple | None = None) -> None:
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
        page = self.PAGE_FIL
        stockes = self.kernel.messages.conversation(peer_id, page + 1, avant)
        reste_plus_ancien = len(stockes) > page
        if reste_plus_ancien:
            stockes = stockes[1:]
        if stockes:
            self._plus_ancien = (stockes[0].timestamp, stockes[0].message_id)
        for stored in stockes:
            if stored.msg_type == "file":
                continue
            entrees.append((stored.timestamp, "notice" if stored.msg_type == "notice"
                            else "message", stored))
        # Appels et fichiers de la même tranche de temps, à leur place.
        debut = stockes[0].timestamp if (reste_plus_ancien and stockes) else 0
        fin = avant[0] if avant else float("inf")
        for appel in self.kernel.historique_appels(peer_id, 500):
            if debut <= appel["debut"] < fin:
                entrees.append((appel["debut"], "appel", appel))

        for transfer in self.kernel.transfers.all():
            # Un fichier joint dans un groupe s'affiche dans le groupe, pas ici.
            if transfer.peer_id == peer_id and not transfer.manifest.groupe_id \
                    and debut <= transfer.manifest.created_at < fin:
                entrees.append((transfer.manifest.created_at, "fichier", transfer))

        entrees.sort(key=lambda e: e[0])
        if avant:
            self.messages.debut_ajout_en_tete()

        for _, nature, element in entrees:
            if nature == "message":
                self.messages.add_message(
                    element.content, element.direction == "out", element.timestamp,
                    delivered=element.delivered, state=peer.state(),
                    lu=element.lu_par_pair, expire_a=element.expire_a,
                    message_id=element.message_id)
            elif nature == "notice":
                texte = element.content.replace("[éphémère] ", "")
                from .langue import tr
                # Chacun règle la durée de vie de SES messages (17.12).
                if element.direction == "out":
                    phrase = tr("Vos messages : {0}.").format(tr(texte))
                else:
                    phrase = tr("Messages de {0} : {1}.").format(peer.label, tr(texte))
                self.messages.add_notice(f"⏳ {phrase}")
            elif nature == "appel":
                self.messages.add_notice(self._texte_appel(element, peer))
            else:
                bulle = self.messages.add_media(
                    element, element.direction == "out", self._on_media_action)
                self._media_bubbles[element.transfer_id] = bulle
        if avant:
            self.messages.fin_ajout_en_tete()
        bouton = self.messages.bouton_precedents
        try:
            bouton.clicked.disconnect()
        except TypeError:
            pass
        bouton.setVisible(reste_plus_ancien)
        if reste_plus_ancien:
            bouton.clicked.connect(lambda: self._charger_precedents(peer_id))

    def _charger_precedents(self, peer_id: str) -> None:
        """Page suivante vers le passé, insérée en tête sans perdre sa place."""
        peer = self.kernel.registry.get(peer_id)
        if peer is None or self.active_id != peer_id or not getattr(self, "_plus_ancien", None):
            return
        self._remplir_fil(peer_id, peer, avant=self._plus_ancien)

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
                    author=auteur, delivered=element.delivered,
                    message_id=element.message_id)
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
                                          delivered=result["delivered"],
                                          message_id=result.get("message_id"))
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
            from ...core import parefeu
            if parefeu.concerne() and not getattr(self, "_parefeu_ok", True):
                # Cause la plus fréquente sous Windows (rapport du 13/11).
                self.notify(
                    "Aucun nouveau correspondant. Le pare-feu de Windows bloque sans doute "
                    "NKUL sur ce réseau.", "Autoriser NKUL", self.autoriser_parefeu,
                    duree_ms=12000, niveau="attention")
                return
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
        Émet une invitation par destinataire (clé du groupe scellée pour chacun).
        Un invité hors ligne la recevra à son retour : elle attend dans la file.
        """
        from ...core.kernel.kernel import KernelError
        try:
            bilan = await self.kernel.inviter_au_groupe(groupe.group_id, destinataires)
        except KernelError as erreur:
            self.notify(str(erreur), niveau="erreur")
            return
        self.refresh_groups()
        remises, en_attente = bilan["remises"], bilan["en_attente"]
        if remises:
            self.messages.add_notice(
                f"Invitation remise à {', '.join(remises)}. Chaque invité doit maintenant "
                "saisir le totem que vous lui aurez dicté.")
        if en_attente:
            self.messages.add_notice(
                f"Hors ligne pour l'instant : {', '.join(en_attente)}. L'invitation est gardée "
                "et partira d'elle-même dès leur retour (pendant 7 jours) — vous serez prévenu.")
        self.messages.scroll_to_end()
        self.notify(f"{len(remises)} invitation(s) remise(s)."
                    + (f" {len(en_attente)} en attente du retour de l'invité." if en_attente else ""),
                    niveau="attention" if en_attente else "info")

    def alerte_config(self, ecart: dict, au_demarrage: bool = False) -> None:
        """config.json modifié hors de NKUL : montrer quoi, et laisser décider."""
        if getattr(self, "_alerte_config_ouverte", False):
            return
        from .protection import ConfigModifieeDialog
        self._alerte_config_ouverte = True
        consigner = __import__("nkul.core.erreurs", fromlist=["consigner_message"]).consigner_message
        consigner(f"config.json modifié hors de NKUL : {len(ecart['changements'])} réglage(s)",
                  "alerte")
        dialogue = ConfigModifieeDialog(ecart, au_demarrage, self)
        dialogue.setAttribute(Qt.WA_DeleteOnClose)

        def _decision(resultat: int) -> None:
            self._alerte_config_ouverte = False
            if resultat == ConfigModifieeDialog.ACCEPTER:
                self.kernel.decider_config(True)
                self.notify("Modifications de la configuration acceptées. Redémarrez NKUL pour "
                            "que les réglages réseau s'appliquent.", duree_ms=9000,
                            niveau="attention")
            elif resultat == ConfigModifieeDialog.ANNULER:
                self.kernel.decider_config(False)
                self.notify("Configuration remise dans son dernier état connu.", niveau="info")
        dialogue.finished.connect(_decision)
        dialogue.open()

    def _plus_tard(self, delai_ms: int, fabrique) -> None:
        """
        Lance la coroutine fabrique() dans delai_ms (17.14). La minuterie est
        rattachée à la fenêtre (annulée si elle disparaît), et rien n'est lancé
        si la boucle est déjà fermée : une fenêtre fermée dans les 4 s suivant le
        démarrage faisait avorter NKUL (« Event loop is closed » dans un slot Qt).
        """
        def _lancer() -> None:
            try:
                boucle = asyncio.get_event_loop()
            except RuntimeError:
                return
            if boucle.is_closed():
                return
            asyncio.ensure_future(fabrique(), loop=boucle)
        minuterie = QTimer(self)           # enfant de la fenêtre : détruite avec elle
        minuterie.setSingleShot(True)
        minuterie.timeout.connect(_lancer)
        minuterie.timeout.connect(minuterie.deleteLater)
        minuterie.start(delai_ms)

    async def _verifier_parefeu(self) -> None:
        """Windows : NKUL est-il autorisé à recevoir sur tous les réseaux ? (17.14)"""
        from ...core import parefeu
        if not parefeu.concerne():
            return
        etat = await asyncio.get_running_loop().run_in_executor(None, parefeu.etat)
        self._parefeu_ok = etat["autorise"]
        if etat["autorise"]:
            return
        from ...core.erreurs import consigner_message
        consigner_message(f"Pare-feu : {etat['detail']}", "attention")
        self.notify(f"Pare-feu de Windows : {etat['detail']}. Les autres nœuds ne vous verront "
                    "pas sur ce réseau.", "Autoriser NKUL", self.autoriser_parefeu,
                    duree_ms=0, niveau="attention")

    def autoriser_parefeu(self) -> None:
        from PyQt5.QtWidgets import QMessageBox
        from ...core import parefeu
        if not parefeu.chemin_sur(parefeu.programme()):
            self.notify("Le dossier de NKUL contient un caractère (\" % ^) que la correction "
                        "automatique refuse. Déplacez NKUL dans un autre dossier, ou autorisez-le "
                        "à la main dans le pare-feu.", duree_ms=0, niveau="erreur")
            return
        question = QMessageBox(
            QMessageBox.Question, "Autoriser NKUL dans le pare-feu",
            "Windows va demander l'autorisation d'administrateur pour :\n\n"
            "  · retirer les règles du pare-feu qui visent NKUL (dont celles qui le bloquent) ;\n"
            "  · autoriser NKUL à recevoir sur tous les réseaux — y compris le point "
            "d'accès d'un téléphone, que Windows classe « Public ».\n\n"
            "Commande exécutée :\n" + parefeu.commande_correction(),
            QMessageBox.Yes | QMessageBox.No, self)
        question.button(QMessageBox.Yes).setText("Autoriser")
        question.button(QMessageBox.No).setText("Annuler")
        question.setAttribute(Qt.WA_DeleteOnClose)

        def _reponse(r: int) -> None:
            if r != QMessageBox.Yes:
                return
            if parefeu.corriger():
                self._parefeu_ok = True
                self.notify("Règle du pare-feu demandée. Relancez la recherche dans quelques "
                            "secondes.", duree_ms=8000)
                self._plus_tard(6000, self._verifier_parefeu)
            else:
                self.notify("Windows a refusé, ou l'autorisation a été annulée.",
                            duree_ms=8000, niveau="erreur")
        question.finished.connect(_reponse)
        question.open()

    async def _verifier_composants(self) -> None:
        """Hors du fil de l'interface : importer la caméra seule prend 2 s (17.14)."""
        from ...core import composants
        try:
            manque = await asyncio.get_running_loop().run_in_executor(None, composants.manquants)
        except Exception:
            return
        self.composants_manquants = manque
        if not manque:
            return
        texte = composants.resume(manque)
        for ligne in texte.splitlines():
            self.console.append(f"  {ligne}", C["pending"])
        from ...core.erreurs import consigner_message
        consigner_message(texte, "attention")
        fonctions = ", ".join(r["fonction"].split(" (")[0] for r in manque[:3])
        self.notify(f"Fonctions indisponibles sur ce poste : {fonctions}"
                    + ("…" if len(manque) > 3 else "") + ". Détail : Outils › Messages récents.",
                    duree_ms=12000, niveau="attention")

    def _on_proximite_rapport(self, rapport: dict) -> None:
        if "bluetooth" in rapport:
            etat = str(rapport.get("bluetooth", ""))
            if etat.startswith("en écoute"):
                self.notify(f"Bluetooth {etat}.", duree_ms=5000)
            else:
                self.notify(f"Bluetooth : {etat}. Détail : nkul-bluetooth.log, dans le dossier de "
                            "données.", duree_ms=12000, niveau="attention")
        if "lora" in rapport:
            etat = str(rapport.get("lora", ""))
            if etat.startswith("radio"):
                self.notify(f"LoRa : {etat}.", duree_ms=5000)
            else:
                self.notify(f"Radio LoRa : {etat}. Détail : nkul-bluetooth.log, dans le dossier "
                            "de données.", duree_ms=12000, niveau="attention")

    def _on_micro_change(self, session, nom: str, niveau: float) -> None:
        """NKUL a trouvé, en plein appel, un micro qui capte (17.15.1)."""
        if self.call_panel.session is session:
            self.call_panel.signaler_micro_muet(False)
        self.notify(f"Micro changé : « {nom} » capte votre voix ({niveau:.0f} dB). "
                    "Ce choix est gardé pour les prochains appels.", duree_ms=9000)

    def ouvrir_wifi_local(self) -> None:
        from .dialogs import DialogueWifi
        DialogueWifi(self.kernel, self).exec_()

    def _on_identite_dupliquee(self, adresse: str) -> None:
        """
        Rapport du 13/11 : « aucune des machines ne voyait l'autre ». Un dossier
        NKUL copié d'une machine à l'autre emporte son identité : les deux postes
        portent alors le même identifiant, et chacun prend l'autre pour lui-même.
        """
        from PyQt5.QtWidgets import QMessageBox
        boite = QMessageBox(QMessageBox.Warning, "Identité en double",
                            f"Un autre ordinateur du réseau ({adresse}) utilise la MÊME identité "
                            "que ce poste.\n\nC'est ce qui arrive quand on copie le dossier de NKUL "
                            "(avec son fichier identity.key) d'une machine à l'autre : les deux "
                            "postes se prennent alors l'un pour l'autre et ne se voient pas.\n\n"
                            "Sur l'AUTRE ordinateur, supprimez le dossier de données de NKUL "
                            "(ou lancez-le avec un dossier vide) : il créera sa propre identité.",
                            QMessageBox.Ok, self)
        boite.setAttribute(Qt.WA_DeleteOnClose)
        boite.open()
        from ...core.erreurs import consigner_message
        consigner_message(f"Identité en double : {adresse} utilise la même identité", "alerte")

    def _on_invitation_remise(self, peer, group=None, name="") -> None:
        self.notify(f"Invitation au groupe « {name} » remise à {peer.label}, de retour en ligne.")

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

        ranger = menu.addMenu("Ranger dans")
        categories = self.kernel.peers_repo.categories() if self.kernel.peers_repo else []
        for nom in sorted(set(categories) | {"Famille", "Travail", "Amis"}):
            action = QAction(("✓ " if peer.categorie == nom else "") + nom, self)
            action.triggered.connect(lambda _=False, n=nom: self._ranger(peer, n))
            ranger.addAction(action)
        ranger.addSeparator()
        nouvelle = QAction("Nouvelle catégorie…", self)
        nouvelle.triggered.connect(lambda: self._nouvelle_categorie(peer))
        ranger.addAction(nouvelle)
        if peer.categorie:
            aucune = QAction("Aucune catégorie", self)
            aucune.triggered.connect(lambda: self._ranger(peer, ""))
            ranger.addAction(aucune)
        historique = QAction("Historique des appels…", self)
        historique.triggered.connect(lambda: self.ouvrir_historique_appels(peer.peer_id))
        menu.addAction(historique)
        proximite = QAction("Joignable par Bluetooth…", self)
        proximite.setStatusTip("Adresse Bluetooth de ce correspondant, pour lui écrire sans Internet")
        proximite.triggered.connect(lambda: self._adresse_bluetooth(peer))
        menu.addAction(proximite)
        menu.addSeparator()
        archiver = QAction("Archiver", self)
        archiver.setStatusTip("Masque ce correspondant sans rien effacer ; il revient s'il écrit")
        archiver.triggered.connect(lambda: self._archiver(peer))
        menu.addAction(archiver)
        oublier = QAction("Supprimer…", self)
        oublier.setStatusTip("Corbeille, archive ou effacement définitif de tout ce qui le concerne")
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

    # ------------------------------------------------ messages (lot 4, 17.5)

    def _ranger(self, peer, categorie: str) -> None:
        self.kernel.ranger(peer.peer_id, categorie)
        self.refresh_peers()
        self.notify(f"{peer.label} rangé dans « {categorie} »." if categorie
                    else f"{peer.label} n'a plus de catégorie.")

    def _nouvelle_categorie(self, peer) -> None:
        from PyQt5.QtWidgets import QInputDialog
        dialogue = QInputDialog(self)
        dialogue.setWindowTitle("Nouvelle catégorie")
        dialogue.setLabelText(f"Ranger {peer.label} dans la catégorie :")
        dialogue.setAttribute(Qt.WA_DeleteOnClose)
        dialogue.textValueSelected.connect(lambda nom: nom.strip() and self._ranger(peer, nom.strip()))
        dialogue.open()

    @staticmethod
    def _texte_appel(appel: dict, peer) -> str:
        genre = "vidéo" if appel["video"] else "audio"
        heure = time.strftime("%d/%m/%Y à %H:%M", time.localtime(appel["debut"]))
        if appel["issue"] == "terminé":
            d = appel["duree_s"]
            duree = f"{d // 60} min {d % 60:02d} s" if d >= 60 else f"{d} s"
            sens = "sortant" if appel["sortant"] else "entrant"
            return f"📞 Appel {genre} {sens} le {heure} · {duree}"
        if appel["issue"] == "manqué":
            return f"📞 Appel {genre} manqué de {peer.label} le {heure}"
        if appel["sortant"]:
            return f"📞 Appel {genre} le {heure} · {appel['issue']}"
        return f"📞 Appel {genre} de {peer.label} le {heure} · {appel['issue']}"

    def _menu_appel(self) -> None:
        """Le bouton d'appel unique : audio ou vidéo."""
        from PyQt5.QtWidgets import QMenu
        from . import icones
        menu = QMenu(self)
        audio = menu.addAction(icones.icone("telephone", C["accentText"], 18), "Appel audio")
        video = menu.addAction(icones.icone("camera", C["accentText"], 18), "Appel vidéo")
        audio.triggered.connect(lambda: asyncio.ensure_future(self.place_call(False)))
        video.triggered.connect(lambda: asyncio.ensure_future(self.place_call(True)))
        bouton = self.call_audio_button
        menu.exec_(bouton.mapToGlobal(bouton.rect().bottomRight()) - QPoint(menu.sizeHint().width(), 0))

    def _menu_ephemere(self) -> None:
        from PyQt5.QtWidgets import QMenu
        from ...core.kernel.kernel import libelle_duree
        peer = self.kernel.registry.get(self.active_id) if self.active_kind == "peer" else None
        if peer is None:
            return
        menu = QMenu(self)
        for secondes, texte in ((0, "Désactivés — messages permanents"), (300, "5 minutes"),
                                (3600, "1 heure"), (86400, "1 jour"), (604800, "1 semaine")):
            action = QAction(("✓ " if peer.ephemere_s == secondes else "   ") + texte, self)
            action.triggered.connect(
                lambda _=False, s_=secondes: asyncio.ensure_future(self._regler_ephemere(peer, s_)))
            menu.addAction(action)
        menu.exec_(self.ephemere_button.mapToGlobal(self.ephemere_button.rect().bottomLeft()))

    async def _regler_ephemere(self, peer, secondes: int) -> None:
        from ...core.kernel.kernel import libelle_duree
        resultat = await self.kernel.regler_ephemere(peer.peer_id, secondes)
        if not resultat["partage"] and secondes:
            self.notify(f"{peer.label} utilise une version antérieure : vos messages restent "
                        "permanents chez lui.", duree_ms=8000)
        else:
            self.notify(f"Vos messages à {peer.label} : {libelle_duree(secondes)}. "
                        "Les siens suivent son propre réglage.")

    def _on_ephemere(self, peer, secondes, par_moi) -> None:
        if self.active_kind == "peer" and self.active_id == peer.peer_id:
            self.rafraichir_conversation()
        if not par_moi:
            from ...core.kernel.kernel import libelle_duree
            self.notify(f"Messages de {peer.label} : {libelle_duree(secondes)}. "
                        "Vos propres messages gardent votre réglage.", duree_ms=7000)

    async def _media_ecoute(self, transfer_id: str) -> None:
        if await self.kernel.marquer_media_lu(transfer_id):
            bulle = getattr(self, "_media_bubbles", {}).get(transfer_id)
            if bulle is not None:
                with contextlib.suppress(RuntimeError):
                    bulle.refresh()

    def _on_media_lu(self, peer, transfer) -> None:
        bulle = getattr(self, "_media_bubbles", {}).get(transfer.transfer_id)
        if bulle is not None:
            with contextlib.suppress(RuntimeError):
                bulle.refresh()

    def _on_lu(self, peer, ids) -> None:
        if self.active_kind == "peer" and self.active_id == peer.peer_id:
            # Les messages hors de la page affichée n'ont pas de bulle : rien à
            # redessiner — leur état sera juste au prochain affichage.
            for ident in ids:
                bulle = self.messages.bulles.get(ident)
                if bulle is not None:
                    with contextlib.suppress(RuntimeError):
                        bulle.maj_statut(lu=True)

    def rafraichir_conversation(self, delai_ms: int = 250) -> None:
        """
        Redessine la conversation ouverte — UNE fois pour une rafale d'événements
        (accusés, expirations, réglages) au lieu d'une fois par événement (17.14).
        """
        if getattr(self, "_rafraichissement_prevu", False):
            return
        self._rafraichissement_prevu = True
        cible = (self.active_kind, self.active_id)

        def _executer() -> None:
            self._rafraichissement_prevu = False
            if (self.active_kind, self.active_id) == cible and cible[1]:
                self.open_conversation(*cible)
        QTimer.singleShot(delai_ms, _executer)

    def _on_expires(self, peer_ids) -> None:
        if self.active_kind == "peer" and self.active_id in peer_ids:
            self.rafraichir_conversation()

    def ouvrir_recherche(self, peer_id: str | None = None) -> None:
        from .messages_ui import RechercheDialog
        dialogue = RechercheDialog(self.kernel, peer_id, self)
        dialogue.setAttribute(Qt.WA_DeleteOnClose)
        dialogue.ouvrir.connect(lambda nature, ident: self.open_conversation(nature, ident))
        dialogue.open()

    def ouvrir_historique_appels(self, peer_id: str | None = None) -> None:
        from .messages_ui import HistoriqueAppelsDialog
        dialogue = HistoriqueAppelsDialog(self.kernel, peer_id, self)
        dialogue.setAttribute(Qt.WA_DeleteOnClose)
        dialogue.rappeler.connect(lambda pid, video: (self.open_conversation("peer", pid),
                                                      asyncio.ensure_future(self.place_call(video))))
        dialogue.open()

    def enregistrer_message(self, video: bool = False, peer_id: str | None = None,
                            nature: str | None = None, consigne: str = "") -> None:
        """Ouvre l'enregistrement d'un message vocal ou vidéo, puis l'envoie."""
        from .messages_ui import EnregistrementDialog
        if peer_id is None and self.active_kind == "group" and self.active_id:
            self._enregistrer_message_groupe(video)
            return
        peer_id = peer_id or (self.active_id if self.active_kind == "peer" else None)
        peer = self.kernel.registry.get(peer_id) if peer_id else None
        if peer is None:
            self.notify("Ouvrez d'abord une conversation ou un groupe.")
            return
        dossier = self.kernel.data_dir / "files" / "envoyés"
        chemin = dossier / f"{'video' if video else 'vocal'}-{time.strftime('%Y%m%d-%H%M%S')}." \
            f"{'webm' if video else 'ogg'}"
        sources = {"micro": getattr(self.kernel, "_source_micro", None),
                   "camera": getattr(self.kernel, "_source_camera", None)}
        dialogue = EnregistrementDialog(peer.label, chemin, video, consigne, sources, self,
                                       config=self.kernel.config)
        dialogue.setAttribute(Qt.WA_DeleteOnClose)
        genre = nature or ("video" if video else "vocal")

        def _decision(resultat: int) -> None:
            if resultat != EnregistrementDialog.Accepted:
                return

            async def _envoyer() -> None:
                from ...core.kernel.kernel import KernelError
                try:
                    envoi = await self.kernel.envoyer_message_media(peer.peer_id, chemin, genre)
                except KernelError as erreur:
                    self.notify(f"Envoi impossible : {erreur}", duree_ms=8000)
                    return
                if self.active_kind == "peer" and self.active_id == peer.peer_id:
                    self.open_conversation("peer", peer.peer_id)
                if not envoi["delivered"]:
                    self.notify(f"{peer.label} est hors ligne : le message partira à son retour.")
            asyncio.ensure_future(_envoyer())

        dialogue.finished.connect(_decision)
        dialogue.open()

    def _enregistrer_message_groupe(self, video: bool) -> None:
        """Message vocal ou vidéo à tout le groupe ouvert (17.12)."""
        from .messages_ui import EnregistrementDialog
        groupe = self.kernel.groups.get(self.active_id)
        if groupe is None:
            return
        gid = groupe.group_id
        dossier = self.kernel.data_dir / "files" / "envoyés"
        chemin = dossier / f"{'video' if video else 'vocal'}-{time.strftime('%Y%m%d-%H%M%S')}." \
            f"{'webm' if video else 'ogg'}"
        sources = {"micro": getattr(self.kernel, "_source_micro", None),
                   "camera": getattr(self.kernel, "_source_camera", None)}
        dialogue = EnregistrementDialog(f"le groupe {groupe.name}", chemin, video, "", sources,
                                       self, config=self.kernel.config)
        dialogue.setAttribute(Qt.WA_DeleteOnClose)

        def _decision(resultat: int) -> None:
            if resultat != EnregistrementDialog.Accepted:
                return

            async def _envoyer() -> None:
                from ...core.kernel.kernel import KernelError
                try:
                    bilan = await self.kernel.envoyer_message_media_groupe(
                        gid, chemin, "video" if video else "vocal")
                except KernelError as erreur:
                    self.notify(f"Envoi impossible : {erreur}", duree_ms=8000, niveau="erreur")
                    return
                if self.active_kind == "group" and self.active_id == gid:
                    self.open_conversation("group", gid)
                if bilan["echecs"]:
                    self.notify("Non remis à : " + ", ".join(n for n, _ in bilan["echecs"]),
                                duree_ms=8000, niveau="attention")
            asyncio.ensure_future(_envoyer())

        dialogue.finished.connect(_decision)
        dialogue.open()

    def _on_historique_appel(self, session, issue) -> None:
        """Après un appel : répondeur proposé à l'appelant, alerte d'appel manqué à l'appelé."""
        peer = self.kernel.registry.get(session.peer_id)
        if peer is None:
            return
        if self.active_kind == "peer" and self.active_id == peer.peer_id:
            self.open_conversation("peer", peer.peer_id)
        if session.sortant and getattr(session, "_motif_fin", "") == "message laissé":
            return                       # l'appelant enregistre déjà son message
        if session.sortant and issue in ("sans réponse", "refusé", "occupé", "injoignable"):
            self.toast.hide()
            self._proposer_repondeur(peer, issue)
        elif not session.sortant and issue == "manqué":
            self.notifications.appel_manque(self, peer, session.video, self.kernel.is_locked)
            self.sons_jouer("manque")
            if not self.kernel.is_locked:
                # Le bandeau dans la fenêtre, en plus de la notification du système.
                self.notify(f"{peer.label} a essayé de vous joindre "
                            f"({'appel vidéo' if session.video else 'appel'} le "
                            f"{time.strftime('%d/%m/%Y à %H:%M')}).", "Rappeler",
                            lambda: self._rappeler(peer.peer_id, session.video),
                            duree_ms=0, niveau="attention")

    def _rappeler(self, peer_id: str, video: bool) -> None:
        self.open_conversation("peer", peer_id)
        asyncio.ensure_future(self.place_call(video))

    def _proposer_repondeur(self, peer, issue: str) -> None:
        from PyQt5.QtWidgets import QMessageBox
        raison = {"injoignable": "son poste ne répond pas — éteint, hors ligne ou bloqué",
                  "sans réponse": "personne n'a décroché"}.get(issue, issue)
        question = QMessageBox(QMessageBox.Question, "Laisser un message ?",
                               f"{peer.label} n'a pas répondu ({raison}).\n\n"
                               "Voulez-vous lui laisser un message vocal ?",
                               QMessageBox.Yes | QMessageBox.No, self)
        question.button(QMessageBox.Yes).setText("Laisser un message")
        question.button(QMessageBox.No).setText("Non merci")
        question.setAttribute(Qt.WA_DeleteOnClose)
        question.finished.connect(lambda r: r == QMessageBox.Yes and self.enregistrer_message(
            False, peer.peer_id, "repondeur",
            f"Parlez après le signal : {peer.label} trouvera votre message dans la conversation."))
        question.open()

    def sons_jouer(self, nom: str, boucle: bool = False) -> None:
        if self.notifications.silencieux:
            return
        sons = getattr(self, "_sons", None)
        if sons is None:
            from .sons import Sons
            sons = self._sons = Sons(self.kernel.config)
        sons.jouer(nom, boucle)

    def sons_arreter(self) -> None:
        sons = getattr(self, "_sons", None)
        if sons is not None:
            sons.arreter_sonnerie()

    # ------------------------------------------------------------ affichage

    TAILLES_TEXTE = (0.9, 1.0, 1.15, 1.3, 1.5, 1.6)

    def choisir_theme(self, cle: str) -> None:
        from . import theme
        self.kernel.config.set("ui.theme", cle)
        try:
            self.kernel.config.save()
        except Exception:
            pass
        effectif = theme.appliquer_theme(cle)
        self._theme_effectif = effectif
        self._sync_theme()
        self.refresh_all()

    def _sync_theme(self) -> None:
        cle = self.kernel.config.get("ui.theme", "auto")
        action = getattr(self, "actions_themes", {}).get(cle)
        if action is not None:
            action.setChecked(True)

    def _veiller_theme_systeme(self) -> None:
        """En mode automatique, suit le passage du système au sombre (ou au clair)."""
        from . import theme
        if not self.isVisible():              # fenêtre fermée (verrouillage, sortie)
            self._minuteur_theme.stop()
            return
        if self.kernel.config.get("ui.theme", "auto") != "auto":
            return
        effectif = theme.theme_effectif("auto")
        if effectif != theme.THEME_COURANT:
            theme.appliquer_theme("auto")
            self.refresh_all()

    def changer_taille_texte(self, sens: int) -> None:
        from . import theme
        tailles = self.TAILLES_TEXTE
        actuelle = min(range(len(tailles)), key=lambda i: abs(tailles[i] - theme.ECHELLE))
        cible = 1.0 if sens == 0 else tailles[max(0, min(len(tailles) - 1, actuelle + sens))]
        theme.appliquer_echelle(cible)
        self.kernel.config.set("ui.echelle_texte", cible)
        self.notify(f"Taille du texte : {cible * 100:.0f} %")

    def _adresse_bluetooth(self, peer) -> None:
        """Associe une adresse Bluetooth à un correspondant (voisin sans Internet)."""
        from PyQt5.QtWidgets import QInputDialog
        from ...core.network.proximite import ecrire_bt, lire_bt
        actuelle = ""
        if peer.endpoint and peer.endpoint.startswith("bt://"):
            lue = lire_bt(peer.endpoint)
            actuelle = lue[0] if lue else ""
        dialogue = QInputDialog(self)
        dialogue.setWindowTitle("Joignable par Bluetooth")
        dialogue.setLabelText(f"Adresse Bluetooth de {peer.label} (ex. AA:BB:CC:DD:EE:FF) :\n"
                              "Elle figure dans les réglages Bluetooth de son appareil.")
        dialogue.setTextValue(actuelle)

        def _valider(texte: str) -> None:
            adresse = ecrire_bt(texte.strip()) if texte.strip() else ""
            if adresse and lire_bt(adresse) is None:
                self.notify("Adresse Bluetooth invalide : six paires de chiffres hexadécimaux.")
                return
            if adresse:
                peer.endpoint = adresse
                self.kernel._persist_peer(peer)
                asyncio.ensure_future(self.kernel._saluer_voisin(peer.peer_id))
                if not self.kernel.config.get("proximite.bluetooth", False):
                    self.notify("Adresse enregistrée. Activez le Bluetooth : Réglages › Réseau.",
                                duree_ms=7000)
                else:
                    self.notify(f"{peer.label} joignable par Bluetooth.")
        dialogue.textValueSelected.connect(_valider)
        dialogue.setAttribute(Qt.WA_DeleteOnClose)
        dialogue.open()

    def ouvrir_raccourcis(self) -> None:
        """Tous les raccourcis : lus dans les menus eux-mêmes, plus ceux de la saisie."""
        from PyQt5.QtWidgets import QDialog, QHeaderView, QTableWidget, QTableWidgetItem, QVBoxLayout
        from PyQt5.QtGui import QKeySequence
        lignes = []
        for action in self.findChildren(QAction):
            if action.shortcut().toString():
                lignes.append((action.shortcut().toString(QKeySequence.NativeText),
                               action.text().replace("&", "")))
        lignes += [("Entrée", "Envoyer le message"), ("Maj+Entrée", "Aller à la ligne"),
                   ("Ctrl+E", "Emojis"), ("Clic droit sur un mot souligné", "Suggestions d'orthographe"),
                   ("+ / − / 0 / R", "Lecteur : zoom, ajuster, tourner"),
                   ("Page préc. / Page suiv.", "Lecteur : page d'un PDF"), ("Échap", "Fermer une fenêtre")]
        lignes = sorted(dict(lignes).items(), key=lambda kv: kv[1])
        fenetre = QDialog(self)
        fenetre.setWindowTitle("Raccourcis clavier")
        fenetre.resize(520, 560)
        mise = QVBoxLayout(fenetre)
        table = QTableWidget(len(lignes), 2)
        table.setHorizontalHeaderLabels(["Touches", "Action"])
        table.verticalHeader().setVisible(False)
        table.setEditTriggers(QTableWidget.NoEditTriggers)
        table.horizontalHeader().setSectionResizeMode(1, QHeaderView.Stretch)
        for rang, (touches, action) in enumerate(lignes):
            table.setItem(rang, 0, QTableWidgetItem(touches))
            table.setItem(rang, 1, QTableWidgetItem(action))
        table.resizeColumnToContents(0)
        mise.addWidget(table)
        fenetre.setAttribute(Qt.WA_DeleteOnClose)
        fenetre.open()

    def ouvrir_messages_recents(self) -> None:
        from .protection import MessagesRecentsDialog
        fenetre = MessagesRecentsDialog(self)
        fenetre.setAttribute(Qt.WA_DeleteOnClose)
        fenetre.open()

    def ouvrir_journal_acces(self) -> None:
        from .protection import JournalAccesDialog
        fenetre = JournalAccesDialog(self.kernel, self)
        fenetre.setAttribute(Qt.WA_DeleteOnClose)
        fenetre.open()

    def ouvrir_statistiques(self) -> None:
        from .protection import StatistiquesDialog
        fenetre = StatistiquesDialog(self.kernel, self)
        fenetre.setAttribute(Qt.WA_DeleteOnClose)
        fenetre.open()

    def ouvrir_fichier_local(self) -> None:
        from PyQt5.QtWidgets import QFileDialog
        chemin, _ = QFileDialog.getOpenFileName(
            self, "Ouvrir un fichier", str(self.kernel.data_dir / "files"),
            "Images, PDF, sons, vidéos, textes (*.png *.jpg *.jpeg *.gif *.webp *.bmp *.pdf "
            "*.mp3 *.ogg *.opus *.wav *.flac *.m4a *.mp4 *.webm *.mkv *.mov *.txt *.md *.csv *.json);;"
            "Tous les fichiers (*)")
        if chemin:
            self.ouvrir_fichier(chemin)

    def _activer_orthographe(self) -> None:
        """Correcteur hors ligne, chargé en arrière-plan (français et anglais par défaut)."""
        config = self.kernel.config
        actif = bool(config.get("ui.orthographe", True))
        langues = tuple(config.get("ui.langues_orthographe", ["fr", "en"]) or ["fr", "en"])
        correcteur = getattr(self, "correcteur", None)
        if actif and (correcteur is None or tuple(correcteur.langues) != langues):
            from .orthographe import Correcteur
            self.correcteur = Correcteur(langues, self.kernel.data_dir / "dictionnaire.txt")
            self.correcteur.charger()
        if getattr(self, "correcteur", None) is not None:
            self.composer.activer_orthographe(self.correcteur, actif)

    def _silence_depuis_console(self, actif: bool) -> None:
        """/silence dans la console : menu, icône et sons suivent."""
        self._silence_depuis_icone(bool(actif))

    def _silence_depuis_icone(self, actif: bool) -> None:
        if self.action_silence.isChecked() != actif:
            self.action_silence.setChecked(actif)
            self._basculer_silence()

    def _basculer_silence(self) -> None:
        actif = self.action_silence.isChecked()
        self.notifications.regler_silence(actif)
        self.kernel.config.set("notifications.silencieux", actif)
        if actif:
            self.sons_arreter()
        self.notify("Ne pas déranger : activé — ni son ni alerte." if actif
                    else "Ne pas déranger : désactivé.")

    def releve_absence(self) -> str | None:
        """Ce qui est arrivé pendant que NKUL était fermé : messages non lus, appels manqués."""
        derniere = float(self.kernel.config.get("ui.derniere_fermeture", 0) or 0)
        non_lus = self.kernel.messages.unread_summary()
        manques = [a for a in self.kernel.historique_appels(None, 50)
                   if a["issue"] == "manqué" and a["debut"] >= derniere]
        if not non_lus and not manques:
            return None
        morceaux = []
        if non_lus:
            noms = []
            for peer_id, nombre in non_lus[:5]:
                peer = self.kernel.registry.get(peer_id)
                noms.append(f"{peer.label if peer else peer_id[:10]} ({nombre})")
            morceaux.append(f"{sum(n for _p, n in non_lus)} message(s) non lu(s) — " + ", ".join(noms))
        if manques:
            noms = {self.kernel.registry.get(a["peer_id"]).label
                    if self.kernel.registry.get(a["peer_id"]) else a["peer_id"][:10] for a in manques}
            morceaux.append(f"{len(manques)} appel(s) manqué(s) — " + ", ".join(sorted(noms)))
        return " · ".join(morceaux)

    def _archiver(self, peer) -> None:
        self.kernel.donnees.archiver(peer.peer_id)
        if self.active_id == peer.peer_id:
            self.vider_conversation()
        self.refresh_peers()
        self.notify(f"{peer.label} archivé — Correspondants › Archives pour le retrouver.")

    def _oublier(self, peer) -> None:
        """Supprimer un correspondant : corbeille (par défaut), archive ou effacement définitif."""
        from .donnees import SuppressionDialog

        dialogue = SuppressionDialog(peer.label, self.kernel.donnees.inventaire(peer.peer_id),
                                     self.kernel.donnees.jours_corbeille, self)
        dialogue.setAttribute(Qt.WA_DeleteOnClose)
        libelle, peer_id = peer.label, peer.peer_id

        def _decision(resultat: int) -> None:
            if resultat != SuppressionDialog.Accepted:
                return
            mode = dialogue.mode
            if mode == "archive":
                self.kernel.donnees.archiver(peer_id)
                message = f"{libelle} archivé."
            elif mode == "definitif":
                rapport = self.kernel.donnees.effacer_definitivement(peer_id)
                message = (f"{libelle} effacé définitivement : {rapport['messages']} message(s), "
                           f"{rapport['fichiers_effaces']} fichier(s), {rapport['appels']} appel(s).")
            else:
                self.kernel.donnees.mettre_a_la_corbeille(peer_id)
                message = (f"{libelle} mis à la corbeille — restaurable pendant "
                           f"{self.kernel.donnees.jours_corbeille} jour(s).")
            if self.active_id == peer_id:
                self.vider_conversation()
            self.refresh_peers()
            self.notify(message, duree_ms=7000)

        dialogue.finished.connect(_decision)
        dialogue.open()

    def ouvrir_corbeille(self, etat: str = "corbeille") -> None:
        from .donnees import ListeEtatDialog
        dialogue = ListeEtatDialog(self.kernel, etat, self, apres=self.refresh_peers)
        dialogue.setAttribute(Qt.WA_DeleteOnClose)
        dialogue.open()

    def nettoyer_donnees(self) -> None:
        apercu = self.kernel.donnees.nettoyer_orphelins(simulation=True)
        if not any(apercu.values()):
            self.notify("Aucune donnée orpheline : la base est propre.")
            return
        rapport = self.kernel.donnees.nettoyer_orphelins()
        self.notify(f"Nettoyage : {rapport['messages']} message(s), {rapport['transferts']} "
                    f"transfert(s), {rapport['appels']} appel(s), {rapport['fichiers']} fichier(s) "
                    "sans correspondant effacés.", duree_ms=8000)

    def sauvegarder(self) -> None:
        from .donnees import SauvegardeDialog

        proposition = str(self.kernel.dossier_sauvegardes() /
                          f"nkul-{time.strftime('%Y%m%d-%H%M')}.nkulsave")
        dialogue = SauvegardeDialog(proposition, self)
        dialogue.setAttribute(Qt.WA_DeleteOnClose)

        def _decision(resultat: int) -> None:
            if resultat != SauvegardeDialog.Accepted:
                return
            chemin, phrase = dialogue.chemin.text().strip(), dialogue.phrase_choisie
            fichiers = dialogue.fichiers.isChecked()

            async def _executer() -> None:
                self.notify("Sauvegarde en cours…", duree_ms=0)
                try:
                    bilan = await asyncio.get_running_loop().run_in_executor(
                        None, lambda: self.kernel.sauvegarder(chemin, phrase, fichiers))
                except Exception as erreur:
                    self.notify(f"Sauvegarde impossible : {erreur}", duree_ms=9000)
                    return
                self.notify(f"Sauvegarde écrite : {bilan['chemin']} "
                            f"({bilan['octets'] / 1048576:.1f} Mo).", duree_ms=9000)
            asyncio.ensure_future(_executer())

        dialogue.finished.connect(_decision)
        dialogue.open()

    def restaurer_sauvegarde(self) -> None:
        from .donnees import RestaurationDialog

        dialogue = RestaurationDialog(self)
        dialogue.setAttribute(Qt.WA_DeleteOnClose)

        def _decision(resultat: int) -> None:
            if resultat != RestaurationDialog.Accepted:
                return
            chemin, phrase = dialogue.chemin.text().strip(), dialogue.phrase.text()

            async def _executer() -> None:
                self.notify("Vérification et extraction de la sauvegarde…", duree_ms=4000)
                try:
                    await self.kernel.restaurer(chemin, phrase)
                except Exception as erreur:
                    # Le nœud n'a pas été touché : il continue normalement.
                    self.notify(f"Restauration impossible : {erreur}. Rien n'a été modifié.",
                                niveau="erreur", duree_ms=10000)
                    return
                from PyQt5.QtWidgets import QMessageBox
                avis = QMessageBox(QMessageBox.Information, "Restauration prête",
                                   "La sauvegarde est vérifiée et prête. NKUL va redémarrer "
                                   "pour l'appliquer ; ouvrez-le ensuite avec la phrase "
                                   "secrète du nœud restauré.\n\nL'état actuel sera "
                                   "conservé à côté, dans un dossier « avant-restauration ».",
                                   QMessageBox.Ok, self)
                avis.finished.connect(lambda _r: self._quitter_apres_restauration(relancer=True))
                avis.open()
            asyncio.ensure_future(_executer())

        dialogue.finished.connect(_decision)
        dialogue.open()

    def _quitter_apres_restauration(self, relancer: bool = False) -> None:
        import sys as _sys
        from PyQt5.QtCore import QProcess
        from PyQt5.QtWidgets import QApplication
        self._closing = True
        self._timer.stop()
        if relancer:
            # Relance après l'arrêt complet de celui-ci : l'échange des dossiers
            # se fait au démarrage, avant l'ouverture de la base.
            # Exécutable : sys.argv[0] EST le programme — le repasser en argument
            # le ferait prendre pour une option inconnue, et la relance échouait.
            arguments = list(_sys.argv[1:]) if getattr(_sys, "frozen", False) else list(_sys.argv)
            QProcess.startDetached(_sys.executable, arguments + ["--attendre-fermeture"])
        QApplication.quit()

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
        self.conv_title._nkul_brut = False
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
                endpoint=point, onion=onion, sas=code,
                endpoint_public=self.kernel.adresse_publique_a_partager())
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
        peer = self.kernel.enregistrer_carte(card)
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
        # Composants absents (17.14) : un exécutable incomplet désactivait des
        # fonctions sans rien dire — la carte « ne chargeait plus ».
        self._plus_tard(2500, self._verifier_composants)
        self._plus_tard(4000, self._verifier_parefeu)
        if report.get("config_modifiee"):
            ecart = report["config_modifiee"]
            self.console.append(
                f"  ⚠ config.json a été modifié hors de NKUL ({len(ecart['changements'])} "
                f"réglage(s), dont {ecart['sensibles']} sensible(s) neutralisé(s)).", C["danger"])
            QTimer.singleShot(900, lambda: self.alerte_config(ecart, au_demarrage=True))
        # Notifications hors ligne : ce qui est arrivé pendant que NKUL était fermé.
        absence = self.releve_absence()
        if absence:
            self.console.append(f"  Pendant votre absence : {absence}", C["pending"])
            QTimer.singleShot(1500, lambda: self.notify(f"Pendant votre absence : {absence}",
                                                        duree_ms=12000))
            self.notifications.notifier("NKUL — pendant votre absence", absence)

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
        with contextlib.suppress(Exception):
            self.kernel.config.set("ui.derniere_fermeture", int(time.time()))
            self.kernel.config.save()
        self.sons_arreter()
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
