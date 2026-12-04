"""
tests/integration/test_lecteur_17_16.py — Lecteur vidéo (rapport du 27/11) :
« le bouton lecture/pause ne fonctionne pas ; quand une vidéo finit, je
n'arrive pas à la relancer ».
"""

from __future__ import annotations

import sys
import time
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
sys.path.insert(0, str(Path(__file__).resolve().parent))

from test_correctifs_178 import SortieMuette, _attendre, _video  # noqa: E402


@pytest.fixture(scope="module")
def app():
    from PyQt5.QtWidgets import QApplication
    return QApplication.instance() or QApplication(["test"])


class SortieEnPanne(SortieMuette):
    """Haut-parleur ouvert… dont le rappel ne tourne jamais (pilote lent ou muet)."""

    def demarrer(self, fournir):
        self._flux = True


@pytest.mark.parametrize("sortie", [SortieMuette, SortieEnPanne])
def test_pause_reprise_fin_et_revoir(app, tmp_path, sortie):
    from nkul.ui.qt.lecteur import LecteurVideo
    chemin = _video(tmp_path / "v.mp4", secondes=2)
    lecteur = LecteurVideo(chemin, sortie=sortie())
    lecteur.show()
    assert _attendre(app, lambda: lecteur.images_affichees >= 5), "l'image avance, même sans son"
    lecteur.basculer()                                   # pause
    assert lecteur.etat == "pause" and lecteur.bouton.nom_icone == "lecture"
    fige = lecteur.images_affichees
    position = lecteur._horloge()
    debut = time.monotonic()
    while time.monotonic() - debut < 0.5:
        app.processEvents()
        time.sleep(0.01)
    assert lecteur.images_affichees - fige <= 1 and abs(lecteur._horloge() - position) < 0.01
    lecteur.basculer()                                   # reprise
    assert lecteur.etat == "lecture" and lecteur.bouton.nom_icone == "pause"
    assert _attendre(app, lambda: lecteur.etat == "fini", delai=8), "la fin est constatée"
    assert lecteur.bouton.nom_icone == "revoir"
    vues = lecteur.images_affichees
    lecteur.basculer()                                   # revoir
    assert lecteur.etat == "lecture"
    assert _attendre(app, lambda: lecteur.images_affichees >= vues + 10), "la vidéo repart du début"
    assert lecteur._horloge() < 1.5
    lecteur.aller_a(1.5)                                 # déplacement
    assert _attendre(app, lambda: lecteur.etat == "fini", delai=5)
    fils = list(lecteur._fils)
    lecteur.reject()
    app.processEvents()
    for fil in fils:
        fil.join(timeout=2.0)
    assert not any(f.is_alive() for f in fils)
