"""
tests/unit/test_traitement.py — Écho, bruit, gain : mesurés sur de la parole synthétique.

Les seuils sont ceux qu'on attend d'un traitement de téléphonie ; les valeurs
mesurées lors de la mise au point figurent en commentaire.
"""

from __future__ import annotations

import sys
import time
from pathlib import Path

import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
sys.path.insert(0, str(Path(__file__).resolve().parent))

from voix_synthetique import (  # noqa: E402
    F, bruit_rose, de_trames, en_trames, energie_db, parole, reponse_piece,
)
from nkul.core.media.traitement import AnnuleurEcho, BLOC, TraitementVoix  # noqa: E402


def _echo(retard_ms=130, duree=10, bruit=0.002):
    lointain = parole(duree, graine=5)
    echo = np.convolve(lointain, reponse_piece(retard_ms))[:len(lointain)].astype(np.float32)
    return lointain, echo, (bruit_rose(duree, bruit) if bruit else np.zeros_like(echo))


def test_retard_du_haut_parleur_estime():
    """Le retard haut-parleur → micro est trouvé, à 20 ms de marge près."""
    for retard in (40, 130, 250, 400):
        lointain, echo, _ = _echo(retard, duree=6, bruit=0)
        a = AnnuleurEcho()
        for i in range(0, len(echo) - BLOC + 1, BLOC):
            a.traiter(echo[i:i + BLOC], lointain[i:i + BLOC])
        assert abs(a.retard_blocs * 10 - (retard - 20)) <= 20, (retard, a.retard_blocs)


def test_annulation_d_echo():
    """Écho seul : réduit d'au moins 18 dB après quelques secondes (mesuré ≈ 24 dB)."""
    lointain, echo, bruit = _echo()
    micro = echo + bruit
    t = TraitementVoix(echo=True, bruit=True, gain=False)
    sortie = de_trames([(t.jouer(a), t.capter(b))[1]
                        for a, b in zip(en_trames(lointain), en_trames(micro))])
    fin = slice(6 * F, 10 * F - 400)
    assert energie_db(micro[fin]) - energie_db(sortie[fin]) >= 18


def test_double_parole_preserve_la_voix_locale():
    """Les deux parlent en même temps, dès le début : la voix locale passe."""
    lointain, echo, _ = _echo(bruit=0)
    proche = parole(10, graine=9, f0=(180, 260))
    t = TraitementVoix(echo=True, bruit=False, gain=False)
    sortie = de_trames([(t.jouer(a), t.capter(b))[1]
                        for a, b in zip(en_trames(lointain), en_trames(echo + proche))])
    # 17.17.3 : l'écho résiduel est retiré même sans réduction de bruit (10 ms
    # de retard, celui du filtre), et un coupe-bas à 80 Hz ouvre la chaîne :
    # la référence subit l'un et l'autre.
    from nkul.core.media.traitement import CoupeBas
    sortie = np.concatenate([sortie[BLOC:], np.zeros(BLOC)])
    proche = CoupeBas().traiter(proche.astype(np.float32))
    fin = slice(6 * F, 10 * F - 400)
    residu = sortie - proche[:len(sortie)]
    assert energie_db(proche[fin]) - energie_db(residu[fin]) >= 8      # mesuré ≈ 13 dB


def test_reduction_de_bruit():
    """Bruit rose à 9 dB sous la voix : −10 dB dans les pauses, voix à ±2 dB."""
    voix, bruit = parole(10, graine=11), bruit_rose(10, 0.03)
    t = TraitementVoix(echo=False, bruit=True, gain=False)
    sortie = de_trames([t.capter(x) for x in en_trames(voix + bruit)])
    sortie = np.concatenate([sortie[BLOC:], np.zeros(BLOC)])      # 10 ms de retard
    n = len(sortie)
    pauses = np.convolve(np.abs(voix), np.ones(1600) / 1600, "same")[:n] < 1e-4
    parle = np.convolve(np.abs(voix), np.ones(800) / 800, "same")[:n] > 0.05
    pauses[:2 * F] = parle[:2 * F] = False
    assert energie_db((voix + bruit)[:n][pauses]) - energie_db(sortie[pauses]) >= 10
    assert abs(energie_db(sortie[parle]) - energie_db(voix[:n][parle])) <= 2


def test_gain_automatique():
    """Une voix faible est relevée, une voix forte abaissée, jamais saturée."""
    for niveau in (0.02, 0.6):
        voix = parole(8, graine=13, niveau=niveau)
        t = TraitementVoix(echo=False, bruit=True, gain=True)
        sortie = de_trames([t.capter(x) for x in en_trames(voix)])
        parle = np.convolve(np.abs(voix), np.ones(800) / 800, "same")[:len(sortie)] > niveau * 0.2
        parle[:4 * F] = False
        niveau_sortie = energie_db(sortie[parle])
        assert -28 <= niveau_sortie <= -14, (niveau, niveau_sortie)
        assert np.max(np.abs(sortie)) < 0.95


def test_bruit_seul_n_est_pas_de_la_parole():
    """Un ventilateur n'ouvre pas le micro : rien n'est émis pour lui."""
    t = TraitementVoix()
    decisions = [(t.capter(x), t.parole)[1] for x in en_trames(bruit_rose(6, 0.02))]
    assert sum(decisions[100:]) / len(decisions[100:]) < 0.1


def test_cout_de_calcul():
    """Toute la chaîne tient très largement dans les 20 ms d'une trame."""
    lointain, echo, bruit = _echo(duree=4)
    t = TraitementVoix()
    debut = time.perf_counter()
    nombre = 0
    for a, b in zip(en_trames(lointain), en_trames(echo + bruit)):
        t.jouer(a)
        t.capter(b)
        nombre += 1
    assert (time.perf_counter() - debut) / nombre < 0.005              # mesuré ≈ 0,5 ms
