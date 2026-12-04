#!/usr/bin/env python3
"""
console.py — Lancement de l'interface console NKUL.

Point d'entrée du mode terminal : utilisable en connexion distante, sur une
machine sans environnement graphique, et scriptable. C'est l'interface la plus
complète — les soixante-cinq commandes y sont accessibles.

    python console.py --data ./alice
    python console.py --data ./alice --port 8468 --tor

Pour l'interface de bureau : python gui.py
"""

from __future__ import annotations

import argparse
import asyncio
import getpass
import os
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

from nkul.core.kernel import ConfigManager, Kernel, KernelError  # noqa: E402
from nkul.ui.console import ConsoleInterface  # noqa: E402


def parse_args(argv=None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        prog="nkul-console",
        description="Messagerie pair-à-pair décentralisée et chiffrée de bout en bout.",
        formatter_class=argparse.RawDescriptionHelpFormatter,
        epilog="Une fois démarré, tapez /help pour la liste des commandes.\n"
               "Pour l'interface graphique : python gui.py",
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
    parser.add_argument("--pow", type=int, metavar="N",
                        help="difficulté de la preuve de travail (0 à 8)")
    parser.add_argument("--passphrase-env", metavar="VARIABLE",
                        help="lire la phrase secrète depuis une variable d'environnement")
    return parser.parse_args(argv)


def build_config(args: argparse.Namespace) -> ConfigManager:
    """
    Configuration en couches : défauts, fichier, puis arguments.

    Sans « --config », le fichier du répertoire de données est employé. Il
    était auparavant écrit mais jamais relu : tout réglage fait depuis
    l'interface — le nom du nœud, l'activation de Tor — était perdu au
    redémarrage suivant, sans que rien ne le signale.
    """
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

    import nkul
    print(f"  NKUL {nkul.__version__} — console — {data_dir}")
    data_dir.mkdir(parents=True, exist_ok=True)
    from nkul.core import erreurs
    from nkul.core.storage import sauvegarde as _sauvegarde
    bilan = _sauvegarde.appliquer_restauration_en_attente(data_dir)   # avant toute ouverture (17.11)
    if bilan:
        print("  " + (bilan.get("erreur") or
                      f"Restauration appliquée ; état précédent conservé : {bilan.get('ancien_dossier')}"))
    interrompue = erreurs.poser_filets(data_dir)      # plantages consignés (17.8)
    if interrompue:
        print(f"  ⚠ La session précédente ne s'est pas terminée normalement. "
              f"Journal à transmettre : {interrompue['plantages']}")
    kernel = Kernel(config, data_dir)
    try:
        report = await kernel.boot(passphrase)
        # En console, la boucle asyncio tourne déjà à son régime normal :
        # les tâches de fond peuvent démarrer aussitôt.
        await kernel.start_background()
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

    # Sous Windows, préférer la boucle par sélecteur : elle évite les
    # incompatibilités du proactor IOCP avec certaines piles réseau. Sans effet
    # sur les autres systèmes.
    if sys.platform.startswith("win"):
        try:
            asyncio.set_event_loop_policy(asyncio.WindowsSelectorEventLoopPolicy())
        except AttributeError:
            pass

    try:
        sys.exit(asyncio.run(run(args)))
    except KeyboardInterrupt:
        print()
        sys.exit(0)


if __name__ == "__main__":
    main()
