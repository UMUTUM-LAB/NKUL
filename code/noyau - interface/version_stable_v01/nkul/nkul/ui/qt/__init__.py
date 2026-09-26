"""Interface graphique Qt (optionnelle)."""

from .app import HAS_QT, run_gui

__all__ = ["run_gui", "HAS_QT"]
