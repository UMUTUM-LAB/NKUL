"""
nkul/ui/qt/protection.py — Journal des accès et statistiques d'activité (17.7).
"""

from __future__ import annotations

import time

from PyQt5.QtCore import QRectF, Qt
from PyQt5.QtGui import QColor, QFont, QPainter
from PyQt5.QtWidgets import (
    QComboBox, QDialog, QGridLayout, QHBoxLayout, QHeaderView, QLabel, QPushButton,
    QTableWidget, QTableWidgetItem, QVBoxLayout, QWidget,
)

from .theme import C, mono_font, style_button, ui_font

GRAVITES = {"info": ("", "slate"), "avert": ("⚠", "pending"), "alerte": ("‼", "danger")}


class JournalAccesDialog(QDialog):
    """Qui s'est présenté, quand, d'où — trente jours d'historique."""

    def __init__(self, kernel, parent=None) -> None:
        super().__init__(parent)
        self.kernel = kernel
        self.setWindowTitle("Journal des accès")
        self.setMinimumSize(420, 320)
        self.resize(820, 540)
        mise = QVBoxLayout(self)
        intro = QLabel("Authentifications, refus, déverrouillages, relais, trames rejetées. "
                       "Les adresses sont chiffrées dans la base ; trente jours sont gardés.")
        intro.setWordWrap(True)
        intro.setStyleSheet(f"color: {C['slate']};")
        mise.addWidget(intro)
        ligne = QHBoxLayout()
        self.filtre = QComboBox()
        self.filtre.addItem("Tous les événements", None)
        self.filtre.addItem("Avertissements et alertes", "avert+")
        self.filtre.addItem("Alertes seulement", "alerte")
        self.filtre.currentIndexChanged.connect(self.remplir)
        ligne.addWidget(self.filtre)
        ligne.addStretch(1)
        self.resume = QLabel()
        self.resume.setFont(mono_font(8))
        ligne.addWidget(self.resume)
        mise.addLayout(ligne)
        self.table = QTableWidget(0, 4)
        self.table.setHorizontalHeaderLabels(["Quand", "Événement", "Correspondant", "Adresse"])
        self.table.verticalHeader().setVisible(False)
        self.table.setEditTriggers(QTableWidget.NoEditTriggers)
        self.table.setSelectionBehavior(QTableWidget.SelectRows)
        entete = self.table.horizontalHeader()
        entete.setSectionResizeMode(1, QHeaderView.Stretch)
        for colonne in (0, 2, 3):
            entete.setSectionResizeMode(colonne, QHeaderView.ResizeToContents)
        mise.addWidget(self.table, 1)
        bas = QHBoxLayout()
        actualiser = QPushButton("Actualiser")
        actualiser.clicked.connect(self.remplir)
        bas.addWidget(actualiser)
        bas.addStretch(1)
        fermer = QPushButton("Fermer")
        style_button(fermer, "primary")
        fermer.clicked.connect(self.accept)
        bas.addWidget(fermer)
        mise.addLayout(bas)
        self.remplir()

    def remplir(self, *_args) -> None:
        choix = self.filtre.currentData()
        lignes = self.kernel.journal_acces(1000)
        if choix == "avert+":
            lignes = [l for l in lignes if l["gravite"] != "info"]
        elif choix == "alerte":
            lignes = [l for l in lignes if l["gravite"] == "alerte"]
        self.table.setRowCount(len(lignes))
        for rang, l in enumerate(lignes):
            symbole, couleur = GRAVITES.get(l["gravite"], ("", "slate"))
            valeurs = (time.strftime("%d/%m %H:%M:%S", time.localtime(l["ts"])),
                       f"{symbole} {l['evenement']}".strip(), l["nom"], l["adresse"])
            for colonne, valeur in enumerate(valeurs):
                case = QTableWidgetItem(valeur)
                if colonne == 1 and l["gravite"] != "info":
                    case.setForeground(QColor(C[couleur]))
                self.table.setItem(rang, colonne, case)
        alertes = sum(1 for l in lignes if l["gravite"] == "alerte")
        self.resume.setText(f"{len(lignes)} événement(s) · {alertes} alerte(s)")


class Histogramme(QWidget):
    """Barres empilées : messages envoyés et reçus, jour par jour."""

    def __init__(self, donnees: dict, parent=None) -> None:
        super().__init__(parent)
        self.donnees = donnees
        self.setMinimumHeight(170)
        self.setAccessibleName("Messages par jour")

    def paintEvent(self, _evenement) -> None:      # noqa: N802 - API Qt
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        largeur, hauteur = self.width(), self.height()
        marge_bas, marge_haut = 22, 10
        jours = list(self.donnees.items())[-30:]
        if not jours:
            p.setPen(QColor(C["slate"]))
            p.drawText(self.rect(), Qt.AlignCenter, "Aucun message sur la période.")
            return
        maximum = max(j["envoyes"] + j["recus"] for _, j in jours) or 1
        pas = largeur / len(jours)
        utile = hauteur - marge_bas - marge_haut
        p.setFont(ui_font(7))
        for i, (jour, j) in enumerate(jours):
            x = i * pas + pas * 0.15
            l = max(2.0, pas * 0.7)
            h_env = utile * j["envoyes"] / maximum
            h_rec = utile * j["recus"] / maximum
            base = hauteur - marge_bas
            p.fillRect(QRectF(x, base - h_rec, l, h_rec), QColor(C["verified"]))
            p.fillRect(QRectF(x, base - h_rec - h_env, l, h_env), QColor(C["petrol"]))
            if len(jours) <= 10 or i % max(1, len(jours) // 8) == 0:
                p.setPen(QColor(C["mute"]))
                p.drawText(QRectF(x - 10, base + 3, l + 20, 16), Qt.AlignHCenter, jour[8:10] + "/" + jour[5:7])
        p.end()


class StatistiquesDialog(QDialog):
    """Activité : messages, appels, fichiers, sécurité, adresse."""

    def __init__(self, kernel, parent=None) -> None:
        super().__init__(parent)
        self.kernel = kernel
        self.setWindowTitle("Statistiques")
        self.setMinimumSize(420, 380)
        self.resize(760, 560)
        self.mise = QVBoxLayout(self)
        haut = QHBoxLayout()
        titre = QLabel("Activité")
        titre.setFont(ui_font(14, QFont.DemiBold))
        haut.addWidget(titre)
        haut.addStretch(1)
        self.periode = QComboBox()
        for jours, texte in ((7, "7 derniers jours"), (30, "30 derniers jours"), (90, "90 derniers jours")):
            self.periode.addItem(texte, jours)
        self.periode.setCurrentIndex(1)
        self.periode.currentIndexChanged.connect(self.remplir)
        haut.addWidget(self.periode)
        self.mise.addLayout(haut)
        self.grille = QGridLayout()
        self.grille.setSpacing(10)
        self.mise.addLayout(self.grille)
        legende = QLabel(f"<span style='color:{C['petrol']}'>■</span> envoyés   "
                         f"<span style='color:{C['verified']}'>■</span> reçus")
        self.mise.addWidget(legende)
        self.zone_graphe = QVBoxLayout()
        self.mise.addLayout(self.zone_graphe, 1)
        self.detail = QLabel()
        self.detail.setWordWrap(True)
        self.detail.setStyleSheet(f"color: {C['slate']};")
        self.mise.addWidget(self.detail)
        fermer = QPushButton("Fermer")
        style_button(fermer, "primary")
        fermer.clicked.connect(self.accept)
        self.mise.addWidget(fermer, 0, Qt.AlignRight)
        self.remplir()

    def _tuile(self, rang: int, colonne: int, valeur: str, libelle: str) -> None:
        tuile = QWidget()
        tuile.setObjectName("Tuile")
        tuile.setStyleSheet(f"#Tuile {{ background: {C['surface']}; border: 1px solid {C['line']};"
                            f" border-radius: 6px; }}")
        disposition = QVBoxLayout(tuile)
        nombre = QLabel(valeur)
        nombre.setFont(ui_font(18, QFont.DemiBold))
        nombre.setStyleSheet(f"color: {C['accentText']};")
        disposition.addWidget(nombre)
        texte = QLabel(libelle)
        texte.setWordWrap(True)
        texte.setStyleSheet(f"color: {C['slate']};")
        disposition.addWidget(texte)
        self.grille.addWidget(tuile, rang, colonne)

    def remplir(self, *_args) -> None:
        while self.grille.count():
            element = self.grille.takeAt(0)
            if element.widget() is not None:
                element.widget().deleteLater()
        while self.zone_graphe.count():
            element = self.zone_graphe.takeAt(0)
            if element.widget() is not None:
                element.widget().deleteLater()
        s = self.kernel.statistiques(self.periode.currentData())
        a = s["appels"]
        self._tuile(0, 0, str(s["messages"]["envoyes"] + s["messages"]["recus"]),
                    f"messages ({s['messages']['envoyes']} envoyés)")
        self._tuile(0, 1, str(a["nombre"]), f"appels · {a['duree_s'] // 60} min · {a['manques']} manqués")
        self._tuile(0, 2, str(s["fichiers"]["envoyes"] + s["fichiers"]["recus"]),
                    f"fichiers · {s['fichiers']['octets'] / 1e6:.1f} Mo")
        self._tuile(0, 3, str(s["securite"]["rejets"]), "trames rejetées (session)")
        self.zone_graphe.addWidget(Histogramme(s["messages_par_jour"]))
        from .langue import tr
        principaux = ", ".join(f"{p['nom']} ({p['messages']})" for p in s["principaux"]) or "—"
        relais = s["relais"]
        self.detail.setText("\n".join((
            tr("Les plus actifs : {0}").format(principaux),
            tr("Correspondants : {0} ({1} en ligne) · Journal : {2} événements, {3} alertes").format(
                s["reseau"]["correspondants"], s["reseau"]["en_ligne"],
                s["acces"]["evenements"], s["acces"]["alertes"]),
            tr("Adresse : cachée par {0}").format(relais["relais"]) if relais.get("cachee")
            else tr("Adresse : visible"))))


class MessagesRecentsDialog(QDialog):
    """Toutes les notifications de la session — information, attention, alerte, erreur (17.11)."""

    COULEURS = {"info": "slate", "attention": "pending", "alerte": "danger", "erreur": "danger"}
    LIBELLES = {"info": "Information", "attention": "Attention", "alerte": "Alerte", "erreur": "Erreur"}

    def __init__(self, parent=None) -> None:
        super().__init__(parent)
        self.setWindowTitle("Messages récents")
        self.setMinimumSize(420, 320)
        self.resize(780, 500)
        mise = QVBoxLayout(self)
        intro = QLabel("Tout ce que NKUL vous a signalé depuis son ouverture. Le fichier "
                       "nkul-messages.log, dans le dossier de données, en garde la trace.")
        intro.setWordWrap(True)
        intro.setStyleSheet(f"color: {C['slate']};")
        mise.addWidget(intro)
        self.filtre = QComboBox()
        self.filtre.addItem("Tous les messages", "info")
        self.filtre.addItem("Attention, alertes et erreurs", "attention")
        self.filtre.addItem("Erreurs seulement", "erreur")
        self.filtre.currentIndexChanged.connect(self.remplir)
        mise.addWidget(self.filtre)
        self.table = QTableWidget(0, 3)
        self.table.setHorizontalHeaderLabels(["Quand", "Niveau", "Message"])
        self.table.verticalHeader().setVisible(False)
        self.table.setEditTriggers(QTableWidget.NoEditTriggers)
        self.table.setWordWrap(True)
        entete = self.table.horizontalHeader()
        entete.setSectionResizeMode(2, QHeaderView.Stretch)
        for colonne in (0, 1):
            entete.setSectionResizeMode(colonne, QHeaderView.ResizeToContents)
        mise.addWidget(self.table, 1)
        bas = QHBoxLayout()
        bas.addStretch(1)
        fermer = QPushButton("Fermer")
        style_button(fermer, "primary")
        fermer.clicked.connect(self.accept)
        bas.addWidget(fermer)
        mise.addLayout(bas)
        self.remplir()

    def remplir(self) -> None:
        from ...core.erreurs import messages_recents
        lignes = list(reversed(messages_recents(self.filtre.currentData() or "info")))
        self.table.setRowCount(len(lignes))
        for rang, entree in enumerate(lignes):
            quand = QTableWidgetItem(entree["quand"][11:])
            niveau = QTableWidgetItem(self.LIBELLES.get(entree["niveau"], entree["niveau"]))
            niveau.setForeground(QColor(C[self.COULEURS.get(entree["niveau"], "slate")]))
            texte = QTableWidgetItem(entree["texte"])
            texte.setData(Qt.UserRole, "brut")
            for colonne, element in enumerate((quand, niveau, texte)):
                self.table.setItem(rang, colonne, element)
        self.table.resizeRowsToContents()


class ConfigModifieeDialog(QDialog):
    """
    config.json modifié hors de NKUL (17.11) : quoi, avant/après, et un choix.

    Les réglages SENSIBLES (relais, amorçage, STUN, Tor, sécurité…) sont déjà
    neutralisés au démarrage : NKUL garde leur dernière valeur connue tant que
    l'utilisateur n'a pas répondu.
    """

    ACCEPTER, ANNULER, PLUS_TARD = 11, 12, 0

    def __init__(self, ecart: dict, au_demarrage: bool = False, parent=None) -> None:
        super().__init__(parent)
        from PyQt5.QtWidgets import QTableWidget, QTableWidgetItem, QHeaderView
        self.setWindowTitle("Configuration modifiée hors de NKUL")
        self.resize(720, 440)
        mise = QVBoxLayout(self)
        sensibles = ecart.get("sensibles", 0)
        texte = (f"Le fichier config.json a été modifié en dehors de NKUL "
                 f"{'depuis la dernière utilisation' if au_demarrage else 'pendant son fonctionnement'} "
                 f": {len(ecart['changements'])} réglage(s).")
        if sensibles:
            texte += (f"\n\n⚠ {sensibles} d'entre eux décident à qui votre nœud parle (relais, "
                      "serveurs, sécurité). Si ce n'est pas vous, quelqu'un a peut-être tenté de "
                      "dérouter vos communications. "
                      + ("Par précaution, NKUL ignore ces réglages-là tant que vous n'avez pas "
                         "répondu." if au_demarrage else
                         "Ils ne seront pris en compte qu'au prochain démarrage, et seulement si "
                         "vous les acceptez."))
        intro = QLabel(texte)
        intro.setWordWrap(True)
        mise.addWidget(intro)
        table = QTableWidget(len(ecart["changements"]), 3)
        table.setHorizontalHeaderLabels(["Réglage", "Avant", "Maintenant"])
        table.verticalHeader().setVisible(False)
        table.setEditTriggers(QTableWidget.NoEditTriggers)
        for ligne, c in enumerate(ecart["changements"]):
            for colonne, valeur in enumerate((("⚠ " if c["sensible"] else "") + c["cle"],
                                              c["avant"], c["apres"])):
                element = QTableWidgetItem("—" if valeur is None else str(valeur))
                element._nkul_brut = True
                if c["sensible"]:
                    element.setForeground(QColor(C["danger"]))
                table.setItem(ligne, colonne, element)
        table.horizontalHeader().setSectionResizeMode(0, QHeaderView.ResizeToContents)
        table.horizontalHeader().setSectionResizeMode(1, QHeaderView.Stretch)
        table.horizontalHeader().setSectionResizeMode(2, QHeaderView.Stretch)
        self.table = table
        mise.addWidget(table, 1)
        boutons = QHBoxLayout()
        plus_tard = QPushButton("Décider plus tard")
        plus_tard.clicked.connect(lambda: self.done(self.PLUS_TARD))
        boutons.addWidget(plus_tard)
        boutons.addStretch(1)
        accepter = QPushButton("C'est moi : garder ces modifications")
        accepter.clicked.connect(lambda: self.done(self.ACCEPTER))
        boutons.addWidget(accepter)
        annuler = QPushButton("Ce n'est pas moi : tout remettre")
        style_button(annuler, "primary")
        annuler.clicked.connect(lambda: self.done(self.ANNULER))
        annuler.setDefault(True)
        boutons.addWidget(annuler)
        mise.addLayout(boutons)
