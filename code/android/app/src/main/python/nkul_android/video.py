"""
nkul_android.video — Appels vidéo sur Android.

Sur PC, le noyau filme (OpenCV) et encode (VP9, H.264…). Ici, la caméra et
l'écran sont du côté Kotlin : le moteur vidéo (Camera2) remet des images
JPEG déjà tournées à l'endroit, et affiche les images JPEG reçues. Ce module
fait le reste, exactement comme le pipeline du PC :

  * mêmes fragments (pipeline.fragmenter / Reassembleur) ;
  * format vidéo « v2 » : premier octet = codec (JPEG), second = image clé ;
  * débit tenu par le régulateur de la session (paliers de flow.py) : la
    voix d'abord — au palier « audio seul », aucune image ne part.

Le JPEG est annoncé seul (codecs.JPEG_HOTE) : un PC qui appelle un téléphone
choisit donc le JPEG, que les deux savent lire. Chaque image est autonome —
aucune image clé à réclamer après une perte.

Auteur : Metsiem Éric Gabriel
"""

from __future__ import annotations

import threading
import time

from nkul.core.media import codecs as _codecs
from nkul.core.media.pipeline import Reassembleur, fragmenter, TAILLE_FRAGMENT

# Taille maximale d'une image JPEG fragmentée (255 fragments).
OCTETS_MAX = 250 * TAILLE_FRAGMENT


class VideoAndroid:
    """Même interface que pipeline.VideoPipeline, caméra et affichage en Kotlin."""

    def __init__(self, session, loop, voix=None, on_local=None, on_distant=None,
                 globale: bool = True, **_reglages) -> None:
        self.globale = globale           # l'écran d'appel la trouve par video.ACTIVE
        self.session = session
        self.loop = loop
        self.voix = voix
        self.on_local = on_local
        self.on_distant = on_distant
        self.v2 = "v2" in (session.codecs_distants or [])
        self.codec = "jpeg"
        self.coupee = False
        self.camera_ok = False
        self.reassembleur = Reassembleur()
        self.erreurs: list[str] = []
        self._numero = 0
        self._dernier_envoi = 0.0
        self._verrou = threading.Lock()
        self._image_distante: bytes | None = None
        self._rang_distant = 0
        self.stats = {"images_capturees": 0, "images_envoyees": 0, "images_recues": 0,
                      "images_ignorees": 0, "images_trop_lourdes": 0, "codec_inconnu": 0,
                      "encodeur": "jpeg (téléphone)", "resolution": ""}

    # ----------------------------------------------------------------- vie

    def demarrer(self) -> dict:
        global ACTIVE
        if self.globale:
            ACTIVE = self
        self.camera_ok = True            # la caméra est ouverte par l'écran d'appel
        return self.etat()

    def arreter(self) -> None:
        global ACTIVE
        if ACTIVE is self:
            ACTIVE = None

    def etat(self) -> dict:
        return {"camera": self.camera_ok, "codec_video": self.codec, "erreurs": list(self.erreurs),
                **self.stats, **self.reassembleur.stats}

    # ------------------------------------------------------------- émission

    def consigne(self) -> tuple[int, int, int]:
        """(images/s, octets par image, largeur) voulus au débit courant ; 0 image/s = pause."""
        palier = self.session.debit.palier(video_demandee=True)
        if palier.video_bps == 0 or self.coupee:
            return 0, 0, 0
        # Le JPEG pèse plus que le VP9 du PC : à débit égal, moins d'images
        # par seconde, chacune d'au moins ~5,5 Ko (une image 360×480 lisible).
        octets_s = palier.video_bps // 8
        images_s = max(4, min(15, palier.images_s or 15, octets_s // 5_500))
        budget = max(5_000, min(OCTETS_MAX, octets_s // images_s))
        largeur = 640 if budget >= 16_000 and (palier.largeur or 0) >= 640 else 480
        return images_s, budget, largeur

    def image_camera(self, jpeg: bytes) -> tuple[int, int, int]:
        """Une image de la caméra (fil Kotlin). Renvoie la consigne pour la suivante."""
        consigne = self.consigne()
        self.stats["images_capturees"] += 1
        images_s = consigne[0]
        if not images_s or not jpeg:
            self.stats["images_ignorees"] += 1
            return consigne
        maintenant = time.monotonic()
        if maintenant - self._dernier_envoi < 0.8 / images_s:
            self.stats["images_ignorees"] += 1   # plus vite que la cadence permise
            return consigne
        if len(jpeg) > OCTETS_MAX:
            self.stats["images_trop_lourdes"] += 1
            return consigne
        self._dernier_envoi = maintenant
        donnees = (bytes([_codecs.IDS_VIDEO["jpeg"], _codecs.DRAPEAU_CLE]) + jpeg) if self.v2 else jpeg
        self._numero = (self._numero + 1) & 0xFFFF
        fragments = fragmenter(self._numero, donnees)
        try:
            self.loop.call_soon_threadsafe(self._envoyer, fragments, images_s)
        except RuntimeError:                       # boucle fermée : appel terminé
            pass
        return consigne

    def _envoyer(self, fragments: list[bytes], images_s: int) -> None:
        # Fragments espacés, comme sur PC : une rafale retarderait la voix.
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
        complete = self.reassembleur.ajouter_numerote(paquet.payload)
        if complete is None:
            return
        _numero, donnees = complete
        if self.v2:
            if len(donnees) < 2:
                return
            if _codecs.NOMS_VIDEO.get(donnees[0]) != "jpeg":
                self.stats["codec_inconnu"] += 1   # ne devrait pas arriver : seul le JPEG est annoncé
                return
            donnees = donnees[2:]
        if not donnees.startswith(b"\xff\xd8"):
            return
        with self._verrou:
            self._image_distante = donnees
            self._rang_distant += 1
        self.stats["images_recues"] += 1
        if self.on_distant:
            self.on_distant(donnees)

    def image_distante(self, deja: int) -> tuple[int, bytes | None]:
        """La dernière image reçue, si elle est plus récente que `deja`."""
        with self._verrou:
            if self._rang_distant == deja:
                return deja, None
            return self._rang_distant, self._image_distante


ACTIVE: VideoAndroid | None = None


def brancher(noyau) -> None:
    _codecs.JPEG_HOTE = True
    noyau._fabrique_video = lambda session, boucle, voix=None: VideoAndroid(session, boucle, voix=voix)
