"""
nkul/core/composants.py — Ce qui manque à ce poste, dit en clair (17.14).

Rapport du 13/11 : converti en exécutable, NKUL « ne retrouvait plus une DLL » et
la carte d'identité ne se chargeait plus, alors qu'en code source tout allait.
Une bibliothèque optionnelle absente ne fait pas échouer NKUL — elle désactive
une fonction, en silence. Ce module essaie chacune, y compris sa partie native
(DLL), et rend un bilan lisible : quelle fonction est touchée, et pourquoi.
"""

from __future__ import annotations

import importlib

# (module, partie native à éprouver, fonction touchée)
COMPOSANTS = (
    ("pyzbar.pyzbar", None, "lecture des cartes d'identité (code-barres)"),
    ("qrcode", None, "fabrication des cartes d'identité"),
    ("PIL.Image", None, "images, vignettes et cartes"),
    ("sounddevice", None, "micro et haut-parleur (appels, messages vocaux)"),
    ("av", None, "codecs des appels et des messages vocaux/vidéo"),
    ("numpy", None, "traitement de la voix"),
    ("cv2", None, "caméra des appels vidéo"),
    ("pypdfium2", None, "lecture des PDF"),
    ("spellchecker", "_correcteur", "correcteur d'orthographe"),
    ("kademlia", None, "annuaire distribué (découverte hors du réseau local)"),
    ("argon2", None, "protection renforcée de la phrase secrète"),
)

# Matériel facultatif (17.15) : listé dans le bilan, mais son absence n'est pas
# signalée au démarrage — la plupart des postes n'ont pas de radio LoRa.
FACULTATIFS = (
    ("meshtastic.serial_interface", None, "radio LoRa Meshtastic (facultatif)"),
)


def _correcteur(module) -> None:
    """Les dictionnaires sont des fichiers de données : un exécutable les oublie souvent."""
    module.SpellChecker(language="fr")


def bilan(facultatifs: bool = True) -> list[dict]:
    """[{"module", "fonction", "ok", "detail", "facultatif"}] — n'échoue jamais."""
    resultats = []
    liste = [(c, False) for c in COMPOSANTS] + ([(c, True) for c in FACULTATIFS] if facultatifs else [])
    for (nom, epreuve, fonction), facultatif in liste:
        try:
            module = importlib.import_module(nom)
            if epreuve:
                globals()[epreuve](module)
            resultats.append({"module": nom, "fonction": fonction, "ok": True, "detail": "",
                              "facultatif": facultatif})
        except BaseException as exc:          # une DLL absente lève parfois autre chose qu'ImportError
            if isinstance(exc, (KeyboardInterrupt, SystemExit)):
                raise
            detail = f"{type(exc).__name__} : {exc}"
            resultats.append({"module": nom, "fonction": fonction, "ok": False,
                              "detail": detail[:300], "facultatif": facultatif})
    return resultats


def manquants() -> list[dict]:
    return [r for r in bilan(facultatifs=False) if not r["ok"]]


def resume(liste: list[dict] | None = None) -> str:
    liste = manquants() if liste is None else liste
    if not liste:
        return "Tous les composants sont présents."
    return "Fonctions indisponibles sur ce poste :\n" + "\n".join(
        f"  · {r['fonction']} — {r['module']} : {r['detail']}" for r in liste)
