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

import re
import time

from PyQt5.QtCore import QSize, Qt, QTimer, pyqtSignal
from PyQt5.QtGui import QFont, QTextCursor
from PyQt5.QtWidgets import (
    QFrame, QHBoxLayout, QLabel, QLineEdit, QListWidget, QListWidgetItem,
    QPlainTextEdit, QPushButton, QScrollArea, QSizePolicy, QTextEdit,
    QVBoxLayout, QWidget,
)

from .seal import SealWidget

COUPURE = "\u200b"      # espace de largeur nulle : point de passage à la ligne


def coupable(texte: str, longueur: int = 22) -> str:
    """
    Rend un texte coupable partout où un mot est trop long pour la largeur.

    Un QLabel ne coupe qu'aux espaces : un lien de partage, une empreinte ou
    une adresse — d'un seul tenant — imposaient leur largeur à toute la
    conversation, qui ne se laissait plus rétrécir (largeur minimale mesurée :
    plus de 1 000 pixels pour un lien). On insère des points de coupure
    invisibles dans les seuls mots trop longs ; ils sont retirés à la copie.
    """
    def couper(mot: re.Match) -> str:
        brut = mot.group(0)
        morceaux, courant = [], ""
        for caractere in brut:
            courant += caractere
            if caractere in "?&=/;@:,.-_" or len(courant) >= 12:
                morceaux.append(courant)
                courant = ""
        if courant:
            morceaux.append(courant)
        return COUPURE.join(morceaux)

    return re.sub(r"\S{%d,}" % longueur, couper, texte)


def sans_coupure(texte: str) -> str:
    return texte.replace(COUPURE, "")


class TexteCoupable(QLabel):
    """QLabel de texte brut, coupable partout, dont la copie rend le texte exact."""

    _nkul_brut = True                 # contenu d'un message : jamais traduit

    def __init__(self, texte: str, parent=None) -> None:
        super().__init__(coupable(texte), parent)
        self.texte_original = texte
        self.setTextFormat(Qt.PlainText)
        self.setWordWrap(True)
        self.setTextInteractionFlags(Qt.TextSelectableByMouse)
        self.setContextMenuPolicy(Qt.CustomContextMenu)
        self.customContextMenuRequested.connect(self._menu)
        self.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Preferred)
        self.setMinimumWidth(80)

    def _copier(self, tout: bool = False) -> None:
        from PyQt5.QtWidgets import QApplication
        choisi = "" if tout else self.selectedText()
        QApplication.clipboard().setText(sans_coupure(choisi) if choisi else self.texte_original)

    def keyPressEvent(self, evenement) -> None:
        from PyQt5.QtGui import QKeySequence
        if evenement.matches(QKeySequence.Copy):
            self._copier()
            return
        super().keyPressEvent(evenement)

    def _menu(self, position) -> None:
        from PyQt5.QtWidgets import QMenu
        menu = QMenu(self)
        if self.hasSelectedText():
            menu.addAction("Copier la sélection", self._copier)
        menu.addAction("Copier le message", lambda: self._copier(tout=True))
        extra = getattr(self, "menu_extra", None)
        if extra is not None:
            menu.addSeparator()
            extra(menu)
        menu.popup(self.mapToGlobal(position))
from .theme import style_button, C, mono_font, trust_color, trust_hint, ui_font


class TexteElide(QLabel):
    """Une ligne qui se termine par « … » quand la place manque, au lieu d'être coupée net."""

    def __init__(self, texte: str = "", parent=None) -> None:
        super().__init__(texte, parent)
        self.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Preferred)
        self.setMinimumWidth(40)

    def paintEvent(self, evenement) -> None:     # noqa: N802 - API Qt
        from PyQt5.QtGui import QPainter
        peintre = QPainter(self)
        peintre.setFont(self.font())
        peintre.setPen(self.palette().color(self.foregroundRole()))
        zone = self.contentsRect()
        texte = self.fontMetrics().elidedText(self.text(), Qt.ElideRight, zone.width())
        peintre.drawText(zone, int(Qt.AlignLeft | Qt.AlignVCenter), texte)
        peintre.end()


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
        self.name._nkul_brut = True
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
        name._nkul_brut = True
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

def horodatage(ts: float) -> str:
    """
    Date ET heure, sous chaque message (rapport du 06/11 : « on ne met que
    l'heure, ajouter la date — pour tous les types de messages, et les
    appels »). Format court et sans ambiguïté : 06/11/2026 14:05.
    """
    return time.strftime("%d/%m/%Y %H:%M", time.localtime(ts))


# Largeur maximale d'une bulle, en part de la largeur du fil : celle d'avant
# 17.16 (4/5), désormais un PLAFOND — une bulle n'est plus large que son texte.
LARGEUR_MAX_BULLE = 0.8
RAYON_BULLE = 14


def style_bulle(objet: str, sortant: bool) -> str:
    """
    Coins arrondis, sauf celui d'où « part » la bulle (en haut, côté auteur) :
    on lit d'un coup d'œil qui parle, sans flèche à dessiner.
    """
    fond = C["petrolSoft"] if sortant else C["field"]
    bord = C["petrolSoft"] if sortant else C["lineSoft"]
    coin = "right" if sortant else "left"
    return (f"#{objet} {{ background: {fond}; border: 1px solid {bord};"
            f" border-radius: {RAYON_BULLE}px; border-top-{coin}-radius: 4px; }}")


class _Voile(QWidget):
    """
    Couvre une ligne du fil en mode sélection : un clic la coche ou la
    décoche (au lieu d'ouvrir la photo ou de sélectionner le texte), et une
    teinte montre ce qui est choisi.
    """

    def __init__(self, rangee, sur_clic) -> None:
        super().__init__(rangee)
        self.choisi = False
        self._sur_clic = sur_clic
        self.setCursor(Qt.PointingHandCursor)
        self.hide()

    def paintEvent(self, _evenement) -> None:   # noqa: N802 - API Qt
        if self.choisi:
            from PyQt5.QtGui import QColor, QPainter
            peintre = QPainter(self)
            peintre.fillRect(self.rect(), QColor(30, 140, 130, 70))
            peintre.end()

    def mousePressEvent(self, evenement) -> None:  # noqa: N802 - API Qt
        if evenement.button() == Qt.LeftButton:
            self._sur_clic()
        evenement.accept()


class Rangee(QWidget):
    """
    Une ligne du fil : la bulle, calée à droite (envoyée) ou à gauche (reçue).

    La bulle prend la largeur de son contenu — « un bonjour dans un conteneur
    qui remplit toute la longueur, c'est trop » (27/11) — sans dépasser
    LARGEUR_MAX_BULLE du fil ; au-delà, le texte passe à la ligne.
    """

    def __init__(self, bulle, sortant: bool, parent=None) -> None:
        super().__init__(parent)
        self.bulle = bulle
        self.setStyleSheet("background: transparent;")
        disposition = QHBoxLayout(self)
        disposition.setContentsMargins(0, 0, 0, 0)
        disposition.setSpacing(0)
        if sortant:
            disposition.addStretch(1)
        disposition.addWidget(bulle)
        if not sortant:
            disposition.addStretch(1)
        bulle._rangee = self
        bulle.setFixedWidth(min(bulle.largeur_ideale(), 460))

    def ajuster(self) -> None:
        largeur = self.width()
        if largeur <= 0:
            return
        plafond = max(180, int(largeur * LARGEUR_MAX_BULLE))
        cible = max(120, min(plafond, self.bulle.largeur_ideale()))
        if self.bulle.width() != cible or self.bulle.minimumWidth() != cible:
            self.bulle.setFixedWidth(cible)

    def resizeEvent(self, evenement) -> None:     # noqa: N802 - API Qt
        super().resizeEvent(evenement)
        self.ajuster()
        voile = getattr(self, "voile", None)
        if voile is not None:
            voile.setGeometry(self.rect())


class MessageBubble(QWidget):
    """
    Un message. Les sortants sont teintés et calés à droite ; les entrants
    portent, à gauche du texte, un filet à la couleur de confiance de leur
    émetteur : le statut du correspondant reste sous les yeux.

    Le filet est un widget distinct, à l'intérieur de la bulle, plutôt qu'une
    bordure : dans Qt, une bordure partielle combinée à un arrondi se trace mal.
    """

    # Rappel posé par la fenêtre principale : ouvre un lien de partage.
    sur_lien_partage = None

    def __init__(self, text: str, outgoing: bool, timestamp: int,
                 author: str | None = None, delivered: bool = True,
                 state: str = "approuvé", parent=None, lu: bool = False,
                 expire_a: int = 0) -> None:
        super().__init__(parent)
        self.setSizePolicy(QSizePolicy.Preferred, QSizePolicy.Maximum)
        self._texte = text
        self._rangee = None

        shell = QHBoxLayout(self)
        shell.setContentsMargins(0, 0, 0, 0)
        shell.setSpacing(0)

        body = QFrame()
        body.setObjectName("Bulle")
        body.setStyleSheet(style_bulle("Bulle", outgoing))
        shell.addWidget(body, 1)
        rangee = QHBoxLayout(body)
        rangee.setContentsMargins(12 if outgoing else 9, 8, 12, 6)
        rangee.setSpacing(9)
        self._marges = rangee.contentsMargins().left() + rangee.contentsMargins().right() + 2
        if not outgoing:
            rule = QFrame()
            rule.setFixedWidth(3)
            rule.setStyleSheet(f"QFrame {{ background: {trust_color(state)}; border: none;"
                               " border-radius: 1px; }")
            rule.setToolTip(trust_hint(state))
            rangee.addWidget(rule)
            self._marges += 3 + rangee.spacing()

        layout = QVBoxLayout()
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(3)
        rangee.addLayout(layout, 1)
        self._mesures: list = []           # (police, texte) dont la largeur compte

        if author and not outgoing:
            head = QLabel(author)
            head._nkul_brut = True
            head.setFont(ui_font(9, QFont.DemiBold))
            head.setStyleSheet(f"color: {trust_color(state)}; background: transparent;")
            layout.addWidget(head)
            self._mesures.append((head.font(), author))

        # Texte BRUT, toujours. Laissé en détection automatique, Qt interprétait
        # comme du HTML tout message qui en avait l'air : un correspondant
        # pouvait y glisser mise en forme, images ou liens trompeurs.
        # Coupable partout : un long lien suit la largeur de la fenêtre.
        content = TexteCoupable(text)
        content.setFont(ui_font(10))
        content.setStyleSheet(f"color: {C['ink']}; background: transparent;")
        content.setMinimumWidth(40)
        layout.addWidget(content)
        self.contenu = content
        self._mesures.append((content.font(), text))

        # Lien de partage : un vrai bouton plutôt qu'un lien cliquable dans le
        # texte, dont la cible réelle serait invisible.
        self._minimum = 0
        ouvrir = MessageBubble.sur_lien_partage
        if ouvrir is not None and "nkul:partage?" in text:
            from ...core.transfer.essaim import Lien, PartageError
            try:
                lien = Lien.lire(text)
            except PartageError:
                lien = None
            if lien is not None:
                from ...core.transfer.media import human_size
                nom = lien.nom or "fichier partagé"
                fiche = TexteCoupable(f"📎 {nom}" + (f"  ·  {human_size(lien.taille)}"
                                                    if lien.taille else ""))
                fiche.setFont(ui_font(9, QFont.DemiBold))
                fiche.setStyleSheet(f"color: {C['accentText']}; background: transparent;")
                layout.addWidget(fiche)
                bouton = QPushButton("⬇  Télécharger")
                bouton.setToolTip(f"Télécharger « {nom} » depuis toutes ses sources")
                bouton.setMinimumWidth(60)
                bouton.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Fixed)
                bouton.setCursor(Qt.PointingHandCursor)
                bouton.setFont(ui_font(9, QFont.DemiBold))
                bouton.clicked.connect(lambda _=False, t=lien.texte(): ouvrir(t))
                layout.addWidget(bouton)
                self._minimum = 260

        self._horodatage, self._sortant, self._expire_a = timestamp, outgoing, expire_a
        foot = QLabel()
        foot.setFont(mono_font(7))
        foot.setAlignment(Qt.AlignRight)
        self.pied = foot
        self.maj_statut(delivered=delivered, lu=lu)
        layout.addWidget(foot)

    def largeur_ideale(self) -> int:
        """Largeur du contenu sur une ligne (la plus longue), marges comprises."""
        from PyQt5.QtGui import QFontMetrics
        large = 0
        for police, texte in self._mesures + [(self.pied.font(), self.pied.text())]:
            mesure = QFontMetrics(police)
            for ligne in (texte or " ").split("\n"):
                large = max(large, mesure.horizontalAdvance(ligne))
        return max(self._minimum, large + self._marges + 6)

    def maj_statut(self, delivered: bool | None = None, lu: bool | None = None) -> None:
        """
        Met à jour « ✓ remis / ✓✓ lu » SUR PLACE (17.14). Un accusé de lecture
        faisait reconstruire toute la conversation (≈ 0,2 s, bien plus sur un
        poste modeste) : la principale cause des ralentissements signalés.
        """
        if delivered is not None:
            self._remis = delivered
        if lu is not None:
            self._lu = lu
        remis, lu_ = getattr(self, "_remis", True), getattr(self, "_lu", False)
        clock = horodatage(self._horodatage)
        if self._sortant:
            # ✓ remis · ✓✓ lu — comme on l'attend d'une messagerie.
            mark = f"{clock} · ✓✓ lu" if lu_ else (f"{clock} · ✓" if remis
                                                    else f"{clock} · en attente")
        else:
            mark = clock
        if self._expire_a:
            reste = max(0, self._expire_a - int(time.time()))
            mark += " · ⏳ " + (f"{reste // 86400} j" if reste >= 86400 else
                                f"{reste // 3600} h" if reste >= 3600 else f"{max(1, reste // 60)} min")
        self.pied.setText(mark)
        self.pied.setStyleSheet(
            f"color: {C['pending'] if (self._sortant and not remis) else C['mute']};"
            " background: transparent;")
        if getattr(self, "_rangee", None) is not None:
            self._rangee.ajuster()          # « ✓✓ lu » est plus long que « ✓ »


class MediaBubble(QFrame):
    """
    Un fichier proposé ou reçu.

    Pour une image, la vignette transmise avec l'offre est affichée : le
    destinataire voit ce qu'on lui propose avant d'accepter des mégaoctets.
    Pour tout le reste, le type et la taille suffisent à décider.
    """

    action = pyqtSignal(str, str)   # (action, identifiant de transfert)

    def __init__(self, transfer, outgoing: bool, parent=None) -> None:
        self.sortant = outgoing
        super().__init__(parent)
        from ...core.transfer.manager import ACCEPTE, COMPLET, OFFERT
        from ...core.transfer.media import family, human_size

        self.transfer = transfer
        self._genre: str | None = None          # type affichable, déduit du contenu reçu
        manifest = transfer.manifest
        self.setObjectName("MediaBubble")
        self.setStyleSheet(style_bulle("MediaBubble", outgoing))
        self._rangee = None

        layout = QVBoxLayout(self)
        layout.setContentsMargins(12, 10, 12, 8)
        layout.setSpacing(7)

        if manifest.thumbnail:
            from PyQt5.QtGui import QPixmap
            image = QPixmap()
            if image.loadFromData(manifest.thumbnail):
                vue = QLabel()
                vue.setPixmap(image.scaled(240, 240, Qt.KeepAspectRatio,
                                           Qt.SmoothTransformation))
                vue.setStyleSheet("background: transparent; border: none;")
                vue.setCursor(Qt.PointingHandCursor)
                vue.setToolTip("Cliquer pour voir en grand (une fois reçu)")
                vue.mousePressEvent = lambda _e: self.action.emit("voir", self.transfer.transfer_id)
                layout.addWidget(vue)

        # Message vocal ou vidéo : présenté comme un message, pas comme un fichier.
        self.nature = getattr(manifest, "nature", "")
        self.lecteur = None
        if self.nature:
            from ...core.media.messages_media import format_duree
            libelle = {"vocal": "🎤  Message vocal", "video": "🎥  Message vidéo",
                       "repondeur": "📞  Message laissé après un appel sans réponse"}[self.nature]
            titre = QLabel(f"{libelle} · {format_duree(getattr(manifest, 'duree_s', 0.0))}")
        else:
            titre = QLabel(manifest.name)
            titre._nkul_brut = True            # nom de fichier : jamais traduit
        titre.setFont(ui_font(10, QFont.DemiBold))
        titre.setWordWrap(True)
        titre.setStyleSheet(f"color: {C['ink']}; background: transparent; border: none;")
        layout.addWidget(titre)
        self._zone_lecteur = QVBoxLayout()
        layout.addLayout(self._zone_lecteur)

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
        # Heure et suivi, comme sous un message texte (rapport 17.10).
        self.pied = QLabel()
        self.pied.setFont(mono_font(7))
        self.pied.setAlignment(Qt.AlignRight if outgoing else Qt.AlignLeft)
        self.pied.setVisible(bool(self.nature))
        layout.addWidget(self.pied)
        self.refresh()

    def largeur_ideale(self) -> int:
        """
        Un conteneur à la taille du média (27/11) : le lecteur d'un message
        vocal, la vignette d'une image, la fiche d'un fichier — pas la largeur
        de la conversation.
        """
        if self.nature in ("vocal", "repondeur"):
            return 330
        if self.transfer.manifest.thumbnail:
            return 268
        return 320

    def _maj_pied(self) -> None:
        """« 06/11/2026 14:05 · ✓ remis » · « ✓✓ écouté le … » · « non écouté »."""
        if not self.nature:
            return
        from ...core.transfer.manager import ACCEPTE, COMPLET, OFFERT
        t = self.transfer
        depuis = getattr(t.manifest, "created_at", 0) or t.started_at
        texte = horodatage(depuis)
        vu = "vu" if self.nature == "video" else "écouté"
        lu_a = getattr(t, "lu_a", 0)
        couleur = C["mute"]
        if self.sortant:
            if lu_a:
                texte += f" · ✓✓ {vu} le {horodatage(lu_a)}"
            elif t.state == COMPLET:
                texte += " · ✓ remis"
            elif t.state in (OFFERT, ACCEPTE):
                texte += " · en attente"
                couleur = C["pending"]
        elif t.state == COMPLET:
            if lu_a:
                texte += f" · {vu}"
            else:
                texte += f" · ● non {vu}"
                couleur = C["accentText"]
        self.pied.setText(texte)
        self.pied.setStyleSheet(f"color: {couleur}; background: transparent; border: none;")

    def _ecoute(self) -> None:
        self.action.emit("ecoute", self.transfer.transfer_id)

    def refresh(self) -> None:
        from ...core.transfer.manager import ACCEPTE, COMPLET, ECHOUE, OFFERT, REFUSE
        self._maj_pied()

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
                    REFUSE: C["mute"], OFFERT: C["pending"], ACCEPTE: C["accentText"]}
        if etat == ACCEPTE:
            sens = "envoi" if self.transfer.direction == "out" else "réception"
            reste = self.transfer.eta()
            suffixe = f" · ~{reste:.0f} s" if reste and reste > 1 else ""
            self.etat.setText(f"{sens} {self.transfer.progress * 100:.0f} %{suffixe}")
        elif etat == COMPLET and self.transfer.path:
            lu = getattr(self.transfer, "lu_a", 0)
            if self.sortant:
                # Photo ou document : « ✓✓ ouvert le … » quand le correspondant l'a ouvert (20/12).
                self.etat.setText(f"✓✓ ouvert le {horodatage(lu)}" if lu else "✓ remis")
            else:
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
        if self.nature and etat == COMPLET and self.transfer.path:
            if self.nature in ("vocal", "repondeur") and self.lecteur is None:
                from .lecteur import LecteurVocal
                self.lecteur = LecteurVocal(self.transfer.path,
                                            getattr(self.transfer.manifest, "duree_s", 0.0))
                if not self.sortant and not getattr(self.transfer, "lu_a", 0):
                    self.lecteur.sur_ecoute = self._ecoute
                self._zone_lecteur.addWidget(self.lecteur)
            elif self.nature == "video":
                regarder = QPushButton("▶  Regarder")
                style_button(regarder, "primary")
                regarder.setFont(ui_font(9))
                regarder.clicked.connect(lambda: self.action.emit("play", self.transfer.transfer_id))
                self.boutons.addWidget(regarder)
                self.boutons.addStretch(1)
            self.etat.setText("")
            return
        if etat == COMPLET and self.transfer.path:
            from .visionneuse import genre
            if self._genre is None:
                self._genre = genre(self.transfer.path) or ""
            if self._genre:
                voir = QPushButton({"image": "👁  Voir", "pdf": "📄  Lire", "son": "▶  Écouter",
                                    "video": "▶  Regarder", "texte": "📄  Lire"}[self._genre])
                style_button(voir, "primary")
                voir.setFont(ui_font(9))
                voir.setToolTip("Ouvrir dans NKUL, sans autre application")
                voir.clicked.connect(lambda: self.action.emit("voir", self.transfer.transfer_id))
                self.boutons.addWidget(voir)
            ouvrir = QPushButton("Ouvrir le dossier")
            ouvrir.setFont(ui_font(9))
            ouvrir.clicked.connect(
                lambda: self.action.emit("reveal", self.transfer.transfer_id))
            self.boutons.addWidget(ouvrir)
            self.boutons.addStretch(1)


class Annonce(QWidget):
    """Pastille centrée, à la largeur de son texte (au plus 86 % du fil)."""

    def __init__(self, texte: str, parent=None) -> None:
        super().__init__(parent)
        self.setStyleSheet("background: transparent;")
        disposition = QHBoxLayout(self)
        disposition.setContentsMargins(0, 4, 0, 4)
        disposition.addStretch(1)
        self.etiquette = QLabel(texte)
        self.etiquette.setAlignment(Qt.AlignCenter)
        self.etiquette.setWordWrap(True)
        self.etiquette.setFont(ui_font(8))
        self.etiquette.setStyleSheet(
            f"color: {C['slate']}; background: {C['surface']}; border: 1px solid {C['lineSoft']};"
            " border-radius: 10px; padding: 4px 12px;")
        disposition.addWidget(self.etiquette)
        disposition.addStretch(1)
        from PyQt5.QtGui import QFontMetrics
        self._ideal = QFontMetrics(self.etiquette.font()).horizontalAdvance(texte) + 34
        self.etiquette.setFixedWidth(min(self._ideal, 520))

    def text(self) -> str:
        return self.etiquette.text()

    def resizeEvent(self, evenement) -> None:     # noqa: N802 - API Qt
        super().resizeEvent(evenement)
        if self.width() > 0:
            cible = max(120, min(self._ideal, int(self.width() * 0.86)))
            if self.etiquette.width() != cible:
                self.etiquette.setFixedWidth(cible)


class FondConversation(QWidget):
    """
    Fond du fil : un semis de losanges très pâles, rappel du sceau de NKUL —
    assez présent pour que la conversation ne soit plus un aplat, assez
    discret pour ne jamais gêner la lecture. Peint à la couleur du thème
    courant : il suit les changements de thème sans feuille de style.
    """

    PAS = 34

    def paintEvent(self, evenement) -> None:     # noqa: N802 - API Qt
        from PyQt5.QtCore import QPointF
        from PyQt5.QtGui import QColor, QPainter, QPolygonF
        peintre = QPainter(self)
        zone = evenement.rect()
        peintre.fillRect(zone, QColor(C["panel"]))
        motif = QColor(C["line"])
        motif.setAlpha(110)
        peintre.setRenderHint(QPainter.Antialiasing)
        peintre.setPen(Qt.NoPen)
        peintre.setBrush(motif)
        pas, r = self.PAS, 2.6
        haut = zone.top() - zone.top() % pas
        for rang, y in enumerate(range(haut, zone.bottom() + pas, pas)):
            decale = (pas // 2) if (y // pas) % 2 else 0
            for x in range(decale - pas, zone.right() + pas, pas):
                if zone.left() - pas <= x:
                    peintre.drawPolygon(QPolygonF([QPointF(x, y - r), QPointF(x + r, y),
                                                   QPointF(x, y + r), QPointF(x - r, y)]))
        peintre.end()


class MessageView(QScrollArea):
    """Fil de conversation, défilant automatiquement vers le dernier message."""

    def __init__(self, parent=None) -> None:
        super().__init__(parent)
        self.bulles: dict = {}               # identifiant → bulle (mises à jour sur place)
        # Sélection (20/12) : « m:<id> » pour un message, « fichier:<id> » pour un
        # fichier. La fenêtre fournit les deux rappels.
        self.lignes: dict[str, Rangee] = {}
        self.choisies: list[str] = []
        self.sur_selection = None            # (nombre) -> None : afficher/masquer la barre
        self.sur_supprimer = None            # (clés) -> None : suppression demandée
        self.setWidgetResizable(True)
        self.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)

        self._container = FondConversation()
        self._layout = QVBoxLayout(self._container)
        self._layout.setContentsMargins(28, 18, 28, 18)
        self._layout.setSpacing(6)
        self._layout.addStretch(1)
        self.setWidget(self._container)

        # « Messages précédents » : le fil ne charge que la dernière page ;
        # les plus anciens viennent à la demande, sans perdre la position.
        self.bouton_precedents = QPushButton("Charger les messages précédents")
        style_button(self.bouton_precedents, "quiet")
        self.bouton_precedents.hide()
        self._layout.insertWidget(0, self.bouton_precedents, 0, Qt.AlignHCenter)
        self._page: QWidget | None = None
        self._distance_du_bas = 0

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
        self.bulles.clear()
        self.lignes.clear()
        if self.choisies:
            self.choisies = []
            if self.sur_selection:
                self.sur_selection(0)
        while self._layout.count() > 2:          # le bouton (0) et l'étirement (fin) restent
            item = self._layout.takeAt(1)
            widget = item.widget()
            if widget is not None:
                widget.setParent(None)
                widget.deleteLater()
        self.bouton_precedents.hide()

    def _inserer(self, widget) -> None:
        """En bas du fil — ou dans la page ancienne en cours de construction."""
        if self._page is not None:
            self._page.layout().addWidget(widget)
        else:
            self._layout.insertWidget(self._layout.count() - 1, widget)

    def debut_ajout_en_tete(self) -> None:
        """
        Les messages plus anciens sont rangés dans UN conteneur inséré en tête :
        le reste du fil se décale d'un bloc, au lieu que chacune de ses bulles
        reçoive son propre déplacement — deux à trois fois plus rapide sur un
        long historique.
        """
        barre = self.verticalScrollBar()
        self._distance_du_bas = barre.maximum() - barre.value()
        self._colle_en_bas = False
        self._page = QWidget()
        self._page.setStyleSheet("background: transparent;")
        disposition = QVBoxLayout(self._page)
        disposition.setContentsMargins(0, 0, 0, 0)
        disposition.setSpacing(self._layout.spacing())

    def fin_ajout_en_tete(self) -> None:
        page, self._page = self._page, None
        if page is not None and page.layout().count():
            self._layout.insertWidget(1, page)
        barre = self.verticalScrollBar()
        distance = self._distance_du_bas
        # Après la mise en page, on reste sur le même message qu'avant.
        QTimer.singleShot(0, lambda: barre.setValue(max(0, barre.maximum() - distance)))

    def nombre_elements(self) -> int:
        return self._layout.count() - 2

    def add_message(self, text: str, outgoing: bool, timestamp: int,
                    author: str | None = None, delivered: bool = True,
                    state: str = "approuvé", lu: bool = False, expire_a: int = 0,
                    message_id: str | None = None) -> "MessageBubble":
        bubble = MessageBubble(text, outgoing, timestamp, author, delivered, state,
                               lu=lu, expire_a=expire_a)
        if message_id:
            self.bulles[message_id] = bubble
        rangee = Rangee(bubble, outgoing)
        if message_id:
            self._armer(rangee, "m:" + message_id)
            bubble.contenu.menu_extra = lambda menu, r=rangee: self._actions(menu, r)
        self._inserer(rangee)
        return bubble

    def add_media(self, transfer, outgoing: bool, on_action=None) -> "MediaBubble":
        """Insère une bulle de fichier et retourne le widget, pour l'actualiser."""
        bulle = MediaBubble(transfer, outgoing)
        if on_action is not None:
            bulle.action.connect(on_action)
        rangee = Rangee(bulle, outgoing)
        self._armer(rangee, "fichier:" + transfer.transfer_id)
        self._inserer(rangee)
        return bulle

    # ------------------------------------------------------------ sélection

    def _armer(self, rangee, cle: str) -> None:
        """Clic droit : Sélectionner, Supprimer ; voile de sélection."""
        rangee.cle = cle
        rangee.voile = _Voile(rangee, lambda r=rangee: self.basculer(r))
        if self.choisies:
            rangee.voile.show()
        rangee.setContextMenuPolicy(Qt.CustomContextMenu)
        rangee.customContextMenuRequested.connect(
            lambda position, r=rangee: self._menu_rangee(r, position))
        self.lignes[cle] = rangee

    def _menu_rangee(self, rangee, position) -> None:
        from PyQt5.QtWidgets import QMenu
        menu = QMenu(self)
        self._actions(menu, rangee)
        menu.popup(rangee.mapToGlobal(position))

    def _actions(self, menu, rangee) -> None:
        menu.addAction("Sélectionner" if rangee.cle not in self.choisies else "Désélectionner",
                       lambda: self.basculer(rangee))
        menu.addAction("Supprimer de cet ordinateur",
                       lambda: self.sur_supprimer and self.sur_supprimer([rangee.cle]))

    def basculer(self, rangee) -> None:
        if rangee.cle in self.choisies:
            self.choisies.remove(rangee.cle)
        else:
            self.choisies.append(rangee.cle)
        rangee.voile.choisi = rangee.cle in self.choisies
        rangee.voile.update()
        self._montrer_voiles(bool(self.choisies))
        if self.sur_selection:
            self.sur_selection(len(self.choisies))

    def tout_selectionner(self) -> None:
        self.choisies = list(self.lignes)
        for r in self.lignes.values():
            r.voile.choisi = True
            r.voile.update()
        self._montrer_voiles(True)
        if self.sur_selection:
            self.sur_selection(len(self.choisies))

    def annuler_selection(self) -> None:
        self.choisies = []
        for r in self.lignes.values():
            r.voile.choisi = False
        self._montrer_voiles(False)
        if self.sur_selection:
            self.sur_selection(0)

    def _montrer_voiles(self, oui: bool) -> None:
        for r in self.lignes.values():
            r.voile.setGeometry(r.rect())
            r.voile.setVisible(oui)
            if oui:
                r.voile.raise_()

    def texte_selection(self) -> str:
        textes = []
        for cle in self.choisies:
            r = self.lignes.get(cle)
            contenu = getattr(getattr(r, "bulle", None), "contenu", None)
            if contenu is not None:
                textes.append(contenu.texte_original)
        return "\n".join(textes)

    def retirer(self, cles) -> None:
        """Enlève du fil les lignes supprimées, sans tout recharger."""
        for cle in cles:
            r = self.lignes.pop(cle, None)
            if r is not None:
                r.setParent(None)
                r.deleteLater()
            if cle in self.choisies:
                self.choisies.remove(cle)
        self._montrer_voiles(bool(self.choisies))
        if self.sur_selection:
            self.sur_selection(len(self.choisies))

    def add_notice(self, text: str) -> None:
        """Message système : une pastille centrée et discrète."""
        self._inserer(Annonce(text))

    def scroll_to_end(self) -> None:
        """Colle au dernier message, une fois la mise en page recalculée."""
        self._colle_en_bas = True
        barre = self.verticalScrollBar()
        barre.setValue(barre.maximum())
        # La hauteur du message qu'on vient d'ajouter n'est pas encore connue :
        # on repasse après le prochain calcul de mise en page.
        QTimer.singleShot(0, lambda: barre.setValue(barre.maximum()))


class Composer(QWidget):
    """
    Zone de saisie (17.16) : trombone, puis une « pilule » — emoji, texte,
    micro, caméra — et le bouton rond d'envoi. Entrée envoie, Maj+Entrée va à
    la ligne ; le champ grandit avec le message (cinq lignes au plus).

    Au-dessus, une bande de suggestions d'orthographe apparaît dès qu'un mot
    inconnu est tapé : un clic remplace le mot (« J'avais demandé depuis
    d'intégrer un correcteur d'orthographe dans la saisie ! », 27/11 — il
    existait, mais caché dans le clic droit).
    """

    send = pyqtSignal(str)
    attach = pyqtSignal(str)
    attach_liste = pyqtSignal(list)
    vocal = pyqtSignal()
    video = pyqtSignal()

    def __init__(self, parent=None) -> None:
        super().__init__(parent)
        from . import icones
        self.setAcceptDrops(True)
        self.setObjectName("ComposerBar")
        # Le sélecteur est indispensable : une règle sans sélecteur se propage
        # aux widgets enfants et écraserait le style du bouton d'envoi.
        self.setStyleSheet(
            f"#ComposerBar {{ background: {C['surface']};"
            f" border-top: 1px solid {C['line']}; }}")
        colonne = QVBoxLayout(self)
        colonne.setContentsMargins(14, 6, 14, 10)
        colonne.setSpacing(5)

        # --- suggestions d'orthographe
        self.bande = QWidget()
        self.bande.setObjectName("BandeOrthographe")
        self.bande.setStyleSheet("#BandeOrthographe { background: transparent; }")
        self._bande = QHBoxLayout(self.bande)
        self._bande.setContentsMargins(52, 0, 56, 0)
        self._bande.setSpacing(6)
        self.bande.hide()
        colonne.addWidget(self.bande)
        self._faute: tuple | None = None          # (bloc, début, fin, mot)
        self._cache_suggestions: dict[str, list[str]] = {}
        self._minuterie = QTimer(self)
        self._minuterie.setSingleShot(True)
        self._minuterie.setInterval(260)
        self._minuterie.timeout.connect(self._maj_suggestions)

        layout = QHBoxLayout()
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(8)
        colonne.addLayout(layout)

        self.clip = icones.bouton_icone(
            "trombone", "Joindre des fichiers  (documents, photos et vidéos, audio… "
            "Le glisser-déposer fonctionne aussi)", taille=40, icone_px=22)
        self.clip.clicked.connect(self.ouvrir_pieces_jointes)
        layout.addWidget(self.clip, 0, Qt.AlignBottom)

        self.pilule = QFrame()
        self.pilule.setObjectName("PiluleSaisie")
        pilule = QHBoxLayout(self.pilule)
        pilule.setContentsMargins(5, 3, 5, 3)
        pilule.setSpacing(2)
        layout.addWidget(self.pilule, 1)

        self.config = None                       # posé par la fenêtre : emojis récents
        self.bouton_emoji = icones.bouton_icone("emoji", "Emojis  (Ctrl+E)", taille=36, icone_px=21)
        self.bouton_emoji.setAccessibleName("Insérer un emoji")
        self.bouton_emoji.clicked.connect(self.ouvrir_emojis)
        pilule.addWidget(self.bouton_emoji, 0, Qt.AlignBottom)
        from PyQt5.QtGui import QKeySequence
        from PyQt5.QtWidgets import QShortcut
        raccourci = QShortcut(QKeySequence("Ctrl+E"), self)
        raccourci.setContext(Qt.WidgetWithChildrenShortcut)
        raccourci.activated.connect(self.ouvrir_emojis)

        self.field = _SendOnEnter()
        self.field.setObjectName("ChampMessage")
        self.field.setAccessibleName("Message à envoyer")
        self.field.setPlaceholderText("Écrire un message — Entrée pour envoyer")
        self.field.setFont(ui_font(10))
        self.field.setStyleSheet(
            "QPlainTextEdit#ChampMessage { background: transparent; border: none;"
            " padding: 3px 2px; }")
        self.field.setVerticalScrollBarPolicy(Qt.ScrollBarAsNeeded)
        self.field.submitted.connect(self._emit)
        self.field.focus_change.connect(lambda _f: self._style_pilule())
        self.field.document().contentsChanged.connect(self._ajuster_hauteur)
        self.field.textChanged.connect(self._minuterie.start)
        self.field.cursorPositionChanged.connect(self._minuterie.start)
        pilule.addWidget(self.field, 1)

        self.bouton_vocal = icones.bouton_icone("micro", "Enregistrer un message vocal",
                                                taille=36, icone_px=21)
        self.bouton_vocal.clicked.connect(self.vocal.emit)
        pilule.addWidget(self.bouton_vocal, 0, Qt.AlignBottom)
        self.bouton_video = icones.bouton_icone(
            "camera", "Enregistrer un message vidéo  (une minute au plus)", taille=36, icone_px=21)
        self.bouton_video.clicked.connect(self.video.emit)
        pilule.addWidget(self.bouton_video, 0, Qt.AlignBottom)

        self.button = icones.bouton_icone("envoyer", "Envoyer  (Entrée)", role="white",
                                          taille=44, icone_px=20, objet="BoutonEnvoyer",
                                          survol="petrolDeep", enfonce="petrolPress",
                                          focus="ink", fond="petrol")
        self.button.setAccessibleName("Envoyer")
        self._style_envoi()
        self.button.clicked.connect(self._emit)
        layout.addWidget(self.button, 0, Qt.AlignBottom)

        self._style_pilule()
        self._ajuster_hauteur()

    # ------------------------------------------------------------ apparence

    def _style_pilule(self) -> None:
        actif = self.field.isEnabled()
        focus = self.field.hasFocus()
        bord = C["accentText"] if focus else C["fieldLine"]
        self.pilule.setStyleSheet(
            f"#PiluleSaisie {{ background: {C['field'] if actif else C['surfaceAlt']};"
            f" border: {2 if focus else 1}px solid {bord}; border-radius: 22px; }}")

    def _style_envoi(self) -> None:
        from . import icones
        icones.style_icone(self.button, 44, "petrolDeep", "petrolPress", "ink", "petrol")
        self.button.setStyleSheet(self.button.styleSheet()
                                  + f"QPushButton:disabled {{ background: {C['offline']}; }}")

    def _ajuster_hauteur(self) -> None:
        """De une à cinq lignes : le champ suit le message, puis défile."""
        from PyQt5.QtGui import QFontMetrics
        ligne = QFontMetrics(self.field.font()).lineSpacing()
        lignes = max(1, int(self.field.document().documentLayout().documentSize().height()))
        hauteur = min(5, lignes) * ligne + 16
        if self.field.height() != hauteur:
            self.field.setFixedHeight(max(36, hauteur))

    # ------------------------------------------------------------ emojis

    def ouvrir_emojis(self) -> None:
        from .emojis import SelecteurEmoji
        selecteur = SelecteurEmoji(self.config, self)
        selecteur.setAttribute(Qt.WA_DeleteOnClose)
        selecteur.choisi.connect(self._inserer_emoji)
        coin = self.bouton_emoji.mapToGlobal(self.bouton_emoji.rect().topLeft())
        selecteur.move(coin.x(), max(0, coin.y() - selecteur.height() - 4))
        selecteur.show()
        selecteur.recherche.setFocus()

    def _inserer_emoji(self, emoji: str) -> None:
        self.field.insertPlainText(emoji)
        self.field.setFocus()

    # ------------------------------------------------------------ orthographe

    def activer_orthographe(self, correcteur, actif: bool = True) -> None:
        """Souligne les fautes au fil de la frappe ; suggestions au-dessus du champ et au clic droit."""
        from .orthographe import Surligneur
        if self.field.surligneur is not None and self.field.correcteur is not correcteur:
            self.field.surligneur.setDocument(None)        # langues changées : on remplace
            self.field.surligneur = None
        if self.field.surligneur is None:
            self.field.correcteur = correcteur
            self.field.surligneur = Surligneur(self.field.document(), correcteur)
            correcteur.pret.connect(self._minuterie.start, Qt.QueuedConnection)
        self.field.surligneur.actif = actif
        self.field.surligneur.rehighlight()
        self._cache_suggestions.clear()
        self._maj_suggestions()

    def _vider_bande(self) -> None:
        while self._bande.count():
            element = self._bande.takeAt(0)
            widget = element.widget()
            if widget is not None:
                widget.setParent(None)
                widget.deleteLater()

    def _puce(self, texte: str, rappel, discret: bool = False, infobulle: str = "") -> QPushButton:
        puce = QPushButton(texte)
        puce._nkul_brut = not discret                  # une suggestion ne se traduit pas
        puce.setCursor(Qt.PointingHandCursor)
        puce.setFont(ui_font(9, QFont.Normal if discret else QFont.DemiBold))
        puce.setStyleSheet(
            f"QPushButton {{ background: {C['surface'] if discret else C['petrolSoft']};"
            f" color: {C['slate'] if discret else C['accentText']};"
            f" border: 1px solid {C['lineSoft'] if discret else C['petrolSoft']};"
            " border-radius: 11px; padding: 3px 11px; }"
            f"QPushButton:hover {{ border-color: {C['accentText']}; }}"
            f"QPushButton:focus {{ border: 2px solid {C['accentText']}; }}")
        if infobulle:
            puce.setToolTip(infobulle)
        puce.clicked.connect(rappel)
        return puce

    def mot_fautif(self) -> tuple | None:
        """
        Le mot inconnu à proposer : celui sous le curseur s'il n'est plus en
        cours de frappe, sinon le dernier achevé avant le curseur.
        """
        correcteur, surligneur = self.field.correcteur, self.field.surligneur
        if (correcteur is None or surligneur is None or not surligneur.actif
                or not correcteur.charge or not self.field.isEnabled()):
            return None
        curseur = self.field.textCursor()
        bloc = curseur.block()
        texte, colonne = bloc.text(), curseur.positionInBlock()
        if texte.lstrip().startswith("/"):
            return None
        choisi = None
        for debut, longueur, mot in correcteur.fautes(texte):
            fin = debut + longueur
            if debut <= colonne < fin or fin < colonne:      # sous le curseur, ou déjà achevé
                choisi = (bloc.position(), debut, fin, mot)
            elif fin == colonne and colonne < len(texte):
                choisi = (bloc.position(), debut, fin, mot)
        return choisi

    def _maj_suggestions(self) -> None:
        correcteur = self.field.correcteur
        self._vider_bande()
        if correcteur is not None and getattr(correcteur, "erreur", "") and not getattr(
                self, "_erreur_vue", False):
            etiquette = QLabel("Correcteur d'orthographe indisponible : le paquet "
                               "« pyspellchecker » n'est pas installé.")
            etiquette.setFont(ui_font(8))
            etiquette.setStyleSheet(f"color: {C['pending']};")
            etiquette.setToolTip(correcteur.erreur)
            self._bande.addWidget(etiquette)
            self._bande.addStretch(1)
            fermer = self._puce("Compris", self._fermer_erreur, discret=True)
            self._bande.addWidget(fermer)
            self.bande.show()
            return
        faute = self.mot_fautif()
        self._faute = faute
        if faute is None:
            self.bande.hide()
            return
        mot = faute[3]
        if mot not in self._cache_suggestions:
            self._cache_suggestions[mot] = correcteur.suggestions(mot, 4)
        intitule = QLabel(f"« {mot} » ?")
        intitule._nkul_brut = True
        intitule.setFont(ui_font(9))
        intitule.setStyleSheet(f"color: {C['danger']};")
        self._bande.addWidget(intitule)
        for proposition in self._cache_suggestions[mot]:
            self._bande.addWidget(self._puce(proposition, lambda _=False, p=proposition: self.remplacer(p),
                                             infobulle=f"Remplacer « {mot} » par « {proposition} »"))
        if not self._cache_suggestions[mot]:
            aucune = QLabel("aucune suggestion")
            aucune.setFont(ui_font(8))
            aucune.setStyleSheet(f"color: {C['mute']};")
            self._bande.addWidget(aucune)
        self._bande.addStretch(1)
        self._bande.addWidget(self._puce("Ajouter au dictionnaire", self._ajouter_mot, discret=True,
                                         infobulle="Ce mot ne sera plus souligné"))
        self._bande.addWidget(self._puce("Ignorer", self._ignorer_mot, discret=True))
        self.bande.show()

    def _fermer_erreur(self) -> None:
        self._erreur_vue = True
        self._maj_suggestions()

    def remplacer(self, proposition: str) -> None:
        if self._faute is None:
            return
        depart, debut, fin, _mot = self._faute
        curseur = self.field.textCursor()
        curseur.setPosition(depart + debut)
        curseur.setPosition(depart + fin, QTextCursor.KeepAnchor)
        curseur.insertText(proposition)
        self.field.setTextCursor(curseur)
        self.field.setFocus()
        self._maj_suggestions()

    def _ajouter_mot(self) -> None:
        if self._faute is not None:
            self.field.correcteur.ajouter(self._faute[3])
            self.field.surligneur.rehighlight()
        self._maj_suggestions()

    def _ignorer_mot(self) -> None:
        if self._faute is not None:
            self.field.correcteur.ignorer(self._faute[3])
            self.field.surligneur.rehighlight()
        self._maj_suggestions()

    # ------------------------------------------------------------ envoi

    def _emit(self) -> None:
        text = self.field.toPlainText().strip()
        if text:
            self.field.clear()
            self.send.emit(text)

    def ouvrir_pieces_jointes(self) -> None:
        """La petite fenêtre « quel type de fichier ? » (27/11, comme WhatsApp)."""
        from .pieces_jointes import MenuPiecesJointes
        menu = MenuPiecesJointes(self)
        menu.choisi.connect(self._sur_type_choisi)
        menu.ouvrir_au_dessus(self.clip)
        self._menu_pieces = menu

    def _sur_type_choisi(self, genre: str) -> None:
        from .pieces_jointes import choisir_fichiers
        if genre == "video_message":
            self.video.emit()
            return
        if genre == "vocal":
            self.vocal.emit()
            return
        chemins = choisir_fichiers(self, genre)
        if chemins:
            self.proposer(chemins)

    def proposer(self, chemins: list[str]) -> None:
        """Récapitulatif avant envoi : ce qui part, combien, quelle taille."""
        from .pieces_jointes import DialoguePiecesJointes
        dialogue = DialoguePiecesJointes(chemins, self)
        dialogue.setAttribute(Qt.WA_DeleteOnClose)
        dialogue.envoyer.connect(self._envoyer_liste)
        dialogue.open()
        self._dialogue_pieces = dialogue

    def _envoyer_liste(self, chemins: list) -> None:
        if not chemins:
            return
        if len(chemins) == 1:
            self.attach.emit(chemins[0])
        else:
            self.attach_liste.emit(list(chemins))

    def _choose(self) -> None:
        """Ancien chemin : tout type de fichier, plusieurs à la fois."""
        self._sur_type_choisi("fichier")

    def dragEnterEvent(self, event) -> None:  # noqa: N802 - API Qt
        if event.mimeData().hasUrls():
            event.acceptProposedAction()

    def dropEvent(self, event) -> None:  # noqa: N802 - API Qt
        chemins = [u.toLocalFile() for u in event.mimeData().urls() if u.toLocalFile()]
        if chemins:
            self.proposer(chemins)
        event.acceptProposedAction()

    def set_enabled(self, enabled: bool, reason: str = "") -> None:
        self.field.setEnabled(enabled)
        self.button.setEnabled(enabled)
        self.clip.setEnabled(enabled)
        self.bouton_vocal.setEnabled(enabled)
        self.bouton_video.setEnabled(enabled)
        self.bouton_emoji.setEnabled(enabled)
        self.field.setPlaceholderText(
            reason or "Écrire un message — Entrée pour envoyer")
        self._style_pilule()
        if not enabled:
            self.bande.hide()


class _SendOnEnter(QPlainTextEdit):
    submitted = pyqtSignal()
    focus_change = pyqtSignal(bool)
    correcteur = None
    surligneur = None

    def focusInEvent(self, event) -> None:  # noqa: N802 - API Qt
        super().focusInEvent(event)
        self.focus_change.emit(True)

    def focusOutEvent(self, event) -> None:  # noqa: N802 - API Qt
        super().focusOutEvent(event)
        self.focus_change.emit(False)

    def contextMenuEvent(self, event) -> None:  # noqa: N802 - API Qt
        menu = self.createStandardContextMenu()
        if self.correcteur is not None and self.surligneur is not None and self.surligneur.actif:
            from .orthographe import completer_menu
            completer_menu(menu, self, event.pos(), self.correcteur, self.surligneur)
        menu.exec_(event.globalPos())
        menu.deleteLater()

    def keyPressEvent(self, event) -> None:  # noqa: N802 - API Qt
        if event.key() in (Qt.Key_Return, Qt.Key_Enter) and not (
                event.modifiers() & Qt.ShiftModifier):
            self.submitted.emit()
            return
        super().keyPressEvent(event)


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
        self.relais = self._label()
        self.maille = self._label()
        for widget in (self.transport, self.dht, self.ipfs, self.tor, self.relais, self.maille):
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

        relais = status.get("relais") or {}
        if relais.get("cachee"):
            mark(self.relais, "adresse cachée", self._dot(True),
                 f"Messages et appels passent par le relais {relais.get('relais')} : "
                 "vos correspondants ne voient pas votre adresse.")
        elif relais.get("demande"):
            mark(self.relais, "adresse visible", self._dot(False, warn=True),
                 "Adresse cachée demandée, mais aucun relais n'a accepté. "
                 "Réglages › Réseau › Vos relais.")
        else:
            mark(self.relais, "adresse visible", self._dot(False),
                 "Adresse cachée désactivée (Réglages › Réseau).")
        maille = status.get("maillage") or {}
        self.maille.setVisible(bool(maille.get("actif")))
        if maille.get("actif"):
            liens = maille.get("liens") or []
            noms = [n for c, n in (("LienBluetooth", "Bluetooth"), ("LienLoRa", "radio LoRa"),
                                   ("LienSimule", "lien simulé")) if c in liens]
            mark(self.maille, f"proximité {maille.get('voisins', 0)}", self._dot(maille.get("voisins", 0) > 0),
                 f"Voisins à portée ({', '.join(noms) or 'proximité'}) : {maille.get('voisins', 0)} · "
                 f"trames relayées : {maille.get('relayees', 0)}")

        stats = status.get("stats", {})
        self.counters.setText(
            f"{status.get('pairs_actifs', 0)} pairs · file {status.get('file_hors_ligne', 0)} "
            f"· rejets {stats.get('rejetés', 0)}")
        self.counters.setStyleSheet(f"color: {C['slate']};")


# =========================================================== retour à l'action

# Animations de l'interface (fondus) : désactivables pour les personnes que le
# mouvement gêne, et sur les ordinateurs lents. Liste mutable : réglage à chaud.
ANIMATIONS = [True]


def icone_raccrocher(taille: int = 22):
    """Le combiné posé, blanc — le pictogramme universel de « raccrocher »."""
    from PyQt5.QtCore import QRectF
    from PyQt5.QtGui import QColor, QIcon, QPainter, QPen, QPixmap

    pixmap = QPixmap(taille * 2, taille * 2)       # dessiné en double, net en haute densité
    pixmap.fill(Qt.transparent)
    peintre = QPainter(pixmap)
    peintre.setRenderHint(QPainter.Antialiasing)
    t = taille * 2
    stylo = QPen(QColor("#FFFFFF"), t * 0.16, Qt.SolidLine, Qt.RoundCap)
    peintre.setPen(stylo)
    # L'arc du combiné, ouvert vers le bas…
    peintre.drawArc(QRectF(t * 0.14, t * 0.30, t * 0.72, t * 0.62), 25 * 16, 130 * 16)
    # … et ses deux écouteurs.
    peintre.setPen(Qt.NoPen)
    peintre.setBrush(QColor("#FFFFFF"))
    peintre.drawRoundedRect(QRectF(t * 0.08, t * 0.46, t * 0.26, t * 0.16), t * 0.05, t * 0.05)
    peintre.drawRoundedRect(QRectF(t * 0.66, t * 0.46, t * 0.26, t * 0.16), t * 0.05, t * 0.05)
    peintre.end()
    return QIcon(pixmap)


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
        self.fermer.setAccessibleName("Fermer")
        self.fermer.setToolTip("Fermer")
        self.fermer.setObjectName("ToastAction")
        self.fermer.setFixedWidth(30)
        self.fermer.setCursor(Qt.PointingHandCursor)
        self.fermer.clicked.connect(self._fermer_clique)
        layout.addWidget(self.fermer)
        self._sur_fermer = None

        self._timer = QTimer(self)
        self._timer.setSingleShot(True)
        self._timer.timeout.connect(self.hide)

    PICTOS = {"info": "", "attention": "⚠ ", "alerte": "⚠ ", "erreur": "✖ "}

    def _fermer_clique(self) -> None:
        rappel, self._sur_fermer = self._sur_fermer, None
        self.hide()
        if rappel is not None:
            rappel()

    def show_message(self, texte: str, duree_ms: int = 4000,
                     action: str = "", on_action=None, niveau: str = "info",
                     fermer_texte: str = "✕", fermer_aide: str = "Fermer",
                     sur_fermer=None, raccrocher: bool = False) -> None:
        """
        ``raccrocher`` (17.11) : le bouton de fermeture devient le combiné rouge
        et ``sur_fermer`` raccroche — « la croix » ne disait pas qu'elle
        mettait fin à l'appel.
        """
        self._sur_fermer = sur_fermer
        if raccrocher:
            self.fermer.setText("")
            self.fermer.setIcon(icone_raccrocher(22))
            self.fermer.setIconSize(QSize(22, 22))
            self.fermer.setFixedWidth(40)
            self.fermer.setStyleSheet(
                "QPushButton { background: #A8232B; border: none; border-radius: 15px;"
                " min-height: 30px; }"
                "QPushButton:hover { background: #7A1A21; }"
                "QPushButton:focus { border: 2px solid #FFD9A0; }")
        else:
            from PyQt5.QtGui import QIcon
            self.fermer.setIcon(QIcon())
            self.fermer.setFixedWidth(30)
            self.fermer.setStyleSheet("")
        # Niveau visible (17.11) : liseré de couleur ET pictogramme — la couleur
        # ne porte jamais seule l'information.
        couleur = {"attention": C["pending"], "alerte": C["danger"], "erreur": C["danger"]}.get(
            niveau, C["petrol"])
        self.setStyleSheet(f"#Toast {{ border-left: 5px solid {couleur}; }}")
        self.niveau = niveau
        self.message.setText(self.PICTOS.get(niveau, "") + texte)
        if not raccrocher:
            self.fermer.setText(fermer_texte)
        self.fermer.setToolTip(fermer_aide)
        self.fermer.setAccessibleName(fermer_aide)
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
        apparition = not self.isVisible()
        self.setVisible(True)
        self.raise_()
        if apparition and ANIMATIONS[0]:
            # Apparition en fondu (200 ms) — désactivable : Réglages › Affichage.
            from PyQt5.QtCore import QPropertyAnimation
            from PyQt5.QtWidgets import QGraphicsOpacityEffect
            effet = QGraphicsOpacityEffect(self)
            self.setGraphicsEffect(effet)
            self._fondu = QPropertyAnimation(effet, b"opacity", self)
            self._fondu.setDuration(200)
            self._fondu.setStartValue(0.0)
            self._fondu.setEndValue(1.0)
            self._fondu.finished.connect(lambda: self.setGraphicsEffect(None))
            self._fondu.start()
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

        from PyQt5.QtWidgets import QComboBox
        self.categorie = QComboBox()
        self.categorie.setFont(ui_font(9))
        self.categorie.setToolTip("N'afficher qu'une catégorie de correspondants")
        self.categorie.addItem("Toutes les catégories", "")
        self.categorie.currentIndexChanged.connect(lambda _i: self.changed.emit(self.champ.text()))
        self.categorie.setVisible(False)       # tant qu'aucune catégorie n'existe
        layout.addWidget(self.categorie)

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
            f" color: {C['accentText']}; padding: 0; text-decoration: underline; }}")
        self.tout.setVisible(False)
        ligne.addWidget(self.tout)
        layout.addLayout(ligne)

    def set_categories(self, noms: list[str]) -> None:
        """Les catégories existantes, sans perdre celle qui est choisie."""
        actuelle = self.categorie.currentData()
        self.categorie.blockSignals(True)
        self.categorie.clear()
        self.categorie.addItem("Toutes les catégories", "")
        for nom in noms:
            self.categorie.addItem(nom, nom)
        index = self.categorie.findData(actuelle)
        self.categorie.setCurrentIndex(max(0, index))
        self.categorie.blockSignals(False)
        if self.categorie.isVisibleTo(self) != bool(noms):
            self.categorie.setVisible(bool(noms))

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
