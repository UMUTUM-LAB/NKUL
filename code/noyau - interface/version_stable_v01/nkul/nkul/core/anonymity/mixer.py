"""
core/anonymity/mixer.py — Brassage temporel et trafic de couverture.

Le chiffrement en couches cache le contenu et le chemin. Il ne cache pas le
*moment*. Un adversaire qui observe plusieurs liens du réseau voit un paquet
entrer chez un relais puis un paquet en sortir une milliseconde plus tard, et
corrèle les deux sans jamais rien déchiffrer. C'est l'attaque qui met en défaut
la plupart des systèmes de routage anonyme, Tor compris.

Deux contre-mesures, partielles l'une comme l'autre.

Le **brassage** introduit un délai aléatoire avant chaque réémission, et
regroupe les cellules par lots quand il y en a plusieurs. La correspondance
temporelle devient floue au lieu d'être immédiate.

Le **trafic de couverture** émet des cellules factices vers des pairs choisis au
hasard, à intervalle régulier. Sans lui, le simple fait qu'un nœud émette
renseigne sur le fait qu'il communique — le contenu est protégé, l'activité ne
l'est pas. Avec lui, un nœud silencieux et un nœud bavard produisent le même
profil.

Limite à énoncer clairement : contre un adversaire capable d'observer la
totalité du réseau et d'attendre longtemps, ces mesures retardent la corrélation
sans l'empêcher. Elles visent l'observateur local ou partiel, qui est le cas
réaliste.
"""

from __future__ import annotations

import asyncio
import os
import random
import time
from dataclasses import dataclass, field


@dataclass
class MixerConfig:
    """Paramétrage du brassage et de la couverture."""

    enabled: bool = False
    min_delay_ms: int = 40
    max_delay_ms: int = 400
    batch_size: int = 4            # cellules regroupées avant émission
    batch_wait_ms: int = 250       # attente maximale avant d'émettre un lot partiel
    cover_enabled: bool = False
    cover_interval_s: int = 45     # intervalle moyen entre deux cellules factices
    cover_jitter_s: int = 20       # dispersion autour de cet intervalle

    def delay(self) -> float:
        """Délai aléatoire, en secondes, avant réémission d'une cellule."""
        if not self.enabled:
            return 0.0
        return random.uniform(self.min_delay_ms, self.max_delay_ms) / 1000.0

    def cover_delay(self) -> float:
        """Intervalle avant la prochaine cellule de couverture."""
        base = max(5, self.cover_interval_s)
        return max(2.0, random.gauss(base, max(1, self.cover_jitter_s)))


@dataclass
class _Pending:
    endpoint: str
    data: bytes
    queued_at: float = field(default_factory=time.monotonic)


class Mixer:
    """
    File d'émission différée et générateur de trafic de couverture.

    Les cellules sont accumulées puis émises par lots, après un délai aléatoire.
    Lorsque le brassage est désactivé, l'émission est immédiate : le composant
    est alors une simple indirection sans coût.
    """

    def __init__(self, config: MixerConfig, send, cover_source=None) -> None:
        self.config = config
        self._send = send                    # coroutine (endpoint, data) -> bool
        self._cover_source = cover_source    # coroutine () -> None
        self._queue: list[_Pending] = []
        self._tasks: list[asyncio.Task] = []
        self._running = False
        self.stats = {"brassées": 0, "couverture": 0, "lots": 0}

    # ------------------------------------------------------------- émission

    async def send(self, endpoint: str, data: bytes) -> bool:
        """
        Émet une cellule, immédiatement ou après brassage.

        Le retour vaut True dès que la cellule est acceptée : avec brassage,
        l'émission réelle est différée et son issue n'est pas connue de
        l'appelant. C'est le prix du découplage temporel.
        """
        if not self.config.enabled:
            return await self._send(endpoint, data)
        self._queue.append(_Pending(endpoint, data))
        self.stats["brassées"] += 1
        if len(self._queue) >= self.config.batch_size:
            asyncio.create_task(self._flush())
        return True

    async def _flush(self) -> None:
        """Émet le lot courant après un délai aléatoire, dans un ordre mélangé."""
        await asyncio.sleep(self.config.delay())
        lot, self._queue = self._queue, []
        if not lot:
            return
        # L'ordre d'émission est mélangé : conserver l'ordre d'arrivée
        # rétablirait la correspondance que le délai cherche à brouiller.
        random.shuffle(lot)
        self.stats["lots"] += 1
        for item in lot:
            try:
                await self._send(item.endpoint, item.data)
            except Exception:
                continue
            await asyncio.sleep(random.uniform(0.005, 0.05))

    # -------------------------------------------------------------- boucles

    async def start(self) -> None:
        self._running = True
        if self.config.enabled:
            self._tasks.append(asyncio.create_task(self._drain_loop()))
        if self.config.cover_enabled and self._cover_source is not None:
            self._tasks.append(asyncio.create_task(self._cover_loop()))

    async def stop(self) -> None:
        self._running = False
        for task in self._tasks:
            task.cancel()
        self._tasks.clear()
        if self._queue:
            lot, self._queue = self._queue, []
            for item in lot:      # ne pas perdre les cellules en attente
                try:
                    await self._send(item.endpoint, item.data)
                except Exception:
                    continue

    async def _drain_loop(self) -> None:
        """Émet les lots partiels que l'attente aurait laissés en suspens."""
        while self._running:
            await asyncio.sleep(self.config.batch_wait_ms / 1000.0)
            if not self._queue:
                continue
            plus_ancien = min(item.queued_at for item in self._queue)
            if (time.monotonic() - plus_ancien) * 1000 >= self.config.batch_wait_ms:
                await self._flush()

    async def _cover_loop(self) -> None:
        """Émet périodiquement une cellule factice."""
        while self._running:
            await asyncio.sleep(self.config.cover_delay())
            try:
                await self._cover_source()
                self.stats["couverture"] += 1
            except Exception:
                continue

    # --------------------------------------------------------------- divers

    @staticmethod
    def cover_payload(size: int) -> bytes:
        """Contenu d'une cellule factice : des octets indistinguables du chiffré."""
        return os.urandom(size)

    def pending(self) -> int:
        return len(self._queue)

    def snapshot(self) -> dict:
        return {
            "brassage": self.config.enabled,
            "délai_ms": f"{self.config.min_delay_ms}–{self.config.max_delay_ms}",
            "lot": self.config.batch_size,
            "en_attente": len(self._queue),
            "couverture": self.config.cover_enabled,
            "intervalle_couverture_s": self.config.cover_interval_s,
            **self.stats,
        }
