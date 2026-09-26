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

C = {
    "ink":        "#101519",   # texte principal
    "slate":      "#5A6672",   # texte secondaire
    "mute":       "#8A959E",   # texte tertiaire, horodatages
    "panel":      "#E4E9E5",   # fond de l'application
    "surface":    "#F7F9F6",   # listes, cartes
    "surfaceAlt": "#EDF1EE",   # alternance, survol
    "line":       "#C8D2CC",   # filets
    "lineSoft":   "#DBE2DD",

    "petrol":     "#14535E",   # action, sélection, en-tête
    "petrolDeep": "#0C3841",   # état enfoncé
    "petrolSoft": "#D7E5E7",   # bulle sortante, fonds teintés

    "verified":   "#0F6B4F",   # approuvé — empreinte vérifiée hors bande
    "pending":    "#A8760B",   # authentifié, non vérifié
    "danger":     "#96222A",   # bloqué, rejeté
    "offline":    "#98A3AB",

    "white":      "#FFFFFF",
}


def color(name: str) -> QColor:
    return QColor(C[name])


# ------------------------------------------------------------------ typographie

UI_STACK = ["Inter", "IBM Plex Sans", "Source Sans 3", "DejaVu Sans", "Sans Serif"]
MONO_STACK = ["JetBrains Mono", "IBM Plex Mono", "Source Code Pro",
              "DejaVu Sans Mono", "Monospace"]


def ui_font(size: int = 10, weight: int = QFont.Normal, spacing: float = 0.0) -> QFont:
    font = QFont()
    font.setFamilies(UI_STACK)
    font.setPointSize(size)
    font.setWeight(weight)
    if spacing:
        font.setLetterSpacing(QFont.AbsoluteSpacing, spacing)
    return font


def mono_font(size: int = 10, weight: int = QFont.Normal, spacing: float = 0.0) -> QFont:
    font = QFont()
    font.setFamilies(MONO_STACK)
    font.setPointSize(size)
    font.setWeight(weight)
    font.setStyleHint(QFont.Monospace)
    if spacing:
        font.setLetterSpacing(QFont.AbsoluteSpacing, spacing)
    return font


# ------------------------------------------------------------ feuille de style

STYLESHEET = f"""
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
#IdentityFingerprint {{ color: #A9C6CB; }}

/* ---- Colonnes -------------------------------------------------------- */
#Sidebar {{
    background: {C['surface']};
    border-right: 1px solid {C['line']};
}}
#Sidebar QTabWidget::pane {{ background: {C['surface']}; }}
#Sidebar QTabBar {{ background: {C['surfaceAlt']}; }}
#Sidebar QTabBar::tab {{ padding: 7px 16px; }}
#SidebarHeader {{
    background: {C['surfaceAlt']};
    border-bottom: 1px solid {C['line']};
}}
#SidebarHeader QLabel {{ background: transparent; color: {C['slate']}; }}

#Conversation {{ background: {C['panel']}; }}
#ConversationHeader {{
    background: {C['surface']};
    border-bottom: 1px solid {C['line']};
}}
#ConversationHeader QLabel {{ background: transparent; }}

/* ---- Listes ---------------------------------------------------------- */
QListWidget {{
    background: {C['surface']};
    border: none;
    outline: none;
    padding: 4px 0;
}}
QListWidget::item {{
    border-bottom: 1px solid {C['lineSoft']};
    padding: 0;
}}
QListWidget::item:hover {{ background: {C['surfaceAlt']}; }}
QListWidget::item:selected {{
    background: {C['petrolSoft']};
    border-left: 3px solid {C['petrol']};
}}

/* ---- Champs ---------------------------------------------------------- */
QLineEdit, QPlainTextEdit, QTextEdit, QComboBox, QSpinBox {{
    background: {C['white']};
    border: 1px solid {C['line']};
    border-radius: 3px;
    padding: 6px 9px;
    selection-background-color: {C['petrolSoft']};
    selection-color: {C['ink']};
}}
QLineEdit:focus, QPlainTextEdit:focus, QTextEdit:focus, QComboBox:focus {{
    border: 1px solid {C['petrol']};
}}
QLineEdit:disabled, QPlainTextEdit:disabled {{
    background: {C['surfaceAlt']};
    color: {C['mute']};
}}

/* ---- Boutons --------------------------------------------------------- */
QPushButton {{
    background: {C['surface']};
    border: 1px solid {C['line']};
    border-radius: 3px;
    padding: 6px 14px;
    color: {C['ink']};
}}
QPushButton:hover {{ background: {C['surfaceAlt']}; border-color: {C['petrol']}; }}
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
QPushButton[kind="danger"]:hover {{ background: #F6E7E8; }}

QPushButton[kind="quiet"] {{
    background: {C['surface']};
    border: 1px solid {C['line']};
    border-radius: 4px;
    color: {C['petrol']};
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
QTabBar::tab:selected {{ color: {C['petrol']}; border-bottom: 2px solid {C['petrol']}; }}
QTabBar::tab:hover {{ color: {C['ink']}; }}

/* ---- Bandeau de notification ---------------------------------------- */
#Toast {{
    background: {C['petrol']};
    border-radius: 5px;
}}
#Toast QLabel {{ background: transparent; color: {C['white']}; }}
#ToastAction {{
    background: transparent;
    border: 1px solid #6FA3AC;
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

QCheckBox {{ spacing: 7px; }}
QMenu {{ background: {C['surface']}; border: 1px solid {C['line']}; padding: 4px; }}
QMenu::item {{ padding: 6px 22px 6px 14px; }}
QMenu::item:selected {{ background: {C['petrolSoft']}; }}
QMenu::separator {{ height: 1px; background: {C['lineSoft']}; margin: 4px 8px; }}
"""

# ------------------------------------------------------------ styles de bouton

# Les sélecteurs d'attribut de Qt (« QPushButton[kind="primary"] ») se sont
# révélés peu fiables : selon le moment où la propriété est posée et la
# hiérarchie du widget, la règle n'est pas appliquée et le bouton s'affiche en
# texte blanc sur fond blanc. Les variantes sont donc posées explicitement.

_BUTTON_KINDS = {
    # fond, bordure, texte, survol, enfoncé, gras
    "primary": (C["petrol"], C["petrol"], C["white"], C["petrolDeep"], "#082B33", True),
    "danger":  (C["white"], C["danger"], C["danger"], "#F6E7E8", "#EDD2D4", False),
    "default": (C["white"], C["line"], C["ink"], C["surfaceAlt"], C["petrolSoft"], False),
    "quiet":   (C["surface"], C["line"], C["petrol"], C["petrolSoft"], C["line"], False),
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
    fond, bordure, texte, survol, enfonce, gras = _BUTTON_KINDS.get(
        kind, _BUTTON_KINDS["default"])
    button.setProperty("kind", kind)
    button.setCursor(Qt.PointingHandCursor)
    button.setStyleSheet(
        f"QPushButton {{ background: {fond}; border: 1px solid {bordure};"
        f" border-radius: 4px; padding: 6px 14px; color: {texte};"
        f" font-weight: {'600' if gras else '500'}; }}"
        f"QPushButton:hover {{ background: {survol};"
        f" border-color: {C['petrol'] if kind in ('default', 'quiet') else bordure};"
        f" color: {C['white'] if kind == 'primary' else texte}; }}"
        f"QPushButton:pressed {{ background: {enfonce};"
        f" color: {C['white'] if kind == 'primary' else texte};"
        f" padding-top: 7px; padding-bottom: 5px; }}"
        f"QPushButton:disabled {{ background: {C['surfaceAlt']};"
        f" border-color: {C['lineSoft']}; color: {C['mute']}; }}")


# ---------------------------------------------------------------- états de pair

TRUST_STATES = {
    "approuvé":     (C["verified"], "Empreinte vérifiée hors bande"),
    "authentifié":  (C["pending"],  "Clé prouvée, empreinte non vérifiée"),
    "découvert":    (C["mute"],     "Aucune preuve encore échangée"),
    "hors-ligne":   (C["offline"],  "Injoignable pour le moment"),
    "bloqué":       (C["danger"],   "Trames rejetées d'emblée"),
}


def trust_color(state: str) -> str:
    return TRUST_STATES.get(state, (C["mute"], ""))[0]


def trust_hint(state: str) -> str:
    return TRUST_STATES.get(state, ("", ""))[1]
