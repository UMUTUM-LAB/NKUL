"""Correctifs 17.8 : rapport de bugs de l'auteur (son, langue, réglages, lecteur, plantages)."""
import os
import time

import numpy as np
import pytest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from nkul.core.media.devices import ECHANTILLONS_TRAME, FREQUENCE  # noqa: E402


class SourceSynthetique:
    """Micro simulé : livre son signal par trames de 20 ms, à la cadence réelle."""

    def __init__(self, signal):
        self.signal = np.clip(signal, -1, 1)
        self.actif = False

    def demarrer(self, rappel):
        import threading
        self.actif = True

        def boucle():
            pcm = (self.signal * 32767).astype("<i2")
            for i in range(0, len(pcm) - ECHANTILLONS_TRAME + 1, ECHANTILLONS_TRAME):
                if not self.actif:
                    return
                rappel(pcm[i:i + ECHANTILLONS_TRAME].tobytes())
                time.sleep(0.004)
        threading.Thread(target=boucle, daemon=True).start()

    def arreter(self):
        self.actif = False


def voix(n, niveau=0.2):
    t = np.arange(n) / FREQUENCE
    ph = 2 * np.pi * np.cumsum(140 + 30 * np.sin(2 * np.pi * 0.7 * t)) / FREQUENCE
    s = sum(np.sin(k * ph) / k for k in range(1, 15))
    return s / np.max(np.abs(s)) * (np.sin(2 * np.pi * 3 * t) > -0.2) * niveau


@pytest.fixture(scope="module")
def app():
    from PyQt5.QtWidgets import QApplication
    return QApplication.instance() or QApplication([])


def _attendre(app, condition, delai=6.0):
    fin = time.monotonic() + delai
    while time.monotonic() < fin and not condition():
        app.processEvents()
        time.sleep(0.01)
    return condition()


# ============================================================ bug 1 : le son

def test_souffle_non_amplifie_et_voix_intacte(tmp_path):
    from nkul.core.media.messages_media import EnregistreurVocal, decoder_son
    from nkul.core.media.traitement import GainAutomatique
    # 17.17.1 : le gain d'un micro est retenu d'un enregistrement à l'autre ;
    # on part ici d'un micro jamais réglé, comme à la première utilisation.
    GainAutomatique.retenus.clear()

    class Direct:
        def __init__(self, s): self.s = s
        def demarrer(self, rappel):
            pcm = (np.clip(self.s, -1, 1) * 32767).astype("<i2")
            for i in range(0, len(pcm) - ECHANTILLONS_TRAME + 1, ECHANTILLONS_TRAME):
                rappel(pcm[i:i + ECHANTILLONS_TRAME].tobytes())
        def arreter(self): pass

    def niveaux(signal):
        e = EnregistreurVocal(tmp_path / f"{id(signal)}.ogg", source=Direct(signal))
        e.demarrer(); e.arreter()
        x = decoder_son(e.chemin).astype(float) / 32768
        return [20 * np.log10(np.sqrt(np.mean(x[i:i + FREQUENCE] ** 2)) + 1e-9)
                for i in range(0, len(x) - FREQUENCE + 1, FREQUENCE)]

    rng = np.random.default_rng(0)
    souffle = rng.standard_normal(6 * FREQUENCE) * 10 ** (-60 / 20)
    assert max(niveaux(souffle)) <= -58          # le souffle n'est jamais remonté
    parole = voix(6 * FREQUENCE) + souffle
    assert min(niveaux(parole)[1:]) > -30        # la voix passe


def test_micro_redecoupe_et_reechantillonne():
    from nkul.core.media.peripheriques import Reechantillonneur, SourceMicro
    micro = SourceMicro()
    micro.canaux, micro.frequence_reelle = 2, 48_000
    micro._conv = Reechantillonneur(48_000, FREQUENCE)
    t = np.arange(96_000) / 48_000
    stereo = np.repeat((np.sin(2 * np.pi * 440 * t) * 10_000).astype("<i2"), 2)
    trames, i, rng = [], 0, np.random.default_rng(1)
    while i < len(stereo):
        n = int(rng.integers(50, 3000)) * 2               # paquets de taille quelconque
        micro.recevoir(stereo[i:i + n].tobytes(), trames.append)
        i += n
    assert len(trames) == 100 and {len(x) for x in trames} == {ECHANTILLONS_TRAME * 2}
    y = np.frombuffer(b"".join(trames), "<i2").astype(float)
    f = np.fft.rfftfreq(len(y), 1 / FREQUENCE)
    assert abs(f[np.argmax(np.abs(np.fft.rfft(y)))] - 440) < 2


def test_enregistrement_signale_un_micro_muet(app, tmp_path):
    from nkul.ui.qt.messages_ui import EnregistrementDialog
    souffle = np.random.default_rng(2).standard_normal(4 * FREQUENCE) * 10 ** (-70 / 20)
    d = EnregistrementDialog("bob", tmp_path / "a.ogg", sources={"micro": SourceSynthetique(souffle)})
    d.spectre.DELAI_MUET_S = 0.5
    assert _attendre(app, lambda: d.spectre.muet)
    assert "ne capte presque rien" in d.erreur.text()
    d._annuler()

    d = EnregistrementDialog("bob", tmp_path / "b.ogg", sources={"micro": SourceSynthetique(voix(4 * FREQUENCE))})
    d.spectre.DELAI_MUET_S = 0.5
    assert _attendre(app, lambda: max(d.spectre.valeurs) > 0.5)
    time.sleep(0.6); app.processEvents()
    assert not d.spectre.muet and "ne capte" not in d.erreur.text()
    d._annuler()


# ================================================== bugs 2 et 3 : langue, réglages

def _noyau(tmp_path, port):
    import asyncio
    from nkul.core.kernel import ConfigManager, Kernel
    config = ConfigManager({"network": {"dht_port": port, "transport_port": port + 1000,
                                        "transport_host": "127.0.0.1", "enable_dht": False,
                                        "enable_lan_discovery": False, "enable_ipfs_discovery": False,
                                        "stun_servers": []},
                            "ipfs": {"enabled": False}, "security": {"pow_difficulty": 1}})
    kernel = Kernel(config, tmp_path / "n")
    boucle = asyncio.new_event_loop()
    asyncio.set_event_loop(boucle)
    rapport = boucle.run_until_complete(kernel.boot("phrase-secrete-de-test"))
    return kernel, rapport, boucle


@pytest.mark.parametrize("depart", ["fr", "en"])
def test_retour_au_francais_menus_compris(app, tmp_path, depart):
    """FR → EN → FR (ou démarrage en anglais → FR) : la barre de menus revient au français."""
    from nkul.ui.qt import langue
    from nkul.ui.qt.main_window import MainWindow
    from nkul.ui.qt.settings import SettingsDialog
    from PyQt5.QtWidgets import QMenu
    kernel, rapport, boucle = _noyau(tmp_path, 18894 if depart == "fr" else 18896)
    try:
        langue.definir_langue(depart)
        kernel.config.set("ui.langue", depart)
        f = MainWindow(kernel, "phrase-secrete-de-test", rapport)
        f.show(); app.processEvents()

        def choisir(code):
            d = SettingsDialog(kernel, f); d.show(); app.processEvents()
            d.langue_choix.setCurrentIndex(d.langue_choix.findData(code))
            d._appliquer(); d.accept(); app.processEvents()

        if depart == "fr":
            choisir("en")
            assert "&File" in [a.text() for a in f.menuBar().actions()]
        choisir("fr")
        barre = [a.text() for a in f.menuBar().actions()]
        assert barre[:4] == ["&Fichier", "&Correspondants", "&Outils", "&Affichage"], barre
        textes = {a.text() for m in f.menuBar().findChildren(QMenu) for a in m.actions()}
        assert "Réglages…" in textes and "Settings…" not in textes
        f.close()
    finally:
        langue.definir_langue("fr")
        boucle.run_until_complete(kernel.shutdown())
        boucle.close()


def test_reglages_sans_defilement_de_cote(app, tmp_path):
    """Toutes les pages tiennent en largeur ; les sept langues du correcteur sont visibles."""
    from PyQt5.QtWidgets import QScrollArea
    from nkul.ui.qt.settings import SettingsDialog
    kernel, _r, boucle = _noyau(tmp_path, 18898)
    try:
        d = SettingsDialog(kernel); d.show(); app.processEvents()
        for i in range(d.onglets.count()):
            zone = d.onglets.widget(i)
            assert zone.widget().minimumSizeHint().width() <= zone.viewport().width(), d.onglets.tabText(i)
        for case in d.langues_ortho.values():
            d.onglets.setCurrentIndex(d.onglets.count() - 1); app.processEvents()
            coin = case.mapTo(d.onglets.currentWidget().widget(), case.rect().topRight())
            assert coin.x() <= d.onglets.currentWidget().viewport().width(), case.text()
        d.close()
    finally:
        boucle.run_until_complete(kernel.shutdown())
        boucle.close()


# ============================================================ bug 5 : lecteur vidéo

class SortieMuette:
    """Pas de carte son sur la machine d'essai : une horloge qui consomme le son."""

    def __init__(self):
        self._flux = None
        self.lu = 0

    def demarrer(self, fournir):
        import threading
        self._flux = True

        def boucle():
            while self._flux:
                self.lu += len(fournir(960))
                time.sleep(0.02)
        threading.Thread(target=boucle, daemon=True).start()

    def arreter(self):
        self._flux = None


def _video(chemin, secondes=3.0, son=True, largeur=640, hauteur=360):
    av = pytest.importorskip("av")
    c = av.open(str(chemin), "w")
    v = c.add_stream("libx264", rate=25)
    v.width, v.height, v.pix_fmt = largeur, hauteur, "yuv420p"
    v.options = {"preset": "ultrafast"}
    a = None
    if son:
        a = c.add_stream("aac", rate=48000)
        a.layout = "mono"
    for i in range(int(secondes * 25)):
        img = np.zeros((hauteur, largeur, 3), np.uint8)
        img[:, : (i * 8) % largeur] = (0, 0, 220)
        f = av.VideoFrame.from_ndarray(img, format="bgr24"); f.pts = i
        for p in v.encode(f):
            c.mux(p)
        if a is not None and i % 25 == 0:
            s = (np.sin(2 * np.pi * 440 * np.arange(48000) / 48000) * 0.2).astype(np.float32)
            af = av.AudioFrame.from_ndarray(s.reshape(1, -1), format="flt", layout="mono")
            af.sample_rate, af.pts = 48000, (i // 25) * 48000
            for p in a.encode(af):
                c.mux(p)
    for flux in [v] + ([a] if a else []):
        for p in flux.encode(None):
            c.mux(p)
    c.close()
    return chemin


def test_video_s_ouvre_sans_tout_decoder_et_s_arrete_a_l_echap(app, tmp_path):
    from nkul.ui.qt.lecteur import LecteurVideo
    chemin = _video(tmp_path / "v.mp4", secondes=20)
    sortie = SortieMuette()
    t0 = time.perf_counter()
    lecteur = LecteurVideo(chemin, sortie=sortie)
    lecteur.show()
    ouverture = time.perf_counter() - t0
    assert ouverture < 1.0, f"fenêtre ouverte en {ouverture:.2f} s"
    assert lecteur.lecture.disponible < 20 * 48000, "la bande son n'est pas décodée d'avance en entier"
    assert _attendre(app, lambda: lecteur.images_affichees >= 10)
    fils = list(lecteur._fils)
    lecteur.reject()                                   # Échap : pas de closeEvent
    app.processEvents()
    for fil in fils:
        fil.join(timeout=2.0)
    assert not any(f.is_alive() for f in fils), "les fils de décodage s'arrêtent"
    assert sortie._flux is None, "le son s'arrête"


def test_video_sans_son_et_fichier_tronque(app, tmp_path):
    from nkul.ui.qt.lecteur import LecteurVideo
    muet = _video(tmp_path / "muet.mp4", secondes=2, son=False)
    lecteur = LecteurVideo(muet, sortie=SortieMuette())
    lecteur.show()
    assert _attendre(app, lambda: lecteur.images_affichees >= 5)
    lecteur.close()

    entier = _video(tmp_path / "entier.mp4", secondes=2).read_bytes()
    tronque = tmp_path / "tronque.mp4"
    tronque.write_bytes(entier[: len(entier) // 3])        # téléchargement interrompu
    lecteur = LecteurVideo(tronque, sortie=SortieMuette())
    lecteur.show()
    assert _attendre(app, lambda: "impossible" in lecteur.ecran.text().lower()
                     or lecteur.images_affichees > 0, delai=5)
    lecteur.close()


def test_visionneuse_arrete_la_video_a_l_echap(app, tmp_path):
    from nkul.ui.qt.visionneuse import Visionneuse
    chemin = _video(tmp_path / "film.mp4", secondes=10)
    v = Visionneuse(chemin)
    v.show()
    assert _attendre(app, lambda: getattr(v.lecteur, "images_affichees", 0) >= 3)
    fils = list(v.lecteur._fils)
    v.reject()
    app.processEvents()
    for fil in fils:
        fil.join(timeout=2.0)
    assert not any(f.is_alive() for f in fils)


# ================================================================ NB : bulles d'aide

@pytest.mark.parametrize("nom", ["clair", "sombre", "kente", "contraste"])
def test_bulle_lisible_meme_sur_un_widget_style(app, nom):
    """La bulle d'une étiquette stylée localement garde les couleurs du thème."""
    from PyQt5.QtCore import QEvent
    from PyQt5.QtGui import QHelpEvent
    from PyQt5.QtWidgets import QLabel, QToolTip
    from nkul.ui.qt import theme
    theme.appliquer_theme(nom, app)
    C = theme.C
    etiquette = QLabel("stylée")
    etiquette.setStyleSheet(f"color: {C['slate']}; background: transparent;")
    etiquette.setToolTip("Bulle à lire")
    etiquette.show(); app.processEvents()
    app.sendEvent(etiquette, QHelpEvent(QEvent.ToolTip, etiquette.rect().center(),
                                        etiquette.mapToGlobal(etiquette.rect().center())))
    app.processEvents()
    bulles = [t for t in app.topLevelWidgets()
              if t.metaObject().className() == "QTipLabel" and t.isVisible()]
    assert bulles
    image = bulles[0].grab().toImage()
    fond = image.pixelColor(2, 2).name().upper()
    assert fond == C["ink"].upper(), f"fond {fond} au lieu de {C['ink']}"
    texte = bulles[0].palette().color(bulles[0].foregroundRole()).name().upper()
    assert theme.contraste(texte, fond) >= 4.5
    QToolTip.hideText(); etiquette.close()
    theme.appliquer_theme("clair", app)


# ======================================================= la voix d'abord (17.9)

def test_la_video_cede_quand_la_voix_manque_de_processeur():
    """Voix lente (> 5 ms par trame) : moins d'images, pas d'amélioration, puis résolution réduite."""
    import asyncio
    from types import SimpleNamespace
    from nkul.core.media.flow import RateController
    from nkul.core.media.pipeline import VideoPipeline

    session = SimpleNamespace(debit=RateController(debit_initial=2_800_000), codecs_distants=["v2", "vp9"],
                              on_image_cle=None, demander_image_cle=lambda: True)
    voix = SimpleNamespace(duree_trame_ms=1.0)
    video = VideoPipeline(session, asyncio.new_event_loop(), source=object(), voix=voix,
                          reglages={"resolution_max": "720p"})
    assert video._evaluer_pression() is False
    voix.duree_trame_ms = 7.0                               # appel vidéo, processeur saturé
    assert video._evaluer_pression() is True
    plafond = session.debit.largeur_max
    video._encodeur = SimpleNamespace(largeur=854)          # on encode réellement en 480p
    video._pression_depuis -= 4                             # la pression dure
    video._evaluer_pression()
    assert session.debit.largeur_max == 640, "un cran SOUS la résolution réellement encodée"
    assert session.debit.largeur_max < plafond
    voix.duree_trame_ms = 4.0                               # entre les deux seuils : on reste prudent
    assert video._evaluer_pression() is True
    voix.duree_trame_ms = 2.0
    assert video._evaluer_pression() is False
    video._aise_depuis -= 11
    video._cede_depuis -= 11
    video._evaluer_pression()
    assert session.debit.largeur_max == 854, "l'aisance revenue, la résolution remonte d'un cran"
    video._cede_depuis -= 11
    video._evaluer_pression()
    assert session.debit.largeur_max == 1280, "puis d'un autre, jusqu'au plafond réglé"
    video._cede_depuis -= 11
    video._evaluer_pression()
    assert session.debit.largeur_max == 1280, "jamais au-delà du plafond des réglages (720p)"
