"""
nkul/ui/qt/logo.py — Emblème de l'application.

Le nkul est un tronc évidé, posé à l'horizontale, percé d'une fente longitudinale
qui court presque d'un bout à l'autre. Frappé de part et d'autre de cette fente,
il rend deux tons distincts — c'est cette dualité qui permettait d'encoder la
parole et de la transmettre de village en village.

L'emblème reprend cette silhouette : le fût, la fente, les deux lèvres de tons
différents, et les ondes de propagation. Il est tracé plutôt qu'importé, afin
d'être produit à n'importe quelle définition sans fichier externe.
"""

from __future__ import annotations

import math
from pathlib import Path

from PyQt5.QtCore import QPointF, QRectF, Qt
from PyQt5.QtGui import (
    QBrush, QColor, QIcon, QLinearGradient, QPainter, QPainterPath, QPen, QPixmap,
)

# Palette de l'emblème. Le fût clair sur fond pétrol donne une silhouette qui
# reste lisible à seize pixels, taille à laquelle tout détail disparaît.
FOND = "#14535E"
FOND_HAUT = "#1C6A78"
BOIS_CLAIR = "#E8D5B7"
BOIS = "#C9A87C"
BOIS_SOMBRE = "#9A7B52"
FENTE = "#3A2A18"
ONDE = "#7FC4CE"


def paint_logo(painter: QPainter, side: float, background: bool = True) -> None:
    """
    Trace l'emblème dans un carré de côté donné, à l'origine (0, 0).

    Le dessin est simplifié à l'extrême : un fût, une fente, deux ondes. Un
    tracé plus fidèle au tambour réel — baguettes croisées, extrémités
    cylindriques — devenait illisible en dessous de trente-deux pixels, taille
    à laquelle une icône d'application est pourtant le plus souvent vue.
    """
    painter.setRenderHint(QPainter.Antialiasing, True)
    u = side / 100.0  # unité relative : le tracé est indépendant de la taille

    if background:
        degrade = QLinearGradient(QPointF(0, 0), QPointF(0, side))
        degrade.setColorAt(0.0, QColor(FOND_HAUT))
        degrade.setColorAt(1.0, QColor(FOND))
        fond = QPainterPath()
        fond.addRoundedRect(QRectF(0, 0, side, side), 22 * u, 22 * u)
        painter.fillPath(fond, QBrush(degrade))

    # --- Ondes de propagation, de part et d'autre du fût
    painter.setBrush(Qt.NoBrush)
    for index, rayon in enumerate((34, 43)):
        couleur = QColor(ONDE)
        couleur.setAlpha(190 - index * 70)
        stylo = QPen(couleur)
        stylo.setWidthF(3.4 * u)
        stylo.setCapStyle(Qt.RoundCap)
        painter.setPen(stylo)
        boite = QRectF((50 - rayon) * u, (50 - rayon) * u, 2 * rayon * u, 2 * rayon * u)
        painter.drawArc(boite, -32 * 16, 64 * 16)    # à droite
        painter.drawArc(boite, 148 * 16, 64 * 16)    # à gauche

    # --- Fût du tambour : un tronc évidé posé à l'horizontale
    corps = QRectF(22 * u, 33 * u, 56 * u, 34 * u)
    degrade = QLinearGradient(corps.topLeft(), corps.bottomLeft())
    degrade.setColorAt(0.0, QColor(BOIS_CLAIR))
    degrade.setColorAt(0.6, QColor(BOIS))
    degrade.setColorAt(1.0, QColor(BOIS_SOMBRE))
    chemin = QPainterPath()
    chemin.addRoundedRect(corps, 15 * u, 15 * u)
    painter.setPen(Qt.NoPen)
    painter.fillPath(chemin, QBrush(degrade))

    # --- Fente longitudinale : le trait qui fait l'instrument
    painter.setBrush(QColor(FENTE))
    painter.drawRoundedRect(QRectF(31 * u, 46 * u, 38 * u, 8 * u), 4 * u, 4 * u)

    # --- Les deux lèvres, chacune rendant un ton distinct
    painter.setBrush(QColor(BOIS_CLAIR))
    painter.drawRoundedRect(QRectF(31 * u, 41 * u, 38 * u, 4 * u), 2 * u, 2 * u)
    painter.setBrush(QColor(BOIS_SOMBRE))
    painter.drawRoundedRect(QRectF(31 * u, 55 * u, 38 * u, 4 * u), 2 * u, 2 * u)


def logo_pixmap(size: int = 256, background: bool = True,
                ratio: float = 1.0) -> QPixmap:
    """Emblème rendu dans une image."""
    pixmap = QPixmap(int(size * ratio), int(size * ratio))
    pixmap.setDevicePixelRatio(ratio)
    pixmap.fill(Qt.transparent)
    painter = QPainter(pixmap)
    paint_logo(painter, size, background)
    painter.end()
    return pixmap


def logo_icon() -> QIcon:
    """Icône multi-définitions, pour la fenêtre et la barre des tâches."""
    icone = QIcon()
    for taille in (16, 24, 32, 48, 64, 128, 256):
        icone.addPixmap(logo_pixmap(taille))
    return icone


def export_logo(directory: Path, sizes: tuple[int, ...] = (32, 64, 128, 256, 512)) -> list[Path]:
    """Écrit l'emblème en plusieurs définitions, pour la documentation."""
    directory = Path(directory)
    directory.mkdir(parents=True, exist_ok=True)
    produits = []
    for taille in sizes:
        chemin = directory / f"nkul-{taille}.png"
        logo_pixmap(taille).save(str(chemin), "PNG")
        produits.append(chemin)
    transparent = directory / "nkul-transparent.png"
    logo_pixmap(512, background=False).save(str(transparent), "PNG")
    produits.append(transparent)
    return produits
