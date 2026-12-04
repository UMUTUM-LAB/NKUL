"""
nkul/core/parefeu.py — Le pare-feu de Windows et NKUL (17.14).

Rapport du 13/11 : converti en exécutable, NKUL ne voyait plus aucun nœud sur
le point d'accès d'un téléphone — en code source, si. Pour Windows, NKUL.exe
est un NOUVEAU programme : à son premier lancement, la fenêtre du pare-feu ne
propose par défaut que les réseaux privés. Or le point d'accès d'un téléphone
est classé « Public » : les annonces et les connexions entrantes y sont
bloquées, et Windows enregistre même une règle de BLOCAGE pour le programme —
qu'une règle d'autorisation ajoutée ensuite ne lève pas (le blocage l'emporte).

Ce module vérifie la situation et la corrige, avec l'accord de l'utilisateur
(fenêtre d'administration de Windows) : il retire les règles de NKUL et en
pose une seule, qui autorise l'entrée sur tous les réseaux.
"""

from __future__ import annotations

import subprocess
import sys

NOM_REGLE = "NKUL"


def concerne() -> bool:
    return sys.platform.startswith("win")


def programme() -> str:
    """Le programme que le pare-feu voit : NKUL.exe, ou l'interpréteur Python."""
    return sys.executable


def _netsh(*arguments: str) -> tuple[int, str]:
    try:
        sortie = subprocess.run(
            ["netsh", "advfirewall", "firewall", *arguments],
            capture_output=True, timeout=15,
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
        texte = (sortie.stdout or b"").decode("cp850", "replace")
        return sortie.returncode, texte
    except Exception as exc:  # noqa: BLE001
        return -1, str(exc)


def etat() -> dict:
    """
    {"concerne", "autorise", "bloque", "detail"} — autorisé : une règle
    d'entrée « Autoriser » couvre ce programme sur tous les profils ; bloqué :
    une règle « Bloquer » le vise (elle l'emporte sur toute autorisation).
    """
    if not concerne():
        return {"concerne": False, "autorise": True, "bloque": False, "detail": ""}
    code, texte = _netsh("show", "rule", "name=all", "dir=in", "verbose")
    if code != 0:
        return {"concerne": True, "autorise": False, "bloque": False,
                "detail": "règles du pare-feu illisibles"}
    cible = programme().lower()
    autorise = bloque = False
    profils_autorises: set[str] = set()
    for bloc in texte.split("\r\n\r\n") if "\r\n" in texte else texte.split("\n\n"):
        bas = bloc.lower()
        if cible not in bas:
            continue
        action_bloquer = any(m in bas for m in ("block", "bloquer"))
        if action_bloquer:
            bloque = True
        else:
            autorise = True
            for profil in ("domain", "private", "public", "domaine", "privé", "public", "any", "tous"):
                if profil in bas:
                    profils_autorises.add(profil)
    tous = bool(profils_autorises & {"any", "tous"}) or {"public"} <= profils_autorises
    return {"concerne": True, "autorise": autorise and tous and not bloque, "bloque": bloque,
            "detail": "" if (autorise and tous and not bloque) else
            ("une règle bloque NKUL" if bloque else
             "NKUL n'est pas autorisé sur les réseaux publics (point d'accès d'un téléphone)"
             if autorise else "aucune règle n'autorise NKUL")}


# Caractères que cmd.exe interprète même entre guillemets : un chemin qui en
# contient pourrait détourner la commande exécutée en administrateur.
CARACTERES_REFUSES = set('"%^\r\n')


def chemin_sur(chemin: str) -> bool:
    return bool(chemin) and not (set(chemin) & CARACTERES_REFUSES)


def commande_correction() -> str:
    """La commande exécutée en administrateur (montrée à l'utilisateur, pour transparence)."""
    prog = programme()
    if not chemin_sur(prog):
        raise ValueError("chemin du programme inutilisable dans une commande d'administration")
    return (f'netsh advfirewall firewall delete rule name=all program="{prog}" & '
            f'netsh advfirewall firewall add rule name="{NOM_REGLE}" dir=in action=allow '
            f'program="{prog}" enable=yes profile=any')


def corriger() -> bool:
    """
    Demande à Windows d'exécuter la correction en administrateur (fenêtre de
    contrôle de compte). Retourne True si la demande a été acceptée.
    """
    if not concerne() or not chemin_sur(programme()):
        return False
    try:
        import ctypes
        resultat = ctypes.windll.shell32.ShellExecuteW(
            None, "runas", "cmd.exe", f'/c {commande_correction()}', None, 0)
        return int(resultat) > 32
    except Exception:  # noqa: BLE001
        return False
