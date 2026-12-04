"""
nkul/ui/qt/icones.py — Icônes vectorielles de l'interface (17.16).

Dessinées ici (grille de 24, trait de 2, extrémités arrondies) : aucune police
d'icônes ni fichier à embarquer, et la couleur suit le thème — une icône est
rendue à la couleur demandée au moment où on la pose. Rapport du 27/11 :
« au lieu du texte "Joindre", mettre plutôt l'icône du trombone ».
"""

from __future__ import annotations

from PyQt5.QtCore import QByteArray, QRectF, QSize, Qt
from PyQt5.QtGui import QIcon, QPainter, QPixmap

# Chaque icône : le contenu d'un <svg viewBox="0 0 24 24">, « {c} » = couleur.
_TRAIT = 'fill="none" stroke="{c}" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"'

DESSINS: dict[str, str] = {
    "trombone": f'<path {_TRAIT} d="M21 11.5 12.3 20.2a5.5 5.5 0 0 1-7.8-7.8l9-9a3.7 3.7 0 0 1 5.2 5.2l-9 9a1.8 1.8 0 0 1-2.6-2.6l8.3-8.3"/>',
    "envoyer": '<path fill="{c}" d="M3.4 20.4 21.5 12.9a1 1 0 0 0 0-1.8L3.4 3.6a.9.9 0 0 0-1.3 1L4 11l9 1-9 1-1.9 6.4a.9.9 0 0 0 1.3 1z"/>',
    "chercher": f'<circle {_TRAIT} cx="11" cy="11" r="7"/><path {_TRAIT} d="m20 20-3.6-3.6"/>',
    "reseau": f'<circle {_TRAIT} cx="12" cy="12" r="2"/><path {_TRAIT} d="M7.8 16.2a6 6 0 0 1 0-8.4M16.2 7.8a6 6 0 0 1 0 8.4M4.9 19.1a10 10 0 0 1 0-14.2M19.1 4.9a10 10 0 0 1 0 14.2"/>',
    "ajouter": f'<circle {_TRAIT} cx="9" cy="8" r="4"/><path {_TRAIT} d="M2 21v-1a6 6 0 0 1 6-6h2a6 6 0 0 1 6 6v1M19 8v6M16 11h6"/>',
    "carte": f'<rect {_TRAIT} x="3" y="5" width="18" height="14" rx="2"/><circle {_TRAIT} cx="9" cy="11" r="2"/><path {_TRAIT} d="M6 16a3 3 0 0 1 6 0M15 10h3M15 14h3"/>',
    "qr": f'<rect {_TRAIT} x="3" y="3" width="7" height="7" rx="1"/><rect {_TRAIT} x="14" y="3" width="7" height="7" rx="1"/><rect {_TRAIT} x="3" y="14" width="7" height="7" rx="1"/><path {_TRAIT} d="M14 14h3v3h-3zM21 14v.01M17 21h4v-4M14 21v.01"/>',
    "copier": f'<rect {_TRAIT} x="9" y="9" width="12" height="12" rx="2"/><path {_TRAIT} d="M5 15H4a1 1 0 0 1-1-1V4a1 1 0 0 1 1-1h10a1 1 0 0 1 1 1v1"/>',
    "verrou": f'<rect {_TRAIT} x="4" y="11" width="16" height="10" rx="2"/><path {_TRAIT} d="M8 11V7a4 4 0 0 1 8 0v4M12 15v2"/>',
    "telephone": f'<path {_TRAIT} d="M22 16.9v3a2 2 0 0 1-2.2 2 19.8 19.8 0 0 1-8.6-3.1 19.5 19.5 0 0 1-6-6A19.8 19.8 0 0 1 2.1 4.2 2 2 0 0 1 4.1 2h3a2 2 0 0 1 2 1.7c.1 1 .4 1.9.7 2.8a2 2 0 0 1-.5 2.1L8 9.9a16 16 0 0 0 6 6l1.3-1.3a2 2 0 0 1 2.1-.4c.9.3 1.8.6 2.8.7A2 2 0 0 1 22 16.9z"/>',
    "camera": f'<rect {_TRAIT} x="2" y="6" width="14" height="12" rx="2"/><path {_TRAIT} d="m16 10 6-3.5v11L16 14"/>',
    "micro": f'<rect {_TRAIT} x="9" y="2" width="6" height="12" rx="3"/><path {_TRAIT} d="M19 11a7 7 0 0 1-14 0M12 18v4M8 22h8"/>',
    "emoji": f'<circle {_TRAIT} cx="12" cy="12" r="9.5"/><path {_TRAIT} d="M8 14.5s1.5 2 4 2 4-2 4-2M9 9.5h.01M15 9.5h.01"/>',
    "sablier": f'<path {_TRAIT} d="M6 2h12M6 22h12M7 2v4.5L12 12l5-5.5V2M7 22v-4.5L12 12l5 5.5V22"/>',
    "bouclier": f'<path {_TRAIT} d="M12 22s8-3.5 8-10V5l-8-3-8 3v7c0 6.5 8 10 8 10z"/><path {_TRAIT} d="m9 12 2 2 4-4"/>',
    "plus": f'<path {_TRAIT} d="M12 5v14M5 12h14"/>',
    "document": f'<path {_TRAIT} d="M14 2H6a2 2 0 0 0-2 2v16a2 2 0 0 0 2 2h12a2 2 0 0 0 2-2V8z"/><path {_TRAIT} d="M14 2v6h6M8 13h8M8 17h6"/>',
    "image": f'<rect {_TRAIT} x="3" y="3" width="18" height="18" rx="2"/><circle {_TRAIT} cx="9" cy="9" r="2"/><path {_TRAIT} d="m21 15-5-5L5 21"/>',
    "audio": f'<path {_TRAIT} d="M9 18V5l12-2v13"/><circle {_TRAIT} cx="6" cy="18" r="3"/><circle {_TRAIT} cx="18" cy="16" r="3"/>',
    "fichier": f'<path {_TRAIT} d="M13 2H6a2 2 0 0 0-2 2v16a2 2 0 0 0 2 2h12a2 2 0 0 0 2-2V9z"/><path {_TRAIT} d="M13 2v7h7"/>',
    "lecture": '<path fill="{c}" d="M7 4.5v15a1 1 0 0 0 1.5.9l12-7.5a1 1 0 0 0 0-1.8l-12-7.5A1 1 0 0 0 7 4.5z"/>',
    "pause": '<rect fill="{c}" x="6" y="4" width="4" height="16" rx="1"/><rect fill="{c}" x="14" y="4" width="4" height="16" rx="1"/>',
    "revoir": f'<path {_TRAIT} d="M3 12a9 9 0 1 0 3-6.7L3 8"/><path {_TRAIT} d="M3 3v5h5"/>',
    "menu": '<circle fill="{c}" cx="12" cy="5" r="1.8"/><circle fill="{c}" cx="12" cy="12" r="1.8"/><circle fill="{c}" cx="12" cy="19" r="1.8"/>',
    "fermer": f'<path {_TRAIT} d="M18 6 6 18M6 6l12 12"/>',
    "groupe": f'<circle {_TRAIT} cx="9" cy="8" r="3.5"/><path {_TRAIT} d="M2 20a7 7 0 0 1 14 0M16 4.5a3.5 3.5 0 0 1 0 7M22 20a7 7 0 0 0-4-6.3"/>',
}


def svg(nom: str, couleur: str) -> str:
    corps = DESSINS[nom].replace("{c}", couleur)
    return f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 24 24">{corps}</svg>'


def pixmap(nom: str, couleur: str, taille: int = 20, echelle: float = 2.0) -> QPixmap:
    """Rendu net à toutes les échelles d'écran (le double de la taille, réduit par Qt)."""
    from PyQt5.QtSvg import QSvgRenderer
    rendu = QSvgRenderer(QByteArray(svg(nom, couleur).encode()))
    cote = int(taille * echelle)
    image = QPixmap(cote, cote)
    image.fill(Qt.transparent)
    peintre = QPainter(image)
    peintre.setRenderHint(QPainter.Antialiasing)
    rendu.render(peintre, QRectF(0, 0, cote, cote))
    peintre.end()
    image.setDevicePixelRatio(echelle)
    return image


def icone(nom: str, couleur: str, taille: int = 20, desactive: str | None = None) -> QIcon:
    resultat = QIcon()
    resultat.addPixmap(pixmap(nom, couleur, taille), QIcon.Normal)
    if desactive:
        resultat.addPixmap(pixmap(nom, desactive, taille), QIcon.Disabled)
    return resultat


def poser(widget, nom: str, role: str, icone_px: int = 20, role_desactive: str | None = "offline") -> None:
    """
    Pose une icône dont la couleur est un RÔLE du thème (« barText », « slate »…) :
    au changement de thème, `rafraichir` la redessine à la nouvelle couleur.
    """
    from .theme import C
    widget._nkul_icone = (nom, role, icone_px, role_desactive)
    widget.setIcon(icone(nom, C.get(role, role), icone_px,
                         C.get(role_desactive) if role_desactive else None))
    widget.setIconSize(QSize(icone_px, icone_px))


def rafraichir(widgets) -> int:
    """Redessine les icônes posées par `poser` (après un changement de thème)."""
    n = 0
    for widget in widgets:
        reglage = getattr(widget, "_nkul_icone", None)
        if reglage is not None:
            try:
                poser(widget, *reglage)
                n += 1
            except RuntimeError:
                pass
    return n


def style_icone(bouton, taille: int, survol: str = "surfaceAlt", enfonce: str = "petrolSoft",
                focus: str = "accentText", fond: str | None = None) -> None:
    """Fond rond, discret au repos ; survol, appui et focus clavier bien visibles."""
    from .theme import C
    rayon = taille // 2
    base = C[fond] if fond else "transparent"
    bouton.setStyleSheet(
        f"QPushButton {{ background: {base}; border: none; border-radius: {rayon}px; padding: 0; }}"
        f"QPushButton:hover {{ background: {C[survol]}; }}"
        f"QPushButton:pressed {{ background: {C[enfonce]}; }}"
        f"QPushButton:focus {{ border: 2px solid {C[focus]}; }}")


def bouton_icone(nom: str, infobulle: str, role: str = "slate", taille: int = 36, icone_px: int = 20,
                 parent=None, objet: str = "BoutonIcone", survol: str = "surfaceAlt",
                 enfonce: str = "petrolSoft", focus: str = "accentText", fond: str | None = None):
    """Bouton rond porteur d'une icône ; l'infobulle et le nom accessible disent ce qu'il fait."""
    from PyQt5.QtWidgets import QPushButton
    bouton = QPushButton(parent)
    bouton.setObjectName(objet)
    poser(bouton, nom, role, icone_px)
    bouton.setFixedSize(taille, taille)
    style_icone(bouton, taille, survol, enfonce, focus, fond)
    bouton.setToolTip(infobulle)
    bouton.setAccessibleName(infobulle.split("  (")[0])
    bouton.setCursor(Qt.PointingHandCursor)
    bouton.setFocusPolicy(Qt.TabFocus)          # le clavier y accède ; un clic ne laisse pas d'anneau
    bouton.nom_icone = nom
    return bouton
