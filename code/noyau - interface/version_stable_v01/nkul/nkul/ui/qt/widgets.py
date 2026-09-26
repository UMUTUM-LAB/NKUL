"""
ui/qt/widgets.py — Composants de l'interface.

Trois partis pris.

D'abord, chaque pair est toujours accompagné de son sceau et de son état de
confiance : l'interface ne laisse jamais croire qu'une conversation est sûre
alors que l'empreinte n'a pas été vérifiée.

Ensuite, un message non délivré reste visiblement en attente plutôt que de
disparaître dans une file invisible. Sur un réseau intermittent, savoir ce qui
est parti et ce qui attend est l'information la plus utile.

Enfin, la console intégrée expose les cinquante-cinq commandes du registre
existant. L'interface graphique découvre les usages courants ; la console reste
accessible pour tout le reste, sans duplication de code.
"""

from __future__ import annotations

import time

from PyQt5.QtCore import QSize, Qt, QTimer, pyqtSignal
from PyQt5.QtGui import QFont, QTextCursor
from PyQt5.QtWidgets import (
    QFrame, QHBoxLayout, QLabel, QLineEdit, QListWidget, QListWidgetItem,
    QPlainTextEdit, QPushButton, QScrollArea, QSizePolicy, QTextEdit,
    QVBoxLayout, QWidget,
)

from .seal import SealWidget
from .theme import style_button, C, mono_font, trust_color, trust_hint, ui_font


# ============================================================ liste des pairs

class PeerRow(QWidget):
    """Ligne de la liste : sceau, nom, état, indicateur de messages non lus."""

    def __init__(self, peer, unread: int = 0, parent=None) -> None:
        super().__init__(parent)
        self.peer_id = peer.peer_id
        self.setStyleSheet("background: transparent;")
        layout = QHBoxLayout(self)
        layout.setContentsMargins(12, 9, 12, 9)
        layout.setSpacing(11)

        self.seal = SealWidget(peer.peer_id, 34, peer.state())
        layout.addWidget(self.seal, 0, Qt.AlignVCenter)

        column = QVBoxLayout()
        column.setSpacing(2)
        self.name = QLabel(peer.label)
        self.name.setFont(ui_font(10, QFont.DemiBold))
        self.name.setStyleSheet("background: transparent;")
        column.addWidget(self.name)

        self.state = QLabel(peer.state())
        self.state.setFont(mono_font(8))
        self.state.setStyleSheet(
            f"color: {trust_color(peer.state())}; background: transparent;")
        self.state.setToolTip(trust_hint(peer.state()))
        column.addWidget(self.state)
        layout.addLayout(column, 1)

        self.badge = QLabel()
        self.badge.setFont(mono_font(8, QFont.Bold))
        self.badge.setAlignment(Qt.AlignCenter)
        self.badge.setFixedSize(22, 18)
        layout.addWidget(self.badge, 0, Qt.AlignVCenter)
        self.set_unread(unread)

    def set_unread(self, count: int) -> None:
        if count > 0:
            self.badge.setText(str(min(count, 99)))
            self.badge.setStyleSheet(
                f"background: {C['petrol']}; color: {C['white']}; border-radius: 9px;")
        else:
            self.badge.setText("")
            self.badge.setStyleSheet("background: transparent;")

    def refresh(self, peer, unread: int = 0) -> None:
        self.name.setText(peer.label)
        self.state.setText(peer.state())
        self.state.setStyleSheet(
            f"color: {trust_color(peer.state())}; background: transparent;")
        self.state.setToolTip(trust_hint(peer.state()))
        self.seal.set_state(peer.state())
        self.set_unread(unread)


class GroupRow(QWidget):
    """Ligne de groupe : le sceau est dérivé de l'identifiant du groupe."""

    def __init__(self, group, is_founder: bool, parent=None) -> None:
        super().__init__(parent)
        self.group_id = group.group_id
        self.setStyleSheet("background: transparent;")
        layout = QHBoxLayout(self)
        layout.setContentsMargins(12, 9, 12, 9)
        layout.setSpacing(11)

        self.seal = SealWidget(group.group_id, 34, "approuvé")
        layout.addWidget(self.seal, 0, Qt.AlignVCenter)

        column = QVBoxLayout()
        column.setSpacing(2)
        name = QLabel(group.name)
        name.setFont(ui_font(10, QFont.DemiBold))
        name.setStyleSheet("background: transparent;")
        column.addWidget(name)

        role = "fondateur" if is_founder else "membre"
        detail = QLabel(f"{len(group.members)} membres · {role}")
        detail.setFont(mono_font(8))
        detail.setStyleSheet(f"color: {C['slate']}; background: transparent;")
        column.addWidget(detail)
        layout.addLayout(column, 1)


# Nombre de lignes rendues d'emblée, puis ajoutées à chaque défilement. Trop
# petit, le chargement se remarque ; trop grand, l'ouverture se fige. Soixante
# remplit largement une fenêtre sans peser.
PAGE_AFFICHAGE = 60


class PeerList(QListWidget):
    """
    Liste sélectionnable de pairs ou de groupes, filtrable et chargée au fil du
    défilement.

    Construire un millier de lignes d'un coup fige l'interface plusieurs
    secondes. La liste n'en rend donc qu'une page, et complète à mesure que
    l'utilisateur descend — sans plafond : tout reste atteignable.
    """

    selected = pyqtSignal(str, str)   # (type, identifiant)
    counts = pyqtSignal(int, int)     # (rendus, total retenu par le filtre)

    def __init__(self, kind: str = "peer", parent=None) -> None:
        super().__init__(parent)
        self.kind = kind
        self.filtre = ""
        self.page = PAGE_AFFICHAGE
        self._rows: dict[str, QWidget] = {}
        self._source: list = []       # ensemble filtré, ordonné
        self._unread: dict[str, int] = {}
        self._rendus = 0
        self.setSelectionMode(QListWidget.SingleSelection)
        self.setVerticalScrollMode(QListWidget.ScrollPerPixel)
        self.setUniformItemSizes(False)
        self.itemClicked.connect(self._on_click)
        self.verticalScrollBar().valueChanged.connect(self._peut_etendre)

    def _on_click(self, item: QListWidgetItem) -> None:
        self.selected.emit(self.kind, item.data(Qt.UserRole))

    def _correspond(self, peer) -> bool:
        """Le pair satisfait-il le filtre de recherche courant ?"""
        if not self.filtre:
            return True
        motif = self.filtre.lower()
        return (motif in (peer.alias or "").lower()
                or motif in peer.peer_id.lower()
                or motif in (peer.endpoint or "").lower())

    # ------------------------------------------------------------ rendu pairs

    def sync_peers(self, peers, unread: dict[str, int]) -> None:
        """
        Met la liste à jour.

        Lorsque l'ensemble affiché n'a pas changé — le cas de très loin le plus
        fréquent, puisque la liste se rafraîchit à chaque réponse de présence —
        seules les lignes existantes sont actualisées. Une reconstruction
        complète ferait sauter le défilement sous les yeux de l'utilisateur et
        annulerait les pages déjà chargées.
        """
        self._unread = unread
        retenus = [p for p in peers if self._correspond(p)]

        courant = self.current_id()
        if courant and all(p.peer_id != courant for p in retenus):
            selectionne = next((p for p in peers if p.peer_id == courant), None)
            if selectionne is not None:
                retenus.insert(0, selectionne)  # ne jamais masquer la conversation ouverte

        rendus = [p.peer_id for p in retenus[:max(self._rendus, self.page)]]
        inchange = rendus == list(self._rows)

        if inchange:
            for peer in retenus[:len(rendus)]:
                ligne = self._rows.get(peer.peer_id)
                if ligne is not None:
                    ligne.refresh(peer, unread.get(peer.peer_id, 0))
            self._source = retenus
            self.counts.emit(self._rendus, len(retenus))
            return

        position = self.verticalScrollBar().value()
        self._source = retenus
        self.clear()
        self._rows.clear()
        self._rendus = 0
        self._etendre(max(self._rendus, min(len(rendus) or self.page, self.page))
                      if not rendus else len(rendus))
        if courant:
            self.select(courant)
        self.verticalScrollBar().setValue(position)

    def _etendre(self, combien: int | None = None) -> None:
        """Rend la tranche suivante de la liste filtrée."""
        combien = combien or self.page
        tranche = self._source[self._rendus:self._rendus + combien]
        for peer in tranche:
            ligne = PeerRow(peer, self._unread.get(peer.peer_id, 0))
            item = QListWidgetItem(self)
            item.setSizeHint(QSize(0, ligne.sizeHint().height()))
            item.setData(Qt.UserRole, peer.peer_id)
            self.addItem(item)
            self.setItemWidget(item, ligne)
            self._rows[peer.peer_id] = ligne
        self._rendus += len(tranche)
        self.counts.emit(self._rendus, len(self._source))

    def _peut_etendre(self, valeur: int) -> None:
        """Charge la suite lorsque le défilement approche du bas."""
        barre = self.verticalScrollBar()
        if self._rendus >= len(self._source):
            return
        if barre.maximum() - valeur <= barre.pageStep():
            self._etendre()

    def charger_tout(self) -> int:
        """Rend l'intégralité de la liste filtrée, sur demande explicite."""
        while self._rendus < len(self._source):
            self._etendre(200)
        return self._rendus

    def sync_groups(self, groups, own_id: str) -> None:
        current = self.current_id()
        self.clear()
        self._rows.clear()
        self._rendus = 0
        for group in groups:
            row = GroupRow(group, group.founder == own_id)
            item = QListWidgetItem(self)
            item.setSizeHint(QSize(0, row.sizeHint().height()))
            item.setData(Qt.UserRole, group.group_id)
            self.addItem(item)
            self.setItemWidget(item, row)
            self._rows[group.group_id] = row
            if group.group_id == current:
                self.setCurrentItem(item)

    def current_id(self) -> str | None:
        item = self.currentItem()
        return item.data(Qt.UserRole) if item else None

    def select(self, identifier: str) -> None:
        for index in range(self.count()):
            item = self.item(index)
            if item.data(Qt.UserRole) == identifier:
                self.setCurrentItem(item)
                return


# =========================================================== fil de discussion

class MessageBubble(QWidget):
    """
    Un message. Les sortants sont teintés et alignés à droite ; les entrants
    portent un filet vertical à la couleur de confiance de leur émetteur, ce qui
    rappelle en permanence le statut du correspondant.

    Le filet est un widget distinct plutôt qu'une bordure : dans Qt, une bordure
    partielle combinée à un rayon d'arrondi produit des artefacts de tracé.
    """

    def __init__(self, text: str, outgoing: bool, timestamp: int,
                 author: str | None = None, delivered: bool = True,
                 state: str = "approuvé", parent=None) -> None:
        super().__init__(parent)
        self.setSizePolicy(QSizePolicy.Preferred, QSizePolicy.Maximum)

        shell = QHBoxLayout(self)
        shell.setContentsMargins(0, 0, 0, 0)
        shell.setSpacing(0)

        rule = QFrame()
        rule.setFixedWidth(3)
        accent = C["petrol"] if outgoing else trust_color(state)
        rule.setStyleSheet(f"QFrame {{ background: {accent}; border: none; }}")

        body = QFrame()
        body.setStyleSheet(
            f"QFrame {{ background: {C['petrolSoft'] if outgoing else C['white']};"
            f" border: none; }}")

        layout = QVBoxLayout(body)
        layout.setContentsMargins(13, 9, 13, 9)
        layout.setSpacing(4)

        if author and not outgoing:
            head = QLabel(author)
            head.setFont(ui_font(9, QFont.DemiBold))
            head.setStyleSheet(f"color: {trust_color(state)}; background: transparent;")
            layout.addWidget(head)

        content = QLabel(text)
        content.setWordWrap(True)
        content.setTextInteractionFlags(Qt.TextSelectableByMouse)
        content.setFont(ui_font(10))
        content.setStyleSheet(f"color: {C['ink']}; background: transparent;")
        layout.addWidget(content)

        clock = time.strftime("%H:%M", time.localtime(timestamp))
        mark = clock if delivered or not outgoing else f"{clock} · en attente"
        foot = QLabel(mark)
        foot.setFont(mono_font(7))
        foot.setStyleSheet(
            f"color: {C['pending'] if (outgoing and not delivered) else C['mute']};"
            " background: transparent;")
        foot.setAlignment(Qt.AlignRight if outgoing else Qt.AlignLeft)
        layout.addWidget(foot)

        if outgoing:
            shell.addWidget(body, 1)
            shell.addWidget(rule)
        else:
            shell.addWidget(rule)
            shell.addWidget(body, 1)


class MediaBubble(QFrame):
    """
    Un fichier proposé ou reçu.

    Pour une image, la vignette transmise avec l'offre est affichée : le
    destinataire voit ce qu'on lui propose avant d'accepter des mégaoctets.
    Pour tout le reste, le type et la taille suffisent à décider.
    """

    action = pyqtSignal(str, str)   # (action, identifiant de transfert)

    def __init__(self, transfer, outgoing: bool, parent=None) -> None:
        super().__init__(parent)
        from ...core.transfer.manager import ACCEPTE, COMPLET, OFFERT
        from ...core.transfer.media import family, human_size

        self.transfer = transfer
        manifest = transfer.manifest
        self.setObjectName("MediaBubble")
        self.setStyleSheet(
            f"#MediaBubble {{ background: {C['petrolSoft'] if outgoing else C['white']};"
            f" border: 1px solid {C['line']}; border-radius: 4px; }}")

        layout = QVBoxLayout(self)
        layout.setContentsMargins(12, 10, 12, 10)
        layout.setSpacing(7)

        if manifest.thumbnail:
            from PyQt5.QtGui import QPixmap
            image = QPixmap()
            if image.loadFromData(manifest.thumbnail):
                vue = QLabel()
                vue.setPixmap(image.scaled(240, 240, Qt.KeepAspectRatio,
                                           Qt.SmoothTransformation))
                vue.setStyleSheet("background: transparent; border: none;")
                layout.addWidget(vue)

        titre = QLabel(manifest.name)
        titre.setFont(ui_font(10, QFont.DemiBold))
        titre.setWordWrap(True)
        titre.setStyleSheet(f"color: {C['ink']}; background: transparent; border: none;")
        layout.addWidget(titre)

        detail = QLabel(f"{family(manifest.mime)} · {human_size(manifest.size)}")
        detail.setFont(mono_font(8))
        detail.setStyleSheet(f"color: {C['slate']}; background: transparent; border: none;")
        layout.addWidget(detail)

        if manifest.dangerous:
            garde = QLabel("⚠ Exécutable — n'ouvrez ce fichier que si vous avez "
                           "vérifié l'empreinte de son expéditeur.")
            garde.setWordWrap(True)
            garde.setFont(mono_font(8))
            garde.setStyleSheet(
                f"color: {C['danger']}; background: transparent; border: none;")
            layout.addWidget(garde)

        self.etat = QLabel()
        self.etat.setFont(mono_font(8))
        self.etat.setStyleSheet(f"background: transparent; border: none;")
        layout.addWidget(self.etat)

        self.boutons = QHBoxLayout()
        self.boutons.setSpacing(7)
        layout.addLayout(self.boutons)
        self.refresh()

    def refresh(self) -> None:
        from ...core.transfer.manager import ACCEPTE, COMPLET, ECHOUE, OFFERT, REFUSE

        while self.boutons.count():
            element = self.boutons.takeAt(0)
            # Le widget est retenu dans une variable : après setParent(None),
            # element.widget() ne le retourne plus, et un second appel échoue.
            widget = element.widget()
            if widget is not None:
                widget.setParent(None)
                widget.deleteLater()

        etat = self.transfer.state
        couleurs = {COMPLET: C["verified"], ECHOUE: C["danger"],
                    REFUSE: C["mute"], OFFERT: C["pending"], ACCEPTE: C["petrol"]}
        if etat == ACCEPTE:
            sens = "envoi" if self.transfer.direction == "out" else "réception"
            reste = self.transfer.eta()
            suffixe = f" · ~{reste:.0f} s" if reste and reste > 1 else ""
            self.etat.setText(f"{sens} {self.transfer.progress * 100:.0f} %{suffixe}")
        elif etat == COMPLET and self.transfer.path:
            self.etat.setText(f"enregistré · {self.transfer.path.name}")
        else:
            self.etat.setText(etat)
        self.etat.setStyleSheet(
            f"color: {couleurs.get(etat, C['slate'])}; background: transparent;"
            " border: none;")

        if etat == OFFERT and self.transfer.direction == "in":
            accepter = QPushButton("Accepter")
            style_button(accepter, "primary")
            accepter.setFont(ui_font(9))
            accepter.clicked.connect(
                lambda: self.action.emit("accept", self.transfer.transfer_id))
            refuser = QPushButton("Refuser")
            refuser.setFont(ui_font(9))
            refuser.clicked.connect(
                lambda: self.action.emit("reject", self.transfer.transfer_id))
            self.boutons.addWidget(accepter)
            self.boutons.addWidget(refuser)
            self.boutons.addStretch(1)
        elif etat == COMPLET and self.transfer.path:
            ouvrir = QPushButton("Ouvrir le dossier")
            ouvrir.setFont(ui_font(9))
            ouvrir.clicked.connect(
                lambda: self.action.emit("reveal", self.transfer.transfer_id))
            self.boutons.addWidget(ouvrir)
            self.boutons.addStretch(1)


class MessageView(QScrollArea):
    """Fil de conversation, défilant automatiquement vers le dernier message."""

    def __init__(self, parent=None) -> None:
        super().__init__(parent)
        self.setWidgetResizable(True)
        self.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)

        self._container = QWidget()
        self._container.setStyleSheet(f"background: {C['panel']};")
        self._layout = QVBoxLayout(self._container)
        self._layout.setContentsMargins(22, 18, 22, 18)
        self._layout.setSpacing(9)
        self._layout.addStretch(1)
        self.setWidget(self._container)

        # Suivi du bas de conversation.
        #
        # `scroll_to_end` lisait la position maximale AVANT que Qt n'ait
        # recalculé la hauteur du message ajouté : sur une longue conversation,
        # le défilement sautait donc à l'ancienne limite — souvent tout en
        # haut. On suit désormais l'agrandissement du contenu, et l'on ne colle
        # au bas que si l'utilisateur s'y trouvait : remonter pour relire n'est
        # plus interrompu par chaque nouveau message.
        self._colle_en_bas = True
        barre = self.verticalScrollBar()
        barre.rangeChanged.connect(self._sur_agrandissement)
        barre.valueChanged.connect(self._sur_defilement_manuel)

    def _au_bas(self) -> bool:
        barre = self.verticalScrollBar()
        return barre.maximum() - barre.value() <= max(4, barre.pageStep() // 4)

    def _sur_defilement_manuel(self, _valeur: int) -> None:
        self._colle_en_bas = self._au_bas()

    def _sur_agrandissement(self, _minimum: int, maximum: int) -> None:
        if self._colle_en_bas:
            self.verticalScrollBar().setValue(maximum)

    def clear(self) -> None:
        """
        Vide le fil.

        Le détachement du parent est indispensable : `deleteLater` est différé
        jusqu'au prochain tour de boucle, si bien que retirer un widget de la
        disposition sans le détacher le laisse peint par-dessus le contenu
        suivant. En changeant de conversation, les anciens messages restaient
        visibles sous les nouveaux.
        """
        while self._layout.count() > 1:
            item = self._layout.takeAt(0)
            widget = item.widget()
            if widget is not None:
                widget.setParent(None)
                widget.deleteLater()

    def add_message(self, text: str, outgoing: bool, timestamp: int,
                    author: str | None = None, delivered: bool = True,
                    state: str = "approuvé") -> None:
        bubble = MessageBubble(text, outgoing, timestamp, author, delivered, state)
        holder = QHBoxLayout()
        holder.setContentsMargins(0, 0, 0, 0)
        if outgoing:
            holder.addStretch(1)
            holder.addWidget(bubble, 4)
        else:
            holder.addWidget(bubble, 4)
            holder.addStretch(1)
        wrapper = QWidget()
        wrapper.setLayout(holder)
        wrapper.setStyleSheet("background: transparent;")
        self._layout.insertWidget(self._layout.count() - 1, wrapper)

    def add_media(self, transfer, outgoing: bool, on_action=None) -> "MediaBubble":
        """Insère une bulle de fichier et retourne le widget, pour l'actualiser."""
        bulle = MediaBubble(transfer, outgoing)
        if on_action is not None:
            bulle.action.connect(on_action)
        holder = QHBoxLayout()
        holder.setContentsMargins(0, 0, 0, 0)
        if outgoing:
            holder.addStretch(1)
            holder.addWidget(bulle, 4)
        else:
            holder.addWidget(bulle, 4)
            holder.addStretch(1)
        wrapper = QWidget()
        wrapper.setLayout(holder)
        wrapper.setStyleSheet("background: transparent;")
        self._layout.insertWidget(self._layout.count() - 1, wrapper)
        return bulle

    def add_notice(self, text: str) -> None:
        """Message système, centré et discret."""
        label = QLabel(text)
        label.setAlignment(Qt.AlignCenter)
        label.setWordWrap(True)
        label.setFont(mono_font(8))
        label.setStyleSheet(f"color: {C['slate']}; background: transparent; padding: 6px;")
        self._layout.insertWidget(self._layout.count() - 1, label)

    def scroll_to_end(self) -> None:
        """Colle au dernier message, une fois la mise en page recalculée."""
        self._colle_en_bas = True
        barre = self.verticalScrollBar()
        barre.setValue(barre.maximum())
        # La hauteur du message qu'on vient d'ajouter n'est pas encore connue :
        # on repasse après le prochain calcul de mise en page.
        QTimer.singleShot(0, lambda: barre.setValue(barre.maximum()))


class Composer(QWidget):
    """Zone de saisie. Entrée envoie, Maj+Entrée insère un retour à la ligne."""

    send = pyqtSignal(str)
    attach = pyqtSignal(str)

    def __init__(self, parent=None) -> None:
        super().__init__(parent)
        self.setAcceptDrops(True)
        self.setObjectName("ComposerBar")
        # Le sélecteur est indispensable : une règle sans sélecteur se propage
        # aux widgets enfants et écraserait le style du bouton d'envoi.
        self.setStyleSheet(
            f"#ComposerBar {{ background: {C['surface']};"
            f" border-top: 1px solid {C['line']}; }}")
        layout = QHBoxLayout(self)
        layout.setContentsMargins(16, 12, 16, 12)
        layout.setSpacing(10)

        self.clip = QPushButton("Joindre")
        self.clip.setFont(ui_font(9))
        self.clip.setFixedHeight(64)
        self.clip.setToolTip("Joindre un fichier ou une image — le glisser-déposer "
                             "fonctionne aussi")
        self.clip.clicked.connect(self._choose)
        layout.addWidget(self.clip)

        self.field = _SendOnEnter()
        self.field.setPlaceholderText("Écrire un message — Entrée pour envoyer")
        self.field.setFont(ui_font(10))
        self.field.setFixedHeight(64)
        self.field.submitted.connect(self._emit)
        layout.addWidget(self.field, 1)

        self.button = QPushButton("Envoyer")
        style_button(self.button, "primary")
        self.button.setFont(ui_font(10, QFont.DemiBold))
        self.button.setFixedHeight(64)
        self.button.setMinimumWidth(104)
        self.button.clicked.connect(self._emit)
        layout.addWidget(self.button)

    def _emit(self) -> None:
        text = self.field.toPlainText().strip()
        if text:
            self.field.clear()
            self.send.emit(text)

    def _choose(self) -> None:
        from PyQt5.QtWidgets import QFileDialog
        chemin, _ = QFileDialog.getOpenFileName(self, "Joindre un fichier")
        if chemin:
            self.attach.emit(chemin)

    def dragEnterEvent(self, event) -> None:  # noqa: N802 - API Qt
        if event.mimeData().hasUrls():
            event.acceptProposedAction()

    def dropEvent(self, event) -> None:  # noqa: N802 - API Qt
        for url in event.mimeData().urls():
            chemin = url.toLocalFile()
            if chemin:
                self.attach.emit(chemin)
        event.acceptProposedAction()

    def set_enabled(self, enabled: bool, reason: str = "") -> None:
        self.field.setEnabled(enabled)
        self.button.setEnabled(enabled)
        self.clip.setEnabled(enabled)
        self.field.setPlaceholderText(
            reason or "Écrire un message — Entrée pour envoyer")


class _SendOnEnter(QPlainTextEdit):
    submitted = pyqtSignal()

    def keyPressEvent(self, event) -> None:  # noqa: N802 - API Qt
        if event.key() in (Qt.Key_Return, Qt.Key_Enter) and not (
                event.modifiers() & Qt.ShiftModifier):
            self.submitted.emit()
            return
        super().keyPressEvent(event)


# ============================================================= console intégrée

class ConsolePanel(QWidget):
    """
    Console adossée au registre de commandes existant.

    Aucune commande n'est réimplémentée : l'interface graphique et la console
    partagent exactement la même surface d'appel, ce qui évite qu'elles divergent.
    """

    command = pyqtSignal(str)

    def __init__(self, parent=None) -> None:
        super().__init__(parent)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(16, 14, 16, 14)
        layout.setSpacing(10)

        intro = QLabel("Toutes les commandes du noyau. Tapez /help pour la liste.")
        intro.setFont(mono_font(8))
        intro.setStyleSheet(f"color: {C['slate']};")
        layout.addWidget(intro)

        self.output = QTextEdit()
        self.output.setObjectName("ConsoleOutput")
        self.output.setReadOnly(True)
        self.output.setFont(mono_font(9))
        layout.addWidget(self.output, 1)

        self.input = QLineEdit()
        self.input.setObjectName("ConsoleInput")
        self.input.setFont(mono_font(9))
        self.input.setPlaceholderText("/status")
        self.input.returnPressed.connect(self._submit)
        layout.addWidget(self.input)

        self._history: list[str] = []
        self._cursor = 0

    def _submit(self) -> None:
        line = self.input.text().strip()
        if not line:
            return
        self._history.append(line)
        self._cursor = len(self._history)
        self.input.clear()
        self.append(f"› {line}", C["petrolSoft"])
        self.command.emit(line)

    def keyPressEvent(self, event) -> None:  # noqa: N802 - API Qt
        if event.key() == Qt.Key_Up and self._history:
            self._cursor = max(0, self._cursor - 1)
            self.input.setText(self._history[self._cursor])
            return
        if event.key() == Qt.Key_Down and self._history:
            self._cursor = min(len(self._history), self._cursor + 1)
            self.input.setText("" if self._cursor >= len(self._history)
                               else self._history[self._cursor])
            return
        super().keyPressEvent(event)

    def append(self, text: str, colour: str = "#CFDBD8") -> None:
        safe = (text.replace("&", "&amp;").replace("<", "&lt;")
                    .replace(">", "&gt;").replace("\n", "<br>")
                    .replace("  ", "&nbsp;&nbsp;"))
        self.output.append(f'<span style="color:{colour}; white-space:pre">{safe}</span>')
        self.output.moveCursor(QTextCursor.End)


# ============================================================== barre d'état

class StatusStrip(QWidget):
    """Bandeau inférieur : état des services et compteurs."""

    def __init__(self, parent=None) -> None:
        super().__init__(parent)
        self.setObjectName("StatusStrip")
        self.setFixedHeight(30)
        layout = QHBoxLayout(self)
        layout.setContentsMargins(16, 0, 16, 0)
        layout.setSpacing(20)

        self.transport = self._label()
        self.dht = self._label()
        self.ipfs = self._label()
        self.tor = self._label()
        for widget in (self.transport, self.dht, self.ipfs, self.tor):
            layout.addWidget(widget)
        layout.addStretch(1)

        self.counters = self._label()
        layout.addWidget(self.counters)

    def _label(self) -> QLabel:
        label = QLabel()
        label.setFont(mono_font(8))
        return label

    @staticmethod
    def _dot(active: bool, warn: bool = False) -> str:
        if warn:
            return C["pending"]
        return C["verified"] if active else C["offline"]

    def update_status(self, status: dict) -> None:
        dht = status.get("dht", {})
        tor = status.get("tor", {})

        def mark(label: QLabel, text: str, colour: str, tip: str) -> None:
            label.setText(f"● {text}")
            label.setStyleSheet(f"color: {colour};")
            label.setToolTip(tip)

        mark(self.transport, f"transport {status.get('connexions', 0)}",
             self._dot(True), status.get("transport", ""))
        mark(self.dht,
             "dht amorcé" if dht.get("amorcé") else
             ("dht en écoute" if dht.get("écoute") else "dht inactif"),
             self._dot(dht.get("amorcé", False), dht.get("écoute") and not dht.get("amorcé")),
             "Annuaire distribué : résolution des pairs au-delà du réseau local")
        mark(self.ipfs, "ipfs" if status.get("ipfs") else "ipfs absent",
             self._dot(status.get("ipfs", False)),
             "Stockage distribué : messages différés et transfert de fichiers")
        if tor.get("actif"):
            mark(self.tor, "tor actif", self._dot(True),
                 tor.get("onion") or "Trafic routé par Tor")
        elif status.get("tor_demande"):
            # Demandé mais non obtenu : le signaler en ambre plutôt que de
            # laisser croire à un simple choix de l'utilisateur.
            mark(self.tor, "tor indisponible", self._dot(False, warn=True),
                 "Tor est demandé mais n'a pas pu être activé — "
                 "voir Configuration › Réglages › Réseau")
        else:
            mark(self.tor, "tor inactif", self._dot(False),
                 "Routage anonyme désactivé")

        stats = status.get("stats", {})
        self.counters.setText(
            f"{status.get('pairs_actifs', 0)} pairs · file {status.get('file_hors_ligne', 0)} "
            f"· rejets {stats.get('rejetés', 0)}")
        self.counters.setStyleSheet(f"color: {C['slate']};")


# =========================================================== retour à l'action

class Toast(QFrame):
    """
    Bandeau de confirmation éphémère.

    L'interface ne disait rien après un clic : lancer une recherche de pairs ou
    copier son identifiant ne produisait aucun signe visible, et l'utilisateur
    ne savait pas si son geste avait été pris en compte. Ce bandeau apparaît en
    bas de la fenêtre, avec une action facultative, et s'efface seul.
    """

    def __init__(self, parent=None) -> None:
        super().__init__(parent)
        self.setObjectName("Toast")
        self.setVisible(False)
        layout = QHBoxLayout(self)
        layout.setContentsMargins(16, 10, 12, 10)
        layout.setSpacing(12)

        self.message = QLabel()
        self.message.setFont(ui_font(10))
        self.message.setWordWrap(True)
        layout.addWidget(self.message, 1)

        self.action = QPushButton()
        self.action.setObjectName("ToastAction")
        self.action.setFont(ui_font(9))
        self.action.setCursor(Qt.PointingHandCursor)
        self.action.setVisible(False)
        layout.addWidget(self.action)

        self.fermer = QPushButton("✕")
        self.fermer.setObjectName("ToastAction")
        self.fermer.setFixedWidth(30)
        self.fermer.setCursor(Qt.PointingHandCursor)
        self.fermer.clicked.connect(self.hide)
        layout.addWidget(self.fermer)

        self._timer = QTimer(self)
        self._timer.setSingleShot(True)
        self._timer.timeout.connect(self.hide)

    def show_message(self, texte: str, duree_ms: int = 4000,
                     action: str = "", on_action=None) -> None:
        self.message.setText(texte)
        try:
            self.action.clicked.disconnect()
        except TypeError:
            pass
        if action and on_action is not None:
            self.action.setText(action)
            self.action.setVisible(True)
            self.action.clicked.connect(lambda: (self.hide(), on_action()))
        else:
            self.action.setVisible(False)
        self.setVisible(True)
        self.raise_()
        self._timer.stop()
        if duree_ms > 0:
            self._timer.start(duree_ms)


class PeerFilter(QWidget):
    """
    Champ de recherche au-dessus de la liste des correspondants.

    Indispensable dès quelques dizaines de nœuds : parcourir une liste à la
    souris cesse d'être praticable bien avant la centaine.
    """

    changed = pyqtSignal(str)

    def __init__(self, parent=None) -> None:
        super().__init__(parent)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(10, 0, 10, 8)
        layout.setSpacing(4)

        self.champ = QLineEdit()
        self.champ.setPlaceholderText("Rechercher un correspondant…")
        self.champ.setFont(ui_font(9))
        self.champ.setClearButtonEnabled(True)
        self.champ.textChanged.connect(self.changed.emit)
        layout.addWidget(self.champ)

        self.compte = QLabel()
        self.compte.setFont(mono_font(7))
        self.compte.setStyleSheet(f"color: {C['mute']}; background: transparent;")
        self.compte.setVisible(False)

        ligne = QHBoxLayout()
        ligne.setContentsMargins(0, 0, 0, 0)
        ligne.setSpacing(8)
        ligne.addWidget(self.compte)
        ligne.addStretch(1)
        self.tout = QPushButton("Tout charger")
        self.tout.setFont(mono_font(7))
        self.tout.setCursor(Qt.PointingHandCursor)
        self.tout.setFlat(True)
        self.tout.setStyleSheet(
            f"QPushButton {{ background: transparent; border: none;"
            f" color: {C['petrol']}; padding: 0; text-decoration: underline; }}")
        self.tout.setVisible(False)
        ligne.addWidget(self.tout)
        layout.addLayout(ligne)

    def set_counts(self, affiches: int, total: int) -> None:
        if total > affiches:
            self.compte.setText(
                f"{affiches} sur {total} — faites défiler pour la suite")
            self.compte.setVisible(True)
            self.tout.setVisible(True)
        elif total:
            self.compte.setText(f"{total} correspondant(s)")
            self.compte.setVisible(True)
            self.tout.setVisible(False)
        else:
            self.compte.setVisible(False)
            self.tout.setVisible(False)
