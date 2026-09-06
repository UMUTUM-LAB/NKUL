"""
ui/console/commands/core_cmds.py — Commandes générales, identité, réseau, contacts.
"""

from __future__ import annotations

import time
from pathlib import Path

from ..registry import (
    Command, CommandContext, CommandError,
    EXIT_BAD_ARGS, EXIT_NETWORK, EXIT_NO_PEER, EXIT_REFUSED, EXIT_UNAVAILABLE,
)


def _duration(seconds: int) -> str:
    h, rem = divmod(int(seconds), 3600)
    m, s = divmod(rem, 60)
    if h:
        return f"{h} h {m:02d} min"
    return f"{m} min {s:02d} s" if m else f"{s} s"


def _need_peer(ctx, ref: str):
    peer = ctx.kernel.registry.resolve(ref)
    if peer is None:
        raise CommandError(f"Pair introuvable : {ref}", EXIT_NO_PEER)
    return peer


# =============================================================== catégorie général

class HelpCommand(Command):
    name, aliases = "/help", ("/h", "/?")
    usage = "/help [commande]"
    summary = "Affiche la liste des commandes ou l'aide détaillée de l'une d'elles"
    category = "général"
    example = "/help /msg"

    async def execute(self, ctx: CommandContext, args: list[str]) -> str:
        registry = ctx.console.registry
        if args:
            token = args[0] if args[0].startswith("/") else "/" + args[0]
            command = registry.resolve(token)
            if command is None:
                suggestion = registry.suggest(token)
                hint = f"  Vouliez-vous dire {suggestion} ?" if suggestion else ""
                raise CommandError(f"Commande inconnue : {token}\n{hint}".rstrip())
            return command.help_text()

        out = [f"  {len(registry)} commandes disponibles.", ""]
        for category, commands in registry.by_category().items():
            out.append(f"  ── {category.upper()} " + "─" * max(2, 40 - len(category)))
            for command in commands:
                out.append(f"     {command.name:<16} {command.summary}")
            out.append("")
        out.append("  /help <commande> pour le détail d'une commande.")
        return "\n".join(out)


class VersionCommand(Command):
    name, aliases = "/version", ("/v",)
    usage = "/version"
    summary = "Version du noyau, du protocole et des dépendances"
    category = "général"

    async def execute(self, ctx, args):
        from ....core.crypto.keystore import kdf_name
        from ....core.network.dht import HAS_KADEMLIA
        from ....core.protocol.message import PROTOCOL_VERSION
        from ....core.tor.gateway import HAS_SOCKS, HAS_STEM
        k = ctx.kernel
        return "\n".join([
            "  PyP2PChat 2.0",
            f"  Protocole        : version {PROTOCOL_VERSION} (enveloppe CBOR signée Ed25519)",
            f"  Dérivation clé   : {kdf_name()}",
            f"  DHT Kademlia     : {'disponible' if HAS_KADEMLIA else 'absent'}",
            f"  IPFS             : {'disponible' if k.ipfs.available else 'absent'}",
            f"  Tor SOCKS5       : {'disponible' if HAS_SOCKS else 'absent (aiohttp-socks)'}",
            f"  Tor service caché: {'disponible' if HAS_STEM else 'absent (stem)'}",
        ])


class StatusCommand(Command):
    name, aliases = "/status", ("/st",)
    usage = "/status"
    summary = "État du nœud : transport, DHT, IPFS, Tor, pairs, files"
    category = "général"

    async def execute(self, ctx, args):
        s = ctx.kernel.status()
        dht = s["dht"]
        dht_state = ("amorcé" if dht["amorcé"] else "en écoute") if dht["écoute"] else "inactif"
        tor = s["tor"]
        lines = [
            f"  Identifiant      : {s['peer_id'][:32]}…",
            f"  Empreinte        : {s['fingerprint']}",
            f"  Actif depuis     : {_duration(s['uptime'])}",
            "",
            f"  Transport        : {s['transport']}  ({s['connexions']} connexion(s))",
            f"  DHT              : {dht_state} — port {dht['port']}",
            f"  IPFS             : {'disponible' if s['ipfs'] else 'absent'}",
            f"  Tor              : {'actif — ' + (tor.get('onion') or tor.get('mode', '')) if tor.get('actif') else 'inactif'}",
            f"  Adresse publique : {s['public_ip'] or 'non déterminée'}",
            "",
            f"  Pairs            : {s['pairs_actifs']} actifs sur {s['pairs']} connus",
            f"  Groupes          : {s['groupes']}",
            f"  Sessions         : {s['sessions']}",
            f"  File hors-ligne  : {s['file_hors_ligne']}",
        ]
        return "\n".join(lines)


class StatsCommand(Command):
    name = "/stats"
    usage = "/stats"
    summary = "Compteurs de messages et de rejets"
    category = "général"

    async def execute(self, ctx, args):
        k = ctx.kernel
        st = k.stats
        db = k.messages.stats()
        snapshot = k.security.snapshot()
        lines = [
            "  Session en cours",
            f"    émis {st['envoyés']}   reçus {st['reçus']}   "
            f"différés {st['différés']}   rejetés {st['rejetés']}",
            "",
            "  Historique persisté",
            f"    total {db['total']}   entrants {db['reçus']}   "
            f"sortants {db['émis']}   non lus {db['non_lus']}",
        ]
        if snapshot["rejections"]:
            lines += ["", "  Rejets par code"]
            for code, count in sorted(snapshot["rejections"].items(),
                                      key=lambda kv: -kv[1]):
                lines.append(f"    {code:<22} {count}")
        return "\n".join(lines)


class ClearCommand(Command):
    name, aliases = "/clear", ("/cls",)
    usage = "/clear"
    summary = "Efface l'affichage du terminal"
    category = "général"

    async def execute(self, ctx, args):
        print("\033[2J\033[H", end="")
        return ""


class ConfigCommand(Command):
    name, aliases = "/config", ("/cfg",)
    usage = "/config list | get <clé> | set <clé> <valeur>"
    summary = "Consulte ou modifie un paramètre de configuration"
    category = "général"
    min_args = 1
    example = "/config set security.pow_difficulty 3"

    async def execute(self, ctx, args):
        config = ctx.kernel.config
        action = args[0].lower()

        if action == "list":
            out = []
            for section, values in config.as_dict().items():
                out.append(f"  [{section}]")
                if isinstance(values, dict):
                    for key, value in values.items():
                        out.append(f"    {section}.{key} = {value}")
            return "\n".join(out)

        if action == "get":
            if len(args) < 2:
                raise CommandError("Syntaxe : /config get <clé>")
            return f"  {args[1]} = {config.get(args[1], '⟨non défini⟩')}"

        if action == "set":
            if len(args) < 3:
                raise CommandError("Syntaxe : /config set <clé> <valeur>")
            key, raw = args[1], " ".join(args[2:])
            value: object = raw
            if raw.lower() in ("true", "false"):
                value = raw.lower() == "true"
            elif raw.lower() in ("null", "none"):
                value = None
            else:
                try:
                    value = int(raw)
                except ValueError:
                    try:
                        value = float(raw)
                    except ValueError:
                        pass
            config.set(key, value)
            saved = config.save()
            note = "" if saved else "  (non persisté : aucun fichier de configuration)"
            return f"  {key} = {value}{note}"

        raise CommandError("Syntaxe : /config list | get <clé> | set <clé> <valeur>")


class QuitCommand(Command):
    name, aliases = "/quit", ("/exit", "/q")
    usage = "/quit"
    summary = "Arrête proprement le nœud"
    category = "général"

    async def execute(self, ctx, args):
        ctx.console.stop()
        return "  Arrêt en cours…"


# ============================================================== catégorie identité

class IdCommand(Command):
    name, aliases = "/id", ("/whoami",)
    usage = "/id"
    summary = "Affiche l'identifiant complet du nœud et son empreinte"
    category = "identité"

    async def execute(self, ctx, args):
        identity = ctx.kernel.identity
        return "\n".join([
            f"  Identifiant : {identity.peer_id}",
            f"  Empreinte   : {identity.fingerprint}",
            "  Communiquez l'identifiant à vos correspondants ; faites vérifier",
            "  l'empreinte par un canal distinct de PyP2PChat.",
        ])


class FingerprintCommand(Command):
    name, aliases = "/fingerprint", ("/fp",)
    usage = "/fingerprint [pair]"
    summary = "Empreinte du nœud local ou d'un pair, pour vérification hors-bande"
    category = "identité"
    example = "/fingerprint bob"

    async def execute(self, ctx, args):
        if not args:
            return f"  Empreinte locale : {ctx.kernel.identity.fingerprint}"
        peer = _need_peer(ctx, args[0])
        state = "approuvé" if peer.trusted else "non vérifié"
        return "\n".join([
            f"  Pair      : {peer.label}",
            f"  Empreinte : {peer.fingerprint}",
            f"  Statut    : {state}",
            "  Comparez cette empreinte de vive voix, puis approuvez avec /trust.",
        ])


class KeygenCommand(Command):
    name = "/keygen"
    usage = "/keygen --confirm"
    summary = "Remplace votre identité par une neuve — l'ancienne devient inutilisable"
    category = "identité"
    destructive = True
    min_args = 0

    async def execute(self, ctx, args):
        if "--confirm" not in args:
            raise CommandError(
                "Cette opération remplace votre identité de long terme.\n"
                "  · vos correspondants ne vous reconnaîtront plus et devront vous "
                "réenregistrer ;\n"
                "  · vos adhésions aux groupes devront être refaites ;\n"
                "  · l'historique et la base sont conservés.\n"
                "  L'ancienne clé est archivée, pas détruite.\n"
                "  Confirmez avec : /keygen --confirm", EXIT_REFUSED)

        passphrase = getattr(ctx.console, "passphrase", None)
        if not passphrase:
            raise CommandError(
                "Phrase secrète indisponible dans cette session : rotation impossible.",
                EXIT_REFUSED)

        result = ctx.kernel.rotate_identity(passphrase)
        return "\n".join([
            "  Identité remplacée.",
            f"    ancienne : {result['ancien'][:32]}…  (archivée dans {result['archive']})",
            f"    nouvelle : {result['nouveau']}",
            f"    empreinte: {result['empreinte']}",
            "",
            "  Transmettez ce nouvel identifiant à vos correspondants, et faites",
            "  vérifier la nouvelle empreinte de vive voix.",
        ])


class ExportCommand(Command):
    name = "/export"
    usage = "/export <fichier>"
    summary = "Exporte l'identité scellée vers un fichier chiffré"
    category = "identité"
    min_args = 1
    example = "/export sauvegarde-identite.key"

    async def execute(self, ctx, args):
        console = ctx.console
        passphrase = console.passphrase
        if not passphrase:
            raise CommandError("Phrase secrète indisponible dans cette session.", EXIT_REFUSED)
        from ....core.crypto.keystore import KeyStore
        keystore = KeyStore(ctx.kernel.data_dir /
                            ctx.kernel.config.get("node.salt_file", "keystore.salt"))
        path = Path(args[0])
        ctx.kernel.identity.export(path, passphrase, keystore)
        return (f"  Identité exportée vers {path}\n"
                "  Ce fichier est scellé, mais conservez-le hors de portée : sa "
                "compromission conjuguée à celle de votre phrase secrète livre votre identité.")


class ImportCommand(Command):
    name = "/import"
    usage = "/import <fichier>"
    summary = "Importe une identité depuis un fichier chiffré"
    category = "identité"
    min_args = 1

    async def execute(self, ctx, args):
        return ("  L'import d'identité doit se faire nœud arrêté.\n"
                f"  Copiez {args[0]} vers identity.key dans le répertoire de données, "
                "puis redémarrez avec la phrase secrète correspondante.")


class RotateCommand(Command):
    name = "/rotate"
    usage = "/rotate [pair]"
    summary = "Renouvelle les clés de session (confidentialité persistante)"
    category = "identité"
    example = "/rotate bob"

    async def execute(self, ctx, args):
        count = ctx.kernel.rotate_keys(args[0] if args else None)
        cible = f" avec {args[0]}" if args else ""
        if count == 0:
            return f"  Aucune session active{cible}."
        return (f"  {count} clé(s) de session renouvelée(s){cible}.\n"
                "  Les échanges antérieurs restent illisibles même en cas de "
                "compromission ultérieure de votre identité.")


class SessionsCommand(Command):
    name = "/sessions"
    usage = "/sessions"
    summary = "Liste les sessions actives et leur échéance"
    category = "identité"

    async def execute(self, ctx, args):
        sessions = ctx.kernel.sessions.active()
        if not sessions:
            return "  Aucune session de chiffrement active."
        lines = [f"  {len(sessions)} session(s) active(s) :", ""]
        for session in sessions:
            peer = ctx.kernel.registry.get(session.peer_id)
            label = peer.label if peer else session.peer_id[:16] + "…"
            reste = max(0, int(session.expires_at - time.time()))
            lines.append(f"    {label:<24} ouverte depuis {_duration(session.age())}"
                         f", échéance dans {_duration(reste)}")
        return "\n".join(lines)


# ================================================================ catégorie réseau

class ConnectCommand(Command):
    name, aliases = "/connect", ("/c",)
    usage = "/connect <pair | alias> [hôte:port]"
    summary = "Se connecte à un pair et lance l'authentification mutuelle"
    category = "réseau"
    min_args = 1
    example = "/connect bob 192.168.1.42:9468"

    async def execute(self, ctx, args):
        from ....core.kernel.kernel import KernelError, PeerNotFoundError
        try:
            result = await ctx.kernel.connect(args[0], args[1] if len(args) > 1 else None)
        except PeerNotFoundError as exc:
            raise CommandError(str(exc), EXIT_NO_PEER) from exc
        except KernelError as exc:
            raise CommandError(str(exc), EXIT_NETWORK) from exc
        return "\n".join([
            f"  Authentification engagée avec {result['peer']} ({result['endpoint']}).",
            f"  Empreinte annoncée : {result['fingerprint']}",
            "  Vérifiez-la par un canal distinct, puis approuvez avec /trust.",
        ])


class DisconnectCommand(Command):
    name, aliases = "/disconnect", ("/dc",)
    usage = "/disconnect <pair>"
    summary = "Ferme la connexion avec un pair"
    category = "réseau"
    min_args = 1

    async def execute(self, ctx, args):
        peer = _need_peer(ctx, args[0])
        if peer.endpoint and await ctx.kernel.transport.disconnect(peer.endpoint):
            return f"  Connexion fermée avec {peer.label}."
        return f"  Aucune connexion ouverte avec {peer.label}."


class PeersCommand(Command):
    name, aliases = "/peers", ("/p",)
    usage = "/peers [--all | --alive | --blocked]"
    summary = "Liste les pairs connus, leur état et leur latence"
    category = "réseau"

    async def execute(self, ctx, args):
        registry = ctx.kernel.registry
        mode = args[0] if args else "--alive"
        if mode == "--blocked":
            peers, titre = registry.blocked(), "pairs bloqués"
        elif mode == "--all":
            peers, titre = registry.all(), "pairs connus"
        else:
            peers, titre = registry.alive(), "pairs actifs"

        if not peers:
            return f"  Aucun {titre[:-1]}.  Essayez /discover."

        lines = [f"  {len(peers)} {titre} :", "",
                 f"    {'PAIR':<22}{'ÉTAT':<14}{'SOURCE':<10}{'LATENCE':<10}POINT DE TERMINAISON",
                 "    " + "─" * 76]
        for peer in peers:
            latence = f"{peer.latency_ms:.0f} ms" if peer.latency_ms else "—"
            lines.append(f"    {peer.label[:21]:<22}{peer.state():<14}"
                         f"{peer.source:<10}{latence:<10}{peer.endpoint or '—'}")
        return "\n".join(lines)


class DiscoverCommand(Command):
    name, aliases = "/discover", ("/scan",)
    usage = "/discover [--lan | --dht | --ipfs]"
    summary = "Déclenche une découverte immédiate de pairs"
    category = "réseau"

    async def execute(self, ctx, args):
        discovery = ctx.kernel.discovery
        if discovery is None:
            raise CommandError("Service de découverte inactif.", EXIT_UNAVAILABLE)
        result = await discovery.discover_all()
        lines = [
            "  Découverte effectuée :",
            f"    diffusion locale : {'émise' if result['lan'] else 'indisponible'}",
            f"    annonce DHT      : {'publiée' if result['dht'] else 'indisponible'}",
            f"    canal IPFS       : {'publié' if result['ipfs'] else 'indisponible'}",
            "",
            f"  {result['nouveaux']} nouveau(x) pair(s). Total connu : {len(ctx.kernel.registry)}.",
        ]
        return "\n".join(lines)


class PingCommand(Command):
    name = "/ping"
    usage = "/ping <pair>"
    summary = "Mesure la latence applicative vers un pair"
    category = "réseau"
    min_args = 1

    async def execute(self, ctx, args):
        from ....core.kernel.kernel import KernelError, PeerNotFoundError
        try:
            latency = await ctx.kernel.ping(args[0])
        except PeerNotFoundError as exc:
            raise CommandError(str(exc), EXIT_NO_PEER) from exc
        except KernelError as exc:
            raise CommandError(str(exc), EXIT_NETWORK) from exc
        if latency is None:
            return f"  Aucune réponse de {args[0]} — pair probablement hors-ligne."
        return f"  {args[0]} : {latency:.0f} ms"


class BootstrapCommand(Command):
    name = "/bootstrap"
    usage = "/bootstrap <hôte:port>"
    summary = "Ajoute un nœud d'amorçage et relance la connexion au DHT"
    category = "réseau"
    min_args = 1
    example = "/bootstrap 127.0.0.1:8468"

    async def execute(self, ctx, args):
        try:
            host, port = args[0].rsplit(":", 1)
            node = (host, int(port))
        except ValueError as exc:
            raise CommandError("Format attendu : hôte:port", EXIT_BAD_ARGS) from exc
        dht = ctx.kernel.dht
        if not dht.available:
            raise CommandError("DHT indisponible sur ce nœud.", EXIT_UNAVAILABLE)
        dht.bootstrap_nodes.append(node)
        ok = await dht.bootstrap([node])
        return (f"  Amorçage via {args[0]} : {'réussi' if ok else 'sans réponse'}.")


class NatCommand(Command):
    name = "/nat"
    usage = "/nat"
    summary = "Adresse publique découverte et type de traduction d'adresses"
    category = "réseau"

    async def execute(self, ctx, args):
        from ....services.nat_traversal import NATTraverser
        nat = NATTraverser(ctx.kernel.config.get("network.stun_servers"))
        ip = await nat.get_public_ip()
        if ip is None:
            return ("  Aucun serveur STUN n'a répondu.\n"
                    "  Le nœud fonctionne en mode local : la découverte par "
                    "diffusion reste opérationnelle.")
        ctx.kernel.public_ip = ip
        if ctx.kernel.discovery:
            ctx.kernel.discovery.public_ip = ip
        return "\n".join([
            f"  Adresse publique : {ip}",
            f"  Port vu          : {nat.public_port}",
            f"  Port local       : {ctx.kernel.transport.port}",
            ("  Les ports concordent : connexions entrantes probablement possibles."
             if nat.public_port == ctx.kernel.transport.port else
             "  Les ports diffèrent : traduction d'adresses avec réécriture de port."),
        ])


class DhtCommand(Command):
    name = "/dht"
    usage = "/dht info | get <clé> | put <clé> <valeur>"
    summary = "Interroge ou alimente la table distribuée (diagnostic)"
    category = "réseau"
    min_args = 1

    async def execute(self, ctx, args):
        dht = ctx.kernel.dht
        action = args[0].lower()
        if action == "info":
            s = dht.status()
            return "\n".join([
                f"  Bibliothèque : {'présente' if s['disponible'] else 'absente'}",
                f"  Écoute       : {'oui' if s['écoute'] else 'non'} (port {s['port']})",
                f"  Amorcé       : {'oui' if s['amorcé'] else 'non'}",
                f"  Nœuds connus : {s['nœuds_amorçage']}",
            ])
        if not dht.available:
            raise CommandError("DHT indisponible.", EXIT_UNAVAILABLE)
        if action == "get":
            if len(args) < 2:
                raise CommandError("Syntaxe : /dht get <clé>")
            value = await dht.get(args[1])
            return f"  {args[1]} = {value if value is not None else '⟨absent⟩'}"
        if action == "put":
            if len(args) < 3:
                raise CommandError("Syntaxe : /dht put <clé> <valeur>")
            ok = await dht.set(args[1], " ".join(args[2:]))
            return f"  Publication {'réussie' if ok else 'échouée'}."
        raise CommandError("Syntaxe : /dht info | get <clé> | put <clé> <valeur>")


class VisibilityCommand(Command):
    name, aliases = "/visibility", ("/vis",)
    usage = "/visibility [announce | listen | off]"
    summary = "Règle votre exposition sur le réseau local"
    category = "réseau"
    example = "/visibility listen"

    async def execute(self, ctx, args):
        from ....core.network.discovery import (
            VISIBILITY_ANNOUNCE, VISIBILITY_LISTEN, VISIBILITY_MODES, VISIBILITY_OFF)

        discovery = ctx.kernel.discovery
        if discovery is None:
            raise CommandError("Service de découverte inactif.", EXIT_UNAVAILABLE)

        descriptions = {
            VISIBILITY_ANNOUNCE: "vous annoncez votre présence et vous écoutez — "
                                 "tous les nœuds du segment vous voient",
            VISIBILITY_LISTEN: "vous écoutez sans vous signaler — vous voyez les "
                               "autres, ils ne vous voient pas",
            VISIBILITY_OFF: "aucune découverte locale — seuls le DHT et les "
                            "contacts enregistrés restent utilisables",
        }

        if not args:
            lines = [f"  Mode actuel : {discovery.visibility}",
                     f"    {descriptions[discovery.visibility]}", ""]
            for mode in VISIBILITY_MODES:
                marque = "›" if mode == discovery.visibility else " "
                lines.append(f"  {marque} {mode:<10} {descriptions[mode]}")
            if discovery.rejected_announces:
                lines += ["", f"  Annonces locales rejetées : "
                              f"{discovery.rejected_announces} "
                              "(signature invalide, horodatage aberrant ou rejeu)"]
            return "\n".join(lines)

        mode = args[0].lower()
        if mode not in VISIBILITY_MODES:
            raise CommandError("Modes disponibles : " + " | ".join(VISIBILITY_MODES))

        await discovery.set_visibility(mode)
        ctx.kernel.config.set("network.lan_visibility", mode)
        return f"  Visibilité locale : {mode} — {descriptions[mode]}"


class OnionCommand(Command):
    name = "/onion"
    usage = "/onion"
    summary = "Adresse de service caché du nœud, si Tor est actif"
    category = "réseau"

    async def execute(self, ctx, args):
        tor = ctx.kernel.tor
        if tor is None or not tor.active:
            return "  Mode Tor inactif. Activez-le avec /tor start."
        onion = tor.hidden.onion_address
        if onion is None:
            return "  Tor actif en mode SOCKS5 : aucun service caché publié.\n" \
                   "  Basculez avec /tor mode hidden puis /tor start."
        return f"  Adresse de service caché : {onion}"


# ============================================================== catégorie contacts

class ContactsCommand(Command):
    name, aliases = "/contacts", ("/cl",)
    usage = "/contacts"
    summary = "Liste les contacts enregistrés"
    category = "contacts"

    async def execute(self, ctx, args):
        contacts = ctx.kernel.registry.contacts()
        if not contacts:
            return "  Aucun contact. Ajoutez-en avec /add <alias> <identifiant>."
        lines = [f"  {len(contacts)} contact(s) :", ""]
        for peer in contacts:
            marque = "✓" if peer.trusted else ("✗" if peer.blocked else " ")
            lines.append(f"    {marque} {peer.alias:<16} {peer.peer_id[:24]}…  {peer.state()}")
        lines += ["", "  ✓ approuvé (empreinte vérifiée)   ✗ bloqué"]
        return "\n".join(lines)


class AddCommand(Command):
    name, aliases = "/add", ("/addcontact",)
    usage = "/add <alias> <identifiant> [hôte:port]"
    summary = "Associe un alias lisible à un identifiant, avec point de terminaison optionnel"
    category = "contacts"
    min_args = 2
    example = "/add bob 9f8e7d6c… 192.168.1.42:9468"

    async def execute(self, ctx, args):
        alias, ref = args[0], args[1]
        endpoint = args[2] if len(args) > 2 else None
        peer = ctx.kernel.registry.resolve(ref)
        if peer is None:
            if len(ref) != 64:
                raise CommandError(
                    "Pair inconnu. Fournissez son identifiant complet (64 caractères) "
                    "ou lancez /discover.", EXIT_NO_PEER)
            peer = ctx.kernel.registry.add(ref, endpoint=endpoint, source="manuel")
        elif endpoint:
            peer.endpoint = endpoint
        ctx.kernel.registry.set_alias(peer.peer_id, alias)
        ctx.kernel._persist_peer(peer)
        suite = (f" à {endpoint}" if endpoint else
                 "\n  Aucun point de terminaison : lancez /discover, ou précisez-le "
                 "avec /connect bob <hôte:port>.")
        return f"  Contact « {alias} » enregistré{suite}"


class DelCommand(Command):
    name, aliases = "/del", ("/delcontact",)
    usage = "/del <alias>"
    summary = "Supprime un contact du carnet"
    category = "contacts"
    min_args = 1

    async def execute(self, ctx, args):
        peer = _need_peer(ctx, args[0])
        ctx.kernel.registry.set_alias(peer.peer_id, None)
        ctx.kernel.peers_repo.set_alias(peer.peer_id, None)
        return f"  Contact « {args[0]} » supprimé. L'historique est conservé."


class TrustCommand(Command):
    name = "/trust"
    usage = "/trust <pair>"
    summary = "Marque un pair comme approuvé après vérification d'empreinte"
    category = "contacts"
    min_args = 1

    async def execute(self, ctx, args):
        peer = _need_peer(ctx, args[0])
        peer.trusted = True
        ctx.kernel._persist_peer(peer)
        return (f"  {peer.label} approuvé.\n"
                "  Rappel : cette approbation n'a de valeur que si vous avez "
                "comparé l'empreinte par un canal distinct.")


class UntrustCommand(Command):
    name = "/untrust"
    usage = "/untrust <pair>"
    summary = "Retire l'approbation d'un pair"
    category = "contacts"
    min_args = 1

    async def execute(self, ctx, args):
        peer = _need_peer(ctx, args[0])
        peer.trusted = False
        ctx.kernel._persist_peer(peer)
        return f"  Approbation retirée pour {peer.label}."


class BlockCommand(Command):
    name = "/block"
    usage = "/block <pair>"
    summary = "Rejette d'emblée toute trame provenant de ce pair"
    category = "contacts"
    min_args = 1

    async def execute(self, ctx, args):
        peer = _need_peer(ctx, args[0])
        peer.blocked = True
        peer.trusted = False
        ctx.kernel.security.block(peer.peer_id)
        ctx.kernel._persist_peer(peer)
        return (f"  {peer.label} bloqué. Ses trames sont désormais rejetées "
                "avant toute opération cryptographique.")


class UnblockCommand(Command):
    name = "/unblock"
    usage = "/unblock <pair>"
    summary = "Lève le blocage d'un pair"
    category = "contacts"
    min_args = 1

    async def execute(self, ctx, args):
        peer = _need_peer(ctx, args[0])
        peer.blocked = False
        ctx.kernel.security.unblock(peer.peer_id)
        ctx.kernel._persist_peer(peer)
        return f"  Blocage levé pour {peer.label}."


class ReputationCommand(Command):
    name, aliases = "/reputation", ("/rep",)
    usage = "/reputation [pair]"
    summary = "Score de réputation d'un pair ou de l'ensemble des pairs"
    category = "contacts"

    async def execute(self, ctx, args):
        reputation = ctx.kernel.security.reputation
        if args:
            peer = _need_peer(ctx, args[0])
            score = reputation.score(peer.peer_id)
            etat = "banni" if reputation.is_banned(peer.peer_id) else "normal"
            return (f"  {peer.label} : score {score:+.1f} ({etat})\n"
                    f"  Seuil de bannissement : {reputation.ban_threshold:+.1f}")
        scores = reputation.all_scores()
        if not scores:
            return "  Aucun score enregistré : aucun comportement anormal observé."
        lines = ["  Scores de réputation :", ""]
        for peer_id, score in sorted(scores.items(), key=lambda kv: kv[1]):
            peer = ctx.kernel.registry.get(peer_id)
            label = peer.label if peer else peer_id[:16] + "…"
            lines.append(f"    {label:<24} {score:+.1f}")
        return "\n".join(lines)


COMMANDS = [
    HelpCommand(), VersionCommand(), StatusCommand(), StatsCommand(),
    ClearCommand(), ConfigCommand(), QuitCommand(),
    IdCommand(), FingerprintCommand(), KeygenCommand(), ExportCommand(),
    ImportCommand(), RotateCommand(), SessionsCommand(),
    ConnectCommand(), DisconnectCommand(), PeersCommand(), DiscoverCommand(),
    PingCommand(), BootstrapCommand(), NatCommand(), DhtCommand(),
    VisibilityCommand(), OnionCommand(),
    ContactsCommand(), AddCommand(), DelCommand(), TrustCommand(),
    UntrustCommand(), BlockCommand(), UnblockCommand(), ReputationCommand(),
]
