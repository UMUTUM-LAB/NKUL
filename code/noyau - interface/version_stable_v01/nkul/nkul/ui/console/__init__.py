"""Interface console : boucle de commandes, registre, motif Commande."""

from .interface import ConsoleInterface
from .registry import Command, CommandContext, CommandError, CommandRegistry

__all__ = ["ConsoleInterface", "CommandRegistry", "Command", "CommandContext", "CommandError"]
