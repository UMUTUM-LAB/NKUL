"""Implémentations des commandes, regroupées par domaine."""

from . import chat_cmds, core_cmds

ALL_COMMANDS = core_cmds.COMMANDS + chat_cmds.COMMANDS

__all__ = ["core_cmds", "chat_cmds", "ALL_COMMANDS"]
