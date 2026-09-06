"""
ui/qt/seal.py — Sceau d'identité.

Le point faible de PyP2PChat n'est pas cryptographique : c'est humain. Rien ne
protège d'une interception au premier contact si personne ne compare les
empreintes hors bande, et personne ne le fait parce qu'épeler trente-deux
caractères hexadécimaux au téléphone est fastidieux.

Le sceau est un motif géométrique dérivé de façon déterministe de la clé
publique. Deux correspondants comparent un dessin — « le tien a une diagonale
pleine en haut à gauche ? » — au lieu d'épeler du texte. Le motif est symétrique
par miroir vertical, ce qui le rend mémorisable et rend une différence
immédiatement visible.

Le sceau ne remplace pas l'empreinte : il la rend praticable. Les deux sont
toujours affichés ensemble, et c'est l'empreinte qui fait foi.
"""

from __future__ import annotations

from PyQt5.QtCore import QPointF, QRectF, Qt
from PyQt5.QtGui import QBrush, QColor, QPainter, QPainterPath, QPen, QPixmap
from PyQt5.QtWidgets import QWidget

from .theme import C, trust_color

# Le calcul du motif vit dans core.crypto.seal : la carte d'identité est
# produite sans Qt et doit obtenir exactement le même motif.
from ...core.crypto.seal import GRID, seal_matrix  # noqa: E402

def paint_seal(painter: QPainter, rect: QRectF, peer_id: str,
               state: str = "découvert", show_ring: bool = True) -> None:
    """Dessine le sceau dans le rectangle donné."""
    painter.save()
    painter.setRenderHint(QPainter.Antialiasing, True)

    side = min(rect.width(), rect.height())
    origin = QPointF(rect.x() + (rect.width() - side) / 2,
                     rect.y() + (rect.height() - side) / 2)
    ring = max(1.0, side * 0.06) if show_ring else 0.0
    inner = side - ring * 2
    cell = inner / GRID

    # Fond
    background = QPainterPath()
    background.addRoundedRect(QRectF(origin.x(), origin.y(), side, side),
                              side * 0.16, side * 0.16)
    painter.fillPath(background, QColor(C["surface"]))

    # Anneau de confiance : la couleur du cadre encode l'état du pair
    if show_ring:
        pen = QPen(QColor(trust_color(state)))
        pen.setWidthF(ring)
        painter.setPen(pen)
        painter.setBrush(Qt.NoBrush)
        painter.drawPath(background)

    # Motif
    painter.setPen(Qt.NoPen)
    base = QColor(C["petrol"])
    matrix = seal_matrix(peer_id)
    for row in range(GRID):
        for col in range(GRID):
            value = matrix[row][col]
            if value == 0:
                continue
            cx = origin.x() + ring + col * cell + cell / 2
            cy = origin.y() + ring + row * cell + cell / 2
            fill = QColor(base)
            if value == 1:
                fill.setAlpha(70)
                size = cell * 0.44
            elif value == 2:
                fill.setAlpha(160)
                size = cell * 0.70
            else:
                fill.setAlpha(255)
                size = cell * 0.94
            painter.setBrush(QBrush(fill))
            # Losange : la trame évoque un tissage plutôt qu'une grille de pixels
            diamond = QPainterPath()
            diamond.moveTo(cx, cy - size / 2)
            diamond.lineTo(cx + size / 2, cy)
            diamond.lineTo(cx, cy + size / 2)
            diamond.lineTo(cx - size / 2, cy)
            diamond.closeSubpath()
            painter.drawPath(diamond)

    painter.restore()


def seal_pixmap(peer_id: str, size: int, state: str = "découvert",
                ratio: float = 1.0) -> QPixmap:
    """Sceau rendu dans une image, pour les usages hors QWidget."""
    pixmap = QPixmap(int(size * ratio), int(size * ratio))
    pixmap.setDevicePixelRatio(ratio)
    pixmap.fill(Qt.transparent)
    painter = QPainter(pixmap)
    paint_seal(painter, QRectF(0, 0, size, size), peer_id, state)
    painter.end()
    return pixmap


class SealWidget(QWidget):
    """Sceau autonome, redessiné lorsque le pair ou son état change."""

    def __init__(self, peer_id: str = "", size: int = 34,
                 state: str = "découvert", parent=None) -> None:
        super().__init__(parent)
        self._peer_id = peer_id
        self._state = state
        self.setFixedSize(size, size)
        self.setAttribute(Qt.WA_TranslucentBackground, True)

    def set_peer(self, peer_id: str, state: str | None = None) -> None:
        self._peer_id = peer_id
        if state is not None:
            self._state = state
        self.update()

    def set_state(self, state: str) -> None:
        self._state = state
        self.update()

    def paintEvent(self, event) -> None:  # noqa: N802 - API Qt
        painter = QPainter(self)
        paint_seal(painter, QRectF(0, 0, self.width(), self.height()),
                   self._peer_id, self._state)
        painter.end()


def fingerprint_lines(fingerprint: str, per_line: int = 4) -> list[str]:
    """Découpe une empreinte en lignes courtes, plus faciles à lire à voix haute."""
    groups = fingerprint.split()
    return [" ".join(groups[i:i + per_line]) for i in range(0, len(groups), per_line)]
