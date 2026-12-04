"""
nkul/core/media/peripheriques.py — Micro et haut-parleur réels.

Pourquoi ce module (17.8) : un enregistrement qui ne rendait qu'un souffle
puis le silence. Trois défauts y concouraient, tous corrigés ici :

  * aucun moyen de CHOISIR son micro — NKUL prenait celui du système, parfois
    une entrée muette (micro de webcam débranchée, « mixage stéréo »…) ;
  * le micro était ouvert à 16 kHz en paquets de 320 échantillons exactement :
    un pilote qui refuse 16 kHz faisait échouer l'ouverture, et un pilote qui
    livre d'autres tailles de paquets voyait TOUTES ses trames jetées ;
  * rien ne montrait le son brut : la jauge affichait le son déjà traité, où un
    souffle amplifié ressemble à une voix.

Le micro est désormais ouvert à 16 kHz si possible, sinon à la fréquence
propre du périphérique (rééchantillonnée), en mono ou en stéréo ; le flux est
redécoupé en trames de 20 ms exactes. `spectre()` et `niveau_db()` servent le
diagnostic visuel de l'interface.

Les périphériques sont mémorisés par NOM : leurs numéros changent d'un
démarrage à l'autre, ou quand on branche un casque.
"""

from __future__ import annotations

import logging
import threading

import numpy as np

from .devices import ECHANTILLONS_TRAME, FREQUENCE, OCTETS_TRAME_MIC, TRAME_MS

journal = logging.getLogger("nkul.media.peripheriques")

try:
    import sounddevice
    HAS_AUDIO = True
except Exception:                                   # pragma: no cover - dépend de l'installation
    sounddevice = None
    HAS_AUDIO = False

# Flux ouverts (17.12.1) : référencés ici jusqu'à leur fermeture EXPLICITE.
# Journal du 06/11 : plantage natif (0xc000001d) dans un fil du pilote audio
# pendant une collecte du ramasse-miettes. Un micro ou un haut-parleur oublié
# formait un cycle (le flux tient son rappel, qui tient l'objet, qui tient le
# flux) ; le ramasse-miettes le détruisait — donc fermait le flux PortAudio —
# pendant que le fil du pilote exécutait ce même rappel. Retenus ici, ils ne
# sont plus jamais détruits par le ramasse-miettes, seulement par arreter().
FLUX_OUVERTS: set = set()
_verrou_flux = threading.Lock()


def retenir(flux) -> None:
    with _verrou_flux:
        FLUX_OUVERTS.add(flux)


def relacher(flux) -> None:
    with _verrou_flux:
        FLUX_OUVERTS.discard(flux)


# Choix de l'utilisateur ; None = périphérique par défaut du système.
PREFERENCES: dict[str, str | None] = {"entree": None, "sortie": None}
SEUIL_MUET_DB = -58.0          # en dessous, le micro ne capte pratiquement rien


def appliquer(config) -> None:
    """Reprend le choix des réglages (calls.micro, calls.haut_parleur)."""
    PREFERENCES["entree"] = config.get("calls.micro") or None
    PREFERENCES["sortie"] = config.get("calls.haut_parleur") or None


# ================================================================ inventaire

def lister(genre: str, toutes_api: bool = False) -> list[dict]:
    """
    Périphériques d'entrée (« entree ») ou de sortie (« sortie »).

    Chaque entrée : {"nom", "index", "api", "defaut"}. Un même micro apparaît
    sous Windows une fois par interface (MME, DirectSound, WASAPI…) : on ne
    garde que la première occurrence d'un nom, dans l'ordre de PortAudio, qui
    place MME — la plus tolérante — en tête.
    """
    if not HAS_AUDIO:
        return []
    cle = "max_input_channels" if genre == "entree" else "max_output_channels"
    try:
        appareils = sounddevice.query_devices()
        apis = sounddevice.query_hostapis()
        defaut = sounddevice.default.device[0 if genre == "entree" else 1]
    except Exception:
        return []
    vus, liste = set(), []
    for index, appareil in enumerate(appareils):
        if appareil.get(cle, 0) <= 0:
            continue
        nom = str(appareil.get("name", f"#{index}")).strip()
        try:
            api = apis[appareil["hostapi"]]["name"]
        except Exception:
            api = ""
        if not toutes_api:
            if nom in vus:
                continue
            vus.add(nom)
        liste.append({"nom": nom, "index": index, "api": api, "defaut": index == defaut,
                      "canaux": int(appareil.get(cle, 1) or 1)})
    return liste


def nom_avec_api(nom: str, api: str) -> str:
    """Choix mémorisé qui désigne aussi l'interface : « Micro (Realtek) [Windows WASAPI] »."""
    return f"{nom} [{api}]" if api else nom


def resoudre(nom: str | None, genre: str):
    """Numéro PortAudio d'un périphérique choisi par son nom ; None = défaut."""
    if not nom:
        return None
    for appareil in lister(genre):
        if appareil["nom"] == nom:
            return appareil["index"]
    # Choix précisant l'interface (17.11) : sous Windows, un même micro peut
    # être muet par MME et capter par WASAPI — la recherche le retient ainsi.
    for appareil in lister(genre, toutes_api=True):
        if nom_avec_api(appareil["nom"], appareil["api"]) == nom:
            return appareil["index"]
    journal.warning("périphérique %r introuvable : celui du système est employé", nom)
    return None


# ============================================================ rééchantillonnage

def filtre_passe_bas(coupure: float, longueur: int) -> np.ndarray:
    """Sinus cardinal fenêtré (Kaiser β = 8 : ≈ −80 dB hors bande) ; coupure en fraction de la fréquence d'entrée."""
    n = np.arange(longueur) - (longueur - 1) / 2
    noyau = 2 * coupure * np.sinc(2 * coupure * n) * np.kaiser(longueur, 8.0)
    return (noyau / np.sum(noyau)).astype(np.float32)


class Reechantillonneur:
    """
    Changement de fréquence continu d'un bloc à l'autre (sans audioop).

    17.17.2 : en ABAISSANT la fréquence (micro à 48 kHz → 16 kHz), le signal
    est d'abord filtré sous la nouvelle limite (7,2 kHz pour 16 kHz). Sans ce
    filtre, tout ce qui dépassait 8 kHz — cymbales, aigus de la musique, mais
    aussi les « s » et les « ch » de la voix — revenait replié en fausses notes
    dans la bande audible : un son de 10 kHz ressortait à 6 kHz presque aussi
    fort (−13,5 dB au lieu du silence). D'où le son métallique et « sale ».
    """

    def __init__(self, depuis: int, vers: int) -> None:
        self.depuis, self.vers = depuis, vers
        self._position = 0.0            # position du prochain échantillon de sortie
        self._dernier = 0.0
        self._filtre = None
        if vers < depuis:
            rapport = depuis / vers
            longueur = int(np.ceil(rapport * 24)) | 1          # ~73 coefficients pour 48 → 16 kHz
            self._filtre = filtre_passe_bas(0.45 / rapport, longueur)
            self._memoire = np.zeros(longueur - 1, np.float32)
            self._retard = (longueur - 1) // 2

    def _filtrer(self, signal: np.ndarray) -> np.ndarray:
        entree = np.concatenate([self._memoire, signal])
        self._memoire = entree[-(len(self._filtre) - 1):]
        return np.convolve(entree, self._filtre, mode="valid").astype(np.float32)

    def convertir(self, signal: np.ndarray) -> np.ndarray:
        if self.depuis == self.vers or signal.size == 0:
            return signal.astype(np.float32)
        signal = signal.astype(np.float32)
        if self._filtre is not None:
            signal = self._filtrer(signal)
        x = np.concatenate([[self._dernier], signal])
        pas = self.depuis / self.vers
        positions = np.arange(self._position, len(x) - 1, pas)
        sortie = np.interp(positions, np.arange(len(x)), x).astype(np.float32)
        self._position = (positions[-1] + pas - (len(x) - 1)) if positions.size else self._position - (len(x) - 1)
        self._dernier = float(x[-1])
        return sortie


class SelecteurCanal:
    """
    Le canal le plus fort d'un micro à plusieurs canaux — sans en changer à
    tout instant (17.17.2). Choisi paquet par paquet, il pouvait sauter d'un
    micro du réseau à l'autre toutes les 20 ms : chaque saut était un clic
    audible, la musique en était hachée. On ne change plus que si un autre
    canal est nettement plus fort (6 dB) pendant un quart de seconde.
    """

    def __init__(self) -> None:
        self.canal: int | None = None
        self._energies: np.ndarray | None = None

    def choisir(self, bloc: np.ndarray) -> np.ndarray:
        if bloc.ndim == 1 or bloc.shape[1] == 1:
            return bloc.reshape(-1).astype(np.float32)
        energies = np.mean(bloc.astype(np.float32) ** 2, axis=0)
        if self._energies is None or self._energies.shape != energies.shape:
            self._energies, self.canal = energies, int(np.argmax(energies))
        else:
            self._energies = 0.85 * self._energies + 0.15 * energies
            meilleur = int(np.argmax(self._energies))
            if meilleur != self.canal and self._energies[meilleur] > 4.0 * self._energies[self.canal]:
                self.canal = meilleur
        return bloc[:, self.canal].astype(np.float32)


def reduire_canaux(bloc: np.ndarray) -> np.ndarray:
    """
    Plusieurs canaux → un seul : le canal le plus fort, non la moyenne (17.11).

    Bien des micros « stéréo » (réseaux de micros des portables, cartes à
    deux entrées dont une seule est branchée) livrent un canal vide : la
    moyenne divisait la voix par deux, et un canal en opposition de phase
    pouvait l'annuler presque entièrement.
    """
    if bloc.ndim == 1 or bloc.shape[1] == 1:
        return bloc.reshape(-1)
    energies = np.mean(bloc.astype(np.float32) ** 2, axis=0)
    return bloc[:, int(np.argmax(energies))].astype(np.float32)


def sonder_micros(duree_s: float = 0.7, ecouter=None) -> list[dict]:  # pragma: no cover - matériel
    """
    Écoute brièvement CHAQUE entrée, sur chaque interface de Windows, et
    rapporte ce qu'elle capte : [{"nom", "api", "index", "choix", "niveau_db"}],
    du plus fort au plus faible. ``ecouter(index)`` (tests) remplace la capture.

    Rapport 17.10 : « le système accède au micro mais il n'y a presque pas de
    son (−70 dB) ». L'entrée par défaut est souvent la prise jack vide ou un
    micro coupé, quand le micro intégré capte très bien — encore fallait-il
    savoir lequel.
    """
    resultats = []
    for appareil in lister("entree", toutes_api=True):
        if "WDM-KS" in appareil["api"]:
            continue            # interface noyau : capricieuse, et en double des autres
        try:
            if ecouter is not None:
                bloc = ecouter(appareil["index"])
            else:
                infos = sounddevice.query_devices(appareil["index"], "input")
                frequence = int(infos.get("default_samplerate") or 48_000)
                canaux = max(1, min(8, int(infos.get("max_input_channels") or 1)))
                bloc = sounddevice.rec(int(frequence * duree_s), samplerate=frequence,
                                       channels=canaux, dtype="int16",
                                       device=appareil["index"], blocking=True)
            signal = reduire_canaux(np.asarray(bloc).reshape(len(bloc), -1))
            # On écarte le premier dixième : l'ouverture du pilote claque parfois.
            utile = signal[len(signal) // 10:]
            niveaux = [niveau_db(utile[i:i + 320].astype("<i2").tobytes())
                       for i in range(0, max(1, len(utile) - 320), 320)]
            niveau = max(niveaux) if niveaux else -100.0
        except Exception as exc:
            journal.info("sondage du micro %s (%s) impossible : %s",
                         appareil["nom"], appareil["api"], exc)
            continue
        resultats.append({"nom": appareil["nom"], "api": appareil["api"],
                          "index": appareil["index"], "niveau_db": round(niveau, 1),
                          "choix": nom_avec_api(appareil["nom"], appareil["api"]),
                          "defaut": appareil["defaut"]})
    resultats.sort(key=lambda r: r["niveau_db"], reverse=True)
    return resultats


def meilleur_micro(resultats: list[dict]) -> dict | None:
    """Le micro qui capte vraiment (au-dessus du seuil), le plus fort ; sinon None."""
    # « Mix stéréo » et consorts captent le son de l'ordinateur, pas la voix.
    boucles = ("mix", "what u hear", "loopback", "bouclage", "ce que vous entendez")
    utiles = [r for r in resultats if r["niveau_db"] >= SEUIL_MUET_DB
              and not any(b in r["nom"].lower() for b in boucles)]
    return utiles[0] if utiles else None


# ===================================================================== micro

class SourceMicro:
    """
    Micro réel : livre des trames PCM 16 bits, 16 kHz mono, de 20 ms EXACTES.

    `on_brut(pcm)` (facultatif) reçoit les mêmes trames — avant tout
    traitement — pour la jauge et le spectre de l'interface.
    """

    def __init__(self, peripherique: str | None = None, on_brut=None, frequence: int = FREQUENCE) -> None:
        self.peripherique = peripherique if peripherique is not None else PREFERENCES["entree"]
        # 16 kHz pour la voix ; 48 kHz pour un enregistrement « Musique » (17.17.2).
        self.echantillonnage = int(frequence)
        self.taille_trame = self.echantillonnage * TRAME_MS // 1000
        self.on_brut = on_brut
        self._flux = None
        self._reste = np.zeros(0, np.float32)
        self._conv: Reechantillonneur | None = None
        self._selecteur = SelecteurCanal()
        self.frequence_reelle: int | None = None
        self.canaux = 1
        self.description = ""
        self.api = ""
        self._verrou = threading.Lock()

    def demarrer(self, rappel) -> None:        # pragma: no cover - matériel
        if not HAS_AUDIO:
            raise RuntimeError("Capture du son indisponible : pip install sounddevice")
        index = resoudre(self.peripherique, "entree")
        try:
            infos = sounddevice.query_devices(index, "input")
            natif = int(infos.get("default_samplerate") or 48_000)
            canaux_max = int(infos.get("max_input_channels") or 1)
            self.description = str(infos.get("name", ""))
            self.api = str(sounddevice.query_hostapis()[infos["hostapi"]]["name"])
        except Exception:
            natif, canaux_max = 48_000, 1
        derniere = None
        # 17.15.1 — TOUS les canaux d'abord, à la fréquence propre du micro.
        # Ouvert en mono, un « réseau de microphones » de portable ne livrait
        # que son premier canal — souvent vide : « le micro ne capte presque
        # rien » alors que d'autres logiciels l'entendaient bien. Le canal le
        # plus fort est ensuite retenu (reduire_canaux).
        for frequence in dict.fromkeys((natif, self.echantillonnage, 48_000, 44_100)):
            for canaux in dict.fromkeys((min(8, canaux_max), min(2, canaux_max), 1)):
                try:
                    self._ouvrir(index, frequence, canaux, rappel)
                    journal.info("micro ouvert : %s, %d Hz, %d canal(aux)",
                                 self.description or "par défaut", frequence, canaux)
                    return
                except Exception as exc:
                    derniere = exc
                    if self._flux is not None:
                        relacher(self._flux)        # ouverture ratée : on le rend
                    self._flux = None
        raise RuntimeError(f"Micro impossible à ouvrir : {derniere}")

    def _ouvrir(self, index, frequence: int, canaux: int, rappel) -> None:  # pragma: no cover
        self.frequence_reelle, self.canaux = frequence, canaux
        self._conv = Reechantillonneur(frequence, self.echantillonnage)
        self._reste = np.zeros(0, np.float32)

        def _cb(donnees, _trames, _temps, _etat):
            try:
                self.recevoir(bytes(donnees), rappel)
            except Exception:
                journal.exception("trame du micro")

        self._flux = sounddevice.RawInputStream(
            device=index, samplerate=frequence, channels=canaux, dtype="int16",
            blocksize=frequence * TRAME_MS // 1000, callback=_cb, latency="low")
        retenir(self._flux)
        self._flux.start()

    def recevoir(self, donnees: bytes, rappel) -> None:
        """Paquet du pilote (taille quelconque) → trames de 20 ms à 16 kHz mono."""
        signal = np.frombuffer(donnees, dtype="<i2").astype(np.float32)
        if self.canaux > 1:
            signal = self._selecteur.choisir(signal.reshape(-1, self.canaux))
        if self._conv is not None:
            signal = self._conv.convertir(signal)
        with self._verrou:
            self._reste = np.concatenate([self._reste, signal])
            trames = []
            while self._reste.size >= self.taille_trame:
                trames.append(self._reste[:self.taille_trame])
                self._reste = self._reste[self.taille_trame:]
        for trame in trames:
            pcm = np.clip(np.round(trame), -32768, 32767).astype("<i2").tobytes()
            if self.on_brut is not None:
                try:
                    self.on_brut(pcm)
                except Exception:
                    pass
            rappel(pcm)

    def arreter(self) -> None:                 # pragma: no cover - matériel
        if self._flux is not None:
            try:
                self._flux.stop()
                self._flux.close()
            except Exception:
                pass
            relacher(self._flux)
            self._flux = None


# =============================================================== haut-parleur

class _SortieAdaptee:
    """Ouvre la sortie à la fréquence voulue, sinon à celle du périphérique."""

    def __init__(self, frequence: int, peripherique: str | None, flottant: bool) -> None:
        self.frequence = frequence
        self.peripherique = peripherique if peripherique is not None else PREFERENCES["sortie"]
        self.flottant = flottant
        self._flux = None
        self.frequence_reelle = None

    def demarrer(self, fournir) -> None:       # pragma: no cover - matériel
        if not HAS_AUDIO:
            raise RuntimeError("Restitution du son indisponible : pip install sounddevice")
        index = resoudre(self.peripherique, "sortie")
        try:
            natif = int(sounddevice.query_devices(index, "output").get("default_samplerate") or 48_000)
        except Exception:
            natif = 48_000
        derniere = None
        for frequence in dict.fromkeys((self.frequence, natif, 48_000, 44_100)):
            try:
                self._ouvrir(index, frequence, fournir)
                return
            except Exception as exc:
                derniere = exc
                if self._flux is not None:
                    relacher(self._flux)
                self._flux = None
        raise RuntimeError(f"Haut-parleur impossible à ouvrir : {derniere}")

    def _ouvrir(self, index, frequence: int, fournir) -> None:   # pragma: no cover - matériel
        self.frequence_reelle = frequence
        source = self.frequence
        conv = Reechantillonneur(source, frequence) if frequence != source else None
        tampon = {"x": np.zeros(0, np.float32)}

        def produire(n: int) -> np.ndarray:
            """n échantillons à la fréquence du périphérique (flottants −1..1)."""
            if conv is None:
                return self._lire(fournir, n)
            while tampon["x"].size < n:
                demande = max(64, int(n * source / frequence) + 2)
                tampon["x"] = np.concatenate([tampon["x"], conv.convertir(self._lire(fournir, demande))])
            sortie, tampon["x"] = tampon["x"][:n], tampon["x"][n:]
            return sortie

        if self.flottant:
            def _cb(sortie, trames, _t, _e):
                sortie[:, 0] = produire(trames)
            self._flux = sounddevice.OutputStream(device=index, samplerate=frequence, channels=1,
                                                  dtype="float32", callback=_cb)
        else:
            def _cb(sortie, trames, _t, _e):
                sortie[:] = (np.clip(produire(trames), -1, 1) * 32767).astype("<i2").tobytes()
            self._flux = sounddevice.RawOutputStream(
                device=index, samplerate=frequence, channels=1, dtype="int16",
                blocksize=frequence * TRAME_MS // 1000, callback=_cb, latency="low")
        retenir(self._flux)
        self._flux.start()

    def _lire(self, fournir, n: int) -> np.ndarray:
        donnees = fournir(n if self.flottant else n * 2)
        if self.flottant:
            return np.asarray(donnees, np.float32)
        return np.frombuffer(bytes(donnees), dtype="<i2").astype(np.float32) / 32768.0

    def arreter(self) -> None:                 # pragma: no cover - matériel
        if self._flux is not None:
            try:
                self._flux.stop()
                self._flux.close()
            except Exception:
                pass
            relacher(self._flux)
            self._flux = None


class SortieHautParleur(_SortieAdaptee):
    """Haut-parleur des appels : `fournir(octets)` rend du PCM 16 bits à 16 kHz."""

    def __init__(self, peripherique: str | None = None) -> None:
        super().__init__(FREQUENCE, peripherique, flottant=False)


class SortieSon(_SortieAdaptee):
    """Lecture d'un message : `fournir(n)` rend n flottants à la fréquence donnée."""

    def __init__(self, frequence: int, peripherique: str | None = None) -> None:
        super().__init__(frequence, peripherique, flottant=True)


# ================================================================ diagnostic

def niveau_db(pcm: bytes) -> float:
    """Niveau efficace d'une trame, en dBFS (−100 pour le silence numérique)."""
    signal = np.frombuffer(pcm, dtype="<i2").astype(np.float32) / 32768.0
    if signal.size == 0:
        return -100.0
    rms = float(np.sqrt(np.mean(signal ** 2)))
    return float(max(-100.0, 20 * np.log10(rms + 1e-10)))


_BORNES = np.geomspace(80, 7_800, 25)          # 24 bandes logarithmiques


def spectre(pcm: bytes, bandes: int = 24) -> list[float]:
    """Énergie de chaque bande, ramenée entre 0 (−90 dB) et 1 (0 dB)."""
    signal = np.frombuffer(pcm, dtype="<i2").astype(np.float32) / 32768.0
    if signal.size < 32:
        return [0.0] * bandes
    fenetre = np.hanning(signal.size).astype(np.float32)
    puissance = np.abs(np.fft.rfft(signal * fenetre)) ** 2 / (signal.size / 4)
    frequences = np.fft.rfftfreq(signal.size, 1 / FREQUENCE)
    bornes = np.geomspace(80, 7_800, bandes + 1)
    valeurs = []
    for bas, haut in zip(bornes[:-1], bornes[1:]):
        masque = (frequences >= bas) & (frequences < haut)
        p = float(puissance[masque].mean()) if masque.any() else float(
            puissance[np.argmin(np.abs(frequences - bas))])
        valeurs.append(float(min(1.0, max(0.0, (10 * np.log10(p + 1e-12) + 90) / 90))))
    return valeurs


__all__ = ["FLUX_OUVERTS", "relacher", "retenir", "PREFERENCES", "SEUIL_MUET_DB", "SourceMicro", "meilleur_micro", "nom_avec_api",
           "reduire_canaux", "sonder_micros", "SortieHautParleur", "SortieSon",
           "Reechantillonneur", "appliquer", "lister", "niveau_db", "resoudre", "spectre",
           "OCTETS_TRAME_MIC"]
