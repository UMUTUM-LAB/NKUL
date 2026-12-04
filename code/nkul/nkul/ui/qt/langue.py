"""
nkul/ui/qt/langue.py — Langue de l'interface (français, anglais).

L'interface est écrite en français ; une autre langue est appliquée par
traduction au vol, à partir d'un catalogue (traductions.py) :

  * les textes posés par le code (setText, setToolTip, setWindowTitle…) sont
    traduits au moment où ils sont posés ;
  * ceux passés aux constructeurs (QLabel("…")) le sont quand le widget
    s'affiche pour la première fois ;
  * les textes variables (« Appel avec {0} ») sont reconnus par motif.

Ce qui vient des correspondants — messages, noms, noms de fichiers — n'est
JAMAIS traduit : les widgets qui les portent sont marqués « bruts ». Un message
« Annuler » doit rester « Annuler ».

Restent en français : les réponses de la console (commandes /…), les pages
d'aide détaillées et les journaux techniques.
"""

from __future__ import annotations

import re
from functools import lru_cache

from PyQt5.QtCore import QEvent, QObject

from .traductions import CATALOGUES, LANGUES_INTERFACE

LANGUE = "fr"
_catalogue: dict[str, str] = {}
_motifs: list[tuple[re.Pattern, str, tuple[str, ...]]] = []
_filtre = None
_patches: list = []

_TROU = re.compile(r"\{(\d+)\}")
_PREFIXE = re.compile(r"^(\s*[^\w\s«“(]+\s+)(.+)$", re.DOTALL)


def _compiler(catalogue: dict[str, str]) -> list:
    motifs = []
    for francais, traduit in catalogue.items():
        if not _TROU.search(francais):
            continue
        morceaux = _TROU.split(francais)            # littéral, n°, littéral, n°…
        expression = ""
        for i, morceau in enumerate(morceaux):
            expression += re.escape(morceau) if i % 2 == 0 else f"(?P<g{morceau}>.+?)"
        litteraux = tuple(m for i, m in enumerate(morceaux) if i % 2 == 0 and m)
        motifs.append((re.compile("^" + expression + "$", re.DOTALL), traduit, litteraux))
    motifs.sort(key=lambda m: -sum(len(x) for x in m[2]))   # le plus précis d'abord
    return motifs


@lru_cache(maxsize=4096)
def traduire(texte: str) -> str:
    """Traduction d'un texte de l'interface ; le texte lui-même s'il est inconnu."""
    if LANGUE == "fr" or not texte or not isinstance(texte, str):
        return texte
    direct = _catalogue.get(texte)
    if direct is not None:
        return direct
    # Espaces de tête ou de queue conservés (« ✓ », mises en page des bulles).
    nu = texte.strip()
    if nu != texte and nu in _catalogue:
        return texte.replace(nu, _catalogue[nu])
    # Puce ou pictogramme en tête (« ⚠ », « · », « ✓ ») : on traduit la suite.
    prefixe = _PREFIXE.match(texte)
    if prefixe and prefixe.group(2):
        suite = traduire(prefixe.group(2))
        if suite != prefixe.group(2):
            return prefixe.group(1) + suite
    for motif, traduit, litteraux in _motifs:
        if all(l in texte for l in litteraux):
            m = motif.match(texte)
            if m and not _trop_gourmand(m, litteraux):
                valeurs = {k[1:]: _traduire_valeur(v) for k, v in m.groupdict().items()}
                resultat = _TROU.sub(lambda t: valeurs.get(t.group(1), ""), traduit)
                if texte[:1].isupper() and resultat[:1].islower():
                    resultat = resultat[0].upper() + resultat[1:]
                return resultat
    return texte


_MOTS_OUTILS = re.compile(r"\s(?:de|du|des|vos|votre|le|la|les|à|au|aux|pour|dans|sur|avec)\s", re.I)


def _trop_gourmand(m, litteraux) -> bool:
    """
    « Supprimer {0} » ne doit pas avaler « Supprimer bob de vos correspondants » :
    un motif au littéral court n'accepte pas une partie variable qui a l'air
    d'une phrase française. (La forme longue, si elle est au catalogue, passe
    avant, car les motifs les plus précis sont essayés d'abord.)
    """
    if sum(len(l) for l in litteraux) >= 14:
        return False
    return any(_MOTS_OUTILS.search(" " + v + " ") for v in m.groupdict().values())


def _traduire_valeur(valeur: str) -> str:
    """Partie variable : traduite si c'est un texte de l'interface (listes « a · b » comprises)."""
    if " · " in valeur:
        return " · ".join(_traduire_valeur(v) for v in valeur.split(" · "))
    return traduire(valeur) if (valeur in _catalogue or _TROU_POSSIBLE.search(valeur)) else valeur


_TROU_POSSIBLE = re.compile(r"\d.*\w|\w.*\d")


def tr(texte: str) -> str:
    """Alias court, pour les textes construits par le code."""
    return traduire(texte)


def marquer_brut(widget):
    """Ce widget porte un contenu de l'utilisateur ou d'un correspondant : jamais traduit."""
    widget._nkul_brut = True
    try:
        widget.setProperty("_nkul_brut", True)       # survit aux enveloppes Python neuves
    except (AttributeError, RuntimeError, TypeError):
        pass
    return widget


def _brut(objet) -> bool:
    if getattr(objet, "_nkul_brut", False):
        return True
    try:
        return bool(objet.property("_nkul_brut"))
    except (AttributeError, RuntimeError, TypeError):
        return False


class _MemoireQt:
    """
    Texte français d'origine de chaque attribut traduit, gardé DANS l'objet Qt
    (propriétés dynamiques), et non sur l'enveloppe Python.

    Pour un objet créé par Qt lui-même — l'action d'un menu de la barre, par
    exemple — PyQt peut fournir une enveloppe Python NEUVE à chaque accès : une
    mémoire rangée dans son __dict__ disparaissait, et le texte anglais restait
    au retour au français (17.8).
    """

    __slots__ = ("_objet",)

    def __init__(self, objet) -> None:
        self._objet = objet

    def get(self, cle, defaut=None):
        try:
            source = self._objet.property(f"_nkul_src_{cle}")
            traduit = self._objet.property(f"_nkul_trad_{cle}")
        except (AttributeError, RuntimeError, TypeError):
            return defaut
        if source is None or traduit is None:
            return defaut
        return (str(source), str(traduit))

    def __setitem__(self, cle, valeur) -> None:
        try:
            self._objet.setProperty(f"_nkul_src_{cle}", valeur[0])
            self._objet.setProperty(f"_nkul_trad_{cle}", valeur[1])
        except (AttributeError, RuntimeError, TypeError):
            pass


def _memoire(objet):
    return _MemoireQt(objet)


# ------------------------------------------------------------- widgets existants

def traduire_widget(w) -> None:
    """Traduit les textes d'un widget (pas de ses enfants)."""
    from PyQt5.QtWidgets import (
        QAbstractButton, QComboBox, QGroupBox, QLabel, QLineEdit, QMenu, QPlainTextEdit,
        QTabWidget, QTextEdit,
    )
    if _brut(w):
        return
    memoire = _memoire(w)

    def _poser(cle, lire, ecrire):
        actuel = lire()
        if not actuel:
            return
        ancien = memoire.get(cle)
        source = ancien[0] if ancien and ancien[1] == actuel else actuel
        nouveau = traduire(source) if LANGUE != "fr" else source
        memoire[cle] = (source, nouveau)
        if nouveau != actuel:
            ecrire(nouveau)

    if isinstance(w, QLabel):
        _poser("text", w.text, lambda t: _ORIG["QLabel.setText"](w, t))
    elif isinstance(w, QAbstractButton):
        _poser("text", w.text, lambda t: _ORIG["QAbstractButton.setText"](w, t))
    elif isinstance(w, QGroupBox):
        _poser("title", w.title, w.setTitle)
    if isinstance(w, (QLineEdit, QPlainTextEdit, QTextEdit)):
        _poser("placeholder", w.placeholderText, lambda t: _ORIG_PLACEHOLDER(w, t))
    if isinstance(w, QTabWidget):
        for i in range(w.count()):
            _poser(f"tab{i}", lambda i=i: w.tabText(i), lambda t, i=i: w.setTabText(i, t))
            _poser(f"tip{i}", lambda i=i: w.tabToolTip(i), lambda t, i=i: w.setTabToolTip(i, t))
    from PyQt5.QtWidgets import QTableWidget
    if isinstance(w, QTableWidget):
        for i in range(w.columnCount()):
            element = w.horizontalHeaderItem(i)
            if element is not None:
                _poser(f"entete{i}", element.text, element.setText)
    if isinstance(w, QComboBox):
        for i in range(w.count()):
            _poser(f"item{i}", lambda i=i: w.itemText(i), lambda t, i=i: w.setItemText(i, t))
    if isinstance(w, QMenu):
        # Le titre d'un menu EST le texte de son action (menuAction) : il est
        # traduit par elle, une seule fois. Le suivre aussi ici créait deux
        # mémoires concurrentes du même texte — au retour au français, la
        # seconde réécrivait l'anglais (barre de menus restée en anglais, 17.8).
        traduire_action(w.menuAction(), _depuis_menu=True)
        for action in w.actions():
            traduire_action(action)
    if w.isWindow():
        _poser("window", w.windowTitle, lambda t: _ORIG["QWidget.setWindowTitle"](w, t))
    _poser("tooltip", w.toolTip, lambda t: _ORIG["QWidget.setToolTip"](w, t))
    _poser("accessible", w.accessibleName, w.setAccessibleName)
    for action in w.actions():
        traduire_action(action)


def traduire_action(action, _depuis_menu: bool = False) -> None:
    if _brut(action):
        return
    memoire = _memoire(action)
    for cle, lire, ecrire in (("text", action.text, lambda t: _ORIG["QAction.setText"](action, t)),
                              ("tooltip", action.toolTip, lambda t: _ORIG["QAction.setToolTip"](action, t)),
                              ("status", action.statusTip, action.setStatusTip)):
        actuel = lire()
        if not actuel:
            continue
        ancien = memoire.get(cle)
        source = ancien[0] if ancien and ancien[1] == actuel else actuel
        nouveau = traduire(source) if LANGUE != "fr" else source
        memoire[cle] = (source, nouveau)
        if nouveau != actuel:
            ecrire(nouveau)
    menu = action.menu()
    if menu is not None and not _depuis_menu:
        traduire_widget(menu)


def traduire_arbre(racine) -> None:
    from PyQt5.QtWidgets import QWidget
    traduire_widget(racine)
    for enfant in racine.findChildren(QWidget):
        if not _brut(enfant) and not any(_brut(p) for p in _parents(enfant, racine)):
            traduire_widget(enfant)


def _parents(w, racine):
    p = w.parentWidget()
    while p is not None and p is not racine:
        yield p
        p = p.parentWidget()


class _Filtre(QObject):
    """À l'affichage de chaque widget, ses textes de constructeur sont traduits."""

    _SHOW = int(QEvent.Show)

    def eventFilter(self, objet, evenement):     # noqa: N802 - API Qt
        # Appelé pour chaque événement de l'application : sortie immédiate sauf Show.
        if evenement.type() == self._SHOW and objet.isWidgetType():
            try:
                # Une fenêtre qui s'ouvre est traduite en entier, onglets cachés compris.
                traduire_arbre(objet) if objet.isWindow() else traduire_widget(objet)
            except RuntimeError:
                pass
        return False


# ------------------------------------------------------------- appels du code

_ORIG: dict = {}
_ORIG_PLACEHOLDER = None


def _installer_interceptions() -> None:
    """Les setText & co. appelés par NKUL traduisent ce qu'ils posent."""
    global _ORIG_PLACEHOLDER
    if _ORIG:
        return
    from PyQt5.QtWidgets import QAbstractButton, QAction, QLabel, QLineEdit, QPlainTextEdit, QWidget

    def _envelopper(classe, nom):
        original = getattr(classe, nom)
        _ORIG[f"{classe.__name__}.{nom}"] = original

        def remplacant(self, texte, *args):
            if LANGUE != "fr" and isinstance(texte, str) and not _brut(self):
                traduit = traduire(texte)
                _memoire(self)[
                    {"setText": "text", "setToolTip": "tooltip",
                     "setWindowTitle": "window"}.get(nom, nom)] = (texte, traduit)
                texte = traduit
            return original(self, texte, *args)
        setattr(classe, nom, remplacant)

    for classe, nom in ((QLabel, "setText"), (QAbstractButton, "setText"),
                        (QWidget, "setToolTip"), (QWidget, "setWindowTitle"),
                        (QAction, "setText"), (QAction, "setToolTip")):
        _envelopper(classe, nom)
    _ORIG_PLACEHOLDER = lambda w, t: w.setPlaceholderText(t)  # noqa: E731
    for classe in (QLineEdit, QPlainTextEdit):
        original = classe.setPlaceholderText

        def remplacant(self, texte, _o=original):
            if LANGUE != "fr" and not _brut(self):
                texte = traduire(texte)
            return _o(self, texte)
        classe.setPlaceholderText = remplacant


def definir_langue(code: str, app=None) -> str:
    """Change la langue de l'interface, à chaud ; retourne la langue retenue."""
    global LANGUE, _catalogue, _motifs, _filtre
    code = code if code in LANGUES_INTERFACE else "fr"
    LANGUE = code
    _catalogue = CATALOGUES.get(code, {})
    _motifs = _compiler(_catalogue)
    traduire.cache_clear()
    _installer_interceptions()
    if app is None:
        from PyQt5.QtWidgets import QApplication
        app = QApplication.instance()
    if app is not None:
        if _filtre is None:
            _filtre = _Filtre()
            app.installEventFilter(_filtre)
        for fenetre in app.topLevelWidgets():
            traduire_arbre(fenetre)
    return code


# ------------------------------------------------------------- langues locales

def charger_catalogues(*dossiers) -> list[str]:
    """
    Langues supplémentaires : fichiers « <code>.json » d'un dossier (celui de
    NKUL, puis « langues » dans le dossier de données). Format :

        {"code": "ewo", "nom": "Ewondo", "traductions": {"Annuler": "…", …}}

    Une entrée vide est ignorée : le texte reste en français. Retourne les
    codes chargés. C'est ainsi qu'une communauté ajoute l'ewondo, le duala, le
    bassa, le fulfulde ou le pidgin, sans toucher au code.
    """
    import json
    from pathlib import Path
    from .traductions import CATALOGUES, LANGUES_INTERFACE
    charges = []
    for dossier in dossiers:
        if not dossier:
            continue
        for fichier in sorted(Path(dossier).glob("*.json")):
            try:
                corps = json.loads(fichier.read_text(encoding="utf-8"))
            except (OSError, ValueError):
                continue
            code = str(corps.get("code") or fichier.stem)[:12]
            nom = str(corps.get("nom") or code)[:40]
            traductions = {str(k): str(v) for k, v in (corps.get("traductions") or {}).items()
                           if isinstance(k, str) and isinstance(v, str) and v.strip()}
            if not traductions or code == "fr":
                continue
            CATALOGUES[code] = {**CATALOGUES.get(code, {}), **traductions}
            LANGUES_INTERFACE[code] = nom
            charges.append(code)
    return charges


def exporter_modele(chemin, code: str, nom: str) -> int:
    """
    Écrit un modèle de traduction : chaque texte français, l'anglais en regard
    (pour aider le traducteur), et une valeur à remplir. Retourne le nombre
    de textes.
    """
    import json
    from pathlib import Path
    from .traductions import EN
    modele = {
        "code": code, "nom": nom,
        "aide": "Remplissez chaque valeur vide. « {0} », « {1} »… sont des parties variables "
                "(un nom, un nombre) à garder telles quelles. Laissez vide ce que vous ne "
                "traduisez pas : le français s'affichera.",
        "traductions": {francais: "" for francais in EN},
        "anglais_pour_reference": dict(EN),
    }
    chemin = Path(chemin)
    chemin.parent.mkdir(parents=True, exist_ok=True)
    chemin.write_text(json.dumps(modele, ensure_ascii=False, indent=1), encoding="utf-8")
    return len(EN)
