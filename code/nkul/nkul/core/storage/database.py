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

CREATE TABLE IF NOT EXISTS vus_tardifs (
    message_id TEXT PRIMARY KEY,
    expire_a   INTEGER NOT NULL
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

-- Clé de contenu propre à chaque correspondant (17.4). Détruire cette ligne
-- rend illisible tout ce qui reste de lui, où que ce soit : c'est
-- l'« effacement cryptographique ».
CREATE TABLE IF NOT EXISTS cles_contenu (
    peer_id TEXT PRIMARY KEY,
    cle     BLOB NOT NULL
);

-- Empreintes des correspondants effacés définitivement : une sauvegarde
-- restaurée ne les fait pas revenir. Empreinte à clé : sans la phrase secrète,
-- impossible de vérifier si un identifiant donné y figure.
CREATE TABLE IF NOT EXISTS effaces (
    empreinte BLOB PRIMARY KEY,
    quand     INTEGER NOT NULL
);

-- Historique des appels (17.4).
CREATE TABLE IF NOT EXISTS appels (
    id        INTEGER PRIMARY KEY AUTOINCREMENT,
    call_id   TEXT NOT NULL,
    peer_id   TEXT NOT NULL,
    sortant   INTEGER NOT NULL,
    video     INTEGER NOT NULL,
    debut     INTEGER NOT NULL,
    duree_s   INTEGER NOT NULL DEFAULT 0,
    issue     TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_appels_peer ON appels(peer_id, debut);

-- Journal des accès (17.7) : qui s'est présenté, quand, d'où, avec quelle issue.
-- L'adresse et le détail sont chiffrés comme le reste des champs sensibles.
CREATE TABLE IF NOT EXISTS acces (
    id        INTEGER PRIMARY KEY AUTOINCREMENT,
    ts        INTEGER NOT NULL,
    evenement TEXT NOT NULL,
    peer_id   TEXT NOT NULL DEFAULT '',
    adresse   BLOB,
    gravite   TEXT NOT NULL DEFAULT 'info'
);
CREATE INDEX IF NOT EXISTS idx_acces_ts ON acces(ts);
"""

# Colonnes ajoutées après coup : une base créée par une version antérieure les
# reçoit à l'ouverture, sans perte.
MIGRATIONS = (
    ("peers", "etat", "TEXT NOT NULL DEFAULT ''"),        # '', 'archive', 'corbeille'
    ("peers", "etat_depuis", "INTEGER NOT NULL DEFAULT 0"),
    ("peers", "ephemere_s", "INTEGER NOT NULL DEFAULT 0"),     # messages éphémères (17.5)
    ("peers", "categorie", "TEXT NOT NULL DEFAULT ''"),        # Famille, Travail… (17.5)
    ("peers", "nom_annonce", "TEXT NOT NULL DEFAULT ''"),      # nom du salut Bluetooth (17.9)
    ("peers", "adresse_internet", "TEXT NOT NULL DEFAULT ''"), # repli hors du réseau local (17.18)
    ("messages", "lu_par_pair", "INTEGER NOT NULL DEFAULT 0"), # accusé de lecture reçu
    ("messages", "expire_a", "INTEGER NOT NULL DEFAULT 0"),    # 0 : jamais
    ("messages", "nature", "TEXT NOT NULL DEFAULT ''"),        # vocal, video, repondeur
    # Messages vocaux et vidéo (17.11) : leur nature survit au redémarrage
    # (ils redevenaient de simples fichiers), et leur écoute est datée.
    ("transfers", "nature", "TEXT NOT NULL DEFAULT ''"),
    ("transfers", "duree_s", "REAL NOT NULL DEFAULT 0"),
    ("transfers", "lu_a", "INTEGER NOT NULL DEFAULT 0"),     # écouté / vu (0 : pas encore)
    # File hors ligne (17.11) : le contenu du message, pour le réémettre sous
    # une enveloppe neuve (voir OfflineQueue.take_pending_messages).
    ("offline_queue", "interne", "BLOB"),
    # Fichiers et vocaux de groupe (17.12) : ils restent DANS le groupe après
    # un redémarrage (ils retombaient dans la conversation personnelle).
    ("transfers", "groupe_id", "TEXT NOT NULL DEFAULT ''"),
)

PREFIXE_CLE_PAIR = b"\x01"          # contenu chiffré par la clé du correspondant


class DatabaseError(Exception):
    """Erreur d'ouverture, de lecture ou de déchiffrement de la base."""


class EncryptedDB:
    """Connexion SQLite assortie d'un chiffrement applicatif des champs sensibles."""

    def __init__(self, path: Path, cipher: Fernet, cle_empreinte: bytes | None = None) -> None:
        self.path = Path(path)
        self._cipher = cipher
        self._cles_pairs: dict[str, Fernet] = {}
        import hashlib
        import os
        # Clé des empreintes d'effacement : dérivée de la clé de la base, donc
        # de la phrase secrète ; à défaut (tests), aléatoire.
        self._cle_empreinte = cle_empreinte or hashlib.sha256(os.urandom(32)).digest()
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self._conn = sqlite3.connect(str(self.path), check_same_thread=False)
        self._conn.row_factory = sqlite3.Row
        self._conn.execute("PRAGMA journal_mode=WAL")
        self._conn.execute("PRAGMA foreign_keys=ON")
        # Toute ligne supprimée est recouverte de zéros dans le fichier, au
        # lieu de rester lisible dans une page libre jusqu'à réécriture.
        self._conn.execute("PRAGMA secure_delete=ON")
        self._conn.executescript(SCHEMA)
        self._migrer()
        self._conn.commit()

    def _migrer(self) -> None:
        for table, colonne, definition in MIGRATIONS:
            existantes = {r[1] for r in self._conn.execute(f"PRAGMA table_info({table})")}
            if colonne not in existantes:
                self._conn.execute(f"ALTER TABLE {table} ADD COLUMN {colonne} {definition}")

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
            import hashlib
            import hmac
            cle_empreinte = hmac.new(brute.to_bytes(), b"nkul-effacement-v1", hashlib.sha256).digest()
            try:
                chiffreur = Fernet(bytes(encodee))
            finally:
                effacer(encodee)
        return cls(path, chiffreur, cle_empreinte)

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

    def decrypt_text(self, blob: bytes, peer_id: str | None = None) -> str:
        try:
            return self.dechiffrer_de(peer_id, blob).decode("utf-8", errors="replace")
        except DatabaseError:
            return "⟨contenu illisible⟩"

    # ------------------------------------------------ clés par correspondant

    def _cle_pair(self, peer_id: str, creer: bool) -> Fernet | None:
        cle = self._cles_pairs.get(peer_id)
        if cle is not None:
            return cle
        ligne = self._conn.execute("SELECT cle FROM cles_contenu WHERE peer_id = ?",
                                   (peer_id,)).fetchone()
        if ligne is not None:
            cle = Fernet(self.decrypt(ligne["cle"]))
        elif creer:
            brute = Fernet.generate_key()
            self._conn.execute("INSERT INTO cles_contenu (peer_id, cle) VALUES (?, ?)",
                               (peer_id, self.encrypt(brute)))
            self._conn.commit()
            cle = Fernet(brute)
        else:
            return None
        self._cles_pairs[peer_id] = cle
        return cle

    def chiffrer_pour(self, peer_id: str, data: bytes | str) -> bytes:
        """Chiffre avec la clé propre au correspondant (créée au premier usage)."""
        if isinstance(data, str):
            data = data.encode("utf-8")
        return PREFIXE_CLE_PAIR + self._cle_pair(peer_id, creer=True).encrypt(data)

    def dechiffrer_de(self, peer_id: str | None, blob: bytes) -> bytes:
        """Déchiffre un contenu, qu'il soit scellé par la clé du correspondant ou de la base."""
        if blob[:1] == PREFIXE_CLE_PAIR:
            cle = self._cle_pair(peer_id, creer=False) if peer_id else None
            if cle is None:
                raise DatabaseError("Contenu effacé : la clé du correspondant a été détruite.")
            try:
                return cle.decrypt(blob[1:])
            except InvalidToken as exc:
                raise DatabaseError("Contenu illisible.") from exc
        return self.decrypt(blob)

    def detruire_cle(self, peer_id: str) -> bool:
        """Effacement cryptographique : la clé disparaît, ses contenus deviennent du bruit."""
        self._cles_pairs.pop(peer_id, None)
        return self._conn.execute("DELETE FROM cles_contenu WHERE peer_id = ?",
                                  (peer_id,)).rowcount > 0

    def empreinte(self, peer_id: str) -> bytes:
        import hashlib
        import hmac
        return hmac.new(self._cle_empreinte, peer_id.encode(), hashlib.sha256).digest()

    def compacter(self) -> None:
        """Après un effacement : WAL vidé dans la base puis tronqué, fichier réécrit."""
        self._conn.commit()
        self._conn.execute("PRAGMA wal_checkpoint(TRUNCATE)")
        self._conn.execute("VACUUM")
        self._conn.execute("PRAGMA wal_checkpoint(TRUNCATE)")
        self._conn.commit()

    def instantane(self, destination: Path) -> None:
        """Copie cohérente de la base (API de sauvegarde de SQLite), même en cours d'usage."""
        cible = sqlite3.connect(str(destination))
        try:
            self._conn.commit()
            self._conn.backup(cible)
        finally:
            cible.close()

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
