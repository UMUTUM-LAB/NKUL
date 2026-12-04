"""
nkul/ui/qt/ramasse_miettes.py — Le ramasse-miettes de Python, dans le seul fil de l'interface (17.11).

Les journaux de plantage de l'auteur (Windows, 25 et 29 octobre) montrent des
violations d'accès et des « instructions illégales » survenant pendant que le
fil de l'interface dessine (barre d'état, thème, raccourcis, emojis), alors
que le fil qui tombe est un AUTRE fil — l'un d'eux en plein « Garbage-collecting ».

C'est un piège connu de PyQt : le ramasse-miettes cyclique de Python se
déclenche dans le fil qui alloue de la mémoire à ce moment-là — fil du micro,
du décodage vidéo, des tâches de fond. S'il libère un objet Qt (une fenêtre,
une minuterie, un widget pris dans un cycle de références), Qt le détruit HORS
de son fil, pendant que l'interface l'utilise : mémoire écrasée, plantage
natif, sans trace Python exploitable. Les fils ajoutés en 17.8 (micro, spectre,
décodage) ont rendu le cas plus fréquent.

Remède : la collecte automatique est coupée ; une minuterie Qt, qui ne
s'exécute QUE dans le fil de l'interface, déclenche la collecte avec les mêmes
seuils que Python. Les objets Qt meurent ainsi toujours dans leur fil. Le
comptage de références (la libération ordinaire) n'est pas concerné.
"""

from __future__ import annotations

import gc
import threading
import time

from PyQt5.QtCore import QObject, QTimer


class RamasseMiettes(QObject):
    """Collecte cyclique pilotée depuis le fil de l'interface."""

    def __init__(self, parent=None, intervalle_ms: int = 500, balayage_s: float = 5.0) -> None:
        super().__init__(parent)
        self.seuils = gc.get_threshold()
        # Balayage régulier même sans dépassement de seuil : des objets
        # abandonnés pendant une rafale d'activité ne doivent pas attendre la
        # prochaine rafale (jeune génération toutes les 5 s, tout toutes les 2 min).
        self.balayage_s = balayage_s
        self._dernier = self._dernier_complet = time.monotonic()
        self.fil = threading.get_ident()
        self.collectes = 0
        gc.disable()
        self._minuteur = QTimer(self)
        self._minuteur.setInterval(intervalle_ms)
        self._minuteur.timeout.connect(self.verifier)
        self._minuteur.start()

    def verifier(self) -> None:
        """Mêmes seuils que le ramasse-miettes automatique de Python, plus un balayage régulier."""
        g0, g1, g2 = gc.get_count()
        maintenant = time.monotonic()
        if maintenant - self._dernier_complet >= self.balayage_s * 24:
            gc.collect(2)
            self._dernier = self._dernier_complet = maintenant
            self.collectes += 1
            return
        if maintenant - self._dernier >= self.balayage_s and g0:
            gc.collect(0)
            self._dernier = maintenant
            self.collectes += 1
            return
        if g0 > self.seuils[0]:
            generation = 0
            if g1 > self.seuils[1]:
                generation = 1
                if g2 > self.seuils[2]:
                    generation = 2
            gc.collect(generation)
            self.collectes += 1

    def arreter(self) -> None:
        self._minuteur.stop()
        gc.enable()


_instance: RamasseMiettes | None = None


def installer(app) -> RamasseMiettes:
    """À appeler une fois, depuis le fil de l'interface, juste après QApplication."""
    global _instance
    if _instance is None:
        _instance = RamasseMiettes(app)
    return _instance
