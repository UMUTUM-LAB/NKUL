"""
tests/integration/test_correctifs_17172.py — Rapport du 28/11 :

  « J'ai essayé d'enregistrer une musique qui passe sur un autre appareil pour
    juger de la qualité du son. Il est vraiment mauvais ! »
  « Rends la barre latérale ajustable en largeur. »

Trois défauts mesurés :
  1. repliement : le micro (48 kHz) était ramené à 16 kHz SANS filtrer les
     aigus — un son de 10 kHz ressortait en fausse note à 6 kHz, à −13,5 dB ;
  2. le canal d'un réseau de micros changeait à chaque paquet : des clics ;
  3. la chaîne de la voix écrase une note tenue (−20 dB sur un accord).

    pytest tests/integration/test_correctifs_17172.py -v
"""

from __future__ import annotations

import os
import sys
from pathlib import Path

import numpy as np
import pytest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from nkul.core.media.peripheriques import Reechantillonneur, SelecteurCanal, SourceMicro  # noqa: E402


def _db(x):
    return 20 * np.log10(np.sqrt(np.mean(np.asarray(x, float) ** 2)) + 1e-12)


def _passer(depuis, f, secondes=1.0):
    t = np.arange(int(depuis * secondes)) / depuis
    s = 0.3 * np.sin(2 * np.pi * f * t)
    r = Reechantillonneur(depuis, 16_000)
    pas = depuis // 50
    sortie = np.concatenate([r.convertir(s[i:i + pas]) for i in range(0, len(s), pas)])
    return _db(sortie[2000:]) - _db(s)


@pytest.mark.parametrize("depuis", [48_000, 44_100, 32_000])
def test_aucun_repliement_des_aigus(depuis):
    # Avant : 10 kHz → −3 dB (repliés à 6 kHz). Désormais, hors bande : silence.
    for f in (9_000, 10_000, 14_000, 20_000):
        if f < depuis / 2:
            assert _passer(depuis, f) < -55, f
    # La bande utile, elle, passe intacte.
    for f in (200, 1_000, 3_000, 5_000):
        assert abs(_passer(depuis, f)) < 0.5, f


def test_canal_stable_sans_clics():
    sel = SelecteurCanal()
    rng = np.random.default_rng(3)
    canaux = []
    for i in range(200):
        # Deux micros presque aussi forts, qui se dépassent tour à tour.
        bloc = np.stack([rng.normal(0, 1000 + (50 if i % 2 else -50), 960),
                         rng.normal(0, 1000, 960)], axis=1)
        sel.choisir(bloc)
        canaux.append(sel.canal)
    assert len(set(canaux)) == 1                 # avant : un changement (un clic) par paquet
    # Un canal VRAIMENT plus fort (l'autre micro du réseau capte mieux) est retenu en 1/4 s.
    avant = sel.canal
    for _ in range(15):
        bloc = np.zeros((960, 2))
        bloc[:, 1 - avant] = rng.normal(0, 8000, 960)
        bloc[:, avant] = rng.normal(0, 500, 960)
        sel.choisir(bloc)
    assert sel.canal == 1 - avant


def test_source_a_48_khz_pour_la_musique():
    src = SourceMicro(None, frequence=48_000)
    src._conv, src.canaux = Reechantillonneur(48_000, 48_000), 1
    trames = []
    src.recevoir(np.zeros(4800, np.int16).tobytes(), trames.append)
    assert len(trames) == 5 and all(len(t) == 960 * 2 for t in trames)


class _Source:
    def __init__(self, frequence):
        self.echantillonnage, self.peripherique = frequence, "micro"

    def demarrer(self, rappel):
        self.rappel = rappel

    def arreter(self):
        pass


def _accord(frequence, secondes=5.0):
    t = np.arange(int(frequence * secondes)) / frequence
    s = sum(np.sin(2 * np.pi * f * t) for f in (220, 277.2, 329.6, 440, 554.4, 659.3))
    if frequence >= 32_000:
        s = s + 0.5 * np.sin(2 * np.pi * 12_000 * t)
    return (s / np.max(np.abs(s)) * 0.3 * 32767).astype("<i2").tobytes()


@pytest.mark.parametrize("musique", [False, True])
def test_enregistrement_musique_fidele(tmp_path, musique):
    pytest.importorskip("av")
    from nkul.core.media.messages_media import EnregistreurVocal, decoder_son
    src = _Source(48_000 if musique else 16_000)
    bruts = []
    enreg = EnregistreurVocal(tmp_path / "m.ogg", source=src, musique=musique, on_brut=bruts.append)
    enreg.demarrer()
    pcm, taille = _accord(src.echantillonnage), src.echantillonnage // 50 * 2
    for i in range(0, len(pcm) - taille + 1, taille):
        src.rappel(pcm[i:i + taille])
    duree = enreg.arreter()
    assert abs(duree - 5.0) < 0.1
    # La jauge et le spectre reçoivent toujours des trames de 20 ms à 16 kHz.
    assert bruts and all(len(b) == 640 for b in bruts)
    son = decoder_son(tmp_path / "m.ogg", 48_000) / 32768
    niveaux = [_db(son[s * 48_000:(s + 1) * 48_000]) for s in range(1, 4)]
    spectre = np.abs(np.fft.rfft(son[48_000:96_000]))
    aigus = 20 * np.log10(spectre[11_900:12_100].max() / spectre.max())
    if musique:
        assert all(n > -24 for n in niveaux), niveaux        # l'accord garde son niveau (−21 dB)
        assert aigus > -15                                     # et ses aigus (12 kHz)
    else:
        # Mode voix (16 kHz) : l'accord n'est plus écrasé (17.17.3 : amplification seule),
        # mais rien au-dessus de 8 kHz — d'où le mode « Musique ».
        assert all(n > -26 for n in niveaux), niveaux
        assert aigus < -40


def test_choix_voix_ou_musique_dans_la_fenetre(tmp_path):
    from PyQt5.QtWidgets import QApplication
    from nkul.core.kernel import ConfigManager
    from nkul.ui.qt.messages_ui import EnregistrementDialog
    app = QApplication.instance() or QApplication([])
    config = ConfigManager({"messages": {"son": "musique"}})
    config.save = lambda: True
    src = _Source(16_000)
    d = EnregistrementDialog("Bob", tmp_path / "v.ogg", sources={"micro": src}, config=config)
    assert d.choix_son.currentData() == "musique" and d.enregistreur.musique
    d.choix_son.setCurrentIndex(d.choix_son.findData("voix"))
    app.processEvents()
    assert config.get("messages.son") == "voix" and not d.enregistreur.musique
    d._annuler() if hasattr(d, "_annuler") else d.reject()


@pytest.mark.asyncio
async def test_barre_laterale_ajustable_et_retenue(tmp_path):
    import tempfile
    sys.path.insert(0, str(Path(__file__).resolve().parent))
    from PyQt5.QtWidgets import QApplication
    from test_gui import PASS, make_app
    from nkul.core.kernel import ConfigManager, Kernel
    from nkul.ui.qt.main_window import MainWindow
    app = make_app()  # noqa: F841 - gardée vivante pendant le test
    config = ConfigManager({"network": {"dht_port": 18990, "transport_port": 19990,
                                        "transport_host": "127.0.0.1", "enable_dht": False,
                                        "enable_lan_discovery": False, "enable_ipfs_discovery": False,
                                        "stun_servers": []}, "ipfs": {"enabled": False}})
    k = Kernel(config, Path(tempfile.mkdtemp()))
    rapport = await k.boot(PASS)

    async def _rien(self):
        pass
    MainWindow._verifier_composants = _rien
    w = MainWindow(k, PASS, rapport)
    w.resize(1280, 800)
    w.show()
    QApplication.processEvents()
    assert w.barre_laterale.width() == 320 and w.barre_laterale.maximumWidth() > 320  # plus de largeur fixe
    w.separation.setSizes([460, 820])
    QApplication.processEvents()
    assert w.barre_laterale.width() == 460
    w._enregistrer_largeur_liste()
    assert k.config.get("ui.largeur_liste") == 460
    # Bornée : ni écrasée, ni envahissante.
    w.separation.setSizes([2000, 100])
    QApplication.processEvents()
    assert w.barre_laterale.width() <= w.LISTE_MAX
    # Une nouvelle fenêtre reprend la largeur retenue.
    w2 = MainWindow(k, PASS, rapport)
    w2.resize(1280, 800)
    w2.show()
    QApplication.processEvents()
    assert w2.barre_laterale.width() == 460
    for f in (w, w2):
        f._closing = True
        f.hide()
    await k.shutdown()
