"""
nkul/core/storage/sauvegarde.py — Sauvegarde et restauration d'un nœud.

Une sauvegarde contient tout ce qu'il faut pour retrouver le nœud tel qu'il
était : identité (déjà chiffrée par la phrase secrète), base (contenus chiffrés),
réglages, et, si on le souhaite, les fichiers reçus.

Le fichier est chiffré DE BOUT EN BOUT, d'un seul flux :

    « NKULSAV1 » · version · sel · paramètres Argon2id · en-tête du flux
    puis des blocs XChaCha20-Poly1305 (secretstream de libsodium), le dernier
    marqué FINAL — une sauvegarde tronquée est détectée, pas restaurée à moitié.

La clé dérive de la phrase de la sauvegarde par Argon2id : sans elle, le fichier
ne révèle rien, pas même la liste des correspondants ni la taille de la base.
L'archive (tar) est produite et lue au fil de l'eau : aucune copie en clair des
fichiers reçus ne touche le disque.

Restaurer remplace le dossier de données ; l'ancien est mis de côté, jamais
écrasé. Les correspondants effacés définitivement APRÈS la date de la sauvegarde
le restent : leurs empreintes sont transmises au nœud restauré, qui les efface
à nouveau au démarrage.
"""

from __future__ import annotations

import io
import json
import os
import shutil
import struct
import tarfile
import time
from pathlib import Path

import nacl.bindings as sodium
import nacl.pwhash
import nacl.utils

MAGIQUE = b"NKULSAV1"
VERSION = 1
BLOC = 1 << 20
OPS = nacl.pwhash.argon2id.OPSLIMIT_INTERACTIVE
MEM = nacl.pwhash.argon2id.MEMLIMIT_INTERACTIVE
EXTENSION = ".nkulsave"

# Ce qui fait un nœud, dans son dossier de données.
FICHIERS_NOEUD = ("identity.key", "keystore.salt", "config.json", "access.json",
                  "sauvegarde.sel")


class SauvegardeError(Exception):
    """Phrase incorrecte, fichier altéré, tronqué ou d'un autre format."""


def deriver_cle(phrase: str, sel: bytes, ops: int = OPS, mem: int = MEM) -> bytes:
    return nacl.pwhash.argon2id.kdf(32, phrase.encode("utf-8"), sel, opslimit=ops, memlimit=mem)


# ----------------------------------------------------------- flux chiffré

class _Ecrivain(io.RawIOBase):
    """Fichier en écriture qui chiffre au fil de l'eau, par blocs d'un mébioctet."""

    def __init__(self, sortie, cle: bytes, sel: bytes, ops: int, mem: int) -> None:
        self.sortie = sortie
        self.etat = sodium.crypto_secretstream_xchacha20poly1305_state()
        entete = sodium.crypto_secretstream_xchacha20poly1305_init_push(self.etat, cle)
        sortie.write(MAGIQUE + bytes([VERSION]) + sel + struct.pack(">QQ", ops, mem) + entete)
        self.tampon = bytearray()

    def writable(self) -> bool:
        return True

    def write(self, donnees) -> int:
        self.tampon += donnees
        while len(self.tampon) >= BLOC:
            self._pousser(bytes(self.tampon[:BLOC]), final=False)
            del self.tampon[:BLOC]
        return len(donnees)

    def _pousser(self, clair: bytes, final: bool) -> None:
        etiquette = (sodium.crypto_secretstream_xchacha20poly1305_TAG_FINAL if final
                     else sodium.crypto_secretstream_xchacha20poly1305_TAG_MESSAGE)
        chiffre = sodium.crypto_secretstream_xchacha20poly1305_push(self.etat, clair, None, etiquette)
        self.sortie.write(struct.pack(">I", len(chiffre)) + chiffre)

    def terminer(self) -> None:
        self._pousser(bytes(self.tampon), final=True)
        self.tampon.clear()


class _Lecteur(io.RawIOBase):
    """Fichier en lecture qui déchiffre et authentifie au fil de l'eau."""

    def __init__(self, entree, phrase: str) -> None:
        self.entree = entree
        tete = entree.read(len(MAGIQUE) + 1 + 16 + 16)
        if len(tete) < len(MAGIQUE) + 33 or tete[:len(MAGIQUE)] != MAGIQUE:
            raise SauvegardeError("Ce fichier n'est pas une sauvegarde NKUL.")
        if tete[len(MAGIQUE)] != VERSION:
            raise SauvegardeError("Sauvegarde d'un format plus récent que cette version de NKUL.")
        sel = tete[len(MAGIQUE) + 1:len(MAGIQUE) + 17]
        ops, mem = struct.unpack(">QQ", tete[len(MAGIQUE) + 17:])
        if ops > 64 or mem > (1 << 31):
            raise SauvegardeError("Paramètres de dérivation déraisonnables : fichier forgé ?")
        entete = entree.read(sodium.crypto_secretstream_xchacha20poly1305_HEADERBYTES)
        cle = deriver_cle(phrase, sel, ops, mem)
        self.etat = sodium.crypto_secretstream_xchacha20poly1305_state()
        sodium.crypto_secretstream_xchacha20poly1305_init_pull(self.etat, entete, cle)
        self.tampon = bytearray()
        self.fini = False
        self.premier = True

    def readable(self) -> bool:
        return True

    def _tirer(self) -> None:
        taille_brute = self.entree.read(4)
        if len(taille_brute) < 4:
            raise SauvegardeError("Sauvegarde tronquée : elle s'arrête avant sa fin.")
        taille = struct.unpack(">I", taille_brute)[0]
        if taille > BLOC + 64:
            raise SauvegardeError("Bloc de taille impossible : fichier altéré.")
        chiffre = self.entree.read(taille)
        try:
            clair, etiquette = sodium.crypto_secretstream_xchacha20poly1305_pull(self.etat, chiffre, None)
        except Exception as exc:
            if self.premier:
                raise SauvegardeError("Phrase incorrecte, ou sauvegarde altérée.") from exc
            raise SauvegardeError("Sauvegarde altérée : un bloc ne s'authentifie pas.") from exc
        self.premier = False
        self.tampon += clair
        if etiquette == sodium.crypto_secretstream_xchacha20poly1305_TAG_FINAL:
            self.fini = True

    def readinto(self, cible) -> int:
        while not self.tampon and not self.fini:
            self._tirer()
        n = min(len(cible), len(self.tampon))
        cible[:n] = self.tampon[:n]
        del self.tampon[:n]
        return n


# ---------------------------------------------------------------- création

def creer(kernel, destination: Path, phrase: str | None = None,
          inclure_fichiers: bool = True, cle: tuple[bytes, bytes] | None = None) -> dict:
    """
    Écrit une sauvegarde chiffrée du nœud.

    `phrase` : phrase de la sauvegarde ; ou `cle` = (sel, clé) déjà dérivée
    (sauvegardes automatiques, chiffrées par la phrase secrète du nœud).
    """
    from ..kernel.donnees import effacer_fichier

    destination = Path(destination)
    destination.parent.mkdir(parents=True, exist_ok=True)
    if cle is None:
        if not phrase:
            raise SauvegardeError("Une phrase est nécessaire pour chiffrer la sauvegarde.")
        sel = nacl.utils.random(16)
        cle = (sel, deriver_cle(phrase, sel))
    sel, cle_brute = cle

    dossier = Path(kernel.data_dir)
    instantane = dossier / f".instantane-{os.urandom(4).hex()}.db"
    kernel.db.instantane(instantane)
    temporaire = destination.with_name(destination.name + ".partiel")
    bilan = {"fichiers": 0, "octets_fichiers": 0}
    try:
        with open(temporaire, "wb") as sortie:
            ecrivain = _Ecrivain(sortie, cle_brute, sel, OPS, MEM)
            with tarfile.open(fileobj=ecrivain, mode="w|") as archive:
                import nkul
                manifeste = json.dumps({
                    "format": VERSION, "nkul": nkul.__version__, "date": int(time.time()),
                    "noeud": kernel.identity.peer_id,
                    "alias": kernel.config.get("node.alias"),
                    "fichiers_inclus": inclure_fichiers,
                }, ensure_ascii=False).encode("utf-8")
                info = tarfile.TarInfo("manifeste.json")
                info.size, info.mtime = len(manifeste), int(time.time())
                archive.addfile(info, io.BytesIO(manifeste))
                nom_base = kernel.config.get("node.database", "nkul.db")
                archive.add(str(instantane), arcname=f"donnees/{nom_base}")
                for nom in FICHIERS_NOEUD:
                    if (dossier / nom).is_file():
                        archive.add(str(dossier / nom), arcname=f"donnees/{nom}")
                if inclure_fichiers and (dossier / "files").is_dir():
                    for chemin in sorted((dossier / "files").rglob("*")):
                        if chemin.is_file() and not chemin.name.endswith(".partiel"):
                            archive.add(str(chemin), arcname=f"donnees/{chemin.relative_to(dossier).as_posix()}")
                            bilan["fichiers"] += 1
                            bilan["octets_fichiers"] += chemin.stat().st_size
            ecrivain.terminer()
            sortie.flush()
            os.fsync(sortie.fileno())
        os.replace(temporaire, destination)
    finally:
        effacer_fichier(instantane)
        if temporaire.exists():
            temporaire.unlink()
    bilan.update({"chemin": str(destination), "octets": destination.stat().st_size})
    return bilan


# ------------------------------------------------------------- restauration

def lire_manifeste(source: Path, phrase: str) -> dict:
    """Ouvre la sauvegarde et en lit la description — vérifie aussi la phrase."""
    with open(source, "rb") as entree:
        lecteur = io.BufferedReader(_Lecteur(entree, phrase))
        with tarfile.open(fileobj=lecteur, mode="r|") as archive:
            for membre in archive:
                if membre.name == "manifeste.json":
                    return json.loads(archive.extractfile(membre).read())
                break
    raise SauvegardeError("Sauvegarde sans description : fichier incomplet.")


def _extraire(source: Path, phrase: str, cible: Path) -> dict:
    manifeste = None
    with open(source, "rb") as entree:
        lecteur = io.BufferedReader(_Lecteur(entree, phrase))
        with tarfile.open(fileobj=lecteur, mode="r|") as archive:
            for membre in archive:
                nom = membre.name
                # Chemin sûr seulement : pas d'absolu, pas de remontée, pas de lien.
                if (not membre.isfile() or nom.startswith("/") or ".." in Path(nom).parts):
                    raise SauvegardeError(f"Entrée suspecte dans la sauvegarde : {nom}")
                contenu = archive.extractfile(membre)
                if nom == "manifeste.json":
                    manifeste = json.loads(contenu.read())
                    continue
                if not nom.startswith("donnees/"):
                    continue
                destination = cible / nom[len("donnees/"):]
                destination.parent.mkdir(parents=True, exist_ok=True)
                with open(destination, "wb") as sortie:
                    shutil.copyfileobj(contenu, sortie)
            # Lire jusqu'au bout : c'est là que le bloc FINAL est authentifié.
            while lecteur.read(BLOC):
                pass
    if manifeste is None:
        raise SauvegardeError("Sauvegarde sans description : fichier incomplet.")
    return manifeste


def restaurer(source: Path, phrase: str, data_dir: Path,
              empreintes_effacees: list[bytes] | None = None) -> dict:
    """
    Remplace le dossier de données par le contenu de la sauvegarde.

    Le nœud doit être ARRÊTÉ. L'ancien dossier est conservé à côté, renommé.
    """
    source, data_dir = Path(source), Path(data_dir)
    cible = data_dir.parent / f".{data_dir.name}.restauration-{os.urandom(3).hex()}"
    cible.mkdir(parents=True)
    try:
        manifeste = _extraire(source, phrase, cible)
        if not (cible / "identity.key").is_file() or not any(cible.glob("*.db")):
            raise SauvegardeError("Sauvegarde incomplète : identité ou base absente.")
    except Exception:
        shutil.rmtree(cible, ignore_errors=True)
        raise
    if empreintes_effacees:
        (cible / "effacements-a-appliquer.json").write_text(
            json.dumps([e.hex() for e in empreintes_effacees]))
    ancien = None
    if data_dir.exists():
        ancien = data_dir.parent / f"{data_dir.name}.avant-restauration-{time.strftime('%Y%m%d-%H%M%S')}"
        os.replace(data_dir, ancien)
    os.replace(cible, data_dir)
    return {"manifeste": manifeste, "ancien_dossier": str(ancien) if ancien else None,
            "effacements_reappliques": len(empreintes_effacees or [])}


# ------------------------------------------------ restauration en deux temps (17.11)
#
# Sous Windows, on ne peut pas renommer un dossier dont un fichier est ouvert ;
# or NKUL en tient plusieurs ouverts (base, journaux). L'ancienne restauration
# arrêtait le nœud PUIS tentait l'échange : en cas d'échec, la fenêtre restait
# ouverte sur une base fermée (« Cannot operate on a closed database »).
# Désormais : la sauvegarde est vérifiée et extraite pendant que le nœud tourne
# — un échec ne touche à rien —, et l'échange des dossiers a lieu au lancement
# suivant, avant l'ouverture de quoi que ce soit.

def _dossier_attente(data_dir: Path) -> Path:
    data_dir = Path(data_dir)
    return data_dir.parent / f".{data_dir.name}.restauration-en-attente"


def preparer_restauration(source: Path, phrase: str, data_dir: Path,
                          empreintes_effacees: list[bytes] | None = None) -> dict:
    """Vérifie et extrait la sauvegarde à côté du dossier de données. Ne touche pas au nœud."""
    source, data_dir = Path(source), Path(data_dir)
    attente = _dossier_attente(data_dir)
    if attente.exists():
        shutil.rmtree(attente, ignore_errors=True)
    cible = data_dir.parent / f".{data_dir.name}.restauration-{os.urandom(3).hex()}"
    cible.mkdir(parents=True)
    try:
        manifeste = _extraire(source, phrase, cible)
        if not (cible / "identity.key").is_file() or not any(cible.glob("*.db")):
            raise SauvegardeError("Sauvegarde incomplète : identité ou base absente.")
        if empreintes_effacees:
            (cible / "effacements-a-appliquer.json").write_text(
                json.dumps([e.hex() for e in empreintes_effacees]))
        (cible / "restauration.pret").write_text(json.dumps(
            {"source": str(source), "quand": time.strftime("%Y-%m-%d %H:%M:%S")}))
        os.replace(cible, attente)
    except Exception:
        shutil.rmtree(cible, ignore_errors=True)
        raise
    return {"manifeste": manifeste, "attente": str(attente)}


def restauration_en_attente(data_dir: Path) -> bool:
    return (_dossier_attente(data_dir) / "restauration.pret").is_file()


def appliquer_restauration_en_attente(data_dir: Path) -> dict | None:
    """
    Au lancement, AVANT d'ouvrir base et journaux : le dossier préparé remplace
    le dossier de données ; l'ancien est gardé à côté. None s'il n'y a rien à faire.
    """
    data_dir = Path(data_dir)
    attente = _dossier_attente(data_dir)
    if not (attente / "restauration.pret").is_file():
        return None
    ancien = None
    try:
        if data_dir.exists():
            ancien = data_dir.parent / f"{data_dir.name}.avant-restauration-{time.strftime('%Y%m%d-%H%M%S')}"
            os.replace(data_dir, ancien)
        os.replace(attente, data_dir)
    except OSError as exc:
        if ancien is not None and not data_dir.exists() and ancien.exists():
            os.replace(ancien, data_dir)               # on remet tout en place
        return {"erreur": f"Restauration non appliquée : {exc}. Fermez toute autre "
                          "fenêtre de NKUL utilisant ce dossier, puis relancez."}
    (data_dir / "restauration.pret").unlink(missing_ok=True)
    bilan = {"ancien_dossier": str(ancien) if ancien else None}
    (data_dir / "restauration-appliquee.json").write_text(json.dumps(bilan))
    return bilan


# ------------------------------------------------------ sauvegardes automatiques

def sel_du_noeud(data_dir: Path) -> bytes:
    """Sel des sauvegardes automatiques, propre au nœud, créé une fois."""
    chemin = Path(data_dir) / "sauvegarde.sel"
    if chemin.is_file() and len(chemin.read_bytes()) == 16:
        return chemin.read_bytes()
    sel = nacl.utils.random(16)
    chemin.write_bytes(sel)
    return sel


def sauvegardes_existantes(dossier: Path) -> list[Path]:
    dossier = Path(dossier)
    if not dossier.is_dir():
        return []
    return sorted(dossier.glob(f"nkul-auto-*{EXTENSION}"))


def sauvegarde_automatique(kernel, dossier: Path, garder: int = 3) -> dict | None:
    """Une sauvegarde datée, chiffrée par la phrase secrète du nœud ; garde les N dernières."""
    cle = getattr(kernel, "_cle_sauvegarde", None)
    if cle is None:
        return None
    dossier = Path(dossier)
    chemin = dossier / f"nkul-auto-{time.strftime('%Y%m%d-%H%M%S')}{EXTENSION}"
    bilan = creer(kernel, chemin, cle=cle,
                  inclure_fichiers=bool(kernel.config.get("donnees.sauvegarde_fichiers", True)))
    from ..kernel.donnees import effacer_fichier
    for ancienne in sauvegardes_existantes(dossier)[:-garder]:
        effacer_fichier(ancienne)
    return bilan
