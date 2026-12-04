"""
ui/console/registry.py — Motif Commande et registre.

Chaque commande est une classe portant son nom, ses alias, sa syntaxe, sa
catégorie et son nombre minimal d'arguments. Le registre les indexe, produit
l'aide automatiquement et suggère la commande la plus proche en cas de faute de
frappe. Ajouter une commande consiste à déclarer une classe : la boucle de
dispatch n'est jamais modifiée.
"""

from __future__ import annotations

import difflib
from abc import ABC, abstractmethod
from dataclasses import dataclass

# Codes de sortie normalisés (dossier §39)
EXIT_OK = 0
EXIT_UNKNOWN = 1
EXIT_BAD_ARGS = 2
EXIT_NO_PEER = 3
EXIT_NETWORK = 4
EXIT_CRYPTO = 5
EXIT_REFUSED = 6
EXIT_UNAVAILABLE = 7

CATEGORIES = [
    "général", "identité", "réseau", "contacts", "messagerie",
    "groupes", "appels", "sécurité", "tor", "stockage", "diagnostic",
]


class CommandError(Exception):
    """Échec d'exécution porteur d'un code de sortie."""

    def __init__(self, message: str, code: int = EXIT_BAD_ARGS) -> None:
        super().__init__(message)
        self.code = code


@dataclass
class CommandContext:
    """Contexte transmis à chaque commande lors de son exécution."""

    kernel: object
    console: object
    raw: str = ""


class Command(ABC):
    """Contrat commun à toutes les commandes de la console."""

    name: str = ""
    aliases: tuple[str, ...] = ()
    usage: str = ""
    summary: str = ""
    category: str = "général"
    min_args: int = 0
    destructive: bool = False
    example: str = ""

    @abstractmethod
    async def execute(self, ctx: CommandContext, args: list[str]) -> str:
        """Exécute la commande et retourne le texte à afficher."""

    def check(self, args: list[str]) -> None:
        """Contrôle d'arité, appliqué avant l'exécution."""
        if len(args) < self.min_args:
            raise CommandError(f"Syntaxe : {self.usage}", EXIT_BAD_ARGS)

    def help_text(self) -> str:
        lines = [f"  {self.name}   —   {self.summary}",
                 f"  Syntaxe  : {self.usage}"]
        if self.aliases:
            lines.append(f"  Alias    : {', '.join(self.aliases)}")
        if self.example:
            lines.append(f"  Exemple  : {self.example}")
        if self.destructive:
            lines.append("  ⚠ Commande destructive : exige --confirm.")
        return "\n".join(lines)


class CommandRegistry:
    """Index des commandes, par nom et par alias."""

    def __init__(self) -> None:
        self._commands: dict[str, Command] = {}
        self._aliases: dict[str, str] = {}

    def register(self, command: Command) -> None:
        self._commands[command.name] = command
        for alias in command.aliases:
            self._aliases[alias] = command.name

    def register_all(self, commands) -> None:
        for command in commands:
            self.register(command)

    def resolve(self, token: str) -> Command | None:
        """Retrouve une commande par son nom ou par un alias."""
        token = token.lower()
        if token in self._commands:
            return self._commands[token]
        target = self._aliases.get(token)
        return self._commands.get(target) if target else None

    def suggest(self, token: str) -> str | None:
        """Propose la commande la plus proche d'une saisie erronée."""
        candidates = list(self._commands) + list(self._aliases)
        matches = difflib.get_close_matches(token.lower(), candidates, n=1, cutoff=0.6)
        return matches[0] if matches else None

    def complete(self, prefix: str) -> list[str]:
        prefix = prefix.lower()
        return sorted(n for n in list(self._commands) + list(self._aliases)
                      if n.startswith(prefix))

    def by_category(self) -> dict[str, list[Command]]:
        grouped: dict[str, list[Command]] = {}
        for command in self._commands.values():
            grouped.setdefault(command.category, []).append(command)
        for commands in grouped.values():
            commands.sort(key=lambda c: c.name)
        return {c: grouped[c] for c in CATEGORIES if c in grouped}

    def all(self) -> list[Command]:
        return sorted(self._commands.values(), key=lambda c: (c.category, c.name))

    def __len__(self) -> int:
        return len(self._commands)
