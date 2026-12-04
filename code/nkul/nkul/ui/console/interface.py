"""
ui/console/interface.py — Interface console interactive.

Corrige V-05. Les prototypes appelaient `input()` directement dans la boucle
asyncio : pendant toute la saisie, la réception de messages était suspendue. La
lecture est ici déportée dans un exécuteur, si bien que les messages entrants
s'affichent en cours de frappe sans jamais interrompre la boucle.

Deux modes coexistent : le mode commande, où chaque ligne est une instruction, et
le mode conversation, où toute ligne ne commençant pas par une barre oblique est
envoyée directement au correspondant courant.
"""

from __future__ import annotations

import asyncio
import shlex
import sys
import time

from .commands import chat_cmds, core_cmds, reseau_cmds
from .registry import (
    Command, CommandContext, CommandError, CommandRegistry, EXIT_OK, EXIT_REFUSED,
    EXIT_UNKNOWN,
)


class Palette:
    """Séquences ANSI, neutralisables si la couleur est désactivée."""

    def __init__(self, enabled: bool = True) -> None:
        self.enabled = enabled and sys.stdout.isatty()

    def _wrap(self, code: str, text: str) -> str:
        return f"\033[{code}m{text}\033[0m" if self.enabled else text

    def dim(self, t): return self._wrap("2", t)
    def bold(self, t): return self._wrap("1", t)
    def blue(self, t): return self._wrap("36", t)
    def green(self, t): return self._wrap("32", t)
    def yellow(self, t): return self._wrap("33", t)
    def red(self, t): return self._wrap("31", t)
    def magenta(self, t): return self._wrap("35", t)


BANNER = r"""
  ╔══════════════════════════════════════════════════════════════════════╗
  ║   N K U L   —   le tambour qui parle                                 ║
  ║   Messagerie pair-à-pair chiffrée de bout en bout          v2.0      ║
  ╚══════════════════════════════════════════════════════════════════════╝
"""


class ConsoleInterface:
    """Boucle de commandes, affichage des événements et mode conversation."""

    def __init__(self, kernel, passphrase: str | None = None) -> None:
        self.kernel = kernel
        # La phrase secrète n'est pas conservée. Une chaîne Python ne peut pas
        # être effacée — elle est même susceptible d'être internée — et la
        # garder pour toute la session en laissait une copie lisible dans la
        # mémoire du processus des heures durant. Les rares opérations qui en
        # ont besoin la redemandent.
        self.passphrase = None
        self.registry = CommandRegistry()
        self.registry.register_all(core_cmds.COMMANDS)
        self.registry.register_all(chat_cmds.COMMANDS)
        self.registry.register_all(reseau_cmds.COMMANDS)

        self.palette = Palette(kernel.config.get("ui.color", True))
        self.prompt = kernel.config.get("ui.prompt", "nkul> ")
        self.show_time = kernel.config.get("ui.timestamps", True)
        self.active_peer: str | None = None
        # Expéditeurs dont un message est arrivé pendant le verrouillage.
        self._attente: dict[str, int] = {}
        self.debug = False
        self.log_buffer: list[str] = []
        self._running = False
        self._last_code = EXIT_OK

        self._subscribe()

    # ------------------------------------------------------------ événements

    def _subscribe(self) -> None:
        bus = self.kernel.bus
        bus.subscribe("message.received", self._on_message)
        bus.subscribe("group.message", self._on_group_message)
        bus.subscribe("group.invited", self._on_invited)
        bus.subscribe("peer.discovered", self._on_discovered)
        bus.subscribe("peer.authenticated", self._on_authenticated)
        bus.subscribe("peer.auth_failed", self._on_auth_failed)
        bus.subscribe("file.received", self._on_file)
        bus.subscribe("security.rejected", self._on_rejected)
        bus.subscribe("keys.rotated", self._on_rotated)
        bus.subscribe("access.locked", self._on_locked)
        bus.subscribe("access.unlocked", self._on_unlocked)

    def _clock(self) -> str:
        return f"[{time.strftime('%H:%M:%S')}] " if self.show_time else ""

    def notify(self, text: str, style=None) -> None:
        """
        Affiche une notification sans détruire la ligne en cours de saisie.

        La séquence efface la ligne courante, écrit la notification, puis
        réaffiche l'invite : la frappe de l'utilisateur n'est pas perdue.
        """
        rendered = style(text) if style else text
        if self.palette.enabled:
            sys.stdout.write("\r\033[K" + rendered + "\n" + self.prompt)
        else:
            sys.stdout.write("\n" + rendered + "\n" + self.prompt)
        sys.stdout.flush()
        self.log_buffer.append(f"{self._clock()}{text}")
        if len(self.log_buffer) > self.kernel.config.get("ui.history_size", 500):
            del self.log_buffer[:100]

    def _on_message(self, peer, text, message=None) -> None:
        if getattr(self.kernel, "is_locked", False):
            # Le message est reçu et persisté ; l'afficher sur un poste
            # verrouillé annulerait l'intérêt du verrou. L'expéditeur est
            # retenu pour le relevé présenté au déverrouillage.
            self._attente[peer.label] = self._attente.get(peer.label, 0) + 1
            self.notify(f"{self._clock()}message reçu — nœud verrouillé",
                        self.palette.dim)
            return
        self.notify(f"{self._clock()}{peer.label} › {text}", self.palette.green)

    def _on_group_message(self, peer, group, text) -> None:
        self.notify(f"{self._clock()}[{group.name}] {peer.label} › {text}",
                    self.palette.magenta)

    def _on_invited(self, peer, name) -> None:
        self.notify(f"{self._clock()}{peer.label} vous invite au groupe « {name} ».  "
                    f"Rejoignez-le avec : /group join {name} <totem>", self.palette.yellow)

    def _on_discovered(self, peer) -> None:
        if self.debug:
            self.notify(f"{self._clock()}pair découvert : {peer.label} "
                        f"({peer.source}, {peer.endpoint})", self.palette.dim)

    def _on_authenticated(self, peer) -> None:
        self.notify(f"{self._clock()}{peer.label} authentifié — empreinte {peer.fingerprint}",
                    self.palette.blue)

    def _on_auth_failed(self, peer) -> None:
        self.notify(f"{self._clock()}échec d'authentification avec {peer.label}",
                    self.palette.red)

    def _on_file(self, peer, descriptor) -> None:
        self.notify(f"{self._clock()}{peer.label} vous transmet « {descriptor.get('name')} »  "
                    f"— récupérez-le avec : /get {descriptor.get('cid')}", self.palette.yellow)

    def _on_rejected(self, code, peer_id) -> None:
        if self.debug:
            self.notify(f"{self._clock()}trame rejetée : {code}", self.palette.dim)

    def _releve_attente(self) -> str | None:
        """Ce qui est arrivé pendant le verrouillage, prêt à être annoncé."""
        if not self._attente:
            return None
        details = ", ".join(f"{nom} ({n})" if n > 1 else nom
                            for nom, n in sorted(self._attente.items()))
        total = sum(self._attente.values())
        self._attente.clear()
        return f"{total} message(s) pendant le verrouillage — {details}"

    def _on_locked(self, raison="") -> None:
        motif = " (inactivité)" if raison == "inactivité" else ""
        self.notify(f"{self._clock()}nœud verrouillé{motif} — /unlock pour reprendre",
                    self.palette.yellow)

    def _on_unlocked(self) -> None:
        """
        Annonce le déverrouillage, et rend compte de l'absence.

        Sans ce relevé, l'utilisateur retrouvait sa console sans le moindre
        indice de ce qui s'était passé : les messages étaient bien enregistrés,
        mais rien ne les signalait et il fallait penser à taper /unread.
        """
        self.notify(f"{self._clock()}nœud déverrouillé", self.palette.green)

        releve = self._releve_attente()
        if releve:
            self.notify(f"  {releve}", self.palette.yellow)
            self.notify("  /unread pour la liste, /history <pair> pour lire.",
                        self.palette.dim)
            return

        non_lus = dict(self.kernel.messages.unread_summary())
        if non_lus:
            details = ", ".join(
                f"{(self.kernel.registry.get(pid).label if self.kernel.registry.get(pid) else pid[:12])} ({n})"
                for pid, n in list(non_lus.items())[:6])
            self.notify(f"  {sum(non_lus.values())} message(s) non lu(s) — {details}",
                        self.palette.yellow)

    def _on_rotated(self, count) -> None:
        self.notify(f"{self._clock()}{count} clé(s) de session renouvelée(s)",
                    self.palette.dim)

    # -------------------------------------------------------------- bannière

    def print_banner(self, report: dict) -> None:
        p = self.palette
        identity = self.kernel.identity
        print(p.blue(BANNER))
        print(f"  Identifiant : {identity.peer_id}")
        print(f"  Empreinte   : {p.bold(identity.fingerprint)}")
        print(f"  Transport   : {report.get('transport', '—')}")

        dht = report.get("dht", {})
        dht_state = ("amorcé" if dht.get("amorcé") else
                     ("en écoute" if dht.get("écoute") else "inactif"))
        print(f"  DHT         : {dht_state}"
              f"        IPFS : {'disponible' if report.get('ipfs') else 'absent'}")
        if report.get("public_ip"):
            print(f"  Adresse pub.: {report['public_ip']}")
        if report.get("tor", {}).get("actif"):
            onion = report["tor"].get("onion")
            print(f"  Tor         : actif{(' — ' + onion) if onion else ''}")

        restored = report.get("peers_restored", 0)
        if restored:
            print(f"  Restauré    : {restored} pair(s), "
                  f"{report.get('groups_restored', 0)} groupe(s)")
        if report.get("offline_collected"):
            print(p.yellow(f"  Différés    : {report['offline_collected']} message(s) relevé(s)"))

        if report.get("identity_created"):
            print()
            print(p.yellow("  Nouvelle identité créée. Sauvegardez identity.key : sa perte"))
            print(p.yellow("  est définitive et vos correspondants ne vous reconnaîtront plus."))

        for warning in report.get("warnings", []):
            print(p.dim(f"  · {warning}"))

        print()
        print(p.dim(f"  {len(self.registry)} commandes — /help pour la liste."))
        print()

    # ------------------------------------------------------------ dispatching

    # Commandes tolérées lorsque le nœud est verrouillé : sans elles,
    # l'utilisateur légitime n'aurait aucun moyen de reprendre la main.
    ALLOWED_WHEN_LOCKED = {"/unlock", "/quit", "/exit", "/q", "/help", "/h", "/?"}

    async def dispatch(self, line: str) -> int:
        """Interprète une ligne et retourne son code de sortie."""
        line = line.strip()
        if not line:
            return EXIT_OK

        if getattr(self.kernel, "is_locked", False):
            premier = line.split()[0].lower() if line.startswith("/") else ""
            if premier not in self.ALLOWED_WHEN_LOCKED:
                print(self.palette.yellow(
                    "  Nœud verrouillé. /unlock pour reprendre."))
                return EXIT_REFUSED
        else:
            self.kernel.access.touch()

        # Mode conversation : tout ce qui ne commence pas par « / » est un message.
        if self.active_peer and not line.startswith("/"):
            return await self._run(self.registry.resolve("/msg"),
                                   [self.active_peer, line], line)

        if not line.startswith("/"):
            print(self.palette.dim(
                "  Les commandes commencent par « / ». Tapez /help, ou ouvrez une "
                "conversation avec /open <pair>."))
            return EXIT_UNKNOWN

        try:
            tokens = shlex.split(line)
        except ValueError:
            tokens = line.split()

        name, args = tokens[0], tokens[1:]
        command = self.registry.resolve(name)
        if command is None:
            suggestion = self.registry.suggest(name)
            print(self.palette.red(f"  Commande inconnue : {name}"))
            if suggestion:
                print(self.palette.dim(f"  Vouliez-vous dire {suggestion} ?"))
            else:
                print(self.palette.dim("  Tapez /help pour la liste des commandes."))
            return EXIT_UNKNOWN

        return await self._run(command, args, line)

    async def _run(self, command: Command, args: list[str], raw: str) -> int:
        ctx = CommandContext(kernel=self.kernel, console=self, raw=raw)
        try:
            command.check(args)
            output = await command.execute(ctx, args)
        except CommandError as exc:
            print(self.palette.red(f"  {exc}"))
            self._last_code = exc.code
            return exc.code
        except Exception as exc:  # une commande fautive ne doit jamais tuer la console
            print(self.palette.red(f"  Erreur interne : {exc}"))
            if self.debug:
                import traceback
                traceback.print_exc()
            self._last_code = 1
            return 1
        if output:
            print(output)
        self._last_code = EXIT_OK
        return EXIT_OK

    # ---------------------------------------------------------------- boucle

    def _current_prompt(self) -> str:
        if getattr(self.kernel, "is_locked", False):
            return "[verrouillé] "
        if self.active_peer:
            peer = self.kernel.registry.get(self.active_peer)
            label = peer.label if peer else self.active_peer[:12]
            return f"[{label}] "
        return self.prompt

    async def _read_line(self) -> str | None:
        """
        Lit une ligne sans bloquer la boucle asyncio.

        C'est le point qui corrige V-05 : `input()` s'exécute dans un fil
        d'exécution séparé, laissant la boucle libre de traiter les trames
        entrantes pendant la saisie.
        """
        loop = asyncio.get_running_loop()
        try:
            return await loop.run_in_executor(None, input, self._current_prompt())
        except (EOFError, KeyboardInterrupt):
            return None

    def stop(self) -> None:
        self._running = False

    async def run(self, report: dict | None = None) -> None:
        """Boucle principale de l'interface."""
        self.print_banner(report or {})
        self._running = True
        while self._running:
            line = await self._read_line()
            if line is None:
                print()
                break
            if not self._running:
                break
            await self.dispatch(line)
        print(self.palette.dim("  Fermeture de l'interface."))
