"""
nkul/ui/qt/messages_ui.py — Enregistrer un message vocal ou vidéo, chercher
dans les messages, consulter l'historique des appels.
"""

from __future__ import annotations

import time
from pathlib import Path

from PyQt5.QtCore import Qt, QTimer, pyqtSignal
from PyQt5.QtGui import QFont
from PyQt5.QtWidgets import (
    QComboBox, QDialog, QHBoxLayout, QLabel, QLineEdit, QListWidget,
    QListWidgetItem, QProgressBar, QPushButton, QVBoxLayout,
)

from .theme import C, mono_font, style_button, ui_font


def _horloge(secondes: float) -> str:
    secondes = int(secondes)
    return f"{secondes // 60}:{secondes % 60:02d}"


# ================================================================ enregistrement

class EnregistrementDialog(QDialog):
    """
    Enregistrement d'un message vocal (ou vidéo) : chronomètre, niveau du micro,
    aperçu de la caméra ; Annuler ou Envoyer.
    """

    niveau = pyqtSignal(float)
    apercu = pyqtSignal(object)

    def __init__(self, destinataire: str, chemin: Path, video: bool = False,
                 consigne: str = "", sources: dict | None = None, parent=None,
                 config=None) -> None:
        super().__init__(parent)
        from ...core.media import messages_media
        self.video = video
        self.chemin = Path(chemin)
        self.duree = 0.0
        self.setWindowTitle(("Message vidéo" if video else "Message vocal") + f" pour {destinataire}")
        self.setMinimumWidth(340)
        self.resize(520 if video else 440, 420 if video else 220)
        mise = QVBoxLayout(self)
        if consigne:
            note = QLabel(consigne)
            note.setWordWrap(True)
            note.setStyleSheet(f"color: {C['slate']};")
            mise.addWidget(note)
        self.ecran = None
        if video:
            self.ecran = QLabel("Ouverture de la caméra…")
            self.ecran.setAlignment(Qt.AlignCenter)
            self.ecran.setMinimumHeight(200)
            self.ecran.setStyleSheet("background: #0B1416; color: #DDE6E8;")
            mise.addWidget(self.ecran, 1)
        # Rapport 17.10 : le voyant rouge clignotant rendait la fenêtre
        # « instable » à l'œil — le temps qui avance suffit comme repère.
        # Et chaque élément a sa propre ligne : le chronomètre ne recouvre plus
        # le spectre quand le conseil du micro s'affiche.
        mise.setSizeConstraint(QVBoxLayout.SetMinimumSize)
        ligne = QHBoxLayout()
        self.chrono = QLabel("0:00")
        self.chrono.setFont(mono_font(14))
        self.chrono.setAccessibleName("Durée enregistrée")
        ligne.addWidget(self.chrono)
        self.jauge = QProgressBar()
        self.jauge.setRange(0, 100)
        self.jauge.setTextVisible(False)
        self.jauge.setFixedHeight(8)
        ligne.addWidget(self.jauge, 1)
        mise.addLayout(ligne)
        # Ce que le micro capte AVANT traitement (17.8) : voix, souffle ou rien.
        from .spectre import CONSEIL_MUET, ChercheurMicro, SpectreMicro, remplir_micros
        self.spectre = SpectreMicro()
        self.spectre.setFixedHeight(56)
        mise.addWidget(self.spectre)
        self.config = config
        self._sources = sources or {}
        self.choix_micro = None
        if self._sources.get("micro") is None:          # micro réel : on peut le choisir
            ligne_micro = QHBoxLayout()
            etiquette = QLabel("Micro :")
            ligne_micro.addWidget(etiquette)
            self.choix_micro = QComboBox()
            remplir_micros(self.choix_micro, config.get("calls.micro") if config else None)
            self.choix_micro.currentIndexChanged.connect(lambda _i: self._changer_micro())
            ligne_micro.addWidget(self.choix_micro, 1)
            mise.addLayout(ligne_micro)
            self.chercheur = ChercheurMicro(self.choix_micro, avant=self._liberer_micro,
                                            apres=self._micro_trouve)
            self.chercheur.setVisible(False)            # proposé quand le micro est muet
            mise.addWidget(self.chercheur, 0, Qt.AlignLeft)
        # Voix ou musique (17.17.2) : la chaîne de la voix (réduction de bruit,
        # gain qui suit la parole) écrase une note tenue ; « Musique » enregistre
        # à 48 kHz, sans traitement, à 96 kbit/s.
        self.choix_son = None
        if not video:
            ligne_son = QHBoxLayout()
            ligne_son.addWidget(QLabel("Son :"))
            self.choix_son = QComboBox()
            self.choix_son.addItem("Voix — naturelle, seulement amplifiée", "voix")
            self.choix_son.addItem("Voix dans un lieu bruyant — bruit de fond atténué", "voix_bruit")
            self.choix_son.addItem("Musique ou ambiance — son fidèle, sans traitement", "musique")
            self.choix_son.setToolTip(
                "Voix : votre voix telle quelle, amplifiée (fichier léger). Lieu bruyant : le bruit "
                "continu est atténué, la voix peut sonner un peu métallique. Musique : pour faire "
                "entendre un son tel quel — fichier environ quatre fois plus lourd.")
            mode = (config.get("messages.son", "voix") if config else "voix") or "voix"
            self.choix_son.setCurrentIndex(max(0, self.choix_son.findData(mode)))
            self.choix_son.currentIndexChanged.connect(lambda _i: self._changer_son())
            ligne_son.addWidget(self.choix_son, 1)
            mise.addLayout(ligne_son)
        self.erreur = QLabel("")
        self.erreur.setWordWrap(True)
        self.erreur.setStyleSheet(f"color: {C['danger']};")
        mise.addWidget(self.erreur)
        boutons = QHBoxLayout()
        boutons.addStretch(1)
        annuler = QPushButton("Annuler")
        annuler.clicked.connect(self._annuler)
        boutons.addWidget(annuler)
        self.envoyer = QPushButton("Envoyer")
        style_button(self.envoyer, "primary")
        self.envoyer.clicked.connect(self._terminer)
        boutons.addWidget(self.envoyer)
        mise.addLayout(boutons)

        self.niveau.connect(lambda n: self.jauge.setValue(int(n * 100)))
        self.apercu.connect(self._montrer)
        def _sur_muet(muet: bool) -> None:
            self.erreur.setStyleSheet(f"color: {C['danger']};")
            self.erreur.setText(CONSEIL_MUET if muet else "")
            if getattr(self, "chercheur", None) is not None and muet:
                self.chercheur.setVisible(True)
            self._agrandir()
        self.spectre.muet_change.connect(_sur_muet)
        self.enregistreur = None
        self._demarrer()
        self._minuteur = QTimer(self)
        self._minuteur.setInterval(200)
        self._minuteur.timeout.connect(self._tic)
        self._minuteur.start()

    def _demarrer(self) -> None:
        from ...core.media import messages_media
        sources = self._sources
        micro = sources.get("micro")
        mode_son = self.choix_son.currentData() if self.choix_son is not None else "voix"
        musique = mode_son == "musique"
        if micro is None and self.choix_micro is not None:
            from ...core.media.peripheriques import SourceMicro
            micro = SourceMicro(self.choix_micro.currentData() or None,
                                frequence=48_000 if musique else 16_000)
        try:
            if self.video:
                self.enregistreur = messages_media.EnregistreurVideo(
                    self.chemin, camera=sources.get("camera"), micro=micro,
                    on_apercu=self.apercu.emit, on_brut=self.spectre.trame.emit)
            else:
                self.enregistreur = messages_media.EnregistreurVocal(
                    self.chemin, source=micro, on_niveau=self.niveau.emit,
                    on_brut=self.spectre.trame.emit, musique=musique,
                    reduire_bruit=mode_son == "voix_bruit")
            self.enregistreur.demarrer()
            self.envoyer.setEnabled(True)
        except Exception as erreur:
            import logging
            logging.getLogger("nkul.ui").exception("enregistrement impossible")
            if self.enregistreur is not None:
                try:
                    self.enregistreur.annuler()
                except Exception:
                    pass
            self.enregistreur = None
            self.erreur.setText(f"Enregistrement impossible : {erreur}")
            self.envoyer.setEnabled(False)

    def _changer_micro(self) -> None:
        """Un autre micro : l'enregistrement repart de zéro avec lui, et le choix est retenu."""
        if self.enregistreur is not None:
            self.enregistreur.annuler()
            self.enregistreur = None
        if self.config is not None:
            self.config.set("calls.micro", self.choix_micro.currentData() or None)
            self.config.save()
            from ...core.media.peripheriques import appliquer
            appliquer(self.config)
        self.spectre.reinitialiser()
        self.erreur.setText("")
        self._demarrer()

    def _changer_son(self) -> None:
        """Voix ↔ musique : l'enregistrement repart de zéro dans le nouveau mode, retenu."""
        if self.enregistreur is not None:
            self.enregistreur.annuler()
            self.enregistreur = None
        if self.config is not None:
            self.config.set("messages.son", self.choix_son.currentData())
            self.config.save()
        self.spectre.reinitialiser()
        self.erreur.setText("")
        self._demarrer()

    def _agrandir(self) -> None:
        """La fenêtre grandit pour ce qu'elle doit montrer, sans jamais rétrécir sous son minimum."""
        voulu = self.sizeHint().expandedTo(self.minimumSizeHint())
        self.resize(max(self.width(), voulu.width()), max(self.height(), voulu.height()))

    def _liberer_micro(self) -> None:
        if self.enregistreur is not None:
            self.enregistreur.annuler()
            self.enregistreur = None

    def _micro_trouve(self, meilleur, compte_rendu: str) -> None:
        if meilleur is not None and self.config is not None:
            self.config.set("calls.micro", meilleur["choix"])
            self.config.save()
            from ...core.media.peripheriques import appliquer
            appliquer(self.config)
        self.spectre.reinitialiser()
        self._demarrer()
        self.erreur.setStyleSheet(f"color: {C['verified'] if meilleur else C['danger']};")
        self.erreur.setText(compte_rendu)
        self._agrandir()

    def _montrer(self, image) -> None:
        if self.ecran is None:
            return
        from .calls import CallPanel
        pixmap = CallPanel._pixmap(image, self.ecran)
        if pixmap is not None:
            self.ecran.setPixmap(pixmap)

    def _tic(self) -> None:
        if self.enregistreur is None:
            return
        self.chrono.setText(_horloge(self.enregistreur.duree_s))
        if self.enregistreur.limite_atteinte:
            self._terminer()

    def _terminer(self) -> None:
        self._minuteur.stop()
        if self.enregistreur is not None:
            self.duree = self.enregistreur.arreter()
            self.enregistreur = None
        if self.duree < 0.5:
            self.erreur.setText("Trop court : maintenez l'enregistrement au moins une demi-seconde.")
            self._annuler()
            return
        self.accept()

    def _annuler(self) -> None:
        self._minuteur.stop()
        if self.enregistreur is not None:
            self.enregistreur.annuler()
            self.enregistreur = None
        self.reject()

    def closeEvent(self, evenement) -> None:    # noqa: N802 - API Qt
        if self.enregistreur is not None:
            self.enregistreur.annuler()
            self.enregistreur = None
        super().closeEvent(evenement)


# ===================================================================== recherche

class RechercheDialog(QDialog):
    """Recherche dans les messages — d'une conversation, ou de toutes."""

    ouvrir = pyqtSignal(str, str)      # (nature, identifiant) : conversation à ouvrir

    def __init__(self, kernel, peer_id: str | None = None, parent=None) -> None:
        super().__init__(parent)
        self.kernel = kernel
        self.setWindowTitle("Rechercher dans les messages")
        self.setMinimumWidth(360)
        self.resize(620, 480)
        mise = QVBoxLayout(self)
        ligne = QHBoxLayout()
        self.champ = QLineEdit()
        self.champ.setPlaceholderText("Mot ou expression — sans tenir compte des majuscules ni des accents")
        self.champ.returnPressed.connect(self.chercher)
        ligne.addWidget(self.champ, 1)
        self.portee = QComboBox()
        self.portee.addItem("Toutes les conversations", None)
        if peer_id:
            peer = kernel.registry.get(peer_id)
            self.portee.addItem(f"Avec {peer.label if peer else peer_id[:12]}", peer_id)
            self.portee.setCurrentIndex(1)
        ligne.addWidget(self.portee)
        bouton = QPushButton("Chercher")
        style_button(bouton, "primary")
        bouton.clicked.connect(self.chercher)
        ligne.addWidget(bouton)
        mise.addLayout(ligne)
        self.resume = QLabel("")
        self.resume.setStyleSheet(f"color: {C['slate']};")
        mise.addWidget(self.resume)
        self.resultats = QListWidget()
        self.resultats.itemActivated.connect(self._ouvrir)
        mise.addWidget(self.resultats, 1)

    def chercher(self) -> None:
        texte = self.champ.text().strip()
        self.resultats.clear()
        if not texte:
            return
        trouves = self.kernel.rechercher(texte, peer_id=self.portee.currentData())
        for message in trouves:
            if message.group_id:
                groupe = self.kernel.groups.get(message.group_id)
                lieu = f"[{groupe.name}]" if groupe else "[groupe]"
            else:
                peer = self.kernel.registry.get(message.peer_id)
                lieu = peer.label if peer else message.peer_id[:12] + "…"
            sens = "→" if message.direction == "out" else "←"
            extrait = message.content.replace("\n", " ")
            element = QListWidgetItem(f"{message.stamp()}  {sens} {lieu} — {extrait[:120]}")
            element.setData(Qt.UserRole, ("group" if message.group_id else "peer",
                                          message.group_id or message.peer_id))
            self.resultats.addItem(element)
        self.resume.setText(f"{len(trouves)} message(s) trouvé(s)." if trouves
                            else "Aucun message ne contient ce texte.")

    def _ouvrir(self, element) -> None:
        nature, identifiant = element.data(Qt.UserRole)
        self.ouvrir.emit(nature, identifiant)


# ======================================================== historique des appels

class HistoriqueAppelsDialog(QDialog):
    """Appels passés, reçus, manqués — avec « Rappeler »."""

    rappeler = pyqtSignal(str, bool)   # (peer_id, vidéo)

    ICONES = {"terminé": "", "manqué": "⚠ manqué", "sans réponse": "sans réponse",
              "refusé": "refusé", "occupé": "occupé", "non authentifié": "non authentifié"}

    def __init__(self, kernel, peer_id: str | None = None, parent=None) -> None:
        super().__init__(parent)
        self.kernel = kernel
        self.setWindowTitle("Historique des appels")
        self.setMinimumWidth(360)
        self.resize(560, 460)
        mise = QVBoxLayout(self)
        self.liste = QListWidget()
        mise.addWidget(self.liste, 1)
        appels = kernel.historique_appels(peer_id, 200)
        for appel in appels:
            peer = kernel.registry.get(appel["peer_id"])
            nom = peer.label if peer else appel["peer_id"][:12] + "…"
            sens = "↗" if appel["sortant"] else "↘"
            genre = "vidéo" if appel["video"] else "audio"
            quand = time.strftime("%d/%m %H:%M", time.localtime(appel["debut"]))
            issue = self.ICONES.get(appel["issue"], appel["issue"])
            duree = f"{appel['duree_s'] // 60} min {appel['duree_s'] % 60:02d} s" if appel["duree_s"] else ""
            texte = f"{sens}  {quand}  {nom} — appel {genre}" + (f" · {duree}" if duree else "") + \
                (f" · {issue}" if issue else "")
            element = QListWidgetItem(texte)
            if appel["issue"] == "manqué":
                element.setForeground(Qt.red)
            element.setData(Qt.UserRole, (appel["peer_id"], bool(appel["video"])))
            self.liste.addItem(element)
        if not appels:
            vide = QListWidgetItem("Aucun appel pour l'instant.")
            vide.setFlags(Qt.NoItemFlags)
            self.liste.addItem(vide)
        ligne = QHBoxLayout()
        bouton = QPushButton("Rappeler")
        style_button(bouton, "primary")
        bouton.clicked.connect(self._rappeler)
        ligne.addWidget(bouton)
        ligne.addStretch(1)
        fermer = QPushButton("Fermer")
        fermer.clicked.connect(self.accept)
        ligne.addWidget(fermer)
        mise.addLayout(ligne)
        self.liste.itemActivated.connect(lambda _e: self._rappeler())

    def _rappeler(self) -> None:
        element = self.liste.currentItem()
        donnees = element.data(Qt.UserRole) if element else None
        if donnees:
            self.rappeler.emit(*donnees)
            self.accept()
