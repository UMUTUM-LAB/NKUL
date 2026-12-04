"""
ui/console/commands/chat_cmds.py — Messagerie, groupes, sécurité, Tor, stockage, diagnostic.
"""

from __future__ import annotations

import time
from pathlib import Path

from ..registry import (
    Command, CommandError,
    EXIT_BAD_ARGS, EXIT_CRYPTO, EXIT_NETWORK, EXIT_NO_PEER, EXIT_REFUSED, EXIT_UNAVAILABLE,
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
                "  Transmettez le totem hors-bande — jamais par NKUL, sinon",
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
            ctx.kernel.security.prepare_outbound(invite, ctx.kernel.identity.signing_key)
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

class CallCommand(Command):
    name, aliases = "/call", ("/appel",)
    usage = "/call <pair> [--video]"
    summary = "Appelle un correspondant en audio ou en vidéo"
    category = "appels"
    min_args = 1
    example = "/call bob"

    async def execute(self, ctx, args):
        from ....core.kernel.kernel import KernelError, PeerNotFoundError
        from ....core.media.devices import capacites

        video = "--video" in args
        cible = next((a for a in args if not a.startswith("--")), None)
        if cible is None:
            raise CommandError("Précisez le correspondant à appeler.")

        dispo = capacites()
        avertissements = []
        if not dispo.appel_audio:
            avertissements = ["  Cette machine ne peut ni capter ni restituer le son :"]
            avertissements += [f"    · {m}" for m in dispo.manques()]
            avertissements.append("  L'appel s'établira, mais sans voix.")

        try:
            resultat = await ctx.kernel.place_call(cible, video)
        except PeerNotFoundError as exc:
            raise CommandError(str(exc), EXIT_NO_PEER) from exc
        except KernelError as exc:
            raise CommandError(str(exc), EXIT_REFUSED) from exc

        lignes = avertissements + [
            f"  Appel proposé à {resultat['peer']} "
            f"({'vidéo' if video else 'audio'}).",
            f"    identifiant : {resultat['call_id'][:8]}   port média : {resultat['port']}",
            "",
            "  ⚠ Le flux voyage en direct : votre correspondant verra votre",
            "    adresse réseau, et vous la sienne. La voix ne supporte pas",
            "    l'acheminement indirect — plus d'une demi-seconde de latence.",
        ]
        return "\n".join(lignes)


class AnswerCommand(Command):
    name, aliases = "/answer", ("/repondre",)
    usage = "/answer [identifiant]"
    summary = "Répond à l'appel entrant"
    category = "appels"
    min_args = 0

    async def execute(self, ctx, args):
        from ....core.kernel.kernel import KernelError
        from ....core.media.call import CallState

        entrants = [s for s in ctx.kernel.calls.values()
                    if s.state is CallState.SONNE]
        if not entrants:
            return "  Aucun appel entrant."
        session = next((s for s in entrants if s.call_id.startswith(args[0])),
                       entrants[0]) if args else entrants[0]
        try:
            await ctx.kernel.answer_call(session.call_id, True)
        except KernelError as exc:
            raise CommandError(str(exc), EXIT_REFUSED) from exc
        peer = ctx.kernel.registry.get(session.peer_id)
        return f"  Appel accepté avec {peer.label if peer else 'le correspondant'}."


class HangupCommand(Command):
    name, aliases = "/hangup", ("/raccrocher",)
    usage = "/hangup [identifiant]"
    summary = "Raccroche l'appel en cours, ou refuse un appel entrant"
    category = "appels"
    min_args = 0

    async def execute(self, ctx, args):
        from ....core.media.call import CallState

        entrants = [s for s in ctx.kernel.calls.values()
                    if s.state is CallState.SONNE]
        if entrants and not args:
            await ctx.kernel.answer_call(entrants[0].call_id, False)
            return "  Appel refusé."
        termines = await ctx.kernel.end_call(args[0] if args else None)
        return (f"  {termines} appel(s) terminé(s)." if termines
                else "  Aucun appel en cours.")


class CallsCommand(Command):
    name = "/calls"
    usage = "/calls"
    summary = "Appels en cours, avec qualité et débit"
    category = "appels"

    async def execute(self, ctx, args):
        from ....core.media.devices import capacites

        if not ctx.kernel.calls:
            dispo = capacites()
            lignes = ["  Aucun appel en cours."]
            if not dispo.appel_audio:
                lignes += ["", "  Cette machine ne peut pas encore appeler :"]
                lignes += [f"    · {m}" for m in dispo.manques()]
            return "\n".join(lignes)

        lignes = [f"  {len(ctx.kernel.calls)} appel(s) :", ""]
        for session in ctx.kernel.calls.values():
            etat = session.snapshot()
            peer = ctx.kernel.registry.get(session.peer_id)
            nom = peer.label if peer else session.peer_id[:16] + "…"
            duree = int(etat["durée_s"])
            lignes.append(f"    {etat['appel']}  {nom}  —  {etat['état']}  "
                          f"{duree // 60:02d}:{duree % 60:02d}")
            if session.actif:
                flux, tampon = etat["flux"], etat["tampon"]
                lignes.append(
                    f"              chemin {etat.get('chemin', '?')} · "
                    f"{flux['palier']} · {flux['débit'] // 1000} kbit/s "
                    f"[{flux['état']}] · tampon {tampon['retard_ms']:.0f} ms · "
                    f"perte {tampon['perte'] * 100:.1f} % · "
                    f"aller-retour {etat['aller_retour_ms']:.0f} ms")
                lignes.append(f"              émis {etat['émis']} · "
                              f"reçus {etat['reçus']} · "
                              f"{etat['ko_émis']} Kio / {etat['ko_reçus']} Kio")
                for entree in getattr(session, "journal", [])[-5:]:
                    lignes.append(f"              {entree}")
        from ....core import erreurs
        if erreurs.chemin_journal() is not None:
            lignes.append("")
            lignes.append(f"  Journal des chemins d'appel : "
                          f"{erreurs.chemin_journal().with_name('nkul-appels.log')}")
        return "\n".join(lignes)


class PartageCommand(Command):
    name, aliases = "/partage", ("/share",)
    usage = "/partage creer <fichier> | ouvrir <lien> [--source] | liste | arreter <empreinte>"
    summary = "Partage par lien : quiconque a le lien télécharge, depuis toutes les sources"
    category = "messagerie"
    min_args = 1
    example = "/partage creer ~/Vidéos/concert.mp4"

    async def execute(self, ctx, args):
        from ....core.transfer.essaim import PartageError
        from ....core.transfer.media import human_size

        essaim = ctx.kernel.essaim
        action = args[0].lower()
        try:
            if action in ("creer", "créer", "create"):
                if len(args) < 2:
                    raise CommandError("Syntaxe : /partage creer <fichier>")
                chemin = Path(" ".join(args[1:])).expanduser()
                partage = await essaim.creer(chemin)
                return "\n".join([
                    f"  Partagé : {partage.nom} ({human_size(partage.description.taille)})",
                    "  Lien — quiconque le possède pourra télécharger ce fichier :",
                    "", f"  {partage.lien.texte()}", "",
                    "  Ce nœud en reste la source tant qu'il tourne.",
                    f"  Pour cesser de le servir : /partage arreter {partage.empreinte[:12]}"])
            if action in ("ouvrir", "open"):
                if len(args) < 2:
                    raise CommandError("Syntaxe : /partage ouvrir <lien> [--source]")
                source = "--source" in args
                texte = " ".join(a for a in args[1:] if a != "--source")
                partage = essaim.ouvrir(texte, devenir_source=source)
                return "\n".join([
                    f"  Téléchargement : {partage.nom} — {partage.etat}",
                    ("  Vous en deviendrez source une fois le fichier reçu."
                     if source else
                     "  Vous n'en deviendrez pas source (ajoutez --source pour l'être)."),
                    "  Avancement : /partage liste"])
            if action in ("liste", "list"):
                if not essaim.partages:
                    return "  Aucun partage."
                lignes = []
                for p in essaim.partages.values():
                    r = p.resume()
                    lignes.append(
                        f"  {r['empreinte'][:12]}  {r['nom'][:32]:32}  "
                        f"{human_size(r['taille']) if r['taille'] else '?':>9}  "
                        f"{r['avancement']*100:5.1f} %  {r['etat']}"
                        + ("  · source" if r["source"] else "")
                        + (f"  · {r['sources_actives']} source(s)" if not p.complet else "")
                        + (f"\n      {r['erreur']}" if r["erreur"] else ""))
                return "\n".join(lignes)
            if action in ("arreter", "arrêter", "stop"):
                if len(args) < 2:
                    raise CommandError("Syntaxe : /partage arreter <empreinte>")
                oublier = "--oublier" in args
                if not essaim.arreter(args[1], oublier=oublier):
                    raise CommandError("Partage introuvable (ou préfixe ambigu).")
                return "  Arrêté." + ("" if oublier else "  (/partage arreter <empreinte> --oublier pour l'effacer de la liste)")
        except PartageError as erreur:
            raise CommandError(str(erreur))
        raise CommandError("Action inconnue : creer, ouvrir, liste ou arreter.")


class ErreursCommand(Command):
    name, aliases = "/erreurs", ("/errors",)
    usage = "/erreurs"
    summary = "Dernières erreurs internes, avec leur trace — à transmettre pour diagnostic"
    category = "diagnostic"
    min_args = 0

    async def execute(self, ctx, args):
        from ....core.erreurs import chemin_journal, recentes

        entrees = recentes(5)
        if not entrees:
            return ("  Aucune erreur interne depuis le démarrage.\n"
                    f"  Journal : {chemin_journal()}")
        lignes = [f"  {len(entrees)} erreur(s) interne(s) récente(s) :", ""]
        for e in entrees:
            lignes.append(f"  ── {e['quand']} — {e['contexte']}")
            lignes += ["    " + l for l in e["trace"].rstrip().splitlines()[-8:]]
            lignes.append("")
        lignes.append(f"  Journal complet : {chemin_journal()}")
        return "\n".join(lignes)


class DiagCommand(Command):
    name, aliases = "/diag", ("/diagnostic",)
    usage = "/diag <pair>"
    summary = "Diagnostic de liaison avec un correspondant : adresses, route, authentification"
    category = "diagnostic"
    min_args = 1
    example = "/diag alice"

    async def execute(self, ctx, args):
        k = ctx.kernel
        pair = _need_peer(ctx, args[0])
        t = k.transport
        ep = pair.endpoint
        candidats = t._candidats(ep) if (ep and hasattr(t, "_candidats")) else [ep]
        sortante = bool(ep and ep in getattr(t, "_outbound", {})
                        and not t._outbound[ep].closed)
        canal = getattr(t, "_retours", {}).get(ep or "")
        retour = bool(canal and canal in t._canaux and not t._canaux[canal].closed)
        en_file = 0
        try:
            en_file = k.offline.pending_count(pair.peer_id)
        except Exception:
            pass
        rejets = k.security.snapshot().get("rejections", {})

        def oui(v):
            return "oui" if v else "non"

        lignes = [
            "  Ce nœud :",
            f"    écoute sur ............ {t.host}:{t.port}",
            f"    adresse partagée ...... {k.adresse_a_partager()}",
            f"    adresse annoncée ...... {k.security.local_endpoint}",
            f"    IP publique (box) ..... {k.public_ip or '—'}",
            "",
            f"  Correspondant {pair.label} :",
            f"    adresse connue ........ {ep or '— aucune —'}   (source : {pair.source})",
            f"    adresses essayées ..... {' puis '.join(c for c in candidats if c) or '—'}",
            f"    connexion sortante .... {oui(sortante)}",
            f"    canal de retour ....... {oui(retour)}",
            f"    état du lien .......... {k.link_state(pair)}",
            f"    authentifié ........... {oui(pair.authenticated)}",
            f"    défi en cours ......... {oui(k.handshake.is_pending(pair.peer_id))}",
            f"    messages en attente ... {en_file}",
            "",
            "  Rejets depuis le démarrage : "
            + (", ".join(f"{c} {n}" for c, n in rejets.items()) or "aucun"),
        ]
        if ep and k.public_ip and ep.startswith(k.public_ip + ":"):
            lignes += ["",
                       "  ⚠ L'adresse connue est l'IP publique de votre box : elle "
                       "sera jointe par 127.0.0.1 si ce nœud est sur cette machine."]
        return "\n".join(lignes)


class MemoryCommand(Command):
    name, aliases = "/memory", ("/memoire",)
    usage = "/memory"
    summary = "Hygiène mémoire : ce qui est protégé, et ce qui ne l'est pas"
    category = "sécurité"
    min_args = 0

    async def execute(self, ctx, args):
        from ....core.crypto.memory import etat_durcissement, rapport_memoire

        durcissement = etat_durcissement()
        lignes = [
            "  Durcissement du processus :",
            f"    Image mémoire interdite ... "
            f"{'oui' if durcissement['core'] else 'NON'}",
            f"    Zone d'échange évitée ..... "
            f"{'oui' if durcissement['verrou_global'] else 'non — privilège requis'}",
            f"    Suivi par un tiers refusé . "
            f"{'oui' if durcissement['trace'] else 'non'}",
            "",
            "  Matériel de clé :",
        ]
        for entree in rapport_memoire():
            marque = "✓" if entree["protégé"] else "✗"
            lignes.append(f"    {marque} {entree['élément']}")
            lignes.append(f"        {entree['moyen']}")

        lignes += [
            "",
            "  Python ne permet pas d'effacer un objet immuable, ni de suivre les",
            "  copies que produit l'interpréteur. Ce qui précède réduit la fenêtre",
            "  et le nombre de copies ; cela ne constitue pas une garantie.",
            "  Contre un adversaire disposant de droits privilégiés sur la machine,",
            "  aucune de ces mesures ne protège.",
        ]
        return "\n".join(lignes)


class RatchetCommand(Command):
    name, aliases = "/ratchet", ("/cliquet",)
    usage = "/ratchet [status | forget <pair>]"
    summary = "Sessions à double cliquet — confidentialité persistante"
    category = "sécurité"
    min_args = 0
    example = "/ratchet status"

    async def execute(self, ctx, args):
        gestion = ctx.kernel.ratchets
        if gestion is None:
            raise CommandError("Gestionnaire de cliquet indisponible.",
                               EXIT_UNAVAILABLE)

        action = args[0].lower() if args else "status"

        if action == "forget":
            if len(args) < 2:
                raise CommandError("Syntaxe : /ratchet forget <pair>")
            pair = _need_peer(ctx, args[1])
            oublie = ctx.kernel.oublier_session(pair.peer_id)
            return (f"  Session effacée avec {pair.label}. La prochaine "
                    "conversation en ouvrira une neuve."
                    if oublie else f"  Aucune session avec {pair.label}.")

        etat = gestion.snapshot()
        lignes = [
            f"  Sessions établies : {etat['sessions']}",
            f"  Ouvertes          : {etat['ouvertes']}",
            f"  Adoptées          : {etat['adoptées']}  "
            f"(départages d'initiation simultanée)",
            f"  Conflits          : {etat['conflits']}",
            f"  Échecs            : {etat['échecs']}",
        ]
        if etat["détail"]:
            lignes += ["", "  Par correspondant :"]
            for identifiant, detail in etat["détail"].items():
                pair = ctx.kernel.registry.get(identifiant) if len(identifiant) > 12 else None
                nom = identifiant
                for candidat in ctx.kernel.registry.all():
                    if candidat.peer_id.startswith(identifiant):
                        nom = candidat.label
                        break
                lignes.append(
                    f"    {nom:<18} émis {detail['émis']:>4}  reçus "
                    f"{detail['reçus']:>4}  en réserve {detail['clés_en_réserve']:>3}"
                    + ("  (initiée)" if detail["initiée"] else ""))
        lignes += [
            "",
            "  Chaque message emploie une clé dérivée de la précédente, puis",
            "  effacée. Une clé d'identité compromise n'ouvre donc pas la",
            "  correspondance passée, et l'adversaire perd la session dès qu'un",
            "  aller-retour complet a eu lieu.",
        ]
        return "\n".join(lignes)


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
                kernel.tor = None
                raise CommandError(
                    "Activation impossible :\n    "
                    + "\n    ".join(report["erreurs"])
                    + "\n  Détail complet : /tor check", EXIT_UNAVAILABLE)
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
            from ....core.tor.gateway import TorGateway
            passerelle = kernel.tor or TorGateway(
                {**kernel.config.section("tor"), "enabled": True}, kernel)
            lignes = ["  Vérification des conditions nécessaires à Tor :", ""]
            manquants = 0
            for point in await passerelle.diagnose():
                lignes.append(f"    {'✓' if point['ok'] else '✗'}  {point['nom']}")
                if not point["ok"]:
                    manquants += 1
                    if point.get("remede"):
                        lignes.append(f"          → {point['remede']}")
            lignes.append("")
            lignes.append("  Tout est en place : /tor start pour activer."
                          if not manquants else
                          f"  {manquants} point(s) à corriger avant d'activer Tor.")
            return "\n".join(lignes)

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



# ================================================= messages enrichis (lot 4, 17.5)

def _duree_saisie(texte: str) -> int:
    """« 0 », « off », « 5m », « 1h », « 1j », « 1s » (semaine) → secondes."""
    texte = texte.strip().lower()
    if texte in ("0", "off", "non", "désactivé", "permanent"):
        return 0
    unites = {"m": 60, "min": 60, "h": 3600, "j": 86400, "d": 86400, "s": 604800, "sem": 604800}
    for suffixe in sorted(unites, key=len, reverse=True):
        if texte.endswith(suffixe) and texte[:-len(suffixe)].isdigit():
            return int(texte[:-len(suffixe)]) * unites[suffixe]
    if texte.isdigit():
        return int(texte)
    raise CommandError("Durée attendue : 0 (désactivé), 5m, 1h, 1j ou 1s (semaine).")


class EphemereCommand(Command):
    name, aliases = "/ephemere", ("/éphémère", "/disappear")
    usage = "/ephemere <pair> <durée : 0 | 5m | 1h | 1j | 1s>"
    summary = "Messages éphémères : effacés des deux côtés après la durée choisie"
    category = "messagerie"
    min_args = 2
    example = "/ephemere bob 1h"

    async def execute(self, ctx, args):
        from ....core.kernel.kernel import libelle_duree
        peer = _need_peer(ctx, args[0])
        secondes = _duree_saisie(args[1])
        resultat = await ctx.kernel.regler_ephemere(peer.peer_id, secondes)
        suite = "" if resultat["partage"] or not secondes else (
            f"\n  ⚠ {peer.label} utilise une version antérieure : chez lui, vos messages restent.")
        return f"  Conversation avec {peer.label} : {libelle_duree(secondes)}.{suite}"


class ChercherCommand(Command):
    name, aliases = "/chercher", ("/search", "/rechercher")
    usage = "/chercher <texte> [--avec <pair>]"
    summary = "Recherche dans les messages, sans tenir compte des majuscules ni des accents"
    category = "messagerie"
    min_args = 1
    example = "/chercher réunion --avec bob"

    async def execute(self, ctx, args):
        peer_id = None
        if "--avec" in args:
            i = args.index("--avec")
            if i + 1 >= len(args):
                raise CommandError("Syntaxe : --avec <pair>")
            peer_id = _need_peer(ctx, args[i + 1]).peer_id
            args = args[:i] + args[i + 2:]
        trouves = ctx.kernel.rechercher(" ".join(args), peer_id=peer_id, limite=30)
        if not trouves:
            return "  Aucun message ne contient ce texte."
        lignes = [f"  {len(trouves)} message(s) :"]
        for m in trouves:
            peer = ctx.kernel.registry.get(m.peer_id)
            nom = peer.label if peer else m.peer_id[:12]
            lignes.append(f"    {m.stamp()}  {'→' if m.direction == 'out' else '←'} {nom:16} "
                          f"{m.content.replace(chr(10), ' ')[:90]}")
        return "\n".join(lignes)


class AppelsCommand(Command):
    name, aliases = "/appels", ("/historique-appels",)
    usage = "/appels [pair]"
    summary = "Historique des appels : passés, reçus, manqués, avec leur durée"
    category = "appels"

    async def execute(self, ctx, args):
        peer_id = _need_peer(ctx, " ".join(args)).peer_id if args else None
        appels = ctx.kernel.historique_appels(peer_id, 30)
        if not appels:
            return "  Aucun appel pour l'instant."
        lignes = ["  Historique des appels :"]
        for a in appels:
            peer = ctx.kernel.registry.get(a["peer_id"])
            nom = peer.label if peer else a["peer_id"][:12]
            duree = f"{a['duree_s'] // 60}:{a['duree_s'] % 60:02d}" if a["duree_s"] else "  —  "
            lignes.append(f"    {time.strftime('%d/%m %H:%M', time.localtime(a['debut']))}  "
                          f"{'↗' if a['sortant'] else '↘'} {nom:16} {'vidéo' if a['video'] else 'audio'}  "
                          f"{duree}  {a['issue']}")
        return "\n".join(lignes)


class CategorieCommand(Command):
    name, aliases = "/categorie", ("/catégorie", "/ranger")
    usage = "/categorie <pair> <catégorie>   (sans catégorie : la retire)"
    summary = "Range un correspondant dans une catégorie (Famille, Travail…)"
    category = "contacts"
    min_args = 1
    example = "/categorie bob Famille"

    async def execute(self, ctx, args):
        peer = _need_peer(ctx, args[0])
        nom = " ".join(args[1:]).strip()
        ctx.kernel.ranger(peer.peer_id, nom)
        return (f"  {peer.label} rangé dans « {nom} »." if nom
                else f"  {peer.label} n'a plus de catégorie.")


class SyncCommand(Command):
    name, aliases = "/sync", ("/synchroniser",)
    usage = "/sync <pair>"
    summary = "Synchronise avec un correspondant : messages en attente, fichiers interrompus"
    category = "messagerie"
    min_args = 1

    async def execute(self, ctx, args):
        peer = _need_peer(ctx, " ".join(args))
        r = await ctx.kernel.synchroniser(peer.peer_id)
        presence = f"répond en {r['latence_ms']:.0f} ms" if r["latence_ms"] else "ne répond pas"
        return (f"  {peer.label} {presence} · authentifié : {'oui' if r['authentifie'] else 'non'}\n"
                f"  {r['messages_renvoyes']} message(s) renvoyé(s), "
                f"{r['transferts_repris']} fichier(s) repris.")


class VocalCommand(Command):
    name = "/vocal"
    usage = "/vocal <pair> [secondes]"
    summary = "Enregistre au micro puis envoie un message vocal (10 s par défaut)"
    category = "messagerie"
    min_args = 1

    async def execute(self, ctx, args):
        import asyncio
        from ....core.media.messages_media import EnregistreurVocal, MessageMediaError
        peer = _need_peer(ctx, args[0])
        secondes = min(180, max(1, int(args[1]))) if len(args) > 1 and args[1].isdigit() else 10
        chemin = (ctx.kernel.data_dir / "files" / "envoyés" /
                  f"vocal-{time.strftime('%Y%m%d-%H%M%S')}.ogg")
        try:
            enregistreur = EnregistreurVocal(chemin, source=getattr(ctx.kernel, "_source_micro", None))
            enregistreur.demarrer()
        except (MessageMediaError, Exception) as erreur:
            raise CommandError(f"Enregistrement impossible : {erreur}")
        await asyncio.sleep(secondes)
        duree = enregistreur.arreter()
        r = await ctx.kernel.envoyer_message_media(peer.peer_id, chemin, "vocal")
        return (f"  Message vocal de {duree:.0f} s envoyé à {peer.label}"
                + ("." if r["delivered"] else " — hors ligne, il partira à son retour."))


class SilenceCommand(Command):
    name, aliases = "/silence", ("/ne-pas-deranger", "/dnd")
    usage = "/silence [on|off]"
    summary = "Ne pas déranger : sons et notifications coupés (les alertes de sécurité passent)"
    category = "messagerie"

    async def execute(self, ctx, args):
        actuel = bool(ctx.kernel.config.get("notifications.silencieux", False))
        if args:
            mot = args[0].lower()
            if mot not in ("on", "off", "oui", "non"):
                raise CommandError("Syntaxe : /silence on|off")
            actuel = mot in ("on", "oui")
            ctx.kernel.config.set("notifications.silencieux", actuel)
            try:
                ctx.kernel.config.save()
            except Exception:
                pass
            ctx.kernel.bus.emit("notifications.silence", actif=actuel)
        return "  Ne pas déranger : " + ("activé." if actuel else "désactivé.")


COMMANDS = [
    MsgCommand(), OpenCommand(), CloseCommand(), ReplyCommand(), HistoryCommand(),
    UnreadCommand(), FileCommand(), TransfersCommand(), AcceptCommand(),
    RejectCommand(), GetCommand(), QueueCommand(),
    GroupCommand(), GmsgCommand(), GhistoryCommand(),
    SecurityCommand(), AuditCommand(), PowCommand(), RateLimitCommand(),
    VerifyCommand(), PanicCommand(), AnonCommand(),
    CallCommand(), AnswerCommand(), HangupCommand(), CallsCommand(),
    RatchetCommand(), MemoryCommand(), DiagCommand(), ErreursCommand(),
    PartageCommand(), EphemereCommand(), ChercherCommand(), AppelsCommand(),
    CategorieCommand(), SyncCommand(), VocalCommand(), SilenceCommand(),
    TorCommand(), DbCommand(), IpfsCommand(),
    LogCommand(), DebugCommand(), TraceCommand(),
]
