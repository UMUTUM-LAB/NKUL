"""
nkul/ui/qt/splash.py — Écran de démarrage.

Entre la saisie de la phrase secrète et l'ouverture de la fenêtre, le nœud
dérive une clé par Argon2id, déchiffre la base, ouvre le transport, amorce
l'annuaire et sonde les correspondants. Quelques secondes pendant lesquelles
rien ne s'affichait : l'utilisateur pouvait croire à un blocage, et relancer.

L'écran annonce donc chaque étape à mesure qu'elle s'accomplit. Ce n'est pas un
ornement : voir « dérivation de la clé » puis « ouverture de la base » indique
que le travail progresse, et, en cas d'incident, dit à quel endroit il s'est
produit.
"""

from __future__ import annotations

from PyQt5.QtCore import QRectF, Qt
from PyQt5.QtGui import QColor, QFont, QPainter, QPixmap
from PyQt5.QtWidgets import QApplication, QSplashScreen

from .logo import paint_logo
from .theme import C, MONO_STACK, UI_STACK

LARGEUR, HAUTEUR = 460, 300


class SplashScreen(QSplashScreen):
    """Écran de démarrage, tracé plutôt qu'importé d'une image."""

    def __init__(self) -> None:
        super().__init__(self._fond(), Qt.WindowStaysOnTopHint)
        self.setAttribute(Qt.WA_TranslucentBackground, False)
        self._etape = ""
        self._progression = 0

    @staticmethod
    def _fond() -> QPixmap:
        image = QPixmap(LARGEUR, HAUTEUR)
        image.fill(QColor(C["panel"]))
        peintre = QPainter(image)
        peintre.setRenderHint(QPainter.Antialiasing, True)

        peintre.fillRect(0, 0, LARGEUR, 96, QColor(C["petrol"]))
        # paint_logo trace à l'origine : on déplace le repère plutôt que de
        # lui passer un rectangle, afin de garder sa signature simple.
        peintre.save()
        peintre.translate(LARGEUR / 2 - 38, 20)
        paint_logo(peintre, 76)
        peintre.restore()

        titre = QFont()
        titre.setFamilies(UI_STACK)
        titre.setPointSize(22)
        titre.setBold(True)
        titre.setLetterSpacing(QFont.AbsoluteSpacing, 3.0)
        peintre.setFont(titre)
        peintre.setPen(QColor(C["accentText"]))
        peintre.drawText(QRectF(0, 118, LARGEUR, 40), Qt.AlignCenter, "NKUL")

        sous = QFont()
        sous.setFamilies(UI_STACK)
        sous.setPointSize(11)
        peintre.setFont(sous)
        peintre.setPen(QColor(C["slate"]))
        peintre.drawText(QRectF(0, 156, LARGEUR, 24), Qt.AlignCenter,
                         "Le tambour qui parle")

        peintre.setPen(QColor(C["line"]))
        peintre.drawLine(40, 196, LARGEUR - 40, 196)
        peintre.end()
        return image

    def etape(self, texte: str, progression: int | None = None) -> None:
        """
        Annonce l'étape en cours et rafraîchit immédiatement l'affichage.

        On emploie `repaint()` — un tracé synchrone immédiat — et **jamais**
        `processEvents()`. Cette méthode est appelée depuis la coroutine de
        démarrage, elle-même exécutée par `run_until_complete` : y relancer la
        boucle Qt ferait avancer les tâches réseau déjà lancées, ce qui provoque
        sous Windows « Cannot enter into task … while another task is being
        executed ». `repaint()` peint sans toucher à la boucle d'événements.
        """
        self._etape = texte
        if progression is not None:
            self._progression = max(0, min(100, progression))
        self.repaint()

    def drawContents(self, peintre: QPainter) -> None:  # noqa: N802 - API Qt
        peintre.setRenderHint(QPainter.Antialiasing, True)

        police = QFont()
        police.setFamilies(MONO_STACK)
        police.setPointSize(9)
        peintre.setFont(police)
        peintre.setPen(QColor(C["slate"]))
        peintre.drawText(QRectF(40, 212, LARGEUR - 80, 22),
                         Qt.AlignLeft | Qt.AlignVCenter, self._etape)

        # Barre de progression : un rectangle plutôt qu'un widget, l'écran de
        # démarrage n'ayant pas de disposition.
        piste = QRectF(40, 244, LARGEUR - 80, 5)
        peintre.setPen(Qt.NoPen)
        peintre.setBrush(QColor(C["line"]))
        peintre.drawRoundedRect(piste, 2.5, 2.5)
        if self._progression:
            remplie = QRectF(piste.x(), piste.y(),
                             piste.width() * self._progression / 100, piste.height())
            peintre.setBrush(QColor(C["petrol"]))
            peintre.drawRoundedRect(remplie, 2.5, 2.5)

        police.setPointSize(7)
        peintre.setFont(police)
        peintre.setPen(QColor(C["mute"]))
        peintre.drawText(QRectF(40, 262, LARGEUR - 80, 18),
                         Qt.AlignRight | Qt.AlignVCenter, f"{self._progression} %")


# Étapes du démarrage, avec leur part respective. Les proportions reflètent la
# durée observée : la dérivation Argon2id domine très largement.
ETAPES = [
    ("Dérivation de la clé — Argon2id", 35),
    ("Ouverture de la base chiffrée", 50),
    ("Chargement de l'identité", 58),
    ("Restauration des correspondants et groupes", 66),
    ("Ouverture du transport", 74),
    ("Amorçage de l'annuaire distribué", 84),
    ("Relevé des messages différés", 92),
    ("Sondage des correspondants", 97),
]
