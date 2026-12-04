#!/usr/bin/env python3
"""
gui.py — Lancement de l'interface graphique NKUL.

Point d'entrée unique de l'application de bureau. Il n'expose que ce qui a du
sens pour un usage graphique : le répertoire de données et quelques dérogations
de diagnostic.

    python gui.py
    python gui.py --data ./mon-noeud

Pour la console, employez console.py. Les deux partagent le même noyau et les
mêmes données : un même répertoire s'ouvre indifféremment avec l'une ou l'autre.
"""

from __future__ import annotations

import argparse
import contextlib
import os
import sys
from pathlib import Path

# Exécutable sans console (PyInstaller --noconsole) : sys.stdout et sys.stderr
# valent None, et la première écriture — une trace, un avertissement — fait
# tomber le programme. On les dirige vers le néant ; les journaux de NKUL
# (nkul-erreurs.log…) restent la trace de référence.
for _flux in ("stdout", "stderr"):
    if getattr(sys, _flux) is None:
        setattr(sys, _flux, open(os.devnull, "w", encoding="utf-8"))

EMPAQUETE = bool(getattr(sys, "frozen", False))
if not EMPAQUETE:
    sys.path.insert(0, str(Path(__file__).resolve().parent))

from nkul.core.kernel import ConfigManager  # noqa: E402


def dossier_donnees_par_defaut() -> Path:
    """
    En code source : le dossier courant (inchangé). En exécutable (17.14) : le
    dossier de l'utilisateur, %LOCALAPPDATA%\\NKUL sous Windows — jamais le
    dossier du programme. Copier NKUL d'une machine à l'autre copiait aussi son
    identité : les deux postes portaient le même identifiant et ne se voyaient
    pas (rapport du 13/11). Un dossier de programme qui contient déjà une
    identité (versions précédentes) reste employé, pour ne rien perdre.
    """
    if not EMPAQUETE:
        return Path(".")
    a_cote = Path(sys.executable).resolve().parent
    if (a_cote / "identity.key").exists():
        return a_cote
    racine = os.environ.get("LOCALAPPDATA") or os.environ.get("XDG_DATA_HOME") \
        or str(Path.home() / ".local" / "share")
    dossier = Path(racine) / "NKUL"
    dossier.mkdir(parents=True, exist_ok=True)
    return dossier


def parse_args(argv=None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        prog="nkul-gui",
        description="NKUL — le tambour qui parle. Messagerie pair-à-pair chiffrée.",
        epilog="Pour l'interface console : python console.py")
    parser.add_argument("--data", type=Path, default=dossier_donnees_par_defaut(),
                        help="répertoire de données : identité, base, réglages")
    parser.add_argument("--config", type=Path,
                        help="fichier de configuration (par défaut : <data>/config.json)")
    parser.add_argument("--port", type=int, help="port UDP du DHT")
    parser.add_argument("--transport-port", type=int, help="port TCP du transport")
    parser.add_argument("--no-dht", action="store_true", help="désactiver l'annuaire")
    parser.add_argument("--no-ipfs", action="store_true", help="désactiver IPFS")
    parser.add_argument("--verifier-composants", action="store_true",
                        help="liste les fonctions disponibles sur ce poste, puis quitte")
    parser.add_argument("--attendre-fermeture", action="store_true",
                        help=argparse.SUPPRESS)          # relance après une restauration
    parser.add_argument("--pow", type=int, metavar="N",
                        help="difficulté de la preuve de travail (0 à 8)")
    return parser.parse_args(argv)


def build_config(args: argparse.Namespace) -> ConfigManager:
    """Configuration en couches : défauts, fichier du répertoire, arguments."""
    chemin = args.config
    if chemin is None:
        candidat = Path(args.data) / "config.json"
        if candidat.exists():
            chemin = candidat
    config = ConfigManager.load(chemin)

    if args.port:
        config.set("network.dht_port", args.port)
        config.set("network.ports_explicites", True)
        if not args.transport_port:
            config.set("network.transport_port", args.port + 1000)
    if args.transport_port:
        config.set("network.transport_port", args.transport_port)
        config.set("network.ports_explicites", True)
    if args.no_dht:
        config.set("network.enable_dht", False)
    if args.no_ipfs:
        config.set("ipfs.enabled", False)
        config.set("network.enable_ipfs_discovery", False)
    if args.pow is not None:
        config.set("security.pow_difficulty", args.pow)
    return config


def main() -> None:
    args = parse_args()
    if args.verifier_composants:
        from nkul.core import composants
        import nkul
        lignes = [f"NKUL {nkul.__version__} — composants"]
        for r in composants.bilan():
            lignes.append(f"  {'OK    ' if r['ok'] else ('—     ' if r.get('facultatif') else 'ABSENT')}"
                          f"  {r['fonction']}  ({r['module']})"
                          + (f"\n          {r['detail']}" if r["detail"] and not r.get("facultatif") else ""))
        lignes.append(composants.resume().splitlines()[0])
        texte = "\n".join(lignes)
        print(texte)
        sys.stdout.flush()
        if EMPAQUETE:
            # Un exécutable sans console n'a pas toujours de sortie lisible :
            # le bilan est aussi écrit à côté du programme.
            with contextlib.suppress(OSError):
                (Path(sys.executable).parent / "composants.txt").write_text(texte + "\n", encoding="utf-8")
        return

    try:
        from nkul.ui.qt import HAS_QT, run_gui
    except ImportError:
        HAS_QT, run_gui = False, None

    if not HAS_QT:
        print("L'interface graphique exige PyQt5 et qasync :\n"
              "    pip install PyQt5 qasync\n\n"
              "L'interface console reste disponible : python console.py")
        sys.exit(7)

    config = build_config(args)
    erreurs = config.validate()
    if erreurs:
        print("  Configuration invalide :")
        for erreur in erreurs:
            print(f"    · {erreur}")
        sys.exit(2)

    sys.exit(run_gui(config, args.data, attendre_fermeture=args.attendre_fermeture))


if __name__ == "__main__":
    main()
