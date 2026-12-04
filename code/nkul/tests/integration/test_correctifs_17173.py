"""
tests/integration/test_correctifs_17173.py — « On a l'impression d'entendre un
robot qui parle… Pourquoi tu modifies le son au lieu de simplement
l'amplifier ? » (28/11).

Mesuré sur une voix PROPRE (sans aucun bruit), en fidélité à la voix
d'origine (rapport signal/écart, à gain près) :
    réduction de bruit + gain syllabe par syllabe (17.17.2) : 12 dB — audible ;
    amplification seule, stable (17.17.3)                     : ≈ 30 dB.

    pytest tests/integration/test_correctifs_17173.py -v
"""

from __future__ import annotations

import os
import sys
from pathlib import Path

import numpy as np
import pytest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "unit"))

from nkul.core.media.traitement import CoupeBas, GainAutomatique, TraitementVoix  # noqa: E402
from voix_synthetique import bruit_rose, parole  # noqa: E402


@pytest.fixture(autouse=True)
def _oubli():
    GainAutomatique.retenus.clear()
    yield
    GainAutomatique.retenus.clear()


def _voix(voix_db=-35, bruit_db=-90, secondes=6.0):
    v = parole(secondes, graine=7, f0=(110, 180), niveau=0.5, pauses=(0.04, 0.12))
    v = v / np.sqrt(np.mean(v[np.abs(v) > 1e-4] ** 2)) * 10 ** (voix_db / 20)
    s = v + bruit_rose(secondes, 10 ** (bruit_db / 20))
    return v, (np.clip(s, -1, 1) * 32767).astype("<i2").tobytes()


def _traiter(tv, pcm):
    return np.concatenate([np.frombuffer(tv.capter(pcm[i:i + 640]), "<i2") / 32768
                           for i in range(0, len(pcm) - 639, 640)])


def _fidelite(ref, out):
    """Rapport voix / écart en dB, au meilleur gain et au meilleur retard près."""
    n = min(len(ref), len(out))
    meilleur = -99.0
    for retard in range(0, 400, 4):
        r, o = ref[:n - retard], out[retard:n]
        a = np.dot(o, r) / np.dot(r, r)
        meilleur = max(meilleur, 10 * np.log10(np.sum((a * r) ** 2) / np.sum((o - a * r) ** 2)))
    return meilleur


def test_voix_seulement_amplifiee_et_fidele():
    voix, pcm = _voix()
    sortie = _traiter(TraitementVoix(echo=False, bruit=False), pcm)
    # Le coupe-bas (80 Hz) est voulu : la référence le subit aussi.
    reference = CoupeBas().traiter(voix.astype(np.float32))
    assert _fidelite(reference[16000:], sortie[16000:]) > 25     # avant : 12 dB
    # Et elle est bien amplifiée : de −35 dBFS vers −20.
    actif = np.abs(voix[16000:len(sortie)]) > 10 ** (-35 / 20) * 0.3
    niveau = 20 * np.log10(np.sqrt(np.mean(sortie[16000:][actif] ** 2)))
    assert -24 < niveau < -17, niveau


def test_volume_stable_dans_la_phrase():
    """Le gain ne suit plus chaque syllabe : une fois réglé, il bouge de moins de 3 dB."""
    _, pcm = _voix(-45)
    tv = TraitementVoix(echo=False, bruit=False)
    gains = []
    for i in range(0, len(pcm) - 639, 640):
        tv.capter(pcm[i:i + 640])
        gains.append(tv.gain.gain)
    regle = np.array(gains[100:])                                # après 2 s
    assert 20 * np.log10(regle.max() / regle.min()) < 3.0


def test_reduction_de_bruit_facultative_et_desactivee_par_defaut(tmp_path):
    from nkul.core.kernel import ConfigManager
    from nkul.core.kernel.kernel import Kernel
    import asyncio
    # Une installation où l'ancien réglage par défaut (activée) avait été enregistré.
    config = ConfigManager({"calls": {"reduction_bruit": True},
                            "network": {"enable_dht": False, "enable_lan_discovery": False,
                                        "enable_ipfs_discovery": False, "transport_port": 19995,
                                        "dht_port": 18995, "transport_host": "127.0.0.1",
                                        "stun_servers": []}, "ipfs": {"enabled": False}})
    k = Kernel(config, tmp_path)

    async def demarrer():
        await k.boot("phrase-secrete-de-test")
        await k.shutdown()
    asyncio.run(demarrer())
    assert config.get("calls.reduction_bruit") is False
    # Ce n'est fait qu'une fois : un choix fait ensuite est respecté.
    config.set("calls.reduction_bruit", True)
    k2 = Kernel(config, tmp_path)

    async def redemarrer():
        await k2.boot("phrase-secrete-de-test")
        await k2.shutdown()
    asyncio.run(redemarrer())
    assert config.get("calls.reduction_bruit") is True


def test_la_parole_reste_detectee_sans_reduction():
    """Le détecteur tourne toujours : un souffle seul ne fait pas monter le gain."""
    tv = TraitementVoix(echo=False, bruit=False)
    souffle = (bruit_rose(5.0, 10 ** (-55 / 20)) * 32767).astype("<i2").tobytes()
    _traiter(tv, souffle)
    assert tv.gain.gain < 1.5 and not tv.reduire_bruit


class _Source:
    echantillonnage, peripherique = 16_000, "micro"

    def demarrer(self, rappel):
        self.rappel = rappel

    def arreter(self):
        pass


def test_trois_choix_dans_la_fenetre(tmp_path):
    from PyQt5.QtWidgets import QApplication
    from nkul.core.kernel import ConfigManager
    from nkul.ui.qt.messages_ui import EnregistrementDialog
    app = QApplication.instance() or QApplication([])
    config = ConfigManager({})
    config.save = lambda: True
    d = EnregistrementDialog("Bob", tmp_path / "v.ogg", sources={"micro": _Source()}, config=config)
    modes = [d.choix_son.itemData(i) for i in range(d.choix_son.count())]
    assert modes == ["voix", "voix_bruit", "musique"]
    assert d.choix_son.currentData() == "voix" and not d.enregistreur.traitement.reduire_bruit
    d.choix_son.setCurrentIndex(1)
    app.processEvents()
    assert d.enregistreur.traitement.reduire_bruit and config.get("messages.son") == "voix_bruit"
    d.reject()


def test_coupe_bas_retire_le_grondement_pas_la_voix():
    """Document du 28/11 : « en premier, coupez ce qui est sous 80-100 Hz »."""
    def attenuation(f):
        t = np.arange(32000) / 16000
        s = (0.3 * np.sin(2 * np.pi * f * t)).astype(np.float32)
        c = CoupeBas()
        o = np.concatenate([c.traiter(s[i:i + 320]) for i in range(0, len(s), 320)])
        return 20 * np.log10(np.sqrt(np.mean(o[8000:] ** 2)) / np.sqrt(np.mean(s ** 2)))
    assert attenuation(30) < -15 and attenuation(50) < -8           # vent, secteur
    assert all(abs(attenuation(f)) < 0.5 for f in (200, 1000, 4000))  # la voix


def test_reduction_de_bruit_moderee_quand_on_la_choisit():
    """Plancher −10 dB (au lieu de −20) : moins de « bruit musical », voix moins abîmée."""
    voix, pcm = _voix(bruit_db=-60)
    sortie = _traiter(TraitementVoix(echo=False, bruit=True), pcm)
    reference = CoupeBas().traiter(voix.astype(np.float32))
    assert _fidelite(reference[16000:], sortie[16000:]) > 17         # 17.17.2 : 12 dB


def test_echo_retire_meme_sans_reduction_de_bruit():
    """Réduction de bruit désactivée par défaut : l'écho résiduel reste retiré, lui."""
    import test_traitement as tt
    from voix_synthetique import de_trames, en_trames
    lointain, echo, bruit = tt._echo()
    micro = echo + bruit
    t = TraitementVoix(echo=True, bruit=False, gain=False)
    sortie = de_trames([(t.jouer(a), t.capter(b))[1]
                        for a, b in zip(en_trames(lointain), en_trames(micro))])
    fin = slice(6 * 16000, 10 * 16000 - 400)
    assert tt.energie_db(micro[fin]) - tt.energie_db(sortie[fin]) >= 18   # mesuré ≈ 20 dB
