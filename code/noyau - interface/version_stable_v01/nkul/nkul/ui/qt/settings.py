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

from PyQt5.QtCore import Qt
from PyQt5.QtGui import QFont
from PyQt5.QtWidgets import (
    QCheckBox, QComboBox, QDialog, QFormLayout, QFrame, QHBoxLayout, QLabel,
    QLineEdit, QPushButton, QScrollArea, QSpinBox, QTabWidget, QTextBrowser,
    QVBoxLayout, QWidget,
)

from .logo import logo_pixmap
from .theme import C, mono_font, style_button, ui_font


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
        entete.setStyleSheet(f"background: {C['surface']};"
                             f" border-bottom: 1px solid {C['line']};")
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
                          ("Affichage", self._page_affichage())):
            defilement = QScrollArea()
            defilement.setWidgetResizable(True)
            defilement.setWidget(page)
            self.onglets.addTab(defilement, nom)
        layout.addWidget(self.onglets, 1)

        pied = QWidget()
        pied.setStyleSheet(f"background: {C['surfaceAlt']};"
                           f" border-top: 1px solid {C['line']};")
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
        page.terminer()
        return page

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

    def _page_affichage(self) -> _Page:
        page = _Page()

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

        config.set("ui.timestamps", self.horodatage.isChecked())
        config.set("ui.history_size", self.historique.value())
        config.save()

        self.applied_messages = messages
        self.etat.setText("Réglages enregistrés.")
        if messages:
            from PyQt5.QtWidgets import QMessageBox
            QMessageBox.information(self, "Second facteur", messages[0])
        self.accept()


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
        titre.setStyleSheet(f"color: {C['petrol']};")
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
        for nom, contenu in (("Premiers pas", _AIDE_DEBUT),
                             ("Vérifier un correspondant", _AIDE_VERIFICATION),
                             ("Groupes", _AIDE_GROUPES),
                             ("Fichiers", _AIDE_FICHIERS),
                             ("Confidentialité", _AIDE_CONFIDENTIALITE),
                             ("Commandes", _AIDE_COMMANDES)):
            vue = QTextBrowser()
            vue.setOpenExternalLinks(False)
            vue.setStyleSheet(
                f"QTextBrowser {{ background: {C['white']}; border: none;"
                f" padding: 18px; color: {C['ink']}; }}")
            vue.setHtml(contenu)
            onglets.addTab(vue, nom)
        layout.addWidget(onglets, 1)

        pied = QWidget()
        pied.setStyleSheet(f"background: {C['surfaceAlt']};"
                           f" border-top: 1px solid {C['line']};")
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
  h2 { color: #14535E; font-size: 13pt; margin-top: 18px; margin-bottom: 6px; }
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
<li><b style="color:#A8760B">Ambre — authentifié</b> : la machine en face possède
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

<h2>Où sont les fichiers reçus</h2>
<p>Dans le sous-dossier <code>files</code> de votre dossier de données. Le bouton
<b>Ouvrir le dossier</b> vous y conduit.</p>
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

<h2>Verrouiller votre poste</h2>
<p>Bouton <b>Verrouiller</b> en haut à droite, ou verrouillage automatique après
inactivité. Pendant ce temps, le réseau continue de fonctionner et vos messages
arrivent, mais rien n'est affiché.</p>
"""

_AIDE_COMMANDES = _STYLE + """
<h2>L'onglet Console</h2>
<p>Tout ce que fait l'interface graphique, et bien davantage, est accessible par
des commandes. Tapez <code>/help</code> pour la liste complète des soixante-cinq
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
