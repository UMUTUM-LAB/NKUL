"""
nkul/ui/qt/lecteur.py — Lecture des messages vocaux et vidéo, sur place.

Le son passe par sounddevice, l'image est décodée par PyAV au fil de la
lecture (une minute de vidéo décodée d'avance pèserait près d'un gigaoctet).
L'horloge est celle du son : l'image se cale sur lui, comme dans tout lecteur.
"""

from __future__ import annotations

import queue
import threading
import time
from pathlib import Path

from PyQt5.QtCore import Qt, QTimer, pyqtSignal
from PyQt5.QtGui import QFont
from PyQt5.QtWidgets import (
    QDialog, QHBoxLayout, QLabel, QPushButton, QSlider, QVBoxLayout, QWidget,
)

from .theme import C, mono_font, ui_font


def SortieSon(frequence: int):                       # noqa: N802 - fabrique
    """Sortie du haut-parleur choisi (voir core.media.peripheriques) ; numpy à la demande."""
    from ...core.media.peripheriques import SortieSon as _Sortie
    return _Sortie(frequence)



def _icone(bouton, nom: str, role: str | None = None, taille: int | None = None) -> None:
    """Icône du bouton de lecture (▶ ⏸ ↻ dessinés, plus des caractères selon la police)."""
    from . import icones
    ancien = getattr(bouton, "_nkul_icone", None)
    icones.poser(bouton, nom, role or (ancien[1] if ancien else "ink"),
                 taille or (ancien[2] if ancien else 18))
    bouton.nom_icone = nom

class Lecture:
    """
    Lecture d'un son en mémoire, avec position, pause et reprise.

    `fournir(n)` est appelé par la sortie audio (dans SON fil) ; la position
    sert d'horloge à l'image.
    """

    def __init__(self, pcm, frequence: int, sortie=None) -> None:
        import numpy as np
        self.signal = (pcm.astype(np.float32) / 32768.0) if pcm.dtype != np.float32 else pcm
        self.frequence = frequence
        self.position = 0
        self.en_cours = False
        self._sortie = sortie
        self._verrou = threading.Lock()

    @property
    def duree_s(self) -> float:
        return len(self.signal) / self.frequence

    @property
    def temps_s(self) -> float:
        return self.position / self.frequence

    @property
    def fini(self) -> bool:
        return self.position >= len(self.signal)

    def fournir(self, n: int):
        import numpy as np
        with self._verrou:
            morceau = self.signal[self.position:self.position + n] if self.en_cours else self.signal[:0]
            self.position += len(morceau)
        if len(morceau) < n:
            morceau = np.concatenate([morceau, np.zeros(n - len(morceau), np.float32)])
        return morceau

    def jouer(self) -> None:
        if self.fini:
            self.position = 0
        self.en_cours = True
        if self._sortie is None:
            self._sortie = SortieSon(self.frequence)
        if getattr(self._sortie, "_flux", None) is None:
            self._sortie.demarrer(self.fournir)

    def pause(self) -> None:
        self.en_cours = False

    def aller_a(self, secondes: float) -> None:
        with self._verrou:
            self.position = max(0, min(len(self.signal), int(secondes * self.frequence)))

    def arreter(self) -> None:
        self.en_cours = False
        if self._sortie is not None:
            self._sortie.arreter()


def _format(secondes: float) -> str:
    secondes = int(secondes)
    return f"{secondes // 60}:{secondes % 60:02d}"


class LecteurVocal(QWidget):
    """▶ ─────●──── 0:12 / 0:35 — sous une bulle de message vocal."""

    def __init__(self, chemin: Path, duree_annoncee: float = 0.0, sortie=None, parent=None,
                 frequence: int = 48_000) -> None:
        super().__init__(parent)
        self.chemin = Path(chemin)
        self.frequence = frequence           # 48 kHz : une voix (16 kHz) comme une musique y sont fidèles
        self._sortie = sortie
        self.lecture: Lecture | None = None
        ligne = QHBoxLayout(self)
        ligne.setContentsMargins(0, 2, 0, 2)
        self.bouton = QPushButton()
        self.bouton.setFixedSize(34, 34)
        self.bouton.setToolTip("Écouter")
        self.bouton.setAccessibleName("Écouter ou mettre en pause")
        self.bouton.setCursor(Qt.PointingHandCursor)
        from .icones import style_icone
        style_icone(self.bouton, 34, "petrolDeep", "petrolPress", "ink", "petrol")
        _icone(self.bouton, "lecture", "white", 16)
        self.bouton.clicked.connect(self.basculer)
        ligne.addWidget(self.bouton)
        self.curseur = QSlider(Qt.Horizontal)
        self.curseur.setRange(0, 1000)
        self.curseur.sliderReleased.connect(self._deplacer)
        self.curseur.setMinimumWidth(60)
        ligne.addWidget(self.curseur, 1)
        self.temps = QLabel(_format(duree_annoncee))
        self.temps.setFont(mono_font(8))
        self.temps.setStyleSheet(f"color: {C['slate']}; background: transparent;")
        ligne.addWidget(self.temps)
        self._minuteur = QTimer(self)
        self._minuteur.setInterval(100)
        self._minuteur.timeout.connect(self._actualiser)

    def _charger(self) -> bool:
        if self.lecture is not None:
            return True
        from ...core.media.messages_media import MessageMediaError, decoder_son
        try:
            pcm = decoder_son(self.chemin, self.frequence)
        except MessageMediaError as erreur:
            self.temps.setText(str(erreur)[:40])
            return False
        self.lecture = Lecture(pcm, self.frequence, self._sortie)
        return True

    def basculer(self) -> None:
        if not self._charger():
            return
        if self.lecture.en_cours:
            self.lecture.pause()
            _icone(self.bouton, "lecture")
            self._minuteur.stop()
        else:
            try:
                self.lecture.jouer()
            except Exception as erreur:
                self.temps.setText(f"Son indisponible : {erreur}"[:48])
                return
            _icone(self.bouton, "pause")
            self._minuteur.start()
            rappel = getattr(self, "sur_ecoute", None)
            if rappel is not None:
                self.sur_ecoute = None          # une fois suffit
                rappel()

    def _deplacer(self) -> None:
        if self._charger():
            self.lecture.aller_a(self.curseur.value() / 1000 * self.lecture.duree_s)

    def _actualiser(self) -> None:
        lecture = self.lecture
        if lecture is None:
            return
        if not self.curseur.isSliderDown():
            self.curseur.setValue(int(lecture.temps_s / max(lecture.duree_s, 0.01) * 1000))
        self.temps.setText(f"{_format(lecture.temps_s)} / {_format(lecture.duree_s)}")
        if lecture.fini:
            lecture.pause()
            _icone(self.bouton, "lecture")
            self._minuteur.stop()

    def arreter(self) -> None:
        if self.lecture is not None:
            self.lecture.arreter()
        self._minuteur.stop()


class LectureProgressive(Lecture):
    """
    Son d'une vidéo décodé AU FIL de la lecture (17.8).

    L'ancien lecteur décodait toute la bande son avant d'ouvrir la fenêtre :
    plusieurs secondes d'interface figée pour une vidéo de 50 Mo, et la bande
    entière en mémoire. Ici, un fil ajoute le son par morceaux ; la lecture
    commence aussitôt, et l'horloge attend si le décodage prenait du retard.
    """

    def __init__(self, frequence: int, sortie=None, duree_estimee_s: float = 0.0) -> None:
        import numpy as np
        super().__init__(np.zeros(0, np.int16), frequence, sortie)
        self._tampon = np.zeros(int(max(1.0, duree_estimee_s + 1.0) * frequence), np.int16)
        self.disponible = 0
        self.complet = False
        self.duree_estimee_s = duree_estimee_s

    def ajouter(self, morceau) -> None:
        import numpy as np
        with self._verrou:
            fin = self.disponible + len(morceau)
            if fin > len(self._tampon):
                self._tampon = np.resize(self._tampon, max(fin, len(self._tampon) * 2))
            self._tampon[self.disponible:fin] = morceau
            self.disponible = fin

    @property
    def duree_s(self) -> float:
        if self.complet or not self.duree_estimee_s:
            return self.disponible / self.frequence
        return self.duree_estimee_s

    @property
    def fini(self) -> bool:
        return self.complet and self.position >= self.disponible

    def aller_a(self, secondes: float) -> None:
        # Le son est décodé au fil de l'eau : on ne peut aller qu'où il est déjà.
        with self._verrou:
            self.position = max(0, min(self.disponible, int(secondes * self.frequence)))

    def fournir(self, n: int):
        import numpy as np
        with self._verrou:
            if self.en_cours:
                fin = min(self.position + n, self.disponible)
                morceau = self._tampon[self.position:fin].astype(np.float32) / 32768.0
                self.position = fin
            else:
                morceau = np.zeros(0, np.float32)
        if len(morceau) < n:
            morceau = np.concatenate([morceau, np.zeros(n - len(morceau), np.float32)])
        return morceau

    def jouer(self) -> None:
        if self.fini:
            self.position = 0
        self.en_cours = True
        if self._sortie is None:
            self._sortie = SortieSon(self.frequence)
        if getattr(self._sortie, "_flux", None) is None:
            self._sortie.demarrer(self.fournir)


class LecteurVideo(QDialog):
    """
    Lecture d'une vidéo : lecture, pause, fin, relecture, déplacement.

    17.8 — ouverture immédiate quelle que soit la taille du fichier (son et
    image décodés par des fils, au fil de la lecture) ; images réduites à la
    taille d'affichage dès le décodage ; images en retard sautées plutôt que
    converties ; arrêt complet (son, fils) quelle que soit la façon de fermer
    — bouton, Échap, fermeture de la visionneuse ; une erreur de décodage
    s'affiche au lieu de fermer l'application.

    17.16 — rapport du 27/11 : « le bouton lecture/pause ne fonctionne pas ;
    quand une vidéo finit, je n'arrive pas à la relancer ». Trois défauts :
      * l'horloge était celle du son SEUL : si la sortie audio ne tournait pas
        (haut-parleur indisponible, pilote lent), l'image restait figée et la
        pause semblait sans effet. L'horloge est désormais l'horloge murale,
        recalée sur le son quand il avance vraiment ;
      * la fin n'était jamais constatée : les fils de décodage s'arrêtaient,
        le bouton restait sur « pause » et un clic ne relançait rien. La fin
        est maintenant détectée ; le bouton devient « Revoir » ;
      * on ne pouvait pas se déplacer dans la vidéo : une barre de position
        est ajoutée (le décodage des images reprend au point choisi).
    """

    image_prete = pyqtSignal(float, object)
    echec = pyqtSignal(str)

    LARGEUR_MAX = 1280
    FREQUENCE = 48_000

    def __init__(self, chemin: Path, titre: str = "Message vidéo", sortie=None, parent=None) -> None:
        super().__init__(parent)
        self.setWindowTitle(titre)
        self.setMinimumSize(360, 260)
        self.resize(680, 460)
        self.chemin = Path(chemin)
        mise = QVBoxLayout(self)
        self.ecran = QLabel("Chargement…")
        self.ecran.setAlignment(Qt.AlignCenter)
        self.ecran.setStyleSheet("background: #0B1416; color: #DDE6E8;")
        self.ecran.setMinimumHeight(180)
        mise.addWidget(self.ecran, 1)
        self.lecteur_son = None
        self.images_affichees = 0
        self.images_sautees = 0
        commandes = QHBoxLayout()
        self.bouton = QPushButton()
        self.bouton.setFixedSize(44, 34)
        _icone(self.bouton, "pause", "ink", 18)
        self.bouton.setAccessibleName("Lecture ou pause")
        self.bouton.setToolTip("Pause (Espace)")
        self.bouton.clicked.connect(self.basculer)
        commandes.addWidget(self.bouton)
        self.curseur = QSlider(Qt.Horizontal)
        self.curseur.setRange(0, 1000)
        self.curseur.setAccessibleName("Position dans la vidéo")
        self.curseur.sliderReleased.connect(self._sur_curseur)
        commandes.addWidget(self.curseur, 1)
        self.temps = QLabel("0:00")
        self.temps.setFont(mono_font(9))
        commandes.addWidget(self.temps)
        fermer = QPushButton("Fermer")
        fermer.clicked.connect(self.close)
        commandes.addWidget(fermer)
        mise.addLayout(commandes)
        self.echec.connect(self._montrer_echec)

        duree, self._avec_son = self._sonder()
        self.duree_s = duree
        self.lecture = LectureProgressive(self.FREQUENCE, sortie, duree)
        self._file: queue.Queue = queue.Queue(maxsize=12)
        self._arret = threading.Event()
        self._arrete = False
        self._generation = 0                  # change à chaque relecture / déplacement
        self._images_finies = False
        self.etat = "lecture"                 # lecture | pause | fini
        self._position = 0.0                  # position (s) au dernier départ ou arrêt
        self._depart = time.monotonic()
        self._en_attente = None
        self._derniere_image = 0.0
        self._fils: list[threading.Thread] = []
        if self._avec_son:
            self._fils.append(threading.Thread(target=self._decoder_son, daemon=True,
                                               name="nkul-lecteur-son"))
            self._fils[-1].start()
        else:
            self.lecture.complet = True
        self._lancer_images(0.0)
        self._minuteur = QTimer(self)
        self._minuteur.setInterval(15)
        self._minuteur.timeout.connect(self._afficher)
        self._minuteur.start()
        if self._avec_son:
            try:
                self.lecture.jouer()
            except Exception:
                self._avec_son = False             # pas de son : l'image avance seule
        self._depart = time.monotonic()

    # ------------------------------------------------------------ décodage

    def _sonder(self) -> tuple[float, bool]:
        """Durée et présence d'un son, sans rien décoder (lecture de l'en-tête)."""
        try:
            import av
            with av.open(str(self.chemin)) as conteneur:
                duree = (conteneur.duration or 0) / 1_000_000
                return duree, bool(conteneur.streams.audio)
        except Exception:
            return 0.0, False

    def _decoder_son(self) -> None:
        try:
            import av
            with av.open(str(self.chemin)) as conteneur:
                reechantillonneur = av.AudioResampler(format="s16", layout="mono", rate=self.FREQUENCE)
                for trame in conteneur.decode(audio=0):
                    if self._arret.is_set():
                        return
                    for convertie in reechantillonneur.resample(trame):
                        self.lecture.ajouter(convertie.to_ndarray().reshape(-1))
                for convertie in reechantillonneur.resample(None):
                    self.lecture.ajouter(convertie.to_ndarray().reshape(-1))
        except Exception as erreur:                  # son illisible : l'image continue seule
            from ...core.erreurs import signaler
            signaler(f"décodage du son de {self.chemin.name}", erreur)
            self._avec_son = False
        finally:
            self.lecture.complet = True

    def _lancer_images(self, depuis_s: float) -> None:
        """(Re)lance le décodage des images à partir d'une position."""
        self._generation += 1
        self._images_finies = False
        self._en_attente = None
        while True:                                   # images de l'ancienne position
            try:
                self._file.get_nowait()
            except queue.Empty:
                break
        fil = threading.Thread(target=self._decoder_images, args=(self._generation, depuis_s),
                               daemon=True, name="nkul-lecteur-video")
        self._fils.append(fil)
        fil.start()

    def _decoder_images(self, generation: int = 1, depuis_s: float = 0.0) -> None:
        actuel = lambda: generation == self._generation and not self._arret.is_set()  # noqa: E731
        try:
            import av
            with av.open(str(self.chemin)) as conteneur:
                if not conteneur.streams.video:
                    self.echec.emit("Ce fichier ne contient pas d'image.")
                    return
                flux = conteneur.streams.video[0]
                flux.thread_type = "AUTO"            # décodage sur plusieurs cœurs
                largeur = flux.codec_context.width or self.LARGEUR_MAX
                hauteur = flux.codec_context.height or 720
                cible_l = min(self.LARGEUR_MAX, largeur) // 2 * 2
                cible_h = max(2, int(hauteur * cible_l / max(1, largeur)) // 2 * 2)
                cadence = float(flux.average_rate or 25)
                if depuis_s > 0.05:
                    try:                              # image clé précédente, puis on avance
                        conteneur.seek(int(depuis_s * 1_000_000), any_frame=False, backward=True)
                    except Exception:
                        pass
                for rang, trame in enumerate(conteneur.decode(flux)):
                    if not actuel():
                        return
                    moment = trame.time if trame.time is not None else rang / cadence
                    if moment < depuis_s - 0.04:
                        continue                      # avant le point demandé
                    # En retard sur l'horloge : l'image est sautée sans conversion.
                    if rang and moment < self._horloge() - 0.25:
                        self.images_sautees += 1
                        continue
                    image = trame.reformat(width=cible_l, height=cible_h,
                                           format="bgr24").to_ndarray()
                    # Vidéo de téléphone : filmée « couchée », redressée à
                    # l'affichage selon la matrice d'orientation du fichier.
                    quarts = round((getattr(trame, "rotation", 0) or 0) / 90) % 4
                    if quarts:
                        import numpy as np
                        image = np.ascontiguousarray(np.rot90(image, quarts))
                    while actuel():
                        try:
                            self._file.put((generation, moment, image), timeout=0.1)
                            break
                        except queue.Full:
                            continue
        except Exception as erreur:
            from ...core.erreurs import signaler
            signaler(f"décodage de la vidéo {self.chemin.name}", erreur)
            self.echec.emit(f"Lecture impossible : {erreur}"[:200])
        finally:
            if generation == self._generation:
                try:
                    self._file.put((generation, None, None), timeout=0.5)
                except queue.Full:
                    pass

    # ------------------------------------------------------------ horloge

    def _horloge(self) -> float:
        """
        Horloge murale (avance même sans son), recalée sur le son quand il
        avance : l'image reste synchrone sans dépendre d'un haut-parleur.
        """
        if self.etat != "lecture":
            return self._position
        murale = self._position + (time.monotonic() - self._depart)
        if self._avec_son and self.lecture.en_cours:
            son = self.lecture.temps_s
            if son > self._position + 0.05 and abs(son - murale) < 0.5:
                return son
        if self.duree_s:
            murale = min(murale, self.duree_s)
        return murale

    def _figer(self) -> None:
        self._position = self._horloge()

    # ------------------------------------------------------------ affichage

    def _afficher(self) -> None:
        try:
            maintenant = self._horloge()
            image = None
            while True:
                if self._en_attente is None:
                    try:
                        self._en_attente = self._file.get_nowait()
                    except queue.Empty:
                        break
                generation, moment, contenu = self._en_attente
                if generation != self._generation:
                    self._en_attente = None             # reste d'avant un déplacement
                    continue
                if moment is None:                      # fin des images
                    self._en_attente = None
                    self._images_finies = True
                    break
                if moment <= maintenant + 0.02:
                    image = contenu
                    self._derniere_image = moment
                    self._en_attente = None
                    continue
                break
            if image is not None:
                from .calls import CallPanel
                pixmap = CallPanel._pixmap(image, self.ecran)
                if pixmap is not None:
                    self.ecran.setPixmap(pixmap)
                    self.images_affichees += 1
            duree = self.duree_s or self.lecture.duree_s
            if duree and not self.curseur.isSliderDown():
                self.curseur.setValue(int(min(1.0, maintenant / duree) * 1000))
            self.temps.setText(f"{_format(maintenant)} / {_format(duree)}" if duree
                               else _format(maintenant))
            son = self.lecture.temps_s
            if son != getattr(self, "_son_vu", (None, 0))[0]:
                self._son_vu = (son, time.monotonic())
            son_cale = time.monotonic() - self._son_vu[1] > 0.5     # sortie qui ne tourne pas
            son_fini = (not self._avec_son or self.lecture.fini or not self.lecture.en_cours
                        or son_cale or son >= self._derniere_image - 0.1)
            if (self.etat == "lecture" and self._images_finies and self._en_attente is None
                    and son_fini and (not duree or maintenant >= min(duree, self._derniere_image) - 0.05)):
                self._terminer()
        except Exception as erreur:              # jamais de fermeture de l'application
            from ...core.erreurs import signaler
            signaler("affichage d'une vidéo", erreur)
            self._minuteur.stop()

    def _montrer_echec(self, texte: str) -> None:
        self.ecran.setText(texte)

    # ------------------------------------------------------------ commandes

    def _terminer(self) -> None:
        self._figer()
        self.etat = "fini"
        self.lecture.pause()
        _icone(self.bouton, "revoir")
        self.bouton.setToolTip("Revoir la vidéo")

    def basculer(self) -> None:
        """Lecture ↔ pause ; à la fin, relance depuis le début."""
        if self._arrete:
            return
        if self.etat == "lecture":
            self._figer()
            self.etat = "pause"
            self.lecture.pause()
            _icone(self.bouton, "lecture")
            self.bouton.setToolTip("Lecture (Espace)")
        elif self.etat == "fini":
            self.aller_a(0.0)
        else:
            self._reprendre()

    def _reprendre(self) -> None:
        self.etat = "lecture"
        self._depart = time.monotonic()
        if self._avec_son:
            self.lecture.aller_a(self._position)
            try:
                self.lecture.jouer()
            except Exception:
                self._avec_son = False
        _icone(self.bouton, "pause")
        self.bouton.setToolTip("Pause (Espace)")

    def aller_a(self, secondes: float) -> None:
        """Se place à un moment de la vidéo et (re)lance la lecture."""
        if self._arrete:
            return
        duree = self.duree_s or self.lecture.duree_s
        self._position = max(0.0, min(secondes, duree or secondes))
        self._derniere_image = self._position
        self._lancer_images(self._position)
        self._reprendre()

    def _sur_curseur(self) -> None:
        duree = self.duree_s or self.lecture.duree_s
        if duree:
            self.aller_a(self.curseur.value() / 1000 * duree)

    def keyPressEvent(self, evenement) -> None:   # noqa: N802 - API Qt
        if evenement.key() == Qt.Key_Space:
            self.basculer()
            return
        super().keyPressEvent(evenement)

    # ------------------------------------------------------------ arrêt

    def arreter(self) -> None:
        """Arrêt complet : minuteur, son, fils de décodage. Sans danger si répété."""
        if self._arrete:
            return
        self._arrete = True
        self._arret.set()
        self._minuteur.stop()
        try:
            self.lecture.arreter()
        except Exception:
            pass
        while True:                               # libère un fil bloqué sur la file
            try:
                self._file.get_nowait()
            except queue.Empty:
                break

    def closeEvent(self, evenement) -> None:   # noqa: N802 - API Qt
        self.arreter()
        super().closeEvent(evenement)

    def done(self, resultat: int) -> None:
        # Échap ou reject() ne passent PAS par closeEvent : sans ceci, la vidéo
        # continuait de jouer, invisible, avec ses fils (17.8).
        self.arreter()
        super().done(resultat)

    def hideEvent(self, evenement) -> None:     # noqa: N802 - API Qt
        if self.isWindow():
            self.arreter()
        super().hideEvent(evenement)
