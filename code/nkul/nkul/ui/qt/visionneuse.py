"""
nkul/ui/qt/visionneuse.py — Lecteur intégré : images, PDF, son, vidéo, texte.

Un fichier reçu s'ouvre dans NKUL même, sans passer par une autre application :
rien ne sort du logiciel, et un fichier piégé ne trouve pas de lecteur de
bureau à exploiter avec des macros ou des scripts.

Précautions :
  * le type est redéduit du CONTENU à l'ouverture (pas de l'extension, pas du
    type annoncé par l'expéditeur) ;
  * une image n'est décodée qu'après lecture de ses dimensions — au-delà de
    80 mégapixels elle est refusée (une « bombe » de quelques Ko peut sinon
    réclamer des gigaoctets) ;
  * un PDF est rendu par PDFium (le moteur de Chrome) en image : ni JavaScript,
    ni formulaire actif, ni lien suivi ;
  * un texte est affiché tel quel, sans interprétation, 2 Mo au plus.
"""

from __future__ import annotations

from pathlib import Path

from PyQt5.QtCore import QSize, Qt
from PyQt5.QtGui import QFont, QImage, QImageReader, QKeySequence, QMovie, QPixmap, QTransform
from PyQt5.QtWidgets import (
    QDialog, QHBoxLayout, QLabel, QPlainTextEdit, QPushButton, QScrollArea,
    QShortcut, QSpinBox, QVBoxLayout, QWidget,
)

from .theme import C, mono_font, style_button, ui_font

MEGAPIXELS_MAX = 80
TEXTE_MAX = 2 * 1024 * 1024
TYPES_TEXTE = ("text/", "application/json", "application/xml", "application/x-yaml",
               "application/csv")


def genre(chemin: Path) -> str | None:
    """« image », « pdf », « son », « video », « texte » — ou None (non affichable ici)."""
    from ...core.transfer.media import detect_mime, is_executable
    try:
        mime = detect_mime(Path(chemin))
    except Exception:
        return None
    if is_executable(mime):
        return None
    if mime in ("image/jpeg", "image/png", "image/gif", "image/bmp", "image/webp"):
        return "image"
    if mime == "application/pdf":
        return "pdf"
    if mime.startswith("audio/"):
        return "son"
    if mime.startswith("video/"):
        return "video"
    if mime.startswith(TYPES_TEXTE) and _ressemble_a_du_texte(chemin):
        return "texte"
    return None


def _ressemble_a_du_texte(chemin: Path) -> bool:
    try:
        with open(chemin, "rb") as f:
            debut = f.read(8192)
    except OSError:
        return False
    if b"\x00" in debut:
        return False
    try:
        debut.decode("utf-8")
        return True
    except UnicodeDecodeError as e:
        return e.start > len(debut) - 4        # caractère coupé en fin de tampon


def pdfium_disponible() -> bool:
    try:
        import pypdfium2  # noqa: F401
        return True
    except Exception:
        return False


class VisionneuseError(Exception):
    pass


def charger_image(chemin: Path) -> QImage:
    """Décode une image après avoir vérifié ses dimensions."""
    lecteur = QImageReader(str(chemin))
    lecteur.setAutoTransform(True)           # orientation EXIF des photos de téléphone
    taille = lecteur.size()
    if not taille.isValid():
        raise VisionneuseError("Image illisible ou format non reconnu.")
    if taille.width() * taille.height() > MEGAPIXELS_MAX * 1_000_000:
        raise VisionneuseError(f"Image trop grande ({taille.width()}×{taille.height()}) : "
                               "refusée par prudence.")
    image = lecteur.read()
    if image.isNull():
        raise VisionneuseError(f"Image illisible : {lecteur.errorString()}")
    return image


class DocumentPdf:
    """Un PDF ouvert par PDFium ; les pages sont rendues à la demande."""

    def __init__(self, chemin: Path) -> None:
        try:
            import pypdfium2
        except Exception as erreur:
            raise VisionneuseError("Lecture des PDF indisponible : pip install pypdfium2") from erreur
        try:
            self._doc = pypdfium2.PdfDocument(str(chemin))
        except Exception as erreur:
            texte = str(erreur)
            if "password" in texte.lower():
                raise VisionneuseError("Ce PDF est protégé par un mot de passe.") from erreur
            raise VisionneuseError(f"PDF illisible : {texte}") from erreur
        self.pages = len(self._doc)

    def rendre(self, index: int, echelle: float) -> QImage:
        page = self._doc[index]
        bitmap = page.render(scale=max(0.2, min(echelle, 6.0)), rev_byteorder=True)
        tableau = bitmap.to_numpy()
        hauteur, largeur = tableau.shape[:2]
        canaux = tableau.shape[2] if tableau.ndim == 3 else 1
        formats = {3: QImage.Format_RGB888, 4: QImage.Format_RGBA8888, 1: QImage.Format_Grayscale8}
        image = QImage(tableau.data, largeur, hauteur, tableau.strides[0], formats[canaux])
        return image.copy()                  # le tableau numpy ne survit pas à la fonction

    def taille_page(self, index: int) -> tuple[float, float]:
        return tuple(self._doc[index].get_size())

    def fermer(self) -> None:
        try:
            self._doc.close()
        except Exception:
            pass


class Visionneuse(QDialog):
    """Fenêtre d'aperçu d'un fichier ; zoom, rotation, pages, raccourcis clavier."""

    def __init__(self, chemin: Path, titre: str = "", parent=None) -> None:
        super().__init__(parent)
        self.chemin = Path(chemin)
        self.genre = genre(self.chemin)
        self.setWindowTitle(titre or self.chemin.name)
        self.setMinimumSize(380, 300)
        self.resize(900, 700)
        self.zoom = 1.0
        self.ajuste = True
        self.rotation = 0
        self.page = 0
        self.pdf: DocumentPdf | None = None
        self.image: QImage | None = None
        self.film: QMovie | None = None
        self.lecteur = None

        mise = QVBoxLayout(self)
        mise.setContentsMargins(0, 0, 0, 0)
        mise.setSpacing(0)
        self.barre = QWidget()
        self.barre.setObjectName("BarreVisionneuse")
        self.barre.setStyleSheet(f"#BarreVisionneuse {{ background: {C['surfaceAlt']};"
                                 f" border-bottom: 1px solid {C['line']}; }}")
        outils = QHBoxLayout(self.barre)
        outils.setContentsMargins(10, 6, 10, 6)
        nom = QLabel(self.chemin.name)
        nom.setFont(ui_font(10, QFont.DemiBold))
        outils.addWidget(nom, 1)
        self.boutons: dict[str, QPushButton] = {}

        def bouton(cle, texte, aide, action):
            b = QPushButton(texte)
            b.setToolTip(aide)
            b.setAccessibleName(aide)
            b.clicked.connect(action)
            outils.addWidget(b)
            self.boutons[cle] = b
            return b

        if self.genre == "pdf":
            bouton("precedente", "◀", "Page précédente (Page préc.)", lambda: self.aller_page(self.page - 1))
            self.numero = QSpinBox()
            self.numero.setMinimum(1)
            self.numero.setAccessibleName("Numéro de page")
            self.numero.valueChanged.connect(lambda n: self.aller_page(n - 1))
            outils.addWidget(self.numero)
            self.total = QLabel("/ 1")
            outils.addWidget(self.total)
            bouton("suivante", "▶", "Page suivante (Page suiv.)", lambda: self.aller_page(self.page + 1))
        if self.genre in ("image", "pdf"):
            bouton("moins", "−", "Réduire (−)", lambda: self.zoomer(1 / 1.25))
            self.taux = QLabel("100 %")
            self.taux.setFont(mono_font(9))
            self.taux.setMinimumWidth(52)
            self.taux.setAlignment(Qt.AlignCenter)
            outils.addWidget(self.taux)
            bouton("plus", "+", "Agrandir (+)", lambda: self.zoomer(1.25))
            bouton("ajuster", "Ajuster", "Ajuster à la fenêtre (0)", self.ajuster)
        if self.genre == "image":
            bouton("tourner", "⟳", "Tourner d'un quart de tour (R)", self.tourner)
        dossier = bouton("dossier", "Dossier", "Afficher dans le dossier", self._reveler)
        dossier.setFont(ui_font(9))
        fermer = bouton("fermer", "Fermer", "Fermer (Échap)", self.close)
        style_button(fermer, "primary")
        mise.addWidget(self.barre)

        self.zone = QScrollArea()
        self.zone.setAlignment(Qt.AlignCenter)
        self.zone.setStyleSheet(f"QScrollArea {{ background: {C['panel']}; border: none; }}")
        self.toile = QLabel()
        self.toile.setAlignment(Qt.AlignCenter)
        self.toile.setStyleSheet(f"background: {C['panel']};")
        self.zone.setWidget(self.toile)
        self.zone.setWidgetResizable(False)
        mise.addWidget(self.zone, 1)
        self.message = QLabel("")
        self.message.setWordWrap(True)
        self.message.setAlignment(Qt.AlignCenter)
        self.message.setStyleSheet(f"color: {C['danger']}; padding: 14px;")
        self.message.hide()
        mise.addWidget(self.message)

        for touches, action in (("+", lambda: self.zoomer(1.25)), ("=", lambda: self.zoomer(1.25)),
                                ("-", lambda: self.zoomer(1 / 1.25)), ("0", self.ajuster),
                                ("R", self.tourner), ("PgDown", lambda: self.aller_page(self.page + 1)),
                                ("PgUp", lambda: self.aller_page(self.page - 1)),
                                ("Ctrl++", lambda: self.zoomer(1.25)),
                                ("Ctrl+-", lambda: self.zoomer(1 / 1.25))):
            QShortcut(QKeySequence(touches), self, action)
        self._ouvrir()

    # ---------------------------------------------------------------- ouverture

    def _erreur(self, texte: str) -> None:
        self.zone.hide()
        self.message.setText(texte)
        self.message.show()

    def _ouvrir(self) -> None:
        try:
            if self.genre == "image":
                if self.chemin.read_bytes()[:6] in (b"GIF87a", b"GIF89a"):
                    film = QMovie(str(self.chemin))
                    if film.isValid() and film.frameCount() > 1:
                        charger_image(self.chemin)           # contrôle des dimensions
                        self.film = film
                        self.toile.setMovie(film)
                        film.start()
                        self.toile.adjustSize()
                        return
                self.image = charger_image(self.chemin)
                self._afficher()
            elif self.genre == "pdf":
                self.pdf = DocumentPdf(self.chemin)
                self.numero.setMaximum(max(1, self.pdf.pages))
                self.total.setText(f"/ {self.pdf.pages}")
                self.aller_page(0)
            elif self.genre == "texte":
                self._texte()
            elif self.genre == "son":
                self._son()
            elif self.genre == "video":
                self._video()
            else:
                self._erreur("Ce type de fichier ne s'affiche pas dans NKUL. "
                             "« Dossier » permet de l'ouvrir avec une autre application, "
                             "si vous faites confiance à son expéditeur.")
        except VisionneuseError as erreur:
            self._erreur(str(erreur))
        except Exception as erreur:              # un fichier malformé ne doit rien emporter
            self._erreur(f"Fichier illisible : {erreur}")

    def _texte(self) -> None:
        donnees = self.chemin.read_bytes()[:TEXTE_MAX]
        vue = QPlainTextEdit()
        vue.setReadOnly(True)
        vue.setFont(mono_font(10))
        vue.setPlainText(donnees.decode("utf-8", errors="replace"))
        if self.chemin.stat().st_size > TEXTE_MAX:
            vue.appendPlainText("\n… (affichage limité aux 2 premiers Mo)")
        self._remplacer_zone(vue)

    def _son(self) -> None:
        from .lecteur import LecteurVocal
        from ...core.media.messages_media import duree
        hote = QWidget()
        mise = QVBoxLayout(hote)
        mise.setContentsMargins(40, 40, 40, 40)
        icone = QLabel("🎵")
        icone.setFont(ui_font(40))
        icone.setAlignment(Qt.AlignCenter)
        mise.addWidget(icone)
        self.lecteur = LecteurVocal(self.chemin, duree(self.chemin), frequence=48_000)
        mise.addWidget(self.lecteur)
        mise.addStretch(1)
        self._remplacer_zone(hote)
        self.resize(560, 300)
        self.lecteur.basculer()

    def _video(self) -> None:
        from .lecteur import LecteurVideo
        self.lecteur = LecteurVideo(self.chemin, self.chemin.name, parent=self)
        hote = self.lecteur
        hote.setWindowFlags(Qt.Widget)
        self._remplacer_zone(hote)

    def _remplacer_zone(self, widget) -> None:
        self.layout().replaceWidget(self.zone, widget)
        self.zone.hide()
        self.contenu = widget

    # ---------------------------------------------------------------- affichage

    def _surface(self) -> QSize:
        return self.zone.viewport().size() - QSize(16, 16)

    def _afficher(self) -> None:
        if self.genre == "pdf" and self.pdf is not None:
            largeur, hauteur = self.pdf.taille_page(self.page)
            if self.ajuste:
                s = self._surface()
                self.zoom = max(0.1, min(s.width() / largeur, s.height() / hauteur))
            ratio = self.devicePixelRatioF()
            image = self.pdf.rendre(self.page, self.zoom * ratio)
            pixmap = QPixmap.fromImage(image)
            pixmap.setDevicePixelRatio(ratio)
        elif self.image is not None:
            image = self.image
            if self.rotation:
                image = image.transformed(QTransform().rotate(self.rotation), Qt.SmoothTransformation)
            if self.ajuste:
                s = self._surface()
                self.zoom = min(1.0, s.width() / max(1, image.width()), s.height() / max(1, image.height()))
            cible = QSize(max(1, int(image.width() * self.zoom)), max(1, int(image.height() * self.zoom)))
            pixmap = QPixmap.fromImage(image.scaled(cible, Qt.KeepAspectRatio, Qt.SmoothTransformation))
        else:
            return
        self.toile.setPixmap(pixmap)
        self.toile.adjustSize()
        if hasattr(self, "taux"):
            self.taux.setText(f"{self.zoom * 100:.0f} %")

    def zoomer(self, facteur: float) -> None:
        if self.genre not in ("image", "pdf") or (self.image is None and self.pdf is None):
            return
        self.ajuste = False
        self.zoom = max(0.05, min(self.zoom * facteur, 8.0))
        self._afficher()

    def ajuster(self) -> None:
        self.ajuste = True
        self._afficher()

    def tourner(self) -> None:
        if self.image is not None:
            self.rotation = (self.rotation + 90) % 360
            self._afficher()

    def aller_page(self, index: int) -> None:
        if self.pdf is None:
            return
        index = max(0, min(self.pdf.pages - 1, index))
        self.page = index
        if self.numero.value() != index + 1:
            self.numero.blockSignals(True)
            self.numero.setValue(index + 1)
            self.numero.blockSignals(False)
        self._afficher()
        self.zone.verticalScrollBar().setValue(0)

    def resizeEvent(self, evenement) -> None:     # noqa: N802 - API Qt
        super().resizeEvent(evenement)
        if self.ajuste and (self.image is not None or self.pdf is not None):
            self._afficher()

    def _reveler(self) -> None:
        from PyQt5.QtCore import QUrl
        from PyQt5.QtGui import QDesktopServices
        QDesktopServices.openUrl(QUrl.fromLocalFile(str(self.chemin.parent)))

    def _nettoyer(self) -> None:
        """Son, vidéo, animation, PDF : tout s'arrête — sans danger si répété."""
        if self.film is not None:
            self.film.stop()
        if self.lecteur is not None:
            try:
                self.lecteur.arreter() if hasattr(self.lecteur, "arreter") else self.lecteur.close()
            except Exception:
                pass
        if self.pdf is not None:
            try:
                self.pdf.fermer()
            except Exception:
                pass
            self.pdf = None

    def closeEvent(self, evenement) -> None:      # noqa: N802 - API Qt
        self._nettoyer()
        super().closeEvent(evenement)

    def done(self, resultat: int) -> None:
        # Échap ferme un dialogue SANS closeEvent : la vidéo continuait (17.8).
        self._nettoyer()
        super().done(resultat)
