"""
nkul_android.audio — Micro et haut-parleur d'Android pour les appels NKUL.

Le noyau sait jouer un appel avec n'importe quel couple « source / sortie »
(kernel._source_micro, kernel._sortie_son). Sur PC, ce sont les périphériques
de sounddevice ; ici, ce sont ces deux classes, alimentées par le moteur audio
Kotlin (AudioRecord / AudioTrack, mode « communication » : l'annulation d'écho
et la réduction de bruit du téléphone s'appliquent).

Le moteur Kotlin tourne pendant l'appel :
  * il lit le micro par trames de 20 ms (640 octets, 16 kHz, 16 bits, mono)
    et les remet par `micro(trame)` ;
  * il demande toutes les 20 ms au plus `son(n)` octets à jouer.

Aucun aller-retour par la boucle asyncio : le pipeline du noyau est écrit pour
être appelé depuis un fil audio.

Auteur : Metsiem Éric Gabriel
"""

from __future__ import annotations

import threading

FREQUENCE = 16_000
OCTETS_TRAME = 640                      # 20 ms à 16 kHz, 16 bits, mono


class SourceAndroid:
    """Micro : le noyau appelle demarrer(rappel), Kotlin pousse les trames."""

    peripherique = "android"

    def __init__(self) -> None:
        self._rappel = None
        self.trames = 0

    def demarrer(self, rappel) -> None:
        self._rappel = rappel

    def arreter(self) -> None:
        self._rappel = None

    # Alias employés par certaines versions du pipeline
    fermer = arreter

    @property
    def actif(self) -> bool:
        return self._rappel is not None

    def pousser(self, pcm: bytes) -> None:
        rappel = self._rappel
        if rappel is None or len(pcm) != OCTETS_TRAME:
            return
        self.trames += 1
        rappel(pcm)


class SortieAndroid:
    """Haut-parleur : le noyau fournit le son, Kotlin le tire."""

    peripherique = "android"

    def __init__(self) -> None:
        self._fournir = None
        self.trames = 0

    def demarrer(self, fournir) -> None:
        self._fournir = fournir

    def arreter(self) -> None:
        self._fournir = None

    fermer = arreter

    @property
    def actif(self) -> bool:
        return self._fournir is not None

    def tirer(self, n: int) -> bytes:
        fournir = self._fournir
        if fournir is None:
            return b"\x00" * n
        self.trames += 1
        return fournir(n)


_verrou = threading.Lock()
SOURCE = SourceAndroid()
SORTIE = SortieAndroid()


def brancher(noyau) -> None:
    """Installe le micro et le haut-parleur d'Android dans le noyau."""
    noyau._source_micro = SOURCE
    noyau._sortie_son = SORTIE
    # Pas de recherche du « micro qui capte » : Android n'en expose qu'un, et
    # choisit lui-même celui du casque ou de l'appareil.
    noyau._sonder_micros = lambda: []
