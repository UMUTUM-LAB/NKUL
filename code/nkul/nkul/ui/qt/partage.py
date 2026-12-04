"""
nkul/ui/qt/partage.py — Dialogues du partage par lien.
"""

from __future__ import annotations

from PyQt5.QtCore import Qt  # noqa: F401
from PyQt5.QtGui import QFont, QTextOption
from PyQt5.QtWidgets import (
    QApplication, QCheckBox, QDialog, QDialogButtonBox, QHBoxLayout, QLabel,
    QLineEdit, QPlainTextEdit, QPushButton, QVBoxLayout,
)

from .theme import C, mono_font, ui_font


class LienPartageDialog(QDialog):
    """Montre le lien d'un fichier partagé, prêt à copier ou à envoyer."""

    def __init__(self, nom: str, taille: str, lien: str, peut_envoyer: bool,
                 parent=None) -> None:
        super().__init__(parent)
        self.setWindowTitle("Fichier partagé")
        # Largeur conseillée, non imposée : la fenêtre se laisse rétrécir et
        # le texte suit.
        self.setMinimumWidth(320)
        self.resize(560, 330)
        self.envoyer_demande = False
        disposition = QVBoxLayout(self)

        from .widgets import coupable
        titre = QLabel(coupable(f"« {nom} » ({taille}) est partagé."))
        titre.setWordWrap(True)
        titre.setFont(ui_font(11, QFont.DemiBold))
        disposition.addWidget(titre)
        explication = QLabel(
            "Quiconque possède ce lien peut télécharger le fichier, depuis votre "
            "nœud et depuis tous ceux qui l'ont déjà et ont accepté d'en être "
            "source. Le contenu reste chiffré pour qui n'a pas le lien.\n\n"
            "Votre nœud en reste la source tant qu'il tourne.")
        explication.setWordWrap(True)
        explication.setStyleSheet(f"color: {C['slate']};")
        disposition.addWidget(explication)

        self.champ = QPlainTextEdit(lien)
        self.champ.setReadOnly(True)
        self.champ.setFont(mono_font(9))
        # Le lien n'a pas d'espace : on le coupe n'importe où.
        self.champ.setWordWrapMode(QTextOption.WrapAnywhere)
        self.champ.setMinimumHeight(70)
        disposition.addWidget(self.champ)

        boutons = QHBoxLayout()
        copier = QPushButton("Copier le lien")
        copier.clicked.connect(lambda: (QApplication.clipboard().setText(lien),
                                        copier.setText("Copié ✓")))
        boutons.addWidget(copier)
        if peut_envoyer:
            envoyer = QPushButton("Envoyer")
            envoyer.setToolTip("Envoyer le lien dans la conversation ouverte")
            envoyer.clicked.connect(self._envoyer)
            boutons.addWidget(envoyer)
        boutons.addStretch(1)
        fermer = QPushButton("Fermer")
        fermer.clicked.connect(self.accept)
        boutons.addWidget(fermer)
        disposition.addLayout(boutons)

    def _envoyer(self) -> None:
        self.envoyer_demande = True
        self.accept()


class OuvrirLienDialog(QDialog):
    """Saisie d'un lien de partage, et choix de devenir source ou non."""

    def __init__(self, lien: str = "", parent=None) -> None:
        super().__init__(parent)
        self.setWindowTitle("Télécharger un fichier partagé")
        self.setMinimumWidth(320)
        self.resize(560, 260)
        disposition = QVBoxLayout(self)

        disposition.addWidget(QLabel("Lien de partage :"))
        self.champ = QLineEdit(lien)
        self.champ.setFont(mono_font(9))
        self.champ.setPlaceholderText("nkul:partage?h=…")
        disposition.addWidget(self.champ)

        self.source = QCheckBox("Rester source une fois le fichier reçu")
        self.source.setChecked(False)
        disposition.addWidget(self.source)
        avertissement = QLabel(
            "Être source aide les autres à télécharger plus vite, mais signale au "
            "réseau que vous détenez ce fichier (sans en révéler le contenu). "
            "C'est pourquoi ce n'est pas activé d'office.")
        avertissement.setWordWrap(True)
        avertissement.setStyleSheet(f"color: {C['slate']};")
        disposition.addWidget(avertissement)

        self.erreur = QLabel("")
        self.erreur.setStyleSheet(f"color: {C['danger']};")
        self.erreur.setWordWrap(True)
        disposition.addWidget(self.erreur)

        boutons = QDialogButtonBox(QDialogButtonBox.Ok | QDialogButtonBox.Cancel)
        boutons.button(QDialogButtonBox.Ok).setText("Télécharger")
        boutons.button(QDialogButtonBox.Cancel).setText("Annuler")
        boutons.accepted.connect(self._valider)
        boutons.rejected.connect(self.reject)
        disposition.addWidget(boutons)

    def _valider(self) -> None:
        from ...core.transfer.essaim import Lien, PartageError

        try:
            Lien.lire(self.champ.text())
        except PartageError as erreur:
            self.erreur.setText(str(erreur))
            return
        self.accept()

    @property
    def lien(self) -> str:
        return self.champ.text().strip()

    @property
    def devenir_source(self) -> bool:
        return self.source.isChecked()
