#!/usr/bin/env python3
"""
main.py — Point d'entrée de FreeTrade.

Analyse les arguments, charge la configuration, obtient la phrase secrète,
démarre le noyau puis passe la main à l'interface console.

    python main.py --config config.json
    python main.py --data ./alice --port 8468 --transport-port 9468
    python main.py --config config.json --tor
"""

from __future__ import annotations

import argparse
import asyncio
import getpass
import os
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

from freetrade.core.kernel import ConfigManager, Kernel, KernelError  # noqa: E402
from freetrade.ui.console import ConsoleInterface  # noqa: E402


def parse_args(argv=None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        prog="freetrade",
        description="Messagerie pair-à-pair décentralisée et chiffrée de bout en bout.",
        formatter_class=argparse.RawDescriptionHelpFormatter,
        epilog="Une fois démarré, tapez /help pour la liste des commandes.",
    )
    parser.add_argument("--config", type=Path, help="fichier de configuration JSON")
    parser.add_argument("--data", type=Path, default=Path("."),
                        help="répertoire de données (identité, base, sel)")
    parser.add_argument("--port", type=int, help="port UDP du DHT")
    parser.add_argument("--transport-port", type=int, help="port TCP du transport")
    parser.add_argument("--bootstrap", action="append", default=[],
                        metavar="HÔTE:PORT", help="nœud d'amorçage DHT (répétable)")
    parser.add_argument("--alias", help="nom local du nœud")
    parser.add_argument("--tor", action="store_true", help="activer le routage Tor")
    parser.add_argument("--no-dht", action="store_true", help="désactiver le DHT")
    parser.add_argument("--no-ipfs", action="store_true", help="désactiver IPFS")
    parser.add_argument("--no-color", action="store_true", help="désactiver la couleur")
    parser.add_argument("--gui", action="store_true",
                        help="lancer l'interface graphique Qt au lieu de la console")
    parser.add_argument("--pow", type=int, metavar="N",
                        help="difficulté de la preuve de travail (0 à 8)")
    parser.add_argument("--passphrase-env", metavar="VARIABLE",
                        help="lire la phrase secrète depuis une variable d'environnement")
    return parser.parse_args(argv)


def build_config(args: argparse.Namespace) -> ConfigManager:
    """Configuration en couches : défauts, fichier, puis arguments."""
    config = ConfigManager.load(args.config)
    if args.port:
        config.set("network.dht_port", args.port)
        if not args.transport_port:
            config.set("network.transport_port", args.port + 1000)
    if args.transport_port:
        config.set("network.transport_port", args.transport_port)
    if args.alias:
        config.set("node.alias", args.alias)
    if args.tor:
        config.set("tor.enabled", True)
    if args.no_dht:
        config.set("network.enable_dht", False)
    if args.no_ipfs:
        config.set("ipfs.enabled", False)
        config.set("network.enable_ipfs_discovery", False)
    if args.no_color:
        config.set("ui.color", False)
    if args.pow is not None:
        config.set("security.pow_difficulty", args.pow)
    if args.bootstrap:
        nodes = list(config.get("network.bootstrap_nodes") or [])
        for entry in args.bootstrap:
            try:
                host, port = entry.rsplit(":", 1)
                nodes.append([host, int(port)])
            except ValueError:
                print(f"  Nœud d'amorçage ignoré (format hôte:port attendu) : {entry}")
        config.set("network.bootstrap_nodes", nodes)
    return config


def obtain_passphrase(args: argparse.Namespace, data_dir: Path, keyfile: str) -> str:
    """
    Obtient la phrase secrète protégeant l'identité et la base.

    À la création, elle est demandée deux fois : une faute de frappe rendrait
    l'identité définitivement inaccessible.
    """
    if args.passphrase_env:
        value = os.environ.get(args.passphrase_env)
        if not value:
            print(f"  Variable d'environnement vide ou absente : {args.passphrase_env}")
            sys.exit(2)
        return value

    exists = (data_dir / keyfile).exists()
    if exists:
        return getpass.getpass("  Phrase secrète : ")

    print("  Aucune identité trouvée : une nouvelle va être créée.")
    print("  Cette phrase protège votre clé privée et votre historique.")
    print("  Elle n'est stockée nulle part : sa perte est définitive.")
    print()
    while True:
        first = getpass.getpass("  Nouvelle phrase secrète : ")
        if len(first) < 8:
            print("  Trop courte : 8 caractères au minimum.")
            continue
        if first != getpass.getpass("  Confirmation            : "):
            print("  Les deux saisies diffèrent.")
            continue
        return first


async def run(args: argparse.Namespace) -> int:
    config = build_config(args)
    errors = config.validate()
    if errors:
        print("  Configuration invalide :")
        for error in errors:
            print(f"    · {error}")
        return 2

    data_dir = args.data.resolve()
    data_dir.mkdir(parents=True, exist_ok=True)
    passphrase = obtain_passphrase(args, data_dir,
                                   config.get("node.identity_file", "identity.key"))

    kernel = Kernel(config, data_dir)
    try:
        report = await kernel.boot(passphrase)
    except KernelError as exc:
        print(f"\n  Démarrage impossible : {exc}")
        return 5
    except Exception as exc:
        print(f"\n  Erreur inattendue au démarrage : {exc}")
        return 1

    console = ConsoleInterface(kernel, passphrase)
    try:
        await console.run(report)
    except KeyboardInterrupt:
        pass
    finally:
        print("  Arrêt du nœud…")
        await kernel.shutdown()
        print("  État persisté. Au revoir.")
    return 0


def main() -> None:
    args = parse_args()

    if args.gui:
        # L'interface graphique pilote sa propre boucle d'événements : elle
        # fusionne celle de Qt et celle d'asyncio, et ne peut donc pas être
        # lancée depuis asyncio.run().
        from freetrade.ui.qt import run_gui

        config = build_config(args)
        errors = config.validate()
        if errors:
            print("  Configuration invalide :")
            for error in errors:
                print(f"    · {error}")
            sys.exit(2)
        sys.exit(run_gui(config, args.data))

    try:
        sys.exit(asyncio.run(run(args)))
    except KeyboardInterrupt:
        print()
        sys.exit(0)


if __name__ == "__main__":
    main()
