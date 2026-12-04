"""
tests/integration/test_largeur_texte.py — Le texte suit la largeur de la fenêtre.

Non-régression (cahier des améliorations, 1.1) : « Le texte du fichier de
partage ne s'adapte pas à la taille de la fenêtre. » Un lien de partage est un
seul mot de plusieurs centaines de caractères : la bulle qui le portait exigeait
plus de 1 000 pixels, et la conversation ne se laissait plus rétrécir.
"""

from __future__ import annotations

import hashlib
import os
import sys
from pathlib import Path

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from PyQt5.QtWidgets import QApplication

APP = QApplication.instance() or QApplication([])

from nkul.core.crypto.identity import Identity
from nkul.core.transfer.essaim import Lien
from nkul.ui.qt.partage import LienPartageDialog, OuvrirLienDialog
from nkul.ui.qt.widgets import COUPURE, MessageBubble, TexteCoupable, coupable


def _lien() -> str:
    return Lien(hashlib.sha256(b"x").hexdigest(), os.urandom(32),
                "Rapport de mission complet - octobre 2026.pdf", 18874368,
                [(Identity.generate().peer_id, "41.202.100.7:9468")]).texte()


def test_bulle_avec_lien_se_laisse_retrecir():
    MessageBubble.sur_lien_partage = lambda t: None
    try:
        bulle = MessageBubble(_lien(), False, 0, author="eric")
        assert bulle.minimumSizeHint().width() < 220, bulle.minimumSizeHint().width()
    finally:
        MessageBubble.sur_lien_partage = None


def test_dialogues_de_partage_se_laissent_retrecir():
    lien = _lien()
    assert LienPartageDialog("Rapport.pdf", "18 Mo", lien, True).minimumSizeHint().width() <= 400
    assert OuvrirLienDialog(lien).minimumSizeHint().width() <= 400


def test_la_copie_rend_le_texte_exact():
    lien = _lien()
    etiquette = TexteCoupable(lien)
    assert COUPURE in etiquette.text(), "l'affichage doit pouvoir couper le lien"
    etiquette._copier(tout=True)
    assert APP.clipboard().text() == lien, "la copie ne doit pas contenir de coupures"


def test_un_lien_copie_avec_ses_coupures_reste_lisible():
    lien = _lien()
    assert Lien.lire(coupable(lien)).texte() == Lien.lire(lien).texte()


def test_texte_ordinaire_inchange():
    assert coupable("Bonjour Alice, à demain.") == "Bonjour Alice, à demain."
