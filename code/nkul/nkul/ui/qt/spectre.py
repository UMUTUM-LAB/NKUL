"""
nkul/ui/qt/spectre.py — Ce que le micro capte réellement (17.8).

Un spectre en barres et un niveau en dB, calculés sur le son BRUT du micro,
avant réduction de bruit et gain automatique : c'est la seule façon de savoir
si le micro reçoit une voix, un souffle ou rien du tout. Au bout de deux
secondes sans rien au-dessus de −58 dBFS, le widget le dit.

    spectre = SpectreMicro()
    enregistreur = EnregistreurVocal(…, on_brut=spectre.trame.emit)
"""

from __future__ import annotations

import time

from PyQt5.QtCore import QRectF, Qt, QTimer, pyqtSignal
from PyQt5.QtGui import QColor, QPainter
from PyQt5.QtWidgets import (
    QComboBox, QHBoxLayout, QLabel, QPushButton, QVBoxLayout, QWidget,
)

from .theme import C, mono_font


class SpectreMicro(QWidget):
    """Barres de fréquence + niveau ; signale un micro muet."""

    trame = pyqtSignal(bytes)            # émis depuis le fil audio, traité dans le fil Qt
    muet_change = pyqtSignal(bool)

    BANDES = 24
    DELAI_MUET_S = 2.0

    def __init__(self, parent=None) -> None:
        super().__init__(parent)
        self.setMinimumHeight(64)
        self.setAccessibleName("Spectre du micro")
        self.valeurs = [0.0] * self.BANDES
        self.niveau_db = -100.0
        self.max_db = -100.0             # plus fort niveau sur la fenêtre d'observation
        self._debut = None
        self._compte = 0
        self.muet = False
        self.trame.connect(self.alimenter, Qt.QueuedConnection)
        self._decroissance = QTimer(self)
        self._decroissance.setInterval(60)
        self._decroissance.timeout.connect(self._retomber)
        self._decroissance.start()

    def reinitialiser(self) -> None:
        self.valeurs = [0.0] * self.BANDES
        self.niveau_db = self.max_db = -100.0
        self._debut = None
        self._changer_muet(False)
        self.update()

    def alimenter(self, pcm: bytes) -> None:
        from ...core.media.peripheriques import SEUIL_MUET_DB, niveau_db, spectre
        self._compte += 1
        if self._compte % 2:             # 25 images/s suffisent à l'œil
            return
        niveau = niveau_db(pcm)
        self.niveau_db = niveau
        self.max_db = max(self.max_db, niveau)
        nouvelles = spectre(pcm, self.BANDES)
        self.valeurs = [max(n, 0.8 * a) for n, a in zip(nouvelles, self.valeurs)]
        maintenant = time.monotonic()
        if self._debut is None:
            self._debut = maintenant
        if maintenant - self._debut >= self.DELAI_MUET_S:
            self._changer_muet(bool(self.max_db < SEUIL_MUET_DB))
            # fenêtre glissante : le verdict suit un micro qu'on rebranche
            self._debut, self.max_db = maintenant, niveau
        self.update()

    def _changer_muet(self, muet: bool) -> None:
        muet = bool(muet)
        if muet != self.muet:
            self.muet = muet
            self.muet_change.emit(muet)

    def _retomber(self) -> None:
        if any(v > 0.01 for v in self.valeurs):
            self.valeurs = [v * 0.9 for v in self.valeurs]
            self.update()

    def paintEvent(self, _evenement) -> None:     # noqa: N802 - API Qt
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        largeur, hauteur = self.width(), self.height()
        p.fillRect(self.rect(), QColor(C["field"]))
        marge_texte = 64
        zone = largeur - marge_texte - 8
        pas = zone / self.BANDES
        accent = QColor(C["verified"] if not self.muet else C["danger"])
        for i, v in enumerate(self.valeurs):
            h = max(2.0, v * (hauteur - 10))
            p.setPen(Qt.NoPen)
            p.setBrush(accent)
            p.drawRoundedRect(QRectF(4 + i * pas + 1, hauteur - 5 - h, max(2.0, pas - 3), h), 2, 2)
        p.setPen(QColor(C["ink"]))
        p.setFont(mono_font(9))
        texte = "—" if self.niveau_db <= -99 else f"{self.niveau_db:.0f} dB"
        p.drawText(QRectF(largeur - marge_texte, 0, marge_texte - 6, hauteur),
                   Qt.AlignRight | Qt.AlignVCenter, texte)
        p.end()


def remplir_micros(liste: QComboBox, actuel: str | None, genre: str = "entree") -> None:
    """Remplit une liste de périphériques ; « Par défaut du système » en tête."""
    from ...core.media.peripheriques import lister
    liste.clear()
    liste.addItem("Par défaut du système", "")
    for appareil in lister(genre):
        nom = appareil["nom"] + ("  (défaut)" if appareil["defaut"] else "")
        liste.addItem(nom, appareil["nom"])
    index = liste.findData(actuel or "")
    if index < 0 and actuel and genre == "entree":
        # Choix précis d'une interface (trouvé par « Trouver le micro qui capte »).
        from ...core.media.peripheriques import nom_avec_api
        for appareil in lister(genre, toutes_api=True):
            if nom_avec_api(appareil["nom"], appareil["api"]) == actuel:
                liste.addItem(f"{appareil['nom']} — {appareil['api']}", actuel)
                index = liste.count() - 1
                break
    if index < 0 and actuel:                       # mémorisé mais débranché
        liste.addItem(f"{actuel}  (absent)", actuel)
        index = liste.count() - 1
    liste.setCurrentIndex(max(0, index))


CONSEIL_MUET = ("Le micro ne capte presque rien. « Trouver le micro qui capte » essaie chacun "
                "d'eux ; sinon choisissez-en un autre dans la liste, "
                "vérifiez qu'il n'est pas coupé, et sous Windows : Paramètres › "
                "Confidentialité › Microphone › autoriser les applications de bureau.")


class ChercheurMicro(QPushButton):
    """
    « Trouver le micro qui capte » (17.11) : écoute chaque entrée une fraction
    de seconde, sur chaque interface, et choisit celle qui entend vraiment.

    ``avant()`` libère le micro en cours (on ne sonde pas un micro occupé) ;
    ``apres(choix, compte_rendu)`` reçoit le choix retenu, ou None.
    """

    fini = pyqtSignal(object)

    def __init__(self, liste: QComboBox, avant=None, apres=None, parent=None) -> None:
        super().__init__("Trouver le micro qui capte", parent)
        self.setToolTip("Écoute chaque micro un instant — parlez pendant la recherche.")
        self.liste, self.avant, self.apres = liste, avant, apres
        self.clicked.connect(self.lancer)
        self.fini.connect(self._conclure, Qt.QueuedConnection)
        self.resultats: list[dict] = []

    def lancer(self) -> None:
        import threading
        from ...core.media.peripheriques import sonder_micros
        if self.avant is not None:
            self.avant()
        self.setEnabled(False)
        self.setText("Écoute de chaque micro… parlez")

        def travail():
            try:
                resultats = sonder_micros()
            except Exception:
                resultats = []
            self.fini.emit(resultats)
        threading.Thread(target=travail, name="nkul-sondage-micros", daemon=True).start()

    def _conclure(self, resultats: list) -> None:
        from ...core.media.peripheriques import meilleur_micro
        self.resultats = resultats
        self.setEnabled(True)
        self.setText("Trouver le micro qui capte")
        meilleur = meilleur_micro(resultats)
        if meilleur is None:
            compte_rendu = ("Aucun micro n'a rien capté. Vérifiez qu'un micro est branché et non "
                            "coupé, et sous Windows : Paramètres › Confidentialité › Microphone › "
                            "autoriser les applications de bureau." if resultats
                            else "Aucun micro n'a pu être ouvert.")
        else:
            index = self.liste.findData(meilleur["nom"])
            # Même nom par plusieurs interfaces : on retient l'interface précise
            # quand celle de la liste (la première) n'est pas celle qui capte.
            premiers = {r["nom"]: r for r in sorted(resultats, key=lambda r: -r["index"])}
            choix = meilleur["nom"] if (index >= 0 and premiers[meilleur["nom"]]["index"]
                                        == meilleur["index"]) else meilleur["choix"]
            index = self.liste.findData(choix)
            if index < 0:
                self.liste.addItem(f"{meilleur['nom']} — {meilleur['api']}", choix)
                index = self.liste.count() - 1
            self.liste.blockSignals(True)
            self.liste.setCurrentIndex(index)
            self.liste.blockSignals(False)
            compte_rendu = (f"Micro retenu : {meilleur['nom']} ({meilleur['api']}), "
                            f"{meilleur['niveau_db']:.0f} dB.")
            meilleur = dict(meilleur, choix=choix)
        if self.apres is not None:
            self.apres(meilleur, compte_rendu)


class TesteurMicro(QWidget):
    """Réglages › Appels : choisir son micro et voir ce qu'il capte."""

    def __init__(self, actuel: str | None, parent=None) -> None:
        super().__init__(parent)
        mise = QVBoxLayout(self)
        mise.setContentsMargins(0, 0, 0, 0)
        ligne = QHBoxLayout()
        self.liste = QComboBox()
        remplir_micros(self.liste, actuel, "entree")
        ligne.addWidget(self.liste, 1)
        self.bouton = QPushButton("Tester")
        self.bouton.setCheckable(True)
        self.bouton.toggled.connect(self._basculer)
        ligne.addWidget(self.bouton)
        mise.addLayout(ligne)
        self.chercheur = ChercheurMicro(self.liste, avant=self._arreter, apres=self._trouve)
        mise.addWidget(self.chercheur, 0, Qt.AlignLeft)
        self.spectre = SpectreMicro()
        self.spectre.setVisible(False)
        mise.addWidget(self.spectre)
        self.conseil = QLabel("")
        self.conseil.setWordWrap(True)
        self.conseil.setStyleSheet(f"color: {C['danger']};")
        mise.addWidget(self.conseil)
        self.spectre.muet_change.connect(self._sur_muet)
        self.liste.currentIndexChanged.connect(lambda _i: self._relancer())
        self._source = None

    @property
    def choix(self) -> str:
        return self.liste.currentData() or ""

    def _trouve(self, meilleur, compte_rendu: str) -> None:
        self.conseil.setStyleSheet(f"color: {C['verified'] if meilleur else C['danger']};")
        self.conseil.setText(compte_rendu)
        if self.bouton.isChecked():
            self._demarrer()
            self.conseil.setText(compte_rendu)

    def _sur_muet(self, muet: bool) -> None:
        self.conseil.setStyleSheet(f"color: {C['danger']};")
        self.conseil.setText(CONSEIL_MUET if muet else "")

    def _basculer(self, actif: bool) -> None:
        self.bouton.setText("Arrêter" if actif else "Tester")
        self.spectre.setVisible(actif)
        self._arreter()
        if actif:
            self._demarrer()

    def _relancer(self) -> None:
        if self.bouton.isChecked():
            self._arreter()
            self._demarrer()

    def _demarrer(self) -> None:
        from ...core.media.peripheriques import SourceMicro
        self.spectre.reinitialiser()
        self._source = SourceMicro(self.choix or None)
        try:
            self._source.demarrer(self.spectre.trame.emit)
            self.conseil.setText("")
        except Exception as erreur:
            self._source = None
            self.conseil.setText(str(erreur))

    def _arreter(self) -> None:
        if self._source is not None:
            self._source.arreter()
            self._source = None

    def hideEvent(self, evenement) -> None:        # noqa: N802 - API Qt
        self._arreter()
        if self.bouton.isChecked():
            self.bouton.setChecked(False)
        super().hideEvent(evenement)
