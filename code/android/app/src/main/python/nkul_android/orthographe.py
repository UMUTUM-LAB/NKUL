"""
nkul_android.orthographe — Correcteur d'orthographe hors ligne, comme sur PC.

Mêmes dictionnaires (pyspellchecker, fréquences de mots, licence MIT) et mêmes
règles que nkul/ui/qt/orthographe.py : français ET anglais (un mot est accepté
s'il figure dans l'un des deux), noms propres, sigles, nombres, liens,
commandes et élisions respectés, dictionnaire personnel. Aucune frappe ne
quitte le téléphone — pas même vers le correcteur du clavier.

Auteur : Metsiem Éric Gabriel
"""

from __future__ import annotations

import re
import threading
from pathlib import Path

ELISIONS = {"l", "d", "j", "m", "n", "s", "t", "c", "qu", "jusqu", "lorsqu",
            "puisqu", "quoiqu", "presqu", "quelqu"}
MOT = re.compile(r"[^\W\d_](?:[\w’'-]*[^\W_])?", re.UNICODE)
_IGNORER = re.compile(r"^(?:https?://|www\.|/|@|#)")


class Correcteur:
    def __init__(self, langues=("fr", "en"), dictionnaire_perso: Path | None = None) -> None:
        self.langues = list(langues) or ["fr"]
        self.chemin_perso = Path(dictionnaire_perso) if dictionnaire_perso else None
        self.perso: set[str] = set()
        self.ignores: set[str] = set()
        self._dicos: list = []
        self.charge = False
        self.erreur = ""
        self._verrou = threading.Lock()
        if self.chemin_perso and self.chemin_perso.exists():
            try:
                self.perso = {l.strip().lower() for l in
                              self.chemin_perso.read_text(encoding="utf-8").splitlines() if l.strip()}
            except OSError:
                pass

    def charger(self) -> None:
        """Les dictionnaires se chargent en arrière-plan (quelques secondes sur téléphone)."""
        threading.Thread(target=self._charger, daemon=True, name="nkul-orthographe").start()

    def _charger(self) -> None:
        try:
            from spellchecker import SpellChecker
            dicos = [SpellChecker(language=l, distance=1) for l in self.langues]
            with self._verrou:
                self._dicos = dicos
                self.charge = True
        except Exception as erreur:  # noqa: BLE001
            self.erreur = f"Correcteur indisponible : {erreur}"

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

    def suggestions(self, mot: str, nombre: int = 4) -> list[str]:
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
            if _IGNORER.match(brut) or "@" in brut or re.search(r"\w\.\w", brut):
                continue
            for m in MOT.finditer(brut):
                if not self.est_correct(m.group(0)):
                    resultat.append((jeton.start() + m.start(), len(m.group(0)), m.group(0)))
        return resultat

    def ajouter(self, mot: str) -> None:
        self.perso.add(mot.lower().replace("’", "'"))
        if self.chemin_perso:
            try:
                self.chemin_perso.parent.mkdir(parents=True, exist_ok=True)
                self.chemin_perso.write_text("\n".join(sorted(self.perso)) + "\n", encoding="utf-8")
            except OSError:
                pass


CORRECTEUR: Correcteur | None = None


def preparer(dossier: str, langues=("fr", "en")) -> None:
    global CORRECTEUR
    if CORRECTEUR is None:
        CORRECTEUR = Correcteur(langues, Path(dossier) / "orthographe-perso.txt")
        CORRECTEUR.charger()
