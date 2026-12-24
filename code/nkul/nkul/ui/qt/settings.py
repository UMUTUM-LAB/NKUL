"""
nkul/ui/qt/settings.py — Configuration, aide et informations.

Le fichier de configuration compte une cinquantaine de paramètres et l'interface
n'en exposait aucun : il fallait passer par la console ou éditer un JSON. Ces
dialogues les rendent accessibles à quelqu'un qui n'est pas informaticien.

Deux partis pris. Chaque réglage est accompagné d'une phrase qui dit ce qu'il
change concrètement, et non de son nom technique. Et les réglages dont le
mauvais usage est dangereux — effacement de sécurité, difficulté de la preuve de
travail, politique de relais — portent un avertissement plutôt qu'une simple
étiquette.
"""

from __future__ import annotations

import contextlib

from PyQt5.QtCore import Qt
from PyQt5.QtGui import QFont
from PyQt5.QtWidgets import (
    QCheckBox, QComboBox, QDialog, QFormLayout, QFrame, QHBoxLayout, QLabel,
    QLineEdit, QMessageBox, QPlainTextEdit, QPushButton, QScrollArea, QSlider, QSpinBox, QTabWidget,
    QTextBrowser,
    QVBoxLayout, QWidget,
)

from .logo import logo_pixmap
from .theme import C, mono_font, style_button, teinter, ui_font


def _titre(texte: str) -> QLabel:
    label = QLabel(texte)
    label.setFont(ui_font(14, QFont.DemiBold))
    return label


def _explication(texte: str) -> QLabel:
    """Phrase expliquant ce qu'un réglage change réellement."""
    label = QLabel(texte)
    label.setWordWrap(True)
    label.setFont(ui_font(9))
    label.setStyleSheet(f"color: {C['slate']}; background: transparent;")
    return label


def _avertissement(texte: str) -> QLabel:
    label = QLabel("⚠ " + texte)
    label.setWordWrap(True)
    label.setFont(ui_font(9))
    label.setStyleSheet(f"color: {C['pending']}; background: transparent;")
    return label


class _Page(QWidget):
    """Page de réglages : une suite de blocs « intitulé, contrôle, explication »."""

    def __init__(self, parent=None) -> None:
        super().__init__(parent)
        self._layout = QVBoxLayout(self)
        self._layout.setContentsMargins(22, 20, 22, 20)
        self._layout.setSpacing(6)

    def bloc(self, intitule: str, controle: QWidget, explication: str,
             avertissement: str = "") -> QWidget:
        titre = QLabel(intitule)
        titre.setFont(ui_font(10, QFont.DemiBold))
        self._layout.addWidget(titre)

        ligne = QHBoxLayout()
        ligne.setContentsMargins(0, 2, 0, 2)
        ligne.addWidget(controle)
        ligne.addStretch(1)
        self._layout.addLayout(ligne)

        self._layout.addWidget(_explication(explication))
        if avertissement:
            self._layout.addWidget(_avertissement(avertissement))
        self._layout.addSpacing(14)
        return controle

    def terminer(self) -> None:
        self._layout.addStretch(1)


class SettingsDialog(QDialog):
    """Réglages du nœud, classés par domaine."""

    def __init__(self, kernel, parent=None) -> None:
        super().__init__(parent)
        self.kernel = kernel
        self.config = kernel.config
        self.setWindowTitle("Réglages de NKUL")
        self.setMinimumSize(680, 620)

        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(0)

        entete = QWidget()
        # Sélecteur obligatoire : sans lui, la bordure se propage à chaque
        # étiquette de l'en-tête, soulignée d'un trait parasite.
        entete.setObjectName("EnteteDialogue")
        entete.setStyleSheet(f"#EnteteDialogue {{ background: {C['surface']};"
                             f" border-bottom: 1px solid {C['line']}; }}")
        ligne = QHBoxLayout(entete)
        ligne.setContentsMargins(22, 16, 22, 16)
        logo = QLabel()
        logo.setPixmap(logo_pixmap(40))
        ligne.addWidget(logo)
        colonne = QVBoxLayout()
        colonne.setSpacing(1)
        titre = QLabel("Réglages")
        titre.setFont(ui_font(14, QFont.DemiBold))
        titre.setStyleSheet("background: transparent;")
        colonne.addWidget(titre)
        sous = QLabel("Les modifications prennent effet immédiatement, "
                      "sauf mention contraire.")
        sous.setFont(ui_font(9))
        sous.setStyleSheet(f"color: {C['slate']}; background: transparent;")
        colonne.addWidget(sous)
        ligne.addLayout(colonne)
        ligne.addStretch(1)
        layout.addWidget(entete)

        self.onglets = QTabWidget()
        for nom, page in (("Identité", self._page_identite()),
                          ("Réseau", self._page_reseau()),
                          ("Confidentialité", self._page_confidentialite()),
                          ("Sécurité", self._page_securite()),
                          ("Appels", self._page_appels()),
                          ("Notifications", self._page_notifications()),
                          ("Données", self._page_donnees()),
                          ("Affichage", self._page_affichage())):
            defilement = QScrollArea()
            defilement.setWidgetResizable(True)
            # Jamais de défilement de côté : les explications se replient.
            defilement.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
            defilement.setWidget(page)
            self.onglets.addTab(defilement, nom)
        layout.addWidget(self.onglets, 1)

        pied = QWidget()
        pied.setObjectName("PiedDialogue")
        pied.setStyleSheet(f"#PiedDialogue {{ background: {C['surfaceAlt']};"
                           f" border-top: 1px solid {C['line']}; }}")
        boutons = QHBoxLayout(pied)
        boutons.setContentsMargins(22, 12, 22, 12)
        self.etat = QLabel()
        self.etat.setFont(mono_font(8))
        self.etat.setStyleSheet(f"color: {C['verified']}; background: transparent;")
        boutons.addWidget(self.etat)
        boutons.addStretch(1)
        fermer = QPushButton("Fermer")
        style_button(fermer, "default")
        fermer.clicked.connect(self.reject)
        boutons.addWidget(fermer)
        appliquer = QPushButton("Enregistrer")
        style_button(appliquer, "primary")
        appliquer.clicked.connect(self._appliquer)
        boutons.addWidget(appliquer)
        layout.addWidget(pied)

    # ------------------------------------------------------------- identité

    def _page_identite(self) -> _Page:
        page = _Page()
        self.nom = QLineEdit(self.config.get("node.alias") or "")
        self.nom.setPlaceholderText("Votre nom, tel que vos correspondants le verront")
        self.nom.setMinimumWidth(320)
        page.bloc("Votre nom", self.nom,
                  "Il s'affiche en haut de la fenêtre et accompagne votre carte "
                  "d'identité. Sans nom, l'application n'a que votre identifiant "
                  "à montrer, ce qui n'aide personne.")

        identifiant = QLineEdit(self.kernel.identity.peer_id)
        identifiant.setReadOnly(True)
        identifiant.setFont(mono_font(9))
        identifiant.setMinimumWidth(460)
        page.bloc("Votre identifiant", identifiant,
                  "C'est votre clé publique. Vous pouvez la communiquer sans "
                  "risque : elle ne permet pas de lire vos messages.")

        empreinte = QLineEdit(self.kernel.identity.fingerprint)
        empreinte.setReadOnly(True)
        empreinte.setFont(mono_font(11, QFont.Bold))
        empreinte.setMinimumWidth(400)
        page.bloc("Votre empreinte", empreinte,
                  "Version courte de votre identifiant, à faire vérifier de vive "
                  "voix par vos correspondants.")
        page.terminer()
        return page

    # -------------------------------------------------------------- réseau

    def _page_reseau(self) -> _Page:
        page = _Page()

        self.port_transport = QSpinBox()
        self.port_transport.setRange(1024, 65535)
        self.port_transport.setValue(self.config.get("network.transport_port", 9468))
        page.bloc("Port de communication", self.port_transport,
                  "Le port par lequel vos correspondants vous joignent. À changer "
                  "seulement s'il est déjà occupé sur votre machine.",
                  "Prend effet au prochain démarrage.")

        self.dht = QCheckBox("Chercher des correspondants sur Internet")
        self.dht.setChecked(self.config.get("network.enable_dht", True))
        page.bloc("Annuaire distribué", self.dht,
                  "Permet de retrouver un correspondant hors de votre réseau "
                  "local, à partir de son identifiant. Sans lui, seuls les "
                  "correspondants du même réseau sont joignables.",
                  "Prend effet au prochain démarrage.")

        self.ipfs = QCheckBox("Activer le stockage distribué")
        self.ipfs.setChecked(self.config.get("ipfs.enabled", True))
        page.bloc("Messages différés", self.ipfs,
                  "Permet de laisser un message à un correspondant hors ligne. "
                  "Exige un logiciel IPFS installé sur votre machine ; sans lui, "
                  "les messages sont conservés localement et repartent au retour "
                  "du correspondant.")

        self.tor = QCheckBox("Faire passer mes communications par Tor")
        self.tor.setChecked(self.config.get("tor.enabled", False))
        self.tor.toggled.connect(self._tor_bascule)
        page.bloc("Réseau Tor", self.tor,
                  "Masque votre adresse réseau à vos correspondants et aux "
                  "observateurs. Exige le logiciel Tor installé et démarré sur "
                  "votre machine.",
                  "Ralentit la recherche de correspondants.")

        self.tor_tester = QPushButton("Vérifier que Tor est prêt")
        style_button(self.tor_tester, "default")
        self.tor_tester.clicked.connect(self._tor_diagnostiquer)
        page._layout.addWidget(self.tor_tester)

        self.tor_rapport = QLabel()
        self.tor_rapport.setWordWrap(True)
        self.tor_rapport.setFont(mono_font(8))
        self.tor_rapport.setTextInteractionFlags(Qt.TextSelectableByMouse)
        self.tor_rapport.setVisible(False)
        page._layout.addWidget(self.tor_rapport)
        page._layout.addSpacing(14)

        # --- Adresse cachée (17.7)
        self.adresse_cachee = QCheckBox("Toujours passer par un relais")
        self.adresse_cachee.setChecked(bool(self.config.get("relais.adresse_cachee", True)))
        etat = self.kernel.etat_relais() if hasattr(self.kernel, "etat_relais") else {}
        page.bloc("Adresse cachée", self.adresse_cachee,
                  "Messages et appels passent par un relais : vos correspondants ne voient que "
                  "l'adresse du relais, jamais la vôtre. Le relais, lui, ne lit rien (tout est "
                  "chiffré de bout en bout) mais voit qui parle à qui.",
                  ("Actuellement : cachée, par " + str(etat.get("relais")) + ".")
                  if etat.get("cachee") else
                  "Actuellement : aucun relais n'a accepté — votre adresse reste visible.")
        self.serveurs_relais = QPlainTextEdit("\n".join(self.config.get("relais.serveurs", []) or []))
        self.serveurs_relais.setPlaceholderText("identifiant@hôte:port — une ligne par relais "
                                                "(affichée par « python relais.py » sur votre serveur)")
        self.serveurs_relais.setFixedHeight(64)
        self.serveurs_relais.setMinimumWidth(420)
        page.bloc("Vos relais (serveur, VPS)", self.serveurs_relais,
                  "Essayés en premier. Un petit serveur loué (VPS) fait un excellent relais : "
                  "toujours allumé, et vous seul en avez les journaux.")
        self.relais_proches = QCheckBox("À défaut, un correspondant de confiance")
        self.relais_proches.setChecked(bool(self.config.get("relais.proches", True)))
        page.bloc("Relais de secours", self.relais_proches,
                  "Un correspondant vérifié, en ligne, qui accepte de servir de relais. Il "
                  "connaîtra votre adresse : choisissez des proches.")
        self.servir_relais = QComboBox()
        for valeur, texte in (("off", "Ne servir de relais d'adresse à personne"),
                              ("contacts", "À mes contacts"),
                              ("approuves", "À mes contacts vérifiés seulement"),
                              ("tous", "À tout le monde (serveur dédié)")):
            self.servir_relais.addItem(texte, valeur)
        self.servir_relais.setCurrentIndex(max(0, self.servir_relais.findData(
            self.config.get("relais.servir", "contacts"))))
        page.bloc("Servir de relais d'adresse", self.servir_relais,
                  "Vos proches peuvent cacher leur adresse derrière la vôtre. Leurs appels "
                  "consomment alors votre connexion (jusqu'à 3 Mbit/s par appel vidéo).")

        # --- Relais de la maison (17.18)
        self.maison = QCheckBox("Ce PC sert de relais Internet à mes appareils et à mes contacts")
        self.maison.setChecked(bool(self.config.get("relais.maison", False)))
        page.bloc("Relais de la maison", self.maison,
                  "Sans serveur loué : ce PC, laissé allumé à la maison, ouvre un port sur la "
                  "box et relaie vos messages et appels quand vos téléphones sont en données "
                  "mobiles. Un vieux portable branché convient très bien (sa batterie tient "
                  "pendant les coupures).")
        self.nom_public = QLineEdit(str(self.config.get("relais.nom_public", "") or ""))
        self.nom_public.setPlaceholderText("facultatif : maison.duckdns.org, ou 41.202.x.x:7001")
        self.nom_public.setMinimumWidth(320)
        page.bloc("Nom ou adresse fixe", self.nom_public,
                  "Seulement si la box ne sait pas ouvrir le port toute seule (redirection faite à "
                  "la main), ou pour un nom DynDNS gratuit qui suit l'adresse de la box quand elle "
                  "change.")
        self.maison_verifier = QPushButton("Vérifier que ce PC est joignable depuis Internet")
        style_button(self.maison_verifier, "default")
        self.maison_verifier.clicked.connect(self._verifier_maison)
        page._layout.addWidget(self.maison_verifier)
        self.maison_rapport = QLabel()
        self.maison_rapport.setWordWrap(True)
        self.maison_rapport.setTextInteractionFlags(Qt.TextSelectableByMouse)
        self.maison_rapport.setVisible(False)
        page._layout.addWidget(self.maison_rapport)
        self.maison_qr = QLabel()
        self.maison_qr.setVisible(False)
        page._layout.addWidget(self.maison_qr)
        self.maison_copier = QPushButton("Copier la carte relais")
        self.maison_copier.setVisible(False)
        self.maison_copier.clicked.connect(self._copier_carte_relais)
        page._layout.addWidget(self.maison_copier)

        # --- Sans Internet (17.7)
        from ...core.network.proximite import bluetooth_disponible
        self.bluetooth = QCheckBox("Activer le Bluetooth")
        self.bluetooth.setChecked(bool(self.config.get("proximite.bluetooth", False)))
        page.bloc("Bluetooth", self.bluetooth,
                  "Pour écrire sans Internet à un voisin à portée (une dizaine de mètres).",
                  "" if bluetooth_disponible() else
                  "Ce système n'offre pas le Bluetooth à Python (macOS, ou Python trop ancien).")
        boite_bt = QWidget()
        colonne_bt = QVBoxLayout(boite_bt)
        colonne_bt.setContentsMargins(0, 0, 0, 0)
        self.bt_auto = QCheckBox("Trouver seul les appareils NKUL appairés à ce système")
        self.bt_auto.setChecked(bool(self.config.get("proximite.decouverte_auto", True)))
        colonne_bt.addWidget(self.bt_auto)
        ligne_bt = QHBoxLayout()
        chercher_bt = QPushButton("Rechercher maintenant")
        chercher_bt.clicked.connect(self._chercher_bluetooth)
        appairer_bt = QPushButton("Appairer un appareil…")
        appairer_bt.setToolTip("Ouvre les réglages Bluetooth du système")
        appairer_bt.clicked.connect(self._appairer_bluetooth)
        ligne_bt.addWidget(chercher_bt)
        ligne_bt.addWidget(appairer_bt)
        ligne_bt.addStretch(1)
        colonne_bt.addLayout(ligne_bt)
        self.bt_resultat = QLabel("")
        self.bt_resultat.setWordWrap(True)
        colonne_bt.addWidget(self.bt_resultat)
        page.bloc("Appareils à proximité", boite_bt,
                  "Appairez d'abord l'appareil dans le système (une seule fois, avec son code de "
                  "confirmation). NKUL essaie ensuite chaque appareil appairé : ceux qui font "
                  "tourner NKUL se présentent par une signature vérifiée et apparaissent dans "
                  "vos découvertes, comme sur le réseau local.")
        # --- Radio LoRa Meshtastic (17.15)
        from ...core.network.lora import meshtastic_disponible
        boite_lora = QWidget()
        colonne_lora = QVBoxLayout(boite_lora)
        colonne_lora.setContentsMargins(0, 0, 0, 0)
        self.lora = QCheckBox("Utiliser une radio Meshtastic branchée en USB")
        self.lora.setChecked(bool(self.config.get("lora.actif", False)))
        colonne_lora.addWidget(self.lora)
        ligne_lora = QHBoxLayout()
        ligne_lora.addWidget(QLabel("Port :"))
        self.lora_port = QComboBox()
        self.lora_port.setEditable(True)
        self.lora_port.addItem("Automatique (une seule radio branchée)", "")
        port_actuel = str(self.config.get("lora.port", "") or "")
        if port_actuel:
            self.lora_port.addItem(port_actuel, port_actuel)
            self.lora_port.setCurrentIndex(1)
        ligne_lora.addWidget(self.lora_port, 1)
        detecter = QPushButton("Détecter")
        detecter.setToolTip("Cherche les ports série où une radio Meshtastic est branchée")
        detecter.clicked.connect(self._detecter_lora)
        ligne_lora.addWidget(detecter)
        colonne_lora.addLayout(ligne_lora)
        self.lora_annonce = QCheckBox("M'annoncer sur la radio (les NKUL alentour me découvrent)")
        self.lora_annonce.setChecked(bool(self.config.get("lora.annonce", True)))
        colonne_lora.addWidget(self.lora_annonce)
        self.lora_passerelle = QCheckBox("Servir de passerelle au réseau local")
        self.lora_passerelle.setToolTip(
            "Les postes de votre Wi-Fi ou de votre réseau local qui n'ont pas de radio vous confient "
            "leurs messages : votre radio les porte à la passerelle d'en face, qui les remet. Vous ne "
            "pouvez ni les lire ni savoir à qui ils vont.")
        self.lora_passerelle.setChecked(bool(self.config.get("lora.passerelle", True)))
        colonne_lora.addWidget(self.lora_passerelle)
        page.bloc("Radio LoRa", boite_lora,
                  "Des textes courts à plusieurs kilomètres, sans Internet ni réseau mobile : "
                  "messages, accusés, authentification. Fichiers, images et appels n'y passent "
                  "pas (la radio transmet environ 1 kbit/s).",
                  "" if meshtastic_disponible() else
                  "La bibliothèque « meshtastic » manque : pip install meshtastic")

        # --- Wi-Fi sans routeur (17.15)
        boite_wifi = QWidget()
        colonne_wifi = QVBoxLayout(boite_wifi)
        colonne_wifi.setContentsMargins(0, 0, 0, 0)
        ligne_wifi = QHBoxLayout()
        ouvrir_wifi = QPushButton("Ouvrir ou rejoindre un réseau…")
        ouvrir_wifi.clicked.connect(self._wifi_dialogue)
        ligne_wifi.addWidget(ouvrir_wifi)
        ligne_wifi.addStretch(1)
        colonne_wifi.addLayout(ligne_wifi)
        page.bloc("Wi-Fi sans routeur", boite_wifi,
                  "Un poste ouvre un réseau Wi-Fi (une centaine de mètres) ; les autres le "
                  "rejoignent. Tout y fonctionne comme sur un réseau local : messages, "
                  "fichiers ET appels.")
        self.maillage_relayer = QCheckBox("Faire suivre les messages des autres, de proche en proche")
        self.maillage_relayer.setChecked(bool(self.config.get("proximite.relayer", True)))
        page.bloc("Maillage", self.maillage_relayer,
                  "Un message pour quelqu'un hors de portée passe de téléphone en ordinateur "
                  "jusqu'à lui (cinq sauts au plus). Vous ne pouvez pas le lire : il est "
                  "scellé pour son destinataire.")
        page.terminer()
        return page

    def _detecter_lora(self) -> None:
        from ...core.network.lora import meshtastic_disponible, ports_meshtastic
        if not meshtastic_disponible():
            QMessageBox.information(self, "Radio LoRa",
                                    "La bibliothèque « meshtastic » manque.\n\n"
                                    "Dans l'environnement de NKUL : pip install meshtastic")
            return
        ports = ports_meshtastic()
        while self.lora_port.count() > 1:
            self.lora_port.removeItem(1)
        for port in ports:
            self.lora_port.addItem(port, port)
        if len(ports) == 1:
            self.lora_port.setCurrentIndex(1)
        QMessageBox.information(self, "Radio LoRa",
                                ("Radio(s) trouvée(s) : " + ", ".join(ports)) if ports else
                                "Aucune radio détectée. Branchez-la en USB, vérifiez son pilote "
                                "série (CP210x ou CH9102), puis recommencez.")

    def _wifi_dialogue(self) -> None:
        from .dialogs import DialogueWifi
        DialogueWifi(self.kernel, self).exec_()

    def _tor_bascule(self, actif: bool) -> None:
        """Cocher Tor déclenche aussitôt la vérification, sans attendre."""
        if actif:
            self._tor_diagnostiquer()
        else:
            self.tor_rapport.setVisible(False)

    def _tor_diagnostiquer(self) -> None:
        """
        Contrôle chaque condition et affiche le résultat.

        La case ne faisait qu'écrire une ligne de configuration : l'utilisateur
        cochait Tor, redémarrait, et ne constatait rien — l'échec d'activation
        n'était affiché nulle part.
        """
        import asyncio

        from ...core.tor.gateway import TorGateway

        self.tor_rapport.setVisible(True)
        self.tor_rapport.setText("Vérification en cours…")
        self.tor_rapport.setStyleSheet(f"color: {C['slate']};")
        self.tor_tester.setEnabled(False)

        section = dict(self.config.section("tor"))
        section["enabled"] = True
        passerelle = TorGateway(section, self.kernel)

        async def _executer() -> None:
            try:
                points = await passerelle.diagnose()
            except Exception as erreur:
                self.tor_rapport.setText(f"Vérification impossible : {erreur}")
                self.tor_rapport.setStyleSheet(f"color: {C['danger']};")
                self.tor_tester.setEnabled(True)
                return

            lignes, manquants = [], 0
            for point in points:
                marque = "✓" if point["ok"] else "✗"
                lignes.append(f"{marque}  {point['nom']}")
                if not point["ok"]:
                    manquants += 1
                    if point.get("remede"):
                        lignes.append(f"      → {point['remede']}")

            if manquants:
                lignes += ["",
                           "Tor ne sera pas activé tant que ces points ne sont "
                           "pas satisfaits.",
                           "Vos communications continueront de fonctionner, "
                           "sans anonymat réseau."]
                couleur = C["danger"]
            else:
                actif = await self._tor_activer(passerelle)
                lignes += ["", "Tor est actif : vos communications passent "
                               "désormais par son réseau."] if actif else \
                          ["", "Tout est en place, mais l'activation a échoué. "
                               "Consultez l'onglet Console."]
                couleur = C["verified"] if actif else C["pending"]

            self.tor_rapport.setText("\n".join(lignes))
            self.tor_rapport.setStyleSheet(f"color: {couleur};")
            self.tor_tester.setEnabled(True)

        asyncio.ensure_future(_executer())

    def _verifier_maison(self) -> None:
        """Ouvre le port, lit le verdict de la box et montre la carte relais à scanner."""
        import asyncio
        if not hasattr(self.kernel, "relais_maison"):
            return
        self.maison_rapport.setVisible(True)
        self.maison_rapport.setText("Ouverture du port sur la box et vérification…")
        self.maison_rapport.setStyleSheet(f"color: {C['slate']};")
        self.maison_verifier.setEnabled(False)
        actif = self.maison.isChecked()

        async def _executer() -> None:
            try:
                etat = await self.kernel.relais_maison(actif=actif,
                                                       nom_public=self.nom_public.text())
            except Exception as erreur:
                etat = {"verdict": "erreur", "explication": f"Vérification impossible : {erreur}"}
            self._afficher_maison(etat)
            self.maison_verifier.setEnabled(True)

        asyncio.ensure_future(_executer())

    def _afficher_maison(self, etat: dict) -> None:
        lignes = [etat.get("explication", "")]
        box = etat.get("box") or {}
        if box.get("adresse_externe") or etat.get("ip_publique"):
            lignes.append(f"Adresse de la box : {box.get('adresse_externe') or '—'}  ·  "
                          f"vue d'Internet : {etat.get('ip_publique') or '—'}")
        if etat.get("adresse"):
            lignes.append(f"Adresse Internet annoncée : {etat['adresse']}  (appels : UDP "
                          f"{etat.get('port_udp') or '—'})")
        if not etat.get("actif"):
            lignes.append("La case « Ce PC sert de relais » n'est pas cochée : rien n'est servi.")
        else:
            lignes.append(f"Appareils inscrits en ce moment : {etat.get('inscrits', 0)}")
            # Un relais se joint en direct : les réglages ci-dessus l'ont suivi.
            self.adresse_cachee.setChecked(False)
            if self.servir_relais.currentData() == "off":
                self.servir_relais.setCurrentIndex(self.servir_relais.findData("contacts"))
        if etat.get("carte"):
            lignes.append("Sur chaque téléphone : Réglages → Relais → « Ajouter mon relais », "
                          "puis scannez ce code. Le téléphone doit être un contact authentifié "
                          "de ce PC.")
        self.maison_rapport.setText("\n".join(l for l in lignes if l))
        bon = etat.get("verdict") == "pret"
        self.maison_rapport.setStyleSheet(f"color: {C['verified'] if bon else C['danger']};")
        self._carte_relais = etat.get("carte")
        self.maison_copier.setVisible(bool(self._carte_relais))
        self.maison_qr.setVisible(False)
        if self._carte_relais:
            with contextlib.suppress(Exception):
                self.maison_qr.setPixmap(_qr_pixmap("nkul-relais:" + self._carte_relais, 200))
                self.maison_qr.setVisible(True)

    def _copier_carte_relais(self) -> None:
        from PyQt5.QtWidgets import QApplication
        if getattr(self, "_carte_relais", None):
            QApplication.clipboard().setText("nkul-relais:" + self._carte_relais)
            self.maison_copier.setText("Carte copiée ✓")

    async def _tor_activer(self, passerelle) -> bool:
        """Active la passerelle à chaud, sans attendre un redémarrage."""
        if self.kernel.tor is not None and self.kernel.tor.active:
            return True
        rapport = await passerelle.activate()
        if rapport.get("actif"):
            self.kernel.tor = passerelle
            return True
        return False

    # ------------------------------------------------------ confidentialité

    def _page_confidentialite(self) -> _Page:
        page = _Page()

        self.visibilite = QComboBox()
        self.visibilite.addItem("Me signaler et voir les autres", "announce")
        self.visibilite.addItem("Voir les autres sans me signaler", "listen")
        self.visibilite.addItem("Ne rien chercher sur le réseau local", "off")
        courant = self.config.get("network.lan_visibility", "announce")
        self.visibilite.setCurrentIndex(
            max(0, self.visibilite.findData(courant)))
        self.visibilite.setMinimumWidth(320)
        page.bloc("Visibilité sur le réseau local", self.visibilite,
                  "Sur un réseau de confiance — votre domicile, votre bureau — "
                  "vous signaler permet aux autres de vous trouver sans rien "
                  "saisir. Sur un réseau partagé, cela vous rend visible de tous "
                  "les autres utilisateurs.")

        self.oignon = QCheckBox("Faire transiter mes messages par d'autres correspondants")
        self.oignon.setChecked(self.config.get("anonymity.enabled", False))
        page.bloc("Acheminement indirect", self.oignon,
                  "Vos messages passent par plusieurs correspondants avant "
                  "d'arriver. Aucun d'eux ne peut les lire, et le destinataire "
                  "n'apprend pas votre adresse.",
                  "Exige au moins autant de correspondants vérifiés que d'étapes. "
                  "Ralentit l'envoi et consomme davantage de données.")

        self.sauts = QSpinBox()
        self.sauts.setRange(1, 5)
        self.sauts.setValue(self.config.get("anonymity.hops", 3))
        page.bloc("Nombre d'étapes", self.sauts,
                  "Plus il y a d'étapes, moins il est possible de remonter jusqu'à "
                  "vous — et plus l'envoi est lent. Trois est un bon équilibre.",
                  "Une seule étape ne protège que du destinataire : "
                  "le correspondant intermédiaire voit tout.")

        self.relais = QComboBox()
        self.relais.addItem("Ne servir de relais à personne", "off")
        self.relais.addItem("Servir de relais à mes contacts", "contacts")
        self.relais.addItem("Servir de relais à tout le monde", "open")
        self.relais.setCurrentIndex(max(0, self.relais.findData(
            self.config.get("anonymity.relay_policy", "contacts"))))
        self.relais.setMinimumWidth(320)
        page.bloc("Rendre service au réseau", self.relais,
                  "Accepter de relayer les messages des autres renforce la "
                  "protection de tous, y compris la vôtre : plus il y a de "
                  "relais, plus il est difficile de suivre un message.",
                  "« Tout le monde » ouvre votre connexion à des inconnus.")

        self.couverture = QCheckBox("Émettre en permanence, même sans rien envoyer")
        self.couverture.setChecked(self.config.get("anonymity.cover_traffic", False))
        page.bloc("Trafic de couverture", self.couverture,
                  "Sans cela, le simple fait que vous émettiez révèle que vous "
                  "communiquez. Avec, un observateur ne distingue plus les "
                  "moments où vous parlez de ceux où vous vous taisez.",
                  "Consomme des données en continu.")

        self.liste_blanche = QComboBox()
        for valeur, texte in (("off", "Tout correspondant authentifié"),
                              ("contacts", "Mes contacts seulement"),
                              ("approuves", "Mes contacts vérifiés seulement")):
            self.liste_blanche.addItem(texte, valeur)
        self.liste_blanche.setCurrentIndex(max(0, self.liste_blanche.findData(
            self.config.get("securite.liste_blanche", "off"))))
        page.bloc("Liste blanche : qui peut me joindre", self.liste_blanche,
                  "Les autres sont ignorés sans réponse et consignés au journal des accès. "
                  "En mode « vérifiés », un contact non vérifié peut seulement s'authentifier, "
                  "le temps que vous compariez vos codes.")
        page.terminer()
        return page

    # ------------------------------------------------------------ sécurité

    def _page_securite(self) -> _Page:
        page = _Page()
        garde = self.kernel.access

        self.verrou = QSpinBox()
        self.verrou.setRange(0, 7200)
        self.verrou.setSingleStep(60)
        self.verrou.setSuffix(" secondes")
        self.verrou.setSpecialValueText("Jamais")
        self.verrou.setValue(self.config.get("security.autolock_s", 900))
        page.bloc("Verrouiller après inactivité", self.verrou,
                  "Au-delà de ce délai sans action de votre part, l'application "
                  "se verrouille et redemande votre phrase secrète. Le réseau "
                  "continue de fonctionner pendant ce temps.")

        self.facteur = QCheckBox("Demander aussi un code à usage unique")
        self.facteur.setChecked(garde.has_totp)
        page.bloc("Second facteur", self.facteur,
                  "Ajoute un code à six chiffres, fourni par une application "
                  "d'authentification sur votre téléphone.",
                  "Si vous perdez ce téléphone et le secret, il faudra supprimer "
                  "le fichier access.json à la main.")

        self.effacement = QSpinBox()
        self.effacement.setRange(0, 50)
        self.effacement.setSpecialValueText("Désactivé")
        etat = garde.snapshot()
        self.effacement.setValue(etat.get("effacement_après") or 0)
        page.bloc("Effacement après échecs répétés", self.effacement,
                  "Au-delà de ce nombre de saisies erronées, l'application efface "
                  "définitivement vos conversations, vos groupes et votre journal.",
                  "À n'activer qu'en connaissance de cause : une suite d'erreurs "
                  "de frappe suffit à tout détruire, sans confirmation.")

        self.difficulte = QSpinBox()
        self.difficulte.setRange(0, 6)
        self.difficulte.setValue(self.config.get("security.pow_difficulty", 4))
        page.bloc("Effort exigé à l'envoi", self.difficulte,
                  "Chaque message envoyé demande un petit calcul. Cela ne se sent "
                  "pas à l'usage normal, mais rend l'envoi massif impraticable "
                  "pour qui voudrait vous inonder.",
                  "Zéro supprime cette protection. Au-delà de cinq, l'envoi "
                  "devient perceptiblement lent.")
        page.terminer()
        return page

    # ------------------------------------------------------------ affichage

    def _appairer_bluetooth(self) -> None:
        from ...core.network.proximite import ouvrir_reglages_bluetooth
        if not ouvrir_reglages_bluetooth():
            self.bt_resultat.setText("Ouvrez les réglages Bluetooth du système pour appairer l'appareil.")

    def _chercher_bluetooth(self) -> None:
        import asyncio as _asyncio
        if not self.bluetooth.isChecked():
            self.bt_resultat.setText("Cochez d'abord « Activer le Bluetooth » et enregistrez.")
            return
        self.bt_resultat.setText("Recherche en cours…")

        async def _chercher() -> None:
            kernel = self.kernel
            if not any(type(l).__name__ == "LienBluetooth" and l.actif for l in kernel.maillage.liens):
                kernel.config.set("proximite.bluetooth", True)
                await kernel.demarrer_proximite()
            rapport = await kernel.decouvrir_bluetooth(6.0)
            if rapport.get("erreur"):
                texte = rapport["erreur"]
            elif rapport["nkul"]:
                texte = (f"{len(rapport['nkul'])} appareil(s) avec NKUL : "
                         + ", ".join(t["pair"] for t in rapport["nkul"]) + ".")
            else:
                texte = (f"{rapport['appareils']} appareil(s) appairé(s), aucun ne fait tourner NKUL "
                         "(ou il a le Bluetooth désactivé dans ses réglages).")
            try:
                self.bt_resultat.setText(texte)
            except RuntimeError:
                pass                                   # fenêtre fermée entre-temps
        _asyncio.ensure_future(_chercher())

    def _page_appels(self) -> _Page:
        """Qualité du son et de l'image. Tout est activé d'office : c'est le meilleur réglage."""
        page = _Page()

        from .spectre import TesteurMicro, remplir_micros
        self.testeur_micro = TesteurMicro(self.config.get("calls.micro"))
        page.bloc("Micro", self.testeur_micro,
                  "Le micro des appels et des messages vocaux. « Tester » montre ce qu'il "
                  "capte réellement, avant tout traitement : des barres qui bougent quand "
                  "vous parlez. Rien ne bouge ? Choisissez-en un autre.")
        self.haut_parleur = QComboBox()
        remplir_micros(self.haut_parleur, self.config.get("calls.haut_parleur"), "sortie")
        page.bloc("Haut-parleur", self.haut_parleur,
                  "Où vous entendez vos correspondants et vos messages vocaux.")

        self.echo = QCheckBox("Supprimer l'écho")
        self.echo.setChecked(self.config.get("calls.annulation_echo", True))
        page.bloc("Annulation d'écho", self.echo,
                  "Empêche votre correspondant de s'entendre dans votre haut-parleur. "
                  "Indispensable sans casque ; inutile, mais sans inconvénient, avec un casque.")

        self.bruit = QCheckBox("Atténuer les bruits de fond")
        self.bruit.setChecked(self.config.get("calls.reduction_bruit", False))
        page.bloc("Réduction de bruit", self.bruit,
                  "Pour un lieu très bruyant (ventilateur, climatiseur, circulation) : le bruit continu "
                  "est atténué, mais la voix peut sonner métallique. Désactivée, votre voix est "
                  "seulement amplifiée — le son le plus naturel.")

        self.gain_auto = QCheckBox("Régler le volume de ma voix automatiquement")
        self.gain_auto.setChecked(self.config.get("calls.gain_automatique", True))
        page.bloc("Gain automatique", self.gain_auto,
                  "Votre voix est amplifiée jusqu'à un niveau confortable, puis le volume reste "
                  "stable : vos nuances sont gardées.")

        self.resolution = QComboBox()
        for valeur, texte in (("1080p", "1080p — Full HD"), ("720p", "720p — HD"),
                              ("480p", "480p"), ("360p", "360p — économe")):
            self.resolution.addItem(texte, valeur)
        index = self.resolution.findData(self.config.get("calls.resolution_max", "1080p"))
        self.resolution.setCurrentIndex(max(0, index))
        page.bloc("Résolution maximale", self.resolution,
                  "La résolution s'adapte d'elle-même au réseau et à la puissance de "
                  "l'ordinateur, sans jamais dépasser ce plafond. Un plafond bas "
                  "économise les données mobiles.")

        self.codec_video = QComboBox()
        for valeur, texte in (("auto", "Automatique (VP9 de préférence)"),
                              ("vp9", "VP9"), ("h264", "H.264 — le plus léger"),
                              ("h265", "H.265")):
            self.codec_video.addItem(texte, valeur)
        index = self.codec_video.findData(self.config.get("calls.codec_video", "auto"))
        self.codec_video.setCurrentIndex(max(0, index))
        page.bloc("Codec vidéo", self.codec_video,
                  "Employé si votre correspondant le connaît aussi. H.264 ménage un "
                  "ordinateur ancien.")

        self.ameliorer = QCheckBox("Éclaircir l'image sombre et l'affiner")
        self.ameliorer.setChecked(self.config.get("calls.ameliorer_image", True))
        page.bloc("Lumière et netteté", self.ameliorer,
                  "Dans une pièce sombre ou à contre-jour, votre visage est éclairci ; "
                  "aux petites résolutions, l'image est légèrement affinée.")
        page.terminer()
        return page

    def _page_notifications(self) -> _Page:
        """Sonneries, sons, volume, Ne pas déranger, accusés de lecture."""
        page = _Page()
        self.sons_choix: dict[str, tuple] = {}
        for nom, titre, aide in (
                ("appel", "Sonnerie d'appel audio", "Balafon, trois notes montantes, en boucle."),
                ("video", "Sonnerie d'appel vidéo", "Balafon plus aigu : on distingue un appel vidéo sans regarder."),
                ("message", "Son de message", "Deux notes brèves."),
                ("manque", "Son d'appel manqué", "Trois notes descendantes.")):
            ligne = QWidget()
            disposition = QHBoxLayout(ligne)
            disposition.setContentsMargins(0, 0, 0, 0)
            choix = QComboBox()
            choix.addItem("Balafon (par défaut)", "")
            choix.addItem("Fichier personnel…", "fichier")
            choix.addItem("Aucun son", "aucun")
            fichier = QLineEdit()
            fichier.setPlaceholderText("Chemin d'un fichier wav, mp3, ogg…")
            actuel = self.config.get(f"notifications.son_{nom}") or ""
            if actuel == "aucun":
                choix.setCurrentIndex(2)
            elif actuel:
                choix.setCurrentIndex(1)
                fichier.setText(actuel)
            fichier.setVisible(choix.currentData() == "fichier")
            choix.currentIndexChanged.connect(
                lambda _i, c=choix, f=fichier: f.setVisible(c.currentData() == "fichier"))
            parcourir = QPushButton("…")
            parcourir.setFixedWidth(32)
            parcourir.setAccessibleName("Parcourir…")
            parcourir.setToolTip("Parcourir…")
            parcourir.setVisible(fichier.isVisible())
            choix.currentIndexChanged.connect(
                lambda _i, c=choix, b=parcourir: b.setVisible(c.currentData() == "fichier"))
            parcourir.clicked.connect(lambda _c=False, f=fichier: self._choisir_son(f))
            essayer = QPushButton("▶")
            essayer.setFixedWidth(32)
            essayer.setToolTip("Écouter")
            essayer.setAccessibleName("Écouter")
            essayer.clicked.connect(lambda _c=False, n=nom: self._essayer_son(n))
            disposition.addWidget(choix)
            disposition.addWidget(fichier, 1)
            disposition.addWidget(parcourir)
            disposition.addWidget(essayer)
            self.sons_choix[nom] = (choix, fichier)
            page.bloc(titre, ligne, aide)

        self.volume = QSlider(Qt.Horizontal)
        self.volume.setRange(0, 100)
        self.volume.setValue(int(float(self.config.get("notifications.volume", 0.8)) * 100))
        page.bloc("Volume des sons", self.volume,
                  "Volume des sonneries et des sons de NKUL, indépendant de celui des appels.")

        self.ne_pas_deranger = QCheckBox("Ne pas déranger")
        self.ne_pas_deranger.setChecked(bool(self.config.get("notifications.silencieux", False)))
        page.bloc("Silence", self.ne_pas_deranger,
                  "Ni son ni fenêtre surgissante ; les appels s'affichent sans sonner. "
                  "Les alertes de sécurité passent toujours.")

        self.accuses = QCheckBox("Envoyer les accusés de lecture")
        self.accuses.setChecked(bool(self.config.get("messages.accuses_lecture", True)))
        page.bloc("Accusés de lecture", self.accuses,
                  "Vos correspondants voient ✓✓ quand vous avez lu leurs messages. "
                  "Désactivé, ils ne voient que la remise (✓).")

        self.sonnerie_s = QSpinBox()
        self.sonnerie_s.setRange(10, 120)
        self.sonnerie_s.setSuffix(" s")
        self.sonnerie_s.setValue(int(self.config.get("calls.sonnerie_s", 30)))
        page.bloc("Durée de sonnerie", self.sonnerie_s,
                  "Un appel sans réponse cesse de sonner après ce délai et devient un appel manqué.")
        page.terminer()
        return page

    def _decrire_theme(self, *_args) -> None:
        from . import theme
        cle = self.theme_choix.currentData()
        if cle == "auto":
            effectif = theme.theme_effectif("auto")
            texte = (f"Votre système est actuellement en mode "
                     f"{'sombre' if effectif == 'sombre' else 'clair'}.")
        else:
            texte = theme.PALETTES[cle]["description"]
        self.theme_description.setText(texte)

    def reject(self) -> None:
        """Fermer sans enregistrer : l'aperçu du thème est annulé."""
        from . import theme
        theme.appliquer_theme(self.config.get("ui.theme", theme.THEME_PAR_DEFAUT))
        super().reject()

    def _choisir_son(self, champ) -> None:
        from PyQt5.QtWidgets import QFileDialog
        chemin, _ = QFileDialog.getOpenFileName(self, "Choisir un son", "",
                                                "Sons (*.wav *.mp3 *.ogg *.opus *.flac *.m4a)")
        if chemin:
            champ.setText(chemin)

    def _valeur_son(self, nom: str):
        choix, fichier = self.sons_choix[nom]
        if choix.currentData() == "aucun":
            return "aucun"
        if choix.currentData() == "fichier" and fichier.text().strip():
            return fichier.text().strip()
        return None

    def _essayer_son(self, nom: str) -> None:
        from .sons import Sons

        class _Apercu:
            def __init__(self, valeurs):
                self.valeurs = valeurs

            def get(self, cle, defaut=None):
                return self.valeurs.get(cle, defaut)

        Sons(_Apercu({f"notifications.son_{nom}": self._valeur_son(nom),
                      "notifications.volume": self.volume.value() / 100})).jouer(nom)

    def _page_donnees(self) -> _Page:
        """Corbeille, nettoyage, sauvegardes automatiques."""
        page = _Page()
        self.corbeille_jours = QSpinBox()
        self.corbeille_jours.setRange(1, 90)
        self.corbeille_jours.setSuffix(" jour(s)")
        self.corbeille_jours.setValue(int(self.config.get("donnees.corbeille_jours", 5)))
        page.bloc("Durée de la corbeille", self.corbeille_jours,
                  "Un correspondant supprimé reste restaurable pendant ce délai, puis "
                  "tout ce qui le concerne est effacé définitivement.")

        self.nettoyage = QCheckBox("Nettoyer automatiquement les données orphelines")
        self.nettoyage.setChecked(self.config.get("donnees.nettoyage_auto", True))
        page.bloc("Nettoyage", self.nettoyage,
                  "Toutes les six heures : messages, fichiers et appels dont le "
                  "correspondant n'existe plus sont effacés.")

        self.sauvegarde_auto = QSpinBox()
        self.sauvegarde_auto.setRange(0, 30)
        self.sauvegarde_auto.setSpecialValueText("désactivée")
        self.sauvegarde_auto.setPrefix("tous les ")
        self.sauvegarde_auto.setSuffix(" jour(s)")
        self.sauvegarde_auto.setValue(int(self.config.get("donnees.sauvegarde_auto_jours", 0) or 0))
        page.bloc("Sauvegarde automatique", self.sauvegarde_auto,
                  "Chiffrée par votre phrase secrète ; les trois plus récentes sont gardées. "
                  f"Dossier : {self.kernel.dossier_sauvegardes()}")

        self.sauvegarde_dossier = QLineEdit(str(self.config.get("donnees.sauvegarde_dossier") or ""))
        self.sauvegarde_dossier.setPlaceholderText(str(self.kernel.data_dir / "sauvegardes"))
        page.bloc("Dossier des sauvegardes", self.sauvegarde_dossier,
                  "Un dossier sur une clé USB ou un disque externe protège aussi contre "
                  "la perte de l'ordinateur.")
        page.terminer()
        return page

    def _page_affichage(self) -> _Page:
        from . import theme
        from .orthographe import LANGUES
        from .traductions import LANGUES_INTERFACE
        page = _Page()

        self.theme_choix = QComboBox()
        self.theme_choix.addItem("Automatique — suit le système", "auto")
        for cle, palette in theme.PALETTES.items():
            self.theme_choix.addItem(_pastille(palette["couleurs"]), palette["nom"], cle)
        index = self.theme_choix.findData(self.config.get("ui.theme", theme.THEME_PAR_DEFAUT))
        self.theme_choix.setCurrentIndex(max(0, index))
        self.theme_description = QLabel()
        self.theme_description.setWordWrap(True)
        self.theme_description.setStyleSheet(f"color: {C['slate']};")
        self.theme_choix.currentIndexChanged.connect(self._decrire_theme)
        page.bloc("Thème de couleurs", self.theme_choix,
                  "Couleurs inspirées des étoffes d'Afrique centrale et de l'Ouest, toutes "
                  "vérifiées pour la lisibilité. L'aperçu est immédiat.")
        page._layout.insertWidget(page._layout.count() - 1, self.theme_description)
        self._decrire_theme()
        self.theme_choix.currentIndexChanged.connect(
            lambda _i: theme.appliquer_theme(self.theme_choix.currentData()))

        self.echelle = QComboBox()
        for valeur in (0.9, 1.0, 1.15, 1.3, 1.5, 1.6):
            self.echelle.addItem(f"{valeur * 100:.0f} %", valeur)
        actuelle = float(self.config.get("ui.echelle_texte", 1.0) or 1.0)
        self.echelle.setCurrentIndex(min(range(self.echelle.count()),
                                         key=lambda i: abs(self.echelle.itemData(i) - actuelle)))
        page.bloc("Taille du texte", self.echelle,
                  "Agrandit tous les textes de NKUL, sans redémarrer.")

        from .langue import charger_catalogues
        charger_catalogues(self.kernel.data_dir / "langues")
        self.langue_choix = QComboBox()
        for code, nom in LANGUES_INTERFACE.items():
            self.langue_choix.addItem(nom, code)
        self.langue_choix.setCurrentIndex(max(0, self.langue_choix.findData(
            self.config.get("ui.langue", "fr"))))
        page.bloc("Langue de l'interface", self.langue_choix,
                  "Menus, boutons, réglages et aide. Les réponses de la console restent en français. "
                  "Pour une langue camerounaise (ewondo, duala, bassa, fulfulde, pidgin…) : "
                  "« /langue modele » dans la console produit le fichier à traduire.")

        self.animations = QCheckBox("Fondus et transitions")
        self.animations.setChecked(bool(self.config.get("ui.animations", True)))
        page.bloc("Animations", self.animations,
                  "Désactivez-les si le mouvement vous gêne, ou sur un ordinateur lent.")

        self.orthographe = QCheckBox("Souligner les fautes pendant la frappe")
        self.orthographe.setChecked(bool(self.config.get("ui.orthographe", True)))
        page.bloc("Correcteur d'orthographe", self.orthographe,
                  "Hors ligne : rien de ce que vous tapez ne quitte votre machine. "
                  "Clic droit sur un mot souligné : suggestions.")
        self.langues_ortho: dict[str, QCheckBox] = {}
        # Grille de quatre colonnes : en une seule ligne, les sept langues
        # dépassaient la largeur de la fenêtre — Deutsch, Italiano, Nederlands
        # sortaient de la vue, et toute la page défilait de côté (17.8).
        from PyQt5.QtWidgets import QGridLayout
        ligne = QWidget()
        disposition = QGridLayout(ligne)
        disposition.setContentsMargins(0, 0, 0, 0)
        disposition.setHorizontalSpacing(18)
        choisies = set(self.config.get("ui.langues_orthographe", ["fr", "en"]) or ["fr", "en"])
        for rang, (code, nom) in enumerate(LANGUES.items()):
            case = QCheckBox(nom)
            case.setChecked(code in choisies)
            disposition.addWidget(case, rang // 4, rang % 4)
            self.langues_ortho[code] = case
        page.bloc("Langues du correcteur", ligne,
                  "Un mot est accepté s'il figure dans l'une des langues cochées.")

        self.horodatage = QCheckBox("Afficher l'heure des messages")
        self.horodatage.setChecked(self.config.get("ui.timestamps", True))
        page.bloc("Horodatage", self.horodatage,
                  "Affiche l'heure de chaque message dans la conversation.")

        self.historique = QSpinBox()
        self.historique.setRange(50, 5000)
        self.historique.setSingleStep(50)
        self.historique.setSuffix(" lignes")
        self.historique.setValue(self.config.get("ui.history_size", 500))
        page.bloc("Mémoire de la console", self.historique,
                  "Nombre de lignes conservées dans l'onglet Console avant "
                  "que les plus anciennes ne soient oubliées.")
        page.terminer()
        return page

    # ------------------------------------------------------------ validation

    def _appliquer(self) -> None:
        """Applique les réglages, à chaud lorsque c'est possible."""
        config = self.config
        kernel = self.kernel
        messages: list[str] = []

        config.set("node.alias", self.nom.text().strip() or None)
        config.set("network.transport_port", self.port_transport.value())
        config.set("network.enable_dht", self.dht.isChecked())
        config.set("ipfs.enabled", self.ipfs.isChecked())
        config.set("tor.enabled", self.tor.isChecked())
        if not self.tor.isChecked() and kernel.tor is not None and kernel.tor.active:
            import asyncio
            asyncio.ensure_future(kernel.tor.deactivate())
            messages.append("Tor désactivé : le transport direct est rétabli.")

        visibilite = self.visibilite.currentData()
        config.set("network.lan_visibility", visibilite)
        if kernel.discovery is not None:
            import asyncio
            asyncio.ensure_future(kernel.discovery.set_visibility(visibilite))

        kernel.anonymity_enabled = self.oignon.isChecked()
        kernel.hops = self.sauts.value()
        kernel.relay_policy = self.relais.currentData()
        kernel.mixer.config.cover_enabled = self.couverture.isChecked()
        config.set("anonymity.enabled", kernel.anonymity_enabled)
        config.set("anonymity.hops", kernel.hops)
        config.set("anonymity.relay_policy", kernel.relay_policy)
        config.set("anonymity.cover_traffic", self.couverture.isChecked())

        config.set("security.autolock_s", self.verrou.value())
        kernel.access.set_autolock(self.verrou.value())
        kernel.access.set_wipe_after(self.effacement.value())
        kernel.security.pow.difficulty = self.difficulte.value()
        config.set("security.pow_difficulty", self.difficulte.value())

        if self.facteur.isChecked() and not kernel.access.has_totp:
            secret = kernel.access.enable_totp()
            messages.append("Second facteur activé — le secret est affiché "
                            "ci-dessous, saisissez-le dans votre application "
                            f"d'authentification :\n{secret}")
        elif not self.facteur.isChecked() and kernel.access.has_totp:
            kernel.access.disable_totp()

        maison_avant = bool(config.get("relais.maison", False))
        config.set("relais.maison", self.maison.isChecked())
        config.set("relais.nom_public", self.nom_public.text().strip()[:80])
        if self.maison.isChecked() != maison_avant and hasattr(kernel, "relais_maison"):
            import asyncio
            asyncio.ensure_future(kernel.relais_maison(actif=self.maison.isChecked()))
        if self.maison.isChecked():
            self.adresse_cachee.setChecked(False)          # un relais se joint en direct
        config.set("relais.adresse_cachee", self.adresse_cachee.isChecked())
        config.set("relais.serveurs", [l.strip() for l in self.serveurs_relais.toPlainText().splitlines()
                                       if "@" in l and len(l.split("@", 1)[0].strip()) == 64])
        config.set("relais.proches", self.relais_proches.isChecked())
        config.set("relais.servir", self.servir_relais.currentData())
        config.set("proximite.bluetooth", self.bluetooth.isChecked())
        config.set("proximite.decouverte_auto", self.bt_auto.isChecked())
        config.set("proximite.relayer", self.maillage_relayer.isChecked())
        lora_avant = (bool(config.get("lora.actif", False)), str(config.get("lora.port", "") or ""))
        texte_port = self.lora_port.currentText().strip()
        rang = self.lora_port.findText(texte_port)
        port = str((self.lora_port.itemData(rang) if rang >= 0 else texte_port) or "").strip()
        if port.lower().startswith("automatique") or not all(c.isalnum() or c in "/._-" for c in port):
            port = ""
        config.set("lora.actif", self.lora.isChecked())
        config.set("lora.port", port)
        config.set("lora.annonce", self.lora_annonce.isChecked())
        config.set("lora.passerelle", self.lora_passerelle.isChecked())
        lora_change = lora_avant != (self.lora.isChecked(), port)
        config.set("securite.liste_blanche", self.liste_blanche.currentData())
        if hasattr(kernel, "activer_relais"):
            import asyncio
            asyncio.ensure_future(kernel.activer_relais())

            async def _proximite():
                if lora_change and hasattr(kernel, "arreter_lora"):
                    await kernel.arreter_lora()            # rouvre sur le nouveau port
                await kernel.demarrer_proximite()
            asyncio.ensure_future(_proximite())
            if not self.bluetooth.isChecked():
                for lien in list(kernel.maillage.liens):
                    if type(lien).__name__ == "LienBluetooth" and lien.actif:
                        asyncio.ensure_future(lien.stop())

        config.set("calls.micro", self.testeur_micro.choix or None)
        config.set("calls.haut_parleur", self.haut_parleur.currentData() or None)
        try:
            from ...core.media.peripheriques import appliquer as _peripheriques
            _peripheriques(config)
        except Exception:
            pass
        config.set("calls.annulation_echo", self.echo.isChecked())
        config.set("calls.reduction_bruit", self.bruit.isChecked())
        config.set("calls.gain_automatique", self.gain_auto.isChecked())
        config.set("calls.resolution_max", self.resolution.currentData())
        config.set("calls.codec_video", self.codec_video.currentData())
        config.set("calls.ameliorer_image", self.ameliorer.isChecked())

        for nom in self.sons_choix:
            config.set(f"notifications.son_{nom}", self._valeur_son(nom))
        config.set("notifications.volume", self.volume.value() / 100)
        config.set("notifications.silencieux", self.ne_pas_deranger.isChecked())
        config.set("messages.accuses_lecture", self.accuses.isChecked())
        config.set("calls.sonnerie_s", self.sonnerie_s.value())

        config.set("donnees.corbeille_jours", self.corbeille_jours.value())
        config.set("donnees.nettoyage_auto", self.nettoyage.isChecked())
        config.set("donnees.sauvegarde_auto_jours", self.sauvegarde_auto.value())
        config.set("donnees.sauvegarde_dossier", self.sauvegarde_dossier.text().strip() or None)

        from . import langue, theme
        config.set("ui.theme", self.theme_choix.currentData())
        theme.appliquer_theme(self.theme_choix.currentData())
        config.set("ui.echelle_texte", self.echelle.currentData())
        theme.appliquer_echelle(self.echelle.currentData())
        config.set("ui.langue", self.langue_choix.currentData())
        if langue.LANGUE != self.langue_choix.currentData():
            langue.definir_langue(self.langue_choix.currentData())
        config.set("ui.animations", self.animations.isChecked())
        from . import widgets as _widgets
        _widgets.ANIMATIONS[0] = self.animations.isChecked()
        config.set("ui.orthographe", self.orthographe.isChecked())
        config.set("ui.langues_orthographe",
                   [code for code, case in self.langues_ortho.items() if case.isChecked()] or ["fr"])

        config.set("ui.timestamps", self.horodatage.isChecked())
        config.set("ui.history_size", self.historique.value())
        config.save()

        self.applied_messages = messages
        self.etat.setText("Réglages enregistrés.")
        if messages:
            from PyQt5.QtWidgets import QMessageBox
            QMessageBox.information(self, "Second facteur", messages[0])
        self.accept()


def _pastille(couleurs: dict):
    """Petite icône : fond, surface, action — l'aperçu d'un thème dans la liste."""
    from PyQt5.QtGui import QColor, QIcon, QPainter, QPixmap
    image = QPixmap(36, 18)
    image.fill(QColor(couleurs["panel"]))
    peintre = QPainter(image)
    peintre.fillRect(12, 0, 12, 18, QColor(couleurs["surface"]))
    peintre.fillRect(24, 0, 12, 18, QColor(couleurs["petrol"]))
    peintre.setPen(QColor(couleurs["line"]))
    peintre.drawRect(0, 0, 35, 17)
    peintre.end()
    return QIcon(image)


class AboutDialog(QDialog):
    """Présentation de l'application et du sens de son nom."""

    def __init__(self, version: str, protocole: int, parent=None) -> None:
        super().__init__(parent)
        self.setWindowTitle("À propos de NKUL")
        self.setMinimumWidth(560)

        layout = QVBoxLayout(self)
        layout.setContentsMargins(30, 26, 30, 24)
        layout.setSpacing(14)

        entete = QHBoxLayout()
        entete.setSpacing(18)
        logo = QLabel()
        logo.setPixmap(logo_pixmap(88))
        entete.addWidget(logo, 0, Qt.AlignTop)
        colonne = QVBoxLayout()
        colonne.setSpacing(2)
        titre = QLabel("NKUL")
        titre.setFont(ui_font(26, QFont.Bold))
        titre.setStyleSheet(f"color: {C['accentText']};")
        colonne.addWidget(titre)
        sous = QLabel("Le tambour qui parle")
        sous.setFont(ui_font(12))
        sous.setStyleSheet(f"color: {C['slate']};")
        colonne.addWidget(sous)
        colonne.addSpacing(6)
        detail = QLabel(f"Version {version} · protocole {protocole}")
        detail.setFont(mono_font(9))
        detail.setStyleSheet(f"color: {C['mute']};")
        colonne.addWidget(detail)
        entete.addLayout(colonne)
        entete.addStretch(1)
        layout.addLayout(entete)

        texte = QLabel(
            "Le nkul est le tambour à fente des Beti et des Ekang, au Cameroun. "
            "Taillé dans un tronc évidé, il produit deux tons dont la résonance "
            "porte d'un village à l'autre. Il servait de moyen de télécommunication "
            "bien avant le téléphone.\n\n"
            "Un trait de son usage a donné son nom à ce logiciel : les messages "
            "n'étaient émis, décodés et relayés que par les initiés. Relais "
            "successifs, déchiffrement réservé aux détenteurs d'une clé — c'est la "
            "description de ce que fait cette application.")
        texte.setWordWrap(True)
        texte.setFont(ui_font(10))
        layout.addWidget(texte)

        cadre = QFrame()
        cadre.setStyleSheet(f"background: {C['surface']}; border: 1px solid "
                            f"{C['line']}; border-radius: 4px;")
        interne = QVBoxLayout(cadre)
        interne.setContentsMargins(16, 12, 16, 12)
        interne.setSpacing(3)
        for ligne in (
                "Messagerie pair-à-pair — aucun serveur, aucune inscription",
                "Chiffrement de bout en bout X25519 et signature Ed25519",
                "Acheminement indirect optionnel, et réseau Tor",
                "Licence MIT — anciennement PyP2PChat, puis FreeTrade"):
            item = QLabel("· " + ligne)
            item.setFont(ui_font(9))
            item.setStyleSheet(f"color: {C['slate']}; background: transparent;"
                               " border: none;")
            interne.addWidget(item)
        layout.addWidget(cadre)

        avertissement = QLabel(
            "Ce logiciel n'a pas fait l'objet d'un audit de sécurité indépendant. "
            "N'engagez pas votre sécurité physique sur lui.")
        avertissement.setWordWrap(True)
        avertissement.setFont(ui_font(9))
        avertissement.setStyleSheet(f"color: {C['danger']};")
        layout.addWidget(avertissement)

        boutons = QHBoxLayout()
        boutons.addStretch(1)
        fermer = QPushButton("Fermer")
        style_button(fermer, "primary")
        fermer.clicked.connect(self.accept)
        boutons.addWidget(fermer)
        layout.addLayout(boutons)


class HelpDialog(QDialog):
    """Aide d'usage, écrite pour quelqu'un qui n'est pas informaticien."""

    def __init__(self, parent=None) -> None:
        super().__init__(parent)
        self.setWindowTitle("Aide de NKUL")
        self.setMinimumSize(720, 640)

        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(0)

        onglets = QTabWidget()
        from . import langue
        pages = ((("Premiers pas", _AIDE_DEBUT),
                  ("Vérifier un correspondant", _AIDE_VERIFICATION),
                  ("Groupes", _AIDE_GROUPES),
                  ("Fichiers", _AIDE_FICHIERS),
                  ("Apparence", _AIDE_APPARENCE),
                  ("Confidentialité", _AIDE_CONFIDENTIALITE),
                  ("Commandes", _AIDE_COMMANDES)))
        if langue.LANGUE == "en":
            from .aide_en import PAGES
            pages = tuple((nom, _STYLE + html) for nom, html in PAGES)
        for nom, contenu in pages:
            vue = QTextBrowser()
            vue.setOpenExternalLinks(False)
            vue.setStyleSheet(
                f"QTextBrowser {{ background: {C['field']}; border: none;"
                f" padding: 18px; color: {C['ink']}; }}")
            vue.setHtml(teinter(contenu))
            onglets.addTab(vue, nom)
        layout.addWidget(onglets, 1)

        pied = QWidget()
        pied.setObjectName("PiedDialogue")
        pied.setStyleSheet(f"#PiedDialogue {{ background: {C['surfaceAlt']};"
                           f" border-top: 1px solid {C['line']}; }}")
        boutons = QHBoxLayout(pied)
        boutons.setContentsMargins(22, 12, 22, 12)
        boutons.addStretch(1)
        fermer = QPushButton("Fermer")
        style_button(fermer, "primary")
        fermer.clicked.connect(self.accept)
        boutons.addWidget(fermer)
        layout.addWidget(pied)


_STYLE = """
<style>
  body { font-size: 11pt; line-height: 1.55; }
  h2 { color: #14535F; font-size: 13pt; margin-top: 18px; margin-bottom: 6px; }
  p  { margin: 6px 0 10px 0; }
  li { margin-bottom: 6px; }
  code { background: #EDF1EE; padding: 1px 5px; font-family: monospace; }
  .avert { color: #96222A; }
</style>
"""

_AIDE_DEBUT = _STYLE + """
<h2>Ce qu'est NKUL</h2>
<p>Une messagerie où vos messages vont directement de votre machine à celle de
votre correspondant. Il n'y a aucun serveur au milieu, aucune inscription, aucun
numéro de téléphone. Votre identité est une clé fabriquée sur votre machine, qui
n'en sort jamais.</p>

<h2>Vos trois premières minutes</h2>
<ol>
<li><b>Donnez-vous un nom.</b> Menu <i>Configuration → Réglages → Identité</i>.
Sans cela, vos correspondants ne verront qu'une suite de caractères.</li>
<li><b>Envoyez votre carte.</b> Bouton <i>Ma carte</i> en haut à droite : cela
produit une image que vous transmettez par courriel ou messagerie.</li>
<li><b>Chargez la carte reçue.</b> Bouton <i>Carte</i> dans la colonne de gauche.
Votre correspondant apparaît alors dans la liste.</li>
<li><b>Vérifiez son identité.</b> Voir l'onglet suivant : c'est l'étape la plus
importante, et la seule que le logiciel ne peut pas faire à votre place.</li>
</ol>

<h2>Si vous êtes sur le même réseau</h2>
<p>Au bureau, à la maison, sur le même Wi-Fi : le bouton <i>Chercher</i> trouve
vos correspondants tout seul, sans échange de carte.</p>

<h2>Ce que veulent dire les couleurs</h2>
<ul>
<li><b style="color:#0F6B4F">Vert — approuvé</b> : vous avez vérifié son identité
de vive voix. Vous pouvez lui parler en confiance.</li>
<li><b style="color:#855D00">Ambre — authentifié</b> : la machine en face possède
bien la clé annoncée, mais rien ne prouve encore <i>à qui</i> elle appartient.</li>
<li><b style="color:#96222A">Rouge — bloqué</b> : ses messages sont rejetés.</li>
</ul>
"""

_AIDE_VERIFICATION = _STYLE + """
<h2>Pourquoi cette étape</h2>
<p>Le chiffrement garantit que personne d'autre ne lit vos messages. Il ne
garantit pas <i>à qui</i> vous parlez. Si quelqu'un s'est interposé au tout
premier contact — en remplaçant la carte que vous avez reçue par la sienne —
tout fonctionne parfaitement, mais avec lui.</p>

<h2>Le code court</h2>
<p>Ouvrez la conversation, cliquez sur <b>Vérifier l'empreinte</b>. Un code de
six mots s'affiche, par exemple <code>fusain · ceinture · epave</code><br><code>avalanche · mirage · hibou</code>.</p>
<p><b>Appelez votre correspondant</b> et lisez-lui ces six mots.</p>
<ul>
<li>Il voit les mêmes : personne ne s'est interposé. Cochez la case et approuvez.</li>
<li>Il en voit d'autres : <span class="avert">interrompez l'échange</span>.
Quelqu'un est au milieu.</li>
</ul>

<h2>Pourquoi cela fonctionne</h2>
<p>Ce code est calculé à partir de vos deux clés à la fois. Un intercepteur
possède une clé différente de chaque côté : il lui est impossible de vous faire
afficher le même code à tous les deux.</p>

<h2>Par quel canal</h2>
<p>Un appel où vous reconnaissez la voix, ou une rencontre. <span class="avert">
Jamais par écrit sur le canal que vous soupçonnez</span> : celui qui remplacerait
la carte remplacerait aussi le code.</p>

<h2>Et la carte, alors ?</h2>
<p>Elle vous évite de recopier soixante-quatre caractères. Elle prouve qu'elle
n'a pas été abîmée en route. Elle ne prouve pas qui vous écrit.</p>
"""

_AIDE_GROUPES = _STYLE + """
<h2>Un groupe sans administrateur</h2>
<p>Dans NKUL, un groupe n'appartient à personne. Ce qui décide de l'appartenance
est un secret partagé — le <b>totem</b> — que vous transmettez de vive voix. Le
groupe survit à la disparition de celui qui l'a créé.</p>

<h2>Créer un groupe</h2>
<ol>
<li>Onglet <i>Groupes</i>, bouton <b>Créer un groupe</b>.</li>
<li>Choisissez un nom et un totem d'au moins huit caractères.</li>
<li><b>Dites le totem de vive voix</b> aux personnes que vous voulez inviter.
<span class="avert">Ne l'envoyez jamais par NKUL</span> : il perdrait tout son
intérêt.</li>
<li>Invitez-les : onglet Console, <code>/group invite &lt;nom&gt; &lt;correspondant&gt;</code></li>
</ol>

<h2>Rejoindre un groupe</h2>
<p>Bouton <b>Rejoindre</b>, puis saisissez le nom et le totem qu'on vous a
communiqué. Un totem erroné est refusé sans autre explication.</p>

<h2>À savoir</h2>
<p>Rejoindre un groupe vous fait connaître de tous ses membres, et vous les fait
tous connaître. Il n'existe pas de groupe où l'on serait anonyme.</p>
"""

_AIDE_FICHIERS = _STYLE + """
<h2>Envoyer</h2>
<p>Bouton <b>Joindre</b> sous la zone de saisie, ou faites simplement glisser le
fichier sur la fenêtre.</p>
<p>Le fichier n'est pas envoyé tout de suite : votre correspondant reçoit d'abord
une description — nom, taille, type, et un aperçu s'il s'agit d'une image — et
décide s'il l'accepte.</p>

<h2>Recevoir</h2>
<p>Une petite fiche apparaît dans la conversation avec deux boutons.
L'acceptation est automatique lorsque les trois conditions suivantes sont
réunies : l'expéditeur est approuvé, le fichier fait moins de 4 Mo, et ce n'est
pas un programme exécutable.</p>

<h2 class="avert">Fichiers exécutables</h2>
<p>NKUL reconnaît un programme à son contenu, pas à son extension : un exécutable
renommé en <code>photo.jpg</code> est démasqué et signalé en rouge. N'ouvrez un
programme que si vous avez vérifié l'identité de son expéditeur.</p>

<h2>Voir sur place</h2>
<p>Images, PDF, sons, vidéos et textes s'ouvrent dans NKUL même (bouton
<b>Voir</b>, <b>Lire</b> ou <b>Écouter</b>) : aucune autre application n'est
sollicitée. Zoom avec <code>+</code> et <code>−</code>, <code>0</code> pour
ajuster, <code>R</code> pour tourner une photo, Page préc./suiv. pour un PDF.
Le type est redéduit du contenu à l'ouverture ; un PDF est affiché comme une
image, sans script ni lien actif.</p>

<h2>Messages vocaux et vidéo</h2>
<p>Boutons 🎤 et 🎥 à côté de la zone de saisie. Ils se lisent dans la bulle
même. D'un correspondant authentifié, ils sont acceptés d'office.</p>

<h2>Où sont les fichiers reçus</h2>
<p>Dans le sous-dossier <code>files</code> de votre dossier de données. Le bouton
<b>Ouvrir le dossier</b> vous y conduit.</p>
"""

_AIDE_APPARENCE = _STYLE + """
<h2>Thèmes</h2>
<p><i>Configuration → Réglages → Affichage</i>, ou menu <i>Affichage → Thème</i>.
Par défaut, NKUL suit le système : clair le jour, sombre si votre ordinateur
l'est. Sept palettes : Clair, Sombre, <b>Kente</b> (or et noir), <b>Toghu</b>
(velours noir et broderies des Grassfields), <b>Ndop</b> (indigo de l'Ouest),
<b>Bogolan</b> (terre et ocre) et <b>Contraste élevé</b>. Toutes respectent les
contrastes de lecture recommandés (WCAG AA, AAA pour le texte principal).</p>

<h2>Lisibilité</h2>
<ul>
<li><b>Taille du texte</b> : de 90 % à 160 %, appliquée sans redémarrer.</li>
<li><b>Clavier</b> : le bouton ou le champ actif est encadré ; Tab passe au
suivant. Ctrl+F cherche, Ctrl+E ouvre les emojis, Ctrl+K le catalogue.</li>
<li>Les boutons à pictogramme (🎤, 🎥, 😊…) portent un nom lu par les lecteurs
d'écran.</li>
</ul>

<h2>Langue et orthographe</h2>
<p>L'interface existe en français et en anglais. Le correcteur souligne les
fautes pendant la frappe — français et anglais à la fois par défaut — et propose
des corrections d'un clic droit. Il fonctionne sans Internet : rien de ce que
vous tapez ne quitte votre machine. Les noms propres ne sont pas soulignés ;
« Ajouter au dictionnaire » retient vos mots.</p>

<h2>Emojis</h2>
<p>Bouton 😊 ou Ctrl+E. Recherche par mot (« rire », « merci », « Cameroun »),
récents en tête. Un emoji est un simple caractère : il voyage chiffré avec le
texte.</p>
"""

_AIDE_CONFIDENTIALITE = _STYLE + """
<h2>Ce qui est protégé, et ce qui ne l'est pas</h2>
<p>Le contenu de vos messages est illisible pour quiconque, y compris pour les
machines qui les transportent. En revanche, sans réglage particulier, un
observateur du réseau peut voir <i>que</i> vous communiquez, avec qui et quand.</p>

<h2>Sur un réseau partagé</h2>
<p>Par défaut, NKUL se signale aux autres machines du réseau local — pratique au
bureau, indésirable dans un lieu public. <i>Configuration → Réglages →
Confidentialité</i> permet de choisir « Voir les autres sans me signaler ».</p>

<h2>Acheminement indirect</h2>
<p>Vos messages peuvent passer par plusieurs correspondants avant d'arriver.
Aucun ne peut les lire, et le destinataire n'apprend pas votre adresse. Cela
suppose d'avoir plusieurs correspondants vérifiés et joignables.</p>
<p><span class="avert">Attention :</span> cette protection dépend du nombre de
personnes qui utilisent NKUL. Sur un réseau de trente personnes, elle reste
limitée. Pour un besoin réel d'anonymat, utilisez le réseau Tor.</p>

<h2>Adresse cachée</h2>
<p>Activée d'office : messages <i>et</i> appels passent par un relais — votre
serveur (<code>python relais.py</code>) ou un correspondant de confiance qui
accepte ce rôle. Vos correspondants ne voient que l'adresse du relais, jamais
la vôtre ; le relais, lui, ne peut rien lire. La barre du bas affiche
« adresse cachée » en vert. Réglages : <i>Configuration → Réglages → Réseau</i>.</p>

<h2>Sans Internet</h2>
<p>Un correspondant à portée Bluetooth reçoit vos messages directement ; plus
loin, ils passent de voisin en voisin (cinq au plus), sans qu'aucun puisse les
lire. Clic droit sur un correspondant → <i>Joignable par Bluetooth…</i></p>
<p><b>Wi-Fi sans routeur</b> (<i>Outils → Wi-Fi sans routeur…</i>) : un poste ouvre
un réseau « NKUL-… », les autres le rejoignent avec sa clé — messages, fichiers et
appels, à une centaine de mètres. <b>Radio LoRa</b> (<i>Réglages → Réseau → Radio
LoRa</i>) : une radio Meshtastic en USB porte des textes courts à plusieurs
kilomètres ; ni fichiers ni appels.</p>

<h2>Qui peut vous joindre</h2>
<p>La <b>liste blanche</b> (<i>Réglages → Confidentialité</i>) limite les
contacts entrants à vos correspondants, ou aux seuls correspondants vérifiés.
Le <b>journal des accès</b> et les <b>statistiques</b> (menu <i>Outils</i>)
disent qui a tenté de vous joindre, et ce qui a été refusé.</p>

<h2>Verrouiller votre poste</h2>
<p>Bouton <b>Verrouiller</b> en haut à droite, ou verrouillage automatique après
inactivité. Pendant ce temps, le réseau continue de fonctionner et vos messages
arrivent, mais rien n'est affiché.</p>
"""

_AIDE_COMMANDES = _STYLE + """
<h2>L'onglet Console</h2>
<p>Tout ce que fait l'interface graphique, et bien davantage, est accessible par
des commandes. Tapez <code>/help</code> pour la liste complète des
commandes, ou <code>/help /msg</code> pour le détail de l'une d'elles.</p>

<h2>Les plus utiles</h2>
<ul>
<li><code>/status</code> — état de votre nœud</li>
<li><code>/peers</code> — vos correspondants et leur état</li>
<li><code>/discover</code> — chercher des correspondants</li>
<li><code>/msg &lt;nom&gt; &lt;texte&gt;</code> — envoyer un message</li>
<li><code>/sas &lt;nom&gt;</code> — code de vérification d'un correspondant</li>
<li><code>/card export ma-carte.png</code> — produire votre carte</li>
<li><code>/transfers</code> — suivi des fichiers</li>
<li><code>/anon status</code> — état de l'acheminement indirect</li>
<li><code>/security</code> — tableau de bord des protections</li>
<li><code>/lock</code> — verrouiller</li>
</ul>

<h2>Si vous vous trompez</h2>
<p>Une commande mal orthographiée vous propose la plus proche. Aucune commande
destructive ne s'exécute sans un <code>--confirm</code> explicite.</p>
"""


def _qr_pixmap(texte: str, taille: int):
    """Code QR net (plus proche voisin) d'un texte court : la carte relais."""
    import io

    import qrcode
    from PyQt5.QtGui import QPixmap

    code = qrcode.QRCode(error_correction=qrcode.constants.ERROR_CORRECT_M, border=3)
    code.add_data(texte)
    code.make(fit=True)
    code.box_size = max(4, taille // (code.modules_count + 6))
    tampon = io.BytesIO()
    code.make_image(fill_color="#14535E", back_color="#F7F9F6").save(tampon, format="PNG")
    pixmap = QPixmap()
    pixmap.loadFromData(tampon.getvalue(), "PNG")
    return pixmap
