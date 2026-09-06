"""
core/storage/repositories.py — Accès typé à la base locale.

Chaque dépôt expose les opérations métier d'une table et se charge du
chiffrement des champs sensibles. Les couches supérieures ne manipulent jamais
de SQL ni de contenu chiffré.
"""

from __future__ import annotations

import json
import time
from dataclasses import dataclass

from .database import EncryptedDB


@dataclass
class StoredMessage:
    """Message persisté, restitué en clair après déchiffrement."""

    id: int
    message_id: str
    peer_id: str
    group_id: str | None
    direction: str          # "in" ou "out"
    msg_type: str
    content: str
    timestamp: int
    delivered: bool
    read: bool
    ipfs_cid: str | None

    def clock(self) -> str:
        return time.strftime("%H:%M:%S", time.localtime(self.timestamp))

    def stamp(self) -> str:
        return time.strftime("%Y-%m-%d %H:%M", time.localtime(self.timestamp))


class MessageRepository:
    """Historique des conversations, chiffré au repos."""

    def __init__(self, db: EncryptedDB) -> None:
        self.db = db

    def save(self, *, message_id: str, peer_id: str, direction: str, msg_type: str,
             content: str, timestamp: int | None = None, group_id: str | None = None,
             delivered: bool = False, ipfs_cid: str | None = None) -> bool:
        """Persiste un message. Retourne False si l'identifiant existe déjà."""
        try:
            self.db.execute(
                "INSERT INTO messages (message_id, peer_id, group_id, direction, "
                "msg_type, content, timestamp, delivered, read, ipfs_cid) "
                "VALUES (?,?,?,?,?,?,?,?,?,?)",
                (message_id, peer_id, group_id, direction, msg_type,
                 self.db.encrypt(content), timestamp or int(time.time()),
                 int(delivered), int(direction == "out"), ipfs_cid),
            )
            return True
        except Exception:
            return False  # contrainte d'unicité : message déjà connu

    def _row(self, row) -> StoredMessage:
        return StoredMessage(
            id=row["id"], message_id=row["message_id"], peer_id=row["peer_id"],
            group_id=row["group_id"], direction=row["direction"],
            msg_type=row["msg_type"], content=self.db.decrypt_text(row["content"]),
            timestamp=row["timestamp"], delivered=bool(row["delivered"]),
            read=bool(row["read"]), ipfs_cid=row["ipfs_cid"],
        )

    def conversation(self, peer_id: str, limit: int = 30) -> list[StoredMessage]:
        rows = self.db.query(
            "SELECT * FROM messages WHERE peer_id = ? AND group_id IS NULL "
            "ORDER BY timestamp DESC LIMIT ?", (peer_id, limit))
        return [self._row(r) for r in reversed(rows)]

    def group_history(self, group_id: str, limit: int = 30) -> list[StoredMessage]:
        rows = self.db.query(
            "SELECT * FROM messages WHERE group_id = ? ORDER BY timestamp DESC LIMIT ?",
            (group_id, limit))
        return [self._row(r) for r in reversed(rows)]

    def unread_summary(self) -> list[tuple[str, int]]:
        rows = self.db.query(
            "SELECT peer_id, COUNT(*) AS n FROM messages "
            "WHERE read = 0 AND direction = 'in' GROUP BY peer_id ORDER BY n DESC")
        return [(r["peer_id"], r["n"]) for r in rows]

    def mark_read(self, peer_id: str) -> int:
        return self.db.execute(
            "UPDATE messages SET read = 1 WHERE peer_id = ? AND read = 0",
            (peer_id,)).rowcount

    def mark_delivered(self, message_id: str) -> bool:
        return self.db.execute(
            "UPDATE messages SET delivered = 1 WHERE message_id = ?",
            (message_id,)).rowcount > 0

    def find(self, message_id: str) -> StoredMessage | None:
        row = self.db.query_one("SELECT * FROM messages WHERE message_id = ?", (message_id,))
        return self._row(row) if row else None

    def purge_older_than(self, days: int) -> int:
        cutoff = int(time.time()) - days * 86400
        return self.db.execute("DELETE FROM messages WHERE timestamp < ?", (cutoff,)).rowcount

    def clear(self) -> int:
        return self.db.execute("DELETE FROM messages").rowcount

    def stats(self) -> dict:
        row = self.db.query_one(
            "SELECT COUNT(*) AS total, "
            "SUM(direction = 'in') AS reçus, SUM(direction = 'out') AS émis, "
            "SUM(read = 0 AND direction = 'in') AS non_lus FROM messages")
        return {k: (row[k] or 0) for k in ("total", "reçus", "émis", "non_lus")}


class PeerRepository:
    """Registre persistant des pairs rencontrés."""

    def __init__(self, db: EncryptedDB) -> None:
        self.db = db

    def upsert(self, peer_id: str, *, endpoint: str | None = None, alias: str | None = None,
               onion_address: str | None = None, source: str | None = None,
               trusted: bool | None = None, blocked: bool | None = None,
               reputation: float | None = None) -> None:
        now = int(time.time())
        existing = self.db.query_one("SELECT * FROM peers WHERE peer_id = ?", (peer_id,))
        if existing is None:
            self.db.execute(
                "INSERT INTO peers (peer_id, alias, endpoint, onion_address, first_seen, "
                "last_seen, trusted, blocked, reputation, source) VALUES (?,?,?,?,?,?,?,?,?,?)",
                (peer_id, alias, endpoint, onion_address, now, now,
                 int(bool(trusted)), int(bool(blocked)), reputation or 0.0, source))
            return

        fields, values = ["last_seen = ?"], [now]
        for column, value in (("endpoint", endpoint), ("alias", alias),
                              ("onion_address", onion_address), ("source", source)):
            if value is not None:
                fields.append(f"{column} = ?")
                values.append(value)
        for column, value in (("trusted", trusted), ("blocked", blocked)):
            if value is not None:
                fields.append(f"{column} = ?")
                values.append(int(value))
        if reputation is not None:
            fields.append("reputation = ?")
            values.append(reputation)
        values.append(peer_id)
        self.db.execute(f"UPDATE peers SET {', '.join(fields)} WHERE peer_id = ?", tuple(values))

    def find(self, peer_id: str):
        return self.db.query_one("SELECT * FROM peers WHERE peer_id = ?", (peer_id,))

    def by_alias(self, alias: str):
        return self.db.query_one("SELECT * FROM peers WHERE alias = ?", (alias,))

    def all(self) -> list:
        return self.db.query("SELECT * FROM peers ORDER BY last_seen DESC")

    def contacts(self) -> list:
        return self.db.query("SELECT * FROM peers WHERE alias IS NOT NULL ORDER BY alias")

    def set_alias(self, peer_id: str, alias: str | None) -> None:
        self.db.execute("UPDATE peers SET alias = ? WHERE peer_id = ?", (alias, peer_id))

    def delete(self, peer_id: str) -> bool:
        return self.db.execute("DELETE FROM peers WHERE peer_id = ?", (peer_id,)).rowcount > 0

    def blocked_ids(self) -> set[str]:
        return {r["peer_id"] for r in self.db.query("SELECT peer_id FROM peers WHERE blocked = 1")}

    def count(self) -> int:
        return self.db.query_one("SELECT COUNT(*) AS n FROM peers")["n"]


class GroupRepository:
    """Persistance des groupes tribaux et de leurs clés, scellées au repos."""

    def __init__(self, db: EncryptedDB) -> None:
        self.db = db

    def save(self, group) -> None:
        row = group.to_row()
        self.db.execute(
            "INSERT OR REPLACE INTO groups (group_id, name, salt, totem_hash, "
            "group_key, founder, created_at, members) VALUES (?,?,?,?,?,?,?,?)",
            (row["group_id"], row["name"], row["salt"], row["totem_hash"],
             self.db.encrypt(row["group_key"]), row["founder"], row["created_at"],
             json.dumps(row["members"])))

    def all_rows(self) -> list[dict]:
        out = []
        for r in self.db.query("SELECT * FROM groups ORDER BY name"):
            try:
                key = self.db.decrypt(r["group_key"])
            except Exception:
                continue  # groupe illisible : ignoré plutôt que bloquant
            out.append({
                "group_id": r["group_id"], "name": r["name"], "salt": r["salt"],
                "totem_hash": r["totem_hash"], "group_key": key,
                "founder": r["founder"], "created_at": r["created_at"],
                "members": json.loads(r["members"] or "[]"),
            })
        return out

    def delete(self, group_id: str) -> bool:
        return self.db.execute("DELETE FROM groups WHERE group_id = ?", (group_id,)).rowcount > 0

    def clear(self) -> int:
        return self.db.execute("DELETE FROM groups").rowcount

    def count(self) -> int:
        return self.db.query_one("SELECT COUNT(*) AS n FROM groups")["n"]


class LogRepository:
    """Journal de sécurité, chiffré entrée par entrée."""

    def __init__(self, db: EncryptedDB) -> None:
        self.db = db

    def log(self, level: str, event: str, peer_id: str | None = None, **fields) -> None:
        self.db.execute(
            "INSERT INTO security_log (timestamp, level, event, peer_id, payload) VALUES (?,?,?,?,?)",
            (int(time.time()), level, event, peer_id, self.db.encrypt(json.dumps(fields))))

    def tail(self, n: int = 20) -> list[dict]:
        rows = self.db.query("SELECT * FROM security_log ORDER BY timestamp DESC LIMIT ?", (n,))
        out = []
        for r in reversed(rows):
            try:
                payload = json.loads(self.db.decrypt_text(r["payload"]))
            except Exception:
                payload = {}
            out.append({"timestamp": r["timestamp"], "level": r["level"],
                        "event": r["event"], "peer_id": r["peer_id"], "payload": payload})
        return out

    def purge_older_than(self, days: int) -> int:
        cutoff = int(time.time()) - days * 86400
        return self.db.execute("DELETE FROM security_log WHERE timestamp < ?", (cutoff,)).rowcount

    def clear(self) -> int:
        return self.db.execute("DELETE FROM security_log").rowcount
