"""
ui/qt/dialogs.py — Dialogues.

Le dialogue de vérification est le moment le plus important de l'application.
C'est le seul endroit où l'utilisateur fait quelque chose que la cryptographie ne
peut pas faire à sa place : constater qu'il parle bien à la personne qu'il croit.
Il est donc conçu pour un usage à voix haute — deux sceaux côte à côte, une
empreinte découpée en lignes courtes, et un vocabulaire qui dit ce qui se passe
si l'on se trompe.
"""

from __future__ import annotations

from PyQt5.QtCore import QRectF, Qt
from PyQt5.QtGui import QColor, QFont, QPainter
from PyQt5.QtWidgets import (
    QCheckBox, QDialog, QFormLayout, QFrame, QHBoxLayout, QLabel, QLineEdit,
    QPushButton, QVBoxLayout, QWidget,
)

from .seal import SealWidget, fingerprint_lines, paint_seal
from .theme import style_button, C, mono_font, trust_color, ui_font


def _title(text: str) -> QLabel:
    label = QLabel(text)
    label.setFont(ui_font(14, QFont.DemiBold))
    return label


def _hint(text: str) -> QLabel:
    label = QLabel(text)
    label.setWordWrap(True)
    label.setFont(ui_font(9))
    label.setStyleSheet(f"color: {C['slate']};")
    return label


def _rule() -> QFrame:
    line = QFrame()
    line.setFrameShape(QFrame.HLine)
    line.setStyleSheet(f"color: {C['line']};")
    return line


# ================================================================ phrase secrète

class PassphraseDialog(QDialog):
    """
    Ouverture du nœud. À la création d'une identité, la phrase est demandée deux
    fois : une faute de frappe rendrait l'identité et l'historique définitivement
    inaccessibles, et aucune récupération n'est possible.
    """

    def __init__(self, creating: bool, data_dir: str, parent=None) -> None:
        super().__init__(parent)
        self.creating = creating
        self.setWindowTitle("NKUL")
        self.setMinimumWidth(460)

        layout = QVBoxLayout(self)
        layout.setContentsMargins(30, 26, 30, 24)
        layout.setSpacing(14)

        layout.addWidget(_title("Créer une identité" if creating else "Ouvrir le nœud"))
        if creating:
            layout.addWidget(_hint(
                "Une paire de clés va être générée sur cette machine. Cette phrase "
                "protège la clé privée et l'historique des conversations. Elle n'est "
                "stockée nulle part : si vous l'oubliez, tout est définitivement perdu."))
        else:
            layout.addWidget(_hint(f"Répertoire de données : {data_dir}"))
        layout.addWidget(_rule())

        form = QFormLayout()
        form.setSpacing(9)
        self.first = QLineEdit()
        self.first.setEchoMode(QLineEdit.Password)
        self.first.setFont(mono_font(10))
        form.addRow("Phrase secrète", self.first)

        self.second = QLineEdit()
        self.second.setEchoMode(QLineEdit.Password)
        self.second.setFont(mono_font(10))
        if creating:
            form.addRow("Confirmation", self.second)
        layout.addLayout(form)

        self.feedback = QLabel()
        self.feedback.setFont(mono_font(8))
        self.feedback.setMinimumHeight(16)
        layout.addWidget(self.feedback)

        buttons = QHBoxLayout()
        buttons.addStretch(1)
        cancel = QPushButton("Quitter")
        cancel.clicked.connect(self.reject)
        buttons.addWidget(cancel)
        self.confirm = QPushButton("Créer l'identité" if creating else "Ouvrir")
        style_button(self.confirm, "primary")
        self.confirm.setDefault(True)
        self.confirm.clicked.connect(self._validate)
        buttons.addWidget(self.confirm)
        layout.addLayout(buttons)

        self.first.textChanged.connect(self._check)
        self.second.textChanged.connect(self._check)
        self.first.returnPressed.connect(self._validate)
        self.second.returnPressed.connect(self._validate)
        self._check()

    def _check(self) -> None:
        if not self.creating:
            self.confirm.setEnabled(bool(self.first.text()))
            return
        first, second = self.first.text(), self.second.text()
        if first and len(first) < 8:
            self.feedback.setText("Huit caractères au minimum.")
            self.feedback.setStyleSheet(f"color: {C['pending']};")
            self.confirm.setEnabled(False)
        elif first and second and first != second:
            self.feedback.setText("Les deux saisies diffèrent.")
            self.feedback.setStyleSheet(f"color: {C['danger']};")
            self.confirm.setEnabled(False)
        else:
            self.feedback.setText("")
            self.confirm.setEnabled(bool(first) and first == second)

    def _validate(self) -> None:
        if self.confirm.isEnabled():
            self.accept()

    @property
    def passphrase(self) -> str:
        return self.first.text()

    def effacer_phrase(self) -> None:
        """
        Vide les champs de saisie de la phrase secrète.

        `passphrase` est une propriété en lecture seule : on ne peut pas lui
        affecter None. Pour ne pas laisser la phrase en mémoire une fois le
        nœud démarré, on vide les champs qui la contiennent réellement.
        """
        self.first.clear()
        self.second.clear()

    def show_error(self, message: str) -> None:
        self.feedback.setText(message)
        self.feedback.setStyleSheet(f"color: {C['danger']};")
        self.first.clear()
        self.first.setFocus()


# ============================================================== vérification

class SealComparison(QWidget):
    """
    Deux sceaux côte à côte, à la taille qui permet de les comparer de loin.

    Les légendes sont tracées par le composant plutôt que posées dans une
    disposition voisine : c'est le seul moyen de garantir qu'elles restent
    alignées sous leur sceau quelle que soit la taille du dialogue.
    """

    SIZE = 124
    GAP = 44

    def __init__(self, own_id: str, peer_id: str, peer_label: str, parent=None) -> None:
        super().__init__(parent)
        self.own_id = own_id
        self.peer_id = peer_id
        self.peer_label = peer_label
        # Hauteur fixe et non minimale : une disposition verticale peut
        # comprimer une hauteur minimale, ce qui rognait les légendes.
        self.setFixedHeight(self.SIZE + 40)

    def paintEvent(self, event) -> None:  # noqa: N802 - API Qt
        painter = QPainter(self)
        painter.setRenderHint(QPainter.Antialiasing, True)
        total = self.SIZE * 2 + self.GAP
        left = (self.width() - total) / 2

        paint_seal(painter, QRectF(left, 4, self.SIZE, self.SIZE),
                   self.own_id, "approuvé")
        paint_seal(painter, QRectF(left + self.SIZE + self.GAP, 4, self.SIZE, self.SIZE),
                   self.peer_id, "authentifié")

        painter.setFont(mono_font(8))
        for offset, text, colour in (
                (0, "le vôtre", C["verified"]),
                (self.SIZE + self.GAP, self.peer_label, C["pending"])):
            painter.setPen(QColor(colour))
            painter.drawText(
                QRectF(left + offset, self.SIZE + 12, self.SIZE, 22),
                Qt.AlignHCenter | Qt.AlignTop, text)
        painter.end()


class VerifyDialog(QDialog):
    """
    Comparaison d'empreintes hors bande.

    L'authentification mutuelle prouve qu'un pair détient la clé privée
    correspondant à la clé publique annoncée. Elle ne prouve pas que cette clé
    appartient à la personne attendue : c'est exactement le rôle de ce dialogue.
    """

    def __init__(self, own_id: str, own_fingerprint: str,
                 peer_label: str, peer_id: str, peer_fingerprint: str,
                 sas: str | None = None, parent=None) -> None:
        super().__init__(parent)
        self.setWindowTitle(f"Vérifier {peer_label}")
        self.setMinimumWidth(660)

        layout = QVBoxLayout(self)
        layout.setContentsMargins(30, 26, 30, 24)
        layout.setSpacing(14)

        layout.addWidget(_title(f"Vérifier l'identité de {peer_label}"))
        layout.addWidget(_hint(
            "Appelez cette personne, ou rencontrez-la. Lisez-lui le code ci-dessous "
            "et demandez-lui ce qu'elle voit de son côté. Ce code dépend de vos deux "
            "clés : un tiers qui se serait interposé ne peut pas vous en faire "
            "afficher un identique."))

        if sas:
            cadre = QFrame()
            cadre.setObjectName("SasBox")
            cadre.setStyleSheet(
                f"#SasBox {{ background: {C['petrolSoft']}; border: 1px solid "
                f"{C['petrol']}; border-radius: 4px; }}")
            interne = QVBoxLayout(cadre)
            interne.setContentsMargins(18, 14, 18, 14)
            interne.setSpacing(4)
            legende = QLabel("Code à comparer de vive voix")
            legende.setFont(ui_font(9))
            legende.setStyleSheet(f"color: {C['slate']}; background: transparent;")
            legende.setAlignment(Qt.AlignCenter)
            interne.addWidget(legende)
            # Le code est réparti en lignes de trois mots. Laisser le retour à
            # la ligne automatique le coupait n'importe où, en laissant un
            # séparateur orphelin en fin de ligne — et un code mal présenté se
            # lit mal à voix haute, ce qui est précisément son unique usage.
            morceaux = [m.strip() for m in sas.split("·") if m.strip()]
            for depart in range(0, len(morceaux), 3):
                ligne = QLabel(" · ".join(morceaux[depart:depart + 3]))
                ligne.setFont(mono_font(16, QFont.Bold, spacing=0.6))
                ligne.setAlignment(Qt.AlignCenter)
                ligne.setStyleSheet(
                    f"color: {C['accentText']}; background: transparent;")
                ligne.setTextInteractionFlags(Qt.TextSelectableByMouse)
                interne.addWidget(ligne)
            layout.addWidget(cadre)

        layout.addWidget(SealComparison(own_id, peer_id, peer_label))
        layout.addWidget(_rule())

        block = QVBoxLayout()
        block.setSpacing(3)
        caption = QLabel(f"Empreinte de {peer_label} — vérification de repli")
        caption.setFont(ui_font(9, QFont.DemiBold))
        block.addWidget(caption)
        for line in fingerprint_lines(peer_fingerprint):
            row = QLabel(line)
            row.setFont(mono_font(12, QFont.DemiBold, spacing=1.2))
            row.setStyleSheet(f"color: {C['slate']};")
            row.setTextInteractionFlags(Qt.TextSelectableByMouse)
            block.addWidget(row)
        layout.addLayout(block)

        self.confirm_box = QCheckBox(
            "Mon correspondant voit le même code, et je reconnais sa voix")
        self.confirm_box.setMinimumWidth(540)
        self.confirm_box.setFont(ui_font(9))
        self.confirm_box.toggled.connect(lambda on: self.approve.setEnabled(on))
        layout.addWidget(self.confirm_box)

        buttons = QHBoxLayout()
        self.block_button = QPushButton("Bloquer ce pair")
        style_button(self.block_button, "danger")
        self.block_button.clicked.connect(lambda: self.done(2))
        buttons.addWidget(self.block_button)
        buttons.addStretch(1)
        later = QPushButton("Plus tard")
        later.clicked.connect(self.reject)
        buttons.addWidget(later)
        self.approve = QPushButton("Les codes concordent")
        style_button(self.approve, "primary")
        self.approve.setEnabled(False)
        self.approve.clicked.connect(self.accept)
        buttons.addWidget(self.approve)
        layout.addLayout(buttons)


# ================================================================== contact

class AddContactDialog(QDialog):
    """Ajout manuel d'un correspondant, avec point de terminaison facultatif."""

    def __init__(self, parent=None) -> None:
        super().__init__(parent)
        self.setWindowTitle("Ajouter un correspondant")
        self.setMinimumWidth(520)

        layout = QVBoxLayout(self)
        layout.setContentsMargins(30, 26, 30, 24)
        layout.setSpacing(14)
        layout.addWidget(_title("Ajouter un correspondant"))
        layout.addWidget(_hint(
            "L'identifiant est la clé publique de votre correspondant : demandez-la "
            "lui directement. Sur un réseau sans annuaire, précisez aussi son adresse "
            "pour pouvoir le joindre."))

        form = QFormLayout()
        form.setSpacing(9)
        self.alias = QLineEdit()
        self.alias.setPlaceholderText("bob")
        form.addRow("Nom court", self.alias)
        self.peer_id = QLineEdit()
        self.peer_id.setFont(mono_font(9))
        self.peer_id.setPlaceholderText("64 caractères hexadécimaux")
        form.addRow("Identifiant", self.peer_id)
        self.endpoint = QLineEdit()
        self.endpoint.setFont(mono_font(9))
        self.endpoint.setPlaceholderText("192.168.1.42:9468  (facultatif)")
        form.addRow("Adresse", self.endpoint)
        layout.addLayout(form)

        self.preview = QLabel()
        self.preview.setFont(mono_font(8))
        self.preview.setMinimumHeight(16)
        layout.addWidget(self.preview)

        self.seal_row = QHBoxLayout()
        self.seal = SealWidget("", 48, "découvert")
        self.seal.setVisible(False)
        self.seal_row.addWidget(self.seal)
        self.seal_caption = QLabel()
        self.seal_caption.setFont(mono_font(8))
        self.seal_caption.setStyleSheet(f"color: {C['slate']};")
        self.seal_row.addWidget(self.seal_caption)
        self.seal_row.addStretch(1)
        layout.addLayout(self.seal_row)

        buttons = QHBoxLayout()
        buttons.addStretch(1)
        cancel = QPushButton("Annuler")
        cancel.clicked.connect(self.reject)
        buttons.addWidget(cancel)
        self.confirm = QPushButton("Ajouter")
        style_button(self.confirm, "primary")
        self.confirm.setEnabled(False)
        self.confirm.clicked.connect(self.accept)
        buttons.addWidget(self.confirm)
        layout.addLayout(buttons)

        self.peer_id.textChanged.connect(self._check)
        self.alias.textChanged.connect(self._check)

    def _check(self) -> None:
        raw = self.peer_id.text().strip().lower()
        valid = len(raw) == 64 and all(c in "0123456789abcdef" for c in raw)
        self.seal.setVisible(valid)
        if valid:
            self.seal.set_peer(raw, "découvert")
            self.seal_caption.setText(
                "Voici le sceau de cette clé. Demandez à votre\n"
                "correspondant s'il voit le même de son côté.")
            self.preview.setText("")
        else:
            self.seal_caption.setText("")
            self.preview.setText(
                "" if not raw else f"{len(raw)} caractères sur 64 attendus.")
            self.preview.setStyleSheet(f"color: {C['pending']};")
        self.confirm.setEnabled(valid and bool(self.alias.text().strip()))

    @property
    def values(self) -> tuple[str, str, str]:
        return (self.alias.text().strip(), self.peer_id.text().strip().lower(),
                self.endpoint.text().strip())


# =================================================================== groupes

class GroupDialog(QDialog):
    """Création ou adhésion à un groupe tribal."""

    def __init__(self, mode: str = "create", known_name: str = "", parent=None) -> None:
        super().__init__(parent)
        self.mode = mode
        creating = mode == "create"
        self.setWindowTitle("Créer un groupe" if creating else "Rejoindre un groupe")
        self.setMinimumWidth(500)

        layout = QVBoxLayout(self)
        layout.setContentsMargins(30, 26, 30, 24)
        layout.setSpacing(14)
        layout.addWidget(_title("Créer un groupe" if creating else "Rejoindre un groupe"))
        layout.addWidget(_hint(
            "Un groupe n'a pas d'administrateur. L'appartenance tient à un secret "
            "partagé — le totem — que vous transmettez de vive voix. Ne l'envoyez "
            "jamais par NKUL : il perdrait tout intérêt."
            if creating else
            "Saisissez le totem que le groupe vous a transmis de vive voix."))

        form = QFormLayout()
        form.setSpacing(9)
        self.name = QLineEdit(known_name)
        self.name.setPlaceholderText("baobab")
        form.addRow("Nom du groupe", self.name)
        self.totem = QLineEdit()
        self.totem.setFont(mono_font(10))
        self.totem.setPlaceholderText("huit caractères au minimum")
        form.addRow("Totem", self.totem)
        layout.addLayout(form)

        self.feedback = QLabel()
        self.feedback.setFont(mono_font(8))
        self.feedback.setMinimumHeight(16)
        layout.addWidget(self.feedback)

        buttons = QHBoxLayout()
        buttons.addStretch(1)
        cancel = QPushButton("Annuler")
        cancel.clicked.connect(self.reject)
        buttons.addWidget(cancel)
        self.confirm = QPushButton("Créer" if creating else "Rejoindre")
        style_button(self.confirm, "primary")
        self.confirm.setEnabled(False)
        self.confirm.clicked.connect(self.accept)
        buttons.addWidget(self.confirm)
        layout.addLayout(buttons)

        self.name.textChanged.connect(self._check)
        self.totem.textChanged.connect(self._check)

    def _check(self) -> None:
        totem = self.totem.text()
        if totem and len(totem) < 8:
            self.feedback.setText("Le totem doit compter au moins huit caractères.")
            self.feedback.setStyleSheet(f"color: {C['pending']};")
        else:
            self.feedback.setText("")
        self.confirm.setEnabled(bool(self.name.text().strip()) and len(totem) >= 8)

    @property
    def values(self) -> tuple[str, str]:
        return self.name.text().strip(), self.totem.text()


# ================================================================ verrouillage

class UnlockDialog(QDialog):
    """
    Écran de verrouillage.

    Modal et sans bouton de fermeture : le seul moyen de revenir à
    l'application est de fournir les identifiants, ou de quitter. Un verrou
    contournable d'un clic ne verrouillerait rien.
    """

    def __init__(self, has_totp: bool, guard=None, parent=None) -> None:
        super().__init__(parent)
        self.guard = guard
        self.messages_recus = 0
        self.appels_manques = 0
        self.setWindowTitle("NKUL — verrouillé")
        self.setMinimumWidth(460)
        # Fenêtre de premier niveau, avec sa propre entrée dans la barre des
        # tâches : on doit toujours pouvoir la retrouver. Pas de bouton de
        # fermeture — seuls « Déverrouiller » et « Quitter » en sortent.
        self.setWindowFlags(Qt.Window | Qt.CustomizeWindowHint | Qt.WindowTitleHint
                            | Qt.WindowMinimizeButtonHint)
        self.setModal(True)

        layout = QVBoxLayout(self)
        layout.setContentsMargins(30, 26, 30, 24)
        layout.setSpacing(14)
        layout.addWidget(_title("Nœud verrouillé"))
        layout.addWidget(_hint(
            "Le réseau reste actif et les messages continuent d'arriver ; ils ne "
            "seront affichés qu'après déverrouillage."))

        # Compteur d'activité, actualisé pendant le verrouillage.
        #
        # La notification système ne suffit pas : elle dépend de la plateforme,
        # peut être désactivée, et n'apparaît qu'un instant. L'écran de
        # verrouillage étant sous les yeux de l'utilisateur, c'est là que
        # l'information doit figurer — sans jamais divulguer de contenu, ce que
        # le verrou est précisément censé empêcher.
        self.activite = QLabel()
        self.activite.setWordWrap(True)
        self.activite.setFont(ui_font(10, QFont.DemiBold))
        self.activite.setStyleSheet(f"color: {C['accentText']};")
        self.activite.setVisible(False)
        layout.addWidget(self.activite)

        layout.addWidget(_rule())

        form = QFormLayout()
        form.setSpacing(9)
        self.passphrase = QLineEdit()
        self.passphrase.setEchoMode(QLineEdit.Password)
        self.passphrase.setFont(mono_font(10))
        form.addRow("Phrase secrète", self.passphrase)

        self.code = QLineEdit()
        self.code.setFont(mono_font(11))
        self.code.setMaxLength(8)
        self.code.setPlaceholderText("123456")
        if has_totp:
            form.addRow("Second facteur", self.code)
        layout.addLayout(form)

        self.feedback = QLabel()
        self.feedback.setFont(mono_font(8))
        self.feedback.setWordWrap(True)
        self.feedback.setMinimumHeight(30)
        layout.addWidget(self.feedback)

        buttons = QHBoxLayout()
        quitter = QPushButton("Quitter")
        style_button(quitter, "danger")
        quitter.clicked.connect(lambda: self.done(2))
        buttons.addWidget(quitter)
        buttons.addStretch(1)
        self.confirm = QPushButton("Déverrouiller")
        style_button(self.confirm, "primary")
        self.confirm.setDefault(True)
        self.confirm.clicked.connect(self._try)
        buttons.addWidget(self.confirm)
        layout.addLayout(buttons)

        self.passphrase.returnPressed.connect(self._try)
        self.code.returnPressed.connect(self._try)

    def signaler_message(self, expediteur: str = "") -> None:
        """
        Signale l'arrivée d'un message, sans rien dire de son contenu.

        L'expéditeur lui-même n'est pas nommé : sur un poste verrouillé, savoir
        *qui* écrit est déjà une information, et c'est souvent la plus
        sensible.
        """
        self.messages_recus += 1
        self._rafraichir_activite()

    def signaler_appel(self) -> None:
        self.appels_manques += 1
        self._rafraichir_activite()

    def _rafraichir_activite(self) -> None:
        morceaux = []
        if self.messages_recus:
            morceaux.append(f"{self.messages_recus} message"
                            f"{'s' if self.messages_recus > 1 else ''} reçu"
                            f"{'s' if self.messages_recus > 1 else ''}")
        if self.appels_manques:
            morceaux.append(f"{self.appels_manques} appel"
                            f"{'s' if self.appels_manques > 1 else ''} manqué"
                            f"{'s' if self.appels_manques > 1 else ''}")
        if not morceaux:
            self.activite.setVisible(False)
            return
        self.activite.setText("● " + " · ".join(morceaux)
                              + " — déverrouillez pour les consulter.")
        self.activite.setVisible(True)

    def _try(self) -> None:
        from ...core.security.access import AccessError

        if self.guard is None:
            self.accept()
            return
        try:
            self.guard.unlock(self.passphrase.text(), self.code.text() or None)
        except AccessError as error:
            self.feedback.setText(str(error))
            self.feedback.setStyleSheet(f"color: {C['danger']};")
            self.passphrase.clear()
            self.code.clear()
            self.passphrase.setFocus()
            return
        self.accept()

    def keyPressEvent(self, event) -> None:  # noqa: N802 - API Qt
        # Échap ne doit pas fermer un écran de verrouillage.
        if event.key() == Qt.Key_Escape:
            return
        super().keyPressEvent(event)


class CardImportDialog(QDialog):
    """
    Chargement d'une carte reçue par courriel ou messagerie.

    Le dialogue affiche systématiquement ce que la carte prouve et ce qu'elle ne
    prouve pas : c'est le seul moyen d'éviter qu'une carte valide soit prise
    pour une preuve d'identité.
    """

    def __init__(self, registry=None, parent=None) -> None:
        super().__init__(parent)
        self.registry = registry
        self.verdict = None
        self.setWindowTitle("Charger une carte d'identité")
        self.setMinimumWidth(600)

        layout = QVBoxLayout(self)
        layout.setContentsMargins(30, 26, 30, 24)
        layout.setSpacing(14)
        layout.addWidget(_title("Charger une carte d'identité"))
        layout.addWidget(_hint(
            "Choisissez l'image reçue, ou collez le texte de la carte. La "
            "signature sera vérifiée."))

        ligne = QHBoxLayout()
        self.source = QLineEdit()
        self.source.setFont(mono_font(9))
        self.source.setPlaceholderText("chemin de l'image, ou texte NKUL1:…")
        ligne.addWidget(self.source, 1)
        parcourir = QPushButton("Parcourir…")
        parcourir.clicked.connect(self._browse)
        ligne.addWidget(parcourir)
        layout.addLayout(ligne)

        analyser = QPushButton("Analyser la carte")
        style_button(analyser, "primary")
        analyser.clicked.connect(self._analyse)
        layout.addWidget(analyser)

        self.resultat = QLabel()
        self.resultat.setWordWrap(True)
        self.resultat.setFont(mono_font(9))
        self.resultat.setMinimumHeight(140)
        self.resultat.setAlignment(Qt.AlignTop)
        layout.addWidget(self.resultat)

        buttons = QHBoxLayout()
        buttons.addStretch(1)
        annuler = QPushButton("Annuler")
        annuler.clicked.connect(self.reject)
        buttons.addWidget(annuler)
        self.confirm = QPushButton("Enregistrer ce correspondant")
        style_button(self.confirm, "primary")
        self.confirm.setEnabled(False)
        self.confirm.clicked.connect(self.accept)
        buttons.addWidget(self.confirm)
        layout.addLayout(buttons)

    def _browse(self) -> None:
        from PyQt5.QtWidgets import QFileDialog
        chemin, _ = QFileDialog.getOpenFileName(
            self, "Carte d'identité", "",
            "Images et cartes (*.png *.jpg *.jpeg *.txt *.card);;Tous (*)")
        if chemin:
            self.source.setText(chemin)
            self._analyse()

    def _analyse(self) -> None:
        from ...services import identity_card as carte

        texte = self.source.text().strip()
        if not texte:
            return
        verdict = carte.load(texte, self.registry)
        self.verdict = verdict

        if verdict.level == carte.INVALIDE:
            self.resultat.setText(f"✗ {verdict.message}")
            self.resultat.setStyleSheet(f"color: {C['danger']};")
            self.confirm.setEnabled(False)
            return

        c = verdict.card
        lignes = [f"Identifiant : {c.peer_id[:40]}…",
                  f"Empreinte   : {c.fingerprint}"]
        if c.alias:
            lignes.append(f"Nom annoncé : {c.alias}")
        if c.endpoint:
            lignes.append(f"Adresse     : {c.endpoint}")
        if c.stale:
            lignes.append(f"⚠ Carte émise il y a {c.age_days} jours.")
        lignes += ["", verdict.message]

        couleur = C["danger"] if verdict.level == carte.CONFLIT else C["ink"]
        self.resultat.setText("\n".join(lignes))
        self.resultat.setStyleSheet(f"color: {couleur};")
        self.confirm.setEnabled(verdict.usable)


# ======================================================== Wi-Fi sans routeur (17.15)

class DialogueWifi(QDialog):
    """
    Ouvrir un réseau Wi-Fi depuis ce poste, ou rejoindre celui d'un autre.

    Les opérations du système (quelques secondes) tournent hors de l'interface ;
    chaque résultat est affiché tel quel, échec compris, avec la marche à suivre.
    """

    def __init__(self, kernel, parent=None) -> None:
        super().__init__(parent)
        from PyQt5.QtWidgets import QListWidget
        self.kernel = kernel
        self.setWindowTitle("Wi-Fi sans routeur")
        self.setMinimumWidth(540)
        colonne = QVBoxLayout(self)
        colonne.addWidget(_title("Wi-Fi sans routeur"))
        colonne.addWidget(_hint(
            "Un poste ouvre un réseau Wi-Fi, les autres le rejoignent : messages, fichiers et "
            "appels y passent comme sur un réseau local, sans Internet. Portée : une centaine "
            "de mètres à découvert. Un téléphone en « point d'accès » (données coupées) fait "
            "la même chose."))
        colonne.addWidget(_rule())

        colonne.addWidget(QLabel("<b>Ce poste ouvre le réseau</b>"))
        self.identifiants = QLabel("")
        self.identifiants.setFont(mono_font(13))
        self.identifiants.setTextInteractionFlags(Qt.TextSelectableByMouse)
        colonne.addWidget(self.identifiants)
        ligne = QHBoxLayout()
        self.bouton_ouvrir = QPushButton("Ouvrir le réseau")
        style_button(self.bouton_ouvrir, "primary")
        self.bouton_ouvrir.clicked.connect(self._ouvrir)
        self.bouton_fermer = QPushButton("Fermer le réseau")
        self.bouton_fermer.clicked.connect(self._fermer)
        ligne.addWidget(self.bouton_ouvrir)
        ligne.addWidget(self.bouton_fermer)
        ligne.addStretch(1)
        colonne.addLayout(ligne)
        colonne.addWidget(_rule())

        colonne.addWidget(QLabel("<b>Rejoindre le réseau d'un autre poste</b>"))
        self.liste = QListWidget()
        self.liste.setMinimumHeight(84)
        self.liste.setMaximumHeight(120)
        colonne.addWidget(self.liste)
        formulaire = QFormLayout()
        self.cle = QLineEdit()
        self.cle.setPlaceholderText("la clé affichée sur le poste qui a ouvert le réseau")
        formulaire.addRow("Clé :", self.cle)
        colonne.addLayout(formulaire)
        ligne = QHBoxLayout()
        chercher = QPushButton("Rechercher")
        chercher.clicked.connect(self._chercher)
        self.bouton_rejoindre = QPushButton("Rejoindre")
        style_button(self.bouton_rejoindre, "primary")
        self.bouton_rejoindre.clicked.connect(self._rejoindre)
        ligne.addWidget(chercher)
        ligne.addWidget(self.bouton_rejoindre)
        ligne.addStretch(1)
        colonne.addLayout(ligne)
        self.etat = _hint("")
        colonne.addWidget(self.etat)
        fermer = QPushButton("Fermer la fenêtre")
        fermer.clicked.connect(self.accept)
        colonne.addWidget(fermer, alignment=Qt.AlignRight)
        self._afficher()

    # ------------------------------------------------------------ affichage

    def _ajuster(self) -> None:
        """
        Hauteur calculée pour la largeur réelle : sans cela, Qt sous-estime les
        textes à la ligne et la fenêtre s'ouvrait écrasée, textes tronqués.
        """
        try:
            largeur = max(self.width(), self.minimumWidth())
            hauteur = self.layout().totalHeightForWidth(largeur)
            if hauteur > 0:
                self.setMinimumHeight(hauteur)
                if self.height() < hauteur:
                    self.resize(largeur, hauteur)
        except RuntimeError:
            pass

    def showEvent(self, evenement) -> None:
        super().showEvent(evenement)
        self._ajuster()

    def _dire(self, texte: str, erreur: bool = False) -> None:
        try:
            self.etat.setText(texte)
            self.etat.setStyleSheet(f"color: {C['danger'] if erreur else C['slate']};")
        except RuntimeError:
            return                                      # fenêtre fermée entre-temps
        self._ajuster()

    def _afficher(self) -> None:
        try:
            e = self.kernel.point_acces().etat()
            if e["actif"]:
                self.identifiants.setText(f"Réseau : {e['ssid']}\nClé    : {e['cle']}")
            else:
                self.identifiants.setText("Aucun réseau ouvert par ce poste.")
            self.bouton_ouvrir.setEnabled(not e["actif"])
            self.bouton_fermer.setEnabled(e["actif"])
        except RuntimeError:
            pass

    def _lancer(self, coroutine) -> None:
        import asyncio
        asyncio.ensure_future(coroutine)

    # -------------------------------------------------------------- actions

    def _ouvrir(self) -> None:
        from ...core.network.wifi_local import ErreurWifi
        self._dire("Ouverture du réseau… NKUL essaie, si besoin, plusieurs méthodes selon la carte "
                   "Wi-Fi (jusqu'à deux minutes).")
        self.bouton_ouvrir.setEnabled(False)

        async def _faire():
            try:
                e = await self.kernel.creer_wifi()
                methode = f" (méthode : {e['methode_libelle']})" if e.get("methode_libelle") else ""
                self._dire(f"Réseau ouvert{methode}. Sur les autres postes : NKUL › Réglages › Réseau › "
                           f"Wi-Fi sans routeur › Rejoindre « {e['ssid']} » avec la clé ci-dessus "
                           "(ou les réglages Wi-Fi du système, ou un téléphone).")
            except ErreurWifi as erreur:
                self._dire(str(erreur), erreur=True)
            except Exception as erreur:                   # jamais d'exception dans Qt
                self._dire(f"Échec inattendu : {erreur}", erreur=True)
            self._afficher()
        self._lancer(_faire())

    def _fermer(self) -> None:
        async def _faire():
            try:
                await self.kernel.fermer_wifi()
            except Exception:
                pass
            self._dire("Réseau fermé.")
            self._afficher()
        self._lancer(_faire())

    def _chercher(self) -> None:
        from ...core.network.wifi_local import reseaux_visibles
        self._dire("Recherche des réseaux alentour…")

        async def _faire():
            import asyncio
            reseaux = await asyncio.get_running_loop().run_in_executor(None, reseaux_visibles)
            try:
                self.liste.clear()
                for r in reseaux:
                    self.liste.addItem(f"{r['ssid']}   ({r['signal']} %)")
                    self.liste.item(self.liste.count() - 1).setData(Qt.UserRole, r["ssid"])
                if reseaux:
                    self.liste.setCurrentRow(0)
            except RuntimeError:
                return
            self._dire(f"{len(reseaux)} réseau(x) NKUL alentour." if reseaux else
                       "Aucun réseau NKUL alentour. Le poste qui l'a ouvert est-il à moins de "
                       "100 m ? Son Wi-Fi est-il allumé ?")
        self._lancer(_faire())

    def _rejoindre(self) -> None:
        from ...core.network.wifi_local import ErreurWifi
        element = self.liste.currentItem()
        if element is None:
            self._dire("Choisissez un réseau dans la liste (« Rechercher » d'abord).", erreur=True)
            return
        ssid, cle = element.data(Qt.UserRole), self.cle.text().strip()
        self._dire(f"Connexion à « {ssid} »…")

        async def _faire():
            try:
                self._dire(await self.kernel.rejoindre_wifi(ssid, cle))
            except ErreurWifi as erreur:
                self._dire(str(erreur), erreur=True)
            except Exception as erreur:
                self._dire(f"Échec inattendu : {erreur}", erreur=True)
        self._lancer(_faire())
