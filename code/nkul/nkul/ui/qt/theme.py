"""
ui/qt/theme.py — Jetons de design et feuille de style.

Direction visuelle : panneau d'appareil, pas application web. Fond gris-vert
froid émaillé, encre presque noire, pétrol comme unique couleur d'action. Les
trois seules couleurs vives du système encodent l'état de confiance d'un pair,
jamais autre chose : approuvé, authentifié non vérifié, bloqué. Une couleur qui
signifie quelque chose ailleurs affaiblirait ce code.

La police à chasse fixe n'est pas un détail : dans ce logiciel l'identité *est*
une suite hexadécimale, et l'alignement des groupes conditionne la lisibilité
d'une empreinte lue à voix haute.
"""

from __future__ import annotations

from PyQt5.QtCore import Qt
from PyQt5.QtGui import QColor, QFont

# --------------------------------------------------------------------- couleur
# Sept palettes. Les rôles sont les mêmes dans toutes ; seules les valeurs
# changent. Deux règles, vérifiées par tests/unit/test_theme.py :
#
#   * contraste WCAG 2.1 — texte ≥ 7:1 (AAA), texte secondaire et couleurs
#     d'état ≥ 4,5:1 (AA), horodatages ≥ 3:1, bordure des champs ≥ 3:1 ;
#   * chaque valeur est unique dans sa palette : le changement de thème à chaud
#     repère les couleurs des feuilles de style déjà posées PAR LEUR VALEUR, et
#     deux rôles de même valeur seraient indiscernables. D'où « #14535F » pour
#     accentText à côté de « #14535E » : l'œil n'y voit aucune différence.
#
# La couleur d'action ne reprend jamais celle d'un état de confiance (vert,
# ambre, rouge) : un bouton ne doit pas se lire comme un verdict.

ROLES = (
    ("ink", "texte principal"),
    ("slate", "texte secondaire"),
    ("mute", "texte tertiaire, horodatages"),
    ("panel", "fond de l'application"),
    ("surface", "listes, cartes"),
    ("surfaceAlt", "alternance, survol"),
    ("line", "filets"),
    ("lineSoft", "filets discrets"),
    ("field", "fond des champs de saisie et des bulles reçues"),
    ("fieldLine", "bordure des champs (3:1 au moins)"),
    ("petrol", "action, sélection, bandeau d'identité"),
    ("petrolDeep", "action survolée"),
    ("petrolPress", "action enfoncée"),
    ("petrolSoft", "bulle envoyée, fonds teintés"),
    ("accentText", "couleur d'action employée comme TEXTE"),
    ("verified", "approuvé — empreinte vérifiée hors bande"),
    ("pending", "authentifié, non vérifié"),
    ("danger", "bloqué, rejeté"),
    ("dangerSoft", "fond d'alerte"),
    ("dangerPress", "fond d'alerte enfoncé"),
    ("offline", "hors ligne, désactivé"),
    ("white", "texte sur la couleur d'action"),
    ("barText", "texte du bandeau d'identité"),
    ("barLine", "bordure des boutons du bandeau"),
    ("barLineHover", "bordure survolée"),
    ("barMute", "texte discret du bandeau"),
    ("fingerprint", "empreinte dans le bandeau"),
    ("toastLine", "bordure des boutons de notification"),
)

PALETTES: dict[str, dict] = {
    "clair": {"nom": "Clair — pétrole", "sombre": False, "description": "La palette d'origine : gris-vert froid, pétrole pour l'action.",
     "couleurs": {
        "ink": "#101519",
        "slate": "#4A5661",
        "mute": "#6C7882",
        "panel": "#E4E9E5",
        "surface": "#F7F9F6",
        "surfaceAlt": "#EDF1EE",
        "line": "#C8D2CC",
        "lineSoft": "#DBE2DD",
        "field": "#FFFFFF",
        "fieldLine": "#869390",
        "petrol": "#14535E",
        "petrolDeep": "#0C3841",
        "petrolPress": "#082B33",
        "petrolSoft": "#D7E5E7",
        "accentText": "#14535F",
        "verified": "#0F6B4F",
        "pending": "#855D00",
        "danger": "#96222A",
        "dangerSoft": "#F6E7E8",
        "dangerPress": "#EDD2D4",
        "offline": "#98A3AB",
        "white": "#FFFFFE",
        "barText": "#DDEBEE",
        "barLine": "#4E8792",
        "barLineHover": "#7FB6C0",
        "barMute": "#C9DDE1",
        "fingerprint": "#A9C6CB",
        "toastLine": "#6FA3AC",
     }},
    "sombre": {"nom": "Sombre — nuit", "sombre": True, "description": "Le même dessin en sombre, pour le soir et les écrans OLED.",
     "couleurs": {
        "ink": "#E3ECEA",
        "slate": "#A7B4B9",
        "mute": "#7F8D93",
        "panel": "#0F1719",
        "surface": "#162124",
        "surfaceAlt": "#1C2A2E",
        "line": "#2C3D42",
        "lineSoft": "#223236",
        "field": "#111B1E",
        "fieldLine": "#5C7178",
        "petrol": "#1A6470",
        "petrolDeep": "#185A65",
        "petrolPress": "#124750",
        "petrolSoft": "#17393F",
        "accentText": "#6FC3D0",
        "verified": "#4CC59A",
        "pending": "#E0B04A",
        "danger": "#F0717A",
        "dangerSoft": "#3A1D21",
        "dangerPress": "#4A2429",
        "offline": "#4A585D",
        "white": "#FFFFFF",
        "barText": "#E2F0F2",
        "barLine": "#6AA6B1",
        "barLineHover": "#8CC4CD",
        "barMute": "#CFE3E6",
        "fingerprint": "#D4EAEE",
        "toastLine": "#7DB3BC",
     }},
    "kente": {"nom": "Kente", "sombre": False, "description": "Or et noir des pagnes kente ; la barre d'identité est noire, l'empreinte dorée.",
     "couleurs": {
        "ink": "#1A140A",
        "slate": "#54452B",
        "mute": "#776849",
        "panel": "#F2EAD3",
        "surface": "#FFF9EA",
        "surfaceAlt": "#F7EED6",
        "line": "#DCCB9C",
        "lineSoft": "#EADFC0",
        "field": "#FFFDF6",
        "fieldLine": "#998857",
        "petrol": "#2A2015",
        "petrolDeep": "#1A130B",
        "petrolPress": "#0E0A05",
        "petrolSoft": "#F5DE9A",
        "accentText": "#2A2016",
        "verified": "#0E6A3C",
        "pending": "#835200",
        "danger": "#A3202B",
        "dangerSoft": "#F7E3E0",
        "dangerPress": "#EDCFCB",
        "offline": "#A89C80",
        "white": "#FFFFFF",
        "barText": "#F7E7BE",
        "barLine": "#7A6435",
        "barLineHover": "#B8994F",
        "barMute": "#E2D3AA",
        "fingerprint": "#F2C14E",
        "toastLine": "#8C7440",
     }},
    "toghu": {"nom": "Toghu", "sombre": True, "description": "Velours noir et broderies orange du toghu des Grassfields camerounais.",
     "couleurs": {
        "ink": "#F3EDE4",
        "slate": "#C9BCA8",
        "mute": "#998C79",
        "panel": "#0B0A0A",
        "surface": "#151313",
        "surfaceAlt": "#1D1A19",
        "line": "#352F2C",
        "lineSoft": "#262221",
        "field": "#100E0E",
        "fieldLine": "#6E6259",
        "petrol": "#A84A18",
        "petrolDeep": "#9A4316",
        "petrolPress": "#7E3712",
        "petrolSoft": "#3A2016",
        "accentText": "#F4945F",
        "verified": "#5CCB8E",
        "pending": "#E3D150",
        "danger": "#FF6B78",
        "dangerSoft": "#3B1A1E",
        "dangerPress": "#4B2228",
        "offline": "#4A423D",
        "white": "#FFFFFF",
        "barText": "#FFF1E6",
        "barLine": "#D98A5C",
        "barLineHover": "#F0B08A",
        "barMute": "#F6D9C4",
        "fingerprint": "#FFEBD2",
        "toastLine": "#E8A27A",
     }},
    "ndop": {"nom": "Ndop", "sombre": True, "description": "Indigo profond et motifs blancs du ndop de l'Ouest camerounais.",
     "couleurs": {
        "ink": "#ECEFFA",
        "slate": "#B3BBD9",
        "mute": "#8A93B5",
        "panel": "#0E1330",
        "surface": "#141A3D",
        "surfaceAlt": "#1A2149",
        "line": "#2E3766",
        "lineSoft": "#222A55",
        "field": "#10163A",
        "fieldLine": "#5D679A",
        "petrol": "#3F51B5",
        "petrolDeep": "#34449C",
        "petrolPress": "#2A3782",
        "petrolSoft": "#1F2A5E",
        "accentText": "#A8B6FF",
        "verified": "#5ED1A0",
        "pending": "#F0C261",
        "danger": "#FF7A85",
        "dangerSoft": "#3B1C2A",
        "dangerPress": "#4B2433",
        "offline": "#474F78",
        "white": "#FFFFFF",
        "barText": "#E6EAFF",
        "barLine": "#7F8CD8",
        "barLineHover": "#A6B0EC",
        "barMute": "#D2D8F5",
        "fingerprint": "#DDE2FF",
        "toastLine": "#8C98DE",
     }},
    "bogolan": {"nom": "Bogolan", "sombre": False, "description": "Terre, ocre et brun sombre des toiles de boue du Mali.",
     "couleurs": {
        "ink": "#20150C",
        "slate": "#54412C",
        "mute": "#7A6752",
        "panel": "#E9DFCF",
        "surface": "#F8F2E7",
        "surfaceAlt": "#F0E7D8",
        "line": "#D2C2A8",
        "lineSoft": "#E1D5C1",
        "field": "#FFFBF4",
        "fieldLine": "#988465",
        "petrol": "#4A3426",
        "petrolDeep": "#3A271B",
        "petrolPress": "#2B1C13",
        "petrolSoft": "#EBD6BE",
        "accentText": "#4A3427",
        "verified": "#1F6B40",
        "pending": "#82570A",
        "danger": "#9E2328",
        "dangerSoft": "#F5E2DE",
        "dangerPress": "#EACFC9",
        "offline": "#A99A86",
        "white": "#FFFFFF",
        "barText": "#F2E2CF",
        "barLine": "#9A6A4C",
        "barLineHover": "#C79A79",
        "barMute": "#E8D6C2",
        "fingerprint": "#F3DDC3",
        "toastLine": "#A4785A",
     }},
    "contraste": {"nom": "Contraste élevé", "sombre": True, "description": "Noir, blanc et cyan : contraste maximal pour une vue faible ou en plein soleil.",
     "couleurs": {
        "ink": "#FFFFFF",
        "slate": "#F0F0F0",
        "mute": "#D0D0D0",
        "panel": "#000000",
        "surface": "#0A0A0A",
        "surfaceAlt": "#1A1A1A",
        "line": "#BFBFBF",
        "lineSoft": "#8C8C8C",
        "field": "#050505",
        "fieldLine": "#E8E8E8",
        "petrol": "#00E5FF",
        "petrolDeep": "#66EEFF",
        "petrolPress": "#A6F5FF",
        "petrolSoft": "#002B30",
        "accentText": "#33EBFF",
        "verified": "#3DFF9A",
        "pending": "#FFA640",
        "danger": "#FF5C5C",
        "dangerSoft": "#330000",
        "dangerPress": "#4D0000",
        "offline": "#808080",
        "white": "#010101",
        "barText": "#000003",
        "barLine": "#005C66",
        "barLineHover": "#000004",
        "barMute": "#00282D",
        "fingerprint": "#001214",
        "toastLine": "#000005",
     }},
}

THEME_PAR_DEFAUT = "auto"          # suit le système : clair le jour, sombre si l'OS l'est

# Le dictionnaire des couleurs courantes. Il est MODIFIÉ SUR PLACE au changement
# de thème : les modules qui l'ont importé voient toujours les bonnes valeurs.
C: dict[str, str] = dict(PALETTES["clair"]["couleurs"])
THEME_COURANT = "clair"


def color(name: str) -> QColor:
    return QColor(C[name])


# ------------------------------------------------------------------ typographie

# Les polices d'emoji en dernier recours : un 😊 s'affiche en couleur plutôt
# qu'en carré vide, sous Windows (Segoe UI Emoji), macOS et Linux (Noto).
EMOJI_STACK = ["Segoe UI Emoji", "Apple Color Emoji", "Noto Color Emoji"]
UI_STACK = ["Inter", "IBM Plex Sans", "Source Sans 3", "Segoe UI", "DejaVu Sans",
            *EMOJI_STACK, "Sans Serif"]
MONO_STACK = ["JetBrains Mono", "IBM Plex Mono", "Source Code Pro", "Consolas",
              "DejaVu Sans Mono", *EMOJI_STACK, "Monospace"]


# Taille du texte (accessibilité) : 1,0 = 100 %. Toutes les polices de NKUL
# passent par ui_font / mono_font, qui l'appliquent.
ECHELLE = 1.0


def ui_font(size: int = 10, weight: int = QFont.Normal, spacing: float = 0.0) -> QFont:
    font = QFont()
    font.setFamilies(UI_STACK)
    font.setPointSizeF(size * ECHELLE)
    font.setWeight(weight)
    if spacing:
        font.setLetterSpacing(QFont.AbsoluteSpacing, spacing)
    return font


def mono_font(size: int = 10, weight: int = QFont.Normal, spacing: float = 0.0) -> QFont:
    font = QFont()
    font.setFamilies(MONO_STACK)
    font.setPointSizeF(size * ECHELLE)
    font.setWeight(weight)
    font.setStyleHint(QFont.Monospace)
    if spacing:
        font.setLetterSpacing(QFont.AbsoluteSpacing, spacing)
    return font


# ------------------------------------------------------------ feuille de style

def _images_indicateurs() -> dict:
    """
    Coche et pastille des cases, dessinées aux couleurs du thème.

    Styler une case à cocher en feuille de style oblige à fournir l'image de la
    coche ; sans styler, la case non cochée est presque invisible sur un fond
    sombre (bord sombre sur fond sombre). On dessine donc les deux images à
    chaque changement de thème, dans le dossier temporaire.
    """
    try:
        from PyQt5.QtGui import QGuiApplication, QPainter, QPen, QPixmap
        if QGuiApplication.instance() is None:
            return {}
        import tempfile
        from pathlib import Path
        dossier = Path(tempfile.gettempdir()) / "nkul-theme"
        dossier.mkdir(exist_ok=True)
        coche = QPixmap(32, 32)
        coche.fill(Qt.transparent)
        p = QPainter(coche)
        p.setRenderHint(QPainter.Antialiasing)
        stylo = QPen(QColor(C["white"]))
        stylo.setWidthF(4.2)
        stylo.setCapStyle(Qt.RoundCap)
        stylo.setJoinStyle(Qt.RoundJoin)
        p.setPen(stylo)
        p.drawPolyline(*(__import__("PyQt5.QtCore", fromlist=["QPointF"]).QPointF(x, y)
                         for x, y in ((7, 17), (13, 23), (25, 9))))
        p.end()
        point = QPixmap(32, 32)
        point.fill(Qt.transparent)
        p = QPainter(point)
        p.setRenderHint(QPainter.Antialiasing)
        p.setPen(Qt.NoPen)
        p.setBrush(QColor(C["white"]))
        p.drawEllipse(10, 10, 12, 12)
        p.end()
        from PyQt5.QtGui import QPolygonF
        from PyQt5.QtCore import QPointF
        fleches = {}
        for nom, sommets in (("bas", ((8, 12), (24, 12), (16, 21))), ("haut", ((8, 20), (24, 20), (16, 11)))):
            image = QPixmap(32, 32)
            image.fill(Qt.transparent)
            p = QPainter(image)
            p.setRenderHint(QPainter.Antialiasing)
            p.setPen(Qt.NoPen)
            p.setBrush(QColor(C["slate"]))
            p.drawPolygon(QPolygonF([QPointF(x, y) for x, y in sommets]))
            p.end()
            fleches[nom] = image
        chemins = {"coche": dossier / f"coche-{C['white'][1:]}.png",
                   "point": dossier / f"point-{C['white'][1:]}.png",
                   "bas": dossier / f"bas-{C['slate'][1:]}.png",
                   "haut": dossier / f"haut-{C['slate'][1:]}.png"}
        coche.save(str(chemins["coche"]))
        point.save(str(chemins["point"]))
        fleches["bas"].save(str(chemins["bas"]))
        fleches["haut"].save(str(chemins["haut"]))
        return {k: v.as_posix() for k, v in chemins.items()}
    except Exception:
        return {}


def _regles_indicateurs() -> str:
    images = _images_indicateurs()
    if not images:
        return ""
    return f"""
QCheckBox::indicator, QRadioButton::indicator {{
    width: 16px; height: 16px; border: 1px solid {C['fieldLine']}; background: {C['field']};
}}
QCheckBox::indicator {{ border-radius: 3px; }}
QRadioButton::indicator {{ border-radius: 9px; }}
QCheckBox::indicator:hover, QRadioButton::indicator:hover {{ border-color: {C['accentText']}; }}
QCheckBox::indicator:checked {{ background: {C['petrol']}; border-color: {C['petrol']};
    image: url({images['coche']}); }}
QRadioButton::indicator:checked {{ background: {C['petrol']}; border-color: {C['petrol']};
    image: url({images['point']}); }}
QCheckBox::indicator:disabled, QRadioButton::indicator:disabled {{
    background: {C['surfaceAlt']}; border-color: {C['lineSoft']}; }}
QComboBox {{ padding-right: 26px; }}
QComboBox::drop-down {{ subcontrol-origin: padding; subcontrol-position: center right;
    width: 24px; border: none; }}
QComboBox::down-arrow {{ image: url({images['bas']}); width: 14px; height: 14px; }}
QSpinBox {{ padding-right: 22px; }}
QSpinBox::up-button, QSpinBox::down-button {{ subcontrol-origin: border; width: 20px;
    border: none; background: transparent; }}
QSpinBox::up-button {{ subcontrol-position: top right; }}
QSpinBox::down-button {{ subcontrol-position: bottom right; }}
QSpinBox::up-arrow {{ image: url({images['haut']}); width: 12px; height: 12px; }}
QSpinBox::down-arrow {{ image: url({images['bas']}); width: 12px; height: 12px; }}
"""


def feuille_de_style() -> str:
    """La feuille de style de l'application, pour le thème courant."""
    return _regles_indicateurs() + f"""
QWidget {{
    background: {C['panel']};
    color: {C['ink']};
}}

QMainWindow, QDialog {{ background: {C['panel']}; }}

/* ---- Bandeau d'identité --------------------------------------------- */
#IdentityBar {{
    background: {C['petrol']};
    border: none;
}}
#IdentityBar QLabel {{ background: transparent; color: {C['white']}; }}
#IdentityName {{ color: {C['white']}; }}
#IdentityFingerprint {{ color: {C['fingerprint']}; }}

/* ---- Colonnes -------------------------------------------------------- */
#Sidebar {{
    background: {C['surface']};
    border-right: 1px solid {C['line']};
}}
#Sidebar QTabWidget::pane {{ background: {C['surface']}; }}
#Sidebar QTabBar {{ background: {C['surface']}; }}
#Sidebar QTabBar::tab {{ padding: 6px 14px; margin: 0 2px 4px 10px; border-radius: 13px;
    border: none; }}
#Sidebar QTabBar::tab:selected {{ background: {C['petrolSoft']}; color: {C['accentText']};
    border: none; }}
#Sidebar QTabBar::tab:hover:!selected {{ background: {C['surfaceAlt']}; }}
#SidebarHeader {{
    background: {C['surface']};
    border: none;
}}
#SidebarHeader QLabel {{ background: transparent; color: {C['slate']}; }}
#SidebarHeader #TitreColonne {{ color: {C['ink']}; }}

#Conversation {{ background: {C['panel']}; }}
#ConversationHeader {{
    background: {C['surface']};
    border-bottom: 1px solid {C['lineSoft']};
}}
#ConversationHeader QLabel {{ background: transparent; }}

#Separation::handle {{ background: {C['lineSoft']}; }}
#Separation::handle:hover {{ background: {C['accentText']}; }}

/* ---- Listes ---------------------------------------------------------- */
QListWidget {{
    background: {C['surface']};
    border: none;
    outline: none;
    padding: 4px 0;
}}
QListWidget::item {{
    border: none;
    border-radius: 10px;
    margin: 1px 8px;
    padding: 0;
}}
QListWidget::item:hover {{ background: {C['surfaceAlt']}; }}
QListWidget::item:selected {{
    background: {C['petrolSoft']};
    color: {C['ink']};              /* texte lisible sur le fond clair de la sélection */
}}

/* ---- Champs ---------------------------------------------------------- */
QLineEdit, QPlainTextEdit, QTextEdit, QComboBox, QSpinBox {{
    background: {C['field']};
    color: {C['ink']};
    border: 1px solid {C['fieldLine']};
    border-radius: 6px;
    padding: 6px 9px;
    selection-background-color: {C['petrolSoft']};
    selection-color: {C['ink']};
}}
QLineEdit:focus, QPlainTextEdit:focus, QTextEdit:focus, QComboBox:focus, QSpinBox:focus {{
    border: 2px solid {C['accentText']};
}}
QComboBox QAbstractItemView {{
    background: {C['surface']}; color: {C['ink']};
    selection-background-color: {C['petrolSoft']}; selection-color: {C['ink']};
}}
QLineEdit:disabled, QPlainTextEdit:disabled {{
    background: {C['surfaceAlt']};
    color: {C['mute']};
}}

/* ---- Boutons --------------------------------------------------------- */
QPushButton {{
    background: {C['surface']};
    border: 1px solid {C['line']};
    border-radius: 6px;
    padding: 6px 14px;
    color: {C['ink']};
}}
QPushButton:hover {{ background: {C['surfaceAlt']}; border-color: {C['accentText']}; }}
QPushButton:focus {{ border: 2px solid {C['accentText']}; }}
QPushButton:pressed {{ background: {C['petrolSoft']}; }}
QPushButton:disabled {{ color: {C['mute']}; border-color: {C['lineSoft']}; }}

QPushButton[kind="primary"] {{
    background: {C['petrol']};
    border: 1px solid {C['petrol']};
    color: {C['white']};
    font-weight: 600;
}}
QPushButton[kind="primary"]:hover {{ background: {C['petrolDeep']}; border-color: {C['petrolDeep']}; }}
QPushButton[kind="primary"]:disabled {{ background: {C['offline']}; border-color: {C['offline']}; }}

QPushButton[kind="danger"] {{ color: {C['danger']}; border-color: {C['danger']}; }}
QPushButton[kind="danger"]:hover {{ background: {C['dangerSoft']}; }}

QPushButton[kind="quiet"] {{
    background: {C['surface']};
    border: 1px solid {C['line']};
    border-radius: 4px;
    color: {C['accentText']};
    padding: 5px 12px;
}}
QPushButton[kind="quiet"]:hover {{ background: {C['petrolSoft']}; border-color: {C['petrol']}; }}
QPushButton[kind="quiet"]:pressed {{ background: {C['line']}; }}

/* ---- Onglets --------------------------------------------------------- */
QTabWidget::pane {{ border: none; background: {C['panel']}; }}
QTabBar::tab {{
    background: transparent;
    color: {C['slate']};
    padding: 7px 14px;
    border: none;
    border-bottom: 2px solid transparent;
    margin-right: 2px;
}}
QTabBar::tab:selected {{ color: {C['accentText']}; border-bottom: 2px solid {C['accentText']}; }}
QTabBar::tab:focus {{ border-bottom: 2px dotted {C['accentText']}; }}
QTabBar::tab:hover {{ color: {C['ink']}; }}

/* ---- Bandeau de notification ---------------------------------------- */
#Toast {{
    background: {C['petrol']};
    border-radius: 10px;
}}
#Toast QLabel {{ background: transparent; color: {C['white']}; }}
#ToastAction {{
    background: transparent;
    border: 1px solid {C['toastLine']};
    border-radius: 4px;
    color: {C['white']};
    padding: 3px 10px;
}}
#ToastAction:hover {{ background: {C['petrolDeep']}; }}

/* ---- Barre d'état ---------------------------------------------------- */
#StatusStrip {{
    background: {C['surfaceAlt']};
    border-top: 1px solid {C['line']};
}}
#StatusStrip QLabel {{ background: transparent; color: {C['slate']}; }}

/* ---- Console intégrée ------------------------------------------------ */
#ConsoleOutput {{
    background: #0E1A1D;
    color: #CFDBD8;
    border: 1px solid {C['line']};
    border-radius: 3px;
    padding: 10px;
}}
#ConsoleInput {{
    background: #0E1A1D;
    color: #E4EDEA;
    border: 1px solid {C['petrol']};
    border-radius: 3px;
    padding: 7px 10px;
}}

/* ---- Divers ---------------------------------------------------------- */
QScrollBar:vertical {{
    background: transparent; width: 10px; margin: 0;
}}
QScrollBar::handle:vertical {{
    background: {C['line']}; border-radius: 5px; min-height: 30px;
}}
QScrollBar::handle:vertical:hover {{ background: {C['offline']}; }}
QScrollBar::add-line, QScrollBar::sub-line {{ height: 0; }}
QScrollBar::add-page, QScrollBar::sub-page {{ background: transparent; }}

QScrollArea {{ border: none; background: {C['panel']}; }}

QToolTip {{
    background: {C['ink']};
    color: {C['surface']};
    border: none;
    padding: 5px 8px;
}}

QGroupBox {{
    border: 1px solid {C['line']};
    border-radius: 3px;
    margin-top: 14px;
    padding-top: 10px;
    background: {C['surface']};
}}
QGroupBox::title {{
    subcontrol-origin: margin;
    left: 10px;
    padding: 0 5px;
    color: {C['slate']};
}}

QCheckBox, QRadioButton {{ spacing: 7px; }}
QCheckBox:focus, QRadioButton:focus {{ color: {C['accentText']}; text-decoration: underline; }}
QSlider::groove:horizontal {{ height: 4px; background: {C['line']}; border-radius: 2px; }}
QSlider::handle:horizontal {{ width: 14px; margin: -6px 0; border-radius: 7px;
    background: {C['petrol']}; border: 1px solid {C['fieldLine']}; }}
QProgressBar {{ background: {C['surfaceAlt']}; border: 1px solid {C['line']}; border-radius: 3px;
    color: {C['ink']}; text-align: center; }}
QProgressBar::chunk {{ background: {C['petrol']}; border-radius: 2px; }}
QLabel {{ background: transparent; }}
QTextBrowser {{ background: {C['field']}; color: {C['ink']}; }}
QListWidget, QTreeWidget, QTableWidget {{ color: {C['ink']}; }}
QHeaderView::section {{ background: {C['surfaceAlt']}; color: {C['slate']};
    border: none; border-bottom: 1px solid {C['line']}; padding: 4px 8px; }}
QMenu {{ background: {C['surface']}; color: {C['ink']}; border: 1px solid {C['line']}; padding: 5px;
    border-radius: 8px; }}
QMenuBar {{ background: {C['surfaceAlt']}; color: {C['ink']}; }}
QMenuBar::item:selected {{ background: {C['petrolSoft']}; }}
QMenu::item:disabled {{ color: {C['mute']}; }}
QMenu::item {{ padding: 7px 22px 7px 14px; border-radius: 5px; }}
QMenu::item:selected {{ background: {C['petrolSoft']}; }}
QMenu::separator {{ height: 1px; background: {C['lineSoft']}; margin: 4px 8px; }}
"""


STYLESHEET = feuille_de_style()          # compatibilité : la feuille du thème clair

# ------------------------------------------------------------ styles de bouton

# Les sélecteurs d'attribut de Qt (« QPushButton[kind="primary"] ») se sont
# révélés peu fiables : selon le moment où la propriété est posée et la
# hiérarchie du widget, la règle n'est pas appliquée et le bouton s'affiche en
# texte blanc sur fond blanc. Les variantes sont donc posées explicitement.

def _variantes() -> dict:
    """Fond, bordure, texte, survol, enfoncé, gras — lus dans le thème courant."""
    return {
        "primary": (C["petrol"], C["petrol"], C["white"], C["petrolDeep"], C["petrolPress"], True),
        "danger":  (C["field"], C["danger"], C["danger"], C["dangerSoft"], C["dangerPress"], False),
        "default": (C["field"], C["fieldLine"], C["ink"], C["surfaceAlt"], C["petrolSoft"], False),
        "quiet":   (C["surface"], C["line"], C["accentText"], C["petrolSoft"], C["line"], False),
    }


def style_button(button, kind: str = "default") -> None:
    """
    Applique une variante de bouton par feuille de style explicite.

    Trois raisons à ce traitement manuel. Les sélecteurs d'attribut de Qt ne
    s'appliquent pas de façon fiable selon le moment où la propriété est posée.
    Un bouton sans état enfoncé ne dit pas à l'utilisateur que son clic a été
    pris en compte. Et un bouton sans bordure ni fond ne se distingue pas d'une
    étiquette : les commandes « Chercher » et « Ajouter » passaient inaperçues.
    """
    variantes = _variantes()
    fond, bordure, texte, survol, enfonce, gras = variantes.get(kind, variantes["default"])
    button.setProperty("kind", kind)
    button.setCursor(Qt.PointingHandCursor)
    button.setStyleSheet(
        f"QPushButton {{ background: {fond}; border: 1px solid {bordure};"
        f" border-radius: 7px; padding: 6px 14px; color: {texte};"
        f" font-weight: {'600' if gras else '500'}; }}"
        f"QPushButton:hover {{ background: {survol};"
        f" border-color: {C['accentText'] if kind in ('default', 'quiet') else bordure};"
        f" color: {C['white'] if kind == 'primary' else texte}; }}"
        f"QPushButton:pressed {{ background: {enfonce};"
        f" color: {C['white'] if kind == 'primary' else texte};"
        f" padding-top: 7px; padding-bottom: 5px; }}"
        f"QPushButton:focus {{ border: 2px solid {C['accentText'] if kind != 'primary' else C['ink']}; }}"
        f"QPushButton:disabled {{ background: {C['surfaceAlt']};"
        f" border-color: {C['lineSoft']}; color: {C['mute']}; }}")


def bouton_compact(button, marge: int = 7) -> None:
    """
    Bouton d'une rangée étroite (barre latérale) : marges réduites et largeur
    minimale = son libellé (rapport 17.10 : « le texte de “Chercher” est
    légèrement masqué à droite » ; de même « Rejoindre » dans Groupes). La
    marge de 14 px de chaque côté, avec une police agrandie par Windows (125 %,
    150 %), ne laissait plus la place du mot ; la rangée le coupait.
    """
    from PyQt5.QtGui import QFontMetrics
    feuille = button.styleSheet().replace("padding: 6px 14px;", f"padding: 6px {marge}px;")
    button.setStyleSheet(feuille)
    mesure = QFontMetrics(button.font())
    button.setMinimumWidth(mesure.horizontalAdvance(button.text()) + 2 * marge + 6)


# ---------------------------------------------------------------- états de pair

TRUST_STATES = {
    # le rôle de couleur, lu au moment de l'affichage : le thème peut changer
    "approuvé":     ("verified", "Empreinte vérifiée hors bande"),
    "authentifié":  ("pending",  "Clé prouvée, empreinte non vérifiée"),
    "découvert":    ("mute",     "Aucune preuve encore échangée"),
    "hors-ligne":   ("mute",     "Injoignable pour le moment"),
    "bloqué":       ("danger",   "Trames rejetées d'emblée"),
}


def trust_color(state: str) -> str:
    return C[TRUST_STATES.get(state, ("mute", ""))[0]]


def trust_hint(state: str) -> str:
    return TRUST_STATES.get(state, ("", ""))[1]


# ------------------------------------------------------------ changer de thème

import re as _re

_HEX = _re.compile(r"#[0-9A-Fa-f]{6}\b")


def systeme_sombre() -> bool:
    """
    Le système est-il réglé en mode sombre ?

    Qt 5 ne le dit pas lui-même sous Windows : on lit le réglage de Windows
    (« AppsUseLightTheme »), celui de macOS (AppleInterfaceStyle) ou de GNOME
    (color-scheme), puis, à défaut, la clarté de la palette native.
    """
    import os
    import subprocess
    import sys
    try:
        if sys.platform == "win32":
            import winreg
            cle = winreg.OpenKey(winreg.HKEY_CURRENT_USER,
                                 r"Software\Microsoft\Windows\CurrentVersion\Themes\Personalize")
            return winreg.QueryValueEx(cle, "AppsUseLightTheme")[0] == 0
        if sys.platform == "darwin":
            sortie = subprocess.run(["defaults", "read", "-g", "AppleInterfaceStyle"],
                                    capture_output=True, text=True, timeout=2)
            return "dark" in sortie.stdout.lower()
        if "dark" in os.environ.get("GTK_THEME", "").lower():
            return True
        sortie = subprocess.run(["gsettings", "get", "org.gnome.desktop.interface", "color-scheme"],
                                capture_output=True, text=True, timeout=2)
        if sortie.returncode == 0:
            return "dark" in sortie.stdout.lower()
    except Exception:
        pass
    try:
        from PyQt5.QtWidgets import QApplication
        app = QApplication.instance()
        if app is not None:
            return app.style().standardPalette().window().color().lightness() < 110
    except Exception:
        pass
    return False


def theme_effectif(nom: str | None) -> str:
    """« auto » → clair ou sombre selon le système ; un nom inconnu → clair."""
    if not nom or nom == "auto":
        return "sombre" if systeme_sombre() else "clair"
    return nom if nom in PALETTES else "clair"


def _palette_qt():
    """Palette native accordée au thème : boîtes de dialogue système, menus contextuels."""
    from PyQt5.QtGui import QPalette
    p = QPalette()
    for role, cle in ((QPalette.Window, "panel"), (QPalette.Base, "field"),
                      (QPalette.AlternateBase, "surfaceAlt"), (QPalette.Text, "ink"),
                      (QPalette.WindowText, "ink"), (QPalette.Button, "surface"),
                      (QPalette.ButtonText, "ink"), (QPalette.Highlight, "petrol"),
                      (QPalette.HighlightedText, "white"), (QPalette.ToolTipBase, "ink"),
                      (QPalette.ToolTipText, "surface"), (QPalette.PlaceholderText, "mute"),
                      (QPalette.Link, "accentText")):
        p.setColor(role, QColor(C[cle]))
    p.setColor(QPalette.Disabled, QPalette.Text, QColor(C["mute"]))
    p.setColor(QPalette.Disabled, QPalette.ButtonText, QColor(C["mute"]))
    p.setColor(QPalette.Disabled, QPalette.WindowText, QColor(C["mute"]))
    return p


def recolorer(racines, ancien: dict, nouveau: dict) -> int:
    """
    Repeint les widgets DÉJÀ construits : chaque couleur de l'ancien thème, dans
    leurs feuilles de style et leurs textes enrichis, devient celle du même rôle
    dans le nouveau. Retourne le nombre de widgets repeints.
    """
    table = {ancien[k].upper(): nouveau[k] for k in ancien if k in nouveau}

    def _remplacer(texte: str) -> str:
        return _HEX.sub(lambda m: table.get(m.group(0).upper(), m.group(0)), texte)

    from PyQt5.QtWidgets import QLabel
    repeints = 0
    for widget in racines:
        feuille = widget.styleSheet()
        if feuille and "#" in feuille:
            nouvelle = _remplacer(feuille)
            if nouvelle != feuille:
                widget.setStyleSheet(nouvelle)
                repeints += 1
        if isinstance(widget, QLabel):
            texte = widget.text()
            if "<" in texte and "#" in texte:
                nouveau_texte = _remplacer(texte)
                if nouveau_texte != texte:
                    widget.setText(nouveau_texte)
    return repeints


def teinter(texte: str) -> str:
    """Un texte (HTML, feuille de style) écrit aux couleurs du thème clair, mis au thème courant."""
    return _HEX.sub(lambda m: _TABLE_CLAIR().get(m.group(0).upper(), m.group(0)), texte)


def _TABLE_CLAIR() -> dict:      # noqa: N802
    clair = PALETTES["clair"]["couleurs"]
    return {clair[k].upper(): C[k] for k in clair}


_filtre_bulles = None


def installer_bulles(app) -> None:
    """
    Bulles d'aide toujours lisibles (17.8).

    Qt dessine la bulle d'un widget avec la feuille de style DE CE WIDGET :
    une étiquette stylée localement (« color: gris; background: transparent »,
    très fréquent dans NKUL) donnait une bulle sans fond, au texte gris sur
    noir — illisible. La bulle est désormais montrée sans widget de référence :
    seule la règle QToolTip du thème s'applique, partout.
    """
    global _filtre_bulles
    if _filtre_bulles is not None:
        return
    from PyQt5.QtCore import QEvent, QObject
    from PyQt5.QtWidgets import QToolTip

    class _Bulles(QObject):
        _TOOLTIP = int(QEvent.ToolTip)

        def eventFilter(self, objet, evenement):          # noqa: N802 - API Qt
            if evenement.type() != self._TOOLTIP or not objet.isWidgetType():
                return False
            try:
                texte = objet.toolTip()
                if not texte:
                    return False                           # Qt cherche chez le parent
                QToolTip.showText(evenement.globalPos(), texte)
                return True
            except RuntimeError:
                return False

    _filtre_bulles = _Bulles()
    app.installEventFilter(_filtre_bulles)


def appliquer_theme(nom: str | None, app=None) -> str:
    """
    Applique un thème (« auto », « clair », « sombre », « kente »…), à chaud.

    Les fenêtres ouvertes sont repeintes ; celles qui s'ouvriront ensuite lisent
    directement les nouvelles couleurs. Retourne le thème effectivement appliqué.
    """
    global THEME_COURANT, STYLESHEET
    effectif = theme_effectif(nom)
    ancien = dict(C)
    C.update(PALETTES[effectif]["couleurs"])
    THEME_COURANT = effectif
    STYLESHEET = feuille_de_style()
    if app is None:
        from PyQt5.QtWidgets import QApplication
        app = QApplication.instance()
    if app is not None:
        installer_bulles(app)
        app.setPalette(_palette_qt())
        app.setStyleSheet(STYLESHEET)
        if ancien != C:
            recolorer(app.allWidgets(), ancien, C)
            from .icones import rafraichir
            rafraichir(app.allWidgets())
            for fenetre in app.topLevelWidgets():
                fenetre.update()
    return effectif


def appliquer_echelle(echelle: float, app=None) -> None:
    """Taille du texte (0,8 à 1,6), à chaud : les polices posées sont agrandies d'autant."""
    global ECHELLE
    echelle = max(0.8, min(1.6, float(echelle)))
    rapport = echelle / ECHELLE
    ECHELLE = echelle
    if app is None:
        from PyQt5.QtWidgets import QApplication
        app = QApplication.instance()
    if app is None or abs(rapport - 1.0) < 1e-6:
        return
    police = app.font()
    police.setPointSizeF(max(6.0, police.pointSizeF() * rapport))
    app.setFont(police)
    for widget in app.allWidgets():
        if widget.testAttribute(Qt.WA_SetFont):
            police = widget.font()
            if police.pointSizeF() > 0:
                police.setPointSizeF(max(6.0, police.pointSizeF() * rapport))
                widget.setFont(police)


def contraste(premier: str, second: str) -> float:
    """Rapport de contraste WCAG 2.1 entre deux couleurs « #RRGGBB »."""
    def _lum(h: str) -> float:
        h = h.lstrip("#")
        r, g, b = (int(h[i:i + 2], 16) / 255 for i in (0, 2, 4))
        f = lambda c: c / 12.92 if c <= 0.03928 else ((c + 0.055) / 1.055) ** 2.4  # noqa: E731
        return 0.2126 * f(r) + 0.7152 * f(g) + 0.0722 * f(b)
    a, b = _lum(premier), _lum(second)
    return (max(a, b) + 0.05) / (min(a, b) + 0.05)
