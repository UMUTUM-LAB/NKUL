"""
core/storage/database.py — Base locale SQLite à contenus chiffrés.

Corrige V-01, le défaut le plus grave des prototypes : la clé Fernet y était
produite par `Fernet.generate_key()` à chaque instanciation, si bien que tout
l'historique devenait illisible au redémarrage suivant. La clé est désormais
dérivée de la phrase secrète de l'utilisateur et d'un sel persisté — les mêmes
identifiants rouvrent toujours la même base.

Les champs sensibles sont chiffrés avant insertion : un accès direct au fichier
ne révèle ni contenu de message, ni clé de groupe, ni entrée de journal.
"""

from __future__ import annotations

import sqlite3
from pathlib import Path

import base64

from cryptography.fernet import Fernet, InvalidToken

from ..crypto.keystore import KeyStore, fernet_key_from

SCHEMA = """
CREATE TABLE IF NOT EXISTS peers (
    peer_id       TEXT PRIMARY KEY,
    alias         TEXT UNIQUE,
    public_key    BLOB,
    endpoint      TEXT,
    onion_address TEXT,
    first_seen    INTEGER NOT NULL,
    last_seen     INTEGER NOT NULL,
    trusted       INTEGER NOT NULL DEFAULT 0,
    blocked       INTEGER NOT NULL DEFAULT 0,
    reputation    REAL    NOT NULL DEFAULT 0.0,
    source        TEXT
);

CREATE TABLE IF NOT EXISTS messages (
    id         INTEGER PRIMARY KEY AUTOINCREMENT,
    message_id TEXT UNIQUE NOT NULL,
    peer_id    TEXT NOT NULL,
    group_id   TEXT,
    direction  TEXT NOT NULL,
    msg_type   TEXT NOT NULL,
    content    BLOB NOT NULL,
    timestamp  INTEGER NOT NULL,
    delivered  INTEGER NOT NULL DEFAULT 0,
    read       INTEGER NOT NULL DEFAULT 0,
    ipfs_cid   TEXT
);
CREATE INDEX IF NOT EXISTS idx_msg_peer ON messages(peer_id, timestamp);
CREATE INDEX IF NOT EXISTS idx_msg_group ON messages(group_id, timestamp);

CREATE TABLE IF NOT EXISTS groups (
    group_id   TEXT PRIMARY KEY,
    name       TEXT NOT NULL,
    salt       BLOB NOT NULL,
    totem_hash BLOB NOT NULL,
    group_key  BLOB NOT NULL,
    founder    TEXT NOT NULL,
    created_at INTEGER NOT NULL,
    members    TEXT NOT NULL DEFAULT ''
);

CREATE TABLE IF NOT EXISTS offline_queue (
    id         INTEGER PRIMARY KEY AUTOINCREMENT,
    message_id TEXT NOT NULL,
    recipient  TEXT NOT NULL,
    ipfs_cid   TEXT,
    sealed_key BLOB,
    payload    BLOB,
    created_at INTEGER NOT NULL,
    expires_at INTEGER NOT NULL,
    attempts   INTEGER NOT NULL DEFAULT 0
);

CREATE TABLE IF NOT EXISTS transfers (
    transfer_id TEXT PRIMARY KEY,
    peer_id     TEXT NOT NULL,
    direction   TEXT NOT NULL,
    name        TEXT NOT NULL,
    size        INTEGER NOT NULL,
    mime        TEXT NOT NULL,
    sha256      BLOB NOT NULL,
    sealed_key  BLOB NOT NULL,
    chunk_size  INTEGER NOT NULL,
    chunk_count INTEGER NOT NULL,
    thumbnail   BLOB,
    width       INTEGER NOT NULL DEFAULT 0,
    height      INTEGER NOT NULL DEFAULT 0,
    state       TEXT NOT NULL,
    received    TEXT NOT NULL DEFAULT '',
    path        TEXT,
    created_at  INTEGER NOT NULL,
    updated_at  INTEGER NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_transfer_peer ON transfers(peer_id, created_at);

CREATE TABLE IF NOT EXISTS ratchet_sessions (
    peer_id     TEXT PRIMARY KEY,
    sealed_state BLOB NOT NULL,
    initiated   INTEGER NOT NULL DEFAULT 0,
    sent        INTEGER NOT NULL DEFAULT 0,
    received    INTEGER NOT NULL DEFAULT 0,
    created_at  INTEGER NOT NULL,
    used_at     INTEGER NOT NULL
);

CREATE TABLE IF NOT EXISTS security_log (
    id        INTEGER PRIMARY KEY AUTOINCREMENT,
    timestamp INTEGER NOT NULL,
    level     TEXT NOT NULL,
    event     TEXT NOT NULL,
    peer_id   TEXT,
    payload   BLOB
);
CREATE INDEX IF NOT EXISTS idx_log_time ON security_log(timestamp);
"""


class DatabaseError(Exception):
    """Erreur d'ouverture, de lecture ou de déchiffrement de la base."""


class EncryptedDB:
    """Connexion SQLite assortie d'un chiffrement applicatif des champs sensibles."""

    def __init__(self, path: Path, cipher: Fernet) -> None:
        self.path = Path(path)
        self._cipher = cipher
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self._conn = sqlite3.connect(str(self.path), check_same_thread=False)
        self._conn.row_factory = sqlite3.Row
        self._conn.execute("PRAGMA journal_mode=WAL")
        self._conn.execute("PRAGMA foreign_keys=ON")
        self._conn.executescript(SCHEMA)
        self._conn.commit()

    @classmethod
    def open(cls, path: Path, passphrase: str, keystore: KeyStore) -> "EncryptedDB":
        """
        Ouvre la base en dérivant sa clé depuis la phrase secrète.

        La dérivation emploie un contexte distinct de celui de l'identité, afin
        que la compromission de l'une n'entraîne pas mécaniquement celle de
        l'autre clé.
        """
        from ..crypto.memory import SecretBytes, effacer

        # La clé dérivée vit dans un tampon verrouillé en mémoire, puis est
        # effacée dès que le chiffreur est construit. La copie que `cryptography`
        # conserve à l'intérieur de Fernet reste, elle, hors de notre portée :
        # c'est une limite de la bibliothèque, non un oubli.
        with SecretBytes(keystore.derive(passphrase + "::database"),
                         nom="clé de base") as brute:
            encodee = bytearray(base64.urlsafe_b64encode(brute.to_bytes()))
            try:
                chiffreur = Fernet(bytes(encodee))
            finally:
                effacer(encodee)
        return cls(path, chiffreur)

    # ------------------------------------------------------------ chiffrement

    def encrypt(self, data: bytes | str) -> bytes:
        if isinstance(data, str):
            data = data.encode("utf-8")
        return self._cipher.encrypt(data)

    def decrypt(self, blob: bytes) -> bytes:
        try:
            return self._cipher.decrypt(blob)
        except InvalidToken as exc:
            raise DatabaseError("Contenu illisible : clé incorrecte ou données altérées.") from exc

    def decrypt_text(self, blob: bytes) -> str:
        try:
            return self.decrypt(blob).decode("utf-8", errors="replace")
        except DatabaseError:
            return "⟨contenu illisible⟩"

    # --------------------------------------------------------------- accès

    def execute(self, sql: str, params: tuple = ()) -> sqlite3.Cursor:
        cur = self._conn.execute(sql, params)
        self._conn.commit()
        return cur

    def query(self, sql: str, params: tuple = ()) -> list[sqlite3.Row]:
        return self._conn.execute(sql, params).fetchall()

    def query_one(self, sql: str, params: tuple = ()) -> sqlite3.Row | None:
        return self._conn.execute(sql, params).fetchone()

    def vacuum(self) -> None:
        """Compacte le fichier après une purge."""
        self._conn.execute("VACUUM")
        self._conn.commit()

    def file_size(self) -> int:
        return self.path.stat().st_size if self.path.exists() else 0

    def close(self) -> None:
        try:
            self._conn.commit()
            self._conn.close()
        except sqlite3.Error:
            pass
