"""
ui/console/commands/chat_cmds.py — Messagerie, groupes, sécurité, Tor, stockage, diagnostic.
"""

from __future__ import annotations

import time
from pathlib import Path

from ..registry import (
    Command, CommandError,
    EXIT_CRYPTO, EXIT_NETWORK, EXIT_NO_PEER, EXIT_REFUSED, EXIT_UNAVAILABLE,
)


def _need_peer(ctx, ref: str):
    peer = ctx.kernel.registry.resolve(ref)
    if peer is None:
        raise CommandError(f"Pair introuvable : {ref}", EXIT_NO_PEER)
    return peer


def _render(ctx, messages) -> str:
    if not messages:
        return "  Aucun message."
    lines = []
    for m in messages:
        who = "moi" if m.direction == "out" else (
            (ctx.kernel.registry.get(m.peer_id).label
             if ctx.kernel.registry.get(m.peer_id) else m.peer_id[:12] + "…"))
        marque = "" if m.delivered or m.direction == "in" else "  ⏳"
        lines.append(f"    [{m.stamp()}] {who} › {m.content}{marque}")
    return "\n".join(lines)


# ============================================================ catégorie messagerie

class MsgCommand(Command):
    name, aliases = "/msg", ("/m",)
    usage = "/msg <pair|alias> <texte>"
    summary = "Envoie un message chiffré à un correspondant"
    category = "messagerie"
    min_args = 2
    example = "/msg bob Bonjour, on se voit demain ?"

    async def execute(self, ctx, args):
        from ....core.kernel.kernel import KernelError, PeerNotFoundError
        target, text = args[0], " ".join(args[1:])
        try:
            result = await ctx.kernel.send_text(target, text)
        except PeerNotFoundError as exc:
            raise CommandError(str(exc), EXIT_NO_PEER) from exc
        except KernelError as exc:
            raise CommandError(str(exc), EXIT_NETWORK) from exc
        if result["delivered"]:
            return f"  Envoyé à {result['peer']}  (id {result['message_id'][:8]})"
        if result["cid"]:
            ttl = ctx.kernel.config.get("ipfs.offline_ttl_days", 7)
            return (f"  {result['peer']} injoignable — message déposé hors-ligne.\n"
                    f"  Identifiant IPFS : {result['cid']}  (expire dans {ttl} jours)")
        return (f"  {result['peer']} injoignable — message mis en file locale.\n"
                "  Il sera réémis dès que le pair redeviendra joignable.")


class OpenCommand(Command):
    name, aliases = "/open", ("/o",)
    usage = "/open <pair|alias>"
    summary = "Ouvre le mode conversation : chaque ligne est envoyée directement"
    category = "messagerie"
    min_args = 1

    async def execute(self, ctx, args):
        peer = _need_peer(ctx, args[0])
        ctx.console.active_peer = peer.peer_id
        ctx.kernel.messages.mark_read(peer.peer_id)
        history = ctx.kernel.messages.conversation(peer.peer_id, 10)
        lines = [f"  Conversation avec {peer.label} — /close pour revenir."]
        if history:
            lines += ["", _render(ctx, history)]
        return "\n".join(lines)


class CloseCommand(Command):
    name = "/close"
    usage = "/close"
    summary = "Quitte le mode conversation"
    category = "messagerie"

    async def execute(self, ctx, args):
        if ctx.console.active_peer is None:
            return "  Aucune conversation ouverte."
        ctx.console.active_peer = None
        return "  Conversation fermée."


class ReplyCommand(Command):
    name, aliases = "/reply", ("/r",)
    usage = "/reply <texte>"
    summary = "Répond au dernier correspondant"
    category = "messagerie"
    min_args = 1

    async def execute(self, ctx, args):
        last = ctx.kernel.last_peer
        if last is None:
            raise CommandError("Aucun correspondant récent.", EXIT_NO_PEER)
        return await MsgCommand().execute(ctx, [last] + args)


class HistoryCommand(Command):
    name, aliases = "/history", ("/hist",)
    usage = "/history <pair|alias> [nombre]"
    summary = "Affiche les derniers échanges avec un correspondant"
    category = "messagerie"
    min_args = 1

    async def execute(self, ctx, args):
        peer = _need_peer(ctx, args[0])
        limit = int(args[1]) if len(args) > 1 and args[1].isdigit() else 30
        messages = ctx.kernel.messages.conversation(peer.peer_id, limit)
        ctx.kernel.messages.mark_read(peer.peer_id)
        return f"  Conversation avec {peer.label} :\n\n" + _render(ctx, messages)


class UnreadCommand(Command):
    name = "/unread"
    usage = "/unread"
    summary = "Conversations comportant des messages non lus"
    category = "messagerie"

    async def execute(self, ctx, args):
        summary = ctx.kernel.messages.unread_summary()
        if not summary:
            return "  Aucun message non lu."
        lines = ["  Messages non lus :", ""]
        for peer_id, count in summary:
            peer = ctx.kernel.registry.get(peer_id)
            lines.append(f"    {(peer.label if peer else peer_id[:16] + '…'):<24} {count}")
        return "\n".join(lines)


class FileCommand(Command):
    name, aliases = "/file", ("/send",)
    usage = "/file <pair|alias> <chemin>"
    summary = "Propose un fichier ou un média à un correspondant"
    category = "messagerie"
    min_args = 2
    example = "/file bob ./photo.jpg"

    async def execute(self, ctx, args):
        from ....core.kernel.kernel import KernelError, PeerNotFoundError
        from ....core.transfer.media import family, human_size

        chemin = Path(" ".join(args[1:]))
        try:
            resultat = await ctx.kernel.send_file(args[0], chemin)
        except PeerNotFoundError as exc:
            raise CommandError(str(exc), EXIT_NO_PEER) from exc
        except KernelError as exc:
            raise CommandError(str(exc), EXIT_UNAVAILABLE) from exc

        m = resultat["manifest"]
        lignes = [
            f"  Proposé à {resultat['peer']} : {m.name}",
            f"    {family(m.mime)} · {human_size(m.size)} · "
            f"{resultat['fragments']} fragment(s) · {m.mime}",
            f"    transfert {m.transfer_id[:8]}",
        ]
        if m.thumbnail:
            lignes.append("    une vignette accompagne l'offre")
        lignes.append("  L'envoi démarrera dès que le correspondant aura accepté.")
        return "\n".join(lignes)


class TransfersCommand(Command):
    name, aliases = "/transfers", ("/tr",)
    usage = "/transfers [--all]"
    summary = "Transferts de fichiers en cours et terminés"
    category = "messagerie"

    async def execute(self, ctx, args):
        from ....core.transfer.manager import ACCEPTE, OFFERT
        from ....core.transfer.media import human_size

        tous = args and args[0] == "--all"
        transferts = ctx.kernel.transfers.all() if tous else ctx.kernel.transfers.active()
        if not transferts:
            return ("  Aucun transfert en cours." if not tous
                    else "  Aucun transfert enregistré.")

        lignes = [f"  {len(transferts)} transfert(s) :", ""]
        for t in transferts:
            peer = ctx.kernel.registry.get(t.peer_id)
            nom = peer.label if peer else t.peer_id[:12] + "…"
            sens = "reçu de" if t.direction == "in" else "envoyé à"
            barre = ""
            if t.state == ACCEPTE:
                rempli = int(t.progress * 20)
                reste = t.eta()
                barre = (f"  [{'#' * rempli}{'·' * (20 - rempli)}] "
                         f"{t.progress * 100:3.0f} %"
                         + (f"  ~{reste:.0f} s" if reste else ""))
            lignes.append(f"    {t.transfer_id[:8]}  {t.manifest.name[:28]:<28} "
                          f"{human_size(t.manifest.size):>9}  {sens} {nom}")
            lignes.append(f"              état : {t.state}{barre}")
            if t.state == OFFERT and t.direction == "in":
                lignes.append(f"              /accept {t.transfer_id[:8]}  ou  "
                              f"/reject {t.transfer_id[:8]}")
            if t.path and t.state == "complet":
                lignes.append(f"              {t.path}")
        return "\n".join(lignes)


class AcceptCommand(Command):
    name = "/accept"
    usage = "/accept <transfert>"
    summary = "Accepte un fichier proposé et déclenche sa réception"
    category = "messagerie"
    min_args = 1

    async def execute(self, ctx, args):
        from ....core.kernel.kernel import KernelError
        from ....core.transfer.media import human_size

        try:
            resultat = await ctx.kernel.respond_to_offer(args[0], True)
        except KernelError as exc:
            raise CommandError(str(exc), EXIT_BAD_ARGS) from exc
        t = resultat["transfer"]
        avert = ("\n  ⚠ Ce fichier est un exécutable : ne l'ouvrez que si vous "
                 "avez vérifié\n    l'empreinte de son expéditeur."
                 if t.manifest.dangerous else "")
        return (f"  Accepté : {t.manifest.name} ({human_size(t.manifest.size)})\n"
                f"  Réception vers {t.path}{avert}")


class RejectCommand(Command):
    name = "/reject"
    usage = "/reject <transfert>"
    summary = "Refuse un fichier proposé"
    category = "messagerie"
    min_args = 1

    async def execute(self, ctx, args):
        from ....core.kernel.kernel import KernelError
        try:
            resultat = await ctx.kernel.respond_to_offer(args[0], False)
        except KernelError as exc:
            raise CommandError(str(exc), EXIT_BAD_ARGS) from exc
        return f"  Refusé : {resultat['transfer'].manifest.name}"


class GetCommand(Command):
    name = "/get"
    usage = "/get <identifiant IPFS> [destination]"
    summary = "Récupère un fichier déposé sur IPFS (ancien mécanisme)"
    category = "messagerie"
    min_args = 1

    async def execute(self, ctx, args):
        import nacl.secret
        cid = args[0]
        key = ctx.kernel._file_keys.get(cid)
        if key is None:
            raise CommandError(
                "Aucune clé connue pour cet identifiant.\n"
                "  Les transferts se font désormais par fragments : consultez "
                "/transfers.", EXIT_CRYPTO)
        if not ctx.kernel.ipfs.available:
            raise CommandError("Démon IPFS indisponible.", EXIT_UNAVAILABLE)
        blob = await ctx.kernel.ipfs.cat(cid)
        if blob is None:
            raise CommandError("Contenu introuvable sur IPFS.", EXIT_NETWORK)
        try:
            data = nacl.secret.SecretBox(key).decrypt(blob)
        except Exception as exc:
            raise CommandError("Déchiffrement impossible.", EXIT_CRYPTO) from exc
        destination = Path(args[1]) if len(args) > 1 else Path(f"./{cid[:16]}.bin")
        destination.write_bytes(data)
        return f"  {len(data)} octets écrits dans {destination}."


class QueueCommand(Command):
    name = "/queue"
    usage = "/queue [--flush]"
    summary = "File des messages différés, ou nouvelle tentative d'envoi"
    category = "messagerie"

    async def execute(self, ctx, args):
        if args and args[0] == "--flush":
            sent = await ctx.kernel.flush_offline()
            return f"  {sent} message(s) réémis avec succès."
        rows = ctx.kernel.offline.pending()
        if not rows:
            return "  File hors-ligne vide."
        lines = [f"  {len(rows)} message(s) en attente :", ""]
        for row in rows:
            peer = ctx.kernel.registry.get(row["recipient"])
            label = peer.label if peer else row["recipient"][:16] + "…"
            reste = max(0, (row["expires_at"] - int(time.time())) // 86400)
            support = row["ipfs_cid"][:18] + "…" if row["ipfs_cid"] else "local"
            lines.append(f"    {label:<22} {support:<22} expire dans {reste} j")
        return "\n".join(lines)


# =============================================================== catégorie groupes

class GroupCommand(Command):
    name, aliases = "/group", ("/groups",)
    usage = "/group create|join|leave|list|members|invite …"
    summary = "Gestion des groupes tribaux protégés par totem"
    category = "groupes"
    min_args = 1
    example = "/group create baobab MonTotemSecret"

    async def execute(self, ctx, args):
        from ....core.protocol.groups import GroupError
        action = args[0].lower()
        groups = ctx.kernel.groups

        if action == "list":
            items = groups.list_groups()
            if not items:
                return "  Aucun groupe. Créez-en un avec /group create <nom> <totem>."
            lines = [f"  {len(items)} groupe(s) :", ""]
            for g in items:
                role = "fondateur" if g.founder == ctx.kernel.identity.peer_id else "membre"
                lines.append(f"    {g.name:<18} {g.group_id}  {len(g.members)} membre(s)  ({role})")
            return "\n".join(lines)

        if action == "create":
            if len(args) < 3:
                raise CommandError("Syntaxe : /group create <nom> <totem>")
            try:
                group = groups.create_group(args[1], " ".join(args[2:]))
            except GroupError as exc:
                raise CommandError(str(exc)) from exc
            ctx.kernel.groups_repo.save(group)
            return "\n".join([
                f"  Groupe « {group.name} » créé.  Identifiant : {group.group_id}",
                "  Transmettez le totem hors-bande — jamais par FreeTrade, sinon",
                "  le mécanisme perd tout intérêt.",
                f"  Invitez ensuite : /group invite {group.name} <pair>",
            ])

        if action == "join":
            if len(args) < 3:
                raise CommandError("Syntaxe : /group join <nom> <totem>")
            try:
                group = groups.join_group(args[1], " ".join(args[2:]))
            except GroupError as exc:
                raise CommandError(f"{exc}", EXIT_REFUSED) from exc
            ctx.kernel.groups_repo.save(group)
            return f"  Vous êtes membre du groupe « {group.name} » ({len(group.members)} membres)."

        if action == "leave":
            if len(args) < 2:
                raise CommandError("Syntaxe : /group leave <nom>")
            group = groups.get(args[1])
            if group is None or not groups.leave(args[1]):
                raise CommandError(f"Groupe inconnu : {args[1]}")
            ctx.kernel.groups_repo.delete(group.group_id)
            return f"  Groupe « {args[1]} » quitté et clé effacée."

        if action == "members":
            if len(args) < 2:
                raise CommandError("Syntaxe : /group members <nom>")
            group = groups.get(args[1])
            if group is None:
                raise CommandError(f"Groupe inconnu : {args[1]}")
            lines = [f"  Membres de « {group.name} » :", ""]
            for member in sorted(group.members):
                peer = ctx.kernel.registry.get(member)
                label = ("moi" if member == ctx.kernel.identity.peer_id
                         else (peer.label if peer else member[:16] + "…"))
                role = " (fondateur)" if member == group.founder else ""
                lines.append(f"    {label}{role}")
            return "\n".join(lines)

        if action == "invite":
            if len(args) < 3:
                raise CommandError("Syntaxe : /group invite <nom> <pair>")
            peer = _need_peer(ctx, args[2])
            try:
                invite = groups.build_invite(args[1], peer.peer_id)
            except GroupError as exc:
                raise CommandError(str(exc)) from exc
            ctx.kernel.security.prepare_outbound(invite).sign(ctx.kernel.identity.signing_key)
            sent = bool(peer.endpoint) and await ctx.kernel.transport.send(
                peer.endpoint, invite.to_bytes())
            group = groups.get(args[1])
            ctx.kernel.groups_repo.save(group)
            if not sent:
                return f"  {peer.label} injoignable : réessayez lorsqu'il sera en ligne."
            return (f"  Invitation envoyée à {peer.label}, clé de groupe scellée "
                    "pour sa clé publique.")

        raise CommandError("Syntaxe : /group create|join|leave|list|members|invite …")


class GmsgCommand(Command):
    name, aliases = "/gmsg", ("/g",)
    usage = "/gmsg <groupe> <texte>"
    summary = "Diffuse un message chiffré à tous les membres du groupe"
    category = "groupes"
    min_args = 2

    async def execute(self, ctx, args):
        from ....core.protocol.groups import GroupError
        try:
            result = await ctx.kernel.send_group(args[0], " ".join(args[1:]))
        except GroupError as exc:
            raise CommandError(str(exc)) from exc
        note = f", {result['queued']} injoignable(s)" if result["queued"] else ""
        return f"  Diffusé à {result['delivered']} membre(s) actif(s){note}."


class GhistoryCommand(Command):
    name = "/ghistory"
    usage = "/ghistory <groupe> [nombre]"
    summary = "Affiche les derniers échanges d'un groupe"
    category = "groupes"
    min_args = 1

    async def execute(self, ctx, args):
        group = ctx.kernel.groups.get(args[0])
        if group is None:
            raise CommandError(f"Groupe inconnu : {args[0]}")
        limit = int(args[1]) if len(args) > 1 and args[1].isdigit() else 30
        messages = ctx.kernel.messages.group_history(group.group_id, limit)
        return f"  Groupe « {group.name} » :\n\n" + _render(ctx, messages)


# =============================================================== catégorie sécurité

class SecurityCommand(Command):
    name, aliases = "/security", ("/sec",)
    usage = "/security"
    summary = "Tableau de bord des protections"
    category = "sécurité"

    async def execute(self, ctx, args):
        s = ctx.kernel.security.snapshot()
        lines = [
            f"  Preuve de travail : difficulté {s['pow_difficulty']}",
            f"  Quota par pair    : {s['rate_capacity']} jetons, "
            f"recharge {s['rate_refill']}/s  ({s['peers_tracked']} pairs suivis)",
            f"  Cache anti-rejeu  : {s['replay_entries']} / {s['replay_max']} entrées",
            f"  Pairs bloqués     : {s['blocked']}    bannis : {s['banned']}",
            f"  Messages acceptés : {s['accepted']}",
        ]
        if s["rejections"]:
            lines += ["", "  Rejets :"]
            for code, count in sorted(s["rejections"].items(), key=lambda kv: -kv[1]):
                lines.append(f"    {code:<22} {count}")
        else:
            lines += ["", "  Aucun rejet enregistré."]
        return "\n".join(lines)


class AuditCommand(Command):
    name = "/audit"
    usage = "/audit [nombre]"
    summary = "Dernières entrées du journal de sécurité chiffré"
    category = "sécurité"

    async def execute(self, ctx, args):
        limit = int(args[0]) if args and args[0].isdigit() else 20
        entries = ctx.kernel.log.tail(limit)
        if not entries:
            return "  Journal de sécurité vide."
        lines = [f"  {len(entries)} dernière(s) entrée(s) :", ""]
        for e in entries:
            stamp = time.strftime("%Y-%m-%d %H:%M:%S", time.localtime(e["timestamp"]))
            peer = ctx.kernel.registry.get(e["peer_id"]) if e["peer_id"] else None
            who = peer.label if peer else (e["peer_id"][:12] + "…" if e["peer_id"] else "—")
            lines.append(f"    [{stamp}] {e['level']:<5} {e['event']:<20} {who}")
        return "\n".join(lines)


class PowCommand(Command):
    name = "/pow"
    usage = "/pow [difficulté]"
    summary = "Consulte ou ajuste la difficulté de la preuve de travail"
    category = "sécurité"

    async def execute(self, ctx, args):
        pow_engine = ctx.kernel.security.pow
        if not args:
            return (f"  Difficulté actuelle : {pow_engine.difficulty}\n"
                    "  Chaque niveau multiplie par 16 le coût d'émission.")
        try:
            level = int(args[0])
        except ValueError as exc:
            raise CommandError("La difficulté doit être un entier de 0 à 8.") from exc
        if not 0 <= level <= 8:
            raise CommandError("La difficulté doit être comprise entre 0 et 8.")
        pow_engine.difficulty = level
        ctx.kernel.config.set("security.pow_difficulty", level)
        note = "\n  Difficulté 0 : aucune protection anti-inondation." if level == 0 else ""
        avert = ("\n  Au-delà de 5, l'émission devient perceptiblement lente."
                 if level > 5 else "")
        return f"  Difficulté fixée à {level}.{note}{avert}"


class RateLimitCommand(Command):
    name = "/ratelimit"
    usage = "/ratelimit [pair] [quota]"
    summary = "Consulte ou ajuste le quota de débit"
    category = "sécurité"

    async def execute(self, ctx, args):
        limiter = ctx.kernel.security.limiter
        if not args:
            return (f"  Capacité : {limiter.capacity} jetons\n"
                    f"  Recharge : {limiter.refill_rate}/s "
                    f"(environ {limiter.refill_rate * 60:.0f} messages par minute)\n"
                    f"  Pairs suivis : {limiter.tracked()}")
        if args[0].isdigit():
            limiter.capacity = int(args[0])
            ctx.kernel.config.set("security.rate_limit_capacity", limiter.capacity)
            return f"  Capacité fixée à {limiter.capacity} jetons."
        peer = _need_peer(ctx, args[0])
        return f"  {peer.label} : {limiter.remaining(peer.peer_id)} jeton(s) restant(s)."


class VerifyCommand(Command):
    name = "/verify"
    usage = "/verify <pair> <empreinte>"
    summary = "Compare une empreinte annoncée et approuve le pair si elle concorde"
    category = "sécurité"
    min_args = 2
    example = "/verify bob 3F2A 8B1C 74D0 E95A 6B23 F10C 8D47 92E5"

    async def execute(self, ctx, args):
        peer = _need_peer(ctx, args[0])
        proposed = "".join(args[1:]).upper().replace(" ", "")
        actual = peer.fingerprint.replace(" ", "")
        if proposed != actual:
            return ("  ✗ Les empreintes ne concordent pas.\n"
                    f"    attendue : {peer.fingerprint}\n"
                    "  Interrompez l'échange : une interception est possible.")
        peer.trusted = True
        ctx.kernel._persist_peer(peer)
        return f"  ✓ Empreinte vérifiée. {peer.label} est désormais approuvé."


class PanicCommand(Command):
    name = "/panic"
    usage = "/panic --confirm"
    summary = "Efface immédiatement sessions, groupes et historique, puis arrête"
    category = "sécurité"
    destructive = True
    min_args = 0

    async def execute(self, ctx, args):
        if "--confirm" not in args:
            raise CommandError(
                "Cette commande efface définitivement sessions, groupes, historique "
                "et journal, puis arrête le nœud.\n"
                "  Elle n'efface pas de façon sécurisée les supports : des résidus "
                "restent récupérables par analyse forensique.\n"
                "  Confirmez avec : /panic --confirm", EXIT_REFUSED)
        counts = ctx.kernel.panic()
        ctx.console.stop()
        return ("  Effacement effectué : "
                f"{counts['sessions']} sessions, {counts['groupes']} groupes, "
                f"{counts['messages']} messages, {counts['journal']} entrées de journal.\n"
                "  Arrêt du nœud.")


# ==================================================================== catégorie Tor

class AnonCommand(Command):
    name, aliases = "/anon", ("/anonymat",)
    usage = "/anon status | on | off | hops <n> | relay <off|contacts|open> | cover <on|off>"
    summary = "Routage en oignon interne, brassage et trafic de couverture"
    category = "sécurité"
    min_args = 0
    example = "/anon on"

    async def execute(self, ctx, args):
        kernel = ctx.kernel
        action = (args[0].lower() if args else "status")

        if action == "status":
            e = kernel.anonymity_snapshot()
            lignes = [
                f"  Routage en oignon : {'actif' if e['actif'] else 'inactif'} "
                f"({e['sauts']} sauts)",
                f"  Relais utilisables: {e['relais_disponibles']}",
                f"  Politique de relais: {e['politique_relais']}",
                f"  Brassage          : {'actif' if e['brassage'] else 'inactif'} "
                f"— délai {e['délai_ms']} ms, lots de {e['lot']}",
                f"  Couverture        : {'active' if e['couverture'] else 'inactive'}"
                + (f" — une cellule toutes les ~{e['intervalle_couverture_s']} s"
                   if e['couverture'] else ""),
                "",
                f"  Oignons émis      : {e['oignons_émis']}",
                f"  Cellules relayées : {e['cellules_relayées']}",
                f"  Relais refusés    : {e['relais_refusés']}",
                f"  Couverture reçue  : {e['couverture_reçue']}",
            ]
            if e["actif"] and e["relais_disponibles"] < e["sauts"]:
                lignes += ["", "  Relais insuffisants : les envois retombent en direct.",
                           "  Authentifiez davantage de pairs, ou réduisez /anon hops."]
            if e["actif"]:
                lignes += ["", "  Rappel : l'anonymat dépend de la taille du réseau.",
                           "  Sur un petit réseau, préférez le service caché Tor."]
            return "\n".join(lignes)

        if action in ("on", "off"):
            actif = action == "on"
            if actif:
                dispo = len([p for p in kernel.registry.alive()
                             if p.endpoint and p.authenticated])
                if dispo < kernel.hops:
                    raise CommandError(
                        f"{dispo} relais authentifié(s) pour {kernel.hops} sauts.\n"
                        "  Authentifiez davantage de pairs, ou réduisez /anon hops.",
                        EXIT_REFUSED)
            kernel.anonymity_enabled = actif
            kernel.mixer.config.enabled = actif and ctx.kernel.config.get(
                "anonymity.mix_enabled", True)
            kernel.config.set("anonymity.enabled", actif)
            if actif:
                await kernel.mixer.start()
            return (f"  Routage en oignon {'activé' if actif else 'désactivé'}."
                    + ("\n  Vos messages transitent par "
                       f"{kernel.hops} relais ; le destinataire n'apprend plus "
                       "votre adresse réseau." if actif else ""))

        if action == "hops":
            if len(args) < 2 or not args[1].isdigit():
                raise CommandError("Syntaxe : /anon hops <1 à 5>")
            n = int(args[1])
            if not 1 <= n <= 5:
                raise CommandError("Le nombre de sauts doit être compris entre 1 et 5.")
            kernel.hops = n
            kernel.config.set("anonymity.hops", n)
            note = ("\n  Un seul saut ne protège que du destinataire : le relais "
                    "voit tout." if n == 1 else "")
            return f"  Chemin réglé sur {n} saut(s).{note}"

        if action == "relay":
            if len(args) < 2 or args[1] not in ("off", "contacts", "open"):
                raise CommandError("Syntaxe : /anon relay off | contacts | open")
            kernel.relay_policy = args[1]
            kernel.config.set("anonymity.relay_policy", args[1])
            explications = {
                "off": "vous n'êtes plus un maillon du réseau — les autres ne "
                       "peuvent plus compter sur vous",
                "contacts": "vous relayez pour vos correspondants enregistrés",
                "open": "vous relayez pour tout le monde — meilleur anonymat "
                        "collectif, bande passante ouverte aux inconnus",
            }
            return f"  Politique de relais : {args[1]} — {explications[args[1]]}"

        if action == "cover":
            if len(args) < 2 or args[1] not in ("on", "off"):
                raise CommandError("Syntaxe : /anon cover on | off")
            actif = args[1] == "on"
            kernel.mixer.config.cover_enabled = actif
            kernel.config.set("anonymity.cover_traffic", actif)
            if actif:
                await kernel.mixer.start()
            return ("  Trafic de couverture activé : votre nœud émet désormais "
                    "en permanence,\n  qu'il communique ou non." if actif else
                    "  Trafic de couverture désactivé.")

        raise CommandError(
            "Syntaxe : /anon status | on | off | hops <n> | relay <mode> | cover <on|off>")


class TorCommand(Command):
    name = "/tor"
    usage = "/tor status|start|stop|mode <socks5|hidden>|newid|check"
    summary = "Pilotage du routage anonyme par Tor"
    category = "tor"
    min_args = 1

    async def execute(self, ctx, args):
        action = args[0].lower()
        kernel = ctx.kernel

        if action == "status":
            if kernel.tor is None:
                from ....core.tor.gateway import HAS_SOCKS, HAS_STEM
                return "\n".join([
                    "  Tor inactif.",
                    f"  aiohttp-socks : {'présent' if HAS_SOCKS else 'absent'}",
                    f"  stem          : {'présent' if HAS_STEM else 'absent'}",
                    "  Activez avec /tor start (démon Tor requis sur 127.0.0.1:9050).",
                ])
            s = kernel.tor.status()
            return "\n".join([
                f"  État   : {'actif' if s['actif'] else 'inactif'}",
                f"  Mode   : {s['mode']}",
                f"  SOCKS5 : {s['socks']}",
                f"  Onion  : {s['onion'] or '—'}",
            ])

        if action == "start":
            if kernel.tor is not None and kernel.tor.active:
                return "  Tor est déjà actif."
            from ....core.tor.gateway import TorGateway
            kernel.tor = TorGateway(kernel.config.section("tor"), kernel)
            report = await kernel.tor.activate()
            if not report["actif"]:
                raise CommandError(
                    "Activation impossible :\n    " + "\n    ".join(report["erreurs"]),
                    EXIT_UNAVAILABLE)
            lines = [f"  Tor actif en mode {report['mode']}."]
            if report.get("onion"):
                lines.append(f"  Service caché : {report['onion']}")
            if report.get("dht"):
                lines.append(f"  DHT : {report['dht']}")
            lines.append("  La découverte se limite désormais au réseau local et aux "
                         "points de terminaison .onion connus.")
            return "\n".join(lines)

        if action == "stop":
            if kernel.tor is None or not kernel.tor.active:
                return "  Tor n'est pas actif."
            await kernel.tor.deactivate()
            return "  Tor désactivé, transport direct rétabli."

        if action == "mode":
            if len(args) < 2 or args[1] not in ("socks5", "hidden", "hidden_service"):
                raise CommandError("Syntaxe : /tor mode socks5|hidden")
            mode = "hidden_service" if args[1].startswith("hidden") else "socks5"
            kernel.config.set("tor.mode", mode)
            return f"  Mode Tor réglé sur « {mode} ». Relancez avec /tor start."

        if action == "newid":
            if kernel.tor is None or not kernel.tor.active:
                raise CommandError("Tor n'est pas actif.", EXIT_UNAVAILABLE)
            ok = await kernel.tor.new_identity()
            return "  Nouveaux circuits demandés." if ok else "  Demande refusée par le démon."

        if action == "check":
            if kernel.tor is None:
                raise CommandError("Tor n'est pas configuré.", EXIT_UNAVAILABLE)
            ok = await kernel.tor.proxy.check()
            return (f"  Proxy SOCKS5 {'joignable' if ok else 'injoignable'} sur "
                    f"{kernel.tor.config.socks_host}:{kernel.tor.config.socks_port}.")

        raise CommandError("Syntaxe : /tor status|start|stop|mode|newid|check")


# ============================================================== catégorie stockage

class DbCommand(Command):
    name = "/db"
    usage = "/db stats | purge <jours> --confirm | vacuum"
    summary = "Statistiques, purge et compactage de la base locale"
    category = "stockage"
    min_args = 1

    async def execute(self, ctx, args):
        kernel = ctx.kernel
        action = args[0].lower()

        if action == "stats":
            stats = kernel.messages.stats()
            size = kernel.db.file_size()
            return "\n".join([
                f"  Fichier   : {kernel.db.path}  ({size / 1024:.1f} Kio)",
                f"  Messages  : {stats['total']} "
                f"({stats['reçus']} reçus, {stats['émis']} émis, {stats['non_lus']} non lus)",
                f"  Pairs     : {kernel.peers_repo.count()}",
                f"  Groupes   : {kernel.groups_repo.count()}",
                f"  File      : {kernel.offline.count()}",
            ])

        if action == "purge":
            if len(args) < 2 or not args[1].isdigit():
                raise CommandError("Syntaxe : /db purge <jours> --confirm")
            if "--confirm" not in args:
                raise CommandError(
                    f"Suppression définitive des messages de plus de {args[1]} jours.\n"
                    f"  Confirmez avec : /db purge {args[1]} --confirm", EXIT_REFUSED)
            removed = kernel.messages.purge_older_than(int(args[1]))
            logs = kernel.log.purge_older_than(int(args[1]))
            return (f"  {removed} message(s) et {logs} entrée(s) de journal supprimés.\n"
                    "  Lancez /db vacuum pour récupérer l'espace disque.")

        if action == "vacuum":
            before = kernel.db.file_size()
            kernel.db.vacuum()
            after = kernel.db.file_size()
            return f"  Base compactée : {before / 1024:.1f} → {after / 1024:.1f} Kio."

        raise CommandError("Syntaxe : /db stats | purge <jours> --confirm | vacuum")


class IpfsCommand(Command):
    name = "/ipfs"
    usage = "/ipfs status | pin <identifiant>"
    summary = "État du démon IPFS et épinglage de contenus"
    category = "stockage"
    min_args = 1

    async def execute(self, ctx, args):
        ipfs = ctx.kernel.ipfs
        action = args[0].lower()

        if action == "status":
            await ipfs.probe()
            if not ipfs.available:
                return ("  Démon IPFS injoignable.\n"
                        f"  Point d'accès attendu : {ipfs.endpoint}\n"
                        "  Sans lui, la messagerie différée et le transfert de "
                        "fichiers sont désactivés ; le reste fonctionne.")
            pins = await ipfs.pins()
            return (f"  Démon IPFS disponible sur {ipfs.endpoint}\n"
                    f"  Contenus épinglés : {len(pins)}")

        if action == "pin":
            if len(args) < 2:
                raise CommandError("Syntaxe : /ipfs pin <identifiant>")
            if not ipfs.available:
                raise CommandError("Démon IPFS injoignable.", EXIT_UNAVAILABLE)
            ok = await ipfs.pin(args[1])
            return f"  Épinglage {'réussi' if ok else 'échoué'}."

        raise CommandError("Syntaxe : /ipfs status | pin <identifiant>")


# ============================================================ catégorie diagnostic

class LogCommand(Command):
    name = "/log"
    usage = "/log [nombre]"
    summary = "Dernières lignes du journal applicatif"
    category = "diagnostic"

    async def execute(self, ctx, args):
        limit = int(args[0]) if args and args[0].isdigit() else 20
        lines = ctx.console.log_buffer[-limit:]
        if not lines:
            return "  Journal applicatif vide."
        return "\n".join(f"    {line}" for line in lines)


class DebugCommand(Command):
    name = "/debug"
    usage = "/debug on|off"
    summary = "Active ou désactive la journalisation détaillée"
    category = "diagnostic"
    min_args = 1

    async def execute(self, ctx, args):
        state = args[0].lower()
        if state not in ("on", "off"):
            raise CommandError("Syntaxe : /debug on|off")
        ctx.console.debug = (state == "on")
        return f"  Mode détaillé {'activé' if ctx.console.debug else 'désactivé'}."


class TraceCommand(Command):
    name = "/trace"
    usage = "/trace <identifiant de message>"
    summary = "Retrace le parcours d'un message dans le système"
    category = "diagnostic"
    min_args = 1

    async def execute(self, ctx, args):
        stored = ctx.kernel.messages.find(args[0])
        if stored is None:
            candidates = [m for m in ctx.kernel.messages.conversation(
                ctx.kernel.last_peer or "", 100) if m.message_id.startswith(args[0])]
            if not candidates:
                raise CommandError(f"Message inconnu : {args[0]}")
            stored = candidates[0]
        peer = ctx.kernel.registry.get(stored.peer_id)
        etapes = ["composé", "chiffré", "scellé (preuve de travail + signature)",
                  "sérialisé en CBOR"]
        etapes.append("délivré" if stored.delivered else
                      ("déposé hors-ligne" if stored.ipfs_cid else "en file locale"))
        return "\n".join([
            f"  Message   : {stored.message_id}",
            f"  Pair      : {peer.label if peer else stored.peer_id[:16] + '…'}",
            f"  Sens      : {'sortant' if stored.direction == 'out' else 'entrant'}",
            f"  Type      : {stored.msg_type}",
            f"  Horodaté  : {stored.stamp()}",
            f"  IPFS      : {stored.ipfs_cid or '—'}",
            "",
            "  Parcours  : " + " → ".join(etapes),
        ])


COMMANDS = [
    MsgCommand(), OpenCommand(), CloseCommand(), ReplyCommand(), HistoryCommand(),
    UnreadCommand(), FileCommand(), TransfersCommand(), AcceptCommand(),
    RejectCommand(), GetCommand(), QueueCommand(),
    GroupCommand(), GmsgCommand(), GhistoryCommand(),
    SecurityCommand(), AuditCommand(), PowCommand(), RateLimitCommand(),
    VerifyCommand(), PanicCommand(), AnonCommand(),
    TorCommand(), DbCommand(), IpfsCommand(),
    LogCommand(), DebugCommand(), TraceCommand(),
]
