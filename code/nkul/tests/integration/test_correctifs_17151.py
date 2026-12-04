"""
tests/integration/test_correctifs_17151.py — « Personne n'entend personne,
la jauge du micro bouge, et NKUL dit : le micro ne capte presque rien »
(22/11), alors qu'un autre logiciel entend bien le même micro.

  1. Le micro était ouvert en MONO : un réseau de microphones de portable ne
     livrait que son premier canal, souvent vide. Il est désormais ouvert sur
     tous ses canaux, à sa fréquence propre, et le canal le plus fort retenu.
  2. Un micro qui reste muet en appel n'était que signalé : NKUL cherche
     maintenant le micro qui capte et bascule dessus, en plein appel.
  3. Les seuils de silence jetaient une voix faible (−43 dBFS sans
     traitement, −55 dBFS avec) : ramenés à −55 et −65 dBFS.
  4. nkul-appels.log dit enfin où le son s'arrête (micro, niveau, trames
     envoyées, reçues, jouées, haut-parleur).

    pytest tests/integration/test_correctifs_17151.py -v
"""

from __future__ import annotations

import asyncio
import sys
import threading
import time
import types
from pathlib import Path

import numpy as np
import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "unit"))
sys.path.insert(0, str(Path(__file__).resolve().parent))

from nkul.core import erreurs  # noqa: E402
from nkul.core.media import peripheriques  # noqa: E402
from nkul.core.media.devices import est_silence  # noqa: E402
from nkul.core.media.traitement import TraitementVoix  # noqa: E402


def _voix(niveau_db: float, secondes: float = 6.0, bruit_db: float = -75.0) -> list[bytes]:
    from voix_synthetique import en_trames, parole
    base = np.frombuffer(b"".join(en_trames(parole(secondes, graine=5, f0=(110, 180), niveau=0.5,
                                                    pauses=(0.04, 0.12)))), dtype="<i2")
    base = base.astype(np.float32) / 32768
    signal = base / np.sqrt(np.mean(base ** 2)) * 10 ** (niveau_db / 20)
    signal += np.random.default_rng(1).normal(0, 10 ** (bruit_db / 20), signal.size)
    pcm = (np.clip(signal, -1, 1) * 32767).astype("<i2").tobytes()
    return [pcm[i:i + 640] for i in range(0, len(pcm) - 639, 640)]


# ======================================================== 1. tous les canaux

class _FauxFlux:
    def start(self):
        pass

    stop = close = start


class _FauxSounddevice:
    """Un réseau de 4 microphones à 48 kHz dont seul le 3ᵉ canal capte."""

    def __init__(self):
        self.ouvertures = []

    def query_devices(self, index=None, genre=None):
        return {"name": "Réseau de microphones (Intel Smart Sound)", "default_samplerate": 48000,
                "max_input_channels": 4, "hostapi": 0}

    def query_hostapis(self):
        return [{"name": "MME"}]

    def RawInputStream(self, **kw):                    # noqa: N802 - nom de sounddevice
        self.ouvertures.append(kw)
        return _FauxFlux()


def test_micro_ouvert_sur_tous_ses_canaux(monkeypatch):
    faux = _FauxSounddevice()
    monkeypatch.setattr(peripheriques, "sounddevice", faux)
    monkeypatch.setattr(peripheriques, "HAS_AUDIO", True)
    monkeypatch.setattr(peripheriques, "resoudre", lambda nom, genre: None)
    recues = []
    micro = peripheriques.SourceMicro(None)
    micro.demarrer(recues.append)
    ouverture = faux.ouvertures[0]
    assert ouverture["channels"] == 4 and ouverture["samplerate"] == 48000, ouverture
    assert micro.api == "MME" and "Smart Sound" in micro.description
    # 100 ms de signal : la voix n'est que sur le 3ᵉ canal (rang 2).
    t = np.arange(4800) / 48000
    bloc = np.zeros((4800, 4), np.int16)
    bloc[:, 2] = (np.sin(2 * np.pi * 300 * t) * 8000).astype(np.int16)
    micro.recevoir(bloc.tobytes(), recues.append)
    assert len(recues) >= 4                                        # trames de 20 ms à 16 kHz
    assert max(peripheriques.niveau_db(p) for p in recues) > -20   # la voix passe

    # Avant 17.15.1 : ouvert en mono → seul le canal 0 (vide) arrivait.
    vide = bloc[:, :1].copy()
    assert peripheriques.niveau_db(vide.tobytes()) == -100.0


# =============================================================== 3. seuils

def test_voix_faible_n_est_plus_jetee():
    # Sans traitement : une voix à −50 dBFS était entièrement prise pour du silence.
    trames = _voix(-50)
    envoyees = sum(not est_silence(t) for t in trames) / len(trames)
    assert envoyees > 0.5, envoyees
    # Avec traitement : une voix à −60 dBFS (micro réglé très bas) passe.
    tv = TraitementVoix()
    parole = 0
    for t in _voix(-60):
        tv.capter(t)
        parole += tv.parole
    assert parole / len(_voix(-60)) > 0.6
    # … mais un simple souffle ne déclenche rien.
    tv = TraitementVoix()
    bruit = np.random.default_rng(2).normal(0, 10 ** (-62 / 20), 16000 * 4)
    pcm = (bruit * 32767).astype("<i2").tobytes()
    fausses = 0
    for i in range(0, len(pcm) - 639, 640):
        tv.capter(pcm[i:i + 640])
        fausses += tv.parole
    assert fausses < 10


# ========================================================= 2 et 4. en appel

class _MicroDeVoix:
    """Micro simulé : un niveau donné, une trame toutes les 20 ms."""

    def __init__(self, niveau_db, peripherique=None):
        self.niveau_db, self.peripherique = niveau_db, peripherique
        self.description, self.api, self.frequence_reelle, self.canaux = (
            f"Micro {peripherique or 'du système'}", "MME", 48000, 2)
        self._stop = threading.Event()

    def demarrer(self, rappel):
        trames = _voix(self.niveau_db, 4.0)

        def boucle():
            rang = 0
            while not self._stop.is_set():
                rappel(trames[rang % len(trames)])
                rang += 1
                time.sleep(0.02)
        threading.Thread(target=boucle, daemon=True).start()

    def arreter(self):
        self._stop.set()


@pytest.mark.asyncio
async def test_micro_muet_remplace_en_plein_appel(tmp_path, monkeypatch):
    from test_calls import _FauxHautParleur, _paire
    monkeypatch.setattr(erreurs, "configurer", lambda dossier, abonne=None: erreurs.chemin_journal())
    monkeypatch.setattr(erreurs, "_dossier", tmp_path)
    alice, bob = await _paire(tmp_path, 19730)
    # Alice : le micro par défaut ne livre qu'un souffle (−80 dBFS) ; un autre capte.
    alice._source_micro = _MicroDeVoix(-80)
    alice._sortie_son = _FauxHautParleur()
    bob._source_micro = _MicroDeVoix(-30)
    hp_bob = bob._sortie_son = _FauxHautParleur()
    sondages = []

    def sonder():
        sondages.append(time.monotonic())
        return [{"nom": "Réseau de microphones", "api": "Windows WASAPI", "index": 7,
                 "niveau_db": -28.0, "choix": "Réseau de microphones [Windows WASAPI]", "defaut": False},
                {"nom": "Micro (prise jack)", "api": "MME", "index": 1, "niveau_db": -80.0,
                 "choix": "Micro (prise jack)", "defaut": True}]
    alice._sonder_micros = sonder
    alice._fabrique_micro = lambda choix: _MicroDeVoix(-30, choix)
    changements = []
    alice.bus.subscribe("call.micro_change", lambda **kw: changements.append(kw))

    entrant = {}
    bob.bus.subscribe("call.incoming", lambda peer, session, video: entrant.setdefault("id", session.call_id))
    appel = await alice.place_call("bob")
    for _ in range(40):
        if "id" in entrant:
            break
        await asyncio.sleep(0.1)
    await bob.answer_call(entrant["id"])
    for _ in range(120):
        if changements:
            break
        await asyncio.sleep(0.1)
    assert changements, "NKUL doit basculer sur le micro qui capte"
    assert changements[0]["nom"] == "Réseau de microphones"
    assert alice.config.get("calls.micro") == "Réseau de microphones [Windows WASAPI]"
    audio = alice.calls[appel["call_id"]].media["audio"]
    assert audio.source.peripherique == "Réseau de microphones [Windows WASAPI]"
    avant = hp_bob.audibles
    await asyncio.sleep(2.0)
    assert hp_bob.audibles - avant > 20, "Bob entend Alice après la bascule"
    assert len(sondages) == 1

    await alice.end_call(appel["call_id"])
    await asyncio.sleep(0.5)
    texte = (tmp_path / "nkul-appels.log").read_text(encoding="utf-8")
    for attendu in ("micro muet", "micro changé : Réseau de microphones [Windows WASAPI]",
                    "audio · micro :", "audio · trames captées", "voix envoyées",
                    "audio · trames reçues", "micro changé en cours d'appel"):
        assert attendu in texte, attendu
    for k in (alice, bob):
        await k.shutdown()


@pytest.mark.asyncio
async def test_aucun_micro_ne_capte_journalise(tmp_path, monkeypatch):
    """Rien ne capte nulle part : pas de bascule, mais le journal dit ce qui a été écouté."""
    from test_calls import _FauxHautParleur, _paire
    monkeypatch.setattr(erreurs, "configurer", lambda dossier, abonne=None: erreurs.chemin_journal())
    monkeypatch.setattr(erreurs, "_dossier", tmp_path)
    alice, bob = await _paire(tmp_path, 19740)
    alice._source_micro, alice._sortie_son = _MicroDeVoix(-80), _FauxHautParleur()
    bob._source_micro, bob._sortie_son = _MicroDeVoix(-30), _FauxHautParleur()
    alice._sonder_micros = lambda: [{"nom": "Micro", "api": "MME", "index": 1, "niveau_db": -82.0,
                                     "choix": "Micro", "defaut": True}]
    entrant = {}
    bob.bus.subscribe("call.incoming", lambda peer, session, video: entrant.setdefault("id", session.call_id))
    appel = await alice.place_call("bob")
    for _ in range(40):
        if "id" in entrant:
            break
        await asyncio.sleep(0.1)
    await bob.answer_call(entrant["id"])
    await asyncio.sleep(4.5)
    await alice.end_call(appel["call_id"])
    await asyncio.sleep(0.5)
    texte = (tmp_path / "nkul-appels.log").read_text(encoding="utf-8")
    assert "recherche du micro : Micro -82.0 dB" in texte
    assert alice.config.get("calls.micro") in (None, "")
    for k in (alice, bob):
        await k.shutdown()
