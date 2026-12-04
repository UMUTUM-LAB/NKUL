"""
core/kernel/events.py — Bus d'événements et configuration.

Le bus découple le noyau de la présentation : le noyau ne connaît pas
l'interface, il publie des événements nommés auxquels celle-ci s'abonne. C'est ce
qui permet à la console, à une interface graphique et à un client de test de
coexister sur le même noyau.
"""

from __future__ import annotations

import asyncio
import json
from pathlib import Path
from typing import Any, Callable


class EventBus:
    """Publication/abonnement synchrone et asynchrone, tolérant aux erreurs."""

    def __init__(self) -> None:
        self._handlers: dict[str, list[Callable]] = {}

    def subscribe(self, event: str, handler: Callable) -> None:
        self._handlers.setdefault(event, []).append(handler)

    def unsubscribe(self, event: str, handler: Callable) -> bool:
        handlers = self._handlers.get(event, [])
        if handler in handlers:
            handlers.remove(handler)
            return True
        return False

    def emit(self, event: str, **payload: Any) -> None:
        """
        Notifie les abonnés. L'échec d'un abonné n'affecte jamais les autres,
        ni l'appelant : le noyau ne doit pas tomber parce qu'un afficheur échoue.
        """
        for handler in list(self._handlers.get(event, [])):
            try:
                result = handler(**payload)
                if asyncio.iscoroutine(result):
                    asyncio.create_task(result)
            except Exception as exc:
                # L'échec d'un abonné n'arrête pas les autres — mais il n'est
                # plus avalé : un afficheur qui plante laissait autrefois le
                # bouton « Authentifier » affiché sans qu'aucune trace n'existe.
                from ..erreurs import signaler
                signaler(f"abonné de l'événement « {event} »", exc)
                continue

    def events(self) -> list[str]:
        return sorted(self._handlers)


DEFAULT_CONFIG: dict = {
    "node": {
        "identity_file": "identity.key",
        "database": "nkul.db",
        "salt_file": "keystore.salt",
        "alias": None,
    },
    "network": {
        "dht_port": 8468,
        "transport_port": 9468,
        "transport_host": "0.0.0.0",
        "broadcast_port": 37020,
        "announce_interval": 30,
        "keepalive_interval": 60,
        "keepalive_failures": 3,
        "ack_timeout": 10,
        "enable_lan_discovery": True,
        "enable_dht": True,
        "enable_ipfs_discovery": True,
        "lan_visibility": "announce",
        "bootstrap_nodes": [],
        "stun_servers": [["stun.l.google.com", 19302], ["stun1.l.google.com", 19302]],
    },
    "tor": {
        "enabled": False,
        "mode": "socks5",
        "socks_host": "127.0.0.1",
        "socks_port": 9050,
        "control_port": 9051,
        "control_password": None,
        "hidden_service_port": 8468,
    },
    "ipfs": {
        "enabled": True,
        "api": "http://127.0.0.1:5001/api/v0/",
        "offline_ttl_days": 7,
    },
    "security": {
        "pow_difficulty": 4,
        "rate_limit_capacity": 50,
        "rate_limit_refill": 0.83,
        "replay_cache_ttl": 3600,
        "replay_cache_max": 100000,
        "max_clock_drift": 300,
        "max_message_size": 1048576,
        "session_rotation": 86400,
        "ban_threshold": -10.0,
        "autolock_s": 900,
    },
    "anonymity": {
        "enabled": False,
        "hops": 3,
        "require_authenticated_relays": True,
        "relay_policy": "contacts",      # off | contacts | open
        "relay_quota_per_minute": 120,
        "mix_enabled": True,
        "mix_min_delay_ms": 40,
        "mix_max_delay_ms": 400,
        "mix_batch_size": 4,
        "cover_traffic": False,
        "cover_interval_s": 45,
    },
    "ui": {
        "mode": "console",
        "prompt": "nkul> ",
        "timestamps": True,
        "color": True,
        "history_size": 500,
        # Lot 5 (17.6) — réglés pour la meilleure expérience d'emblée :
        "theme": "auto",                      # suit le mode clair ou sombre du système
        "echelle_texte": 1.0,
        "langue": "fr",
        "orthographe": True,
        "langues_orthographe": ["fr", "en"],  # bilingue, comme on écrit au Cameroun
        "animations": True,
    },
    "relais": {
        # Choix de l'utilisateur (lot 1) : « toujours par relais ». Dès qu'un
        # relais accepte, l'adresse IP n'est plus jamais donnée aux
        # correspondants — ni par la messagerie, ni par les appels.
        "adresse_cachee": True,
        "servir": "contacts",                 # off | contacts | approuves | tous
        "serveurs": [],                       # « id@hôte:port » : votre VPS, d'abord
        "proches": True,                      # à défaut, un correspondant de confiance
        "pour_reseau_local": False,           # sur le réseau local, rien de public à cacher
        "port_udp": 0,                        # passage des appels (0 : port libre)
        "hote_public": None,                  # forcé pour un VPS derrière une redirection
    },
    "securite": {
        "liste_blanche": "off",               # off | contacts | approuves
    },
    "proximite": {
        "bluetooth": False,                   # RFCOMM : à activer quand on en a l'usage
        "canal": 5,
        "relayer": True,                      # faire suivre de proche en proche
        "decouverte_auto": True,              # essayer les appareils appairés (17.8)
    },
    "wifi": {                                 # Wi-Fi sans routeur (17.17)
        "methode": "",                        # celle qui a marché sur ce poste (essayée d'abord)
    },
    "lora": {                                 # radio Meshtastic en USB (17.15)
        "actif": False,
        "port": "",                           # vide : détection automatique (une seule radio)
        "annonce": True,                      # diffuser notre salut signé
        "annonce_s": 600,
        "intervalle_s": 3.0,                  # espacement d'un fragment plein
        "sonde_s": 900,                       # sonde de présence par radio : 15 min au plus
        "passerelle": True,                   # radio active ⇒ pont pour le réseau local (17.17)
        "inscription_s": 300,                 # poste sans radio : réinscription à la passerelle
    },
    "notifications": {
        "silencieux": False,
        "volume": 0.8,
    },
    "messages": {
        "accuses_lecture": True,
        "son": "voix",                        # message vocal : « voix » ou « musique » (17.17.2)
    },
}


class ConfigManager:
    """Configuration en couches : valeurs par défaut, fichier, puis surcharges."""

    def __init__(self, data: dict | None = None, path: Path | None = None) -> None:
        self._data = _deep_merge(DEFAULT_CONFIG, data or {})
        self.path = Path(path) if path else None
        # Prévenus après chaque écriture du fichier PAR NKUL (copie témoin, 17.11).
        self.apres_sauvegarde: list = []

    @classmethod
    def load(cls, path: Path | None) -> "ConfigManager":
        """Charge un fichier de configuration, ou retourne les valeurs par défaut."""
        if path is None:
            return cls()
        path = Path(path)
        if not path.exists():
            return cls(path=path)
        try:
            return cls(json.loads(path.read_text(encoding="utf-8")), path)
        except json.JSONDecodeError as exc:
            raise ValueError(f"Configuration illisible ({path}) : {exc}") from exc

    def get(self, dotted: str, default: Any = None) -> Any:
        """Accès par chemin pointé, par exemple « network.dht_port »."""
        node: Any = self._data
        for part in dotted.split("."):
            if not isinstance(node, dict) or part not in node:
                return default
            node = node[part]
        return node

    def set(self, dotted: str, value: Any) -> None:
        parts = dotted.split(".")
        node = self._data
        for part in parts[:-1]:
            node = node.setdefault(part, {})
        node[parts[-1]] = value

    def section(self, name: str) -> dict:
        value = self._data.get(name, {})
        return dict(value) if isinstance(value, dict) else {}

    def as_dict(self) -> dict:
        return json.loads(json.dumps(self._data))

    def attach(self, path) -> None:
        """
        Associe un fichier de configuration s'il n'y en avait aucun.

        Sans chemin, `save()` échouait en silence : les réglages faits depuis
        l'interface — le nom du nœud au premier chef — étaient perdus au
        redémarrage suivant.
        """
        from pathlib import Path as _Path
        if self.path is None:
            self.path = _Path(path)

    def save(self) -> bool:
        if self.path is None:
            return False
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self.path.write_text(json.dumps(self._data, indent=2, ensure_ascii=False), encoding="utf-8")
        for rappel in list(self.apres_sauvegarde):
            try:
                rappel()
            except Exception:
                pass
        return True

    def validate(self) -> list[str]:
        """Contrôle de cohérence. Retourne la liste des anomalies détectées."""
        errors: list[str] = []
        dht = self.get("network.dht_port")
        transport = self.get("network.transport_port")
        for label, port in (("network.dht_port", dht), ("network.transport_port", transport),
                            ("network.broadcast_port", self.get("network.broadcast_port"))):
            if not isinstance(port, int) or not (1 <= port <= 65535):
                errors.append(f"{label} : port invalide ({port!r})")
        if dht == transport:
            errors.append("network.dht_port et network.transport_port doivent différer")
        difficulty = self.get("security.pow_difficulty")
        if not isinstance(difficulty, int) or not (0 <= difficulty <= 8):
            errors.append("security.pow_difficulty doit être un entier de 0 à 8")
        if self.get("tor.mode") not in ("socks5", "hidden_service"):
            errors.append("tor.mode doit valoir « socks5 » ou « hidden_service »")
        hops = self.get("anonymity.hops")
        if not isinstance(hops, int) or not (1 <= hops <= 5):
            errors.append("anonymity.hops doit être un entier de 1 à 5")
        if self.get("anonymity.relay_policy") not in ("off", "contacts", "open"):
            errors.append("anonymity.relay_policy doit valoir « off », « contacts » ou « open »")
        if not isinstance(self.get("security.max_message_size"), int):
            errors.append("security.max_message_size doit être un entier")
        return errors


def _deep_merge(base: dict, override: dict) -> dict:
    """Fusionne récursivement une surcharge dans une base, sans la modifier."""
    result = json.loads(json.dumps(base))
    for key, value in override.items():
        if isinstance(value, dict) and isinstance(result.get(key), dict):
            result[key] = _deep_merge(result[key], value)
        else:
            result[key] = value
    return result
