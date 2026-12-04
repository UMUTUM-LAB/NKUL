"""
nkul/core/media/flow.py — Régulation du flux temps réel.

Trois mécanismes gouvernent la qualité perçue d'un appel, et aucun ne relève du
codec : le tampon de gigue, la régulation de débit, et la dégradation ordonnée.

Le **tampon de gigue** arbitre entre latence et continuité. Trop court, il laisse
des trous audibles dès que le réseau hoquette ; trop long, il rend la
conversation impossible. Il s'ajuste donc en continu sur la gigue observée, au
lieu d'être fixé une fois pour toutes.

La **régulation de débit** décide de ce qu'on émet. L'approche retenue combine
deux signaux : la perte, qui arrive tard mais ne ment pas, et la dérive du délai
d'inter-arrivée, qui annonce la congestion avant la première perte. C'est le
principe de la régulation de WebRTC, transposé ici sans sa complexité.

La **dégradation ordonnée** énonce à l'avance dans quel ordre sacrifier la
qualité : résolution vidéo d'abord, image ensuite, la voix en dernier. Un appel
qui conserve la parole en perdant l'image reste utile ; l'inverse n'est jamais
vrai.
"""

from __future__ import annotations

import statistics
import time
from collections import deque
from dataclasses import dataclass, field

# --------------------------------------------------------------- tampon de gigue

RETARD_MIN_MS = 20
RETARD_MAX_MS = 400          # au-delà, la conversation cesse d'être naturelle
FENETRE_GIGUE = 100          # paquets observés pour estimer la gigue


class JitterBuffer:
    """
    Tampon de gigue adaptatif.

    Les paquets arrivent dans le désordre et à intervalles irréguliers ; le
    lecteur, lui, réclame une trame toutes les vingt millisecondes. Le tampon
    absorbe cet écart.

    Le retard vise le 95ᵉ centile de la gigue observée : couvrir la totalité des
    cas exigerait un retard dicté par le pire paquet, et rendrait la
    conversation pénible pour épargner un incident rare.
    """

    def __init__(self, frame_ms: int = 20, retard_initial_ms: int = 60) -> None:
        self.frame_ms = frame_ms
        self.retard_ms = max(RETARD_MIN_MS, min(RETARD_MAX_MS, retard_initial_ms))
        self._paquets: dict[int, object] = {}
        self._arrivees: deque[float] = deque(maxlen=FENETRE_GIGUE)
        self._ecarts: deque[float] = deque(maxlen=FENETRE_GIGUE)
        self._derniere_arrivee = 0.0
        self._prochaine_sequence: int | None = None
        self.stats = {"reçus": 0, "perdus": 0, "tardifs": 0, "doublons": 0,
                      "dissimulés": 0}

    # ------------------------------------------------------------- réception

    def push(self, sequence: int, trame, arrivee: float | None = None) -> None:
        """Range un paquet reçu et met à jour l'estimation de gigue."""
        maintenant = arrivee if arrivee is not None else time.monotonic()
        self.stats["reçus"] += 1

        if self._derniere_arrivee:
            self._ecarts.append((maintenant - self._derniere_arrivee) * 1000)
        self._derniere_arrivee = maintenant
        self._arrivees.append(maintenant)

        if sequence in self._paquets:
            self.stats["doublons"] += 1
            return
        if (self._prochaine_sequence is not None
                and sequence < self._prochaine_sequence):
            self.stats["tardifs"] += 1      # arrivé après avoir été joué
            return

        self._paquets[sequence] = trame
        if self._prochaine_sequence is None:
            self._prochaine_sequence = sequence
        self._adapter()

    def _adapter(self) -> None:
        """
        Ajuste le retard sur la gigue observée.

        Le retard monte vite et redescend lentement : remonter après une coupure
        s'entend comme un blanc, tandis qu'un retard légèrement excessif ne
        s'entend pas.
        """
        if len(self._ecarts) < 10:
            return
        ecarts = sorted(self._ecarts)
        centile = ecarts[int(len(ecarts) * 0.95)]
        gigue = max(0.0, centile - self.frame_ms)
        cible = max(RETARD_MIN_MS, min(RETARD_MAX_MS, self.frame_ms + gigue * 2))

        if cible > self.retard_ms:
            self.retard_ms = cible                       # montée immédiate
        else:
            self.retard_ms += (cible - self.retard_ms) * 0.05   # descente douce

    # --------------------------------------------------------------- lecture

    def pop(self):
        """
        Retourne la trame à jouer, ou None si elle manque encore.

        Une trame absente au moment de la jouer est comptée perdue : l'attendre
        davantage repousserait tout le flux, ce que l'oreille perçoit bien plus
        nettement qu'une interpolation de vingt millisecondes.
        """
        if self._prochaine_sequence is None:
            return None
        sequence = self._prochaine_sequence

        if sequence in self._paquets:
            self._prochaine_sequence = sequence + 1
            return self._paquets.pop(sequence)

        if not self._paquets:
            return None

        attente_suffisante = len(self._paquets) * self.frame_ms >= self.retard_ms
        if attente_suffisante or min(self._paquets) > sequence + 3:
            self.stats["perdus"] += 1
            self.stats["dissimulés"] += 1
            self._prochaine_sequence = sequence + 1
            return None
        return None

    @property
    def profondeur_ms(self) -> float:
        return len(self._paquets) * self.frame_ms

    @property
    def taux_perte(self) -> float:
        total = self.stats["reçus"] + self.stats["perdus"]
        return self.stats["perdus"] / total if total else 0.0

    def snapshot(self) -> dict:
        return {"retard_ms": round(self.retard_ms, 1),
                "profondeur_ms": round(self.profondeur_ms, 1),
                "perte": round(self.taux_perte, 4), **self.stats}


# ------------------------------------------------------------ régulation de débit

@dataclass
class Palier:
    """Un cran de la dégradation ordonnée."""

    nom: str
    debit_min: int            # bits/s en deçà desquels on descend d'un cran
    audio_bps: int
    video_bps: int
    largeur: int = 0
    images_s: int = 0


# Du plus riche au plus frugal. La voix n'est jamais sacrifiée : sous le dernier
# palier, l'appel est interrompu plutôt que rendu inintelligible. Les débits
# vidéo sont ceux qu'un encodeur VP9 en temps réel tient à ces tailles (mesuré).
PALIERS = (
    Palier("vidéo 1080p", 2_600_000, 40_000, 2_300_000, 1920, 30),
    Palier("vidéo 720p", 1_300_000, 40_000, 1_150_000, 1280, 30),
    Palier("vidéo 480p", 700_000, 32_000, 620_000, 854, 25),
    Palier("vidéo 360p", 400_000, 32_000, 340_000, 640, 20),
    Palier("vidéo 240p", 200_000, 24_000, 160_000, 426, 15),
    Palier("vidéo réduite", 110_000, 20_000, 80_000, 256, 10),
    Palier("audio seul", 24_000, 24_000, 0),
    Palier("audio réduit", 8_000, 8_000, 0),
)

# Résolution la plus haute permise par l'utilisateur (réglage calls.resolution_max).
RESOLUTIONS = {"1080p": 1920, "720p": 1280, "480p": 854, "360p": 640, "240p": 426}


class RateController:
    """
    Régulation de débit par retard et par perte.

    Deux signaux, volontairement distincts. La **dérive du délai
    d'inter-arrivée** annonce la congestion avant la première perte : lorsque
    les paquets arrivent régulièrement plus espacés qu'ils n'ont été émis, une
    file se remplit quelque part. La **perte** confirme, mais tardivement.

    La réaction est asymétrique — baisse franche, remontée prudente. Une
    congestion mal traitée s'aggrave d'elle-même, tandis qu'une remontée trop
    lente ne coûte qu'un peu de qualité.
    """

    SEUIL_DERIVE = 12.0         # ms de dérive cumulée avant de conclure à la congestion
    SEUIL_PERTE = 0.08          # 8 % de perte : réaction immédiate
    FACTEUR_BAISSE = 0.75
    FACTEUR_HAUSSE = 1.08
    PERIODE_S = 1.0

    def __init__(self, debit_initial: int = 600_000,
                 minimum: int = 8_000, maximum: int = 3_000_000) -> None:
        self.debit = debit_initial
        self.minimum = minimum
        self.maximum = maximum
        self.etat = "hausse"
        self._derives: deque[float] = deque(maxlen=40)
        self._derniere_decision = 0.0
        self._dernier_emis: tuple[int, float] | None = None
        self.historique: list[tuple[float, int, str]] = []

    # -------------------------------------------------------------- mesures

    def observer(self, horodatage_emission: int, arrivee: float) -> None:
        """
        Enregistre l'écart entre le rythme d'émission et celui de réception.

        Une dérive positive persistante signifie que les paquets s'accumulent
        dans une file intermédiaire : c'est le signe avant-coureur de la
        congestion, et il précède la perte de plusieurs centaines de
        millisecondes.
        """
        if self._dernier_emis is not None:
            emis_precedent, arrivee_precedente = self._dernier_emis
            ecart_emission = horodatage_emission - emis_precedent
            ecart_reception = (arrivee - arrivee_precedente) * 1000
            if 0 < ecart_emission < 1000:
                self._derives.append(ecart_reception - ecart_emission)
        self._dernier_emis = (horodatage_emission, arrivee)

    @property
    def derive_cumulee(self) -> float:
        """Somme glissante des dérives : une congestion s'y accumule."""
        return sum(self._derives)

    # -------------------------------------------------------------- décision

    def mettre_a_jour(self, taux_perte: float,
                      maintenant: float | None = None) -> int:
        """Décide du débit à employer et retourne sa valeur."""
        maintenant = maintenant if maintenant is not None else time.monotonic()
        if maintenant - self._derniere_decision < self.PERIODE_S:
            return self.debit
        self._derniere_decision = maintenant

        derive = self.derive_cumulee
        if taux_perte >= self.SEUIL_PERTE:
            motif, facteur = "perte", self.FACTEUR_BAISSE
        elif derive > self.SEUIL_DERIVE:
            motif, facteur = "dérive", self.FACTEUR_BAISSE
        elif taux_perte < 0.02 and derive < self.SEUIL_DERIVE / 3:
            motif, facteur = "remontée", self.FACTEUR_HAUSSE
        else:
            motif, facteur = "maintien", 1.0

        self.debit = int(max(self.minimum, min(self.maximum, self.debit * facteur)))
        self.etat = motif
        if facteur < 1.0:
            self._derives.clear()     # repartir d'une mesure propre après réaction
        self.historique.append((maintenant, self.debit, motif))
        return self.debit

    # ------------------------------------------------------------- paliers

    # Largeur maximale de l'image : choix de l'utilisateur, et plafond posé
    # quand le processeur ne suit plus l'encodage.
    largeur_max = 1920

    def palier(self, video_demandee: bool = True) -> Palier:
        """Cran de qualité correspondant au débit courant."""
        candidats = [p for p in PALIERS if (video_demandee or p.video_bps == 0)
                     and (p.video_bps == 0 or p.largeur <= self.largeur_max)]
        for cran in candidats:
            if self.debit >= cran.debit_min:
                return cran
        return candidats[-1]

    def snapshot(self, video: bool = True) -> dict:
        cran = self.palier(video)
        return {"débit": self.debit, "état": self.etat,
                "dérive_ms": round(self.derive_cumulee, 1),
                "palier": cran.nom, "audio_bps": cran.audio_bps,
                "video_bps": cran.video_bps,
                "largeur": cran.largeur, "images_s": cran.images_s}


# ------------------------------------------------------------------ redondance

def redondance_conseillee(taux_perte: float) -> int:
    """
    Nombre de trames antérieures à joindre à chaque paquet.

    Sous perte, réémettre est inutile : la trame arriverait après son moment de
    lecture. Joindre une copie de la trame précédente coûte de la bande passante
    mais permet de reconstituer une perte isolée sans aucun délai — c'est le
    procédé de redondance d'Opus.
    """
    if taux_perte < 0.02:
        return 0
    if taux_perte < 0.10:
        return 1
    return 2
