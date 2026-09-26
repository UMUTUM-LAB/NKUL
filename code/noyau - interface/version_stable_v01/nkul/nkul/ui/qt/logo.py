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


def logo_svg() -> str:
    """
    Emblème en vectoriel.

    Le tracé reprend exactement la géométrie de `paint_logo`, exprimée dans le
    même repère de cent unités. Une version vectorielle ne se pixellise à aucune
    échelle : c'est ce qu'il faut pour un site, une impression ou une icône de
    très grande définition.
    """
    import math

    def arc(rayon: float, debut: float, fin: float) -> str:
        """Arc de cercle centré, exprimé dans le repère écran (y vers le bas)."""
        x1 = 50 + rayon * math.cos(math.radians(debut))
        y1 = 50 - rayon * math.sin(math.radians(debut))
        x2 = 50 + rayon * math.cos(math.radians(fin))
        y2 = 50 - rayon * math.sin(math.radians(fin))
        # Balayage 0 : dans le repère écran, l'axe vertical étant inversé,
        # l'arc court passant par l'extérieur se parcourt en sens direct.
        # Le sens inverse produisait un arc visiblement différent du tracé Qt.
        return (f'M {x1:.2f} {y1:.2f} '
                f'A {rayon} {rayon} 0 0 0 {x2:.2f} {y2:.2f}')

    ondes = []
    for index, rayon in enumerate((34, 43)):
        opacite = (190 - index * 70) / 255
        for debut, fin in ((-32, 32), (148, 212)):
            ondes.append(
                f'  <path d="{arc(rayon, debut, fin)}" fill="none" '
                f'stroke="{ONDE}" stroke-width="3.4" stroke-linecap="round" '
                f'opacity="{opacite:.2f}"/>')

    return f"""<?xml version="1.0" encoding="UTF-8"?>
<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 100 100" width="512" height="512">
  <title>NKUL — le tambour qui parle</title>
  <desc>Tambour à fente des Beti et des Ekang, au Cameroun.</desc>
  <defs>
    <linearGradient id="fond" x1="0" y1="0" x2="0" y2="1">
      <stop offset="0" stop-color="{FOND_HAUT}"/>
      <stop offset="1" stop-color="{FOND}"/>
    </linearGradient>
    <linearGradient id="bois" x1="0" y1="0" x2="0" y2="1">
      <stop offset="0" stop-color="{BOIS_CLAIR}"/>
      <stop offset="0.6" stop-color="{BOIS}"/>
      <stop offset="1" stop-color="{BOIS_SOMBRE}"/>
    </linearGradient>
  </defs>

  <rect x="0" y="0" width="100" height="100" rx="22" ry="22" fill="url(#fond)"/>

{chr(10).join(ondes)}

  <rect x="22" y="33" width="56" height="34" rx="15" ry="15" fill="url(#bois)"/>
  <rect x="31" y="46" width="38" height="8" rx="4" ry="4" fill="{FENTE}"/>
  <rect x="31" y="41" width="38" height="4" rx="2" ry="2" fill="{BOIS_CLAIR}"/>
  <rect x="31" y="55" width="38" height="4" rx="2" ry="2" fill="{BOIS_SOMBRE}"/>
</svg>
"""


def export_logo(directory: Path,
                sizes: tuple[int, ...] = (16, 24, 32, 48, 64, 128, 256, 512)) -> list[Path]:
    """
    Écrit l'emblème dans tous les formats utiles à un empaquetage.

    Le fichier `.ico` est indispensable sous Windows : c'est lui que réclament
    les outils d'empaquetage et que le système affiche sur un raccourci. Il
    contient plusieurs définitions dans un seul fichier, le système choisissant
    celle qui convient à chaque emplacement.
    """
    from PIL import Image

    directory = Path(directory)
    directory.mkdir(parents=True, exist_ok=True)
    produits: list[Path] = []

    for taille in sizes:
        chemin = directory / f"nkul-{taille}.png"
        logo_pixmap(taille).save(str(chemin), "PNG")
        produits.append(chemin)

    transparent = directory / "nkul-transparent.png"
    logo_pixmap(512, background=False).save(str(transparent), "PNG")
    produits.append(transparent)

    svg = directory / "nkul.svg"
    svg.write_text(logo_svg(), encoding="utf-8")
    produits.append(svg)

    # Icône Windows : plusieurs définitions dans un fichier unique.
    source = Image.open(directory / "nkul-512.png").convert("RGBA")
    ico = directory / "nkul.ico"
    source.save(ico, format="ICO",
                sizes=[(t, t) for t in (16, 24, 32, 48, 64, 128, 256)])
    produits.append(ico)

    # Icône macOS. L'écriture n'est pas possible partout ; son absence n'est
    # pas une erreur, seulement une plateforme non couverte.
    try:
        icns = directory / "nkul.icns"
        source.resize((1024, 1024), Image.LANCZOS).save(icns, format="ICNS")
        produits.append(icns)
    except Exception:
        pass

    return produits


def main() -> None:  # pragma: no cover - utilitaire en ligne de commande
    """Régénère les fichiers d'emblème : python -m nkul.ui.qt.logo [dossier]"""
    import sys

    from PyQt5.QtWidgets import QApplication

    application = QApplication.instance() or QApplication(sys.argv)
    destination = Path(sys.argv[1] if len(sys.argv) > 1 else "docs/logo")
    for chemin in export_logo(destination):
        print(f"  {chemin}")
    del application


if __name__ == "__main__":  # pragma: no cover
    main()
