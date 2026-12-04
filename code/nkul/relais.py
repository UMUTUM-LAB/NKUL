#!/usr/bin/env python3
"""
relais.py — Un nœud NKUL qui ne fait que relayer : pour un serveur (VPS).

Votre adresse IP reste cachée à vos correspondants si vos messages et vos
appels passent par un relais. Un correspondant de confiance peut jouer ce
rôle ; votre propre serveur le joue mieux : toujours allumé, bien connecté,
et vous seul en connaissez les journaux.

    python relais.py --data ./relais --port 9468 --hote-public 198.51.100.7

Au premier lancement, le nœud crée son identité et affiche la ligne à copier
dans Réglages › Réseau › Relais de vos postes :

    <identifiant>@198.51.100.7:9468

Pare-feu du serveur : ouvrez le port TCP (--port) et le port UDP des appels
(--port-udp, 9469 par défaut).

Accès :
  --pour tous       (défaut ici) quiconque s'inscrit — pour un relais partagé ;
  --pour contacts   seulement les postes que vous aurez ajoutés (/add) ;
et --liste-blanche contacts referme tout le reste.

Le relais ne lit rien : messages scellés pour leur destinataire, appels
chiffrés de bout en bout. Il voit qui parle à qui, et quand.
"""

from __future__ import annotations

import argparse
import asyncio
import getpass
import os
import signal
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

from nkul.core.kernel import ConfigManager, Kernel, KernelError  # noqa: E402


def parse_args(argv=None) -> argparse.Namespace:
    p = argparse.ArgumentParser(prog="nkul-relais",
                                description="Relais NKUL : adresse cachée pour vos postes.")
    p.add_argument("--data", type=Path, default=Path("./relais"), help="dossier de données")
    p.add_argument("--port", type=int, default=9468, help="port TCP de la messagerie")
    p.add_argument("--port-udp", type=int, default=9469, help="port UDP des appels")
    p.add_argument("--hote-public", help="adresse IP ou nom public du serveur")
    p.add_argument("--pour", choices=("tous", "contacts", "approuves"), default="tous",
                   help="qui peut s'inscrire")
    p.add_argument("--liste-blanche", choices=("off", "contacts", "approuves"), default="off")
    p.add_argument("--passphrase-env", metavar="VARIABLE",
                   help="phrase secrète lue dans une variable d'environnement (service)")
    p.add_argument("--rapport", type=int, default=300, metavar="S",
                   help="intervalle du rapport d'activité, en secondes")
    return p.parse_args(argv)


def configuration(args) -> ConfigManager:
    chemin = args.data / "config.json"
    config = ConfigManager.load(chemin if chemin.exists() else None)
    config.set("network.transport_host", "0.0.0.0")
    config.set("network.transport_port", args.port)
    config.set("network.dht_port", args.port + 1000)
    config.set("network.ports_explicites", True)
    config.set("network.enable_lan_discovery", False)
    config.set("network.annoncer_ip_publique", True)
    config.set("relais.servir", args.pour)
    config.set("relais.adresse_cachee", False)       # un relais ne se cache pas derrière un autre
    config.set("relais.port_udp", args.port_udp)
    config.set("securite.liste_blanche", args.liste_blanche)
    config.set("anonymity.relay_policy", "open" if args.pour == "tous" else "contacts")
    if args.hote_public:
        config.set("relais.hote_public", args.hote_public)
    config.set("ipfs.enabled", False)
    return config


async def principal(args) -> int:
    args.data.mkdir(parents=True, exist_ok=True)
    if args.passphrase_env:
        phrase = os.environ.get(args.passphrase_env, "")
    else:
        phrase = getpass.getpass("Phrase secrète du relais : ")
    if len(phrase) < 8:
        print("Phrase secrète trop courte (huit caractères au moins).")
        return 2
    noyau = Kernel(configuration(args), args.data)
    try:
        await noyau.boot(phrase)
    except KernelError as erreur:
        print(f"Démarrage impossible : {erreur}")
        return 1
    await noyau.start_background()
    port_udp = await noyau.serveur_relais.demarrer_udp("0.0.0.0", args.port_udp)
    hote = noyau.hote_public()
    print("Relais NKUL prêt.")
    print(f"  messagerie : TCP {noyau.transport.port}   appels : UDP {port_udp}")
    print("  À copier dans Réglages › Réseau › Relais de vos postes :")
    print(f"    {noyau.identity.peer_id}@{hote}:{noyau.transport.port}")

    arret = asyncio.Event()
    for sig in (signal.SIGINT, signal.SIGTERM):
        try:
            asyncio.get_running_loop().add_signal_handler(sig, arret.set)
        except (NotImplementedError, RuntimeError):
            pass                                     # Windows : Ctrl+C lève KeyboardInterrupt
    try:
        while not arret.is_set():
            try:
                await asyncio.wait_for(arret.wait(), args.rapport)
            except asyncio.TimeoutError:
                etat = noyau.serveur_relais.etat()
                print(f"[{time.strftime('%H:%M:%S')}] inscrits {len(etat['inscrits'])} · "
                      f"trames {etat['trames']} · passages d'appel {etat['passages']} · "
                      f"paquets UDP {etat.get('udp_paquets', 0)} · refus {etat['refus']}")
    finally:
        await noyau.shutdown()
    return 0


def main() -> int:
    args = parse_args()
    try:
        return asyncio.run(principal(args))
    except KeyboardInterrupt:
        return 0


if __name__ == "__main__":
    sys.exit(main())
