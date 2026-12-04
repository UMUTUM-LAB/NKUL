"""
tests/integration/test_interface_17_16.py — Rapport du 27/11 (lot 17.16, interface).

  * bulles à la largeur de leur contenu, plafonnées à 80 % du fil ;
  * médias dans un conteneur à leur taille ;
  * icônes au lieu des libellés, un seul bouton d'appel ;
  * trombone : petite fenêtre de types, plusieurs fichiers à la fois ;
  * correcteur d'orthographe visible : suggestions au-dessus du champ.

    pytest tests/integration/test_interface_17_16.py -v
"""

from __future__ import annotations

import os
import sys
from pathlib import Path
from types import SimpleNamespace as NS

import pytest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from PyQt5.QtWidgets import QApplication, QPushButton  # noqa: E402

APP = QApplication.instance() or QApplication([])


def _vue(largeur=1000):
    from nkul.ui.qt.widgets import MessageView
    vue = MessageView()
    vue.resize(largeur, 600)
    vue.show()
    return vue


def _attendre(n=5):
    for _ in range(n):
        APP.processEvents()


def test_bulle_a_la_taille_du_message():
    vue = _vue()
    court = vue.add_message("Bonjour", True, 1764200000)
    long_ = vue.add_message("Oui, je suis devant la porte 3. " * 12, False, 1764200000)
    _attendre()
    fil = court._rangee.width()
    assert court.width() < 0.3 * fil, (court.width(), fil)          # un bonjour reste petit
    assert 0.75 * fil <= long_.width() <= 0.8 * fil + 1              # plafond : 80 % du fil
    assert long_.contenu.height() > 2 * long_.contenu.fontMetrics().lineSpacing()   # il passe à la ligne
    # Le fil s'élargit : la bulle courte ne bouge pas, la longue suit.
    avant = court.width()
    vue.resize(1300, 600)
    _attendre()
    assert court.width() == avant and long_.width() > 0.75 * 1000
    # « ✓✓ lu » allonge le pied : la bulle s'ajuste.
    court.maj_statut(lu=True)
    assert court.width() >= avant


def test_media_dans_un_conteneur_a_sa_taille():
    from nkul.core.transfer.manager import OFFERT
    vue = _vue(1200)
    m = NS(name="photo.jpg", mime="image/jpeg", size=1000, thumbnail=b"", dangerous=False,
           nature="", duree_s=0.0, created_at=0, sha256="x")
    t = NS(manifest=m, state=OFFERT, direction="in", path=None, progress=0.0, eta=lambda: 0,
           started_at=0, lu_a=0, transfer_id="t1")
    bulle = vue.add_media(t, False)
    _attendre()
    assert bulle.width() <= 330 < 0.5 * 1200


def test_icones_et_bouton_d_appel_unique():
    from nkul.ui.qt.widgets import Composer
    c = Composer()
    for bouton, nom in ((c.clip, "trombone"), (c.button, "envoyer"), (c.bouton_vocal, "micro"),
                        (c.bouton_video, "camera"), (c.bouton_emoji, "emoji")):
        assert bouton.text() == "" and not bouton.icon().isNull(), nom
        assert bouton.nom_icone == nom and bouton.toolTip() and bouton.accessibleName()


def test_changement_de_theme_redessine_les_icones():
    from nkul.ui.qt import theme
    from nkul.ui.qt.widgets import Composer
    c = Composer()
    avant = c.clip.icon().pixmap(20, 20).toImage()
    try:
        theme.appliquer_theme("sombre", APP)
        assert c.clip.icon().pixmap(20, 20).toImage() != avant
    finally:
        theme.appliquer_theme("clair", APP)


def test_types_de_pieces_jointes_et_envoi_multiple(tmp_path, monkeypatch):
    from nkul.ui.qt import pieces_jointes
    from nkul.ui.qt.widgets import Composer
    c = Composer()
    c.show()
    menu = pieces_jointes.MenuPiecesJointes(c)
    libelles = [t.accessibleName() for t in menu.tuiles]
    assert libelles[:4] == ["Document", "Photos et vidéos", "Audio", "Autre fichier"]
    assert "Message vidéo" in libelles and "Message vocal" in libelles
    menu.close()

    fichiers = []
    for nom in ("a.pdf", "b.jpg", "c.mp3"):
        (tmp_path / nom).write_bytes(b"x" * 100)
        fichiers.append(str(tmp_path / nom))
    demandes = []

    def faux_selecteur(parent, titre, dossier, filtre):
        demandes.append(filtre)
        return fichiers, ""
    from PyQt5.QtWidgets import QFileDialog
    monkeypatch.setattr(QFileDialog, "getOpenFileNames", staticmethod(faux_selecteur))
    recus = []
    c.attach_liste.connect(recus.append)
    c._sur_type_choisi("document")
    assert "*.pdf" in demandes[0] and "*.docx" in demandes[0]
    dialogue = c._dialogue_pieces
    assert dialogue.liste.count() == 3 and dialogue.bouton_envoyer.text() == "Envoyer les 3"
    dialogue.liste.setCurrentRow(1)
    dialogue._retirer()
    assert dialogue.bouton_envoyer.text() == "Envoyer les 2"
    dialogue._valider()
    assert recus == [[fichiers[0], fichiers[2]]]

    video = []
    c.video.connect(lambda: video.append(1))
    c._sur_type_choisi("video_message")
    assert video == [1]


def test_suggestions_d_orthographe_au_dessus_du_champ(tmp_path):
    pytest.importorskip("spellchecker")
    from nkul.ui.qt.orthographe import Correcteur
    from nkul.ui.qt.widgets import Composer
    correcteur = Correcteur(("fr", "en"), tmp_path / "d.txt")
    correcteur.charger(en_arriere_plan=False)
    c = Composer()
    c.show()
    c.activer_orthographe(correcteur)
    c.field.setPlainText("Le camoin est arrivé ")
    curseur = c.field.textCursor()
    curseur.movePosition(curseur.End)
    c.field.setTextCursor(curseur)
    c._maj_suggestions()
    assert c.bande.isVisible()
    puces = [b.text() for b in c.bande.findChildren(QPushButton)]
    assert "camion" in puces and "Ajouter au dictionnaire" in puces
    c.remplacer("camion")
    assert c.field.toPlainText() == "Le camion est arrivé "
    assert not c.bande.isVisible()
    # Mot en cours de frappe : pas de suggestion tant qu'il n'est pas achevé.
    c.field.setPlainText("Le camoin")
    curseur = c.field.textCursor()
    curseur.movePosition(curseur.End)
    c.field.setTextCursor(curseur)
    c._maj_suggestions()
    assert not c.bande.isVisible()


def test_correcteur_absent_se_signale(tmp_path):
    from nkul.ui.qt.orthographe import Correcteur
    from nkul.ui.qt.widgets import Composer
    correcteur = Correcteur(("fr",), tmp_path / "d.txt")
    correcteur.erreur = "Correcteur indisponible : No module named 'spellchecker'"
    c = Composer()
    c.show()
    c.activer_orthographe(correcteur)
    assert c.bande.isVisible()
    from PyQt5.QtWidgets import QLabel
    assert any("pyspellchecker" in l.text() for l in c.bande.findChildren(QLabel))
    c._fermer_erreur()
    assert not c.bande.isVisible()


def test_champ_grandit_avec_le_message():
    from nkul.ui.qt.widgets import Composer
    c = Composer()
    c.resize(700, 120)
    c.show()
    _attendre()
    une = c.field.height()
    c.field.setPlainText("ligne\n" * 3 + "fin")
    _attendre()
    quatre = c.field.height()
    c.field.setPlainText("ligne\n" * 20)
    _attendre()
    assert une < quatre < c.field.height() <= 6 * c.field.fontMetrics().lineSpacing() + 20
