"""
nkul/ui/qt/orthographe.py — Correcteur d'orthographe, hors ligne.

Les dictionnaires sont ceux de pyspellchecker (fréquences de mots, licence MIT),
embarqués : aucune frappe ne quitte la machine — un correcteur en ligne lirait
tout ce que l'on écrit, ce qui contredirait le reste de NKUL.

Par défaut, français ET anglais : un mot est accepté s'il figure dans l'un des
deux (on écrit dans les deux langues au Cameroun, souvent dans la même phrase).

Ne sont pas soulignés : les mots à majuscule initiale qu'aucun dictionnaire ne
connaît (noms propres : Douala, Metsiem), les sigles, les nombres, les liens,
les commandes (/appel), les mots de moins de deux lettres, et ceux du
dictionnaire personnel (« Ajouter au dictionnaire »).
"""

from __future__ import annotations

import re
import threading
from pathlib import Path

from PyQt5.QtCore import QObject, Qt, pyqtSignal
from PyQt5.QtGui import QColor, QSyntaxHighlighter, QTextCharFormat, QTextCursor

LANGUES = {"fr": "Français", "en": "English", "es": "Español", "pt": "Português",
           "de": "Deutsch", "it": "Italiano", "nl": "Nederlands"}

ELISIONS = {"l", "d", "j", "m", "n", "s", "t", "c", "qu", "jusqu", "lorsqu",
            "puisqu", "quoiqu", "presqu", "quelqu"}

MOT = re.compile(r"[^\W\d_](?:[\w’'-]*[^\W_])?", re.UNICODE)
_IGNORER = re.compile(r"^(?:https?://|www\.|/|@|#)")


class Correcteur(QObject):
    """Dictionnaires chargés en arrière-plan ; `pret` est émis une fois chargés."""

    pret = pyqtSignal()

    def __init__(self, langues=("fr", "en"), dictionnaire_perso: Path | None = None) -> None:
        super().__init__()
        self.langues = [l for l in langues if l in LANGUES] or ["fr"]
        self.chemin_perso = Path(dictionnaire_perso) if dictionnaire_perso else None
        self.perso: set[str] = set()
        self.ignores: set[str] = set()
        self._dicos: list = []
        self.charge = False
        self.erreur = ""
        if self.chemin_perso and self.chemin_perso.exists():
            try:
                self.perso = {l.strip().lower() for l in
                              self.chemin_perso.read_text(encoding="utf-8").splitlines() if l.strip()}
            except OSError:
                pass

    # ------------------------------------------------------------ chargement

    def charger(self, en_arriere_plan: bool = True) -> None:
        if en_arriere_plan:
            threading.Thread(target=self._charger, daemon=True, name="nkul-orthographe").start()
        else:
            self._charger()

    def _charger(self) -> None:
        try:
            from spellchecker import SpellChecker
            self._dicos = [SpellChecker(language=l, distance=2) for l in self.langues]
            self.charge = True
        except Exception as erreur:            # paquet absent : le correcteur se tait
            self.erreur = f"Correcteur indisponible : {erreur} (pip install pyspellchecker)"
            self.charge = False
        self.pret.emit()

    # ------------------------------------------------------------ vérification

    def _connu(self, mot: str) -> bool:
        return any(mot in d for d in self._dicos)

    def est_correct(self, mot: str) -> bool:
        if not self.charge:
            return True
        mot = mot.replace("’", "'")
        bas = mot.lower()
        if len(mot) < 2 or bas in self.perso or bas in self.ignores:
            return True
        if any(c.isdigit() for c in mot) or (mot.isupper() and len(mot) <= 6):
            return True
        if self._connu(bas):
            return True
        if "'" in bas:
            prefixe, _, reste = bas.partition("'")
            if prefixe in ELISIONS and (not reste or self._connu(reste) or reste in self.perso):
                return True
        if "-" in bas:
            morceaux = [m for m in bas.split("-") if m]
            if morceaux and all(self._connu(m) or m in ("t", "il", "elle", "on") for m in morceaux):
                return True
        if mot[0].isupper():                   # nom propre, inconnu des dictionnaires
            return True
        return False

    def suggestions(self, mot: str, nombre: int = 5) -> list[str]:
        if not self.charge:
            return []
        mot = mot.replace("’", "'")
        bas = mot.lower()
        prefixe = ""
        if "'" in bas and bas.split("'", 1)[0] in ELISIONS:
            prefixe, bas = bas.split("'", 1)
            prefixe += "'"
        scores: dict[str, float] = {}
        for dico in self._dicos:
            for candidat in dico.candidates(bas) or ():
                if candidat != bas:
                    scores[candidat] = max(scores.get(candidat, 0.0), dico.word_usage_frequency(candidat))
        meilleurs = sorted(scores, key=lambda c: -scores[c])[:nombre]
        majuscule = mot[:1].isupper()
        return [(prefixe + c).capitalize() if majuscule else prefixe + c for c in meilleurs]

    def fautes(self, texte: str) -> list[tuple[int, int, str]]:
        """(début, longueur, mot) de chaque mot à souligner."""
        resultat = []
        for jeton in re.finditer(r"\S+", texte):
            brut = jeton.group(0)
            # liens, adresses, commandes, mentions, noms de fichiers : jamais soulignés
            if _IGNORER.match(brut) or "@" in brut or re.search(r"\w\.\w", brut):
                continue
            for m in MOT.finditer(brut):
                if not self.est_correct(m.group(0)):
                    resultat.append((jeton.start() + m.start(), len(m.group(0)), m.group(0)))
        return resultat

    # ------------------------------------------------------------ dictionnaire perso

    def ajouter(self, mot: str) -> None:
        self.perso.add(mot.lower().replace("’", "'"))
        if self.chemin_perso:
            try:
                self.chemin_perso.parent.mkdir(parents=True, exist_ok=True)
                self.chemin_perso.write_text("\n".join(sorted(self.perso)) + "\n", encoding="utf-8")
            except OSError:
                pass

    def ignorer(self, mot: str) -> None:
        """Ignoré pour la session seulement."""
        self.ignores.add(mot.lower())


class Surligneur(QSyntaxHighlighter):
    """Souligne en ondulé rouge les mots inconnus d'un QTextDocument."""

    def __init__(self, document, correcteur: Correcteur) -> None:
        super().__init__(document)
        self.correcteur = correcteur
        self.actif = True
        self.format = QTextCharFormat()
        self.format.setUnderlineStyle(QTextCharFormat.WaveUnderline)   # visible sous tous les styles Windows
        self.format.setUnderlineColor(QColor("#D23C3C"))
        correcteur.pret.connect(self.rehighlight, Qt.QueuedConnection)

    def highlightBlock(self, texte: str) -> None:      # noqa: N802 - API Qt
        if not self.actif or not self.correcteur.charge or texte.lstrip().startswith("/"):
            return
        for debut, longueur, _mot in self.correcteur.fautes(texte):
            self.setFormat(debut, longueur, self.format)


def mot_sous(editeur, position) -> tuple[QTextCursor, str]:
    """Le mot sous un point de l'éditeur (sélectionné dans le curseur rendu)."""
    curseur = editeur.cursorForPosition(position)
    bloc = curseur.block().text()
    colonne = curseur.positionInBlock()
    for m in MOT.finditer(bloc):
        if m.start() <= colonne <= m.end():
            curseur.setPosition(curseur.block().position() + m.start())
            curseur.setPosition(curseur.block().position() + m.end(), QTextCursor.KeepAnchor)
            return curseur, m.group(0)
    return curseur, ""


def completer_menu(menu, editeur, position, correcteur: Correcteur, surligneur: Surligneur) -> None:
    """Ajoute en tête du menu contextuel les suggestions pour le mot fautif cliqué."""
    curseur, mot = mot_sous(editeur, position)
    if not mot or correcteur.est_correct(mot):
        return
    premier = menu.actions()[0] if menu.actions() else None
    propositions = correcteur.suggestions(mot)
    for suggestion in propositions:
        action = menu.addAction(suggestion)
        font = action.font()
        font.setBold(True)
        action.setFont(font)
        action.triggered.connect(lambda _c=False, s=suggestion, c=QTextCursor(curseur): c.insertText(s))
        menu.insertAction(premier, action)
    if not propositions:
        vide = menu.addAction("(aucune suggestion)")
        vide.setEnabled(False)
        menu.insertAction(premier, vide)

    def _ajouter():
        correcteur.ajouter(mot)
        surligneur.rehighlight()

    def _ignorer():
        correcteur.ignorer(mot)
        surligneur.rehighlight()

    ajout = menu.addAction(f"Ajouter « {mot} » au dictionnaire")
    ajout.triggered.connect(_ajouter)
    menu.insertAction(premier, ajout)
    ignore = menu.addAction("Ignorer")
    ignore.triggered.connect(_ignorer)
    menu.insertAction(premier, ignore)
    if premier is not None:
        menu.insertSeparator(premier)
