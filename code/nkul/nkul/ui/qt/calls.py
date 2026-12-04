"""
nkul/ui/qt/calls.py — Interface des appels audio et vidéo.

Trois moments à traiter, et chacun a ses exigences.

**Avant** : proposer un appel doit dire ce que cela implique. Le flux voyage en
direct, donc l'appel révèle l'adresse réseau au correspondant — y compris
lorsque la messagerie, elle, passe par Tor. Le taire serait trahir la promesse
du reste du logiciel.

**Pendant** : l'utilisateur doit voir ce qui se passe quand la qualité baisse.
Un appel qui se dégrade sans explication donne l'impression d'un logiciel
défaillant ; le même appel, avec l'indication « réseau encombré, passage en
audio seul », donne l'impression d'un logiciel qui fait son travail.

**Après** : un résumé bref — durée, qualité moyenne — plutôt qu'une disparition
silencieuse.
"""

from __future__ import annotations

import time

from PyQt5.QtCore import Qt, QTimer
from PyQt5.QtGui import QFont
from PyQt5.QtWidgets import (
    QDialog, QFrame, QHBoxLayout, QLabel, QProgressBar, QPushButton,
    QVBoxLayout, QWidget,
)

from ...core.media.devices import capacites
from .seal import SealWidget
from .theme import C, mono_font, style_button, ui_font


class CallCapabilityNotice(QDialog):
    """Explique ce qui manque pour appeler, et comment l'obtenir."""

    def __init__(self, manques: list[str], parent=None) -> None:
        super().__init__(parent)
        self.setWindowTitle("Appel indisponible")
        self.setMinimumWidth(560)

        layout = QVBoxLayout(self)
        layout.setContentsMargins(30, 26, 30, 24)
        layout.setSpacing(13)

        titre = QLabel("Cette machine ne peut pas encore appeler")
        titre.setFont(ui_font(14, QFont.DemiBold))
        layout.addWidget(titre)

        intro = QLabel("Il manque de quoi capter et restituer le son. "
                       "La messagerie, les fichiers et les groupes fonctionnent "
                       "normalement.")
        intro.setWordWrap(True)
        intro.setFont(ui_font(10))
        intro.setStyleSheet(f"color: {C['slate']};")
        layout.addWidget(intro)

        for manque in manques:
            ligne = QLabel("·  " + manque)
            ligne.setWordWrap(True)
            ligne.setFont(mono_font(9))
            ligne.setStyleSheet(f"color: {C['pending']};")
            layout.addWidget(ligne)

        boutons = QHBoxLayout()
        boutons.addStretch(1)
        fermer = QPushButton("Fermer")
        style_button(fermer, "primary")
        fermer.clicked.connect(self.accept)
        boutons.addWidget(fermer)
        layout.addLayout(boutons)


class OutgoingCallDialog(QDialog):
    """
    Confirmation avant d'appeler.

    L'avertissement sur l'adresse réseau n'est pas une formalité : c'est la
    seule occasion de le dire, et l'utilisateur qui emploie Tor pour sa
    messagerie doit savoir que l'appel, lui, ne l'emprunte pas.
    """

    def __init__(self, peer, video: bool, anonymat_actif: bool, parent=None,
                 adresse_cachee: bool = False, relais: str | None = None) -> None:
        super().__init__(parent)
        self.setWindowTitle(f"Appeler {peer.label}")
        self.setMinimumWidth(540)

        layout = QVBoxLayout(self)
        layout.setContentsMargins(30, 26, 30, 24)
        layout.setSpacing(14)

        entete = QHBoxLayout()
        entete.setSpacing(14)
        entete.addWidget(SealWidget(peer.peer_id, 54, peer.state()))
        colonne = QVBoxLayout()
        colonne.setSpacing(2)
        nom = QLabel(f"Appeler {peer.label}")
        nom.setFont(ui_font(14, QFont.DemiBold))
        colonne.addWidget(nom)
        genre = QLabel("Appel vidéo" if video else "Appel audio")
        genre.setFont(ui_font(10))
        genre.setStyleSheet(f"color: {C['slate']};")
        colonne.addWidget(genre)
        entete.addLayout(colonne)
        entete.addStretch(1)
        layout.addLayout(entete)

        cadre = QFrame()
        cadre.setObjectName("Avertissement")
        couleur = C["verified"] if adresse_cachee else C["danger"]
        cadre.setStyleSheet(
            f"#Avertissement {{ background: {C['surface'] if adresse_cachee else C['dangerSoft']};"
            f" border: 1px solid {couleur}; border-radius: 4px; }}")
        interne = QVBoxLayout(cadre)
        interne.setContentsMargins(16, 13, 16, 13)
        interne.setSpacing(6)

        avertissement = QLabel(
            f"Adresse cachée : l'appel passe par votre relais ({relais}). "
            "Votre correspondant ne verra pas votre adresse réseau."
            if adresse_cachee else
            "Un appel établit une liaison directe avec votre correspondant : "
            "il verra votre adresse réseau, et vous verrez la sienne.")
        avertissement.setWordWrap(True)
        avertissement.setFont(ui_font(10, QFont.DemiBold))
        avertissement.setStyleSheet(f"color: {couleur}; background: transparent;")
        interne.addWidget(avertissement)

        motif = QLabel(
            "Son et image restent chiffrés de bout en bout : le relais ne peut ni les "
            "écouter, ni les modifier."
            if adresse_cachee else
            "La voix ne supporte pas l'acheminement indirect : les relais y "
            "ajouteraient plus d'une demi-seconde et multiplieraient la "
            "consommation par cent. La conversation deviendrait impraticable."
            if anonymat_actif else
            "Vos messages écrits restent protégés comme d'habitude. Pour cacher "
            "votre adresse, configurez un relais (Réglages › Réseau).")
        motif.setWordWrap(True)
        motif.setFont(ui_font(9))
        motif.setStyleSheet(f"color: {C['ink']}; background: transparent;")
        interne.addWidget(motif)
        layout.addWidget(cadre)

        if not peer.trusted and not adresse_cachee:
            garde = QLabel(
                "⚠ L'empreinte de ce correspondant n'a pas été vérifiée. "
                "Vous vous apprêtez à lui livrer votre adresse réseau.")
            garde.setWordWrap(True)
            garde.setFont(ui_font(9))
            garde.setStyleSheet(f"color: {C['pending']};")
            layout.addWidget(garde)

        boutons = QHBoxLayout()
        boutons.addStretch(1)
        annuler = QPushButton("Annuler")
        style_button(annuler, "default")
        annuler.clicked.connect(self.reject)
        boutons.addWidget(annuler)
        appeler = QPushButton("Appeler")
        style_button(appeler, "primary")
        appeler.setDefault(True)
        appeler.clicked.connect(self.accept)
        boutons.addWidget(appeler)
        layout.addLayout(boutons)


class IncomingCallDialog(QDialog):
    """Sonnerie : qui appelle, et le rappel de ce qu'accepter implique."""

    def __init__(self, peer, video: bool, parent=None, adresse_cachee: bool = False) -> None:
        super().__init__(parent)
        self.setWindowTitle("Appel entrant")
        self.setMinimumWidth(520)
        self.setModal(True)

        layout = QVBoxLayout(self)
        layout.setContentsMargins(30, 26, 30, 24)
        layout.setSpacing(16)

        entete = QHBoxLayout()
        entete.setSpacing(16)
        entete.addWidget(SealWidget(peer.peer_id, 64, peer.state()))
        colonne = QVBoxLayout()
        colonne.setSpacing(3)
        nom = QLabel(peer.label)
        nom.setFont(ui_font(17, QFont.Bold))
        colonne.addWidget(nom)
        genre = QLabel("vous appelle en vidéo" if video else "vous appelle")
        genre.setFont(ui_font(11))
        genre.setStyleSheet(f"color: {C['slate']};")
        colonne.addWidget(genre)
        etat = QLabel(peer.state())
        etat.setFont(mono_font(8))
        from .theme import trust_color
        etat.setStyleSheet(f"color: {trust_color(peer.state())};")
        colonne.addWidget(etat)
        entete.addLayout(colonne)
        entete.addStretch(1)
        layout.addLayout(entete)

        note = QLabel(
            "Adresse cachée : l'appel passera par un relais, votre correspondant "
            "ne verra pas votre adresse réseau."
            if adresse_cachee else
            "Accepter établit une liaison directe : votre correspondant verra "
            "votre adresse réseau.")
        note.setWordWrap(True)
        note.setFont(ui_font(9))
        note.setStyleSheet(f"color: {C['verified'] if adresse_cachee else C['pending']};")
        layout.addWidget(note)

        boutons = QHBoxLayout()
        refuser = QPushButton("Refuser")
        style_button(refuser, "danger")
        refuser.setMinimumHeight(38)
        refuser.clicked.connect(self.reject)
        boutons.addWidget(refuser, 1)
        accepter = QPushButton("Répondre")
        style_button(accepter, "primary")
        accepter.setMinimumHeight(38)
        accepter.setDefault(True)
        accepter.clicked.connect(self.accept)
        boutons.addWidget(accepter, 1)
        layout.addLayout(boutons)


class CallPanel(QFrame):
    """
    Bandeau d'appel en cours, inséré au-dessus de la conversation.

    Il montre la qualité réelle plutôt que de la masquer : voir « réseau
    encombré, passage en audio seul » vaut mieux qu'une image qui disparaît
    sans explication.
    """

    def __init__(self, parent=None) -> None:
        super().__init__(parent)
        self.session = None
        self.setObjectName("CallPanel")
        self.setStyleSheet(
            f"#CallPanel {{ background: {C['petrol']}; border: none; }}"
            f"#CallPanel QLabel {{ background: transparent; color: {C['white']}; }}")
        self.setVisible(False)

        exterieur = QVBoxLayout(self)
        exterieur.setContentsMargins(0, 0, 0, 0)
        exterieur.setSpacing(0)
        barre = QWidget()
        exterieur.addWidget(barre)
        layout = QHBoxLayout(barre)
        layout.setContentsMargins(18, 10, 14, 10)
        layout.setSpacing(16)

        colonne = QVBoxLayout()
        colonne.setSpacing(2)
        self.titre = QLabel()
        self.titre.setFont(ui_font(11, QFont.DemiBold))
        colonne.addWidget(self.titre)
        self.detail = QLabel()
        self.detail.setFont(mono_font(8))
        self.detail.setStyleSheet("color: #AECBD1; background: transparent;")
        colonne.addWidget(self.detail)
        layout.addLayout(colonne, 1)

        self.qualite = QProgressBar()
        self.qualite.setFixedWidth(120)
        self.qualite.setFixedHeight(6)
        self.qualite.setTextVisible(False)
        self.qualite.setRange(0, 100)
        self.qualite.setStyleSheet(
            f"QProgressBar {{ background: {C['petrolDeep']}; border: none;"
            f" border-radius: 3px; }}"
            f"QProgressBar::chunk {{ background: #7FC4CE; border-radius: 3px; }}")
        layout.addWidget(self.qualite)

        def _bascule(texte):
            bouton = QPushButton(texte)
            bouton.setCheckable(True)
            bouton.setFont(ui_font(9))
            bouton.setCursor(Qt.PointingHandCursor)
            bouton.setStyleSheet(
                f"QPushButton {{ background: {C['petrolDeep']}; color: {C['white']};"
                f" border: none; border-radius: 4px; padding: 7px 12px; }}"
                f"QPushButton:checked {{ background: {C['danger']}; }}")
            return bouton

        self.bouton_micro = _bascule("Micro")
        self.bouton_micro.toggled.connect(self._basculer_micro)
        layout.addWidget(self.bouton_micro)
        self.bouton_camera = _bascule("Caméra")
        self.bouton_camera.toggled.connect(self._basculer_camera)
        layout.addWidget(self.bouton_camera)

        self.raccrocher = QPushButton("Raccrocher")
        self.raccrocher.setFont(ui_font(9, QFont.DemiBold))
        self.raccrocher.setCursor(Qt.PointingHandCursor)
        self.raccrocher.setStyleSheet(
            # Le rouge du combiné raccroché, le même dans tous les thèmes.
            "QPushButton { background: #A8232B; color: #FFFFFF;"
            " border: none; border-radius: 4px; padding: 7px 16px; }"
            "QPushButton:hover { background: #7A1A21; }"
            "QPushButton:focus { border: 2px solid #FFD9A0; }")
        layout.addWidget(self.raccrocher)

        # Zone vidéo : image du correspondant, aperçu local en médaillon.
        self.zone_video = QWidget()
        self.zone_video.setStyleSheet("background: #0B1E22;")
        video = QHBoxLayout(self.zone_video)
        video.setContentsMargins(12, 10, 12, 10)
        video.setSpacing(12)
        self.image_distante = QLabel("En attente de l'image…")
        self.image_distante.setAlignment(Qt.AlignCenter)
        self.image_distante.setMinimumSize(480, 300)
        self.image_distante.setStyleSheet(
            "background: #000; color: #7FA9B0; border-radius: 6px;")
        video.addWidget(self.image_distante, 1)
        self.image_locale = QLabel("Votre caméra")
        self.image_locale.setAlignment(Qt.AlignCenter)
        self.image_locale.setFixedSize(176, 132)
        self.image_locale.setStyleSheet(
            "background: #111; color: #7FA9B0; border-radius: 6px;")
        video.addWidget(self.image_locale, 0, Qt.AlignBottom)
        self.zone_video.setVisible(False)
        exterieur.addWidget(self.zone_video)

        # Ce qui manque, dit clairement plutôt qu'un appel silencieux.
        self.etat_media = QLabel()
        self.etat_media.setWordWrap(True)
        self.etat_media.setFont(ui_font(9))
        self.etat_media.setStyleSheet(
            f"background: {C['petrolDeep']}; color: #FFD9A0; padding: 6px 18px;")
        self.etat_media.setVisible(False)
        exterieur.addWidget(self.etat_media)

        self._minuteur = QTimer(self)
        self._minuteur.timeout.connect(self.rafraichir)

    def demarrer(self, session, label: str) -> None:
        self.session = session
        self.nom = label
        self.titre.setText(f"Appel avec {label}")
        self.bouton_micro.setChecked(False)
        self.bouton_camera.setChecked(False)
        self.bouton_camera.setVisible(bool(session.video))
        self.zone_video.setVisible(bool(session.video))
        self.image_distante.setText("En attente de l'image…")
        self.image_locale.setText("Votre caméra")
        # Grand cadre : votre correspondant ; petit cadre : vous — des deux côtés.
        self.image_distante.setToolTip(f"Image de {label}")
        self.image_locale.setToolTip("Votre image, telle que votre correspondant la reçoit")
        self._vu_distante = self._vu_locale = False
        self._debut_video = time.monotonic()
        self.etat_media.setVisible(False)
        self.setVisible(True)
        self._minuteur.start(1000)
        self.rafraichir()

    def arreter(self) -> None:
        self._minuteur.stop()
        self.session = None
        self.zone_video.setVisible(False)
        self.etat_media.setVisible(False)
        self.setVisible(False)

    # ---------------------------------------------------------- média

    @staticmethod
    def _pixmap(image, cible: QLabel):
        """Image reçue — décodée (tableau BGR) ou JPEG — mise à la taille de la zone."""
        from PyQt5.QtGui import QImage, QPixmap
        if isinstance(image, (bytes, bytearray)):
            pixmap = QPixmap()
            if not pixmap.loadFromData(image, "JPG"):
                return None
        else:
            try:
                from ...core.media.pipeline import image_bgr
                image = image_bgr(image)          # gris, BGRA, non contigu : normalisés
                if image is None:
                    return None
                hauteur, largeur = image.shape[:2]
                format_bgr = getattr(QImage, "Format_BGR888", None)
                if format_bgr is None:                     # Qt < 5.14
                    image = image[:, :, ::-1].copy()
                    format_bgr = QImage.Format_RGB888
                tampon = image.tobytes()          # gardé vivant jusqu'à la copie
                qimage = QImage(tampon, largeur, hauteur, largeur * 3, format_bgr).copy()
            except Exception:
                return None
            pixmap = QPixmap.fromImage(qimage)
        if pixmap.isNull() or cible.width() < 2 or cible.height() < 2:
            return pixmap if not pixmap.isNull() else None
        return pixmap.scaled(cible.size(), Qt.KeepAspectRatio, Qt.SmoothTransformation)

    def afficher_distante(self, jpeg: bytes) -> None:
        self._vu_distante = True
        image = self._pixmap(jpeg, self.image_distante)
        if image is not None:
            self.image_distante.setPixmap(image)

    def afficher_locale(self, jpeg: bytes) -> None:
        self._vu_locale = True
        image = self._pixmap(jpeg, self.image_locale)
        if image is not None:
            self.image_locale.setPixmap(image)

    def afficher_etat_media(self, etat: dict) -> None:
        """Annonce les organes indisponibles — micro, haut-parleur, caméra."""
        erreurs = list(etat.get("audio", {}).get("erreurs", []))
        erreurs += etat.get("video", {}).get("erreurs", []) if etat.get("video") else []
        self.etat_media.setText("⚠  " + "   ·   ".join(erreurs) if erreurs else "")
        self.etat_media.setVisible(bool(erreurs))
        if etat.get("video") and not etat["video"].get("camera"):
            self.image_locale.setText("Caméra\nindisponible")

    def signaler_micro_muet(self, muet: bool) -> None:
        """Votre micro n'envoie presque rien : votre correspondant ne vous entend pas."""
        if muet:
            self.etat_media.setText(
                "⚠  Votre micro ne capte presque rien : votre correspondant ne vous entend "
                "sans doute pas. NKUL cherche un micro qui capte — parlez normalement. "
                "Sinon : Réglages › Appels › « Trouver le micro qui capte ».")
        elif self.etat_media.text().startswith("⚠  Votre micro ne capte"):
            self.etat_media.setText("")
        self.etat_media.setVisible(bool(self.etat_media.text()))

    def _chaines(self):
        media = getattr(self.session, "media", None) if self.session else None
        return media or {}

    def _basculer_micro(self, coupe: bool) -> None:
        audio = self._chaines().get("audio")
        if audio is not None:
            audio.muet = coupe
        self.bouton_micro.setText("Micro coupé" if coupe else "Micro")

    def _basculer_camera(self, coupe: bool) -> None:
        video = self._chaines().get("video")
        if video is not None:
            video.coupee = coupe
        self.bouton_camera.setText("Caméra coupée" if coupe else "Caméra")

    def _expliquer_cadres_noirs(self) -> None:
        """
        Rapport du 06/11 : « chez celui qui reçoit l'appel le petit cadre est
        noir, chez celui qui appelle le grand cadre est noir ». C'est la caméra
        de l'appelé qui ne donnait aucune image — typiquement parce que les
        deux NKUL tournaient sur le MÊME ordinateur : sous Windows, une caméra
        ne sert qu'un programme à la fois. Un cadre noir ne disait rien ; il
        dit désormais pourquoi.
        """
        if not (self.session is not None and self.session.video and self.session.actif):
            return
        ecoule = time.monotonic() - getattr(self, "_debut_video", time.monotonic())
        if ecoule >= 5 and not getattr(self, "_vu_locale", True) \
                and not self.bouton_camera.isChecked():
            self.image_locale.setText("Votre caméra ne\ndonne aucune image\n(utilisée par un\n"
                                      "autre programme ?)")
        if ecoule >= 6 and not getattr(self, "_vu_distante", True):
            self.image_distante.setText(
                f"Aucune image de {getattr(self, 'nom', 'votre correspondant')}.\n\n"
                "Sa caméra est coupée, absente, ou utilisée par un autre programme\n"
                "— par exemple un second NKUL ouvert sur le même ordinateur.")

    def rafraichir(self) -> None:
        """Actualise durée, palier et qualité perçue."""
        if self.session is None:
            return
        etat = self.session.snapshot()
        duree = int(etat["durée_s"])
        flux = etat["flux"]
        self._expliquer_cadres_noirs()
        tampon = etat["tampon"]

        self.titre.setText(
            f"Appel avec {getattr(self, 'nom', '') or self.session.peer_id[:12] + '…'}"
            f"  ·  {duree // 60:02d}:{duree % 60:02d}")

        perte = max(tampon["perte"], etat["perte_distante"])
        commentaire = ""
        if flux["état"] == "dérive":
            commentaire = " · réseau encombré, débit réduit"
        elif flux["état"] == "perte":
            commentaire = f" · {perte * 100:.0f} % de perte, débit réduit"
        chemin = {"direct": "direct", "relais": "relayé",
                  "recherche": "recherche du chemin…"}.get(etat.get("chemin"), "")
        codecs_texte = ""
        media = getattr(self.session, "media", None) or {}
        try:
            if media.get("video") is not None:
                video = media["video"].etat()
                if video.get("encodeur"):
                    codecs_texte += f"{video['encodeur'].upper()} {video.get('resolution', '')} · "
            if media.get("audio") is not None:
                audio = media["audio"].etat()
                codecs_texte += ("Opus" if audio.get("codec") == "opus" else "son brut") + " · "
        except Exception:
            codecs_texte = ""
        self.detail.setText(
            f"{chemin} · {codecs_texte}{flux['palier']} · {flux['débit'] // 1000} kbit/s · "
            f"tampon {tampon['retard_ms']:.0f} ms · "
            f"aller-retour {etat['aller_retour_ms']:.0f} ms{commentaire}")

        # Qualité : la perte pèse davantage que la latence, car elle s'entend.
        note = 100.0
        note -= min(60.0, perte * 400)
        note -= min(25.0, max(0.0, etat["aller_retour_ms"] - 150) / 10)
        note -= min(15.0, max(0.0, tampon["retard_ms"] - 80) / 8)
        self.qualite.setValue(int(max(0, note)))
        self.qualite.setToolTip(
            f"Qualité estimée {int(max(0, note))} %  —  "
            f"perte {perte * 100:.1f} %, aller-retour "
            f"{etat['aller_retour_ms']:.0f} ms")


class CallSummaryDialog(QDialog):
    """Résumé de fin d'appel : durée, volume, qualité."""

    def __init__(self, label: str, resume: dict, parent=None) -> None:
        super().__init__(parent)
        self.setWindowTitle("Appel terminé")
        self.setMinimumWidth(440)

        layout = QVBoxLayout(self)
        layout.setContentsMargins(30, 26, 30, 24)
        layout.setSpacing(12)

        titre = QLabel(f"Appel terminé avec {label}")
        titre.setFont(ui_font(13, QFont.DemiBold))
        layout.addWidget(titre)

        duree = int(resume.get("durée_s", 0))
        lignes = [
            f"Durée ............. {duree // 60:02d}:{duree % 60:02d}",
            f"Paquets ........... {resume.get('émis', 0)} émis, "
            f"{resume.get('reçus', 0)} reçus",
            f"Volume ............ {resume.get('ko_émis', 0)} Kio émis, "
            f"{resume.get('ko_reçus', 0)} Kio reçus",
            f"Perte constatée ... {resume.get('perte_distante', 0) * 100:.1f} %",
            f"Aller-retour ...... {resume.get('aller_retour_ms', 0):.0f} ms",
        ]
        for texte in lignes:
            ligne = QLabel(texte)
            ligne.setFont(mono_font(9))
            ligne.setStyleSheet(f"color: {C['slate']};")
            layout.addWidget(ligne)

        boutons = QHBoxLayout()
        boutons.addStretch(1)
        fermer = QPushButton("Fermer")
        style_button(fermer, "primary")
        fermer.clicked.connect(self.accept)
        boutons.addWidget(fermer)
        layout.addLayout(boutons)


def verifier_capacites(parent=None) -> bool:
    """
    Contrôle que la machine peut appeler, et explique sinon.

    Appelé avant de proposer un appel : un bouton qui échoue au clic est pire
    qu'un bouton qui dit pourquoi il ne peut rien faire.
    """
    disponible = capacites()
    if disponible.appel_audio:
        return True
    # Ouvert sans boucle imbriquée : cette fonction est appelée depuis une
    # coroutine, où exec_() ferait repartir d'autres tâches à l'intérieur.
    avis = CallCapabilityNotice(disponible.manques(), parent)
    avis.setAttribute(Qt.WA_DeleteOnClose)
    avis.open()
    return False
