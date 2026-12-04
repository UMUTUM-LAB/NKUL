"""
nkul/ui/qt/notify.py — Notifications système.

Un message arrivé pendant que la fenêtre est en arrière-plan n'existe pas pour
l'utilisateur : il le découvre des heures plus tard, ou jamais. Cette couche
comble l'écart, sans jamais devenir intrusive.

Un mot sur le fil d'exécution. La demande initiale évoquait un fil d'arrière-plan
pour recevoir en continu ; il n'en faut pas. Le noyau tourne déjà dans la boucle
asyncio, fusionnée avec celle de Qt par qasync : la réception ne s'interrompt
jamais, même fenêtre fermée. Ajouter un fil introduirait au contraire un risque
réel, car les objets graphiques de Qt ne se touchent que depuis le fil
principal. Ce qui manquait n'était pas un fil, mais une **icône de zone de
notification** permettant au nœud de survivre à la fermeture de la fenêtre, et
une **politique** décidant quand alerter.

Aucune dépendance ajoutée : Qt sait afficher une notification système sur les
trois plateformes.
"""

from __future__ import annotations

import time
from dataclasses import dataclass, field
from enum import Enum

from PyQt5.QtCore import QObject, Qt, QTimer, pyqtSignal
from PyQt5.QtWidgets import QAction, QApplication, QMenu, QSystemTrayIcon

from .logo import logo_icon


class Urgence(Enum):
    """Degré d'urgence, qui décide de la persistance de la notification."""

    BASSE = "basse"          # information, s'efface seule
    NORMALE = "normale"      # message reçu
    HAUTE = "haute"          # appel entrant, incident de sécurité


@dataclass
class Politique:
    """
    Quand alerter, et jusqu'où en dire.

    Le principe directeur : ne jamais alerter pour ce que l'utilisateur est en
    train de regarder, et ne jamais divulguer sur un poste verrouillé ce que le
    verrou est censé protéger.
    """

    active: bool = True
    contenu_visible: bool = True          # afficher le texte du message
    silencieux_si_actif: bool = True      # rien si la conversation est à l'écran
    son: bool = True
    groupes: bool = True
    transferts: bool = True
    regroupement_s: float = 8.0           # au-delà, une nouvelle notification


@dataclass
class _Attente:
    """Notifications reportées, en attente de déverrouillage."""

    expediteurs: dict[str, int] = field(default_factory=dict)
    appels: list[str] = field(default_factory=list)

    @property
    def total(self) -> int:
        return sum(self.expediteurs.values())

    def vider(self) -> None:
        self.expediteurs.clear()
        self.appels.clear()


class NotificationCenter(QObject):
    """
    Notifications système et icône de zone de notification.

    L'icône n'est pas un ornement : c'est elle qui permet au nœud de continuer à
    recevoir lorsque la fenêtre est fermée. Sans elle, fermer la fenêtre
    reviendrait à se déconnecter, ce qui n'est jamais ce que l'utilisateur veut
    d'une messagerie.
    """

    ouvrir_demande = pyqtSignal()
    conversation_demande = pyqtSignal(str)
    verrouiller_demande = pyqtSignal()
    quitter_demande = pyqtSignal()
    silence_demande = pyqtSignal(bool)

    def __init__(self, politique: Politique | None = None, parent=None) -> None:
        super().__init__(parent)
        self.politique = politique or Politique()
        self.attente = _Attente()
        self.non_lus = 0
        self.silencieux = False          # « Ne pas déranger »
        self._dernier_par_pair: dict[str, float] = {}
        self._dernier_peer_id: str | None = None

        self.tray: QSystemTrayIcon | None = None
        if QSystemTrayIcon.isSystemTrayAvailable():
            self.tray = QSystemTrayIcon(logo_icon(), self)
            self.tray.setToolTip("NKUL — le tambour qui parle")
            self.tray.activated.connect(self._sur_activation)
            self.tray.messageClicked.connect(self._sur_clic_notification)
            self._construire_menu()
            self.tray.show()

    @property
    def disponible(self) -> bool:
        return self.tray is not None

    # ------------------------------------------------------------- menu

    def _construire_menu(self) -> None:
        menu = QMenu()
        self.action_etat = QAction("NKUL — connecté", menu)
        self.action_etat.setEnabled(False)
        menu.addAction(self.action_etat)
        menu.addSeparator()

        ouvrir = QAction("Ouvrir NKUL", menu)
        ouvrir.triggered.connect(self.ouvrir_demande.emit)
        menu.addAction(ouvrir)

        self.action_silence = QAction("Ne pas déranger", menu)
        self.action_silence.setCheckable(True)
        self.action_silence.toggled.connect(self.silence_demande.emit)
        menu.addAction(self.action_silence)

        verrouiller = QAction("Verrouiller", menu)
        verrouiller.triggered.connect(self.verrouiller_demande.emit)
        menu.addAction(verrouiller)
        menu.addSeparator()

        quitter = QAction("Quitter", menu)
        quitter.triggered.connect(self.quitter_demande.emit)
        menu.addAction(quitter)

        self.menu = menu
        self.tray.setContextMenu(menu)

    def _sur_activation(self, motif) -> None:
        if motif in (QSystemTrayIcon.Trigger, QSystemTrayIcon.DoubleClick):
            self.ouvrir_demande.emit()

    def _sur_clic_notification(self) -> None:
        """Cliquer une notification ouvre la conversation concernée."""
        self.ouvrir_demande.emit()
        if self._dernier_peer_id:
            self.conversation_demande.emit(self._dernier_peer_id)

    # ------------------------------------------------------- état affiché

    def majuscule_etat(self, texte: str) -> None:
        if self.tray is not None:
            self.action_etat.setText(f"NKUL — {texte}")
            self.tray.setToolTip(f"NKUL — {texte}")

    def majuscule_non_lus(self, nombre: int) -> None:
        """Reflète le nombre de messages non lus dans l'infobulle."""
        self.non_lus = nombre
        if self.tray is None:
            return
        self.tray.setToolTip(
            f"NKUL — {nombre} message(s) non lu(s)" if nombre
            else "NKUL — le tambour qui parle")

    # ------------------------------------------------------- notification

    def _doit_alerter(self, fenetre, peer_id: str | None,
                      conversation_ouverte: str | None) -> bool:
        """
        Décide s'il faut alerter.

        Alerter pour un message dont l'utilisateur voit déjà la conversation
        serait redondant et agaçant — c'est la première cause de désactivation
        des notifications dans n'importe quelle application.
        """
        # La disponibilité du système n'entre pas ici : cette fonction décide
        # s'il *faut* alerter, `notifier` décide si l'on *peut*. Mêler les deux
        # rendait la politique intestable là où aucune zone de notification
        # n'existe — serveur, session distante, intégration continue.
        if not self.politique.active:
            return False
        if fenetre is None:
            return True
        fenetre_au_premier_plan = (fenetre.isVisible()
                                   and not fenetre.isMinimized()
                                   and fenetre.isActiveWindow())
        if not fenetre_au_premier_plan:
            return True
        if not self.politique.silencieux_si_actif:
            return True
        # Fenêtre active : on n'alerte que si la conversation regardée est
        # une autre que celle d'où vient le message.
        return peer_id is not None and conversation_ouverte != peer_id

    def _regroupe(self, cle: str) -> bool:
        """Évite une avalanche lorsqu'un correspondant envoie plusieurs messages."""
        maintenant = time.monotonic()
        precedent = self._dernier_par_pair.get(cle, 0.0)
        self._dernier_par_pair[cle] = maintenant
        return (maintenant - precedent) < self.politique.regroupement_s

    def regler_silence(self, actif: bool) -> None:
        """Ne pas déranger : plus aucune alerte, sauf les incidents de sécurité."""
        self.silencieux = bool(actif)
        if self.tray is not None:
            self.action_silence.setChecked(self.silencieux)
            self.majuscule_etat("ne pas déranger" if self.silencieux else "connecté")

    def notifier(self, titre: str, corps: str,
                 urgence: Urgence = Urgence.NORMALE,
                 peer_id: str | None = None, forcer: bool = False) -> bool:
        """Affiche une notification système (rien en « Ne pas déranger », sauf `forcer`)."""
        if self.tray is None:
            return False
        if self.silencieux and not forcer:
            return False
        self._dernier_peer_id = peer_id
        icone = {
            Urgence.BASSE: QSystemTrayIcon.Information,
            Urgence.NORMALE: QSystemTrayIcon.Information,
            Urgence.HAUTE: QSystemTrayIcon.Warning,
        }[urgence]
        duree = {Urgence.BASSE: 3000, Urgence.NORMALE: 6000,
                 Urgence.HAUTE: 20000}[urgence]
        self.tray.showMessage(titre, corps, icone, duree)
        return True

    # ------------------------------------------------- événements du noyau

    def message_recu(self, fenetre, peer, texte: str,
                     conversation_ouverte: str | None,
                     verrouille: bool) -> bool:
        """
        Un message est arrivé.

        Sur poste verrouillé, la notification dit qu'il y a du courrier sans en
        révéler la teneur, et l'expéditeur est mis en attente : il figurera dans
        le relevé présenté au déverrouillage.
        """
        if verrouille:
            # Consigné d'abord : le relevé de déverrouillage ne doit pas
            # dépendre de la capacité d'affichage du système.
            self.attente.expediteurs[peer.label] = (
                self.attente.expediteurs.get(peer.label, 0) + 1)
            if self._regroupe("verrouille"):
                return False
            return self.notifier(
                "NKUL — poste verrouillé",
                f"{self.attente.total} message(s) reçu(s). Déverrouillez pour "
                "les consulter.", Urgence.NORMALE)

        if not self._doit_alerter(fenetre, peer.peer_id, conversation_ouverte):
            return False
        if self._regroupe(peer.peer_id):
            return False

        corps = texte if self.politique.contenu_visible else "Nouveau message"
        if len(corps) > 140:
            corps = corps[:137] + "…"
        return self.notifier(peer.label, corps, Urgence.NORMALE, peer.peer_id)

    def message_groupe(self, fenetre, peer, groupe, texte: str,
                       conversation_ouverte: str | None,
                       verrouille: bool) -> bool:
        if verrouille or not self.politique.groupes:
            if verrouille:
                cle = f"[{groupe.name}]"
                self.attente.expediteurs[cle] = (
                    self.attente.expediteurs.get(cle, 0) + 1)
            return False
        if not self._doit_alerter(fenetre, groupe.group_id, conversation_ouverte):
            return False
        if self._regroupe(groupe.group_id):
            return False
        corps = (f"{peer.label} : {texte}" if self.politique.contenu_visible
                 else f"Nouveau message de {peer.label}")
        if len(corps) > 140:
            corps = corps[:137] + "…"
        return self.notifier(f"Groupe {groupe.name}", corps, Urgence.NORMALE)

    def appel_entrant(self, fenetre, peer, video: bool, verrouille: bool) -> bool:
        """
        Un appel entrant est toujours signalé, fenêtre active ou non.

        C'est le seul événement qui ne souffre pas d'attente : une sonnerie
        manquée est un appel perdu, là qu'un message manqué se rattrape.

        L'appel est consigné avant toute tentative d'affichage : sans zone de
        notification, il figurerait tout de même au relevé de déverrouillage.
        """
        if verrouille:
            self.attente.appels.append(peer.label)
            return self.notifier(
                "NKUL — appel entrant",
                "Quelqu'un vous appelle. Déverrouillez pour répondre.",
                Urgence.HAUTE)
        return self.notifier(
            f"{peer.label} vous appelle",
            "Appel vidéo" if video else "Appel audio",
            Urgence.HAUTE, peer.peer_id)

    def appel_manque(self, fenetre, peer, video: bool, verrouille: bool) -> bool:
        """Un appel est resté sans réponse : il ne doit pas passer inaperçu."""
        if verrouille:
            self.attente.appels.append(peer.label)
            return self.notifier("NKUL — appel manqué", "Déverrouillez pour voir qui a appelé.",
                                 Urgence.NORMALE)
        return self.notifier(f"Appel {'vidéo ' if video else ''}manqué",
                             f"{peer.label} a essayé de vous joindre.", Urgence.NORMALE,
                             peer.peer_id)

    def transfert_propose(self, fenetre, peer, nom_fichier: str,
                          verrouille: bool) -> bool:
        if verrouille or not self.politique.transferts:
            return False
        if not self._doit_alerter(fenetre, peer.peer_id, None):
            return False
        return self.notifier(f"{peer.label} vous propose un fichier",
                             nom_fichier, Urgence.NORMALE, peer.peer_id)

    def incident_securite(self, titre: str, detail: str) -> bool:
        """Un incident de sécurité est signalé quoi qu'il arrive."""
        return self.notifier(f"NKUL — {titre}", detail, Urgence.HAUTE, forcer=True)

    # --------------------------------------------------- déverrouillage

    def releve_attente(self) -> str | None:
        """
        Relevé de ce qui est arrivé pendant le verrouillage.

        Sans lui, l'utilisateur retrouve son poste sans savoir qu'il s'est passé
        quelque chose : les messages sont bien là, mais rien ne les signale.
        """
        if not self.attente.expediteurs and not self.attente.appels:
            return None

        morceaux = []
        if self.attente.expediteurs:
            details = ", ".join(
                f"{nom} ({nombre})" if nombre > 1 else nom
                for nom, nombre in sorted(self.attente.expediteurs.items()))
            morceaux.append(f"{self.attente.total} message(s) — {details}")
        if self.attente.appels:
            manques = ", ".join(sorted(set(self.attente.appels)))
            morceaux.append(f"{len(self.attente.appels)} appel(s) manqué(s) — "
                            f"{manques}")
        self.attente.vider()
        return " · ".join(morceaux)

    def fermer(self) -> None:
        if self.tray is not None:
            self.tray.hide()
            self.tray = None
