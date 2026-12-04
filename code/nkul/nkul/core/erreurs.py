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


_entete_ecrite = False


def _ecrire_journal(entree: dict) -> None:
    global _entete_ecrite
    chemin = chemin_journal()
    if chemin is None:
        return
    try:
        if chemin.exists() and chemin.stat().st_size > TAILLE_MAX_JOURNAL:
            chemin.replace(chemin.with_suffix(".log.ancien"))
        with open(chemin, "a", encoding="utf-8") as journal:
            if not _entete_ecrite:                     # une fois par session : la machine
                journal.write(f"#### session — {informations_systeme()}\n")
                _entete_ecrite = True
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


# ======================================================== filets de sécurité (17.8)
#
# Rapport de l'auteur : « l'interface s'est fermée seule », « les appels vidéo
# ferment brutalement l'application, sans qu'aucune erreur soit enregistrée ».
# Trois trous expliquaient ce silence :
#
#   1. PyQt5 : une exception Python levée dans un slot, un paintEvent ou tout
#      rappel de Qt appelle qFatal() — l'application est TUÉE sur-le-champ —
#      sauf si le programme a installé son propre sys.excepthook. NKUL n'en
#      avait pas : une seule erreur d'interface suffisait à tout fermer.
#   2. Les erreurs des fils (micro, caméra, décodage) n'étaient consignées
#      nulle part : threading.excepthook n'était pas branché.
#   3. Un plantage NATIF (PyAV, OpenCV, Qt, pilote) ne laisse aucune trace
#      Python : seul faulthandler, écrivant dans un fichier, peut en garder la
#      pile de chaque fil au moment de la chute.
#
# Plus : un marqueur de session. Présent au démarrage, il dit que la session
# précédente ne s'est pas terminée normalement — l'interface le signale, avec
# le chemin du journal à transmettre.

import faulthandler as _faulthandler
import os as _os

_fichier_plantages = None
_marqueur: Path | None = None
_filets_poses = False


def chemin_plantages() -> Path | None:
    return (_dossier / "nkul-plantages.log") if _dossier else None


def poser_filets(dossier_donnees: Path) -> dict | None:
    """
    Installe les filets ; retourne la description de la session précédente si
    elle s'est interrompue brutalement (sinon None). À appeler une fois, tôt.
    """
    global _fichier_plantages, _marqueur, _filets_poses
    configurer(dossier_donnees)
    precedente = None
    _marqueur = Path(dossier_donnees) / "session.en-cours"
    try:
        if _marqueur.exists():
            precedente = {"depuis": _marqueur.read_text(encoding="utf-8").strip(),
                          "plantages": str(chemin_plantages()),
                          "erreurs": str(chemin_journal()),
                          "derniere_pile": _derniere_pile()}
        _marqueur.write_text(time.strftime("%Y-%m-%d %H:%M:%S") + f" pid {_os.getpid()}",
                             encoding="utf-8")
    except Exception:
        pass
    if _filets_poses:
        return precedente
    _filets_poses = True

    # 3. plantages natifs : pile de tous les fils, dans un fichier dédié
    try:
        chemin = chemin_plantages()
        if chemin.exists() and chemin.stat().st_size > TAILLE_MAX_JOURNAL:
            chemin.replace(chemin.with_suffix(".log.ancien"))
        _fichier_plantages = open(chemin, "a", encoding="utf-8")
        _fichier_plantages.write(f"\n==== session ouverte le {time.strftime('%Y-%m-%d %H:%M:%S')}"
                                 f" (pid {_os.getpid()})\n{informations_systeme()}\n")
        _fichier_plantages.flush()
        _faulthandler.enable(file=_fichier_plantages, all_threads=True)
    except Exception:
        pass

    # 1. exceptions non rattrapées du fil principal (et de Qt) : consignées,
    #    montrées — l'application continue.
    def _crochet(type_exc, exc, trace):
        if issubclass(type_exc, KeyboardInterrupt):
            sys.__excepthook__(type_exc, exc, trace)
            return
        if exc.__traceback__ is None:
            exc = exc.with_traceback(trace)
        signaler("exception non rattrapée (interface)", exc)
    sys.excepthook = _crochet

    # 2. exceptions des fils
    def _crochet_fil(args):
        if args.exc_type is SystemExit:
            return
        exc = args.exc_value or args.exc_type()
        nom = getattr(args.thread, "name", "?")
        signaler(f"fil « {nom} »", exc)
    threading.excepthook = _crochet_fil

    import atexit
    atexit.register(fin_de_session)
    return precedente


def fin_de_session() -> None:
    """Fermeture normale : le marqueur disparaît (rien à signaler au prochain démarrage)."""
    try:
        if _marqueur is not None and _marqueur.exists():
            _marqueur.unlink()
        if _fichier_plantages is not None:
            _fichier_plantages.write(f"==== session fermée normalement le "
                                     f"{time.strftime('%Y-%m-%d %H:%M:%S')}\n")
            _fichier_plantages.flush()
    except Exception:
        pass


def _derniere_pile(lignes: int = 40) -> str:
    """Fin du journal des plantages : la pile de la dernière chute, s'il y en a une."""
    chemin = chemin_plantages()
    try:
        texte = chemin.read_text(encoding="utf-8", errors="replace")
    except Exception:
        return ""
    sessions = texte.split("==== session ouverte")
    derniere = sessions[-1] if sessions else ""
    if "Fatal Python error" not in derniere and "Current thread" not in derniere:
        return ""
    return "\n".join(derniere.strip().splitlines()[-lignes:])


def message_qt(genre: int, _contexte, message: str) -> None:
    """Gestionnaire des messages de Qt : avertissements et erreurs consignés."""
    noms = {0: "debug", 1: "warning", 2: "critical", 3: "fatal", 4: "info"}
    nom = noms.get(int(genre), str(genre))
    if nom in ("debug", "info"):
        return
    if "XDG_RUNTIME_DIR" in message or "propagateSizeHints" in message:
        return
    if "setGeometry: Unable to set geometry" in message:
        # Windows ajuste une fenêtre à sa taille minimale : sans conséquence,
        # et cela polluait le journal d'erreurs (rapport du 30/10).
        return
    chemin = chemin_journal()
    if chemin is None:
        return
    try:
        with open(chemin, "a", encoding="utf-8") as journal:
            journal.write(f"==== {time.strftime('%Y-%m-%d %H:%M:%S')} — Qt {nom}\n{message}\n\n")
        if nom == "fatal" and _fichier_plantages is not None:
            _fichier_plantages.write(f"Qt fatal : {message}\n")
            _faulthandler.dump_traceback(file=_fichier_plantages, all_threads=True)
            _fichier_plantages.flush()
    except Exception:
        pass



# ================================================ journal des notifications (17.11)
#
# Demande de l'auteur : que TOUS les messages montrés — information, attention,
# alerte, erreur — soient consignés, avec les informations système qui aident
# à comprendre un incident. Les notifications de l'interface passent ici.

NIVEAUX = ("info", "attention", "alerte", "erreur")
_messages: collections.deque = collections.deque(maxlen=500)


def chemin_messages() -> Path | None:
    return (_dossier / "nkul-messages.log") if _dossier else None


def niveau_probable(texte: str) -> str:
    """Niveau déduit du texte, pour les notifications qui n'en précisent pas."""
    bas = texte.lower()
    if any(m in bas for m in ("impossible", "échec", "erreur", "illisible", "indéchiffrable",
                              "rejeté", "corrompu", "plantage", "refusé")):
        return "erreur"
    if any(m in bas for m in ("attention", "injoignable", "hors ligne", "visible", "bloqué",
                              "expiré", "absent", "manqué", "aucun")):
        return "attention"
    return "info"


def consigner_message(texte: str, niveau: str = "info") -> dict:
    niveau = niveau if niveau in NIVEAUX else "info"
    entree = {"quand": time.strftime("%Y-%m-%d %H:%M:%S"), "niveau": niveau, "texte": texte}
    with _verrou:
        _messages.append(entree)
    chemin = chemin_messages()
    if chemin is not None:
        try:
            if chemin.exists() and chemin.stat().st_size > TAILLE_MAX_JOURNAL:
                chemin.replace(chemin.with_suffix(".log.ancien"))
            with open(chemin, "a", encoding="utf-8") as journal:
                journal.write(f"{entree['quand']}  {niveau.upper():<9}  {texte}\n")
        except Exception:
            pass
    return entree


def messages_recents(niveau_min: str = "info", nombre: int = 200) -> list[dict]:
    rang = NIVEAUX.index(niveau_min) if niveau_min in NIVEAUX else 0
    with _verrou:
        return [m for m in _messages if NIVEAUX.index(m["niveau"]) >= rang][-nombre:]


def informations_systeme() -> str:
    """Ce qu'il faut savoir de la machine pour comprendre un incident."""
    import platform
    lignes = [f"NKUL {_version()} · Python {platform.python_version()} · "
              f"{platform.system()} {platform.release()} ({platform.version()[:40]}) · "
              f"{platform.machine()} · {os_cpu()} cœurs"]
    modules = []
    for nom, attribut in (("PyQt5.QtCore", "PYQT_VERSION_STR"), ("av", "__version__"),
                          ("numpy", "__version__"), ("sounddevice", "__version__"),
                          ("cv2", "__version__"), ("nacl", "__version__"), ("qasync", "__version__")):
        try:
            module = __import__(nom, fromlist=["_"])
            modules.append(f"{nom.split('.')[0]} {getattr(module, attribut, '?')}")
        except Exception:
            modules.append(f"{nom.split('.')[0]} absent")
    lignes.append(" · ".join(modules))
    return "\n".join(lignes)


def os_cpu() -> int:
    import os
    return os.cpu_count() or 0


def _version() -> str:
    try:
        import nkul
        return nkul.__version__
    except Exception:
        return "?"
