"""
nkul/core/erreurs.py — Signalement des erreurs internes.

Trois endroits du code avalaient toute exception sans laisser de trace : le bus
d'événements, le traitement d'une trame reçue, et le routage d'un message. Le
principe était défendable — une trame hostile ne doit jamais interrompre le
service — mais il rendait invisible toute erreur de PROGRAMMATION. Pire, le
routage étiquetait une telle erreur « échec de déchiffrement » et en faisait
payer le correspondant : trois bugs de notre fait, et il était banni.

Désormais, une erreur interne est :
  • consignée avec sa trace complète dans `nkul-erreurs.log` ;
  • affichée dans le terminal, au plus une fois par minute pour une même cause ;
  • annoncée à l'interface, qui la montre à l'utilisateur ;
  • conservée en mémoire pour la commande /erreurs.

Elle ne sanctionne JAMAIS le correspondant : ce n'est pas lui qui a échoué.
"""

from __future__ import annotations

import collections
import sys
import threading
import time
import traceback
from pathlib import Path

TAILLE_MAX_JOURNAL = 1_000_000          # un mégaoctet, puis le journal repart
INTERVALLE_TERMINAL_S = 60.0

_dossier: Path | None = None
_recentes: collections.deque = collections.deque(maxlen=20)
_derniers_affichages: dict[tuple, float] = {}
_verrou = threading.Lock()
_abonne = None                          # fonction de l'interface, facultative
_dans_signalement = threading.local()


def configurer(dossier_donnees: Path, abonne=None) -> Path:
    """Fixe le dossier du journal (et, éventuellement, un abonné à prévenir)."""
    global _dossier, _abonne
    _dossier = Path(dossier_donnees)
    if abonne is not None:
        _abonne = abonne
    return chemin_journal()


def abonner(fonction) -> None:
    """L'interface s'abonne pour être prévenue de chaque erreur interne."""
    global _abonne
    _abonne = fonction


def chemin_journal() -> Path | None:
    return (_dossier / "nkul-erreurs.log") if _dossier else None


def signaler(contexte: str, exc: BaseException) -> None:
    """
    Consigne une erreur interne. Ne lève jamais.

    `contexte` dit ce que faisait le nœud : « routage d'un HANDSHAKE_INIT »,
    « abonné de peer.authenticated »… — c'est ce qui rend la trace exploitable.
    """
    # Un abonné qui échoue à son tour ne doit pas relancer un signalement.
    if getattr(_dans_signalement, "actif", False):
        return
    _dans_signalement.actif = True
    try:
        trace = "".join(traceback.format_exception(type(exc), exc, exc.__traceback__))
        horodatage = time.strftime("%Y-%m-%d %H:%M:%S")
        entree = {"quand": horodatage, "contexte": contexte,
                  "type": type(exc).__name__, "message": str(exc)[:300],
                  "trace": trace}
        with _verrou:
            _recentes.append(entree)
        _ecrire_journal(entree)
        _afficher_terminal(entree)
        if _abonne is not None:
            try:
                _abonne(entree)
            except Exception:
                pass
    except Exception:
        pass
    finally:
        _dans_signalement.actif = False


def recentes(nombre: int = 5) -> list[dict]:
    with _verrou:
        return list(_recentes)[-nombre:]


def _ecrire_journal(entree: dict) -> None:
    chemin = chemin_journal()
    if chemin is None:
        return
    try:
        if chemin.exists() and chemin.stat().st_size > TAILLE_MAX_JOURNAL:
            chemin.replace(chemin.with_suffix(".log.ancien"))
        with open(chemin, "a", encoding="utf-8") as journal:
            journal.write(f"==== {entree['quand']} — {entree['contexte']}\n")
            journal.write(entree["trace"])
            journal.write("\n")
    except Exception:
        pass


def _afficher_terminal(entree: dict) -> None:
    cle = (entree["contexte"], entree["type"])
    maintenant = time.monotonic()
    if maintenant - _derniers_affichages.get(cle, 0.0) < INTERVALLE_TERMINAL_S:
        return
    _derniers_affichages[cle] = maintenant
    flux = sys.stderr or sys.stdout
    if flux is None:                    # pythonw : pas de terminal
        return
    try:
        flux.write(f"\n  ⚠ ERREUR INTERNE — {entree['contexte']}\n")
        flux.write("    " + entree["trace"].replace("\n", "\n    ").rstrip() + "\n")
        chemin = chemin_journal()
        if chemin is not None:
            flux.write(f"    (consignée dans {chemin})\n")
        flux.flush()
    except Exception:
        pass


def gestionnaire_boucle(loop, contexte: dict) -> None:
    """Gestionnaire d'exceptions asyncio : les tâches qui échouent sans témoin."""
    exc = contexte.get("exception")
    message = contexte.get("message", "exception non récupérée dans une tâche")
    if exc is None:
        return
    signaler(f"boucle asyncio — {message}", exc)
