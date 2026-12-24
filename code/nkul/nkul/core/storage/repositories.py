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
    lu_par_pair: bool = False
    expire_a: int = 0
    nature: str = ""

    def clock(self) -> str:
        return time.strftime("%d/%m/%Y %H:%M:%S", time.localtime(self.timestamp))

    def stamp(self) -> str:
        return time.strftime("%Y-%m-%d %H:%M", time.localtime(self.timestamp))


class MessageRepository:
    """Historique des conversations, chiffré au repos."""

    def __init__(self, db: EncryptedDB) -> None:
        self.db = db

    def save(self, *, message_id: str, peer_id: str, direction: str, msg_type: str,
             content: str, timestamp: int | None = None, group_id: str | None = None,
             delivered: bool = False, ipfs_cid: str | None = None,
             expire_a: int = 0, nature: str = "") -> bool:
        """Persiste un message. Retourne False si l'identifiant existe déjà."""
        try:
            self.db.execute(
                "INSERT INTO messages (message_id, peer_id, group_id, direction, "
                "msg_type, content, timestamp, delivered, read, ipfs_cid, expire_a, nature) "
                "VALUES (?,?,?,?,?,?,?,?,?,?,?,?)",
                (message_id, peer_id, group_id, direction, msg_type,
                 # Conversation personnelle : clé du correspondant, pour que
                 # sa suppression soit définitive. Groupe : clé de la base —
                 # l'historique du groupe n'appartient pas à un seul membre.
                 (self.db.chiffrer_pour(peer_id, content) if group_id is None
                  else self.db.encrypt(content)), timestamp or int(time.time()),
                 int(delivered), int(direction == "out"), ipfs_cid, int(expire_a), nature),
            )
            return True
        except Exception:
            return False  # contrainte d'unicité : message déjà connu

    def _row(self, row) -> StoredMessage:
        return StoredMessage(
            id=row["id"], message_id=row["message_id"], peer_id=row["peer_id"],
            group_id=row["group_id"], direction=row["direction"],
            msg_type=row["msg_type"], content=self.db.decrypt_text(row["content"], row["peer_id"]),
            timestamp=row["timestamp"], delivered=bool(row["delivered"]),
            read=bool(row["read"]), ipfs_cid=row["ipfs_cid"],
            lu_par_pair=bool(row["lu_par_pair"]), expire_a=row["expire_a"] or 0,
            nature=row["nature"] or "",
        )

    def conversation(self, peer_id: str, limit: int = 30,
                     avant: tuple[int, str] | None = None) -> list[StoredMessage]:
        """
        Les `limit` derniers messages, en ordre chronologique.

        `avant` = (horodatage, identifiant) du plus ancien message déjà affiché :
        la page précédente. L'identifiant départage les messages de la même
        seconde, si bien qu'aucun n'est sauté ni affiché deux fois.
        """
        if avant is None:
            rows = self.db.query(
                "SELECT * FROM messages WHERE peer_id = ? AND group_id IS NULL "
                "ORDER BY timestamp DESC, message_id DESC LIMIT ?", (peer_id, limit))
        else:
            rows = self.db.query(
                "SELECT * FROM messages WHERE peer_id = ? AND group_id IS NULL "
                "AND (timestamp < ? OR (timestamp = ? AND message_id < ?)) "
                "ORDER BY timestamp DESC, message_id DESC LIMIT ?",
                (peer_id, avant[0], avant[0], avant[1], limit))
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
        return len(self.marquer_lus(peer_id))

    def marquer_lus(self, peer_id: str) -> list[str]:
        """Marque lus les messages reçus de ce correspondant ; retourne leurs identifiants."""
        ids = [r["message_id"] for r in self.db.query(
            "SELECT message_id FROM messages WHERE peer_id = ? AND read = 0 "
            "AND direction = 'in' AND group_id IS NULL", (peer_id,))]
        self.db.execute("UPDATE messages SET read = 1 WHERE peer_id = ? AND read = 0", (peer_id,))
        return ids

    def noter_lus_par_pair(self, peer_id: str, ids: list[str]) -> list[str]:
        """Accusé de lecture reçu : nos messages lus par ce correspondant."""
        marques = []
        for message_id in ids[:500]:
            if self.db.execute(
                    "UPDATE messages SET lu_par_pair = 1, delivered = 1 WHERE message_id = ? "
                    "AND peer_id = ? AND direction = 'out' AND lu_par_pair = 0",
                    (message_id, peer_id)).rowcount:
                marques.append(message_id)
        return marques

    def expirer(self, maintenant: int | None = None) -> list[str]:
        """Efface les messages éphémères échus ; retourne les correspondants concernés."""
        maintenant = maintenant or int(time.time())
        pairs = [r["peer_id"] for r in self.db.query(
            "SELECT DISTINCT peer_id FROM messages WHERE expire_a > 0 AND expire_a <= ?",
            (maintenant,))]
        if pairs:
            self.db.execute("DELETE FROM messages WHERE expire_a > 0 AND expire_a <= ?",
                            (maintenant,))
        return pairs

    def rechercher(self, texte: str, peer_id: str | None = None,
                   group_id: str | None = None, limite: int = 100) -> list[StoredMessage]:
        """
        Recherche plein texte. Le contenu est chiffré au repos : on déchiffre et
        on compare en mémoire, sans casse ni accents (« eleve » trouve « élève »).
        """
        import unicodedata

        def plat(chaine: str) -> str:
            return "".join(c for c in unicodedata.normalize("NFD", chaine.casefold())
                           if unicodedata.category(c) != "Mn")

        cherche = plat(texte.strip())
        if not cherche:
            return []
        conditions, parametres = [], []
        if peer_id:
            conditions.append("peer_id = ? AND group_id IS NULL")
            parametres.append(peer_id)
        if group_id:
            conditions.append("group_id = ?")
            parametres.append(group_id)
        sql = "SELECT * FROM messages" + (" WHERE " + " AND ".join(conditions) if conditions else "")
        sql += " ORDER BY timestamp DESC"
        trouves = []
        for row in self.db.query(sql, tuple(parametres)):
            message = self._row(row)
            if cherche in plat(message.content):
                trouves.append(message)
                if len(trouves) >= limite:
                    break
        return trouves

    def mark_delivered(self, message_id: str) -> bool:
        return self.db.execute(
            "UPDATE messages SET delivered = 1 WHERE message_id = ? AND delivered = 0",
            (message_id,)).rowcount > 0

    def find(self, message_id: str) -> StoredMessage | None:
        row = self.db.query_one("SELECT * FROM messages WHERE message_id = ?", (message_id,))
        return self._row(row) if row else None

    def supprimer(self, message_id: str) -> bool:
        """Supprime un message de cet appareil seulement (le correspondant garde le sien)."""
        return self.db.execute("DELETE FROM messages WHERE message_id = ?", (message_id,)).rowcount > 0

    def changer_identifiant(self, ancien: str, nouveau: str) -> bool:
        """Un message réémis sous un nouvel identifiant (resynchronisation du cliquet)."""
        return self.db.execute("UPDATE messages SET message_id = ?, delivered = 0 WHERE message_id = ?",
                               (nouveau, ancien)).rowcount > 0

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

    def set_ephemere(self, peer_id: str, secondes: int) -> None:
        self.db.execute("UPDATE peers SET ephemere_s = ? WHERE peer_id = ?", (int(secondes), peer_id))

    def set_nom_annonce(self, peer_id: str, nom: str) -> None:
        self.db.execute("UPDATE peers SET nom_annonce = ? WHERE peer_id = ?", (nom[:40], peer_id))

    def set_adresse_internet(self, peer_id: str, adresse: str) -> None:
        self.db.execute("UPDATE peers SET adresse_internet = ? WHERE peer_id = ?",
                        (adresse[:80], peer_id))

    def set_categorie(self, peer_id: str, categorie: str) -> None:
        self.db.execute("UPDATE peers SET categorie = ? WHERE peer_id = ?", (categorie.strip()[:40], peer_id))

    def categories(self) -> list[str]:
        return [r["categorie"] for r in self.db.query(
            "SELECT DISTINCT categorie FROM peers WHERE categorie != '' ORDER BY categorie")]

    def set_etat(self, peer_id: str, etat: str) -> None:
        """'' (visible), 'archive' (masqué, conservé) ou 'corbeille' (en attente d'effacement)."""
        self.db.execute("UPDATE peers SET etat = ?, etat_depuis = ? WHERE peer_id = ?",
                        (etat, int(time.time()) if etat else 0, peer_id))

    def par_etat(self, etat: str) -> list:
        return self.db.query("SELECT * FROM peers WHERE etat = ? ORDER BY etat_depuis", (etat,))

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


class TransferRepository:
    """
    Persistance des transferts de fichiers.

    La clé de déchiffrement est scellée avant insertion : elle ouvre le fichier
    reçu, elle a donc la même valeur qu'un contenu de message. La conserver en
    clair dans la base annulerait le chiffrement de celle-ci.

    Les indices de fragments reçus sont stockés sous forme compacte : sur un
    fichier de 500 Mio, la liste exhaustive occuperait plusieurs dizaines de
    milliers d'entrées.
    """

    def __init__(self, db: EncryptedDB) -> None:
        self.db = db

    @staticmethod
    def _compact(indices: set[int]) -> str:
        """Comprime une suite d'indices en intervalles : « 0-511,700,900-905 »."""
        if not indices:
            return ""
        morceaux, debut, precedent = [], None, None
        for index in sorted(indices):
            if debut is None:
                debut = precedent = index
                continue
            if index == precedent + 1:
                precedent = index
                continue
            morceaux.append(f"{debut}-{precedent}" if debut != precedent else str(debut))
            debut = precedent = index
        morceaux.append(f"{debut}-{precedent}" if debut != precedent else str(debut))
        return ",".join(morceaux)

    @staticmethod
    def _expand(compact: str) -> set[int]:
        indices: set[int] = set()
        for morceau in filter(None, (compact or "").split(",")):
            if "-" in morceau:
                debut, fin = morceau.split("-", 1)
                indices.update(range(int(debut), int(fin) + 1))
            else:
                indices.add(int(morceau))
        return indices

    def save(self, transfer) -> None:
        m = transfer.manifest
        self.db.execute(
            "INSERT OR REPLACE INTO transfers (transfer_id, peer_id, direction, name, "
            "size, mime, sha256, sealed_key, chunk_size, chunk_count, thumbnail, "
            "width, height, state, received, path, created_at, updated_at, "
            "nature, duree_s, lu_a, groupe_id) "
            "VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
            (m.transfer_id, transfer.peer_id, transfer.direction, m.name, m.size,
             m.mime, m.sha256, self.db.chiffrer_pour(transfer.peer_id, m.key),
             m.chunk_size, m.chunk_count,
             m.thumbnail, m.width, m.height, transfer.state,
             self._compact(transfer.received),
             str(transfer.path) if transfer.path else None,
             m.created_at, int(time.time()),
             getattr(m, "nature", "") or "", float(getattr(m, "duree_s", 0.0) or 0.0),
             int(getattr(transfer, "lu_a", 0) or 0), getattr(m, "groupe_id", None) or ""))

    def all(self) -> list:
        from pathlib import Path

        from ..transfer.manager import Transfer
        from ..transfer.manifest import FileManifest

        transferts = []
        for row in self.db.query("SELECT * FROM transfers ORDER BY created_at DESC"):
            try:
                key = self.db.dechiffrer_de(row["peer_id"], row["sealed_key"])
            except Exception:
                continue   # clé illisible : transfert ignoré plutôt que bloquant
            manifest = FileManifest(
                transfer_id=row["transfer_id"], name=row["name"], size=row["size"],
                mime=row["mime"], sha256=row["sha256"], key=key,
                chunk_size=row["chunk_size"], chunk_count=row["chunk_count"],
                thumbnail=row["thumbnail"], width=row["width"], height=row["height"],
                created_at=row["created_at"],
                nature=row["nature"] or "", duree_s=float(row["duree_s"] or 0.0))
            manifest.groupe_id = row["groupe_id"] or None
            transfert = Transfer(
                manifest=manifest, peer_id=row["peer_id"], direction=row["direction"],
                state=row["state"], received=self._expand(row["received"]),
                path=Path(row["path"]) if row["path"] else None)
            transfert.lu_a = int(row["lu_a"] or 0)
            transferts.append(transfert)
        return transferts

    def delete(self, transfer_id: str) -> bool:
        return self.db.execute("DELETE FROM transfers WHERE transfer_id = ?",
                               (transfer_id,)).rowcount > 0

    def count(self) -> int:
        return self.db.query_one("SELECT COUNT(*) AS n FROM transfers")["n"]


class RatchetRepository:
    """
    Persistance des sessions à double cliquet.

    L'état d'une session permet de déchiffrer les messages à venir : c'est le
    secret le plus sensible du système après la clé d'identité. Il est donc
    scellé avant insertion, comme le contenu des messages.
    """

    def __init__(self, db: EncryptedDB) -> None:
        self.db = db

    def save(self, session) -> None:
        self.db.execute(
            "INSERT OR REPLACE INTO ratchet_sessions (peer_id, sealed_state, "
            "initiated, sent, received, created_at, used_at) "
            "VALUES (?,?,?,?,?,?,?)",
            (session.peer_id, self.db.encrypt(session.ratchet.serialiser()),
             int(session.initiee), session.messages_emis, session.messages_recus,
             int(session.creee_le), int(session.utilisee_le)))

    def all(self) -> list:
        from ..crypto.ratchet import DoubleRatchet, RatchetError
        from ..crypto.ratchet_manager import SessionCliquet

        sessions = []
        for row in self.db.query("SELECT * FROM ratchet_sessions"):
            try:
                ratchet = DoubleRatchet.deserialiser(
                    self.db.decrypt(row["sealed_state"]))
            except (RatchetError, Exception):
                # Session illisible : on l'ignore plutôt que d'empêcher le
                # démarrage. Elle sera rouverte au prochain échange.
                continue
            sessions.append(SessionCliquet(
                peer_id=row["peer_id"], ratchet=ratchet,
                initiee=bool(row["initiated"]),
                creee_le=row["created_at"], utilisee_le=row["used_at"],
                messages_emis=row["sent"], messages_recus=row["received"]))
        return sessions

    def delete(self, peer_id: str) -> bool:
        return self.db.execute(
            "DELETE FROM ratchet_sessions WHERE peer_id = ?", (peer_id,)).rowcount > 0

    def count(self) -> int:
        return self.db.query_one("SELECT COUNT(*) AS n FROM ratchet_sessions")["n"]
