"""
nkul/ui/qt/groups.py — Gestion des groupes tribaux depuis l'interface.

Le volet Groupes se bornait à lister ce qui existait. Créer un groupe était
possible, mais y inviter quelqu'un ne l'était pas : il fallait passer par la
console, et rien ne l'indiquait. Un utilisateur créait donc un groupe que
personne ne pouvait rejoindre — ce qui donnait l'impression, légitime, que la
fonction n'existait pas.

Trois dialogues couvrent le cycle complet : créer avec un totem engendré,
inviter des correspondants, rejoindre sur invitation. Chacun explique le rôle du
totem, car c'est là que se joue la sécurité du groupe et que l'erreur coûte
cher : transmis par NKUL, il perd tout intérêt.
"""

from __future__ import annotations

from PyQt5.QtCore import Qt
from PyQt5.QtGui import QFont
from PyQt5.QtWidgets import (
    QCheckBox, QDialog, QFormLayout, QFrame, QHBoxLayout, QLabel, QLineEdit,
    QListWidget, QListWidgetItem, QMessageBox, QPushButton, QVBoxLayout, QWidget,
)

from ...core.protocol.groups import generate_totem, totem_entropy_bits
from .seal import SealWidget
from .theme import C, mono_font, style_button, trust_color, ui_font


def _titre(texte: str) -> QLabel:
    label = QLabel(texte)
    label.setFont(ui_font(14, QFont.DemiBold))
    return label


def _aide(texte: str) -> QLabel:
    label = QLabel(texte)
    label.setWordWrap(True)
    label.setFont(ui_font(9))
    label.setStyleSheet(f"color: {C['slate']};")
    return label


def _avertissement(texte: str) -> QLabel:
    label = QLabel("⚠ " + texte)
    label.setWordWrap(True)
    label.setFont(ui_font(9))
    label.setStyleSheet(f"color: {C['danger']};")
    return label


class TotemField(QWidget):
    """
    Saisie de totem, avec production automatique et mesure de robustesse.

    Un totem choisi à la main est court et devinable ; celui-ci est tiré au sort
    dans une liste de mots prononçables, ce qui le rend à la fois solide et
    dictable au téléphone.
    """

    def __init__(self, avec_generation: bool = True, parent=None) -> None:
        super().__init__(parent)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(5)

        ligne = QHBoxLayout()
        ligne.setSpacing(7)
        self.champ = QLineEdit()
        self.champ.setFont(mono_font(11))
        self.champ.setPlaceholderText("huit caractères au minimum")
        self.champ.setMinimumWidth(320)
        ligne.addWidget(self.champ, 1)

        if avec_generation:
            self.engendrer = QPushButton("Engendrer")
            style_button(self.engendrer, "default")
            self.engendrer.setToolTip("Produire un totem aléatoire, solide et "
                                      "facile à dicter")
            self.engendrer.clicked.connect(self._engendrer)
            ligne.addWidget(self.engendrer)

            self.copier = QPushButton("Copier")
            style_button(self.copier, "default")
            self.copier.setToolTip("Copier le totem pour le conserver le temps "
                                   "de le transmettre")
            self.copier.clicked.connect(self._copier)
            ligne.addWidget(self.copier)
        layout.addLayout(ligne)

        self.mesure = QLabel()
        self.mesure.setFont(mono_font(8))
        self.mesure.setMinimumHeight(16)
        layout.addWidget(self.mesure)
        self.champ.textChanged.connect(self._evaluer)

    def _engendrer(self) -> None:
        self.champ.setText(generate_totem())

    def _copier(self) -> None:
        from PyQt5.QtWidgets import QApplication
        if self.champ.text():
            QApplication.clipboard().setText(self.champ.text())
            self.mesure.setText("Totem copié — collez-le quelque part de sûr, "
                                "puis dictez-le.")
            self.mesure.setStyleSheet(f"color: {C['verified']};")

    def _evaluer(self, texte: str) -> None:
        bits = totem_entropy_bits(texte)
        if bits:
            self.mesure.setText(f"Totem engendré — {bits} bits, hors de portée "
                                "d'une recherche exhaustive.")
            self.mesure.setStyleSheet(f"color: {C['verified']};")
        elif len(texte) < 8:
            self.mesure.setText(f"{len(texte)} caractères sur 8 au minimum.")
            self.mesure.setStyleSheet(f"color: {C['pending']};")
        else:
            self.mesure.setText("Totem choisi à la main : préférez « Engendrer », "
                                "plus solide et plus facile à dicter.")
            self.mesure.setStyleSheet(f"color: {C['slate']};")

    @property
    def valeur(self) -> str:
        return self.champ.text()

    @property
    def valide(self) -> bool:
        return len(self.champ.text()) >= 8


class GroupCreateDialog(QDialog):
    """Création d'un groupe tribal."""

    def __init__(self, parent=None) -> None:
        super().__init__(parent)
        self.setWindowTitle("Créer un groupe")
        self.setMinimumWidth(580)

        layout = QVBoxLayout(self)
        layout.setContentsMargins(30, 26, 30, 24)
        layout.setSpacing(13)
        layout.addWidget(_titre("Créer un groupe"))
        layout.addWidget(_aide(
            "Un groupe NKUL n'a pas d'administrateur. Ce qui décide de "
            "l'appartenance est un secret partagé — le totem. Quiconque le "
            "détient peut lire les échanges ; le groupe survit à la disparition "
            "de celui qui l'a créé."))

        form = QFormLayout()
        form.setSpacing(10)
        self.nom = QLineEdit()
        self.nom.setPlaceholderText("baobab")
        self.nom.setMinimumWidth(320)
        form.addRow("Nom du groupe", self.nom)

        self.totem = TotemField()
        form.addRow("Totem", self.totem)
        layout.addLayout(form)

        layout.addWidget(_avertissement(
            "Transmettez le totem de vive voix — appel, rencontre. Ne l'envoyez "
            "jamais par NKUL : le groupe ne protégerait plus rien."))

        boutons = QHBoxLayout()
        boutons.addStretch(1)
        annuler = QPushButton("Annuler")
        style_button(annuler, "default")
        annuler.clicked.connect(self.reject)
        boutons.addWidget(annuler)
        self.confirm = QPushButton("Créer le groupe")
        style_button(self.confirm, "primary")
        self.confirm.setEnabled(False)
        self.confirm.clicked.connect(self.accept)
        boutons.addWidget(self.confirm)
        layout.addLayout(boutons)

        self.nom.textChanged.connect(self._verifier)
        self.totem.champ.textChanged.connect(self._verifier)
        self.totem._engendrer()

    def _verifier(self) -> None:
        self.confirm.setEnabled(bool(self.nom.text().strip()) and self.totem.valide)

    @property
    def valeurs(self) -> tuple[str, str]:
        return self.nom.text().strip(), self.totem.valeur


class GroupJoinDialog(QDialog):
    """Adhésion à un groupe sur invitation."""

    def __init__(self, invitations: list[str], nom_connu: str = "", parent=None) -> None:
        super().__init__(parent)
        self.setWindowTitle("Rejoindre un groupe")
        self.setMinimumWidth(560)

        layout = QVBoxLayout(self)
        layout.setContentsMargins(30, 26, 30, 24)
        layout.setSpacing(13)
        layout.addWidget(_titre("Rejoindre un groupe"))

        if invitations:
            layout.addWidget(_aide(
                "Saisissez le totem que l'on vous a communiqué de vive voix. "
                "Invitations reçues : " + ", ".join(invitations)))
        else:
            layout.addWidget(_aide(
                "Aucune invitation n'a été reçue pour l'instant. Demandez à un "
                "membre du groupe de vous inviter depuis son propre NKUL — il "
                "vous transmettra ainsi la clé du groupe, chiffrée pour vous."))

        form = QFormLayout()
        form.setSpacing(10)
        self.nom = QLineEdit(nom_connu)
        self.nom.setPlaceholderText("baobab")
        self.nom.setMinimumWidth(320)
        form.addRow("Nom du groupe", self.nom)
        self.totem = TotemField(avec_generation=False)
        self.totem.champ.setPlaceholderText("le totem qu'on vous a dicté")
        form.addRow("Totem", self.totem)
        layout.addLayout(form)

        self.retour = QLabel()
        self.retour.setWordWrap(True)
        self.retour.setFont(mono_font(8))
        self.retour.setMinimumHeight(18)
        layout.addWidget(self.retour)

        boutons = QHBoxLayout()
        boutons.addStretch(1)
        annuler = QPushButton("Annuler")
        style_button(annuler, "default")
        annuler.clicked.connect(self.reject)
        boutons.addWidget(annuler)
        self.confirm = QPushButton("Rejoindre")
        style_button(self.confirm, "primary")
        self.confirm.setEnabled(False)
        self.confirm.clicked.connect(self.accept)
        boutons.addWidget(self.confirm)
        layout.addLayout(boutons)

        self.nom.textChanged.connect(self._verifier)
        self.totem.champ.textChanged.connect(self._verifier)

    def _verifier(self) -> None:
        self.confirm.setEnabled(bool(self.nom.text().strip()) and self.totem.valide)

    def echec(self, message: str) -> None:
        self.retour.setText(message)
        self.retour.setStyleSheet(f"color: {C['danger']};")

    @property
    def valeurs(self) -> tuple[str, str]:
        return self.nom.text().strip(), self.totem.valeur


class GroupInviteDialog(QDialog):
    """
    Invitation de correspondants dans un groupe.

    L'invitation transporte la clé du groupe, scellée pour la clé publique de
    chaque destinataire. C'est l'opération qui manquait : sans elle, un membre
    invité n'a rien à déchiffrer, et le groupe reste inutilisable.
    """

    def __init__(self, groupe, pairs, parent=None) -> None:
        super().__init__(parent)
        self.groupe = groupe
        self.setWindowTitle(f"Inviter dans « {groupe.name} »")
        self.setMinimumSize(560, 520)

        layout = QVBoxLayout(self)
        layout.setContentsMargins(30, 26, 30, 24)
        layout.setSpacing(13)
        layout.addWidget(_titre(f"Inviter dans « {groupe.name} »"))
        layout.addWidget(_aide(
            "Choisissez les correspondants à inviter. Chacun recevra la clé du "
            "groupe, chiffrée pour lui seul. Il devra ensuite saisir le totem "
            "pour entrer — que vous lui aurez transmis de vive voix."))

        self.liste = QListWidget()
        self.liste.setStyleSheet(
            f"QListWidget {{ background: {C['white']}; border: 1px solid "
            f"{C['line']}; border-radius: 4px; }}")
        self._cases: dict[str, QCheckBox] = {}
        self._noms: dict[str, str] = {}
        self._approuves: dict[str, bool] = {}

        membres = set(groupe.members)
        disponibles = [p for p in pairs if p.peer_id not in membres and not p.blocked]
        for peer in disponibles:
            item = QListWidgetItem(self.liste)
            ligne = QWidget()
            interne = QHBoxLayout(ligne)
            interne.setContentsMargins(8, 5, 8, 5)
            interne.setSpacing(10)
            case = QCheckBox()
            case.toggled.connect(self._verifier)
            interne.addWidget(case)
            interne.addWidget(SealWidget(peer.peer_id, 26, peer.state()))
            nom = QLabel(peer.label)
            nom.setFont(ui_font(10, QFont.DemiBold))
            interne.addWidget(nom)
            etat = QLabel(peer.state())
            etat.setFont(mono_font(8))
            etat.setStyleSheet(f"color: {trust_color(peer.state())};")
            interne.addWidget(etat)
            interne.addStretch(1)
            item.setSizeHint(ligne.sizeHint())
            self.liste.setItemWidget(item, ligne)
            self._cases[peer.peer_id] = case
            self._noms[peer.peer_id] = peer.label
            self._approuves[peer.peer_id] = peer.trusted
        layout.addWidget(self.liste, 1)

        if not disponibles:
            layout.addWidget(_aide(
                "Tous vos correspondants font déjà partie de ce groupe, ou vous "
                "n'en avez aucun. Ajoutez d'abord des correspondants."))

        self.note = QLabel()
        self.note.setWordWrap(True)
        self.note.setFont(mono_font(8))
        self.note.setStyleSheet(f"color: {C['slate']};")
        layout.addWidget(self.note)

        # Inviter, c'est remettre la clé du groupe. Le faire à quelqu'un dont
        # l'identité n'a pas été vérifiée mérite d'être dit : le totem protège
        # l'entrée, il ne dit rien de qui est en face.
        self.garde = QLabel()
        self.garde.setWordWrap(True)
        self.garde.setFont(ui_font(9))
        self.garde.setStyleSheet(f"color: {C['pending']};")
        self.garde.setVisible(False)
        layout.addWidget(self.garde)

        boutons = QHBoxLayout()
        boutons.addStretch(1)
        fermer = QPushButton("Fermer")
        style_button(fermer, "default")
        fermer.clicked.connect(self.reject)
        boutons.addWidget(fermer)
        self.confirm = QPushButton("Inviter")
        style_button(self.confirm, "primary")
        self.confirm.setEnabled(False)
        self.confirm.clicked.connect(self.accept)
        boutons.addWidget(self.confirm)
        layout.addLayout(boutons)
        self._verifier()

    def _verifier(self) -> None:
        choisis = self.selection
        self.confirm.setEnabled(bool(choisis))
        self.note.setText(
            f"{len(choisis)} correspondant(s) sélectionné(s). N'oubliez pas de "
            "leur dicter le totem." if choisis else "")

        non_verifies = [self._noms[pid] for pid in choisis
                        if not self._approuves.get(pid)]
        if non_verifies:
            self.garde.setText(
                "⚠ Empreinte non vérifiée pour : " + ", ".join(non_verifies)
                + ". Les inviter revient à leur confier la clé du groupe sans "
                "savoir qui ils sont.")
        self.garde.setVisible(bool(non_verifies))

    @property
    def selection(self) -> list[str]:
        return [pid for pid, case in self._cases.items() if case.isChecked()]


class GroupMembersDialog(QDialog):
    """Composition d'un groupe, et rappel du fonctionnement du totem."""

    def __init__(self, groupe, registry, own_id: str, parent=None) -> None:
        super().__init__(parent)
        self.setWindowTitle(f"Membres de « {groupe.name} »")
        self.setMinimumSize(520, 460)

        layout = QVBoxLayout(self)
        layout.setContentsMargins(30, 26, 30, 24)
        layout.setSpacing(13)

        entete = QHBoxLayout()
        entete.setSpacing(14)
        entete.addWidget(SealWidget(groupe.group_id, 54, "approuvé"))
        colonne = QVBoxLayout()
        colonne.setSpacing(2)
        colonne.addWidget(_titre(groupe.name))
        detail = QLabel(f"{len(groupe.members)} membre(s) · identifiant "
                        f"{groupe.group_id}")
        detail.setFont(mono_font(8))
        detail.setStyleSheet(f"color: {C['slate']};")
        colonne.addWidget(detail)
        entete.addLayout(colonne)
        entete.addStretch(1)
        layout.addLayout(entete)

        liste = QListWidget()
        liste.setStyleSheet(
            f"QListWidget {{ background: {C['white']}; border: 1px solid "
            f"{C['line']}; border-radius: 4px; }}")
        for membre in sorted(groupe.members):
            peer = registry.get(membre)
            if membre == own_id:
                libelle = "vous"
            elif peer is not None:
                libelle = peer.label
            else:
                libelle = membre[:16] + "…"
            role = " · fondateur" if membre == groupe.founder else ""
            liste.addItem(f"  {libelle}{role}")
        layout.addWidget(liste, 1)

        layout.addWidget(_aide(
            "Cette liste est celle que vous connaissez. Un groupe tribal n'ayant "
            "pas de registre central, un membre invité par quelqu'un d'autre peut "
            "ne pas y figurer tant qu'il n'a pas écrit."))

        boutons = QHBoxLayout()
        boutons.addStretch(1)
        fermer = QPushButton("Fermer")
        style_button(fermer, "primary")
        fermer.clicked.connect(self.accept)
        boutons.addWidget(fermer)
        layout.addLayout(boutons)
