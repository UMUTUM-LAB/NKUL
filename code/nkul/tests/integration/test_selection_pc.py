"""
tests/integration/test_selection_pc.py — Rapport du 20/12 : « dans la version du
PC on n'a pas la possibilité de supprimer des messages » ; photos et documents
sans accusé d'ouverture.

    pytest tests/integration/test_selection_pc.py -v
"""

from __future__ import annotations

import os
import sys
from pathlib import Path
from types import SimpleNamespace as NS

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from PyQt5.QtWidgets import QApplication, QMenu  # noqa: E402

APP = QApplication.instance() or QApplication([])


def _vue():
    from nkul.ui.qt.widgets import MessageView
    vue = MessageView()
    vue.resize(900, 600)
    vue.show()
    return vue


def _media(tid, direction="in", lu_a=0):
    from nkul.core.transfer.manager import COMPLET
    m = NS(name="photo.jpg", mime="image/jpeg", size=1000, thumbnail=b"", dangerous=False,
           nature="", duree_s=0.0, created_at=0, sha256="x")
    return NS(manifest=m, state=COMPLET, direction=direction, path=Path("/tmp/photo.jpg"),
              progress=1.0, eta=lambda: 0, started_at=0, lu_a=lu_a, transfer_id=tid)


def test_clic_droit_selectionner_puis_supprimer():
    vue = _vue()
    demandes, comptes = [], []
    vue.sur_supprimer, vue.sur_selection = demandes.append, comptes.append
    for i in range(3):
        vue.add_message(f"message {i}", i % 2 == 0, 1766200000, message_id=f"id{i}")
    vue.add_media(_media("t1"), False)
    APP.processEvents()
    assert set(vue.lignes) == {"m:id0", "m:id1", "m:id2", "fichier:t1"}

    menu = QMenu()
    vue._actions(menu, vue.lignes["m:id1"])
    noms = [a.text() for a in menu.actions()]
    assert noms == ["Sélectionner", "Supprimer de cet ordinateur"]
    menu.actions()[0].trigger()                          # Sélectionner
    vue.lignes["fichier:t1"].voile.mousePressEvent(NS(button=lambda: 1, accept=lambda: None))
    assert vue.choisies == ["m:id1", "fichier:t1"] and comptes[-1] == 2
    assert all(r.voile.isVisible() for r in vue.lignes.values())   # mode sélection : clic = cocher
    assert vue.texte_selection() == "message 1"

    vue.retirer(list(vue.choisies))
    assert set(vue.lignes) == {"m:id0", "m:id2"} and vue.choisies == [] and comptes[-1] == 0
    assert not any(r.voile.isVisible() for r in vue.lignes.values())

    menu = QMenu()
    vue._actions(menu, vue.lignes["m:id2"])
    menu.actions()[1].trigger()                          # Supprimer d'un seul geste
    assert demandes == [["m:id2"]]


def test_tout_selectionner_et_annuler():
    vue = _vue()
    for i in range(4):
        vue.add_message(f"m{i}", True, 1766200000, message_id=f"x{i}")
    vue.tout_selectionner()
    assert len(vue.choisies) == 4
    vue.annuler_selection()
    assert vue.choisies == [] and not any(r.voile.isVisible() for r in vue.lignes.values())
    vue.clear()
    assert vue.lignes == {}


def test_photo_envoyee_affiche_ouvert():
    vue = _vue()
    bulle = vue.add_media(_media("t2", direction="out", lu_a=1766200500), True)
    assert bulle.etat.text().startswith("✓✓ ouvert le")
    bulle = vue.add_media(_media("t3", direction="out"), True)
    assert bulle.etat.text() == "✓ remis"
