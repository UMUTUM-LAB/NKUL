"""
tests/integration/test_interface.py — Lecteur intégré, correcteur, emojis,
langues (lot 5, 17.6).

    pytest tests/integration/test_interface.py -v
"""

from __future__ import annotations

import os
import struct
import sys
import zlib
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
pytest.importorskip("PyQt5")

from PyQt5.QtWidgets import QApplication  # noqa: E402

APP = QApplication.instance() or QApplication([])


def _png(chemin: Path, largeur: int, hauteur: int, vraie: bool = True) -> Path:
    """Un PNG minimal. vraie=False : en-tête annonçant des dimensions énormes, sans données."""
    def bloc(nom, donnees):
        return struct.pack(">I", len(donnees)) + nom + donnees + \
            struct.pack(">I", zlib.crc32(nom + donnees) & 0xFFFFFFFF)
    ihdr = struct.pack(">IIBBBBB", largeur, hauteur, 8, 2, 0, 0, 0)
    corps = b"".join(b"\x00" + b"\x10\x80\xc0" * largeur for _ in range(hauteur)) if vraie else b""
    chemin.write_bytes(b"\x89PNG\r\n\x1a\n" + bloc(b"IHDR", ihdr) +
                       bloc(b"IDAT", zlib.compress(corps)) + bloc(b"IEND", b""))
    return chemin


# ================================================================ visionneuse

def test_genre_deduit_du_contenu(tmp_path):
    from nkul.ui.qt.visionneuse import genre
    assert genre(_png(tmp_path / "photo.png", 8, 8)) == "image"
    faux = tmp_path / "photo.jpg"
    faux.write_bytes(b"MZ\x90\x00" + b"\x00" * 200)            # exécutable renommé
    assert genre(faux) is None
    texte = tmp_path / "notes.txt"
    texte.write_text("Réunion à Douala — ordre du jour\n", encoding="utf-8")
    assert genre(texte) == "texte"
    binaire = tmp_path / "donnees.txt"
    binaire.write_bytes(b"abc\x00\x01\x02")
    assert genre(binaire) is None


def test_image_affichee_zoom_rotation(tmp_path):
    from nkul.ui.qt.visionneuse import Visionneuse
    v = Visionneuse(_png(tmp_path / "a.png", 400, 200))
    v.resize(900, 700)
    v.show()
    APP.processEvents()
    assert v.image is not None and v.toile.pixmap() is not None
    v.zoomer(1.25)
    assert not v.ajuste and abs(v.zoom - 1.25) < 0.01
    largeur = v.toile.pixmap().width()
    v.tourner()
    assert v.toile.pixmap().height() == largeur, "un quart de tour échange les dimensions"
    v.close()


def test_bombe_d_image_refusee(tmp_path):
    from nkul.ui.qt.visionneuse import Visionneuse
    v = Visionneuse(_png(tmp_path / "bombe.png", 30000, 30000, vraie=False))
    assert v.image is None and "trop grande" in v.message.text()
    v.close()


def test_pdf_pages(tmp_path):
    pytest.importorskip("pypdfium2")
    reportlab = pytest.importorskip("reportlab.pdfgen.canvas")
    chemin = tmp_path / "rapport.pdf"
    toile = reportlab.Canvas(str(chemin))
    for n in range(3):
        toile.drawString(100, 750, f"Page {n + 1}")
        toile.showPage()
    toile.save()
    from nkul.ui.qt.visionneuse import Visionneuse
    v = Visionneuse(chemin)
    v.resize(800, 900)
    v.show()
    APP.processEvents()
    assert v.pdf.pages == 3 and v.total.text() == "/ 3"
    v.aller_page(2)
    assert v.page == 2 and v.numero.value() == 3
    v.aller_page(9)
    assert v.page == 2
    image = v.pdf.rendre(0, 1.0)
    assert image.width() > 500 and not image.isNull()
    v.close()


def test_pdf_corrompu(tmp_path):
    pytest.importorskip("pypdfium2")
    chemin = tmp_path / "faux.pdf"
    chemin.write_bytes(b"%PDF-1.7\n" + os.urandom(2000))
    from nkul.ui.qt.visionneuse import Visionneuse
    v = Visionneuse(chemin)
    assert v.pdf is None and v.message.text(), "message d'erreur, pas de plantage"
    v.close()


def test_texte(tmp_path):
    from nkul.ui.qt.visionneuse import Visionneuse
    chemin = tmp_path / "lisez-moi.md"
    chemin.write_text("# Titre\n<script>alert(1)</script>\n", encoding="utf-8")
    v = Visionneuse(chemin)
    assert "<script>" in v.contenu.toPlainText(), "affiché tel quel, jamais interprété"
    v.close()


# ================================================================ orthographe

def test_correcteur_francais_anglais(tmp_path):
    pytest.importorskip("spellchecker")
    from nkul.ui.qt.orthographe import Correcteur
    c = Correcteur(("fr", "en"), tmp_path / "dico.txt")
    c.charger(en_arriere_plan=False)
    texte = ("La reunoin d'aujourd'hui est à Douala, see you tomorow. "
             "Lien https://exemple.cm et /appel bob, peut-être, l'école, NKUL, qu'il, rapport.pdf")
    fautes = [m for _d, _l, m in c.fautes(texte)]
    assert fautes == ["reunoin", "tomorow"], fautes
    assert c.suggestions("reunoin")[0] == "réunion"
    assert c.suggestions("tomorow")[0] == "tomorrow"
    assert c.suggestions("Reunoin")[0] == "Réunion"
    c.ajouter("Metsiemerie")
    c.ajouter("ndolè")
    assert c.est_correct("ndolè")
    relu = Correcteur(("fr",), tmp_path / "dico.txt")
    relu.charger(en_arriere_plan=False)
    assert relu.est_correct("ndolè"), "le dictionnaire personnel est conservé"


def test_surligneur_dans_le_champ_de_saisie(tmp_path):
    pytest.importorskip("spellchecker")
    from nkul.ui.qt.orthographe import Correcteur
    from nkul.ui.qt.widgets import Composer
    c = Correcteur(("fr",), tmp_path / "d.txt")
    c.charger(en_arriere_plan=False)
    champ = Composer()
    champ.activer_orthographe(c)
    champ.field.setPlainText("Une reunoin demain")
    APP.processEvents()
    formats = champ.field.document().firstBlock().layout().formats()
    soulignes = [(f.start, f.length) for f in formats if f.format.underlineStyle()]
    assert soulignes == [(4, 7)]
    champ.activer_orthographe(c, actif=False)
    APP.processEvents()
    assert not [f for f in champ.field.document().firstBlock().layout().formats()
                if f.format.underlineStyle()]


# ================================================================ emojis

def test_emojis_recherche_et_recents():
    from nkul.core.kernel import ConfigManager
    from nkul.ui.qt.emojis import SelecteurEmoji, chercher
    assert "🇨🇲" in chercher("cameroun")
    assert "😂" in chercher("mdr")
    assert "❤️" in chercher("cœur") or "❤️" in chercher("coeur")
    assert "🙏" in chercher("merci")
    config = ConfigManager({})
    choisis = []
    s = SelecteurEmoji(config)
    s.choisi.connect(choisis.append)
    s._choisir("🥁")
    s2 = SelecteurEmoji(config)
    s2._choisir("😊")
    assert choisis == ["🥁"] and config.get("ui.emojis_recents")[:2] == ["😊", "🥁"]
    s2.recherche.setText("tambour")
    assert s2.onglets.tabText(0) == "🔍"


def test_composer_insere_l_emoji():
    from nkul.ui.qt.widgets import Composer
    c = Composer()
    c.field.setPlainText("Bravo ")
    c.field.moveCursor(c.field.textCursor().End)
    c._inserer_emoji("👏🏾")
    assert c.field.toPlainText() == "Bravo 👏🏾"


# ================================================================ langues

def test_traduction_au_vol_et_retour():
    from PyQt5.QtWidgets import QDialog, QLabel, QPushButton, QVBoxLayout
    from nkul.ui.qt import langue
    from nkul.ui.qt.widgets import TexteCoupable
    try:
        langue.definir_langue("en", APP)
        fenetre = QDialog()
        fenetre.setWindowTitle("Réglages de NKUL")
        mise = QVBoxLayout(fenetre)
        bouton = QPushButton("Annuler")
        etat = QLabel()
        message = TexteCoupable("Annuler")               # le message d'un correspondant
        for w in (bouton, etat, message):
            mise.addWidget(w)
        fenetre.show()
        APP.processEvents()
        assert bouton.text() == "Cancel" and fenetre.windowTitle() == "NKUL settings"
        assert message.texte_original == "Annuler" and "Cancel" not in message.text(), \
            "le contenu d'un message n'est jamais traduit"
        etat.setText("Appel avec Jean  ·  01:05")
        assert etat.text() == "Call with Jean  ·  01:05", "les textes variables par motif"
        etat.setText("Supprimer Jean de la Fontaine")
        assert etat.text() == "Supprimer Jean de la Fontaine", "un motif court n'avale pas une phrase"
        etat.setText("⚠ Consomme des données en continu.")
        assert etat.text() == "⚠ Uses data continuously."
        langue.definir_langue("fr", APP)
        assert bouton.text() == "Annuler" and fenetre.windowTitle() == "Réglages de NKUL"
        fenetre.close()
    finally:
        langue.definir_langue("fr", APP)


def test_catalogue_coherent():
    """Chaque traduction garde les mêmes parties variables que l'original."""
    import re
    from nkul.ui.qt.traductions import EN
    trou = re.compile(r"\{(\d+)\}")
    for francais, anglais in EN.items():
        assert sorted(trou.findall(francais)) == sorted(trou.findall(anglais)) or \
            set(trou.findall(anglais)) <= set(trou.findall(francais)), francais


# ================================================================ performance

def test_longue_conversation_par_pages(tmp_path):
    """2 000 messages : la conversation s'ouvre vite, l'historique vient par pages."""
    import asyncio
    import time as horloge
    from nkul.core.crypto.identity import Identity
    from nkul.core.kernel import ConfigManager, Kernel
    from nkul.ui.qt.main_window import MainWindow

    async def scenario():
        config = ConfigManager({"network": {"dht_port": 18870, "transport_port": 19870,
                                            "transport_host": "127.0.0.1", "enable_dht": False,
                                            "enable_lan_discovery": False,
                                            "enable_ipfs_discovery": False, "stun_servers": []},
                                "ipfs": {"enabled": False}, "security": {"pow_difficulty": 1}})
        kernel = Kernel(config, tmp_path / "n")
        rapport = await kernel.boot("phrase-secrete-de-test")
        ident = Identity.generate()
        peer = kernel.registry.add(ident.peer_id, endpoint="127.0.0.1:1", source="manuel")
        kernel.registry.set_alias(ident.peer_id, "bob")
        kernel._persist_peer(peer)
        base = int(horloge.time()) - 100_000
        for i in range(2000):
            kernel.messages.save(message_id=f"m{i:05d}", peer_id=peer.peer_id,
                                 direction="out" if i % 2 else "in", msg_type="text",
                                 content=f"message numéro {i}", timestamp=base + i // 3,
                                 delivered=True)
        fenetre = MainWindow(kernel, "phrase-secrete-de-test", rapport)
        fenetre.resize(1100, 760)
        fenetre.show()
        APP.processEvents()
        t0 = horloge.perf_counter()
        fenetre.open_conversation("peer", peer.peer_id)
        APP.processEvents()
        duree = horloge.perf_counter() - t0
        vue = fenetre.messages
        def contenus():
            """Les messages affichés, dans l'ordre de la mise en page."""
            from PyQt5.QtCore import Qt
            from PyQt5.QtWidgets import QVBoxLayout
            from nkul.ui.qt.widgets import TexteCoupable
            textes = []
            def parcourir(disposition):
                for i in range(disposition.count()):
                    w = disposition.itemAt(i).widget()
                    if w is None:
                        continue
                    if w.layout() is not None and not w.findChildren(TexteCoupable, options=Qt.FindDirectChildrenOnly) \
                            and isinstance(w.layout(), QVBoxLayout):
                        parcourir(w.layout())            # une page d'anciens messages
                    else:
                        textes.extend(t.texte_original for t in w.findChildren(TexteCoupable))
            parcourir(vue._layout)
            return textes
        assert len(contenus()) <= fenetre.PAGE_FIL
        assert vue.bouton_precedents.isVisible()
        assert duree < 3.0, f"ouverture en {duree:.2f} s"

        n = fenetre.PAGE_FIL                       # 40 depuis la 17.14 (60 avant)
        premiers = contenus()
        assert premiers[-1] == "message numéro 1999" and premiers[0] == f"message numéro {2000 - n}"
        vue.bouton_precedents.click()
        APP.processEvents()
        suite = contenus()
        assert len(suite) == 2 * n and suite[0] == f"message numéro {2000 - 2 * n}"
        assert suite[n - 1] == f"message numéro {1999 - n}" and suite[n] == f"message numéro {2000 - n}", \
            "ni trou ni doublon à la jonction des pages (messages de la même seconde)"
        temps_pages = []
        for _ in range(2000 // n + 2):
            if not vue.bouton_precedents.isVisible():
                break
            t0 = horloge.perf_counter()
            vue.bouton_precedents.click()
            APP.processEvents()
            temps_pages.append(horloge.perf_counter() - t0)
        print(f"ouverture {duree:.3f} s ; pages : premières {temps_pages[:3]}, dernières {temps_pages[-3:]}")
        tout = contenus()
        assert len(tout) == 2000 and not vue.bouton_precedents.isVisible()
        assert tout == [f"message numéro {i}" for i in range(2000)]
        fenetre.close()
        await kernel.shutdown()

    asyncio.run(scenario())


def test_langue_locale_par_fichier(tmp_path):
    """Une communauté ajoute une langue par un simple fichier, sans toucher au code."""
    import json
    from nkul.ui.qt import langue
    from nkul.ui.qt.traductions import CATALOGUES, LANGUES_INTERFACE
    modele = tmp_path / "langues" / "ewo.json"
    nombre = langue.exporter_modele(modele, "ewo", "Ewondo")
    corps = json.loads(modele.read_text(encoding="utf-8"))
    assert nombre > 500 and corps["traductions"]["Annuler"] == "" and corps["anglais_pour_reference"]["Annuler"] == "Cancel"
    assert langue.charger_catalogues(tmp_path / "langues") == [], "un modèle vide n'ajoute rien"
    corps["traductions"]["Annuler"] = "Kuli"
    corps["traductions"]["Appel avec {0}"] = "Nlo ai {0}"
    modele.write_text(json.dumps(corps, ensure_ascii=False), encoding="utf-8")
    try:
        assert langue.charger_catalogues(tmp_path / "langues") == ["ewo"]
        assert LANGUES_INTERFACE["ewo"] == "Ewondo"
        langue.definir_langue("ewo", APP)
        assert langue.traduire("Annuler") == "Kuli"
        assert langue.traduire("Appel avec Mbarga") == "Nlo ai Mbarga"
        assert langue.traduire("Envoyer") == "Envoyer", "non traduit : reste en français"
    finally:
        langue.definir_langue("fr", APP)
        CATALOGUES.pop("ewo", None)
        LANGUES_INTERFACE.pop("ewo", None)
