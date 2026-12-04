"""
tests/unit/test_theme.py — Thèmes : contraste WCAG, unicité des valeurs,
changement à chaud (lot 5, 17.6).

    pytest tests/unit/test_theme.py -v
"""

from __future__ import annotations

import os
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

pytest.importorskip("PyQt5")

from nkul.ui.qt import theme  # noqa: E402

FONDS = ("panel", "surface", "surfaceAlt", "field", "petrolSoft")

EXIGENCES = [(texte, fond, minimum)
             for fond in FONDS
             for texte, minimum in (("ink", 7.0), ("slate", 4.5), ("accentText", 4.5))]
EXIGENCES += [(texte, fond, minimum)
              for fond in ("surface", "field", "panel")
              for texte, minimum in (("mute", 3.0), ("verified", 4.5),
                                     ("pending", 4.5), ("danger", 4.5))]
EXIGENCES += [("white", "petrol", 4.5), ("white", "petrolDeep", 4.5),
              ("barText", "petrol", 4.5), ("fingerprint", "petrol", 4.5),
              ("barMute", "petrol", 3.0), ("danger", "dangerSoft", 4.5),
              ("fieldLine", "field", 3.0), ("surface", "ink", 7.0)]


@pytest.mark.parametrize("nom", sorted(theme.PALETTES))
def test_contraste_wcag(nom):
    couleurs = theme.PALETTES[nom]["couleurs"]
    echecs = [(a, b, round(theme.contraste(couleurs[a], couleurs[b]), 2), m)
              for a, b, m in EXIGENCES if theme.contraste(couleurs[a], couleurs[b]) < m]
    assert not echecs, f"{nom} : contraste insuffisant {echecs}"


@pytest.mark.parametrize("nom", sorted(theme.PALETTES))
def test_roles_complets_et_valeurs_uniques(nom):
    couleurs = theme.PALETTES[nom]["couleurs"]
    assert set(couleurs) == {r for r, _ in theme.ROLES}
    valeurs = [v.upper() for v in couleurs.values()]
    assert len(set(valeurs)) == len(valeurs), "deux rôles de même valeur : recoloration ambiguë"


def test_l_action_ne_se_confond_pas_avec_un_etat_de_confiance():
    """Teinte de l'action à 25° au moins de celles des états — ou action neutre (noire)."""
    import colorsys

    def teinte(h):
        r, g, b = (int(h[i:i + 2], 16) / 255 for i in (1, 3, 5))
        t, _l, s = colorsys.rgb_to_hls(r, g, b)
        return t * 360, s

    for nom, palette in theme.PALETTES.items():
        c = palette["couleurs"]
        t_action, saturation = teinte(c["petrol"])
        if saturation < 0.35:
            continue
        for etat in ("verified", "pending", "danger"):
            t_etat, _ = teinte(c[etat])
            ecart = min(abs(t_action - t_etat), 360 - abs(t_action - t_etat))
            assert ecart >= 25, (nom, etat, round(ecart))


def test_changement_de_theme_a_chaud():
    from PyQt5.QtWidgets import QApplication, QLabel, QPushButton
    app = QApplication.instance() or QApplication([])
    theme.appliquer_theme("clair", app)
    bouton = QPushButton("Envoyer")
    theme.style_button(bouton, "primary")
    etiquette = QLabel(f'<span style="color:{theme.C["danger"]}">bloqué</span>')
    assert theme.PALETTES["clair"]["couleurs"]["petrol"] in bouton.styleSheet()

    assert theme.appliquer_theme("ndop", app) == "ndop"
    ndop = theme.PALETTES["ndop"]["couleurs"]
    assert theme.C["petrol"] == ndop["petrol"]
    assert ndop["petrol"] in bouton.styleSheet(), "le bouton déjà construit est repeint"
    assert theme.PALETTES["clair"]["couleurs"]["petrol"] not in bouton.styleSheet()
    assert ndop["danger"] in etiquette.text()
    assert ndop["panel"] in app.styleSheet()
    assert theme.trust_color("bloqué") == ndop["danger"]

    theme.appliquer_theme("clair", app)
    assert theme.PALETTES["clair"]["couleurs"]["petrol"] in bouton.styleSheet()
    assert theme.appliquer_theme("inconnu", app) == "clair"
    assert theme.theme_effectif("auto") in ("clair", "sombre")


def test_teinter_le_html_d_aide():
    theme.appliquer_theme("sombre")
    html = theme.teinter('<h2 style="color:#14535F">x</h2>')
    assert theme.PALETTES["sombre"]["couleurs"]["accentText"] in html
    theme.appliquer_theme("clair")


def test_taille_du_texte():
    from PyQt5.QtWidgets import QApplication, QLabel
    app = QApplication.instance() or QApplication([])
    theme.appliquer_echelle(1.0, app)
    etiquette = QLabel("Titre")
    etiquette.setFont(theme.ui_font(10))
    base = app.font().pointSizeF()
    theme.appliquer_echelle(1.3, app)
    assert abs(etiquette.font().pointSizeF() - 13.0) < 0.05
    assert abs(app.font().pointSizeF() - base * 1.3) < 0.05
    assert abs(theme.ui_font(10).pointSizeF() - 13.0) < 0.05, "les nouveaux widgets aussi"
    theme.appliquer_echelle(1.0, app)
    assert abs(etiquette.font().pointSizeF() - 10.0) < 0.05
