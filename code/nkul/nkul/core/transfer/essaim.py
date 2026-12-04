"""
nkul/core/transfer/essaim.py — Partage de fichiers par lien, à la manière de BitTorrent.

Un lien désigne un fichier par son CONTENU, non par la personne qui l'a
envoyé. Tout nœud qui possède le fichier — son auteur, ou quiconque l'a déjà
téléchargé et a accepté d'en rester source — peut en fournir des fragments.
Le téléchargement puise en parallèle chez toutes les sources trouvées.

Le lien
-------
    nkul:partage?h=<empreinte>&k=<clé>&n=<nom>&t=<taille>&s=<source>;<source>

  • h — empreinte SHA-256 de la DESCRIPTION chiffrée du fichier ;
  • k — clé de 32 octets, d'où dérivent la clé de la description, celle des
        fragments et celle des annonces de sources ;
  • n, t — nom et taille, pour l'affichage avant tout échange (facultatifs) ;
  • s — sources de départ : identifiant et adresse (facultatives, mais c'est
        ce qui permet de démarrer sans annuaire, sur un réseau local).

Qui a le lien peut télécharger ET lire. Qui n'a que l'empreinte — un
observateur de l'annuaire, une source — ne voit que du chiffré : la
description (nom, taille, empreintes des fragments) est elle-même chiffrée.

Intégrité
---------
Les fragments sont chiffrés de façon déterministe (nonce = rang) : toutes les
sources servent exactement les mêmes octets, et la description contient
l'empreinte de chacun. Un fragment est donc vérifié à l'arrivée, quelle que
soit sa provenance ; une source qui en envoie trois faux est écartée. Le
fichier reconstitué est enfin contrôlé dans son ensemble.

Découverte des sources
----------------------
  • les sources inscrites dans le lien ;
  • l'annuaire distribué : chaque source publie, sous une clé dérivée de
    l'empreinte, une annonce chiffrée avec la clé du lien et signée de son
    identité — illisible sans le lien, infalsifiable sans l'identité ;
  • l'échange entre sources : chaque source indique les autres qu'elle connaît.

Devenir source signale au réseau que l'on détient ce contenu (sans en révéler
la teneur). C'est donc un choix, jamais un automatisme — sauf pour l'auteur du
partage, qui en est la première source tant que son nœud tourne.
"""

from __future__ import annotations

import asyncio
import base64
import hashlib
import os
import re
import time
from dataclasses import dataclass, field
from pathlib import Path
from urllib.parse import parse_qs, quote, unquote

import cbor2
import nacl.hash
import nacl.secret
import nacl.utils
from nacl.encoding import RawEncoder
from nacl.exceptions import CryptoError

from .manifest import (
    CHUNK_SIZE, MAX_FILE_SIZE, TransferError, decrypt_chunk, encrypt_chunk,
    read_chunk, safe_name,
)

PREFIXE = "nkul:partage?"
MAX_FRAGMENTS_PAR_DEMANDE = 16
FENETRE_PAR_SOURCE = 32             # fragments en vol par source
# Une demande porte la preuve de travail complète (~30 ms) : on ne l'émet que
# pour un lot substantiel, jamais fragment par fragment.
LOT_MINIMAL = 8
DELAI_FRAGMENT_S = 10.0             # au-delà, le fragment est redemandé ailleurs
ECHECS_AVANT_EXCLUSION = 3
EMPLACEMENTS_ANNUAIRE = 12
AGE_MAX_ANNONCE_S = 3 * 3600
MAX_SOURCES_LIEN = 8
TAILLE_MAX_DESCRIPTION = 1024 * 1024

EN_RECHERCHE = "recherche des sources"
EN_COURS = "en cours"
TERMINE = "terminé"
ECHOUE = "échoué"
ARRETE = "arrêté"


class PartageError(Exception):
    """Lien illisible, description invalide ou fichier impartageable."""


# ================================================================== clés

def _derivee(cle: bytes, usage: bytes) -> bytes:
    """Sous-clé indépendante pour chaque usage : description, fragments, annonces."""
    return nacl.hash.blake2b(cle, digest_size=32, person=usage[:16].ljust(16, b"\0"),
                             encoder=RawEncoder)


def cle_description(cle: bytes) -> bytes:
    return _derivee(cle, b"nkul-description")


def cle_fragments(cle: bytes) -> bytes:
    return _derivee(cle, b"nkul-fragments")


def cle_annonces(cle: bytes) -> bytes:
    return _derivee(cle, b"nkul-annonces")


# ================================================================== lien

_HEX64 = re.compile(r"[0-9a-f]{64}")
_POINT = re.compile(r"^[A-Za-z0-9.\-\[\]:]{3,80}:\d{1,5}$")


def _b64(octets: bytes) -> str:
    return base64.urlsafe_b64encode(octets).decode("ascii").rstrip("=")


def _deb64(texte: str) -> bytes:
    return base64.urlsafe_b64decode(texte + "=" * (-len(texte) % 4))


@dataclass
class Lien:
    empreinte: str
    cle: bytes
    nom: str | None = None
    taille: int | None = None
    sources: list[tuple[str, str | None]] = field(default_factory=list)

    def texte(self) -> str:
        champs = [f"h={self.empreinte}", f"k={_b64(self.cle)}"]
        if self.nom:
            champs.append(f"n={quote(self.nom, safe='')}")
        if self.taille:
            champs.append(f"t={self.taille}")
        if self.sources:
            champs.append("s=" + ";".join(
                pid + (f"@{ep}" if ep else "") for pid, ep in self.sources[:MAX_SOURCES_LIEN]))
        return PREFIXE + "&".join(champs)

    @classmethod
    def lire(cls, texte: str) -> "Lien":
        """Lit un lien — venu de n'importe où, donc contrôlé champ par champ."""
        # Les espaces de coupure invisibles qu'insère l'affichage (pour qu'un
        # long lien passe à la ligne) peuvent revenir avec un copier-coller.
        texte = (texte or "").replace("\u200b", "").replace("\u00ad", "").strip()
        debut = texte.find(PREFIXE)
        if debut < 0:
            raise PartageError("Ce n'est pas un lien de partage NKUL.")
        brut = re.split(r"\s", texte[debut + len(PREFIXE):], maxsplit=1)[0]
        if len(brut) > 4096:
            raise PartageError("Lien trop long.")
        champs = parse_qs(brut, keep_blank_values=False, max_num_fields=8)

        def un(nom):
            valeur = champs.get(nom)
            return valeur[0] if valeur else None

        empreinte = (un("h") or "").lower()
        if not _HEX64.fullmatch(empreinte):
            raise PartageError("Empreinte du partage absente ou incorrecte.")
        try:
            cle = _deb64(un("k") or "")
        except Exception as exc:
            raise PartageError("Clé du partage illisible.") from exc
        if len(cle) != 32:
            raise PartageError("Clé du partage de longueur incorrecte.")

        nom = un("n")
        nom = safe_name(unquote(nom))[:200] if nom else None
        taille = un("t")
        taille = int(taille) if taille and taille.isdigit() and int(taille) <= MAX_FILE_SIZE else None

        sources: list[tuple[str, str | None]] = []
        for element in (un("s") or "").split(";")[:MAX_SOURCES_LIEN]:
            pid, _, ep = element.partition("@")
            pid = pid.lower()
            if not _HEX64.fullmatch(pid):
                continue
            sources.append((pid, ep if ep and _POINT.match(ep) else None))
        return cls(empreinte, cle, nom, taille, sources)


# ============================================================ description

@dataclass
class Description:
    nom: str
    taille: int
    mime: str
    taille_fragment: int
    empreintes: list[bytes]         # SHA-256 de chaque fragment CHIFFRÉ
    sha: bytes                      # SHA-256 du fichier en clair
    cree: int = field(default_factory=lambda: int(time.time()))

    @property
    def nombre(self) -> int:
        return len(self.empreintes)

    def octets(self) -> bytes:
        return cbor2.dumps({"n": self.nom, "t": self.taille, "m": self.mime,
                            "cs": self.taille_fragment, "e": self.empreintes,
                            "sha": self.sha, "c": self.cree}, canonical=True)

    @classmethod
    def depuis(cls, brut: bytes) -> "Description":
        try:
            corps = cbor2.loads(brut)
        except Exception as exc:
            raise PartageError("Description illisible.") from exc
        if not isinstance(corps, dict):
            raise PartageError("Description malformée.")
        taille, cs, empreintes = corps.get("t"), corps.get("cs"), corps.get("e")
        if not (isinstance(taille, int) and 0 < taille <= MAX_FILE_SIZE):
            raise PartageError("Taille hors limites.")
        if not (isinstance(cs, int) and 1024 <= cs <= 1_048_576):
            raise PartageError("Taille de fragment hors limites.")
        if not (isinstance(empreintes, list) and len(empreintes) == -(-taille // cs)
                and all(isinstance(e, bytes) and len(e) == 32 for e in empreintes)):
            raise PartageError("Empreintes des fragments incohérentes.")
        sha = corps.get("sha")
        if not (isinstance(sha, bytes) and len(sha) == 32):
            raise PartageError("Empreinte du fichier incorrecte.")
        return cls(nom=safe_name(str(corps.get("n") or "fichier"))[:200], taille=taille,
                   mime=str(corps.get("m") or "application/octet-stream")[:100],
                   taille_fragment=cs, empreintes=list(empreintes), sha=sha,
                   cree=int(corps.get("c") or 0))


def sceller_description(description: Description, cle: bytes) -> bytes:
    return bytes(nacl.secret.SecretBox(cle_description(cle)).encrypt(description.octets()))


def ouvrir_description(bloc: bytes, cle: bytes, empreinte: str) -> Description:
    """Ouvre une description reçue d'une source, après en avoir vérifié l'empreinte."""
    if len(bloc) > TAILLE_MAX_DESCRIPTION:
        raise PartageError("Description trop volumineuse.")
    if hashlib.sha256(bloc).hexdigest() != empreinte:
        raise PartageError("La description ne correspond pas au lien.")
    try:
        return Description.depuis(nacl.secret.SecretBox(cle_description(cle)).decrypt(bloc))
    except CryptoError as exc:
        raise PartageError("Description indéchiffrable avec la clé du lien.") from exc


def preparer(chemin: Path) -> tuple[Lien, bytes, Description]:
    """
    Prépare le partage d'un fichier : clé, empreintes, description scellée.

    Le fichier est lu une fois, fragment par fragment, sans être chargé en
    mémoire d'un bloc.
    """
    from .media import detect_mime

    chemin = Path(chemin)
    if not chemin.is_file():
        raise PartageError(f"Fichier introuvable : {chemin}")
    taille = chemin.stat().st_size
    if not 0 < taille <= MAX_FILE_SIZE:
        raise PartageError("Fichier vide ou trop volumineux pour être partagé.")
    cle = nacl.utils.random(32)
    frag = cle_fragments(cle)
    empreintes, total = [], hashlib.sha256()
    nombre = -(-taille // CHUNK_SIZE)
    for rang in range(nombre):
        clair = read_chunk(chemin, rang, CHUNK_SIZE)
        total.update(clair)
        empreintes.append(hashlib.sha256(encrypt_chunk(clair, frag, rang)).digest())
    description = Description(nom=safe_name(chemin.name), taille=taille,
                              mime=detect_mime(chemin), taille_fragment=CHUNK_SIZE,
                              empreintes=empreintes, sha=total.digest())
    bloc = sceller_description(description, cle)
    lien = Lien(hashlib.sha256(bloc).hexdigest(), cle, description.nom, taille)
    return lien, bloc, description


# ============================================================ annonces

def cle_emplacement(empreinte: str, emplacement: int) -> str:
    return hashlib.sha256(f"nkul-essaim:{empreinte}:{emplacement}".encode()).hexdigest()


def emplacement_de(peer_id: str, empreinte: str) -> int:
    return int(hashlib.sha256((peer_id + empreinte).encode()).hexdigest()[:8], 16) \
        % EMPLACEMENTS_ANNUAIRE


def sceller_annonce(identite, empreinte: str, cle: bytes, adresses: list[str]) -> str:
    corps = cbor2.dumps({"h": empreinte, "p": identite.peer_id,
                         "a": adresses[:4], "ts": int(time.time())}, canonical=True)
    enveloppe = cbor2.dumps({"b": corps, "s": identite.sign(corps)}, canonical=True)
    return bytes(nacl.secret.SecretBox(cle_annonces(cle)).encrypt(enveloppe)).hex()


def ouvrir_annonce(valeur: str, empreinte: str, cle: bytes) -> tuple[str, list[str]] | None:
    """Annonce de source lue dans l'annuaire : déchiffrée, signature et fraîcheur vérifiées."""
    from ..crypto.identity import verify_signature

    try:
        enveloppe = cbor2.loads(nacl.secret.SecretBox(cle_annonces(cle)).decrypt(
            bytes.fromhex(valeur)))
        corps = cbor2.loads(enveloppe["b"])
        pid = corps["p"]
        if corps["h"] != empreinte or not _HEX64.fullmatch(pid):
            return None
        if not verify_signature(pid, enveloppe["b"], enveloppe["s"]):
            return None
        if abs(time.time() - int(corps["ts"])) > AGE_MAX_ANNONCE_S:
            return None
        adresses = [a for a in corps.get("a", []) if isinstance(a, str) and _POINT.match(a)]
        return pid, adresses[:4]
    except Exception:
        return None


# ================================================================== état

def _bits(ensemble: set[int], nombre: int) -> bytes:
    tampon = bytearray(-(-nombre // 8))
    for rang in ensemble:
        if 0 <= rang < nombre:
            tampon[rang // 8] |= 0x80 >> (rang % 8)
    return bytes(tampon)


def _depuis_bits(bits: bytes, nombre: int) -> set[int]:
    return {r for r in range(min(nombre, len(bits) * 8))
            if bits[r // 8] & (0x80 >> (r % 8))}


@dataclass
class Source:
    peer_id: str
    adresses: list[str] = field(default_factory=list)
    possede: set[int] | None = None          # None : inconnu (description pas reçue)
    en_vol: dict[int, float] = field(default_factory=dict)
    echecs: int = 0
    recus: int = 0
    absente: bool = False
    demande_info: float = 0.0

    @property
    def exclue(self) -> bool:
        return self.echecs >= ECHECS_AVANT_EXCLUSION or self.absente


@dataclass
class Partage:
    """Un fichier que ce nœud possède (en entier ou en partie) ou télécharge."""

    lien: Lien
    bloc: bytes | None = None
    description: Description | None = None
    chemin: Path | None = None               # fichier en clair (final ou partiel)
    possede: set[int] = field(default_factory=set)
    source: bool = False                     # ce nœud sert-il ce partage ?
    etat: str = EN_RECHERCHE
    sources: dict[str, Source] = field(default_factory=dict)
    debut: float = field(default_factory=time.time)
    fin: float | None = None
    erreur: str | None = None
    connus_pex: dict[str, list[str]] = field(default_factory=dict)

    @property
    def empreinte(self) -> str:
        return self.lien.empreinte

    @property
    def complet(self) -> bool:
        return self.description is not None and len(self.possede) == self.description.nombre

    @property
    def nom(self) -> str:
        return (self.description.nom if self.description else self.lien.nom) or "fichier"

    @property
    def avancement(self) -> float:
        if not self.description:
            return 0.0
        return len(self.possede) / max(1, self.description.nombre)

    def resume(self) -> dict:
        taille = self.description.taille if self.description else (self.lien.taille or 0)
        return {"empreinte": self.empreinte, "nom": self.nom, "taille": taille,
                "etat": self.etat, "avancement": self.avancement, "source": self.source,
                "sources_actives": sum(1 for s in self.sources.values() if not s.exclue
                                       and s.possede),
                "chemin": str(self.chemin) if self.chemin else None,
                "erreur": self.erreur}


# ================================================================ essaim

class Essaim:
    """
    Tous les partages de ce nœud : ceux qu'il sert, ceux qu'il télécharge.

    Il parle au réseau par le noyau (`envoyer`), et le noyau lui confie les
    messages PARTAGE qu'il reçoit (`recevoir`).
    """

    def __init__(self, kernel, dossier: Path) -> None:
        self.k = kernel
        self.dossier = Path(dossier)
        self.dossier.mkdir(parents=True, exist_ok=True)
        self.partages: dict[str, Partage] = {}
        self._taches: dict[str, asyncio.Task] = {}
        self._evenements: dict[str, asyncio.Event] = {}
        self._tables()

    # ----------------------------------------------------------- persistance

    def _tables(self) -> None:
        self.k.db.execute(
            "CREATE TABLE IF NOT EXISTS partages ("
            " empreinte TEXT PRIMARY KEY, donnees BLOB NOT NULL, mis_a_jour REAL)")

    def _persister(self, partage: Partage) -> None:
        """Enregistre un partage — sa clé et son chemin chiffrés avec la base."""
        corps = cbor2.dumps({
            "lien": partage.lien.texte(), "bloc": partage.bloc,
            "chemin": str(partage.chemin) if partage.chemin else None,
            "possede": _bits(partage.possede, partage.description.nombre)
            if partage.description else b"",
            "source": partage.source, "etat": partage.etat,
        }, canonical=True)
        self.k.db.execute(
            "INSERT OR REPLACE INTO partages (empreinte, donnees, mis_a_jour) VALUES (?,?,?)",
            (partage.empreinte, self.k.db.encrypt(corps), time.time()))

    def restaurer(self) -> int:
        """Recharge les partages ; les téléchargements inachevés reprendront."""
        nombre = 0
        for ligne in self.k.db.query("SELECT empreinte, donnees FROM partages"):
            try:
                corps = cbor2.loads(self.k.db.decrypt(ligne["donnees"]))
                lien = Lien.lire(corps["lien"])
                partage = Partage(lien=lien, bloc=corps.get("bloc"),
                                  chemin=Path(corps["chemin"]) if corps.get("chemin") else None,
                                  source=bool(corps.get("source")), etat=corps.get("etat") or EN_COURS)
                if partage.bloc:
                    partage.description = ouvrir_description(partage.bloc, lien.cle, lien.empreinte)
                    partage.possede = _depuis_bits(corps.get("possede") or b"",
                                                   partage.description.nombre)
                if partage.chemin is None or not partage.chemin.exists():
                    partage.possede = set()
                    if partage.etat == TERMINE:
                        continue                      # fichier supprimé : on l'oublie
                for pid, ep in lien.sources:
                    partage.sources.setdefault(pid, Source(pid, [ep] if ep else []))
                self.partages[partage.empreinte] = partage
                nombre += 1
            except Exception:
                continue
        return nombre

    def reprendre(self) -> None:
        for partage in self.partages.values():
            if not partage.complet and partage.etat not in (ARRETE, ECHOUE):
                self._lancer(partage)

    # --------------------------------------------------------------- création

    async def creer(self, chemin: Path) -> Partage:
        """Partage un fichier ; ce nœud en devient la première source."""
        lien, bloc, description = await asyncio.to_thread(preparer, Path(chemin))
        existant = self.partages.get(lien.empreinte)
        partage = existant or Partage(lien=lien)
        partage.bloc, partage.description = bloc, description
        partage.chemin = Path(chemin).resolve()
        partage.possede = set(range(description.nombre))
        partage.source, partage.etat, partage.fin = True, TERMINE, time.time()
        partage.lien.sources = [(self.k.identity.peer_id, self._mon_adresse())]
        self.partages[lien.empreinte] = partage
        self._persister(partage)
        await self.annoncer(partage)
        return partage

    def _mon_adresse(self) -> str | None:
        return self.k.adresse_publique or self.k.adresse_a_partager()

    def _mes_adresses(self) -> list[str]:
        return [a for a in (self.k.adresse_a_partager(), self.k.adresse_publique) if a]

    # ---------------------------------------------------------- téléchargement

    def ouvrir(self, texte: str, devenir_source: bool = False) -> Partage:
        """Commence (ou reprend) le téléchargement d'un lien."""
        lien = Lien.lire(texte)
        partage = self.partages.get(lien.empreinte)
        if partage is not None and partage.complet:
            return partage
        if partage is None:
            partage = Partage(lien=lien)
            self.partages[lien.empreinte] = partage
        partage.source = partage.source or devenir_source
        for pid, ep in lien.sources:
            if pid == self.k.identity.peer_id:
                continue
            source = partage.sources.setdefault(pid, Source(pid))
            if ep and ep not in source.adresses:
                source.adresses.append(ep)
        partage.etat = EN_RECHERCHE if partage.description is None else EN_COURS
        partage.erreur = None
        self._persister(partage)
        self._lancer(partage)
        return partage

    def _lancer(self, partage: Partage) -> None:
        tache = self._taches.get(partage.empreinte)
        if tache is not None and not tache.done():
            return
        self._evenements[partage.empreinte] = asyncio.Event()
        self._taches[partage.empreinte] = asyncio.create_task(self._telecharger(partage))

    def arreter(self, empreinte: str, oublier: bool = False) -> bool:
        partage = self._trouver(empreinte)
        if partage is None:
            return False
        tache = self._taches.pop(partage.empreinte, None)
        if tache is not None:
            tache.cancel()
        if oublier:
            self.partages.pop(partage.empreinte, None)
            self.k.db.execute("DELETE FROM partages WHERE empreinte = ?", (partage.empreinte,))
        else:
            if not partage.complet:
                partage.etat = ARRETE
            partage.source = False
            self._persister(partage)
        return True

    def _trouver(self, prefixe: str) -> Partage | None:
        prefixe = prefixe.lower()
        trouves = [p for h, p in self.partages.items() if h.startswith(prefixe)]
        return trouves[0] if len(trouves) == 1 else None

    def attend_de(self, peer_id: str) -> bool:
        """
        Ce pair est-il une source d'un téléchargement en cours — ou achevé
        depuis moins d'une minute, le temps que les fragments en vol arrivent ?
        """
        maintenant = time.time()
        return any(peer_id in p.sources and (not p.complet or p.fin is None
                                             or maintenant - p.fin < 60)
                   for p in self.partages.values())

    async def fermer(self) -> None:
        for tache in list(self._taches.values()):
            tache.cancel()
        for partage in self.partages.values():
            try:
                self._persister(partage)
            except Exception:
                pass

    # -------------------------------------------------------- boucle principale

    def _fichier_partiel(self, partage: Partage) -> Path:
        return self.dossier / f".{partage.empreinte[:16]}.partiel"

    async def _telecharger(self, partage: Partage) -> None:
        dernier_annuaire = 0.0
        persiste = 0
        try:
            while not partage.complet:
                maintenant = time.monotonic()
                if maintenant - dernier_annuaire > 30 or not partage.sources:
                    dernier_annuaire = maintenant
                    await self._chercher_sources(partage)

                actives = [s for s in partage.sources.values() if not s.exclue]
                if not actives:
                    partage.etat = EN_RECHERCHE
                    await self._attendre(partage, 3.0)
                    if time.time() - partage.debut > 600 and not partage.possede:
                        raise PartageError("Aucune source n'a répondu en dix minutes.")
                    continue

                for source in actives:
                    if source.possede is None and maintenant - source.demande_info > 5:
                        source.demande_info = maintenant
                        await self.envoyer(source, {"op": "info?", "h": partage.empreinte})

                if partage.description is not None:
                    partage.etat = EN_COURS
                    await self._planifier(partage, actives)
                    if len(partage.possede) - persiste >= 32:
                        persiste = len(partage.possede)
                        self._persister(partage)
                await self._attendre(partage, 0.5)

            await self._conclure(partage)
        except asyncio.CancelledError:
            raise
        except PartageError as erreur:
            partage.etat, partage.erreur = ECHOUE, str(erreur)
            self._persister(partage)
            self.k.bus.emit("partage.echec", partage=partage, erreur=str(erreur))
        except Exception as erreur:            # défaut interne : signalé, jamais tu
            from ..erreurs import signaler
            signaler(f"téléchargement du partage {partage.empreinte[:12]}", erreur)
            partage.etat, partage.erreur = ECHOUE, f"erreur interne : {erreur}"
            self._persister(partage)
            self.k.bus.emit("partage.echec", partage=partage, erreur=partage.erreur)

    async def _attendre(self, partage: Partage, delai: float) -> None:
        evenement = self._evenements.setdefault(partage.empreinte, asyncio.Event())
        try:
            await asyncio.wait_for(evenement.wait(), delai)
        except asyncio.TimeoutError:
            pass
        evenement.clear()

    def _reveiller(self, partage: Partage) -> None:
        evenement = self._evenements.get(partage.empreinte)
        if evenement is not None:
            evenement.set()

    async def _planifier(self, partage: Partage, actives: list[Source]) -> None:
        """
        Répartit les fragments manquants entre les sources.

        Les plus rares d'abord : un fragment que peu de sources possèdent doit
        être obtenu tant qu'elles sont là. Un fragment en vol depuis trop
        longtemps est redemandé — à une autre source si possible.
        """
        maintenant = time.monotonic()
        en_vol: set[int] = set()
        for source in actives:
            for rang, depuis in list(source.en_vol.items()):
                if maintenant - depuis > DELAI_FRAGMENT_S:
                    del source.en_vol[rang]
                else:
                    en_vol.add(rang)

        manquants = [r for r in range(partage.description.nombre)
                     if r not in partage.possede and r not in en_vol]
        if not manquants:
            return
        prets = [s for s in actives if s.possede]
        rarete = {r: sum(1 for s in prets if r in s.possede) for r in manquants}
        manquants.sort(key=lambda r: (rarete[r], r))

        for source in sorted(prets, key=lambda s: len(s.en_vol)):
            place = FENETRE_PAR_SOURCE - len(source.en_vol)
            disponibles = [r for r in manquants if r in source.possede]
            # Un lot plein, ou ce qui reste s'il en reste peu, ou rien en vol.
            seuil = min(LOT_MINIMAL, len(disponibles))
            while place >= max(1, seuil) and disponibles:
                lot = disponibles[:min(place, MAX_FRAGMENTS_PAR_DEMANDE)]
                disponibles = disponibles[len(lot):]
                for rang in lot:
                    source.en_vol[rang] = maintenant
                    manquants.remove(rang)
                place -= len(lot)
                await self.envoyer(source, {"op": "frag?", "h": partage.empreinte,
                                            "i": lot})

    async def _conclure(self, partage: Partage) -> None:
        """Contrôle le fichier entier, le met à sa place, devient source si voulu."""
        from .manifest import verify

        partiel = self._fichier_partiel(partage)
        if not await asyncio.to_thread(verify, partiel, partage.description.sha):
            partage.possede.clear()
            raise PartageError("Le fichier reconstitué ne correspond pas au partage.")
        final = self.k.transfers._reserve(partage.description.nom)
        final.parent.mkdir(parents=True, exist_ok=True)
        os.replace(partiel, final)
        partage.chemin, partage.etat, partage.fin = final, TERMINE, time.time()
        self._persister(partage)
        self.k.bus.emit("partage.termine", partage=partage)
        if partage.source:
            await self.annoncer(partage)
            for source in partage.sources.values():
                if not source.exclue:
                    await self.envoyer(source, {"op": "source!", "h": partage.empreinte,
                                                "a": self._mes_adresses()})

    # ------------------------------------------------------------ sources

    async def _chercher_sources(self, partage: Partage) -> None:
        for pid, adresses in list(partage.connus_pex.items()):
            if pid != self.k.identity.peer_id and pid not in partage.sources:
                partage.sources[pid] = Source(pid, adresses)
        dht = self.k.dht
        if not getattr(dht, "available", False):
            return
        cles = [cle_emplacement(partage.empreinte, e) for e in range(EMPLACEMENTS_ANNUAIRE)]
        valeurs = await asyncio.gather(*(dht.get(c) for c in cles), return_exceptions=True)
        for valeur in valeurs:
            if not isinstance(valeur, str):
                continue
            lue = ouvrir_annonce(valeur, partage.empreinte, partage.lien.cle)
            if lue is None or lue[0] == self.k.identity.peer_id:
                continue
            source = partage.sources.setdefault(lue[0], Source(lue[0]))
            for adresse in lue[1]:
                if adresse not in source.adresses:
                    source.adresses.append(adresse)

    async def annoncer(self, partage: Partage | None = None) -> int:
        """Publie dans l'annuaire que ce nœud sert ces partages."""
        dht = self.k.dht
        if not getattr(dht, "available", False):
            return 0
        if not self.k.config.get("partages.annuaire", True):
            return 0
        publies = 0
        for p in [partage] if partage else list(self.partages.values()):
            if not (p.source and p.complet and p.lien.cle):
                continue
            valeur = sceller_annonce(self.k.identity, p.empreinte, p.lien.cle,
                                     self._mes_adresses())
            cle = cle_emplacement(p.empreinte, emplacement_de(self.k.identity.peer_id,
                                                              p.empreinte))
            try:
                if await dht.set(cle, valeur):
                    publies += 1
            except Exception:
                continue
        return publies

    # ----------------------------------------------------------- réseau

    async def envoyer(self, source: Source | str, corps: dict,
                      adresse: str | None = None, canal: str | None = None) -> bool:
        pid = source.peer_id if isinstance(source, Source) else source
        adresses = ([adresse] if adresse else []) + (
            source.adresses if isinstance(source, Source) else [])
        pair = self.k.registry.get(pid)
        if pair is not None and pair.endpoint and pair.endpoint not in adresses:
            adresses.append(pair.endpoint)
        for adresse in adresses:
            if adresse and await self.k.envoyer_partage(pid, adresse, corps, canal):
                return True
            canal = None          # la connexion de la requête n'a pas suffi
        return False

    async def recevoir(self, pid: str, adresse: str | None, corps: dict,
                       canal: str | None = None) -> None:
        """Message PARTAGE d'un pair — requête de fragments ou réponse d'une source."""
        if not isinstance(corps, dict):
            return
        op, h = corps.get("op"), corps.get("h")
        if not isinstance(h, str) or not _HEX64.fullmatch(h):
            return
        partage = self.partages.get(h)

        # ---- côté source : on répond à qui demande
        # Ne sert que qui a CHOISI d'être source : un téléchargement en cours
        # ne répond à personne tant que l'utilisateur ne l'a pas voulu.
        if op == "info?":
            if partage is None or partage.bloc is None or not partage.source:
                await self.envoyer(pid, {"op": "absent", "h": h}, adresse, canal)
                return
            # Échange de sources : celles dont on a reçu des fragments, et
            # celles qui se sont annoncées à nous — sauf le demandeur lui-même.
            connus = {p: s.adresses[:2] for p, s in partage.sources.items()
                      if not s.exclue and s.possede and s.adresses}
            connus.update({p: a[:2] for p, a in partage.connus_pex.items() if a})
            connus.pop(pid, None)
            connus = [[p, a] for p, a in connus.items()][:8]
            await self.envoyer(pid, {"op": "info", "h": h, "b": partage.bloc,
                                     "have": _bits(partage.possede, partage.description.nombre),
                                     "pex": connus}, adresse, canal)
            return
        if op == "frag?":
            if partage is None or partage.description is None or partage.chemin is None:
                await self.envoyer(pid, {"op": "absent", "h": h}, adresse, canal)
                return
            if not partage.source:
                await self.envoyer(pid, {"op": "absent", "h": h}, adresse, canal)
                return
            rangs = [r for r in (corps.get("i") or [])
                     if isinstance(r, int) and r in partage.possede][:MAX_FRAGMENTS_PAR_DEMANDE]
            await self._servir(partage, pid, adresse, rangs, canal)
            return
        if op == "source!":
            if partage is not None:
                adresses = [a for a in (corps.get("a") or []) if isinstance(a, str)
                            and _POINT.match(a)][:4] or ([adresse] if adresse else [])
                partage.connus_pex[pid] = adresses
            return

        # ---- côté téléchargement : on n'écoute que les sources sollicitées
        if partage is None or pid not in partage.sources:
            return
        source = partage.sources[pid]
        if adresse and adresse not in source.adresses:
            source.adresses.append(adresse)
        if op == "absent":
            source.absente = True
            self._reveiller(partage)
        elif op == "info":
            await self._sur_info(partage, source, corps)
        elif op == "frag":
            await self._sur_fragment(partage, source, corps)

    async def _servir(self, partage: Partage, pid: str, adresse: str | None,
                      rangs: list[int], canal: str | None = None) -> None:
        """Envoie des fragments : relus, chiffrés, contrôlés avant de partir."""
        frag = cle_fragments(partage.lien.cle)
        cs = partage.description.taille_fragment
        chemin = partage.chemin if partage.complet else self._fichier_partiel(partage)
        for rang in rangs:
            clair = await asyncio.to_thread(read_chunk, chemin, rang, cs)
            chiffre = encrypt_chunk(clair, frag, rang)
            if hashlib.sha256(chiffre).digest() != partage.description.empreintes[rang]:
                # Le fichier a changé sur le disque depuis le partage : on cesse
                # de le servir plutôt que de répandre des fragments faux.
                partage.source = False
                self._persister(partage)
                self.k.bus.emit("partage.echec", partage=partage,
                                erreur="le fichier partagé a été modifié sur le disque")
                return
            await self.envoyer(pid, {"op": "frag", "h": partage.empreinte, "i": rang,
                                     "d": chiffre}, adresse, canal)

    async def _sur_info(self, partage: Partage, source: Source, corps: dict) -> None:
        if partage.description is None:
            bloc = corps.get("b")
            if not isinstance(bloc, bytes):
                source.echecs += 1
                return
            try:
                partage.description = ouvrir_description(bloc, partage.lien.cle,
                                                         partage.empreinte)
            except PartageError:
                source.echecs = ECHECS_AVANT_EXCLUSION     # description fausse : exclue
                self._reveiller(partage)
                return
            partage.bloc = bloc
            self._persister(partage)
        bits = corps.get("have")
        source.possede = _depuis_bits(bits if isinstance(bits, bytes) else b"",
                                      partage.description.nombre)
        for element in (corps.get("pex") or [])[:8]:
            if (isinstance(element, list) and len(element) == 2
                    and isinstance(element[0], str) and _HEX64.fullmatch(element[0])):
                adresses = [a for a in element[1] if isinstance(a, str) and _POINT.match(a)]
                partage.connus_pex.setdefault(element[0], adresses[:2])
                # Source signalée par une autre : sollicitée aussitôt, sans
                # attendre la prochaine recherche dans l'annuaire.
                if (element[0] != self.k.identity.peer_id and adresses
                        and element[0] not in partage.sources
                        and len(partage.sources) < 32):
                    partage.sources[element[0]] = Source(element[0], adresses[:2])
        self._reveiller(partage)

    async def _sur_fragment(self, partage: Partage, source: Source, corps: dict) -> None:
        rang, donnees = corps.get("i"), corps.get("d")
        if partage.description is None or not isinstance(rang, int) \
                or not isinstance(donnees, bytes) or rang not in source.en_vol:
            return                                    # non sollicité : ignoré
        del source.en_vol[rang]
        if rang in partage.possede:
            return
        if hashlib.sha256(donnees).digest() != partage.description.empreintes[rang]:
            source.echecs += 1                        # fragment faux : source suspecte
            self._reveiller(partage)
            return
        try:
            clair = decrypt_chunk(donnees, cle_fragments(partage.lien.cle), rang)
        except TransferError:
            source.echecs += 1
            return
        partiel = self._fichier_partiel(partage)
        await asyncio.to_thread(self._ecrire, partiel, rang * partage.description.taille_fragment,
                                clair)
        partage.chemin = partiel
        partage.possede.add(rang)
        source.recus += 1
        if source.possede is not None:
            source.possede.add(rang)
        self.k.bus.emit("partage.progres", partage=partage)
        self._reveiller(partage)

    @staticmethod
    def _ecrire(chemin: Path, position: int, donnees: bytes) -> None:
        mode = "r+b" if chemin.exists() else "w+b"
        with open(chemin, mode) as fichier:
            fichier.seek(position)
            fichier.write(donnees)
