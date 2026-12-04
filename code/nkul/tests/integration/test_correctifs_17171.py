"""
tests/integration/test_correctifs_17171.py — « Le volume passe maintenant, mais
l'enregistrement n'est pas très sensible : il faut parler fort, trop fort
même » (28/11).

Mesuré avant correction : une voix normale arrivant faible du micro (−50 dBFS)
sortait à −45 dB la première seconde, −35 dB la deuxième, −27 dB la
troisième — le gain automatique repartait de zéro à chaque appel et à chaque
message vocal, et ne montait que de 12 dB par seconde de parole.

    pytest tests/integration/test_correctifs_17171.py -v
"""

from __future__ import annotations

import sys
from pathlib import Path

import numpy as np
import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "unit"))

from nkul.core.media.traitement import GainAutomatique, TraitementVoix  # noqa: E402
from voix_synthetique import bruit_rose, parole  # noqa: E402


def _signal(voix_db, bruit_db=-65.0, secondes=6.0):
    v = parole(secondes, graine=7, f0=(110, 180), niveau=0.5, pauses=(0.04, 0.12))
    v = v / np.sqrt(np.mean(v[np.abs(v) > 1e-4] ** 2)) * 10 ** (voix_db / 20)
    s = v + bruit_rose(secondes, 10 ** (bruit_db / 20))
    return v, (np.clip(s, -1, 1) * 32767).astype("<i2").tobytes()


def _traiter(tv, pcm):
    return np.array([np.frombuffer(tv.capter(pcm[i:i + 640]), "<i2") / 32768
                     for i in range(0, len(pcm) - 639, 640)])


def _db_par_seconde(voix, sorties, voix_db):
    actif = np.abs(voix[: len(sorties) * 320]).reshape(len(sorties), 320).max(axis=1) \
        > 10 ** (voix_db / 20) * 0.3
    resultat = []
    for t in range(len(sorties) // 50):
        bloc = sorties[t * 50:(t + 1) * 50][actif[t * 50:(t + 1) * 50]]
        resultat.append(20 * np.log10(np.sqrt(np.mean(bloc ** 2)) + 1e-12))
    return resultat


@pytest.fixture(autouse=True)
def _oubli():
    GainAutomatique.retenus.clear()
    yield
    GainAutomatique.retenus.clear()


@pytest.mark.parametrize("voix_db", [-40, -50, -55])
def test_voix_faible_audible_des_la_premiere_seconde(voix_db):
    voix, pcm = _signal(voix_db)
    niveaux = _db_par_seconde(voix, _traiter(TraitementVoix(echo=False), pcm), voix_db)
    assert niveaux[0] > -30, niveaux          # avant : −45 dB pour une voix à −50
    assert all(n > -26 for n in niveaux[1:]), niveaux


def test_souffle_seul_ne_fait_pas_monter_le_gain():
    tv = TraitementVoix(echo=False)
    bruit = bruit_rose(6.0, 10 ** (-55 / 20))
    pcm = (bruit * 32767).astype("<i2").tobytes()
    _traiter(tv, pcm)
    assert tv.gain.gain < 1.5


def test_voix_forte_ni_saturee_ni_pompee():
    voix, pcm = _signal(-8)
    sorties = _traiter(TraitementVoix(echo=False), pcm)
    assert np.max(np.abs(sorties)) <= 0.91
    niveaux = _db_par_seconde(voix, sorties, -8)
    assert all(-26 < n < -14 for n in niveaux[1:]), niveaux


def test_gain_retenu_d_un_message_au_suivant():
    voix, pcm = _signal(-50)
    premier = TraitementVoix(echo=False, micro="Réseau de microphones")
    _traiter(premier, pcm)
    premier.retenir()
    suivant = TraitementVoix(echo=False, micro="Réseau de microphones")
    assert suivant.gain.gain >= 10                         # repart près du bon réglage (+20 dB au plus, 17.17.3)
    assert TraitementVoix(echo=False, micro="Micro USB").gain.gain == 1.0   # autre micro : neutre
    # Le message suivant est audible dès ses premières syllabes.
    niveaux = _db_par_seconde(voix, _traiter(suivant, pcm), -50)
    assert niveaux[0] > -27, niveaux


def test_enregistreur_retient_le_gain(tmp_path):
    pytest.importorskip("av")
    from nkul.core.media.messages_media import EnregistreurVocal

    class _Micro:
        peripherique = "Micro du portable"

        def demarrer(self, rappel):
            self.rappel = rappel

        def arreter(self):
            pass

    micro = _Micro()
    enreg = EnregistreurVocal(tmp_path / "v.ogg", source=micro)
    enreg.demarrer()
    voix, pcm = _signal(-50, secondes=4.0)
    for i in range(0, len(pcm) - 639, 640):
        micro.rappel(pcm[i:i + 640])
    enreg.arreter()
    assert GainAutomatique.retenus.get("Micro du portable", 1.0) >= 10
