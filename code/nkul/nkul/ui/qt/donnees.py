"""
nkul/ui/qt/donnees.py — Suppression, corbeille, archives, sauvegarde, restauration.
"""

from __future__ import annotations

import time

from PyQt5.QtCore import Qt
from PyQt5.QtGui import QFont
from PyQt5.QtWidgets import (
    QButtonGroup, QCheckBox, QDialog, QDialogButtonBox, QFileDialog, QHBoxLayout,
    QLabel, QLineEdit, QListWidget, QListWidgetItem, QPushButton, QRadioButton,
    QVBoxLayout,
)

from .theme import C, style_button, ui_font


def _taille(octets: int) -> str:
    for unite in ("octets", "Ko", "Mo", "Go"):
        if octets < 1024 or unite == "Go":
            return f"{octets:.0f} {unite}" if unite == "octets" else f"{octets:.1f} {unite}"
        octets /= 1024
    return ""


def _duree(secondes: int) -> str:
    jours, reste = divmod(int(secondes), 86400)
    heures = reste // 3600
    if jours:
        return f"{jours} j {heures} h"
    return f"{heures} h" if heures else "moins d'une heure"


def _texte(texte: str, couleur: str | None = None, gras: bool = False) -> QLabel:
    etiquette = QLabel(texte)
    etiquette.setWordWrap(True)
    if gras:
        etiquette.setFont(ui_font(10, QFont.DemiBold))
    if couleur:
        etiquette.setStyleSheet(f"color: {couleur};")
    return etiquette


# ======================================================= suppression d'un nœud

class SuppressionDialog(QDialog):
    """Ce que la suppression emporterait, et comment supprimer."""

    def __init__(self, nom: str, inventaire: dict, jours_corbeille: int, parent=None) -> None:
        super().__init__(parent)
        self.setWindowTitle(f"Supprimer {nom}")
        self.setMinimumWidth(360)
        self.resize(520, 440)
        mise = QVBoxLayout(self)

        mise.addWidget(_texte(f"Supprimer {nom} de vos correspondants", gras=True))
        elements = [f"{inventaire['messages']} message(s) échangé(s)"]
        if inventaire["fichiers"]:
            elements.append(f"{inventaire['fichiers']} fichier(s) reçu(s) — {_taille(inventaire['octets'])}")
        if inventaire["appels"]:
            elements.append(f"{inventaire['appels']} appel(s) dans l'historique")
        if inventaire["transferts"]:
            elements.append(f"{inventaire['transferts']} transfert(s)")
        if inventaire["en_attente"]:
            elements.append(f"{inventaire['en_attente']} message(s) en attente d'envoi")
        from .langue import tr
        # Phrase composée : chaque morceau est traduit séparément, puis assemblé.
        mise.addWidget(_texte(tr("Données concernées : {0}.").format(
            " · ".join(tr(e) for e in elements)), C["slate"]))
        if inventaire.get("messages_de_groupe"):
            mise.addWidget(_texte(
                f"Ses {inventaire['messages_de_groupe']} message(s) dans des groupes restent "
                "dans l'historique de ces groupes : ils appartiennent au groupe.", C["slate"]))

        self.choix = QButtonGroup(self)
        options = (
            ("corbeille", f"Mettre à la corbeille — restaurable pendant {jours_corbeille} jour(s)",
             "Il disparaît de la liste et ne peut plus vous écrire. Passé ce délai, "
             "tout est effacé définitivement."),
            ("archive", "Archiver — masquer sans rien effacer",
             "Il disparaît de la liste ; tout est conservé. S'il vous écrit, il revient."),
            ("definitif", "Effacer définitivement, maintenant",
             "Messages, fichiers reçus, appels, clés : tout est détruit, sans retour possible, "
             "y compris dans vos sauvegardes futures restaurées."),
        )
        for rang, (cle, titre, explication) in enumerate(options):
            bouton = QRadioButton(titre)
            bouton.setProperty("cle", cle)
            bouton.setChecked(rang == 0)
            self.choix.addButton(bouton, rang)
            mise.addWidget(bouton)
            note = _texte(explication, C["slate"])
            note.setContentsMargins(24, 0, 0, 6)
            mise.addWidget(note)

        self.confirmation = QCheckBox("Je comprends que l'effacement définitif est irréversible.")
        self.confirmation.setVisible(False)
        self.confirmation.setStyleSheet(f"color: {C['danger']};")
        mise.addWidget(self.confirmation)
        self.choix.buttonClicked.connect(self._mettre_a_jour)

        boutons = QDialogButtonBox(QDialogButtonBox.Ok | QDialogButtonBox.Cancel)
        self.ok = boutons.button(QDialogButtonBox.Ok)
        self.ok.setText("Supprimer")
        boutons.button(QDialogButtonBox.Cancel).setText("Annuler")
        boutons.accepted.connect(self.accept)
        boutons.rejected.connect(self.reject)
        self.confirmation.toggled.connect(lambda _: self._mettre_a_jour())
        mise.addWidget(boutons)
        self._mettre_a_jour()

    @property
    def mode(self) -> str:
        return self.choix.checkedButton().property("cle")

    def _mettre_a_jour(self, *_):
        definitif = self.mode == "definitif"
        self.confirmation.setVisible(definitif)
        self.ok.setEnabled(not definitif or self.confirmation.isChecked())
        self.ok.setText({"corbeille": "Mettre à la corbeille", "archive": "Archiver",
                         "definitif": "Effacer définitivement"}[self.mode])


# ===================================================== corbeille et archives

class ListeEtatDialog(QDialog):
    """Corbeille ou archives : une liste, des actions."""

    def __init__(self, kernel, etat: str, parent=None, apres=None) -> None:
        super().__init__(parent)
        self.kernel, self.etat, self.apres = kernel, etat, apres
        corbeille = etat == "corbeille"
        self.setWindowTitle("Corbeille" if corbeille else "Archives")
        self.setMinimumWidth(360)
        self.resize(520, 400)
        mise = QVBoxLayout(self)
        mise.addWidget(_texte(
            f"Les correspondants supprimés restent ici {kernel.donnees.jours_corbeille} jour(s), "
            "puis sont effacés définitivement." if corbeille else
            "Correspondants masqués de la liste. Rien n'est effacé ; s'ils vous écrivent, "
            "ils reviennent d'eux-mêmes.", C["slate"]))
        self.liste = QListWidget()
        mise.addWidget(self.liste, 1)
        ligne = QHBoxLayout()
        self.restaurer = QPushButton("Restaurer" if corbeille else "Remettre dans la liste")
        style_button(self.restaurer, "primary")
        self.restaurer.clicked.connect(self._restaurer)
        ligne.addWidget(self.restaurer)
        if corbeille:
            effacer = QPushButton("Effacer maintenant")
            effacer.clicked.connect(self._effacer)
            ligne.addWidget(effacer)
            vider = QPushButton("Vider la corbeille")
            vider.clicked.connect(self._vider)
            ligne.addWidget(vider)
        ligne.addStretch(1)
        fermer = QPushButton("Fermer")
        fermer.clicked.connect(self.accept)
        ligne.addWidget(fermer)
        mise.addLayout(ligne)
        self._remplir()

    def _remplir(self) -> None:
        self.liste.clear()
        entrees = (self.kernel.donnees.corbeille() if self.etat == "corbeille"
                   else self.kernel.donnees.archives())
        for entree in entrees:
            nom = entree["alias"] or entree["peer_id"][:16] + "…"
            texte = (f"{nom}  —  effacé dans {_duree(entree['reste_s'])}"
                     if self.etat == "corbeille" else
                     f"{nom}  —  archivé le {time.strftime('%d/%m/%Y', time.localtime(entree['depuis']))}")
            element = QListWidgetItem(texte)
            element.setData(Qt.UserRole, entree["peer_id"])
            self.liste.addItem(element)
        if not entrees:
            vide = QListWidgetItem("La corbeille est vide." if self.etat == "corbeille"
                                   else "Aucun correspondant archivé.")
            vide.setFlags(Qt.NoItemFlags)
            self.liste.addItem(vide)

    def _choisi(self) -> str | None:
        element = self.liste.currentItem()
        return element.data(Qt.UserRole) if element is not None else None

    def _fini(self) -> None:
        self._remplir()
        if self.apres:
            self.apres()

    def _restaurer(self) -> None:
        peer_id = self._choisi()
        if not peer_id:
            return
        if self.etat == "corbeille":
            self.kernel.donnees.restaurer(peer_id)
        else:
            self.kernel.donnees.desarchiver(peer_id)
        self._fini()

    def _effacer(self) -> None:
        peer_id = self._choisi()
        if peer_id:
            self.kernel.donnees.effacer_definitivement(peer_id)
            self._fini()

    def _vider(self) -> None:
        self.kernel.donnees.purger_corbeille(tout=True)
        self._fini()


# ================================================================ sauvegarde

class SauvegardeDialog(QDialog):
    """Où sauvegarder, avec quelle phrase, avec ou sans les fichiers reçus."""

    def __init__(self, chemin_propose: str, parent=None) -> None:
        super().__init__(parent)
        self.setWindowTitle("Sauvegarder NKUL")
        self.setMinimumWidth(380)
        self.resize(560, 360)
        mise = QVBoxLayout(self)
        mise.addWidget(_texte(
            "La sauvegarde contient votre identité, vos correspondants, vos messages et vos "
            "réglages. Elle est entièrement chiffrée : sans la phrase, elle ne révèle rien.",
            C["slate"]))
        ligne = QHBoxLayout()
        self.chemin = QLineEdit(chemin_propose)
        ligne.addWidget(self.chemin, 1)
        parcourir = QPushButton("Parcourir…")
        parcourir.clicked.connect(self._parcourir)
        ligne.addWidget(parcourir)
        mise.addLayout(ligne)

        self.phrase_noeud = QRadioButton("Chiffrer avec ma phrase secrète NKUL")
        self.phrase_noeud.setChecked(True)
        self.phrase_autre = QRadioButton("Chiffrer avec une autre phrase :")
        mise.addWidget(self.phrase_noeud)
        mise.addWidget(self.phrase_autre)
        self.phrase = QLineEdit()
        self.phrase.setEchoMode(QLineEdit.Password)
        self.phrase.setPlaceholderText("phrase de la sauvegarde")
        self.repetition = QLineEdit()
        self.repetition.setEchoMode(QLineEdit.Password)
        self.repetition.setPlaceholderText("répétez-la")
        for champ in (self.phrase, self.repetition):
            champ.setEnabled(False)
            mise.addWidget(champ)
        self.phrase_autre.toggled.connect(lambda actif: [c.setEnabled(actif) for c in (self.phrase, self.repetition)])

        self.fichiers = QCheckBox("Inclure les fichiers reçus")
        self.fichiers.setChecked(True)
        mise.addWidget(self.fichiers)
        self.erreur = _texte("", C["danger"])
        mise.addWidget(self.erreur)
        boutons = QDialogButtonBox(QDialogButtonBox.Ok | QDialogButtonBox.Cancel)
        boutons.button(QDialogButtonBox.Ok).setText("Sauvegarder")
        boutons.button(QDialogButtonBox.Cancel).setText("Annuler")
        boutons.accepted.connect(self._valider)
        boutons.rejected.connect(self.reject)
        mise.addWidget(boutons)

    def _parcourir(self) -> None:
        chemin, _ = QFileDialog.getSaveFileName(self, "Fichier de sauvegarde", self.chemin.text(),
                                                "Sauvegarde NKUL (*.nkulsave)")
        if chemin:
            self.chemin.setText(chemin if chemin.endswith(".nkulsave") else chemin + ".nkulsave")

    def _valider(self) -> None:
        if not self.chemin.text().strip():
            self.erreur.setText("Choisissez où écrire la sauvegarde.")
            return
        if self.phrase_autre.isChecked():
            if len(self.phrase.text()) < 8:
                self.erreur.setText("Phrase trop courte : huit caractères au moins.")
                return
            if self.phrase.text() != self.repetition.text():
                self.erreur.setText("Les deux phrases diffèrent.")
                return
        self.accept()

    @property
    def phrase_choisie(self) -> str | None:
        return self.phrase.text() if self.phrase_autre.isChecked() else None


class RestaurationDialog(QDialog):
    """Fichier, phrase, vérification, puis confirmation."""

    def __init__(self, parent=None) -> None:
        super().__init__(parent)
        self.setWindowTitle("Restaurer une sauvegarde")
        self.setMinimumWidth(380)
        self.resize(560, 340)
        mise = QVBoxLayout(self)
        mise.addWidget(_texte(
            "La sauvegarde remplace l'état actuel de ce nœud. L'état actuel n'est pas "
            "perdu : il est mis de côté dans un dossier à part. NKUL se fermera ; "
            "relancez-le ensuite.", C["slate"]))
        ligne = QHBoxLayout()
        self.chemin = QLineEdit()
        self.chemin.setPlaceholderText("fichier .nkulsave")
        ligne.addWidget(self.chemin, 1)
        parcourir = QPushButton("Parcourir…")
        parcourir.clicked.connect(self._parcourir)
        ligne.addWidget(parcourir)
        mise.addLayout(ligne)
        self.phrase = QLineEdit()
        self.phrase.setEchoMode(QLineEdit.Password)
        self.phrase.setPlaceholderText("phrase de la sauvegarde (ou votre phrase secrète NKUL)")
        mise.addWidget(self.phrase)
        verifier = QPushButton("Vérifier la sauvegarde")
        verifier.clicked.connect(self._verifier)
        mise.addWidget(verifier)
        self.description = _texte("", C["slate"])
        mise.addWidget(self.description)
        boutons = QDialogButtonBox(QDialogButtonBox.Ok | QDialogButtonBox.Cancel)
        self.ok = boutons.button(QDialogButtonBox.Ok)
        self.ok.setText("Restaurer")
        self.ok.setEnabled(False)
        boutons.button(QDialogButtonBox.Cancel).setText("Annuler")
        boutons.accepted.connect(self.accept)
        boutons.rejected.connect(self.reject)
        mise.addWidget(boutons)

    def _parcourir(self) -> None:
        chemin, _ = QFileDialog.getOpenFileName(self, "Sauvegarde à restaurer", "",
                                                "Sauvegarde NKUL (*.nkulsave);;Tous les fichiers (*)")
        if chemin:
            self.chemin.setText(chemin)

    def _verifier(self) -> None:
        from ...core.storage.sauvegarde import SauvegardeError, lire_manifeste

        try:
            manifeste = lire_manifeste(self.chemin.text().strip(), self.phrase.text())
        except (SauvegardeError, OSError) as erreur:
            self.description.setStyleSheet(f"color: {C['danger']};")
            self.description.setText(str(erreur))
            self.ok.setEnabled(False)
            return
        self.description.setStyleSheet(f"color: {C['verified']};")
        quand = time.strftime("%d/%m/%Y à %H:%M", time.localtime(manifeste.get("date", 0)))
        self.description.setText(
            f"Sauvegarde valide du {quand} — nœud {manifeste.get('alias') or manifeste['noeud'][:16]}, "
            f"NKUL {manifeste.get('nkul', '?')}"
            + (", fichiers reçus inclus." if manifeste.get("fichiers_inclus") else ", sans les fichiers reçus."))
        self.ok.setEnabled(True)
