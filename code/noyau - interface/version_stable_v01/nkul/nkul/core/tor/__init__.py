"""Module Tor optionnel : proxy SOCKS5 et service caché."""

from .gateway import HAS_SOCKS, HAS_STEM, TorConfig, TorError, TorGateway

__all__ = ["TorGateway", "TorConfig", "TorError", "HAS_SOCKS", "HAS_STEM"]
