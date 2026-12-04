"""
nkul/ui/qt/sons.py — Sonneries et sons de notification.

Les sons par défaut sont SYNTHÉTISÉS à la volée, sans fichier : un timbre de
balafon (lame de bois frappée — deux partiels, la fondamentale et sa quatrième
harmonique environ, qui s'éteignent vite, plus un bref claquement de mailloche)
joué sur une gamme pentatonique. Trois motifs distincts : appel audio, appel
vidéo, message — on les reconnaît sans regarder l'écran.

Chaque son peut être remplacé par un fichier de l'utilisateur (wav, mp3, ogg…,
décodé par PyAV), ou coupé. La lecture passe par sounddevice ; sans lui, un
simple bip système.
"""

from __future__ import annotations

import threading

try:
    import numpy as np
except Exception:                          # pragma: no cover
    np = None

FREQUENCE = 44_100

# Do pentatonique (do, ré, mi, sol, la) sur deux octaves.
_NOTES = {"G4": 392.0, "A4": 440.0, "C5": 523.25, "D5": 587.33, "E5": 659.25,
          "G5": 783.99, "A5": 880.0, "C6": 1046.5}

MOTIFS = {
    # (note, début en secondes) ; puis un silence avant la reprise
    "appel": ([("C5", 0.00), ("E5", 0.16), ("G5", 0.32), ("E5", 0.48),
               ("C5", 0.80), ("E5", 0.96), ("G5", 1.12), ("A5", 1.28)], 2.6),
    "video": ([("G5", 0.00), ("A5", 0.12), ("C6", 0.24), ("A5", 0.48),
               ("G5", 0.60), ("C6", 0.72), ("A5", 0.96), ("C6", 1.08)], 2.4),
    "message": ([("E5", 0.00), ("A5", 0.11)], 0.0),
    "manque": ([("A5", 0.00), ("E5", 0.14), ("C5", 0.28)], 0.0),
}


def _lame(frequence: float, duree: float = 0.9):
    """Une lame de balafon frappée."""
    t = np.arange(int(duree * FREQUENCE)) / FREQUENCE
    son = (np.sin(2 * np.pi * frequence * t) * np.exp(-t * 6.0)
           + 0.45 * np.sin(2 * np.pi * frequence * 3.93 * t) * np.exp(-t * 18.0)
           + 0.12 * np.sin(2 * np.pi * frequence * 9.2 * t) * np.exp(-t * 40.0))
    claquement = np.random.default_rng(int(frequence)).standard_normal(int(0.008 * FREQUENCE))
    son[:len(claquement)] += 0.25 * claquement * np.linspace(1, 0, len(claquement))
    return son


def synthetiser(nom: str):
    """Le son par défaut, en float32 normalisé (−1…1)."""
    notes, silence = MOTIFS[nom]
    fin = max(debut for _n, debut in notes) + 0.9
    piste = np.zeros(int((fin + silence) * FREQUENCE))
    for note, debut in notes:
        lame = _lame(_NOTES[note])
        i = int(debut * FREQUENCE)
        piste[i:i + len(lame)] += lame[:len(piste) - i]
    return (piste / (np.max(np.abs(piste)) + 1e-9) * 0.8).astype(np.float32)


def charger_fichier(chemin: str):
    """Un fichier son de l'utilisateur, en float32 mono à 44,1 kHz."""
    from ...core.media.messages_media import decoder_son
    pcm = decoder_son(chemin, frequence=FREQUENCE)
    if len(pcm) == 0:
        raise ValueError("fichier sans piste son")
    return (pcm.astype(np.float32) / 32768.0)[: FREQUENCE * 30]


class _Lecture:
    """Une lecture en cours, éventuellement en boucle, arrêtable."""

    def __init__(self, signal, volume: float, boucle: bool) -> None:
        import sounddevice
        self._signal = (signal * volume).astype(np.float32)
        self._position = 0
        self._boucle = boucle
        self._fini = threading.Event()
        self._flux = sounddevice.OutputStream(samplerate=FREQUENCE, channels=1,
                                              dtype="float32", callback=self._remplir,
                                              finished_callback=self._fini.set)
        from ...core.media.peripheriques import retenir
        retenir(self._flux)
        self._flux.start()

    @property
    def finie(self) -> bool:
        return self._fini.is_set()

    def _remplir(self, sortie, trames, _temps, _etat):
        import sounddevice
        reste = len(self._signal) - self._position
        if reste >= trames:
            sortie[:, 0] = self._signal[self._position:self._position + trames]
            self._position += trames
            return
        sortie[:reste, 0] = self._signal[self._position:]
        if self._boucle:
            self._position = trames - reste
            sortie[reste:, 0] = self._signal[:self._position]
        else:
            sortie[reste:, 0] = 0
            raise sounddevice.CallbackStop

    def arreter(self) -> None:
        try:
            self._flux.stop()
            self._flux.close()
        except Exception:
            pass
        from ...core.media.peripheriques import relacher
        relacher(self._flux)


class Sons:
    """Sons de NKUL, selon les réglages (son personnalisé, volume, silencieux)."""

    def __init__(self, config) -> None:
        self.config = config
        self._cache: dict[str, object] = {}
        self._sonnerie: _Lecture | None = None
        # Lectures en cours, fermées EXPLICITEMENT une fois finies (17.12.1).
        # Journal du 06/11 : plantage natif dans le fil du pilote audio pendant
        # une collecte. Chaque son de notification était abandonné aussitôt
        # lancé : seul un cycle (flux → rappel → lecture → flux) le tenait, et
        # le ramasse-miettes le détruisait — fermant le flux sous le pilote.
        self._en_cours: list[_Lecture] = []
        try:
            import sounddevice  # noqa: F401
            self.disponible = np is not None
        except Exception:
            self.disponible = False

    def _signal(self, nom: str):
        fichier = self.config.get(f"notifications.son_{nom}") if self.config else None
        cle = f"{nom}:{fichier}"
        if cle not in self._cache:
            if fichier == "aucun":
                self._cache[cle] = None
            elif fichier:
                try:
                    self._cache[cle] = charger_fichier(fichier)
                except Exception:
                    self._cache[cle] = synthetiser(nom)      # fichier illisible : son par défaut
            else:
                self._cache[cle] = synthetiser(nom)
        return self._cache[cle]

    def jouer(self, nom: str, boucle: bool = False) -> bool:
        """Joue un son ; en boucle pour une sonnerie (arrêtée par `arreter_sonnerie`)."""
        volume = float(self.config.get("notifications.volume", 0.8)) if self.config else 0.8
        signal = self._signal(nom)
        if signal is None or volume <= 0:
            return False
        if not self.disponible:
            from PyQt5.QtWidgets import QApplication
            QApplication.beep()
            return False
        self.ranger()
        try:
            lecture = _Lecture(signal, volume, boucle)
        except Exception:
            return False
        self._en_cours.append(lecture)
        if not boucle:
            from PyQt5.QtCore import QTimer
            duree_ms = int(len(signal) / FREQUENCE * 1000) + 600
            QTimer.singleShot(duree_ms, self.ranger)
        if boucle:
            self.arreter_sonnerie()
            self._sonnerie = lecture
        return True

    def ranger(self) -> None:
        """Ferme, depuis le fil de l'interface, les lectures terminées."""
        restantes = []
        for lecture in self._en_cours:
            if lecture.finie:
                lecture.arreter()
            else:
                restantes.append(lecture)
        self._en_cours = restantes

    def arreter_sonnerie(self) -> None:
        if self._sonnerie is not None:
            self._sonnerie.arreter()
            if self._sonnerie in self._en_cours:
                self._en_cours.remove(self._sonnerie)
            self._sonnerie = None

    def oublier(self) -> None:
        """Après un changement de réglage : les sons seront rechargés."""
        self._cache.clear()
