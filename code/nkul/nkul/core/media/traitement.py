"""
nkul/core/media/traitement.py — Traitement de la voix : écho, bruit, niveau.

Trois traitements, dans l'ordre où le signal du micro les traverse :

  1. ANNULATION D'ÉCHO. Le micro capte ce que joue le haut-parleur : sans elle,
     le correspondant s'entend parler avec un retard. Un filtre adaptatif
     (MDF, « multidelay block frequency domain », la méthode de Speex et de
     WebRTC) apprend le trajet haut-parleur → pièce → micro et soustrait l'écho
     prédit. Ce qui reste (le filtre n'est jamais parfait) est atténué par la
     réduction de bruit, qui le traite comme un bruit de plus.

  2. RÉDUCTION DE BRUIT. Ventilateur, climatiseur, rue : le bruit est estimé
     bande de fréquence par bande, en suivant les minima du spectre (le bruit
     est ce qui reste quand personne ne parle), et chaque bande est atténuée
     selon son rapport signal/bruit (filtre de Wiener à SNR a priori
     « décidé-dirigé », Ephraïm-Malah). Plancher à −20 dB : supprimer davantage
     produit des artefacts plus gênants que le bruit lui-même.

  3. GAIN AUTOMATIQUE. Qui parle loin du micro est rendu audible, qui crie est
     ramené à un niveau confortable. Le gain ne bouge que pendant la parole,
     monte lentement et descend vite ; un limiteur empêche toute saturation.

Écrit en numpy seul : aucune bibliothèque à compiler, aucune DLL à installer,
même comportement sous Windows et ailleurs. Coût mesuré : bien moins d'une
milliseconde par trame de 20 ms.

Le signal travaille à 16 kHz, par blocs de 10 ms (deux par trame).
"""

from __future__ import annotations

import collections
import threading

import numpy as np

FREQUENCE = 16_000
BLOC = 160                       # 10 ms
TFD = 2 * BLOC                   # 320 points
CASES = TFD // 2 + 1             # 161 bandes


def _vers_float(pcm: bytes) -> np.ndarray:
    return np.frombuffer(pcm, dtype="<i2").astype(np.float32) / 32768.0


def _vers_pcm(signal: np.ndarray) -> bytes:
    return (np.clip(signal, -1.0, 1.0) * 32767.0).astype("<i2").tobytes()


# ============================================================ annulation d'écho

class AnnuleurEcho:
    """
    Filtre adaptatif MDF à contrainte de gradient (overlap-save), précédé d'une
    estimation du retard.

    Entre le moment où un son part vers le haut-parleur et celui où le micro le
    capte, il s'écoule souvent 60 à 250 ms sous Windows (tampons du système,
    pilote). Faire couvrir ce retard par le filtre lui-même l'allonge et ralentit
    d'autant son apprentissage — de 4 à 10 dB d'écho en moins après quatre
    secondes, mesuré. Le retard est donc estimé à part (intercorrélation à
    pondération de phase, GCC-PHAT, toutes les 250 ms) et compensé ; le filtre
    n'a plus à modéliser que la réverbération de la pièce (PARTITIONS × 10 ms).
    """

    RETARD_MAX_BLOCS = 50                  # 500 ms
    FENETRE_BLOCS = 64                     # 640 ms de signal pour l'estimation
    PERIODE_ESTIMATION = 25                # toutes les 250 ms

    def __init__(self, partitions: int = 16, pas: float = 0.5) -> None:
        self.P = partitions
        self.pas = pas
        self.W = np.zeros((self.P, CASES), np.complex64)        # filtre, en fréquence
        self.X = np.zeros((self.P, CASES), np.complex64)        # historique de référence
        self._puissance = np.full(CASES, 1e-6, np.float32)
        self.echo_spectre = np.zeros(CASES, np.float32)         # |Y|² du dernier bloc
        self.erle_db = 0.0
        self._e_micro = 1e-9
        self._e_sortie = 1e-9
        taille = self.RETARD_MAX_BLOCS + self.FENETRE_BLOCS + self.P + 4
        self._lointains: collections.deque[np.ndarray] = collections.deque(
            [np.zeros(BLOC, np.float32)] * taille, maxlen=taille)
        self._proches: collections.deque[np.ndarray] = collections.deque(maxlen=self.FENETRE_BLOCS)
        self.retard_blocs = 0                  # retard compensé
        self._candidat = None
        self._compteur = 0

    # ------------------------------------------------------------ retard

    def _estimer_retard(self) -> None:
        """GCC-PHAT entre micro et haut-parleur ; ne change le retard que s'il est confirmé."""
        if len(self._proches) < self.FENETRE_BLOCS:
            return
        proche = np.concatenate(self._proches)
        lointain = np.concatenate(list(self._lointains)[-(self.FENETRE_BLOCS + self.RETARD_MAX_BLOCS):])
        if float(np.dot(lointain, lointain)) < 1e-3 * len(lointain) * 1e-3:
            return                              # le haut-parleur se tait : rien à apprendre
        n = 1 << int(np.ceil(np.log2(len(proche) + len(lointain))))
        P1 = np.fft.rfft(proche, n)
        P2 = np.fft.rfft(lointain, n)
        croise = P1 * np.conj(P2)
        croise /= np.abs(croise) + 1e-9
        correlation = np.fft.irfft(croise, n)
        # correlation[k] = Σ proche[i+k]·lointain[i]. `lointain` commence
        # RETARD_MAX plus tôt que `proche` : un écho de retard d apparaît en
        # k = d − RETARD_MAX, soit aux indices négatifs −RETARD_MAX … 0.
        maximum = self.RETARD_MAX_BLOCS * BLOC
        plage = correlation[np.arange(-maximum, 1) % n]
        pic = int(np.argmax(np.abs(plage)))
        nettete = float(np.abs(plage[pic]) / (np.mean(np.abs(plage)) + 1e-12))
        if nettete < 8.0:
            return
        retard_echantillons = pic
        blocs = max(0, retard_echantillons // BLOC - 2)           # marge : 20 ms avant l'écho
        if abs(blocs - self.retard_blocs) < 2:
            self._candidat = None
            return
        if self._candidat is not None and abs(self._candidat - blocs) <= 1:
            self._appliquer_retard(blocs)
            self._candidat = None
        else:
            self._candidat = blocs

    def _appliquer_retard(self, blocs: int) -> None:
        """Change le retard compensé ; le filtre appris est décalé d'autant."""
        delta = blocs - self.retard_blocs
        W = np.zeros_like(self.W)
        if 0 < delta < self.P:
            W[:self.P - delta] = self.W[delta:]
        elif -self.P < delta < 0:
            W[-delta:] = self.W[:self.P + delta]
        elif delta == 0:
            W = self.W
        self.W = W
        self.retard_blocs = blocs
        historique = list(self._lointains)
        for p in range(self.P):
            i = len(historique) - 1 - blocs - p
            courant = historique[i] if i >= 0 else np.zeros(BLOC, np.float32)
            precedent = historique[i - 1] if i >= 1 else np.zeros(BLOC, np.float32)
            self.X[p] = np.fft.rfft(np.concatenate([precedent, courant]))

    # ----------------------------------------------------------- filtrage

    def traiter(self, proche: np.ndarray, lointain: np.ndarray) -> np.ndarray:
        """Un bloc de 160 échantillons : micro (proche) et haut-parleur (lointain)."""
        self._lointains.append(lointain.astype(np.float32, copy=True))
        self._proches.append(proche.astype(np.float32, copy=True))
        self._compteur += 1
        if self._compteur % self.PERIODE_ESTIMATION == 0:
            self._estimer_retard()

        reference = self._lointains[-1 - self.retard_blocs]
        precedente = self._lointains[-2 - self.retard_blocs]
        Xk = np.fft.rfft(np.concatenate([precedente, reference])).astype(np.complex64)
        self.X[1:] = self.X[:-1]
        self.X[0] = Xk

        Y = np.einsum("pk,pk->k", self.W, self.X)
        echo = np.fft.irfft(Y, TFD)[BLOC:].astype(np.float32)
        erreur = proche - echo
        self.echo_spectre = (np.abs(np.fft.rfft(np.concatenate([np.zeros(BLOC, np.float32), echo]))) ** 2
                             ).astype(np.float32)

        energie_reference = float(np.dot(reference, reference))
        if energie_reference > 1e-5:
            # Normalisation par la puissance de TOUT l'historique, bande par
            # bande : la parole est un signal coloré et intermittent, et la
            # seule puissance du bloc courant donnait des pas trop longs dans
            # les creux du spectre (méthode MDF de Soo et Pang). Le pas est
            # réduit quand le micro porte bien plus que l'écho prédit : l'autre
            # parle en même temps, et apprendre sa voix détruirait le filtre.
            self._puissance = 0.7 * self._puissance + 0.3 * np.sum(np.abs(self.X) ** 2, axis=0)
            e_err = float(np.dot(erreur, erreur)) + 1e-9
            e_echo = float(np.dot(echo, echo))
            confiance = min(1.0, (e_echo + 0.1 * energie_reference) / e_err)
            mu = self.pas * max(0.05, confiance)
            E = np.fft.rfft(np.concatenate([np.zeros(BLOC, np.float32), erreur])).astype(np.complex64)
            G = np.conj(self.X) * (E / (self._puissance + 1e-3))[None, :]
            g = np.fft.irfft(G, TFD, axis=1)
            g[:, BLOC:] = 0.0                                    # contrainte : convolution linéaire
            self.W += (mu * np.fft.rfft(g, axis=1)).astype(np.complex64)

        # Garde-fou : un filtre qui AJOUTE de l'écho a divergé (bruit soudain,
        # changement brutal de la pièce) ; on le ramène vers zéro.
        e_proche = float(np.dot(proche, proche))
        if e_proche > 1e-6 and float(np.dot(erreur, erreur)) > 4.0 * e_proche:
            self.W *= 0.5
            erreur = proche.copy()
        self._e_micro = 0.98 * self._e_micro + 0.02 * float(np.dot(proche, proche))
        self._e_sortie = 0.98 * self._e_sortie + 0.02 * float(np.dot(erreur, erreur))
        self.erle_db = 10 * np.log10(self._e_micro / self._e_sortie)
        return erreur


# ================================================================== coupe-bas

class CoupeBas:
    """
    Filtre passe-haut à 80 Hz (Butterworth, 2ᵉ ordre), en tête de chaîne
    (17.17.3) : il retire le grondement — vent, manipulation du portable,
    ronflement du secteur à 50 Hz — sans toucher à la voix, dont la
    fondamentale la plus grave dépasse 85 Hz.
    """

    def __init__(self, coupure: float = 80.0, frequence: int = FREQUENCE) -> None:
        import math
        w0 = 2 * math.pi * coupure / frequence
        alpha = math.sin(w0) / (2 * math.sqrt(0.5))
        cosw = math.cos(w0)
        a0 = 1 + alpha
        self.b = np.array([(1 + cosw) / 2, -(1 + cosw), (1 + cosw) / 2]) / a0
        self.a = np.array([1.0, -2 * cosw / a0, (1 - alpha) / a0])
        self._x1 = self._x2 = self._y1 = self._y2 = 0.0

    def traiter(self, bloc: np.ndarray) -> np.ndarray:
        b0, b1, b2 = self.b
        _, a1, a2 = self.a
        x1, x2, y1, y2 = self._x1, self._x2, self._y1, self._y2
        sortie = np.empty_like(bloc)
        for i, x in enumerate(bloc.astype(np.float64)):
            y = b0 * x + b1 * x1 + b2 * x2 - a1 * y1 - a2 * y2
            x2, x1, y2, y1 = x1, x, y1, y
            sortie[i] = y
        self._x1, self._x2, self._y1, self._y2 = x1, x2, y1, y2
        return sortie


# ============================================================ réduction de bruit

class ReducteurBruit:
    """Wiener à SNR a priori décidé-dirigé ; bruit suivi par statistiques minimales."""

    # 17.17.3 : −10 dB (au lieu de −20). Une réduction poussée à fond laisse des
    # pics isolés — le « bruit musical », ce son de clochette, métallique. Mieux
    # vaut garder un léger fond naturel.
    PLANCHER = 0.32
    ALPHA = 0.96

    def __init__(self) -> None:
        fenetre = np.hanning(TFD + 1)[:-1]
        self.fenetre = np.sqrt(fenetre).astype(np.float32)     # analyse et synthèse
        self._entree = np.zeros(BLOC, np.float32)
        self._chevauchement = np.zeros(BLOC, np.float32)
        self._lisse = np.full(CASES, 1e-7, np.float32)
        self.bruit = np.full(CASES, 1e-7, np.float32)
        self._minimum_courant = np.full(CASES, np.inf, np.float32)
        self._minima = collections.deque(maxlen=8)
        self._compte = 0
        self._gain_prec = np.ones(CASES, np.float32)
        self._puiss_prec = np.zeros(CASES, np.float32)
        self.snr_bloc = 0.0
        self.presence = 0.0
        self._amorce = 0

    PLANCHER_ECHO = 0.1                  # −20 dB là où domine l'écho résiduel

    def traiter(self, bloc: np.ndarray, echo_residuel: np.ndarray | None = None,
                reduire: bool = True) -> np.ndarray:
        """
        `reduire` : atténuer le bruit de fond. Sinon (17.17.3), seul l'écho
        résiduel est retiré — la voix et le fond restent tels quels — et la
        présence de parole est tout de même estimée.
        """
        trame = np.concatenate([self._entree, bloc]) * self.fenetre
        self._entree = bloc.copy()
        S = np.fft.rfft(trame)
        puissance = (np.abs(S) ** 2).astype(np.float32)

        # Bruit : minimum du spectre lissé sur ~1,5 s (8 sous-fenêtres de 190 ms).
        # 17.15.1 : le lissage part de la première trame, et les minima ne sont
        # suivis qu'après l'amorce. Partant de ~0, le spectre lissé passait par
        # des valeurs minuscules que les minima gardaient 1,5 s : le bruit était
        # sous-estimé, chaque début d'appel déclarait « parole » sur un simple
        # souffle — et le gain automatique l'amplifiait.
        self._lisse = puissance.copy() if self._amorce == 0 else 0.85 * self._lisse + 0.15 * puissance
        if self._amorce >= 20:
            self._minimum_courant = np.minimum(self._minimum_courant, self._lisse)
            self._compte += 1
            if self._compte >= 19:
                self._minima.append(self._minimum_courant.copy())
                self._minimum_courant = np.full(CASES, np.inf, np.float32)
                self._compte = 0
        if self._amorce < 20:
            # Démarrage : sans historique, le premier quart de seconde fait foi.
            self.bruit = puissance if self._amorce == 0 else 0.8 * self.bruit + 0.2 * puissance
            self._amorce += 1
        elif self._minima:
            self.bruit = 2.5 * np.minimum(np.min(self._minima, axis=0), self._minimum_courant)
        elif np.isfinite(self._minimum_courant).all():
            # Premières 190 ms après l'amorce : le minimum en cours, s'il est plus bas.
            self.bruit = np.minimum(self.bruit, 2.5 * self._minimum_courant)

        echo = 0.0 if echo_residuel is None else echo_residuel
        perturbation = np.maximum(self.bruit + echo, 1e-10)
        gamma = puissance / perturbation                              # SNR a posteriori
        # Ce que le filtre retire : bruit ET écho, ou l'écho seul.
        a_retirer = perturbation if reduire else np.maximum(echo, 1e-10)
        xi = (self.ALPHA * (self._gain_prec ** 2) * self._puiss_prec / a_retirer
              + (1 - self.ALPHA) * np.maximum(puissance / a_retirer - 1.0, 0.0))   # SNR a priori
        plancher = np.where(echo > self.bruit, self.PLANCHER_ECHO, self.PLANCHER) \
            if echo_residuel is not None else self.PLANCHER
        gain = np.maximum(xi / (1.0 + xi), plancher).astype(np.float32)
        gain[1:-1] = 0.25 * gain[:-2] + 0.5 * gain[1:-1] + 0.25 * gain[2:]   # moins de « bruit musical »
        if not reduire and echo_residuel is None:
            gain = np.ones(CASES, np.float32)          # rien à retirer : le son passe intact
        self._gain_prec, self._puiss_prec = gain, puissance
        self.snr_bloc = float(np.sum(puissance) / (np.sum(perturbation) + 1e-12))
        # Présence de parole : part des bandes de 400 à 4 000 Hz nettement au-
        # dessus du bruit. La voix est faite d'harmoniques — peu de bandes, très
        # au-dessus du bruit ; un bruit, même fort, n'en dépasse presque jamais
        # six fois l'estimation. Mesuré : aucune fausse alarme sur bruit rose,
        # parole détectée à 99 % dès 9 dB de rapport signal/bruit.
        # Pendant l'amorce, l'estimation du bruit n'est pas encore fiable :
        # aucune parole n'y est déclarée (sinon le gain monterait sur le souffle).
        self.presence = float(np.mean(gamma[8:130] > 6.0)) if self._amorce >= 20 else 0.0

        sortie = np.fft.irfft(S * gain, TFD).astype(np.float32) * self.fenetre
        resultat = self._chevauchement + sortie[:BLOC]
        self._chevauchement = sortie[BLOC:]
        return resultat


# ============================================================== gain automatique

class GainAutomatique:
    """
    Amplification SIMPLE et STABLE de la voix (17.17.3).

    « On a l'impression d'entendre un robot… Pourquoi modifier le son au lieu
    de simplement l'amplifier ? » (28/11). Le gain suivait chaque syllabe :
    il baissait sur les syllabes fortes, montait sur les faibles — la voix
    perdait son relief, et la réduction de bruit achevait de la déformer
    (mesuré sur une voix propre : fidélité 12 dB, quand une amplification
    pure la garde intacte).

    Désormais le gain se règle sur le niveau MOYEN de la parole, mesuré sur
    plusieurs secondes : à l'échelle d'une phrase, c'est une amplification
    constante, qui garde intacts le timbre et les nuances. Il converge vite au
    début (≈ 1 s de parole), retient le réglage de chaque micro d'une fois sur
    l'autre, ne monte que pendant la parole, et un limiteur protège des
    éclats (« crête » au-delà de 0,9).
    """

    CIBLE = 0.1                          # niveau moyen de parole visé : −20 dBFS
    GAIN_MIN, GAIN_MAX = 0.25, 63.0      # de −12 à +36 dB
    CONSTANTE_S = 2.5                    # mémoire du niveau moyen
    CONSTANTE_DEBUT_S = 0.3              # pendant la première seconde de parole
    PENTE_DB_S = 40.0                    # vitesse maximale de variation du gain

    retenus: dict = {}                   # micro → gain trouvé (pour la session)

    def __init__(self, micro: str | None = None) -> None:
        self.micro = micro or ""
        self.gain = float(self.retenus.get(self.micro, 1.0))
        self._niveau: float | None = None   # puissance moyenne de la parole (avant gain)
        self._parle_s = 0.0
        self.limitations = 0

    def traiter(self, bloc: np.ndarray, parole: bool) -> np.ndarray:
        duree = len(bloc) / FREQUENCE
        depart = self.gain
        if parole:
            puissance = float(np.mean(bloc ** 2)) + 1e-12
            constante = self.CONSTANTE_DEBUT_S if self._parle_s < 1.0 else self.CONSTANTE_S
            alpha = min(1.0, duree / constante)
            self._niveau = puissance if self._niveau is None else (1 - alpha) * self._niveau + alpha * puissance
            self._parle_s += duree
            voulu = min(self.GAIN_MAX, max(self.GAIN_MIN, self.CIBLE / np.sqrt(self._niveau)))
            pente = self.PENTE_DB_S * (1.5 if self._parle_s < 1.0 else 1.0)
            pas = 10 ** (pente * duree / 20)
            self.gain = min(voulu, self.gain * pas) if voulu > self.gain else max(voulu, self.gain / pas)
        # Le gain glisse d'un bout à l'autre du bloc : aucune marche audible.
        rampe = np.linspace(depart, self.gain, len(bloc), endpoint=False, dtype=np.float32) \
            if depart != self.gain else np.float32(self.gain)
        sortie = bloc * rampe
        crete = float(np.max(np.abs(sortie))) if sortie.size else 0.0
        if crete > 0.9:                                  # limiteur, réservé aux éclats
            sortie = sortie * (0.9 / crete)
            self.gain *= 0.9 / crete
            self.limitations += 1
        return sortie

    def retenir(self) -> None:
        """Fin d'appel ou d'enregistrement : le gain trouvé servira de départ la prochaine fois."""
        if self.gain != 1.0:
            # Un peu en retrait (et +20 dB au plus) : mieux vaut démarrer un peu
            # bas que saturer, ou souffler fort avant les premiers mots.
            self.retenus[self.micro] = min(10.0, max(1.0, self.gain * 0.7))


# ================================================================ la chaîne

class TraitementVoix:
    """
    Chaîne complète, branchée entre le micro et l'encodeur.

    Le haut-parleur dépose ce qu'il joue (`jouer`), le micro fait traiter ce
    qu'il capte (`capter`). Les deux vivent dans des fils audio distincts :
    la file de référence est protégée par un verrou. Les deux horloges
    avancent de 20 ms en 20 ms ; l'écart fixe entre elles est absorbé par la
    longueur du filtre d'écho.
    """

    # −65 dBFS (−55 jusqu'en 17.15) : un micro de portable réglé bas livre une
    # voix vers −60 dBFS ; elle était prise pour du silence et rien ne partait.
    # La réduction de bruit (présence de parole) reste juge du reste.
    PLANCHER_PAROLE = 10 ** (-65 / 20)

    def __init__(self, echo: bool = True, bruit: bool = True, gain: bool = True,
                 micro: str | None = None) -> None:
        self.coupe_bas = CoupeBas()
        self.echo = AnnuleurEcho() if echo else None
        # La réduction de bruit sert de DÉTECTEUR de parole même quand on ne
        # l'applique pas (17.17.3) : le gain ne doit monter que sur la voix.
        self.bruit = ReducteurBruit() if (bruit or gain or echo) else None
        self.reduire_bruit = bool(bruit)
        self.gain = GainAutomatique(micro) if gain else None
        self._reference: collections.deque[np.ndarray] = collections.deque(maxlen=20)
        self._verrou = threading.Lock()
        self.parole = False
        self._suspension = 0

    @property
    def actif(self) -> bool:
        return any((self.echo, self.reduire_bruit, self.gain))

    def jouer(self, pcm: bytes) -> None:
        """Appelé par le haut-parleur pour chaque trame jouée."""
        if self.echo is None:
            return
        signal = _vers_float(pcm)
        with self._verrou:
            for i in range(0, len(signal) - BLOC + 1, BLOC):
                self._reference.append(signal[i:i + BLOC])

    def capter(self, pcm: bytes) -> bytes:
        """Trame du micro (20 ms) → trame traitée."""
        signal = self.coupe_bas.traiter(_vers_float(pcm))
        sortie = []
        for i in range(0, len(signal) - BLOC + 1, BLOC):
            bloc = signal[i:i + BLOC]
            residuel = None
            if self.echo is not None:
                with self._verrou:
                    reference = self._reference.popleft() if self._reference else np.zeros(BLOC, np.float32)
                bloc = self.echo.traiter(bloc, reference)
                # L'écho que le filtre n'a pas su retirer est estimé à une
                # fraction de l'écho prédit : la réduction de bruit l'atténue.
                residuel = 0.3 * self.echo.echo_spectre
            niveau_brut = float(np.sqrt(np.mean(bloc ** 2)))
            if self.bruit is not None:
                filtre = self.bruit.traiter(bloc, residuel, reduire=self.reduire_bruit)
                if self.reduire_bruit or residuel is not None:
                    bloc = filtre                      # bruit et écho, ou l'écho seul
                parole = self.bruit.presence >= 0.04
            else:
                parole = niveau_brut > 0.01
            # Plancher absolu (≈ −55 dBFS) : un simple souffle de micro n'est
            # jamais de la parole, et ne doit pas faire monter le gain (17.8).
            parole = parole and niveau_brut > self.PLANCHER_PAROLE
            # Une syllabe s'achève en douceur : la parole est tenue 200 ms.
            self._suspension = 20 if parole else max(0, self._suspension - 1)
            self.parole = self._suspension > 0
            if self.gain is not None:
                bloc = self.gain.traiter(bloc, parole)
            sortie.append(bloc)
        return _vers_pcm(np.concatenate(sortie)) if sortie else pcm

    def retenir(self) -> None:
        if self.gain is not None:
            self.gain.retenir()

    def etat(self) -> dict:
        return {"echo": self.echo is not None, "bruit": self.reduire_bruit,
                "gain": self.gain is not None,
                "erle_db": round(self.echo.erle_db, 1) if self.echo else None,
                "gain_x": round(self.gain.gain, 2) if self.gain else None}
