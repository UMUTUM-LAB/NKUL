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
    QPushButton, QSpinBox, QVBoxLayout, QWidget,
)

from .seal import SealWidget, fingerprint_lines, paint_seal
from .theme import C, mono_font, trust_color, ui_font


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
        self.setWindowTitle("PyP2PChat")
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
        self.confirm.setProperty("kind", "primary")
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
                 parent=None) -> None:
        super().__init__(parent)
        self.setWindowTitle(f"Vérifier {peer_label}")
        self.setMinimumWidth(620)

        layout = QVBoxLayout(self)
        layout.setContentsMargins(30, 26, 30, 24)
        layout.setSpacing(14)

        layout.addWidget(_title(f"Vérifier l'identité de {peer_label}"))
        layout.addWidget(_hint(
            "Appelez cette personne, ou rencontrez-la. Comparez les deux motifs, "
            "puis lisez l'empreinte à voix haute. Sans cette vérification, rien ne "
            "distingue votre correspondant d'un tiers qui se serait interposé lors "
            "du premier contact."))

        layout.addWidget(SealComparison(own_id, peer_id, peer_label))
        layout.addWidget(_rule())

        block = QVBoxLayout()
        block.setSpacing(3)
        caption = QLabel(f"Empreinte annoncée par {peer_label}")
        caption.setFont(ui_font(9, QFont.DemiBold))
        block.addWidget(caption)
        for line in fingerprint_lines(peer_fingerprint):
            row = QLabel(line)
            row.setFont(mono_font(13, QFont.DemiBold, spacing=1.4))
            row.setStyleSheet(f"color: {C['petrol']};")
            row.setTextInteractionFlags(Qt.TextSelectableByMouse)
            block.addWidget(row)
        layout.addLayout(block)

        own = QLabel("La vôtre : " + " ".join(own_fingerprint.split()[:4]) + " …")
        own.setFont(mono_font(8))
        own.setStyleSheet(f"color: {C['slate']};")
        layout.addWidget(own)

        self.confirm_box = QCheckBox(
            "J'ai comparé cette empreinte avec mon correspondant, hors de PyP2PChat")
        self.confirm_box.setMinimumWidth(540)
        self.confirm_box.setFont(ui_font(9))
        self.confirm_box.toggled.connect(lambda on: self.approve.setEnabled(on))
        layout.addWidget(self.confirm_box)

        buttons = QHBoxLayout()
        self.block_button = QPushButton("Bloquer ce pair")
        self.block_button.setProperty("kind", "danger")
        self.block_button.clicked.connect(lambda: self.done(2))
        buttons.addWidget(self.block_button)
        buttons.addStretch(1)
        later = QPushButton("Plus tard")
        later.clicked.connect(self.reject)
        buttons.addWidget(later)
        self.approve = QPushButton("Les empreintes concordent")
        self.approve.setProperty("kind", "primary")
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
        self.confirm.setProperty("kind", "primary")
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
            "jamais par PyP2PChat : il perdrait tout intérêt."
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
        self.confirm.setProperty("kind", "primary")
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
