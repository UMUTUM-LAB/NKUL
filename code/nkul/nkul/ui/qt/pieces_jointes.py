"""
nkul/ui/qt/pieces_jointes.py — Joindre plusieurs fichiers à la fois (17.16).

Rapport du 27/11 : « On envoie un fichier à la fois, ce n'est pas efficace !
Si possible faire comme WhatsApp : en cliquant sur joindre, une petite fenêtre
s'affiche pour spécifier le type de fichier (doc, vidéo, audio, autre). »

  * MenuPiecesJointes — la petite fenêtre, ouverte au-dessus du trombone :
    une tuile par type ; le sélecteur de fichiers s'ouvre déjà filtré.
  * choisir_fichiers — sélection MULTIPLE (Ctrl/Maj+clic).
  * DialoguePiecesJointes — le récapitulatif avant envoi : on voit ce qui
    part, on retire un fichier pris par erreur, on en ajoute d'autres.
"""

from __future__ import annotations

from pathlib import Path

from PyQt5.QtCore import QPoint, QSize, Qt, pyqtSignal
from PyQt5.QtGui import QFont
from PyQt5.QtWidgets import (
    QDialog, QFrame, QGridLayout, QHBoxLayout, QLabel, QListWidget, QListWidgetItem,
    QPushButton, QVBoxLayout, QWidget,
)

from . import icones
from .theme import C, style_button, ui_font

# (clé, libellé, icône, filtre du sélecteur — None : pas de fichier à choisir)
TYPES = (
    ("document", "Document", "document",
     "Documents (*.pdf *.doc *.docx *.odt *.rtf *.txt *.md *.xls *.xlsx *.ods *.csv "
     "*.ppt *.pptx *.odp *.epub)"),
    ("image", "Photos et vidéos", "image",
     "Photos et vidéos (*.png *.jpg *.jpeg *.gif *.webp *.bmp *.heic *.tif *.tiff "
     "*.mp4 *.mkv *.mov *.avi *.webm *.3gp *.m4v)"),
    ("audio", "Audio", "audio",
     "Audio (*.mp3 *.wav *.ogg *.opus *.m4a *.aac *.flac *.wma *.amr)"),
    ("fichier", "Autre fichier", "fichier", "Tous les fichiers (*)"),
    ("vocal", "Message vocal", "micro", None),
    ("video_message", "Message vidéo", "camera", None),
)
FILTRES = {cle: filtre for cle, _l, _i, filtre in TYPES}


def choisir_fichiers(parent, genre: str) -> list[str]:
    """Sélecteur de fichiers filtré sur le type, plusieurs fichiers à la fois."""
    from PyQt5.QtWidgets import QFileDialog
    filtre = FILTRES.get(genre) or FILTRES["fichier"]
    if genre != "fichier":
        filtre += ";;Tous les fichiers (*)"
    libelle = next((l for c, l, _i, _f in TYPES if c == genre), "Fichiers")
    chemins, _ = QFileDialog.getOpenFileNames(
        parent, f"Joindre — {libelle.lower()} (plusieurs à la fois : Ctrl ou Maj + clic)", "", filtre)
    return [c for c in chemins if c]


class _Tuile(QPushButton):
    """Une pastille ronde et son libellé dessous."""

    def __init__(self, cle: str, libelle: str, icone: str, parent=None) -> None:
        super().__init__(parent)
        self.cle = cle
        self.setObjectName("TuilePiece")
        self.setCursor(Qt.PointingHandCursor)
        self.setAccessibleName(libelle)
        self.setFixedSize(96, 92)
        self.setStyleSheet(
            f"#TuilePiece {{ background: transparent; border: none; border-radius: 10px; }}"
            f"#TuilePiece:hover {{ background: {C['surfaceAlt']}; }}"
            f"#TuilePiece:focus {{ border: 2px solid {C['accentText']}; }}")
        colonne = QVBoxLayout(self)
        colonne.setContentsMargins(4, 8, 4, 6)
        colonne.setSpacing(6)
        rond = QLabel()
        rond.setFixedSize(48, 48)
        rond.setAlignment(Qt.AlignCenter)
        rond.setStyleSheet(f"background: {C['petrol']}; border-radius: 24px;")
        rond.setPixmap(icones.pixmap(icone, C["white"], 22))
        rond.setAttribute(Qt.WA_TransparentForMouseEvents)
        colonne.addWidget(rond, 0, Qt.AlignHCenter)
        texte = QLabel(libelle)
        texte.setAlignment(Qt.AlignCenter)
        texte.setWordWrap(True)
        texte.setFont(ui_font(8, QFont.DemiBold))
        texte.setStyleSheet(f"color: {C['ink']}; background: transparent;")
        texte.setAttribute(Qt.WA_TransparentForMouseEvents)
        colonne.addWidget(texte)


class MenuPiecesJointes(QFrame):
    """La petite fenêtre du trombone : six tuiles, Échap ou un clic ailleurs la ferme."""

    choisi = pyqtSignal(str)

    def __init__(self, parent=None) -> None:
        super().__init__(parent, Qt.Popup | Qt.FramelessWindowHint)
        self.setObjectName("MenuPieces")
        self.setAttribute(Qt.WA_DeleteOnClose)
        self.setStyleSheet(
            f"#MenuPieces {{ background: {C['surface']}; border: 1px solid {C['line']};"
            " border-radius: 12px; }")
        colonne = QVBoxLayout(self)
        colonne.setContentsMargins(12, 10, 12, 12)
        colonne.setSpacing(6)
        titre = QLabel("Joindre")
        titre.setFont(ui_font(10, QFont.DemiBold))
        titre.setStyleSheet(f"color: {C['ink']}; background: transparent;")
        colonne.addWidget(titre)
        grille = QGridLayout()
        grille.setSpacing(4)
        self.tuiles: list[_Tuile] = []
        for rang, (cle, libelle, icone, _f) in enumerate(TYPES):
            tuile = _Tuile(cle, libelle, icone, self)
            tuile.clicked.connect(lambda _=False, c=cle: self._choisir(c))
            grille.addWidget(tuile, rang // 3, rang % 3)
            self.tuiles.append(tuile)
        colonne.addLayout(grille)
        astuce = QLabel("Plusieurs fichiers à la fois : Ctrl ou Maj + clic dans le sélecteur.")
        astuce.setFont(ui_font(8))
        astuce.setWordWrap(True)
        astuce.setStyleSheet(f"color: {C['slate']}; background: transparent;")
        colonne.addWidget(astuce)

    def _choisir(self, cle: str) -> None:
        self.close()
        self.choisi.emit(cle)

    def ouvrir_au_dessus(self, ancre: QWidget) -> None:
        self.adjustSize()
        coin = ancre.mapToGlobal(QPoint(0, 0))
        self.move(coin.x(), max(0, coin.y() - self.height() - 8))
        self.show()
        if self.tuiles:
            self.tuiles[0].setFocus()


def _icone_de(chemin: Path) -> str:
    """L'icône du type de fichier, d'après son extension (filtres ci-dessus)."""
    extension = f"*{chemin.suffix.lower()}"
    for cle, icone in (("document", "document"), ("image", "image"), ("audio", "audio")):
        if extension in FILTRES[cle].split("(")[1]:
            return icone
    return "fichier"


def _taille(chemin: Path) -> int:
    try:
        return chemin.stat().st_size
    except OSError:
        return -1


class DialoguePiecesJointes(QDialog):
    """Récapitulatif : la liste, la taille totale, retirer / ajouter, envoyer."""

    envoyer = pyqtSignal(list)

    def __init__(self, chemins: list[str], parent=None) -> None:
        super().__init__(parent)
        self.setWindowTitle("Joindre des fichiers")
        self.setMinimumWidth(460)
        self.chemins: list[str] = []
        colonne = QVBoxLayout(self)
        colonne.setContentsMargins(18, 16, 18, 16)
        colonne.setSpacing(10)
        self.titre = QLabel()
        self.titre.setFont(ui_font(11, QFont.DemiBold))
        colonne.addWidget(self.titre)
        self.liste = QListWidget()
        self.liste.setMinimumHeight(150)
        self.liste.setIconSize(QSize(20, 20))
        colonne.addWidget(self.liste, 1)
        self.total = QLabel()
        self.total.setWordWrap(True)
        self.total.setStyleSheet(f"color: {C['slate']};")
        colonne.addWidget(self.total)

        boutons = QHBoxLayout()
        self.retirer = QPushButton("Retirer")
        style_button(self.retirer, "quiet")
        self.retirer.setToolTip("Retirer de l'envoi le fichier sélectionné")
        self.retirer.clicked.connect(self._retirer)
        boutons.addWidget(self.retirer)
        ajouter = QPushButton("Ajouter d'autres…")
        style_button(ajouter, "quiet")
        ajouter.clicked.connect(self._ajouter)
        boutons.addWidget(ajouter)
        boutons.addStretch(1)
        annuler = QPushButton("Annuler")
        annuler.clicked.connect(self.reject)
        boutons.addWidget(annuler)
        self.bouton_envoyer = QPushButton()
        style_button(self.bouton_envoyer, "primary")
        self.bouton_envoyer.setDefault(True)
        self.bouton_envoyer.clicked.connect(self._valider)
        boutons.addWidget(self.bouton_envoyer)
        colonne.addLayout(boutons)
        self.ajouter_chemins(chemins)

    def ajouter_chemins(self, chemins) -> None:
        from ...core.transfer.media import human_size
        for brut in chemins:
            chemin = Path(brut)
            if str(chemin) in self.chemins or not chemin.is_file():
                continue
            self.chemins.append(str(chemin))
            taille = _taille(chemin)
            item = QListWidgetItem(icones.icone(_icone_de(chemin), C["accentText"], 20),
                                   f"{chemin.name}    ·    {human_size(max(0, taille))}")
            item.setData(Qt.UserRole, str(chemin))
            item.setToolTip(str(chemin))
            self.liste.addItem(item)
        self._maj()

    def _maj(self) -> None:
        from ...core.transfer.media import human_size
        n = len(self.chemins)
        total = sum(max(0, _taille(Path(c))) for c in self.chemins)
        self.titre.setText("Aucun fichier" if not n else
                           f"{n} fichier{'s' if n > 1 else ''} à envoyer")
        self.total.setText(f"Taille totale : {human_size(total)} — chacun sera proposé au "
                           "destinataire, qui l'accepte ou le refuse.")
        self.bouton_envoyer.setText("Envoyer" if n <= 1 else f"Envoyer les {n}")
        self.bouton_envoyer.setEnabled(n > 0)
        self.retirer.setEnabled(n > 0)

    def _retirer(self) -> None:
        item = self.liste.currentItem() or (self.liste.item(self.liste.count() - 1)
                                           if self.liste.count() else None)
        if item is None:
            return
        self.chemins.remove(item.data(Qt.UserRole))
        self.liste.takeItem(self.liste.row(item))
        self._maj()

    def _ajouter(self) -> None:
        self.ajouter_chemins(choisir_fichiers(self, "fichier"))

    def _valider(self) -> None:
        chemins = list(self.chemins)
        self.accept()
        self.envoyer.emit(chemins)
