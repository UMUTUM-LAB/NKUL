"""
nkul/core/storage/integrite_config.py — Le fichier de configuration modifié hors de NKUL (17.11).

Rapport 17.10 : « si une personne a accès au fichier de configuration et
modifie certaines adresses qui déroutent les communications vers un ou
plusieurs serveurs précis, le système peut-il s'en rendre compte ? »

config.json est un fichier texte en clair : il doit le rester (on le lit avant
de connaître la phrase secrète, et l'utilisateur doit pouvoir le corriger).
Mais à chaque enregistrement fait PAR NKUL, une copie témoin est rangée dans la
base chiffrée. Le chiffrement de la base (Fernet : AES + HMAC, clé tirée de la
phrase secrète) rend cette copie infalsifiable : sans la phrase, impossible de
la mettre d'accord avec un fichier trafiqué.

Au démarrage, et toutes les 30 s ensuite, le fichier est comparé à sa copie
témoin. Toute différence est rapportée, clé par clé. Les clés SENSIBLES —
celles qui décident à qui l'on parle : relais, nœuds d'amorçage, serveurs
STUN, Tor, IPFS, sécurité — sont de plus NEUTRALISÉES : le nœud garde leur
dernière valeur connue tant que l'utilisateur n'a pas dit « c'est moi ».
"""

from __future__ import annotations

import json
import time
from typing import Any

# Ce qui décide à qui l'on parle, et avec quelles protections.
PREFIXES_SENSIBLES = (
    "relais.serveurs", "relais.adresse_cachee", "relais.proches", "relais.hote_public",
    "relais.servir",
    "network.bootstrap_nodes", "network.stun_servers", "network.transport_host",
    "network.enable_dht", "network.lan_visibility",
    "tor.", "ipfs.api", "ipfs.enabled",
    "security.", "anonymity.", "securite.", "proximite.relayer",
    "node.identity_file", "node.database", "node.salt_file",
)

TABLE = """
CREATE TABLE IF NOT EXISTS reglages_temoin (
    cle      TEXT PRIMARY KEY,
    valeur   BLOB NOT NULL,
    depuis   INTEGER NOT NULL
);
"""


def est_sensible(cle: str) -> bool:
    for prefixe in PREFIXES_SENSIBLES:
        if prefixe.endswith("."):
            if cle.startswith(prefixe):
                return True
        elif cle == prefixe or cle.startswith(prefixe + "."):
            return True
    return False


def _aplatir(donnees: Any, prefixe: str = "") -> dict[str, Any]:
    """{"a": {"b": 1}} → {"a.b": 1} ; les listes restent des valeurs."""
    if not isinstance(donnees, dict):
        return {prefixe: donnees}
    plat: dict[str, Any] = {}
    for cle, valeur in donnees.items():
        chemin = f"{prefixe}.{cle}" if prefixe else str(cle)
        if isinstance(valeur, dict) and valeur:
            plat.update(_aplatir(valeur, chemin))
        else:
            plat[chemin] = valeur
    return plat


def _preparer(db) -> None:
    db.execute(TABLE)


def enregistrer(db, config) -> None:
    """Copie témoin de la configuration telle que NKUL vient de l'écrire."""
    if db is None:
        return
    _preparer(db)
    brut = json.dumps(config.as_dict(), sort_keys=True, ensure_ascii=False)
    db.execute("INSERT OR REPLACE INTO reglages_temoin (cle, valeur, depuis) VALUES (?,?,?)",
               ("config", db.encrypt(brut), int(time.time())))


def temoin(db) -> dict | None:
    if db is None:
        return None
    _preparer(db)
    ligne = db.query_one("SELECT valeur FROM reglages_temoin WHERE cle = ?", ("config",))
    if ligne is None:
        return None
    try:
        return json.loads(db.decrypt(ligne["valeur"]).decode("utf-8"))
    except Exception:
        return None          # copie illisible : traitée comme absente (et refaite)


def comparer(db, config, fichier: bool = False) -> dict | None:
    """
    Différences entre la configuration en vigueur et sa copie témoin.

    Retourne None s'il n'y a pas de copie (premier lancement en 17.11) ou
    aucune différence ; sinon {"changements": [{cle, avant, apres, sensible}],
    "sensibles": n}.
    """
    reference = temoin(db)
    if reference is None:
        return None
    if fichier:
        # Le fichier sur le disque, et non la configuration en mémoire (qui
        # peut contenir des valeurs neutralisées) : veille pendant le fonctionnement.
        from ..kernel.events import ConfigManager
        try:
            actuelle = ConfigManager.load(config.path).as_dict()
        except (OSError, ValueError):
            actuelle = {"_illisible": True}
    else:
        actuelle = config.as_dict()
    avant, apres = _aplatir(reference), _aplatir(actuelle)
    changements = []
    for cle in sorted(set(avant) | set(apres)):
        if avant.get(cle, "∅") != apres.get(cle, "∅"):
            changements.append({"cle": cle, "avant": avant.get(cle), "apres": apres.get(cle),
                                "sensible": est_sensible(cle)})
    if not changements:
        return None
    return {"changements": changements,
            "sensibles": sum(1 for c in changements if c["sensible"])}


def neutraliser(config, ecart: dict) -> list[str]:
    """Remet EN MÉMOIRE la dernière valeur connue des clés sensibles modifiées."""
    remises = []
    for changement in ecart["changements"]:
        if changement["sensible"]:
            config.set(changement["cle"], changement["avant"])
            remises.append(changement["cle"])
    return remises


def restaurer(db, config) -> bool:
    """Réécrit config.json d'après la copie témoin (« ce n'est pas moi »)."""
    reference = temoin(db)
    if reference is None:
        return False
    for cle, valeur in _aplatir(reference).items():
        config.set(cle, valeur)
    config.save()
    return True


def accepter(db, config) -> None:
    """« C'est moi » : relit le fichier tel quel et en fait la nouvelle référence."""
    if config.path is not None and config.path.exists():
        try:
            fichier = json.loads(config.path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError):
            fichier = None
        if isinstance(fichier, dict):
            for cle, valeur in _aplatir(fichier).items():
                config.set(cle, valeur)
    enregistrer(db, config)
