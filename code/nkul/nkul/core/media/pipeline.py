"""
nkul/core/media/pipeline.py — Chaîne média d'un appel.

Deux chaînes, indépendantes :

    Audio : micro → écho/bruit/gain → détection de parole → Opus (+ redondance)
            → session.send_frame
            session → tampon de gigue → Opus → réserve → haut-parleur
            (perte : copie redondante, sinon dissimulation)

    Vidéo : caméra → lumière/netteté → mise à l'échelle → VP9/H.264/H.265 à
            débit tenu → fragments espacés → session.send_frame
            fragments → réassemblage → décodage → interface
            (image perdue : demande d'image clé)

Contrainte de conception : les rappels du micro et du haut-parleur, comme la
boucle de capture vidéo, s'exécutent dans des FILS distincts de la boucle
asyncio. Tout ce qui touche au réseau y est donc renvoyé par
`loop.call_soon_threadsafe` : appeler le transport UDP depuis un autre fil
échouerait sans bruit.

Les sources sont injectables : le matériel réel en production, des sources
synthétiques pour éprouver toute la chaîne sans microphone ni caméra.

Compatibilité : un correspondant qui n'annonce pas « v2 » (NKUL < 17.3) reçoit
la vidéo en JPEG brut comme avant ; qui n'annonce pas « red » ne reçoit pas de
redondance audio.
"""

from __future__ import annotations

import collections
import struct
import sys
import threading
import time

from .devices import (
    AudioCodec, ECHANTILLONS_TRAME, FREQUENCE, HAS_AUDIO, HAS_OPUS,
    LARGEUR_ECHANTILLON, OCTETS_TRAME_MIC, est_silence, niveau_sonore,
)
from . import codecs as _codecs
from .flow import RESOLUTIONS, redondance_conseillee
try:
    from .traitement import TraitementVoix
except ImportError:                     # numpy absent : l'application Android
    class TraitementVoix:               # type: ignore[no-redef]
        """
        Sans numpy, la voix passe sans traitement. C'est le cas sur Android, où
        le téléphone applique lui-même l'annulation d'écho, la réduction de
        bruit et le gain (source « communication vocale »).
        """
        actif = False
        parole = True

        def __init__(self, echo: bool = True, bruit: bool = True, gain: bool = True,
                     micro: str | None = None) -> None:
            self.gain = None

        def jouer(self, pcm: bytes) -> None:
            pass

        def capter(self, pcm: bytes) -> bytes:
            return pcm

        def retenir(self) -> None:
            pass

        def etat(self) -> dict:
            return {"echo": False, "bruit": False, "gain": False,
                    "erle_db": None, "gain_x": None, "par": "téléphone"}

try:
    import cv2
    HAS_CAMERA_LIB = True
except Exception:                          # pragma: no cover - dépendance facultative
    cv2 = None
    HAS_CAMERA_LIB = False

# ------------------------------------------------------------------ codecs

CODEC_PCM = 0
CODEC_OPUS = 1
CODEC_OPUS_RED = 2          # Opus + copies des trames précédentes (17.3+)


def codecs_locaux() -> list[str]:
    """
    Ce que ce nœud sait RÉELLEMENT décoder — annoncé au correspondant.

    Sous Windows, `opuslib` s'importe même lorsque la bibliothèque Opus native
    manque : seul la création du décodeur échoue. On éprouve donc chaque codec
    (Opus par PyAV, qui embarque libopus, ou à défaut opuslib).

    L'ordre compte : les versions < 17.3 ne lisent que les quatre premiers
    éléments et n'y cherchent que « opus ».
    """
    inventaire = _codecs.inventaire()
    opus = inventaire.get("opus") or AudioCodec().decodeur is not None
    liste = ["pcm"] + (["opus", "red"] if opus else [])
    liste.append("v2")
    liste += _codecs.codecs_video_locaux()
    return liste


class _Opus:
    """Opus par PyAV (libopus embarquée), sinon par opuslib, sinon rien."""

    def __init__(self) -> None:
        self.encodeur = self.decodeur = None
        self._ancien = None
        if _codecs.inventaire().get("opus"):
            try:
                self.encodeur = _codecs.EncodeurOpus()
                self.decodeur = _codecs.DecodeurOpus()
            except Exception:
                self.encodeur = self.decodeur = None
        if self.encodeur is None:
            ancien = AudioCodec()
            if ancien.opus is not None:
                self._ancien = ancien

    @property
    def disponible(self) -> bool:
        return self.encodeur is not None or self._ancien is not None

    def regler_debit(self, debit: int) -> None:
        if self.encodeur is not None:
            self.encodeur.regler_debit(debit)
        elif self._ancien is not None:
            self._ancien.regler_debit(debit)

    def encoder(self, pcm: bytes) -> bytes:
        if self.encodeur is not None:
            return self.encodeur.encoder(pcm)
        return self._ancien.encoder(pcm)

    def decoder(self, trame: bytes) -> bytes | None:
        if self.decodeur is not None:
            return self.decodeur.decoder(trame)
        if self._ancien is not None and self._ancien.decodeur is not None:
            return self._ancien.decoder(trame)
        return None


# ================================================================ audio

# Micro et haut-parleur réels : voir peripheriques.py (choix, fréquences, découpage).
try:
    from .peripheriques import SEUIL_MUET_DB, SourceMicro, SortieHautParleur  # noqa: E402
except ImportError:                     # numpy absent (Android) : périphériques fournis par l'hôte
    SEUIL_MUET_DB = -58.0
    SourceMicro = SortieHautParleur = None


# Mesure du niveau du micro, appelée 50 fois par seconde : le choix de la
# méthode est fait une fois pour toutes au chargement. (Un import raté n'est
# pas mémorisé par Python : le retenter à chaque trame coûtait des
# millisecondes — sur téléphone, plus que la trame elle-même.)
try:
    from .peripheriques import niveau_db as _niveau_numpy
except ImportError:                     # Android : pas de numpy
    _niveau_numpy = None
try:
    import audioop as _audioop          # C, présent jusqu'à Python 3.12
except ImportError:
    _audioop = None


def _niveau_db(pcm: bytes) -> float:
    """Niveau efficace d'une trame en dBFS, avec ou sans numpy (Android)."""
    if _niveau_numpy is not None:
        return _niveau_numpy(pcm)
    import math
    n = len(pcm) // 2
    if n == 0:
        return -100.0
    if _audioop is not None:
        rms = _audioop.rms(pcm[:n * 2], 2) / 32768.0
    else:
        echantillons = struct.unpack(f"<{n}h", pcm[:n * 2])
        rms = math.sqrt(sum(e * e for e in echantillons) / n) / 32768.0
    return max(-100.0, 20 * math.log10(rms + 1e-10))


class AudioPipeline:
    """Micro → réseau → haut-parleur, pour une session d'appel."""

    RESERVE_TRAMES = 15                        # 300 ms au plus en attente de lecture
    RESERVE_CIBLE = 3                          # 60 ms : au-delà, on rattrape le retard
    SILENCE_TOUTES_LES = 10                    # une trame de confort par 200 ms de silence

    def __init__(self, session, loop, opus_distant: bool,
                 source=None, sortie=None, on_niveau=None,
                 traitement: dict | None = None) -> None:
        self.session = session
        self.loop = loop
        self.opus = _Opus()
        # N'employer Opus que si le correspondant sait le décoder : sinon il
        # prendrait des octets compressés pour du son brut — un bruit strident.
        self.opus_sortant = bool(self.opus.disponible and opus_distant)
        self.redondance_permise = self.opus_sortant and "red" in session.codecs_distants
        self.source = source if source is not None else (SourceMicro() if HAS_AUDIO else None)
        self.sortie = sortie if sortie is not None else (SortieHautParleur() if HAS_AUDIO else None)
        self.on_niveau = on_niveau
        self.muet = False
        reglages = {"echo": True, "bruit": True, "gain": True, **(traitement or {})}
        self.traitement = TraitementVoix(**{k: bool(reglages[k]) for k in ("echo", "bruit", "gain")},
                                         micro=getattr(self.source, "peripherique", None))

        self._reserve: collections.deque[bytes] = collections.deque(
            maxlen=self.RESERVE_TRAMES)
        self._verrou = threading.Lock()
        self._precedente: bytes | None = None
        self._dissimulees = 0
        self._silences = 0
        self._recentes: collections.deque[bytes] = collections.deque(maxlen=2)  # pour la redondance
        self._copies: dict[int, bytes] = {}       # séquence → copie redondante reçue
        self._trop_plein = 0
        self._debit_regle = 0
        self.stats = {"trames_micro": 0, "trames_envoyees": 0, "trames_jouees": 0,
                      "trames_recues": 0, "codec_incompatible": 0, "recuperees": 0,
                      "rattrapees": 0, "trames_voix": 0, "trames_silence": 0,
                      "trames_jouees_son": 0}
        self.fabrique_micro = SourceMicro          # remplacée dans les essais
        self.micros_essayes: list[str] = []
        self.micro_ok = False
        self.haut_parleur_ok = False
        self.erreurs: list[str] = []
        self.duree_trame_ms = 0.0
        session.on_perte = self._sur_perte
        session.on_arrivee = self._sur_arrivee

    # ---------------------------------------------------------- démarrage

    def demarrer(self) -> dict:
        """Ouvre micro et haut-parleur ; chaque échec est rapporté, non levé."""
        if self.source is None:
            self.erreurs.append("Micro indisponible : installez « sounddevice ».")
        else:
            try:
                self.source.demarrer(self._sur_trame_micro)
                self.micro_ok = True
            except Exception as erreur:
                self.erreurs.append(f"Micro inaccessible : {erreur}")
        if self.sortie is None:
            self.erreurs.append("Haut-parleur indisponible : installez « sounddevice ».")
        else:
            try:
                self.sortie.demarrer(self._fournir_son)
                self.haut_parleur_ok = True
            except Exception as erreur:
                self.erreurs.append(f"Haut-parleur inaccessible : {erreur}")
        return self.etat()

    def changer_micro(self, choix: str | None) -> bool:
        """
        Bascule, en plein appel, sur un autre micro (17.15.1). Bloquant (ouverture
        du pilote) : à appeler hors de la boucle. False si le nouveau micro ne
        s'ouvre pas — l'ancien est alors rouvert.
        """
        ancien = self.source
        if ancien is not None:
            try:
                ancien.arreter()
            except Exception:
                pass
        nouveau = self.fabrique_micro(choix)
        try:
            nouveau.demarrer(self._sur_trame_micro)
        except Exception as erreur:
            self.erreurs.append(f"Micro « {choix} » : {erreur}")
            if ancien is not None:
                try:
                    ancien.demarrer(self._sur_trame_micro)
                except Exception:
                    self.micro_ok = False
            return False
        self.source = nouveau
        self.micro_ok = True
        self.micros_essayes.append(str(choix))
        if self.traitement.gain is not None:
            # Autre micro, autre sensibilité : on part du gain retenu pour lui.
            from .traitement import GainAutomatique
            self.traitement.gain = GainAutomatique(getattr(nouveau, "peripherique", None) or str(choix))
        self._max_brut, self._trames_fenetre = -100.0, 0
        return True

    def bilan(self) -> list[str]:
        """Où le son s'arrête : quelques lignes pour nkul-appels.log (17.15.1)."""
        s = self.stats
        source = self.source
        micro = (f"{getattr(source, 'description', '') or 'micro du système'}"
                 f"{' [' + source.api + ']' if getattr(source, 'api', '') else ''}"
                 f", {getattr(source, 'frequence_reelle', '?')} Hz, "
                 f"{getattr(source, 'canaux', '?')} canal(aux)") if source is not None else "aucun"
        sortie = self.sortie
        hp = (f"{getattr(sortie, 'peripherique', None) or 'haut-parleur du système'}, "
              f"{getattr(sortie, 'frequence_reelle', '?')} Hz") if sortie is not None else "aucun"
        lignes = [
            f"audio · micro : {micro}{'' if self.micro_ok else ' — NON OUVERT'}",
            f"audio · niveau brut du micro : maximum de l'appel {s.get('micro_db_max_appel', 'non mesuré')} dB,"
            f" 3 dernières s {s.get('micro_db_max', 'non mesuré')} dB (« muet » sous {SEUIL_MUET_DB:.0f} dB)",
            f"audio · trames captées {s['trames_micro']} · voix envoyées {s['trames_voix']}"
            f" · silences {s['trames_silence']} · codec {'opus' if self.opus_sortant else 'pcm'}",
            f"audio · trames reçues {s['trames_recues']} · jouées {s['trames_jouees']}"
            f" · haut-parleur : {hp}{'' if self.haut_parleur_ok else ' — NON OUVERT'}",
        ]
        if self.micros_essayes:
            lignes.append("audio · micro changé en cours d'appel : " + " → ".join(self.micros_essayes))
        if self.erreurs:
            lignes.append("audio · erreurs : " + " · ".join(self.erreurs[-4:]))
        return lignes

    def arreter(self) -> None:
        self.traitement.retenir()
        for organe in (self.source, self.sortie):
            if organe is not None:
                try:
                    organe.arreter()
                except Exception:
                    pass

    def etat(self) -> dict:
        return {"micro": self.micro_ok, "haut_parleur": self.haut_parleur_ok,
                "codec": "opus" if self.opus_sortant else "pcm",
                "debit_audio": self._debit_regle,
                "traitement": self.traitement.etat(),
                "erreurs": list(self.erreurs), **self.stats}

    # ------------------------------------------------------------- émission

    def _sur_trame_micro(self, pcm: bytes) -> None:
        """Appelé DANS LE FIL AUDIO : aucun appel réseau direct ici."""
        debut = time.perf_counter()
        try:
            self._traiter_trame_micro(pcm)
        finally:
            # Santé de la voix : temps passé sur chaque trame de 20 ms. Quand
            # le processeur est saturé (vidéo), il s'allonge — avant que des
            # trames ne se perdent. La vidéo s'en sert pour céder la place.
            duree = (time.perf_counter() - debut) * 1000
            self.duree_trame_ms = 0.9 * self.duree_trame_ms + 0.1 * duree
            self.stats["duree_trame_ms"] = round(self.duree_trame_ms, 2)

    def _surveiller_micro(self, pcm: bytes) -> None:
        """
        Micro muet pendant un appel (rapport 17.10 : « −70 dB ») : le niveau
        BRUT, avant le gain automatique, est observé par fenêtres de 3 s ; le
        changement d'état est signalé à l'interface par ``on_micro_muet``.
        """
        niveau = _niveau_db(pcm)
        self._max_brut = max(getattr(self, "_max_brut", -100.0), niveau)
        if niveau > self.stats.get("micro_db_max_appel", -100.0):
            self.stats["micro_db_max_appel"] = round(niveau, 1)
        self._trames_fenetre = getattr(self, "_trames_fenetre", 0) + 1
        if self._trames_fenetre < 150:
            return
        muet = self._max_brut < SEUIL_MUET_DB
        self.stats["micro_db_max"] = round(self._max_brut, 1)
        self._max_brut, self._trames_fenetre = -100.0, 0
        rappel = getattr(self, "on_micro_muet", None)
        if muet != getattr(self, "micro_muet", False) and not self.muet:
            self.micro_muet = muet
            if rappel is not None and not self.loop.is_closed():
                self._vers_boucle(rappel, muet)

    def _traiter_trame_micro(self, pcm: bytes) -> None:
        self.stats["trames_micro"] += 1
        if len(pcm) != OCTETS_TRAME_MIC:
            return
        self._surveiller_micro(pcm)
        if self.traitement.actif:
            try:
                pcm = self.traitement.capter(pcm)
                silence = not self.traitement.parole
            except Exception:
                silence = est_silence(pcm)
        else:
            silence = est_silence(pcm)
        if self.loop.is_closed():
            return                      # appel terminé : le fil audio s'arrête bientôt
        if self.on_niveau:
            self._vers_boucle(self.on_niveau, niveau_sonore(pcm))
        if self.muet or silence:
            self.stats["trames_silence"] += 1
            self._silences += 1
            self._recentes.clear()
            if self._silences % self.SILENCE_TOUTES_LES == 1:
                self._vers_boucle(self.session.send_silence)
            return
        self._silences = 0
        self.stats["trames_voix"] += 1
        if self.opus_sortant:
            self._regler_debit()
            trame = self.opus.encoder(pcm)
            if not trame:
                return
            copies = 0
            if self.redondance_permise:
                copies = min(redondance_conseillee(self.session.stats.perte_distante),
                             len(self._recentes))
            if copies:
                # [2][n][taille, copie]×n[trame] — la plus ancienne d'abord.
                anciennes = list(self._recentes)[-copies:]
                charge = bytes([CODEC_OPUS_RED, copies]) + b"".join(
                    struct.pack(">H", len(c)) + c for c in anciennes) + trame
            else:
                charge = bytes([CODEC_OPUS]) + trame
            self._recentes.append(trame)
        else:
            charge = bytes([CODEC_PCM]) + pcm
        self._vers_boucle(self._envoyer, charge)

    def _vers_boucle(self, fonction, *arguments) -> None:
        """Confie un appel à la boucle asyncio — sauf si elle est déjà fermée."""
        try:
            self.loop.call_soon_threadsafe(fonction, *arguments)
        except RuntimeError:
            pass

    def _regler_debit(self) -> None:
        """Le débit audio suit le palier décidé par le régulateur."""
        palier = self.session.debit.palier(video_demandee=self.session.video)
        voulu = palier.audio_bps
        if self.redondance_permise:
            voulu //= 1 + redondance_conseillee(self.session.stats.perte_distante)
        if abs(voulu - self._debit_regle) >= 2_000:
            self.opus.regler_debit(voulu)
            self._debit_regle = voulu

    def _envoyer(self, charge: bytes) -> None:
        if self.session.send_frame(charge):
            self.stats["trames_envoyees"] += 1

    # ------------------------------------------------------------ réception

    def recevoir(self, paquet) -> None:
        """Trame audio sortie du tampon de gigue (fil de la boucle asyncio)."""
        charge = paquet.payload
        if not charge:
            return
        codec, corps = charge[0], charge[1:]
        if codec == CODEC_OPUS_RED:
            corps = self._lire_redondance(paquet.sequence, corps, ranger=False)
            if corps is None:
                return
            codec = CODEC_OPUS
        if codec == CODEC_PCM:
            pcm = corps
        elif codec == CODEC_OPUS:
            pcm = self.opus.decoder(corps)
            if pcm is None:
                self.stats["codec_incompatible"] += 1
                return
        else:
            self.stats["codec_incompatible"] += 1
            return
        self._mettre_en_reserve(pcm)

    def _sur_arrivee(self, paquet) -> None:
        """
        Les copies jointes sont rangées DÈS L'ARRIVÉE : la trame qu'elles
        réparent est déclarée perdue avant que le paquet porteur ne sorte du
        tampon de gigue.
        """
        charge = paquet.payload
        if charge and charge[0] == CODEC_OPUS_RED:
            self._lire_redondance(paquet.sequence, charge[1:], ranger=True)

    def _lire_redondance(self, sequence: int, corps: bytes, ranger: bool = True) -> bytes | None:
        """Range les copies jointes ; retourne la trame principale."""
        if not corps:
            return None
        nombre, position = corps[0], 1
        copies = []
        for _ in range(min(nombre, 3)):
            if position + 2 > len(corps):
                return None
            taille = struct.unpack_from(">H", corps, position)[0]
            copies.append(corps[position + 2:position + 2 + taille])
            position += 2 + taille
        if ranger:
            for rang, copie in enumerate(reversed(copies), start=1):
                self._copies.setdefault((sequence - rang) & 0xFFFF, copie)
        if len(self._copies) > 64:
            for cle in list(self._copies)[:32]:
                self._copies.pop(cle, None)
        return corps[position:]

    def _sur_perte(self, _session, sequence_etendue: int) -> None:
        """Une trame est déclarée perdue : une copie jointe à la suivante la remplace."""
        copie = self._copies.pop(sequence_etendue & 0xFFFF, None)
        if copie is None:
            return
        pcm = self.opus.decoder(copie)
        if pcm is not None:
            self.stats["recuperees"] += 1
            self._mettre_en_reserve(pcm)

    def _mettre_en_reserve(self, pcm: bytes) -> None:
        if len(pcm) != OCTETS_TRAME_MIC:
            return
        self.stats["trames_recues"] += 1
        with self._verrou:
            self._reserve.append(pcm)

    def _fournir_son(self, nombre_octets: int) -> bytes:
        """Appelé DANS LE FIL AUDIO par le haut-parleur, toutes les 20 ms."""
        with self._verrou:
            # Rattrapage du retard : une réserve durablement trop pleine (après
            # une rafale réseau) ajoute de la latence à toute la conversation.
            # On écarte une trame — de préférence silencieuse — par seconde.
            if len(self._reserve) > self.RESERVE_CIBLE + 2:
                self._trop_plein += 1
                if self._trop_plein >= 50:
                    self._trop_plein = 0
                    silencieuse = next((i for i, t in enumerate(self._reserve) if est_silence(t)), 0)
                    del self._reserve[silencieuse]
                    self.stats["rattrapees"] += 1
            else:
                self._trop_plein = 0
            pcm = self._reserve.popleft() if self._reserve else None
        if pcm is not None:
            self._precedente, self._dissimulees = pcm, 0
            self.stats["trames_jouees"] += 1
        elif self._precedente is not None and self._dissimulees < 3:
            # Trame manquante : répéter la précédente en l'atténuant vaut mieux
            # qu'un blanc brutal ; au-delà de 60 ms, le silence.
            pcm = AudioCodec.dissimuler(self._precedente)
            self._precedente, self._dissimulees = pcm, self._dissimulees + 1
        else:
            pcm = AudioCodec.silence()
        if len(pcm) < nombre_octets:
            pcm = pcm + b"\x00" * (nombre_octets - len(pcm))
        pcm = pcm[:nombre_octets]
        # Ce qui part au haut-parleur est la référence de l'annulation d'écho.
        try:
            self.traitement.jouer(pcm)
        except Exception:
            pass
        return pcm


# ================================================================ vidéo

ENTETE_FRAGMENT = struct.Struct(">HBB")       # image, rang, nombre de fragments
TAILLE_FRAGMENT = 1100                         # sous la MTU courante, marge chiffrement


def fragmenter(numero: int, image: bytes) -> list[bytes]:
    """Découpe une image encodée en fragments qui tiennent dans un datagramme."""
    morceaux = [image[i:i + TAILLE_FRAGMENT]
                for i in range(0, len(image), TAILLE_FRAGMENT)] or [b""]
    if len(morceaux) > 255:
        raise ValueError("Image trop lourde pour être fragmentée.")
    total = len(morceaux)
    return [ENTETE_FRAGMENT.pack(numero & 0xFFFF, rang, total) + morceau
            for rang, morceau in enumerate(morceaux)]


class Reassembleur:
    """
    Reconstitue les images à partir de leurs fragments.

    Une image dont un fragment manque est abandonnée : la suivante arrive dans
    moins de cent millisecondes, et l'attendre retarderait tout le flux.
    """

    def __init__(self, delai_s: float = 1.0) -> None:
        self._en_cours: dict[int, dict] = {}
        self._derniere = -1
        self.delai_s = delai_s
        self.stats = {"images": 0, "abandonnees": 0}

    def ajouter(self, fragment: bytes) -> bytes | None:
        image = self.ajouter_numerote(fragment)
        return image[1] if image else None

    def ajouter_numerote(self, fragment: bytes) -> tuple[int, bytes] | None:
        if len(fragment) < ENTETE_FRAGMENT.size:
            return None
        numero, rang, total = ENTETE_FRAGMENT.unpack_from(fragment)
        if total == 0 or rang >= total:
            return None
        maintenant = time.monotonic()
        image = self._en_cours.setdefault(
            numero, {"total": total, "parts": {}, "debut": maintenant})
        image["parts"][rang] = fragment[ENTETE_FRAGMENT.size:]
        self._purger(maintenant)
        if len(image["parts"]) < image["total"]:
            return None
        del self._en_cours[numero]
        self._derniere = numero
        self.stats["images"] += 1
        return numero, b"".join(image["parts"][i] for i in range(image["total"]))

    def _purger(self, maintenant: float) -> None:
        for numero in [n for n, im in self._en_cours.items()
                       if maintenant - im["debut"] > self.delai_s]:
            del self._en_cours[numero]
            self.stats["abandonnees"] += 1


class SourceCamera:
    """Caméra réelle, via OpenCV."""

    def __init__(self, index: int = 0, largeur: int = 1280) -> None:
        self.index = index
        self.largeur = largeur
        self._capture = None
        # Libérer la caméra pendant qu'un autre fil y lit fait planter OpenCV
        # (plantage natif, sans trace) : lecture et libération sont exclusives.
        self._verrou = threading.Lock()
        self._fermer_apres_lecture = False

    def ouvrir(self) -> None:                  # pragma: no cover - matériel
        if cv2 is None:
            raise RuntimeError("OpenCV absent : pip install opencv-python-headless")
        # Sous Windows, DirectShow ouvre la caméra en une fraction de seconde,
        # là où le pilote par défaut peut mettre plusieurs secondes.
        pilote = cv2.CAP_DSHOW if sys.platform.startswith("win") else cv2.CAP_ANY
        self._capture = cv2.VideoCapture(self.index, pilote)
        if not self._capture.isOpened():
            self._capture = cv2.VideoCapture(self.index)
        if not self._capture.isOpened():
            raise RuntimeError("Aucune caméra ne répond (index 0).")
        # Même règle que les flux audio (17.12.1) : jamais libérée par le
        # ramasse-miettes pendant qu'un fil la lit — seulement par fermer().
        from .peripheriques import retenir
        retenir(self._capture)
        hauteur = self.largeur * 9 // 16
        # MJPG : seul format qui permet le 720p/1080p à 30 images/s sur la
        # plupart des webcams USB ; un seul tampon : l'image la plus récente.
        self._capture.set(cv2.CAP_PROP_FOURCC, cv2.VideoWriter_fourcc(*"MJPG"))
        self._capture.set(cv2.CAP_PROP_FRAME_WIDTH, self.largeur)
        self._capture.set(cv2.CAP_PROP_FRAME_HEIGHT, hauteur)
        self._capture.set(cv2.CAP_PROP_FPS, 30)
        self._capture.set(cv2.CAP_PROP_BUFFERSIZE, 1)

    def lire(self):                            # pragma: no cover - matériel
        with self._verrou:
            if self._capture is None:
                return None
            ok, image = self._capture.read()
            if self._fermer_apres_lecture:          # fermeture demandée pendant la lecture
                self._liberer()
                return None
        return image if ok else None

    def _liberer(self) -> None:
        if self._capture is not None:
            try:
                self._capture.release()
            except Exception:
                pass
            from .peripheriques import relacher
            relacher(self._capture)
            self._capture = None

    def fermer(self) -> None:                  # pragma: no cover - matériel
        # Une lecture peut rester bloquée (pilote DirectShow/MSMF) : plutôt que
        # de libérer sous elle, on laisse le fil de capture le faire à son retour.
        if self._verrou.acquire(timeout=3.0):
            try:
                self._liberer()
            finally:
                self._verrou.release()
        else:
            self._fermer_apres_lecture = True


def image_bgr(image):
    """
    Image de caméra ramenée à du BGR 8 bits, 3 canaux, contigu — ou None.

    Certaines caméras livrent du gris (2D), du BGRA, ou une image vide en cas
    de hoquet du pilote : passées telles quelles aux encodeurs ou à QImage,
    elles provoquaient des lectures hors mémoire (plantage natif).
    """
    if image is None or getattr(image, "size", 0) == 0:
        return None
    import numpy as np
    if image.dtype != np.uint8:
        image = np.clip(image, 0, 255).astype(np.uint8)
    if image.ndim == 2:
        image = np.repeat(image[:, :, None], 3, axis=2)
    elif image.ndim == 3 and image.shape[2] == 4:
        image = image[:, :, :3]
    elif image.ndim != 3 or image.shape[2] != 3:
        return None
    if image.shape[0] < 2 or image.shape[1] < 2:
        return None
    return np.ascontiguousarray(image)


def encoder_jpeg(image, largeur: int, qualite: int = 60) -> bytes | None:
    """Met une image à l'échelle et l'encode en JPEG."""
    if cv2 is None or image is None:
        return None
    hauteur_src, largeur_src = image.shape[:2]
    if largeur and largeur_src > largeur:
        hauteur = max(2, int(hauteur_src * largeur / largeur_src))
        image = cv2.resize(image, (largeur, hauteur), interpolation=cv2.INTER_AREA)
    ok, tampon = cv2.imencode(".jpg", image, [int(cv2.IMWRITE_JPEG_QUALITY), qualite])
    return tampon.tobytes() if ok else None


class VideoPipeline:
    """Caméra → réseau → affichage, pour une session d'appel vidéo."""

    # La voix d'abord (17.8) : au-delà de 5 ms de traitement par trame de 20 ms
    # en moyenne, le fil du micro manque de processeur — la vidéo cède.
    PRESSION_ENTREE_MS = 5.0
    PRESSION_SORTIE_MS = 3.5

    def __init__(self, session, loop, source=None, on_local=None,
                 on_distant=None, reglages: dict | None = None, voix=None) -> None:
        reglages = reglages or {}
        self.voix = voix                    # AudioPipeline de la même session (facultatif)
        self.pression = False
        self._pression_depuis = 0.0
        self._aise_depuis = 0.0
        self._cede_depuis = 0.0
        self.session = session
        self.loop = loop
        largeur_max = RESOLUTIONS.get(str(reglages.get("resolution_max", "1080p")), 1920)
        session.debit.largeur_max = largeur_max
        self._largeur_permise = largeur_max
        self.source = source if source is not None else SourceCamera(
            largeur=min(largeur_max, 1920))
        self.on_local = on_local
        self.on_distant = on_distant
        self.reassembleur = Reassembleur()
        self.coupee = False
        self.v2 = "v2" in session.codecs_distants
        self.codec = (_codecs.choisir_video(_codecs.codecs_video_locaux(),
                                            session.codecs_distants,
                                            str(reglages.get("codec_video", "auto")))
                      if self.v2 else "jpeg")
        self.ameliorer = bool(reglages.get("ameliorer_image", True))
        self._ameliorateur = _codecs.Ameliorateur() if self.ameliorer and cv2 is not None else None
        self._fil: threading.Thread | None = None
        self._arret = threading.Event()
        self._numero = 0
        self._encodeur = None
        self._cle_demandee = threading.Event()
        self._decodeurs: dict[int, object] = {}
        self._attente_cle = False
        self._derniere_recue = None
        self._duree_encodage = 0.0
        self._plafond_depuis = 0.0
        self.camera_ok = False
        self.erreurs: list[str] = []
        self.stats = {"images_capturees": 0, "images_envoyees": 0,
                      "images_recues": 0, "images_cles": 0, "demandes_cle": 0,
                      "cede_a_la_voix": 0,
                      "encodeur": "", "resolution": ""}
        session.on_image_cle = self._cle_demandee.set

    def demarrer(self) -> dict:
        if cv2 is None:
            self.erreurs.append(
                "Vidéo indisponible : pip install opencv-python-headless")
            return self.etat()
        try:
            self.source.ouvrir()
        except Exception as erreur:
            self.erreurs.append(f"Caméra inaccessible : {erreur}")
            return self.etat()
        self.camera_ok = True
        self._fil = threading.Thread(target=self._boucle, name="nkul-camera",
                                     daemon=True)
        self._fil.start()
        return self.etat()

    def arreter(self) -> None:
        self._arret.set()
        if self._fil is not None:
            self._fil.join(timeout=3.0)
        try:
            self.source.fermer()            # sans danger même si le fil lit encore
        except Exception:
            pass

    def etat(self) -> dict:
        return {"camera": self.camera_ok, "codec_video": self.codec,
                "erreurs": list(self.erreurs), **self.stats, **self.reassembleur.stats}

    # ------------------------------------------------------------- émission

    def _boucle(self) -> None:
        """Fil de capture : lit, améliore, encode à débit tenu, confie à la boucle."""
        dernier_apercu = 0.0
        while not self._arret.is_set():
            palier = self.session.debit.palier(video_demandee=True)
            if palier.video_bps == 0 or self.coupee:
                # Palier « audio seul » : la voix est prioritaire, l'image attend.
                self._arret.wait(0.2)
                continue
            debut = time.monotonic()
            image = self.source.lire()
            if image is None:
                self._arret.wait(0.05)
                continue
            self.stats["images_capturees"] += 1
            image = image_bgr(image)
            if image is None:
                self._arret.wait(0.05)
                continue
            try:
                self._encoder_et_envoyer(image, palier, debut)
            except Exception as erreur:                   # pragma: no cover - défensif
                if not self.erreurs or "Encodage" not in self.erreurs[-1]:
                    self.erreurs.append(f"Encodage vidéo : {erreur}")
                    from ..erreurs import signaler
                    signaler("encodage vidéo d'un appel", erreur)
                self._encodeur = None
            if self.on_local and debut - dernier_apercu > 0.1 and not self._arret.is_set():
                dernier_apercu = debut
                try:
                    apercu = image if image.shape[1] <= 480 else cv2.resize(
                        image, (320, max(2, image.shape[0] * 320 // image.shape[1])),
                        interpolation=cv2.INTER_AREA)
                    self.loop.call_soon_threadsafe(self.on_local, apercu)
                except RuntimeError:                       # boucle fermée : appel terminé
                    return
            cadence = max(5, palier.images_s or 12)
            if self._evaluer_pression():
                cadence = max(4, cadence // 2)            # la voix d'abord
            self._arret.wait(max(0.0, 1.0 / cadence - (time.monotonic() - debut)))

    def _encodeur_pour(self, palier, image):
        """L'encodeur du palier courant — recréé quand le palier change."""
        hauteur_src, largeur_src = image.shape[:2]
        largeur = min(palier.largeur, largeur_src)
        hauteur = max(2, int(hauteur_src * largeur / largeur_src))
        voulu = (largeur - largeur % 2, hauteur - hauteur % 2, palier.video_bps, palier.images_s)
        actuel = self._encodeur
        if actuel is None or (actuel.largeur, actuel.hauteur, actuel.debit, actuel.images_s) != voulu:
            self._encodeur = _codecs.EncodeurVideo(self.codec, *voulu) if self.v2 else None
            self.stats["encodeur"] = self.codec if self.v2 else "jpeg (ancien format)"
            self.stats["resolution"] = f"{voulu[0]}×{voulu[1]}"
            self._cle_demandee.set()                       # nouvel encodeur : image clé
        return self._encodeur

    def _evaluer_pression(self) -> bool:
        """
        La voix manque-t-elle de processeur ? Hystérésis 5 ms / 3,5 ms ; une
        pression qui dure 3 s fait baisser la résolution d'un cran, dix secondes
        d'aisance la font remonter — jamais au-delà du plafond des réglages.
        """
        if self.voix is None:
            return False
        duree = getattr(self.voix, "duree_trame_ms", 0.0)
        maintenant = time.monotonic()
        if not self.pression and duree > self.PRESSION_ENTREE_MS:
            self.pression, self._pression_depuis = True, maintenant
            self.stats["cede_a_la_voix"] += 1
        elif self.pression and duree < self.PRESSION_SORTIE_MS:
            self.pression, self._aise_depuis = False, maintenant
        largeurs = sorted(RESOLUTIONS.values())
        plafond = self.session.debit.largeur_max
        # On descend depuis la résolution RÉELLEMENT encodée, pas depuis le
        # plafond : une caméra 640×480 sous un plafond 1080p aurait sinon
        # attendu trois crans « à vide » avant de soulager la voix.
        encodee = getattr(self._encodeur, "largeur", None) or plafond
        if self.pression and maintenant - self._pression_depuis > 2.0 \
                and maintenant - self._cede_depuis > 2.0:
            plus_petites = [l for l in largeurs if l < min(plafond, encodee)]
            if plus_petites:
                self.session.debit.largeur_max = max(plus_petites)
                self._cede_depuis = maintenant
        elif not self.pression and self._aise_depuis and maintenant - self._aise_depuis > 10.0 \
                and maintenant - self._cede_depuis > 10.0 and plafond < self._largeur_permise:
            plus_grandes = [l for l in largeurs if plafond < l <= self._largeur_permise]
            if plus_grandes:
                self.session.debit.largeur_max = min(plus_grandes)
                self._cede_depuis = maintenant
        self.stats["pression_voix"] = self.pression
        return self.pression

    def _encoder_et_envoyer(self, image, palier, debut: float) -> None:
        if self._ameliorateur is not None and not self.pression:
            image = self._ameliorateur.appliquer(image, palier.largeur)
        if not self.v2:
            jpeg = encoder_jpeg(image, palier.largeur or 426)
            if jpeg:
                self._expedier(fragmenter(self._numero, jpeg), palier)
            return
        encodeur = self._encodeur_pour(palier, image)
        forcer = self._cle_demandee.is_set()
        self._cle_demandee.clear()
        t0 = time.perf_counter()
        for donnees, cle in encodeur.encoder(image, forcer_cle=forcer):
            entete = bytes([_codecs.IDS_VIDEO[self.codec], _codecs.DRAPEAU_CLE if cle else 0])
            self.stats["images_cles"] += 1 if cle else 0
            self._expedier(fragmenter(self._numero, entete + donnees), palier)
        self._surveiller_processeur(time.perf_counter() - t0, palier)

    def _surveiller_processeur(self, duree: float, palier) -> None:
        """
        Le processeur suit-il ? Un encodage qui dévore plus de 60 % du temps
        entre deux images fait baisser le plafond de résolution d'un cran ; il
        remonte quand l'encodage redevient léger.
        """
        self._duree_encodage = 0.9 * self._duree_encodage + 0.1 * duree
        budget = 1.0 / max(1, palier.images_s)
        maintenant = time.monotonic()
        if maintenant - self._plafond_depuis < 3.0:
            return
        largeurs = sorted(RESOLUTIONS.values())
        plafond = self.session.debit.largeur_max
        plus_petites = [l for l in largeurs if l < palier.largeur]
        if self._duree_encodage > 0.6 * budget and plus_petites:
            self.session.debit.largeur_max = max(plus_petites)
            self._plafond_depuis = maintenant
            self._duree_encodage = 0.0
        elif self._duree_encodage < 0.25 * budget and plafond < self._largeur_permise:
            self.session.debit.largeur_max = min(l for l in largeurs if l > plafond)
            self._plafond_depuis = maintenant

    def _expedier(self, fragments: list[bytes], palier) -> None:
        self._numero += 1
        self.loop.call_soon_threadsafe(self._envoyer, fragments, palier.images_s)

    def _envoyer(self, fragments: list[bytes], images_s: int = 15) -> None:
        """
        Fragments d'une image, ESPACÉS sur une partie de l'intervalle entre deux
        images : envoyés d'un bloc, ils forment une rafale qui retarde la voix
        et déborde les petites files des box — priorité à la voix.
        """
        if len(fragments) <= 2:
            envoyes = sum(1 for f in fragments if self.session.send_frame(f, video=True))
        else:
            ecart = 0.5 / max(1, images_s) / len(fragments)
            envoyes = 1 if self.session.send_frame(fragments[0], video=True) else 0
            for rang, fragment in enumerate(fragments[1:], start=1):
                self.loop.call_later(ecart * rang, self.session.send_frame, fragment, True)
            envoyes += len(fragments) - 1
        if envoyes == len(fragments):
            self.stats["images_envoyees"] += 1

    # ------------------------------------------------------------ réception

    def recevoir(self, paquet) -> None:
        """Fragment reçu (fil de la boucle asyncio)."""
        complete = self.reassembleur.ajouter_numerote(paquet.payload)
        if complete is None:
            return
        numero, donnees = complete
        perdue = (self._derniere_recue is not None
                  and ((numero - self._derniere_recue) & 0xFFFF) not in (0, 1)
                  and ((numero - self._derniere_recue) & 0xFFFF) < 0x8000)
        self._derniere_recue = numero
        image = self._decoder(donnees, perdue)
        if image is not None:
            self.stats["images_recues"] += 1
            if self.on_distant:
                self.on_distant(image)

    def _decoder(self, donnees: bytes, perdue: bool):
        if not self.v2:
            # Ancien format : JPEG brut, chaque image indépendante.
            if cv2 is None or not donnees:
                return None
            import numpy as np
            try:
                return cv2.imdecode(np.frombuffer(donnees, np.uint8), 1)
            except Exception:
                return None
        if len(donnees) < 2:
            return None
        identifiant, drapeaux, corps = donnees[0], donnees[1], donnees[2:]
        nom = _codecs.NOMS_VIDEO.get(identifiant)
        if nom is None:
            return None
        cle = bool(drapeaux & _codecs.DRAPEAU_CLE)
        if nom != "jpeg":
            if perdue:
                self._attente_cle = True
            if self._attente_cle and not cle:
                # Images dépendantes d'une image perdue : elles seraient fausses.
                if self.session.demander_image_cle():
                    self.stats["demandes_cle"] += 1
                return None
            if cle:
                self._attente_cle = False
        decodeur = self._decodeurs.get(identifiant)
        if decodeur is None:
            try:
                decodeur = self._decodeurs[identifiant] = _codecs.DecodeurVideo(nom)
            except Exception:
                return None
        image = decodeur.decoder(corps)
        if image is None and nom != "jpeg":
            self._attente_cle = True
            if self.session.demander_image_cle():
                self.stats["demandes_cle"] += 1
        return image
