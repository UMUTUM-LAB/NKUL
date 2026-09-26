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
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

from nkul.core.kernel import ConfigManager  # noqa: E402


def parse_args(argv=None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        prog="nkul-gui",
        description="NKUL — le tambour qui parle. Messagerie pair-à-pair chiffrée.",
        epilog="Pour l'interface console : python console.py")
    parser.add_argument("--data", type=Path, default=Path("."),
                        help="répertoire de données : identité, base, réglages")
    parser.add_argument("--config", type=Path,
                        help="fichier de configuration (par défaut : <data>/config.json)")
    parser.add_argument("--port", type=int, help="port UDP du DHT")
    parser.add_argument("--transport-port", type=int, help="port TCP du transport")
    parser.add_argument("--no-dht", action="store_true", help="désactiver l'annuaire")
    parser.add_argument("--no-ipfs", action="store_true", help="désactiver IPFS")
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

    sys.exit(run_gui(config, args.data))


if __name__ == "__main__":
    main()
