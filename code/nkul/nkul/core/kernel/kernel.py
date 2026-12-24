"""
core/kernel/kernel.py — Orchestrateur central.

Le noyau n'implémente aucune logique métier propre : il assemble les composants,
ordonne le démarrage et l'arrêt, et route les messages. C'est le seul point de
contact entre l'interface et le reste du système.

Séquence de démarrage (dossier §23.2) : configuration, identité, base, transport,
DHT, découverte, relève des messages différés, entrée en service.
"""

from __future__ import annotations

import asyncio
import json
import base64
import contextlib
import time
import uuid
from pathlib import Path

import cbor2

from ..anonymity.mixer import Mixer, MixerConfig
from ..media.call import (
    CallError, CallSession, CallState, derive_media_key, lire_proposition,
    nouvel_identifiant, nouvelle_proposition,
)
from ..anonymity.onion import (
    OnionError, build as onion_build, forward_cell, max_payload,
    peel as onion_peel, select_path,
)
from ..crypto.ecc import DecryptionError, ECCrypto
from ..crypto.identity import Identity, IdentityError, curve_public_key
from ..crypto.keystore import KeyStore, _restrict as _restrict_file
from ..crypto.memory import durcir_processus, etat_durcissement
from ..crypto.ratchet import RatchetError
from ..crypto.ratchet_manager import RatchetManager
from ..crypto.session import SessionManager
from ..network.dht import DHTService
from ..network.discovery import PeerDiscovery
from ..network.registry import PeerRegistry
from ..network.transport import WebSocketTransport
from ..protocol.groups import GroupError, GroupManager, TribalGroup
from ..protocol.handshake import Handshake, HandshakeError
from ..protocol.message import Message, MessageType
from ..protocol.validator import MessageValidator, reject
from ..security.access import AccessGuard
from ..security.manager import RateLimiter, SecurityManager
from ..storage.database import EncryptedDB
from ..storage.offline import IPFSStorage, OfflineQueue
from ..storage.repositories import (
    GroupRepository, LogRepository, MessageRepository, PeerRepository,
    RatchetRepository, TransferRepository,
)
from ..transfer.manager import ACCEPTE, COMPLET, OFFERT, TransferManager
from ..transfer.manifest import (
    FileManifest, TransferError, encrypt_chunk, read_chunk,
)
from .events import ConfigManager, EventBus
from .reseau import ReseauMixin


TEXTE_V2 = b"\x00NKT2"           # texte structuré (17.5) : durée de vie, réglages


def libelle_duree(secondes: int) -> str:
    """« désactivés », « 5 min », « 1 h », « 1 jour », « 1 semaine »…"""
    if not secondes:
        return "messages permanents"
    for taille, nom in ((604800, "semaine"), (86400, "jour"), (3600, "h"), (60, "min")):
        if secondes >= taille and secondes % taille == 0:
            n = secondes // taille
            if nom in ("semaine", "jour"):
                return f"messages effacés après {n} {nom}{'s' if n > 1 else ''}"
            return f"messages effacés après {n} {nom}"
    return f"messages effacés après {secondes} s"


class KernelError(Exception):
    """Erreur de démarrage ou d'exploitation du noyau."""


class PeerNotFoundError(KernelError):
    """Le correspondant désigné n'a pu être ni résolu ni découvert."""


class Kernel(ReseauMixin):
    """Assemble et pilote l'ensemble des composants du nœud."""

    def __init__(self, config: ConfigManager, data_dir: Path | None = None) -> None:
        self.config = config
        self.data_dir = Path(data_dir or ".").resolve()
        self.bus = EventBus()
        try:                                   # micro et haut-parleur choisis (17.8)
            from ..media.peripheriques import appliquer as _peripheriques
            _peripheriques(config)
        except Exception:
            pass

        self.identity: Identity | None = None
        self.db: EncryptedDB | None = None
        self.messages: MessageRepository | None = None
        self.peers_repo: PeerRepository | None = None
        self.groups_repo: GroupRepository | None = None
        self.log: LogRepository | None = None
        self.transfers: TransferManager | None = None
        self.ratchets: RatchetManager | None = None

        self.registry = PeerRegistry()
        self.sessions = SessionManager(config.get("security.session_rotation", 86400))
        self.security = SecurityManager(
            pow_difficulty=config.get("security.pow_difficulty", 4),
            rate_capacity=config.get("security.rate_limit_capacity", 50),
            rate_refill=config.get("security.rate_limit_refill", 0.83),
            replay_ttl=config.get("security.replay_cache_ttl", 3600),
            replay_max=config.get("security.replay_cache_max", 100000),
            ban_threshold=config.get("security.ban_threshold", -10.0),
            max_message_size=config.get("security.max_message_size", 1048576),
        )
        self.groups: GroupManager | None = None
        self.handshake: Handshake | None = None
        self.validator: MessageValidator | None = None

        self.transport: WebSocketTransport | None = None
        self.dht = DHTService(config.get("network.dht_port", 8468),
                              config.get("network.bootstrap_nodes") or None)
        self.ipfs = IPFSStorage(config.get("ipfs.api", "http://127.0.0.1:5001/api/v0/"))
        self.discovery: PeerDiscovery | None = None
        self.offline: OfflineQueue | None = None
        self.tor = None
        self.access = AccessGuard(self.data_dir / "access.json")
        # Appels en cours, indexés par identifiant d'appel. Plusieurs appels
        # simultanés sont possibles ; l'interface n'en présente qu'un.
        self.calls: dict[str, CallSession] = {}

        anon = config.section("anonymity")
        self.anonymity_enabled = bool(anon.get("enabled", False))
        self.hops = int(anon.get("hops", 3))
        self.relay_policy = anon.get("relay_policy", "contacts")
        self.mixer = Mixer(
            MixerConfig(
                enabled=bool(anon.get("mix_enabled", True)) and self.anonymity_enabled,
                min_delay_ms=int(anon.get("mix_min_delay_ms", 40)),
                max_delay_ms=int(anon.get("mix_max_delay_ms", 400)),
                batch_size=int(anon.get("mix_batch_size", 4)),
                cover_enabled=bool(anon.get("cover_traffic", False)),
                cover_interval_s=int(anon.get("cover_interval_s", 45)),
            ),
            send=self._raw_send,
            cover_source=self._emit_cover,
        )
        self._relay_bucket = RateLimiter(
            capacity=int(anon.get("relay_quota_per_minute", 120)),
            refill_rate=int(anon.get("relay_quota_per_minute", 120)) / 60.0)
        self.anon_stats = {"oignons_émis": 0, "cellules_relayées": 0,
                           "relais_refusés": 0, "couverture_reçue": 0}

        self.running = False
        self.started_at = 0.0
        self.public_ip: str | None = None
        # Ouverture automatique du port sur la box (services/port_mapping.py).
        self.essaim = None                            # partages par lien (transfer/essaim.py)
        self.ports_box = None                         # PortMapper, une fois essayé
        self.etat_box: dict = {"etat": "non essayé"}
        self.adresse_publique: str | None = None      # seulement si réellement joignable
        self._fabrique_mapper = None                  # injectable pour les essais
        self.last_peer: str | None = None
        self.stats = {"envoyés": 0, "reçus": 0, "rejetés": 0, "différés": 0}
        # Clés des fichiers reçus par l'ancien mécanisme IPFS. Les transferts
        # par fragments les persistent désormais dans la base (cf. TransferManager).
        self._file_keys: dict[str, bytes] = {}
        self._tasks: list[asyncio.Task] = []

    # ================================================================ démarrage

    async def boot(self, passphrase: str, progression=None) -> dict:
        """
        Démarre le nœud et retourne un rapport de démarrage.

        Aucun service externe n'est indispensable : chaque indisponibilité est
        signalée dans le rapport et le nœud poursuit en mode restreint.
        """
        report: dict = {"warnings": []}

        # 17.17.3 : la réduction de bruit déformait la voix (« un robot ») ;
        # elle devient facultative et désactivée par défaut — une fois, pour
        # les installations où l'ancien réglage par défaut avait été enregistré.
        if not self.config.get("calls.reglage_voix_17173", False):
            self.config.set("calls.reduction_bruit", False)
            self.config.set("calls.reglage_voix_17173", True)

        # Erreurs internes : consignées dans le dossier de données, affichées
        # dans le terminal, jamais avalées. Les tâches qui échouent sans
        # témoin passent par le même canal.
        from ..erreurs import configurer, gestionnaire_boucle
        report["journal_erreurs"] = str(configurer(self.data_dir))
        try:
            boucle = asyncio.get_running_loop()
            boucle.set_exception_handler(
                lambda l, ctx: gestionnaire_boucle(l, ctx) if ctx.get("exception")
                else l.default_exception_handler(ctx))
        except RuntimeError:
            pass

        async def etape(texte: str, part: int) -> None:
            """
            Annonce l'avancement du démarrage, puis cède la main une fois.

            Le `sleep(0)` laisse la boucle traiter le tracé de l'écran de
            démarrage entre deux étapes, sans jamais relancer la boucle Qt
            (ce que faisait autrefois `processEvents`, cause d'une ré-entrance
            fatale sous Windows). L'appelant n'a donc plus rien à pomper.
            """
            if progression is not None:
                progression(texte, part)
            await asyncio.sleep(0)

        # Avant toute dérivation : interdire l'image mémoire et la zone
        # d'échange. Un secret écrit sur le disque par le système survit à
        # l'extinction du processus, et parfois à celle de la machine.
        report["durcissement"] = durcir_processus()

        await etape("Dérivation de la clé — Argon2id", 35)
        errors = self.config.validate()
        if errors:
            raise KernelError("Configuration invalide : " + " ; ".join(errors))

        # --- identité et persistance locale
        self.data_dir.mkdir(parents=True, exist_ok=True)
        self.config.attach(self.data_dir / "config.json")
        # Écrire le fichier dès le premier démarrage : sans lui, l'utilisateur
        # n'a rien à consulter ni à modifier hors de l'interface, et les
        # réglages restent invisibles.
        if self.config.path is not None and not self.config.path.exists():
            self.config.save()
        keystore = KeyStore(self.data_dir / self.config.get("node.salt_file", "keystore.salt"))
        keyfile = self.data_dir / self.config.get("node.identity_file", "identity.key")
        try:
            await etape("Chargement de l'identité", 45)
            self.identity, created = Identity.load_or_create(keyfile, passphrase, keystore)
        except IdentityError as exc:
            raise KernelError(str(exc)) from exc
        report["identity_created"] = created

        self.db = EncryptedDB.open(
            self.data_dir / self.config.get("node.database", "nkul.db"), passphrase, keystore)
        self.messages = MessageRepository(self.db)
        self.peers_repo = PeerRepository(self.db)
        self.groups_repo = GroupRepository(self.db)
        await etape("Ouverture de la base chiffrée", 50)
        self.log = LogRepository(self.db)
        self._verifier_config(report)
        self.ratchets = RatchetManager(self.identity, RatchetRepository(self.db))
        report["ratchet_sessions"] = self.ratchets.restaurer()
        from .donnees import GestionDonnees
        self.donnees = GestionDonnees(self)
        self._relances_actives: set[str] = set()
        # Clé des sauvegardes automatiques, dérivée ici de la phrase secrète
        # (qui n'est conservée nulle part) : elles s'ouvriront avec elle.
        try:
            from ..storage.sauvegarde import deriver_cle, sel_du_noeud
            sel = sel_du_noeud(self.data_dir)
            self._cle_sauvegarde = (sel, deriver_cle(passphrase, sel))
        except Exception:
            self._cle_sauvegarde = None
        self.transfers = TransferManager(TransferRepository(self.db),
                                         self.data_dir / "files")
        report["transfers_restored"] = self.transfers.restore()
        from ..transfer.essaim import Essaim
        self.essaim = Essaim(self, self.data_dir / "files")
        report["partages_restaures"] = self.essaim.restaurer()

        # --- composants applicatifs
        self.groups = GroupManager(self.identity)
        self.handshake = Handshake(self.identity)
        self.validator = MessageValidator(
            self.security.replay, self.identity.peer_id,
            self.config.get("security.max_clock_drift", 300))
        self.offline = OfflineQueue(self.db, self.ipfs, self.identity,
                                    self.config.get("ipfs.offline_ttl_days", 7))

        if not self.access.load():
            self.access.configure(
                passphrase,
                autolock_s=self.config.get("security.autolock_s", 900))
        self.access.on_wipe(self.panic)
        self.access.touch()
        report["access"] = self.access.snapshot()

        await etape("Restauration des correspondants et groupes", 66)
        self._restore_state()
        self._appliquer_effacements_en_attente()
        report["peers_restored"] = len(self.registry)
        report["groups_restored"] = len(self.groups.list_groups())

        # --- transport
        self.transport = WebSocketTransport(
            self.config.get("network.transport_host", "0.0.0.0"),
            self.config.get("network.transport_port", 9468))
        self.transport.on_message = self.handle_raw
        self.registry.est_vivante = self.transport.is_connected
        self.transport.adresses_propres = self._adresses_propres
        await etape("Ouverture du transport", 74)
        from ..network.transport import TransportError
        memorises = self._ports_memorises()
        voulu = self.config.get("network.transport_port", 9468)
        derniere = None
        for candidat in self._candidats_port(voulu, memorises.get("transport")):
            self.transport.port = candidat
            try:
                await self.transport.start()
                break
            except TransportError as exc:
                derniere = exc
        else:
            # Aucun port disponible — ou un port explicitement demandé est pris.
            if self.db:
                self.db.close()
            raise KernelError(str(derniere)) from derniere
        if self.transport.port != voulu:
            report["warnings"].append(
                f"Port {voulu} déjà pris par un autre nœud : celui-ci écoute sur "
                f"le port {self.transport.port}, qu'il gardera désormais.")
        self._memoriser_ports()
        report["transport"] = f"ws://{self.transport.host}:{self.transport.port}/ws"
        # Adresse cachée : le transport réel est enveloppé ; les adresses
        # « relais:… » passent par leur relais, et nos propres envois aussi
        # quand nous cachons la nôtre.
        from ..network.relais import ClientRelais, ServeurRelais, TransportRelaye
        self.transport = TransportRelaye(self.transport, self)
        self.registry.est_vivante = self.transport.is_connected
        self.serveur_relais = ServeurRelais(self)
        self.client_relais = ClientRelais(self)
        from ..network.proximite import Maillage
        self.maillage = Maillage(self)
        self._dernier_maillage: dict[str, float] = {}     # message → dernier envoi au maillage
        self._annoncer_adresse()

        # --- Tor, s'il est demandé
        if self.config.get("tor.enabled", False):
            rapport_tor = await self._activate_tor()
            report["tor"] = rapport_tor
            if not rapport_tor.get("actif"):
                # L'échec était consigné dans le rapport sans jamais être
                # affiché : l'utilisateur cochait Tor et ne constatait rien.
                report["warnings"].append(
                    "Tor n'a pas pu être activé — " + " ; ".join(
                        rapport_tor.get("erreurs") or ["cause inconnue"]))
                self.tor = None   # ne pas prétendre disposer d'une passerelle

        await etape("Amorçage de l'annuaire distribué", 84)

        # --- adresse publique
        if not self.config.get("tor.enabled", False):
            from ...services.nat_traversal import NATTraverser
            nat = NATTraverser(self.config.get("network.stun_servers"))
            self.public_ip = await nat.get_public_ip()
            report["public_ip"] = self.public_ip
            self._annoncer_adresse()
            if self.public_ip is None:
                report["warnings"].append("STUN injoignable — annonce en adresse locale.")

        # --- IPFS
        if self.config.get("ipfs.enabled", True):
            if not await self.ipfs.probe():
                report["warnings"].append("Démon IPFS absent — messagerie différée désactivée.")
        report["ipfs"] = self.ipfs.available

        # --- DHT : même logique de port propre au nœud
        if self.config.get("network.enable_dht", True):
            ecoute = False
            for candidat in self._candidats_port(
                    self.config.get("network.dht_port", 8468), memorises.get("dht")):
                if await self.dht.listen(candidat):
                    ecoute = True
                    break
            self._memoriser_ports()
            if ecoute:
                await self.dht.bootstrap()
                if not self.dht.bootstrapped:
                    report["warnings"].append("Amorçage DHT sans réponse — mode local.")
            else:
                report["warnings"].append("DHT indisponible — découverte locale seulement.")
        report["dht"] = self.dht.status()

        # --- découverte
        self.discovery = PeerDiscovery(
            identity=self.identity, registry=self.registry, dht=self.dht, ipfs=self.ipfs,
            transport_port=self.transport.port,
            broadcast_port=self.config.get("network.broadcast_port", 37020),
            interval=self.config.get("network.announce_interval", 30),
            enable_lan=self.config.get("network.enable_lan_discovery", True),
            enable_dht=self.config.get("network.enable_dht", True),
            enable_ipfs=self.config.get("network.enable_ipfs_discovery", True),
            visibility=self.config.get("network.lan_visibility", "announce"),
            on_discovered=self._on_discovered)
        self.discovery.public_ip = self.public_ip
        self.discovery.enregistrer_alternatives = self.transport.ajouter_alternatives
        self.discovery.on_clone = self._identite_clonee
        # Passerelle LoRa (17.17) : annoncée sur le réseau local, et reconnue.
        self.discovery.est_passerelle = lambda: self.maillage is not None and self.maillage.est_passerelle()
        self.discovery.on_passerelle = lambda pid: self.maillage is not None and \
            self.maillage.noter_passerelle(pid)

        # --- relève des messages différés (sans tâche de fond)
        await etape("Relevé des messages différés", 92)
        report["offline_collected"] = await self.collect_offline()

        self.running = True
        self.started_at = time.time()
        self.log.log("info", "NODE_START", None, port=self.transport.port)
        self.bus.emit("node.started", report=report)

        # Les tâches de fond (découverte, brassage, sondage, maintenance) ne
        # sont PAS lancées ici. En interface graphique, boot s'exécute dans un
        # `run_until_complete` imbriqué ; y créer des tâches réseau à longue
        # durée provoque, sous Windows, « Cannot enter into task … ». Elles
        # sont démarrées par start_background() une fois la boucle qasync rendue
        # à son fonctionnement normal. Voir _boot() dans ui/qt/app.py.
        self._background_started = False
        return report

    def _appliquer_effacements_en_attente(self) -> None:
        """
        Après restauration d'une sauvegarde : ceux qui avaient été effacés
        depuis le sont à nouveau (empreintes transmises par la restauration).
        """
        fichier = self.data_dir / "effacements-a-appliquer.json"
        if not fichier.exists():
            return
        try:
            empreintes = [bytes.fromhex(e) for e in json.loads(fichier.read_text())]
            self.donnees.appliquer_empreintes(empreintes)
        except Exception as exc:
            from .. import erreurs
            erreurs.signaler("application des effacements après restauration", exc)
            return
        fichier.unlink()

    def enregistrer_appel(self, session) -> None:
        """Inscrit un appel terminé dans l'historique."""
        if self.db is None or getattr(session, "_inscrit", False):
            return
        session._inscrit = True
        motif = getattr(session, "_motif_fin", "")
        if session.a_ete_actif:
            issue = "terminé"
        elif motif in ("refusé", "occupé", "non authentifié") or (
                motif == "injoignable" and session.sortant):
            issue = motif
        else:
            issue = "sans réponse" if session.sortant else "manqué"
        duree = int(time.monotonic() - session._debut_media) if session.a_ete_actif else 0
        try:
            self.db.execute(
                "INSERT INTO appels (call_id, peer_id, sortant, video, debut, duree_s, issue) "
                "VALUES (?,?,?,?,?,?,?)",
                (session.call_id, session.peer_id, int(session.sortant), int(session.video),
                 int(session.cree_a), duree, issue))
        except Exception:
            pass
        self.bus.emit("call.historique", session=session, issue=issue)

    def historique_appels(self, peer_id: str | None = None, limite: int = 100) -> list[dict]:
        if self.db is None:
            return []
        if peer_id:
            lignes = self.db.query("SELECT * FROM appels WHERE peer_id = ? ORDER BY debut DESC LIMIT ?",
                                   (peer_id, limite))
        else:
            lignes = self.db.query("SELECT * FROM appels ORDER BY debut DESC LIMIT ?", (limite,))
        return [dict(l) for l in lignes]

    def _restore_state(self) -> None:
        """Recharge pairs et groupes depuis la base."""
        for row in self.peers_repo.all():
            peer = self.registry.add(
                row["peer_id"], endpoint=row["endpoint"], alias=row["alias"],
                onion_address=row["onion_address"], source=row["source"] or "base")
            peer.trusted = bool(row["trusted"])
            peer.blocked = bool(row["blocked"])
            peer.reputation = row["reputation"] or 0.0
            peer.last_seen = row["last_seen"]
            peer.first_seen = row["first_seen"]
            peer.etat = row["etat"] if "etat" in row.keys() else ""
            peer.ephemere_s = row["ephemere_s"] if "ephemere_s" in row.keys() else 0
            peer.categorie = row["categorie"] if "categorie" in row.keys() else ""
            peer.nom_annonce = row["nom_annonce"] if "nom_annonce" in row.keys() else ""
            peer.adresse_internet = (row["adresse_internet"] or "") if "adresse_internet" in row.keys() else ""
            # Un correspondant à la corbeille est muet : ce qu'il enverrait
            # recréerait des données qu'on s'apprête à effacer.
            if peer.blocked or peer.etat == "corbeille":
                self.security.block(peer.peer_id)
        for row in self.groups_repo.all_rows():
            self.groups.load(TribalGroup.from_row(row))

    async def _activate_tor(self) -> dict:
        from ..tor.gateway import TorGateway
        self.tor = TorGateway(self.config.section("tor"), self)
        return await self.tor.activate()

    # ================================================================== envoi

    def sceller_pour(self, peer_id: str, clair: bytes,
                     contexte: bytes = b"") -> bytes:
        """
        Scelle une charge pour un correspondant, par le double cliquet.

        Remplace le scellement vers la clé statique du destinataire. La
        différence est décisive : la clé de chaque message est dérivée de la
        précédente puis effacée, si bien qu'une clé d'identité compromise ne
        permet plus de lire la correspondance passée.

        Le type de message sert de données associées : un chiffré ne peut donc
        pas être rejoué sous un autre type.
        """
        entete, chiffre = self.ratchets.chiffrer(peer_id, clair, contexte)
        return cbor2.dumps({"r": 1, "h": entete, "c": chiffre}, canonical=True)

    def ouvrir_de(self, peer_id: str, charge: bytes,
                  contexte: bytes = b"") -> bytes:
        """
        Ouvre une charge reçue d'un correspondant.

        Les charges scellées à l'ancienne manière restent lisibles : le format
        est reconnu à son marqueur. Sans cette tolérance, les messages différés
        émis avant la mise à jour deviendraient illisibles.
        """
        try:
            corps = cbor2.loads(charge)
            marqueur = isinstance(corps, dict) and corps.get("r") == 1
        except Exception:
            marqueur = False

        if marqueur:
            return self.ratchets.dechiffrer(peer_id, corps["h"], corps["c"],
                                            contexte)
        return ECCrypto(self.identity.private_key).decrypt(charge)

    @staticmethod
    def _version_au_moins(peer, minimum: str) -> bool:
        """Le correspondant annonce-t-il une version au moins égale ? (inconnue : non)."""
        def tuple_version(texte):
            try:
                return tuple(int(x) for x in str(texte).split(".")[:2])
            except ValueError:
                return None
        sienne = tuple_version(getattr(peer, "version", None))
        return sienne is not None and sienne >= tuple_version(minimum)

    async def send_text(self, ref: str, text: str, ephemere_s: int | None = None) -> dict:
        """
        Chiffre, signe et remet un message texte à un correspondant.

        Un message éphémère (durée en secondes, ou le réglage de la
        conversation) porte sa durée de vie : les deux nœuds l'effacent à
        l'échéance. Il faut que le correspondant soit en 17.5 au moins — sinon
        il afficherait la structure au lieu du texte ; le message part alors
        permanent, et le résultat le signale.
        """
        peer = self.registry.resolve(ref)
        if peer is None:
            endpoint = await self._try_resolve(ref)
            if endpoint is None:
                raise PeerNotFoundError(f"Pair introuvable : {ref}")
            peer = self.registry.resolve(ref)
        if peer.blocked:
            raise KernelError(f"Le pair {peer.label} est bloqué localement.")

        try:
            recipient_key = curve_public_key(peer.peer_id)
        except IdentityError as exc:
            raise KernelError(f"Clé publique inexploitable pour {peer.label} : {exc}") from exc
        duree = int(peer.ephemere_s if ephemere_s is None else ephemere_s)
        ephemere_refuse = False
        if duree > 0 and not self._version_au_moins(peer, "17.5"):
            duree, ephemere_refuse = 0, True
        clair = (TEXTE_V2 + cbor2.dumps({"t": text, "e": duree}, canonical=True)
                 if duree > 0 else text.encode("utf-8"))
        payload = self.sceller_pour(peer.peer_id, clair, b"texte")
        msg = Message.create(self.identity.peer_id, peer.peer_id, payload, MessageType.TEXT)
        resultat = await self._dispatch(peer, msg, text,
                                        expire_a=int(time.time()) + duree if duree else 0)
        resultat["ephemere_s"] = duree
        if ephemere_refuse:
            resultat["avertissement"] = (f"{peer.label} utilise une version qui ne connaît pas les "
                                         "messages éphémères : celui-ci est parti permanent.")
        return resultat

    async def regler_ephemere(self, ref: str, secondes: int) -> dict:
        """
        Durée de vie des messages de la conversation (0 : permanents).

        Le réglage est communiqué au correspondant, qui l'adopte : les deux
        côtés effacent au même rythme, et chacun voit qui l'a changé.
        """
        peer = self.registry.resolve(ref)
        if peer is None:
            raise PeerNotFoundError(f"Pair introuvable : {ref}")
        secondes = max(0, min(int(secondes), 30 * 86400))
        peer.ephemere_s = secondes
        if self.peers_repo is not None:
            self._persist_peer(peer)
            self.peers_repo.set_ephemere(peer.peer_id, secondes)
        notice = f"[éphémère] {libelle_duree(secondes)}"
        self.messages.save(message_id=f"eph-{uuid.uuid4().hex[:16]}", peer_id=peer.peer_id,
                           direction="out", msg_type="notice", content=notice, delivered=True)
        if self._version_au_moins(peer, "17.5"):
            clair = TEXTE_V2 + cbor2.dumps({"t": "", "cfg": {"eph": secondes}}, canonical=True)
            payload = self.sceller_pour(peer.peer_id, clair, b"texte")
            msg = Message.create(self.identity.peer_id, peer.peer_id, payload, MessageType.TEXT)
            await self._dispatch(peer, msg, notice, enregistrer=False)
        self.bus.emit("conversation.ephemere", peer=peer, secondes=secondes, par_moi=True)
        return {"secondes": secondes, "partage": self._version_au_moins(peer, "17.5")}

    def lire_conversation(self, peer_id: str) -> int:
        """
        Version immédiate pour l'interface : les messages sont marqués lus
        tout de suite (base locale), l'accusé part ensuite en tâche de fond si
        la boucle tourne. Rien n'est laissé en suspens si elle ne tourne pas.
        """
        ids = self.messages.marquer_lus(peer_id)
        if ids:
            try:
                boucle = asyncio.get_running_loop()
            except RuntimeError:
                boucle = None
            if boucle is not None:
                boucle.create_task(self._envoyer_accuse_lecture(peer_id, ids))
        return len(ids)

    async def _envoyer_accuse_lecture(self, peer_id: str, ids: list[str]) -> None:
        peer = self.registry.get(peer_id)
        if (peer is None or not peer.endpoint
                or not self.config.get("messages.accuses_lecture", True)):
            return
        accuse = Message.create(self.identity.peer_id, peer_id,
                                cbor2.dumps({"lu": ids[-200:]}, canonical=True), MessageType.ACK)
        with contextlib.suppress(Exception):
            await self._reply(peer, accuse)

    async def marquer_lu(self, peer_id: str) -> int:
        """
        La conversation est ouverte : les messages reçus sont lus. Un accusé
        de lecture part au correspondant (sauf si l'utilisateur l'a désactivé).
        """
        ids = self.messages.marquer_lus(peer_id)
        peer = self.registry.get(peer_id)
        if (ids and peer is not None and peer.endpoint
                and self.config.get("messages.accuses_lecture", True)):
            accuse = Message.create(self.identity.peer_id, peer_id,
                                    cbor2.dumps({"lu": ids[-200:]}, canonical=True), MessageType.ACK)
            with contextlib.suppress(Exception):
                await self._reply(peer, accuse)
        return len(ids)

    async def marquer_media_lu(self, transfer_id: str) -> bool:
        """
        Un fichier reçu vient d'être ouvert — message vocal ou vidéo écouté,
        photo regardée, document ouvert : il est daté, et l'expéditeur en est
        prévenu comme pour un texte lu (rapport 17.10 : « on n'a pas le statut
        de lecture de ces derniers » ; rapport Android du 20/12 : les photos
        et documents non plus).
        """
        from ..transfer.manager import COMPLET
        transfert = self.transfers.get(transfer_id)
        if transfert is None or transfert.direction != "in" or transfert.lu_a:
            return False
        if not getattr(transfert.manifest, "nature", "") and transfert.state != COMPLET:
            return False
        transfert.lu_a = int(time.time())
        self.transfers._persist(transfert)
        peer = self.registry.get(transfert.peer_id)
        if peer is not None and self.config.get("messages.accuses_lecture", True):
            accuse = Message.create(self.identity.peer_id, peer.peer_id,
                                    cbor2.dumps({"lu_media": [transfer_id]}, canonical=True),
                                    MessageType.ACK)
            with contextlib.suppress(Exception):
                await self._reply(peer, accuse)
        return True

    def rechercher(self, texte: str, peer_id: str | None = None,
                   group_id: str | None = None, limite: int = 100) -> list:
        return self.messages.rechercher(texte, peer_id, group_id, limite)

    def ranger(self, peer_id: str, categorie: str) -> None:
        """Range un correspondant dans une catégorie (Famille, Travail…) ; vide : aucune."""
        peer = self.registry.get(peer_id)
        if peer is not None:
            peer.categorie = categorie.strip()[:40]
            self._persist_peer(peer)
        self.peers_repo.set_categorie(peer_id, categorie)
        self.bus.emit("peer.etat", peer_id=peer_id, etat=getattr(peer, "etat", ""))

    async def send_file(self, ref: str, path: Path,
                        groupe_id: str | None = None, nature: str = "",
                        duree_s: float = 0.0, vignette: bytes | None = None) -> dict:
        """
        Propose un fichier à un correspondant.

        Le fichier n'est pas envoyé d'emblée : un manifeste part d'abord, décrivant
        nom, taille, type et — pour une image — une vignette. Le destinataire
        décide ensuite. Ce préalable évite qu'un correspondant impose des
        mégaoctets sans avertissement, et permet de refuser un exécutable avant
        qu'il ne soit sur le disque.

        Le transfert emprunte ensuite le protocole ordinaire : chiffrement de
        bout en bout et routage en oignon compris. IPFS n'est plus nécessaire.
        """
        peer = self.registry.resolve(ref)
        if peer is None:
            raise PeerNotFoundError(f"Pair introuvable : {ref}")
        if peer.blocked:
            raise KernelError(f"Le pair {peer.label} est bloqué localement.")

        try:
            manifest = FileManifest.from_file(Path(path))
        except TransferError as exc:
            raise KernelError(str(exc)) from exc

        manifest.groupe_id = groupe_id
        if nature:                       # message vocal ou vidéo dans un groupe (17.12)
            manifest.nature, manifest.duree_s = nature, duree_s
            if vignette:
                manifest.thumbnail = vignette
        if groupe_id:
            _, manifest.groupe_preuve = self.groups.encrypt_for_group(
                groupe_id, manifest.transfer_id.encode("utf-8"))
        transfer = self.transfers.offer(manifest, peer.peer_id, "out")
        transfer.path = Path(path)

        payload = self.sceller_pour(peer.peer_id, manifest.to_bytes(), b"fichier")
        msg = Message.create(self.identity.peer_id, peer.peer_id, payload,
                             MessageType.FILE)
        # Un fichier de groupe ne laisse pas de trace dans la conversation
        # personnelle : send_file_to_group en inscrit une seule, dans le groupe.
        resultat = await self._dispatch(
            peer, msg, f"[fichier] {manifest.summary()}",
            enregistrer=groupe_id is None)
        resultat.update({"transfer_id": manifest.transfer_id,
                         "manifest": manifest, "fragments": manifest.chunk_count})
        return resultat

    async def envoyer_message_media(self, ref: str, chemin: Path, nature: str) -> dict:
        """
        Envoie un message vocal (« vocal »), vidéo (« video ») ou laissé après
        un appel sans réponse (« repondeur »). Il voyage comme un fichier,
        chiffré de bout en bout, et s'affiche comme un message à écouter.
        """
        from ..media import messages_media

        if nature not in ("vocal", "video", "repondeur"):
            raise KernelError(f"Nature de message inconnue : {nature}")
        peer = self.registry.resolve(ref)
        if peer is None:
            raise PeerNotFoundError(f"Pair introuvable : {ref}")
        if peer.blocked:
            raise KernelError(f"Le pair {peer.label} est bloqué localement.")
        chemin = Path(chemin)
        try:
            manifest = FileManifest.from_file(chemin)
        except TransferError as exc:
            raise KernelError(str(exc)) from exc
        manifest.nature = nature
        manifest.duree_s = messages_media.duree(chemin)
        if nature == "video":
            manifest.thumbnail = messages_media.vignette(chemin)
        transfer = self.transfers.offer(manifest, peer.peer_id, "out")
        transfer.path = chemin
        payload = self.sceller_pour(peer.peer_id, manifest.to_bytes(), b"fichier")
        msg = Message.create(self.identity.peer_id, peer.peer_id, payload, MessageType.FILE)
        libelle = {"vocal": "message vocal", "video": "message vidéo",
                   "repondeur": "message laissé après un appel"}[nature]
        resultat = await self._dispatch(
            peer, msg, f"[{libelle}] {messages_media.format_duree(manifest.duree_s)}",
            nature=nature)
        resultat.update({"transfer_id": manifest.transfer_id, "manifest": manifest})
        return resultat

    async def envoyer_message_media_groupe(self, ref_groupe: str, chemin: Path, nature: str) -> dict:
        """
        Message vocal ou vidéo dans un groupe (rapport du 06/11 : « je n'arrive
        pas à envoyer de message vocal dans un groupe ») : proposé à chaque
        membre comme un fichier de groupe, affiché comme un message à écouter.
        """
        from ..media import messages_media
        if nature not in ("vocal", "video"):
            raise KernelError(f"Nature de message inconnue : {nature}")
        chemin = Path(chemin)
        return await self.send_file_to_group(
            ref_groupe, chemin, nature=nature, duree_s=messages_media.duree(chemin),
            vignette=messages_media.vignette(chemin) if nature == "video" else None)

    async def send_file_to_group(self, ref_groupe: str, path: Path, nature: str = "",
                                 duree_s: float = 0.0, vignette: bytes | None = None) -> dict:
        """
        Joint un fichier dans un groupe : il est proposé à chaque membre, et
        apparaît chez chacun DANS le groupe — non dans la conversation
        personnelle avec l'expéditeur.

        Chaque membre reçoit sa propre proposition, avec sa clé et son
        acceptation : le mécanisme éprouvé entre deux correspondants. Le
        manifeste porte l'identifiant du groupe ; une seule trace est inscrite
        dans l'historique du groupe, quel que soit le nombre de membres.
        """
        groupe = self.groups.get(ref_groupe)
        if groupe is None:
            raise KernelError(f"Groupe introuvable : {ref_groupe}")
        membres = [m for m in groupe.members if m != self.identity.peer_id]
        if not membres:
            raise KernelError("Ce groupe n'a encore aucun autre membre.")

        proposes, echecs, manifeste = [], [], None
        for membre in membres:
            pair = self.registry.get(membre)
            nom = pair.label if pair else membre[:12] + "…"
            try:
                resultat = await self.send_file(membre, Path(path),
                                                groupe_id=groupe.group_id, nature=nature,
                                                duree_s=duree_s, vignette=vignette)
                manifeste = resultat["manifest"]
                proposes.append(nom)
            except KernelError as erreur:
                echecs.append((nom, str(erreur)))

        if manifeste is not None:
            if nature:
                from ..media import messages_media
                libelle = {"vocal": "message vocal", "video": "message vidéo"}[nature]
                contenu = f"[{libelle}] {messages_media.format_duree(duree_s)}"
            else:
                contenu = f"[fichier] {manifeste.summary()}"
            self.messages.save(
                message_id=f"gf-{manifeste.transfer_id}", peer_id=self.identity.peer_id,
                group_id=groupe.group_id, direction="out", msg_type="file",
                content=contenu, delivered=True, nature=nature)
        return {"groupe": groupe.name, "proposes": proposes, "echecs": echecs,
                "manifest": manifeste}

    async def _send_chunks(self, transfer, indices: list[int] | None = None) -> int:
        """
        Émet les fragments d'un transfert accepté.

        Une courte pause sépare les fragments : les envoyer d'un trait
        saturerait le quota de débit du destinataire, et notre propre protection
        anti-inondation ferait rejeter notre transfert par le correspondant.
        """
        peer = self.registry.get(transfer.peer_id)
        if peer is None or not peer.endpoint:
            return 0
        manifest = transfer.manifest
        envoyes = 0

        for index in (indices if indices is not None else range(manifest.chunk_count)):
            brut = read_chunk(transfer.path, index, manifest.chunk_size)
            if not brut:
                break
            corps = cbor2.dumps({
                "tid": manifest.transfer_id, "i": index,
                "d": encrypt_chunk(brut, manifest.key, index),
            }, canonical=True)
            payload = ECCrypto.encrypt_for(corps, curve_public_key(peer.peer_id))
            msg = Message.create(self.identity.peer_id, peer.peer_id, payload,
                                 MessageType.FILE_CHUNK, ttl=1800)
            await self.security.preparer(msg, self.identity.signing_key, allegee=True)
            if await self.transport.send(peer.endpoint, msg.to_bytes()):
                envoyes += 1
                transfer.received.add(index)
                transfer.last_activity = time.time()
            await asyncio.sleep(0.004)
            if envoyes % 25 == 0:
                self.bus.emit("transfer.progress", transfer=transfer)

        if indices is None:
            transfer.state = COMPLET if envoyes == manifest.chunk_count else transfer.state
        self.transfers._persist(transfer)
        self.bus.emit("transfer.finished", transfer=transfer)
        return envoyes

    def _reprendre_transferts(self, peer_id: str) -> int:
        """Relance la réception des fichiers inachevés venant de ce correspondant."""
        repris = 0
        for transfert in self.transfers.all():
            if (transfert.peer_id == peer_id and transfert.direction == "in"
                    and transfert.state == "accepté"
                    and transfert.transfer_id not in self._relances_actives):
                self._relances_actives.add(transfert.transfer_id)
                tache = asyncio.ensure_future(self._relancer_transfert(transfert.transfer_id))
                tache.add_done_callback(
                    lambda _t, tid=transfert.transfer_id: self._relances_actives.discard(tid))
                self._tasks.append(tache)
                repris += 1
        return repris

    # ================================================ resynchronisation du cliquet (17.11)
    #
    # Rapport de l'auteur : « J'ai supprimé un nœud et je l'ai reconnecté. Quand
    # j'envoie un message, il est rejeté car indéchiffrable. » L'effacement
    # oublie NOTRE session à cliquet ; le correspondant garde la sienne et
    # continue de chiffrer avec — plus rien n'est lisible, indéfiniment.
    # Le récepteur qui échoue envoie une demande signée, avec les identifiants
    # des messages illisibles ; les deux côtés oublient leur session ; l'émetteur
    # réémet ces messages, rechiffrés dans une session neuve.

    def _demander_resynchro(self, peer, message_id: str | None = None) -> None:
        en_attente = self.__dict__.setdefault("_resynchro_ids", {})
        ids = en_attente.setdefault(peer.peer_id, [])
        if message_id and message_id not in ids:
            ids.append(message_id)
        planifiees = self.__dict__.setdefault("_resynchro_planifiee", set())
        if peer.peer_id in planifiees:
            return
        planifiees.add(peer.peer_id)
        try:
            asyncio.get_running_loop().call_later(
                0.4, lambda: asyncio.ensure_future(self._envoyer_resynchro(peer)))
        except RuntimeError:
            planifiees.discard(peer.peer_id)

    async def _envoyer_resynchro(self, peer) -> None:
        self.__dict__.setdefault("_resynchro_planifiee", set()).discard(peer.peer_id)
        derniere = self.__dict__.setdefault("_resynchro_derniere", {})
        if time.time() - derniere.get(peer.peer_id, 0.0) < 5.0:
            # Trames encore en route depuis l'ancienne session : une seule
            # demande par rafale ; les identifiants suivants partiront ensuite.
            asyncio.get_running_loop().call_later(
                5.0, lambda: asyncio.ensure_future(self._envoyer_resynchro(peer)))
            self.__dict__["_resynchro_planifiee"].add(peer.peer_id)
            return
        ids = self.__dict__.get("_resynchro_ids", {}).pop(peer.peer_id, [])
        derniere[peer.peer_id] = time.time()
        self.ratchets.oublier(peer.peer_id)
        corps = cbor2.dumps({"ids": ids[-100:], "t": int(time.time())}, canonical=True)
        msg = Message.create(self.identity.peer_id, peer.peer_id, corps, MessageType.CLIQUET_RAZ)
        await self.security.preparer(msg, self.identity.signing_key)
        with contextlib.suppress(Exception):
            if peer.endpoint:
                await self.transport.send(peer.endpoint, msg.to_bytes())
        with contextlib.suppress(Exception):
            self.noter_acces("resynchronisation du chiffrement demandée", peer.peer_id)
        self.bus.emit("cliquet.resynchro", peer=peer, demandee=True, renvoyes=0)

    async def _sur_resynchro(self, peer, msg) -> None:
        """Le correspondant ne lit plus nos messages : session neuve, et réémission."""
        if not peer.authenticated:
            return
        # Pas plus d'une remise à zéro toutes les 10 s par correspondant : une
        # demande répétée ne doit pas faire tourner les sessions en boucle.
        dernieres = self.__dict__.setdefault("_resynchros_recues", {})
        if time.monotonic() - dernieres.get(peer.peer_id, -1e9) < 10:
            return
        dernieres[peer.peer_id] = time.monotonic()
        try:
            corps = cbor2.loads(msg.payload)
            ids = [str(i) for i in (corps.get("ids") or []) if isinstance(i, str)][:100]
        except Exception:
            return
        self.ratchets.oublier(peer.peer_id)
        renvoyes = 0
        for ancien in ids:
            stocke = self.messages.find(ancien)
            if stocke is None or stocke.direction != "out" or stocke.peer_id != peer.peer_id \
                    or stocke.msg_type != "text":
                continue
            duree = max(0, stocke.expire_a - int(time.time())) if stocke.expire_a else 0
            clair = (TEXTE_V2 + cbor2.dumps({"t": stocke.content, "e": duree}, canonical=True)
                     if duree > 0 else stocke.content.encode("utf-8"))
            neuf = Message.create(self.identity.peer_id, peer.peer_id,
                                  self.sceller_pour(peer.peer_id, clair, b"texte"), MessageType.TEXT)
            await self.security.preparer(neuf, self.identity.signing_key)
            self.messages.changer_identifiant(ancien, neuf.message_id)
            with contextlib.suppress(Exception):
                self.offline.remove(ancien)
            if peer.endpoint and await self.transport.send(peer.endpoint, neuf.to_bytes()):
                self.messages.mark_delivered(neuf.message_id)
                renvoyes += 1
        with contextlib.suppress(Exception):
            self.noter_acces(f"resynchronisation du chiffrement ({renvoyes} message(s) réémis)",
                             peer.peer_id)
        self.bus.emit("cliquet.resynchro", peer=peer, demandee=False, renvoyes=renvoyes)

    async def synchroniser(self, ref: str) -> dict:
        """
        Remet un correspondant à jour : authentification si besoin, messages
        en attente renvoyés, fichiers interrompus repris, présence mesurée.
        """
        peer = self.registry.resolve(ref)
        if peer is None:
            raise PeerNotFoundError(f"Pair introuvable : {ref}")
        if not peer.authenticated:
            with contextlib.suppress(Exception):
                await self._reauthentifier(peer)
        renvoyes = await self.flush_offline(peer.peer_id)
        repris = self._reprendre_transferts(peer.peer_id)
        latence = None
        with contextlib.suppress(Exception):
            latence = await self.ping(peer.peer_id)
        return {"authentifie": peer.authenticated, "messages_renvoyes": renvoyes,
                "transferts_repris": repris, "latence_ms": latence}

    async def _relancer_transfert(self, transfer_id: str) -> None:
        """
        Réclame périodiquement les fragments manquants, jusqu'à complétude.

        Le transfert n'a aucun accusé de réception fragment par fragment : sans
        cette relance, tout fragment écarté en chemin manquait définitivement.
        """
        silence_avant_relance = 2.0
        for _ in range(600):                      # au plus dix minutes
            await asyncio.sleep(1.0)
            transfer = self.transfers.get(transfer_id)
            if transfer is None or transfer.direction != "in":
                return
            if transfer.state == COMPLET or len(transfer.received) >= \
                    transfer.manifest.chunk_count:
                return
            if time.time() - transfer.last_activity < silence_avant_relance:
                continue
            manquants = [i for i in range(transfer.manifest.chunk_count)
                         if i not in transfer.received][:500]
            if not manquants:
                return
            peer = self.registry.get(transfer.peer_id)
            if peer is None or not peer.endpoint:
                return
            corps = cbor2.dumps({"tid": transfer_id, "ok": True,
                                 "manquants": manquants}, canonical=True)
            payload = ECCrypto.encrypt_for(corps, curve_public_key(peer.peer_id))
            msg = Message.create(self.identity.peer_id, peer.peer_id, payload,
                                 MessageType.FILE_REPLY)
            await self.security.preparer(msg, self.identity.signing_key)
            await self.transport.send(peer.endpoint, msg.to_bytes())
            transfer.last_activity = time.time()

    async def respond_to_offer(self, transfer_id: str, accept: bool) -> dict:
        """Accepte ou refuse une offre de fichier et prévient l'expéditeur."""
        transfer = self.transfers.get(transfer_id)
        if transfer is None:
            raise KernelError(f"Transfert inconnu : {transfer_id}")
        peer = self.registry.get(transfer.peer_id)

        if accept:
            self.transfers.accept(transfer.transfer_id)
            # Veille de relance : réclame ce qui n'arrive pas.
            self._reprendre_transferts(transfer.peer_id)
        else:
            self.transfers.reject(transfer.transfer_id)

        if peer is not None and peer.endpoint:
            corps = cbor2.dumps({"tid": transfer.transfer_id, "ok": accept},
                                canonical=True)
            payload = ECCrypto.encrypt_for(corps, curve_public_key(peer.peer_id))
            msg = Message.create(self.identity.peer_id, peer.peer_id, payload,
                                 MessageType.FILE_REPLY)
            await self.security.preparer(msg, self.identity.signing_key)
            await self.transport.send(peer.endpoint, msg.to_bytes())

        return {"transfer": transfer, "accepted": accept}

    async def send_group(self, ref: str, text: str) -> dict:
        """Chiffre une fois pour le groupe et diffuse à chaque membre actif."""
        group, ciphertext = self.groups.encrypt_for_group(ref, text.encode("utf-8"))
        delivered, queued = 0, 0
        for member in group.members:
            if member == self.identity.peer_id:
                continue
            peer = self.registry.get(member)
            if peer is None or peer.blocked:
                continue
            msg = Message.create(self.identity.peer_id, member, ciphertext,
                                 MessageType.GROUP, group_id=group.group_id)
            await self.security.preparer(msg, self.identity.signing_key)
            if peer.endpoint and await self.transport.send(peer.endpoint, msg.to_bytes()):
                delivered += 1
            else:
                queued += 1
        self.messages.save(message_id=f"g-{int(time.time()*1000)}-{group.group_id}",
                           peer_id=self.identity.peer_id, group_id=group.group_id,
                           direction="out", msg_type="group", content=text, delivered=True)
        self.stats["envoyés"] += delivered
        return {"group": group.name, "delivered": delivered, "queued": queued,
                "members": len(group.members)}

    async def _raw_send(self, endpoint: str, data: bytes) -> bool:
        """Émission directe, sans brassage : c'est le puits du brasseur."""
        if self.transport is None:
            return False
        return await self.transport.send(endpoint, data)

    async def _emit_cover(self) -> None:
        """
        Émet une cellule de couverture vers un pair choisi au hasard.

        Sans elle, le seul fait qu'un nœud émette révèle qu'il communique. La
        cellule est indistinguable d'un relais réel : même type, même taille,
        contenu aléatoire.
        """
        from ..anonymity.padding import CELL_SIZE

        # Jamais par la radio LoRa : une cellule de couverture y prendrait des
        # dizaines de secondes d'antenne (17.15).
        candidats = [p for p in self.registry.alive()
                     if p.endpoint and not p.endpoint.startswith("lora://")]
        if not candidats:
            return
        import random
        cible = random.choice(candidats)
        msg = Message.create(self.identity.peer_id, cible.peer_id,
                             Mixer.cover_payload(CELL_SIZE), MessageType.COVER, ttl=60)
        await self.security.preparer(msg, self.identity.signing_key)
        await self._raw_send(cible.endpoint, msg.to_bytes())

    def can_relay(self, sender_id: str) -> bool:
        """
        Décide si nous acceptons de relayer pour ce pair.

        Trois politiques. « off » refuse tout — le nœud reste utilisateur du
        réseau sans en être un maillon. « contacts » n'accepte que les pairs
        enregistrés, ce qui borne l'usage de notre bande passante. « open »
        accepte tout le monde, ce qui renforce l'anonymat collectif mais expose
        à servir de relais à des inconnus.
        """
        if self.relay_policy == "off":
            return False
        peer = self.registry.get(sender_id)
        if peer is not None and peer.blocked:
            return False
        if self.relay_policy == "contacts":
            return peer is not None and (peer.alias is not None or peer.trusted
                                         or peer.authenticated)
        return True

    async def send_onion(self, peer, raw_message: bytes) -> dict:
        """
        Achemine une enveloppe déjà chiffrée par un chemin de relais.

        Le message reste chiffré de bout en bout pour son destinataire : la
        couche d'oignon ne remplace pas le chiffrement, elle dissimule le
        chemin. Aucun relais ne peut lire le contenu, et aucun ne connaît
        simultanément l'origine et la destination.
        """
        chemin = select_path(
            self.registry, self.identity.peer_id, peer.peer_id, self.hops,
            require_authenticated=self.config.get(
                "anonymity.require_authenticated_relays", True))

        premier_id, cellule = onion_build(raw_message, chemin, peer.peer_id)
        premier = self.registry.get(premier_id)
        if premier is None or not premier.endpoint:
            raise KernelError("Premier relais devenu injoignable.")

        enveloppe = Message.create(self.identity.peer_id, premier_id, cellule,
                                   MessageType.RELAY, ttl=300)
        await self.security.preparer(enveloppe, self.identity.signing_key)
        remis = await self.mixer.send(premier.endpoint, enveloppe.to_bytes())
        if remis:
            self.anon_stats["oignons_émis"] += 1
        return {"delivered": remis, "path": chemin}

    async def _forward_cell(self, msg: Message, sender_id: str) -> None:
        """
        Épluche une couche et transmet la cellule au saut suivant.

        Un relais ne conserve aucune trace du couple (prédécesseur, successeur) :
        la journalisation d'une telle association reconstituerait précisément ce
        que le routage en oignon cherche à disperser.
        """
        if not self.can_relay(sender_id):
            self.anon_stats["relais_refusés"] += 1
            return
        if not self._relay_bucket.allow(sender_id):
            self.anon_stats["relais_refusés"] += 1
            return

        try:
            suivant_id, final, contenu = onion_peel(msg.payload, self.identity.private_key)
        except OnionError:
            self._reject("DECRYPT_FAIL", sender_id, "", -2.0)
            return
        if suivant_id in (self.identity.peer_id, sender_id):
            self.anon_stats["relais_refusés"] += 1   # boucle : chemin fautif ou hostile
            return

        suivant = self.registry.get(suivant_id)
        if suivant is None or not suivant.endpoint or suivant.blocked:
            return   # saut suivant inconnu : la cellule est abandonnée en silence

        if final:
            # Dernier relais : le contenu est l'enveloppe destinée au correspondant.
            await self.mixer.send(suivant.endpoint, contenu)
        else:
            relais = Message.create(self.identity.peer_id, suivant_id,
                                    forward_cell(contenu), MessageType.RELAY, ttl=300)
            await self.security.preparer(relais, self.identity.signing_key)
            await self.mixer.send(suivant.endpoint, relais.to_bytes())
        self.anon_stats["cellules_relayées"] += 1

    async def _dispatch(self, peer, msg: Message, plaintext: str,
                        enregistrer: bool = True, expire_a: int = 0, nature: str = "") -> dict:
        """Signe, émet, et bascule en file hors-ligne si le pair est injoignable."""
        await self.security.preparer(msg, self.identity.signing_key)
        raw = msg.to_bytes()

        sent = False
        via = "direct"
        from ..network.proximite import est_proche
        # Un voisin de proximité (Bluetooth, radio) n'est joignable que par son
        # lien : un chemin en oignon par Internet ne peut pas l'atteindre (17.15).
        if self.anonymity_enabled and len(raw) <= max_payload(self.hops) \
                and not est_proche(peer.endpoint):
            try:
                resultat = await self.send_onion(peer, raw)
                sent, via = resultat["delivered"], f"oignon/{len(resultat['path'])} sauts"
            except (OnionError, KernelError):
                # Chemin indisponible : on retombe sur l'envoi direct plutôt que
                # de perdre le message, et l'appelant en est informé.
                via = "direct (chemin d'anonymat indisponible)"

        confie_au_maillage = False
        if not sent and peer.endpoint:
            sent = await self.transport.send(peer.endpoint, raw)
            if sent and peer.endpoint.startswith("maille://"):
                # Adresse « par le maillage » : la trame est confiée, pas remise.
                sent, confie_au_maillage, via = False, True, "maillage (en route)"
                self._dernier_maillage[msg.message_id] = time.monotonic()
        if not sent and peer.onion_address:
            sent = await self.transport.send(peer.onion_address, raw)
        if not sent and not confie_au_maillage and self.maillage is not None and self.maillage.actif \
                and not (peer.endpoint or "").startswith("maille://"):
            # Injoignable par Internet : confié aux voisins, de proche en proche.
            # Confié n'est pas remis (17.13) : le message reste aussi dans la
            # file d'attente, et il ne sera « ✓ remis » qu'à l'accusé du
            # destinataire — sans quoi un message perdu dans le maillage
            # s'affichait remis, et n'était jamais renvoyé.
            confie_au_maillage = await self.maillage.emettre(peer.peer_id, raw)
            if confie_au_maillage:
                via = "maillage (en route)"
                self._dernier_maillage[msg.message_id] = time.monotonic()

        cid = None
        if not sent:
            brut_differe = None
            if self.offline.ipfs.available:
                # Copie pour la boîte différée (IPFS) : même identifiant, même
                # contenu chiffré, mais une durée de vie à la mesure du dépôt
                # (7 jours) — sans quoi elle expirait au bout d'une heure.
                copie = Message.create(self.identity.peer_id, peer.peer_id, msg.payload,
                                       msg.header.msg_type, group_id=msg.header.group_id,
                                       ttl=self.offline.ttl)
                copie.header.message_id = msg.message_id
                await self.security.preparer(copie, self.identity.signing_key)
                brut_differe = copie.to_bytes()
            cid = await self.offline.enqueue(peer.peer_id, msg, brut_differe=brut_differe)
            announcement = self.offline.announcement(peer.peer_id)
            if announcement:
                from ...services.rendezvous import inbox_key
                await self.dht.put_inbox(inbox_key(self.identity, peer.peer_id),
                                         announcement)
            self.stats["différés"] += 1
        else:
            self.stats["envoyés"] += 1
            if via != "maillage":
                peer.touch()

        if enregistrer:
            self.messages.save(message_id=msg.message_id, peer_id=peer.peer_id,
                               direction="out", msg_type=msg.msg_type.value,
                               content=plaintext, delivered=sent, ipfs_cid=cid,
                               expire_a=expire_a, nature=nature)
        self.last_peer = peer.peer_id
        return {"message_id": msg.message_id, "delivered": sent, "cid": cid,
                "peer": peer.label, "via": via, "maillage": confie_au_maillage}

    # ================================================================ réception

    async def handle_raw(self, raw: bytes, origin: str,
                         canal: str | None = None) -> None:
        """
        Point d'entrée unique des trames entrantes.

        L'ordre des contrôles est celui du dossier §21.2 : du moins coûteux au
        plus coûteux, de sorte qu'une inondation soit arrêtée avant d'imposer le
        moindre calcul cryptographique.
        """
        if not self.security.check_size(raw):
            self._reject("SIZE_EXCEEDED", None, origin)
            return
        try:
            msg = Message.from_bytes(raw)
        except Exception:
            self._reject("MALFORMED", None, origin)
            return

        # --- contrôles publics, avant toute opération cryptographique
        code = self.security.check_public(
            msg, origin, allegee_admise=self._connexion_attendue(origin, canal))
        if code:
            self._reject(code, None, origin)
            return

        # --- levée du sceau : l'expéditeur n'est connu qu'à partir d'ici
        if not msg.ouverte:
            try:
                msg.unseal(self.identity.private_key)
            except Exception:
                # Message destiné à un autre, ou forgé. Le compter par origine
                # plutôt que par expéditeur : celui-ci est précisément inconnu.
                self._reject("NOT_FOR_US", None, origin)
                return

        sender = msg.header.sender

        # 1. La signature d'abord. Avant elle, l'expéditeur déclaré n'est
        #    qu'une prétention : deux messages forgés au nom d'Alice suffisaient
        #    à la faire BANNIR, la sanction d'une fausse signature (−5) étant
        #    imputée au nom écrit dans le message. Un faux ne coûte désormais
        #    rien à personne — sinon à son origine, par le quota.
        if not self.validator.signature_valide(msg):
            self._reject("BAD_SIGNATURE", None, origin)
            return

        # 2. Contrôles nominatifs, l'expéditeur étant désormais prouvé.
        sollicitee = self._trame_sollicitee(sender, msg)
        code = self.security.check_inbound(sender, msg, sollicitee=sollicitee)
        if code:
            self._reject(code, sender, origin)
            return

        # 3. Le reste de la validation. Un rejeu n'est jamais imputé au
        #    signataire : n'importe qui ayant capté la trame peut la renvoyer.
        #    Une trame portée par le maillage peut arriver en retard (17.13) :
        #    jusqu'à sa durée de vie, mais son identifiant est alors retenu dans
        #    la base, pour qu'un rejeu ultérieur — même après redémarrage —
        #    soit reconnu.
        tardive = (origin or "").startswith("maille:") and \
            int(time.time()) - msg.header.timestamp > self.validator.max_clock_drift
        if tardive and self._deja_vu_tardif(msg.header.message_id):
            self._reject("REPLAY", None, origin, 0.0)
            await self._reaccuser(sender, msg)
            return
        retard = min(int(msg.header.ttl), 3600) if (origin or "").startswith("maille:") else 0
        result = self.validator.validate(msg, retard_admis=retard)
        if not result and result.code == "REPLAY":
            await self._reaccuser(sender, msg)
        if result and tardive:
            self._retenir_tardif(msg)
        if result and msg.header.msg_type in (MessageType.TEXT, MessageType.FILE):
            # Message réémis (même identifiant, enveloppe neuve) dont nous
            # avons déjà l'original : on ré-accuse, on ne l'affiche pas deux fois.
            deja = self.messages.find(msg.header.message_id) if self.messages else None
            if deja is not None and deja.peer_id == sender and deja.direction == "in":
                await self._reaccuser(sender, msg)
                return
        if not result:
            imputable = result.code not in ("REPLAY", "BAD_SIGNATURE")
            self._reject(result.code, sender if imputable else None, origin,
                         result.reputation_delta if imputable else 0.0)
            return

        self.security.record_acceptance(sender)
        if sollicitee:
            self.security.rendre_origine(origin)
        # L'adresse annoncée par l'émetteur prime sur l'origine de la
        # connexion : celle-ci désigne un port éphémère inutilisable en retour.
        retour = self._adresse_de_retour(origin, msg.header.advertised_endpoint,
                                         canal)
        if (origin or "").startswith("maille:"):
            # Arrivé de proche en proche : la réponse repartira par le maillage,
            # sauf si l'émetteur annonce une adresse que l'on peut joindre.
            from ..network.proximite import adresse_maille
            retour = adresse_maille(sender)
        elif self.maillage is not None and (origin or "").startswith(("bt://", "sim://")):
            self.maillage.noter_voisin(sender, origin)
        # Partage par lien : les pairs de l'essaim sont souvent des inconnus.
        # Ils ne sont pas inscrits parmi les correspondants — ils n'y ont pas
        # leur place, et l'on ne veut pas les y voir apparaître.
        if msg.header.msg_type is MessageType.PARTAGE:
            if canal and retour and hasattr(self.transport, "associer_retour"):
                self.transport.associer_retour(retour, canal)
            if self.essaim is not None:
                try:
                    corps = cbor2.loads(msg.payload)
                except Exception:
                    self._reject("MALFORMED", sender, origin, -1.0)
                    return
                try:
                    await self.essaim.recevoir(sender, retour, corps, canal)
                except Exception as exc:
                    from ..erreurs import signaler
                    signaler("traitement d'un message de partage", exc)
            return

        # Adresse cachée : inscriptions, trames à faire suivre, passages d'appel.
        # Comme le partage, ces échanges n'inscrivent personne parmi les
        # correspondants (un serveur relais en verrait défiler des centaines).
        if msg.header.msg_type is MessageType.RELAIS:
            await self._sur_relais(sender, msg, retour, canal)
            return
        if msg.header.msg_type is MessageType.MAILLE:
            await self._sur_maille(sender, msg, origin, retour)
            return
        if not self.liste_blanche_admet(sender, msg.header.msg_type):
            self._reject("LISTE_BLANCHE", sender, origin, 0.0)
            self.noter_acces("refusé (liste blanche)", sender, retour)
            return

        # Notre relais se ré-authentifie : il a redémarré et a perdu les
        # inscriptions — on se réinscrit sans attendre le tour suivant.
        client = getattr(self, "client_relais", None)
        if (client is not None and client.relais and client.relais[0] == sender
                and msg.header.msg_type is MessageType.HANDSHAKE_INIT):
            self._tasks.append(asyncio.create_task(self.activer_relais()))

        # Le registre refuse de lui-même d'écraser une adresse vivante.
        peer = self.registry.add(sender, endpoint=retour, source="entrant")
        peer.touch()

        # Canal de retour : la connexion que ce pair a ouverte vers nous servira
        # à lui répondre. L'association n'a lieu qu'ici, APRÈS vérification de
        # la signature — on ne répond par un canal qu'à celui qui l'a ouvert.
        if canal and peer.endpoint and hasattr(self.transport, "associer_retour"):
            self.transport.associer_retour(peer.endpoint, canal)

        # Un pair qui vient de nous écrire est joignable : ses messages en
        # attente repartent immédiatement, sans attendre le tour de
        # maintenance suivant (60 secondes par défaut).
        if self._file_en_attente(peer.peer_id):
            tache = asyncio.create_task(self.flush_offline(peer.peer_id))
            self._tasks.append(tache)
        # Synchronisation : un correspondant de retour reprend aussi les
        # fichiers interrompus (par un redémarrage, une coupure).
        if peer.peer_id not in self._relances_actives:
            self._reprendre_transferts(peer.peer_id)
        self.stats["reçus"] += 1

        try:
            await self._route(msg, peer)
        except Exception as exc:
            # Erreur de NOTRE code, non du correspondant. Elle était étiquetée
            # « échec de déchiffrement » et coûtait 5 points de réputation au
            # correspondant : trois bugs, et il était banni — toutes ses
            # trames suivantes rejetées en silence. Elle est désormais
            # consignée, affichée, et ne sanctionne personne.
            from ..erreurs import signaler
            signaler(f"routage d'un message {msg.header.msg_type.value} "
                     f"de {peer.label}", exc)
            self._reject("ERREUR_INTERNE", sender, origin, 0.0)

    async def _route(self, msg: Message, peer) -> None:
        """Aiguille un message validé vers son traitement applicatif."""
        kind = msg.header.msg_type

        if kind is MessageType.TEXT:
            try:
                clair = self.ouvrir_de(peer.peer_id, msg.payload, b"texte")
            except (DecryptionError, RatchetError):
                # Signature valide, déchiffrement impossible : presque toujours des
                # sessions à cliquet désaccordées (correspondant supprimé puis
                # rajouté, sauvegarde restaurée). On demande une resynchronisation
                # au lieu de pénaliser — un ami finissait banni (17.11).
                self._reject("DECRYPT_FAIL", peer.peer_id, "", 0.0)
                self._demander_resynchro(peer, msg.message_id)
                return
            duree = 0
            if clair.startswith(TEXTE_V2):
                try:
                    corps = cbor2.loads(clair[len(TEXTE_V2):])
                    text = str(corps.get("t", ""))[:65536]
                    duree = max(0, min(int(corps.get("e", 0) or 0), 30 * 86400))
                    reglage = corps.get("cfg")
                except Exception:
                    self._reject("MALFORMED", peer.peer_id, "", -1.0)
                    return
                if isinstance(reglage, dict) and "eph" in reglage:
                    # Le correspondant a changé la durée de vie de SES messages.
                    # Rapport du 06/11 : on l'adoptait, si bien que chacun
                    # pouvait désactiver les messages éphémères de l'autre.
                    # Chacun règle désormais les siens : notre réglage reste
                    # le nôtre, on note seulement le sien dans le fil.
                    secondes = max(0, min(int(reglage.get("eph") or 0), 30 * 86400))
                    peer.ephemere_distant_s = secondes
                    self.messages.save(
                        message_id=msg.message_id, peer_id=peer.peer_id, direction="in",
                        msg_type="notice", content=f"[éphémère] {libelle_duree(secondes)}",
                        timestamp=msg.header.timestamp, delivered=True)
                    await self._ack(peer, msg.message_id)
                    self.bus.emit("conversation.ephemere", peer=peer, secondes=secondes,
                                  par_moi=False)
                    return
            else:
                text = clair.decode("utf-8")
            self.messages.save(message_id=msg.message_id, peer_id=peer.peer_id,
                               direction="in", msg_type="text", content=text,
                               timestamp=msg.header.timestamp, delivered=True,
                               expire_a=int(time.time()) + duree if duree else 0)
            self.last_peer = peer.peer_id
            await self._ack(peer, msg.message_id)
            if getattr(peer, "etat", "") == "archive":
                # Un correspondant archivé qui écrit revient dans la liste.
                self.donnees.desarchiver(peer.peer_id)
            self.bus.emit("message.received", peer=peer, text=text, message=msg)

        elif kind is MessageType.FILE:
            try:
                manifest = FileManifest.from_bytes(
                    self.ouvrir_de(peer.peer_id, msg.payload, b"fichier"))
            except (DecryptionError, RatchetError):
                self._reject("DECRYPT_FAIL", peer.peer_id, "", 0.0)
                self._demander_resynchro(peer, msg.message_id)
                return
            except TransferError:
                self._reject("MALFORMED", peer.peer_id, "", -1.0)
                return

            # Fichier joint dans un groupe : il n'y est rangé que si le groupe
            # existe ici ET que l'expéditeur en est membre — sans quoi
            # n'importe qui pourrait faire apparaître un fichier dans nos
            # groupes. Sinon, il reste un envoi personnel.
            groupe = None
            if manifest.groupe_id:
                groupe = self._verifier_preuve_groupe(peer, manifest)
                if groupe is None:
                    manifest.groupe_id = None
            transfer = self.transfers.offer(manifest, peer.peer_id, "in")
            from ..media.messages_media import TAILLE_MAX_AUTO, format_duree
            if manifest.nature:
                libelle = {"vocal": "message vocal", "video": "message vidéo",
                           "repondeur": "message laissé après un appel"}[manifest.nature]
                contenu = f"[{libelle}] {format_duree(manifest.duree_s)}"
            else:
                contenu = f"[fichier] {manifest.summary()}"
            self.messages.save(message_id=msg.message_id, peer_id=peer.peer_id,
                               group_id=groupe.group_id if groupe else None,
                               direction="in", msg_type="file", content=contenu,
                               timestamp=msg.header.timestamp, delivered=True,
                               nature=manifest.nature)
            await self._ack(peer, msg.message_id)

            # Un message vocal ou vidéo d'un correspondant connu et authentifié
            # s'écoute comme un message : il est accepté d'office (taille bornée).
            message_media = bool(manifest.nature and peer.authenticated and self._est_connu(peer)
                                 and not manifest.dangerous and manifest.size <= TAILLE_MAX_AUTO)
            if message_media or (self.config.get("transfers.acceptation_automatique", True)
                                 and self.transfers.should_auto_accept(transfer, peer)):
                await self.respond_to_offer(transfer.transfer_id, True)
                self.bus.emit("transfer.accepted", peer=peer, transfer=transfer,
                              automatique=True)
            else:
                self.bus.emit("transfer.offered", peer=peer, transfer=transfer)

        elif kind is MessageType.FILE_REPLY:
            try:
                corps = cbor2.loads(
                    ECCrypto(self.identity.private_key).decrypt(msg.payload))
            except Exception:
                self._reject("DECRYPT_FAIL", peer.peer_id, "", -5.0)
                return
            transfer = self.transfers.get(str(corps.get("tid", "")))
            if transfer is None or transfer.direction != "out":
                return
            if transfer.peer_id != peer.peer_id:
                return   # réponse émise par un tiers : ignorée
            manquants = corps.get("manquants")
            if isinstance(manquants, list) and manquants:
                # Réémission : le destinataire réclame les fragments qui ne lui
                # sont jamais parvenus. Sans ce mécanisme, un seul fragment
                # écarté — quota, coupure réseau — figeait le transfert à
                # jamais, et le destinataire restait bloqué à quelques pour cent.
                indices = [i for i in manquants if isinstance(i, int)][:500]
                asyncio.create_task(self._send_chunks(transfer, indices))
                return
            if corps.get("ok"):
                transfer.received.clear()
                transfer.started_at = time.time()
                asyncio.create_task(self._send_chunks(transfer))
                self.bus.emit("transfer.accepted", peer=peer, transfer=transfer,
                              automatique=False)
            else:
                transfer.state = "refusé"
                self.transfers._persist(transfer)
                self.bus.emit("transfer.rejected", peer=peer, transfer=transfer)

        elif kind is MessageType.FILE_CHUNK:
            try:
                corps = cbor2.loads(
                    ECCrypto(self.identity.private_key).decrypt(msg.payload))
            except Exception:
                self._reject("DECRYPT_FAIL", peer.peer_id, "", -5.0)
                return
            transfert_id, index, blob = (str(corps.get("tid", "")),
                                         corps.get("i"), corps.get("d"))
            if not isinstance(index, int) or not isinstance(blob, bytes):
                self._reject("MALFORMED", peer.peer_id, "", -1.0)
                return
            transfer = self.transfers.get(transfert_id)
            if transfer is None or transfer.peer_id != peer.peer_id:
                return   # fragment orphelin, ou expédié par un tiers
            try:
                transfer = self.transfers.write_chunk(transfert_id, index, blob)
            except TransferError:
                self._reject("DECRYPT_FAIL", peer.peer_id, "", -2.0)
                return

            if transfer.state == COMPLET:
                self.messages.save(
                    message_id=f"f-{transfer.transfer_id}", peer_id=peer.peer_id,
                    direction="in", msg_type="file",
                    content=f"[reçu] {transfer.manifest.name} → {transfer.path}",
                    delivered=True)
                self.bus.emit("transfer.finished", peer=peer, transfer=transfer)
            elif len(transfer.received) % 25 == 0:
                self.bus.emit("transfer.progress", peer=peer, transfer=transfer)

        elif kind is MessageType.GROUP:
            gid = msg.header.group_id
            if not self.groups.is_member(gid or ""):
                self._reject("NOT_MEMBER", peer.peer_id, "", -1.0)
                return
            try:
                text = self.groups.decrypt_from_group(gid, msg.payload).decode("utf-8")
            except GroupError:
                # Clé de groupe renouvelée (membre retiré puis réinvité) : le
                # décalage est bénin, il ne doit pas mener au bannissement.
                self._reject("DECRYPT_FAIL", peer.peer_id, "", -1.0)
                return
            group = self.groups.get(gid)
            self._apprendre_membre(group, peer)
            self.messages.save(message_id=msg.message_id, peer_id=peer.peer_id,
                               group_id=gid, direction="in", msg_type="group",
                               content=text, timestamp=msg.header.timestamp, delivered=True)
            self.bus.emit("group.message", peer=peer, group=group, text=text)

        elif kind is MessageType.GROUP_INVITE:
            name = self.groups.accept_invite(msg)
            self.bus.emit("group.invited", peer=peer, name=name)

        elif kind is MessageType.HANDSHAKE_INIT:
            self._noter_version(peer, msg)
            resp = self.handshake.respond(msg)
            await self._reply(peer, resp)

        elif kind is MessageType.HANDSHAKE_RESP:
            self._noter_version(peer, msg)
            try:
                ack = self.handshake.finalize(msg)
            except HandshakeError:
                # Une réponse en double (demande répétée) arrive alors que
                # l'échange est déjà conclu : ce n'est pas un échec.
                if not peer.authenticated:
                    self.bus.emit("peer.auth_failed", peer=peer)
                return
            await self._reply(peer, ack)
            peer.authenticated = True
            self._persist_peer(peer)
            self.bus.emit("peer.authenticated", peer=peer,
                          sans_nom=peer.alias is None)

        elif kind is MessageType.ACK:
            if self.handshake.confirm(msg):
                peer.authenticated = True
                self._persist_peer(peer)
                self.bus.emit("peer.authenticated", peer=peer,
                              sans_nom=peer.alias is None)
            else:
                try:
                    corps_ack = cbor2.loads(msg.payload)
                    lus = corps_ack.get("lu") if isinstance(corps_ack, dict) else None
                    if isinstance(lus, list):
                        marques = self.messages.noter_lus_par_pair(
                            peer.peer_id, [str(i) for i in lus if isinstance(i, str)])
                        if marques:
                            self.bus.emit("message.lu", peer=peer, ids=marques)
                    lus_media = corps_ack.get("lu_media") if isinstance(corps_ack, dict) else None
                    if isinstance(lus_media, list):
                        for tid in lus_media[:50]:
                            t = self.transfers.get(str(tid)) if isinstance(tid, str) else None
                            if (t is not None and t.peer_id == peer.peer_id
                                    and t.direction == "out" and not t.lu_a):
                                t.lu_a = int(time.time())
                                self.transfers._persist(t)
                                self.bus.emit("media.lu", peer=peer, transfer=t)
                    acked = corps_ack.get("ack")
                    if acked and isinstance(acked, str):
                        # Remis : il quitte la file (envoi confié au maillage, ou
                        # réémis depuis la file avant que l'accusé ne revienne).
                        with contextlib.suppress(Exception):
                            self.offline.remove(acked)
                        self._dernier_maillage.pop(acked, None)
                    if acked and self.messages.mark_delivered(acked):
                        # Sans cet événement, un message parti en file hors-ligne
                        # restait affiché « en attente » indéfiniment, même une
                        # fois remis : l'expéditeur n'en savait jamais rien.
                        self.bus.emit("message.delivered",
                                      message_id=acked, peer=peer)
                except Exception:
                    pass

        elif kind is MessageType.MEDIA:
            # Flux relayé : remis à la session de CET appel, avec CE
            # correspondant — et déchiffré par elle avec la clé de l'appel,
            # comme tout paquet média.
            try:
                corps = cbor2.loads(msg.payload)
            except Exception:
                return
            session = self.calls.get(str(corps.get("c", ""))) if isinstance(corps, dict) else None
            donnees = corps.get("d") if isinstance(corps, dict) else None
            if (session is not None and session.peer_id == peer.peer_id and session.actif
                    and isinstance(donnees, bytes) and len(donnees) <= 4096):
                session.on_datagram(donnees, None)

        elif kind is MessageType.CALL_OFFER:
            await self._on_call_offer(peer, msg)

        elif kind is MessageType.CALL_ANSWER:
            await self._on_call_answer(peer, msg)

        elif kind is MessageType.CALL_RINGING:
            await self._on_call_ringing(peer, msg)

        elif kind is MessageType.CALL_END:
            try:
                corps = cbor2.loads(
                    ECCrypto(self.identity.private_key).decrypt(msg.payload))
            except Exception:
                return
            session = self.calls.pop(str(corps.get("id", "")), None)
            if session is not None and session.peer_id == peer.peer_id:
                self._journal_signal(session.call_id, peer,
                                     f"fin annoncée par le correspondant ({corps.get('motif', 'raccroché')})")
                resume = session.snapshot()
                self._arreter_media(session)
                await session.stop(str(corps.get("motif", "raccroché")))
                self.bus.emit("call.ended", peer=peer, session=session,
                              resume=resume)

        elif kind is MessageType.RELAY:
            await self._forward_cell(msg, peer.peer_id)

        elif kind is MessageType.COVER:
            # Trafic de couverture : validé comme tout le reste, puis oublié.
            self.anon_stats["couverture_reçue"] += 1

        elif kind is MessageType.CLIQUET_RAZ:
            await self._sur_resynchro(peer, msg)

        elif kind is MessageType.PING:
            self._lire_adresse_internet(peer, msg.payload)
            try:
                corps = cbor2.loads(msg.payload)
                corps = {"t": corps.get("t", 0)} if isinstance(corps, dict) else {}
            except Exception:
                corps = {}
            pong = Message.create(self.identity.peer_id, peer.peer_id,
                                  self._corps_sonde(corps), MessageType.PONG)
            await self._reply(peer, pong)

        elif kind is MessageType.PONG:
            self._lire_adresse_internet(peer, msg.payload)
            try:
                sent_at = cbor2.loads(msg.payload).get("t", 0)
                peer.latency_ms = max(0.0, (time.time() - sent_at) * 1000)
            except Exception:
                pass
            peer.touch()
            self._persist_peer(peer)
            self.bus.emit("peer.pong", peer=peer)

    # ------------------------------------------- maillage : retard et accusés

    def _deja_vu_tardif(self, message_id: str) -> bool:
        if self.db is None:
            return False
        try:
            if self.db.query_one("SELECT 1 FROM vus_tardifs WHERE message_id = ? AND expire_a > ?",
                                 (message_id, int(time.time()))):
                return True
            return self.messages.find(message_id) is not None
        except Exception:
            return False

    def _retenir_tardif(self, msg) -> None:
        if self.db is None:
            return
        with contextlib.suppress(Exception):
            self.db.execute("INSERT OR REPLACE INTO vus_tardifs (message_id, expire_a) VALUES (?, ?)",
                            (msg.header.message_id, msg.header.timestamp + msg.header.ttl
                             + self.validator.max_clock_drift))
            self.db.execute("DELETE FROM vus_tardifs WHERE expire_a < ?", (int(time.time()),))

    async def _reaccuser(self, sender: str, msg) -> None:
        """
        Un message déjà reçu revient (réémis par l'expéditeur, dont notre
        accusé s'était perdu en route) : on accuse à nouveau, sans le traiter.
        Seulement pour un message de CET expéditeur que nous avons bien reçu.
        """
        stocke = self.messages.find(msg.header.message_id) if self.messages else None
        peer = self.registry.get(sender)
        if stocke is None or peer is None or stocke.peer_id != sender or stocke.direction != "in":
            return
        with contextlib.suppress(Exception):
            await self._ack(peer, msg.header.message_id)

    async def _ack(self, peer, message_id: str) -> None:
        ack = Message.create(self.identity.peer_id, peer.peer_id,
                             cbor2.dumps({"ack": message_id}, canonical=True), MessageType.ACK)
        await self._reply(peer, ack)

    async def _reply(self, peer, msg: Message) -> bool:
        """
        Émet une réponse sans mise en file. Si la route directe échoue, la
        réponse emprunte le maillage (17.13) : un accusé perdu faisait croire
        l'expéditeur que son message n'était jamais arrivé.
        """
        await self.security.preparer(msg, self.identity.signing_key)
        brut = msg.to_bytes()
        if peer.endpoint and await self.transport.send(peer.endpoint, brut):
            return True
        if self.maillage is not None and self.maillage.actif \
                and msg.header.msg_type is MessageType.ACK:
            with contextlib.suppress(Exception):
                return await self.maillage.emettre(peer.peer_id, brut)
        return False

    def _reject(self, code: str, peer_id: str | None, origin: str,
                delta: float | None = None) -> None:
        """
        Journalise un rejet. Aucun code n'est jamais renvoyé à l'émetteur.

        ``delta`` absent : la sanction du barème. ``delta`` = 0.0 : AUCUNE
        sanction (17.11). Jusqu'ici 0.0 valait « le barème » — un message
        indéchiffrable après suppression d'un correspondant coûtait 5 points
        malgré l'intention ; deux suffisaient au bannissement (seuil −10), et
        TOUTES ses trames suivantes, appels compris, étaient écartées en silence.
        """
        from ..protocol.validator import REJECTIONS
        if delta is None:
            delta = REJECTIONS.get(code, ("", 0.0))[1]
        deja_banni = bool(peer_id) and self.security.reputation.is_banned(peer_id)
        self.security.record_rejection(code, peer_id, delta)
        if peer_id and not deja_banni and self.security.reputation.is_banned(peer_id):
            # La mise à l'écart était silencieuse : ses messages, ses appels
            # disparaissaient sans que personne ne sache pourquoi.
            self.bus.emit("peer.banni", peer=self.registry.get(peer_id),
                          peer_id=peer_id, code=code)
        self.stats["rejetés"] += 1
        if self.log:
            self.log.log("warn", code, peer_id, origin=origin)
        self.bus.emit("security.rejected", code=code, peer_id=peer_id)

    def _annoncer_adresse(self) -> str | None:
        """
        Détermine l'adresse à annoncer dans les enveloppes sortantes.

        Une connexion entrante arrive d'un port éphémère sur lequel rien
        n'écoute : le destinataire ne peut donc pas s'en servir pour répondre.
        Chaque émetteur annonce donc lui-même son adresse d'écoute, à
        l'intérieur du sceau — elle est ainsi authentifiée par la signature et
        invisible à un observateur.
        """
        if self.transport is None:
            return None

        hote = self.transport.host

        # L'adresse annoncée dépend de ce sur quoi le transport écoute vraiment.
        #
        # • Écoute sur toutes les interfaces (0.0.0.0 / ::) : le nœud est
        #   joignable de l'extérieur, mais « 0.0.0.0 » n'est pas une adresse à
        #   laquelle répondre. On annonce l'adresse routable réelle — publique
        #   si connue, sinon celle du nœud sur son réseau local.
        #
        # • Écoute explicitement sur la boucle locale (127.0.0.1) : c'est un
        #   choix délibéré d'un usage purement local — deux instances sur la
        #   même machine, par exemple. On respecte ce choix et on annonce la
        #   boucle locale, sans quoi les deux instances ne se joindraient pas.
        #
        # Substituer l'adresse LAN à 127.0.0.1 serait une erreur : le transport
        # n'y écoute pas, et le correspondant local ne pourrait plus répondre.
        JOKER = {"0.0.0.0", "::", ""}
        if hote in JOKER:
            publique = (self.public_ip
                        if self.config.get("network.annoncer_ip_publique", False)
                        else None)
            hote = publique or self._adresse_locale() or "127.0.0.1"

        self.security.local_endpoint = f"{hote}:{self.transport.port}"
        return self.security.local_endpoint

    def _adresse_de_retour(self, origin: str, annoncee: str | None,
                           canal: str | None) -> str | None:
        """
        Adresse à laquelle répondre à un pair, déduite de ce qu'on OBSERVE.

        • Message reçu sur une connexion que NOUS avons ouverte : l'origine est
          exactement l'adresse composée — elle fonctionne, on la garde.
        • Message reçu sur une connexion que le PAIR a ouverte : son IP source
          observée est la bonne route (sur une même machine, 127.0.0.1, que le
          pare-feu laisse passer) ; du pair, on ne retient que le port annoncé.
        • Adresse .onion : on la garde telle quelle, l'IP observée n'est alors
          que celle du relais Tor local.
        """
        from ..network.proximite import est_proche
        from ..network.relais import est_cachee
        if est_proche(origin) and not (origin or "").startswith("maille://"):
            return origin            # voisin de proximité : on répond par le même lien
        if est_cachee(annoncee) or (origin or "").startswith("relais:"):
            # Pair qui cache son adresse, ou trame remise par notre relais :
            # l'origine observée est celle du relais, jamais celle du pair.
            return annoncee
        if canal is None:
            return self._endpoint_from(origin) or annoncee

        if not annoncee or ":" not in annoncee:
            return annoncee
        hote_annonce, port = annoncee.rsplit(":", 1)
        if hote_annonce.endswith(".onion"):
            return annoncee
        if not origin or origin == "?" or not port.isdigit():
            return annoncee
        hote = f"[{origin}]" if ":" in origin else origin     # IPv6 entre crochets
        return f"{hote}:{port}"

    # ------------------------------------------------ ports propres au nœud

    def _fichier_ports(self) -> Path:
        return self.data_dir / "ports.json"

    def _ports_memorises(self) -> dict:
        try:
            return json.loads(self._fichier_ports().read_text(encoding="utf-8"))
        except Exception:
            return {}

    def _memoriser_ports(self) -> None:
        """
        Retient les ports de CE nœud dans son dossier de données.

        Deux nœuds d'une même machine lisent le même config.json, donc
        demandent les mêmes ports. Le second prend le suivant de libre — et doit
        le garder ensuite : sans cela, son adresse changerait à chaque
        démarrage, et ses correspondants garderaient une adresse périmée.
        """
        try:
            self._fichier_ports().write_text(json.dumps({
                "transport": self.transport.port if self.transport else None,
                "dht": self.dht.port if getattr(self.dht, "listening", False) else None,
            }), encoding="utf-8")
        except Exception:
            pass

    def _candidats_port(self, voulu: int, memorise: int | None) -> list[int]:
        """
        Ports à essayer, dans l'ordre.

        Un port donné en ligne de commande est impératif : pas de repli, un
        refus clair s'il est pris. Sinon : le port déjà retenu par ce nœud, puis
        celui de la configuration, puis les suivants de deux en deux.
        """
        if self.config.get("network.ports_explicites", False):
            return [voulu]
        candidats = []
        if memorise:
            candidats.append(int(memorise))
        candidats.append(int(voulu))
        candidats += [int(voulu) + 2 * i for i in range(1, 25)]
        vus, ordre = set(), []
        for c in candidats:
            if 0 < c < 65536 and c not in vus:
                vus.add(c)
                ordre.append(c)
        return ordre

    def _adresses_propres(self) -> set[str]:
        """Adresses qui désignent cette machine, IP publique de la box comprise."""
        from ..network.discovery import adresses_locales
        propres = set(adresses_locales())
        if self.public_ip:
            propres.add(self.public_ip)
        return propres

    def enregistrer_carte(self, carte, source: str = "carte"):
        """
        Enregistre un correspondant d'après sa carte d'identité.

        Une carte peut porter deux adresses : locale et Internet. La principale
        est celle de notre réseau si le correspondant y est, l'Internet sinon ;
        l'autre sert de repli.
        """
        from ..network.discovery import adresses_locales
        from ..network.transport import ordonner_adresses

        adresses = [a for a in (carte.endpoint, carte.endpoint_public) if a]
        adresses = ordonner_adresses(adresses, adresses_locales())
        principale = adresses[0] if adresses else None
        pair = self.registry.add(carte.peer_id, endpoint=principale,
                                 onion_address=carte.onion, source=source)
        if carte.endpoint_public:
            self.noter_adresse_internet(pair, carte.endpoint_public)
        if principale and len(adresses) > 1 and self.transport:
            self.transport.ajouter_alternatives(principale, adresses[1:])
        return pair

    def adresse_publique_a_partager(self) -> str | None:
        """Adresse Internet à inscrire sur la carte — seulement si joignable."""
        from ..network.relais import adresse_internet_noeud
        return adresse_internet_noeud(self)

    def adresse_a_partager(self) -> str | None:
        """
        Adresse à inscrire sur la carte d'identité et à publier.

        L'adresse LOCALE, non l'IP publique. L'IP publique est celle de la box :
        elle ne mène à ce nœud que si un port y a été ouvert et redirigé, et
        depuis l'intérieur du réseau elle ne mène généralement nulle part — la
        box ne renvoie pas vers l'intérieur le trafic adressé à elle-même.
        L'inscrire sur la carte faisait échouer, sans message clair, toute
        connexion entre deux nœuds d'une même machine ou d'un même réseau.

        L'option `network.annoncer_ip_publique` rétablit l'IP publique pour qui
        a effectivement ouvert un port.
        """
        if self.transport is None:
            return None
        if self.config.get("network.annoncer_ip_publique", False) and self.public_ip:
            hote = self.public_ip
        else:
            hote = self.transport.host
            if hote in ("0.0.0.0", "::", ""):
                hote = self._adresse_locale() or "127.0.0.1"
        return f"{hote}:{self.transport.port}"

    def _file_en_attente(self, peer_id: str) -> bool:
        """Y a-t-il des messages en attente pour ce pair ?"""
        try:
            return self.offline.pending_count(peer_id) > 0
        except Exception:
            return False

    @staticmethod
    def _endpoint_from(origin: str) -> str | None:
        """Déduit un point de terminaison exploitable de l'origine d'une trame."""
        if not origin or origin == "?":
            return None
        return origin if ":" in origin else None

    # ============================================================== opérations

    async def connect(self, ref: str, endpoint: str | None = None) -> dict:
        """
        Établit une connexion et lance l'authentification mutuelle.

        Le point de terminaison peut être fourni explicitement : c'est
        indispensable sur un réseau où ni le DHT ni la diffusion locale ne sont
        disponibles, cas fréquent derrière un pare-feu restrictif.
        """
        peer = self.registry.resolve(ref)
        if peer is None:
            if ":" in ref and not ref.startswith("ws"):
                raise KernelError(
                    "Un point de terminaison seul ne suffit pas : l'identifiant du pair "
                    "est nécessaire pour vérifier sa signature. "
                    "Utilisez /add <alias> <identifiant> <hôte:port>.")
            resolved = await self._try_resolve(ref)
            if resolved is None:
                raise PeerNotFoundError(f"Pair introuvable : {ref}")
            peer = self.registry.resolve(ref)

        if self.security.reputation.is_banned(peer.peer_id):
            # Se reconnecter à un correspondant écarté est un choix explicite
            # de l'utilisateur : il lève la mise à l'écart.
            self.security.reputation.reset(peer.peer_id)
            self.noter_acces("mise à l'écart levée (reconnexion)", peer.peer_id, peer.endpoint or "")
        if endpoint:
            peer.endpoint = endpoint
        if not peer.endpoint:
            raise KernelError(
                f"Aucun point de terminaison connu pour {peer.label}. "
                f"Précisez-le : /connect {ref} <hôte:port>")

        init = self.handshake.initiate(peer.peer_id)
        await self.security.preparer(init, self.identity.signing_key)
        essayee = peer.endpoint          # l'adresse peut changer pendant l'attente
        if not await self.transport.send(essayee, init.to_bytes()):
            raise KernelError(
                f"{peer.label} ne répond pas à l'adresse {essayee}. "
                "Vérifiez que son nœud est lancé ; s'il est sur cette machine ou "
                "sur ce réseau, ajoutez-le par son adresse locale.")
        self._persist_peer(peer)
        return {"peer": peer.label, "endpoint": peer.endpoint,
                "fingerprint": peer.fingerprint}

    async def probe_peers(self, peers=None) -> int:
        """
        Sonde les correspondants connus pour établir qui est joignable.

        Au redémarrage, les pairs sont restaurés depuis la base avec leur
        dernière date de contact : ils apparaissaient donc tous « hors-ligne »
        jusqu'à ce qu'un échange survienne. L'utilisateur devait sélectionner
        chaque correspondant pour découvrir son état, ce qui n'est pas son rôle.

        La sonde est émise sans attendre de réponse : chaque PONG reçu met à
        jour le registre et l'interface, au fil de l'eau.
        """
        cibles = peers if peers is not None else [
            p for p in self.registry.all() if p.endpoint and not p.blocked]
        if peers is None:
            cibles = [p for p in cibles if self._sonde_radio_permise(p)]
        envoyees = 0
        for peer in cibles:
            msg = Message.create(self.identity.peer_id, peer.peer_id,
                                 self._corps_sonde({"t": time.time()}),
                                 MessageType.PING, ttl=120)
            await self.security.preparer(msg, self.identity.signing_key)
            try:
                if await self.transport.send(peer.endpoint, msg.to_bytes()):
                    envoyees += 1
            except Exception:
                continue
            await asyncio.sleep(0.01)
        if envoyees:
            self.bus.emit("peers.probed", count=envoyees)
        return envoyees

    def _corps_sonde(self, corps: dict) -> bytes:
        """
        Corps d'une sonde de présence (PING / PONG). 17.18 : un nœud joignable
        depuis Internet y joint son adresse Internet — ses correspondants la
        gardent pour le retrouver, ou s'en servir de relais, hors du réseau
        local où ils l'ont rencontré.
        """
        from ..network.relais import adresse_internet_noeud
        adresse = adresse_internet_noeud(self)
        if adresse:
            # « aid » : à qui est cette adresse. Un nœud antérieur à 17.18 renvoie
            # le corps de la sonde tel quel dans son PONG — sans ce marqueur, on
            # prendrait notre propre adresse pour la sienne.
            corps = {**corps, "ai": adresse, "aid": self.identity.peer_id[:16]}
        return cbor2.dumps(corps, canonical=True)

    def _lire_adresse_internet(self, peer, charge: bytes) -> None:
        with contextlib.suppress(Exception):
            corps = cbor2.loads(charge)
            if isinstance(corps, dict) and corps.get("ai") \
                    and corps.get("aid") == peer.peer_id[:16]:
                if self.noter_adresse_internet(peer, corps["ai"]):
                    self.bus.emit("peer.adresse_internet", peer=peer, adresse=peer.adresse_internet)

    def _sonde_radio_permise(self, peer) -> bool:
        """
        Radio LoRa (17.15) : une sonde de présence par minute et par correspondant
        occuperait l'antenne pour rien. Au plus une toutes les `lora.sonde_s`.
        """
        if not (peer.endpoint or "").startswith("lora://"):
            return True
        if not (peer.authenticated or peer.trusted or peer.alias):
            return False              # simple découverte radio : on ne la sonde pas
        sondes = self.__dict__.setdefault("_sondes_radio", {})
        maintenant = time.monotonic()
        if maintenant - sondes.get(peer.peer_id, -1e9) < float(self.config.get("lora.sonde_s", 900)):
            return False
        sondes[peer.peer_id] = maintenant
        return True

    async def ping(self, ref: str) -> float | None:
        """Mesure la latence applicative vers un pair."""
        peer = self.registry.resolve(ref)
        if peer is None or not peer.endpoint:
            raise PeerNotFoundError(f"Pair injoignable : {ref}")
        msg = Message.create(self.identity.peer_id, peer.peer_id,
                             cbor2.dumps({"t": time.time()}, canonical=True), MessageType.PING)
        await self.security.preparer(msg, self.identity.signing_key)
        start = time.time()
        if not await self.transport.send(peer.endpoint, msg.to_bytes()):
            return None
        for _ in range(40):  # attente active brève, 2 s au maximum
            await asyncio.sleep(0.05)
            if peer.latency_ms is not None and time.time() - start < 2.5:
                return peer.latency_ms
        return None

    async def _try_resolve(self, ref: str) -> str | None:
        """Tente de résoudre un identifiant complet via le DHT."""
        if len(ref) != 64:
            return None
        return await self.discovery.resolve(ref) if self.discovery else None

    async def collect_offline(self) -> int:
        """
        Relève les messages différés déposés à notre intention.

        La boîte n'étant plus indexée par notre identifiant public, il faut
        interroger une clé par correspondant connu. C'est la contrepartie
        assumée du masquage : un inconnu absolu ne peut plus nous laisser de
        message différé, ce qui est précisément l'effet recherché.
        """
        if not (self.ipfs.available and self.dht.available):
            return 0
        import json

        from ...services.rendezvous import own_inbox_keys

        known = [peer.peer_id for peer in self.registry.all() if not peer.blocked]
        collected = 0
        for box_key, sender_id in own_inbox_keys(self.identity, known).items():
            raw = await self.dht.get_inbox(box_key)
            if not raw:
                continue
            try:
                entries = json.loads(raw)
            except Exception:
                continue
            for msg in await self.offline.collect(entries):
                try:
                    # 17.14 — cette relève ne relevait RIEN : le message déposé
                    # est scellé, et il n'était jamais ouvert (expéditeur vide,
                    # toujours jugé « boîte détournée »). Et ouvert, il aurait
                    # été refusé : déposé pour des jours, vieux de plus de 5 min.
                    if not msg.ouverte:
                        msg.unseal(self.identity.private_key)
                    msg._depuis_file_locale = True
                    if msg.header.sender != sender_id:
                        continue  # boîte détournée : l'émetteur ne correspond pas
                    if self._deja_vu_tardif(msg.header.message_id):
                        continue  # déjà relevé (ou reçu en direct entre-temps)
                    resultat = self.validator.validate(
                        msg, retard_admis=min(int(msg.header.ttl), self.offline.ttl))
                    if resultat:
                        self._retenir_tardif(msg)
                        peer = self.registry.add(msg.header.sender, source="différé")
                        await self._route(msg, peer)
                        collected += 1
                except Exception as exc:
                    from ..erreurs import signaler
                    signaler("relève d'un message différé", exc)
                    continue
        return collected

    async def _reconfier_au_maillage(self, peer, msg) -> bool:
        if self.maillage is None or not self.maillage.actif:
            return False
        dernier = self._dernier_maillage.get(msg.message_id, -1e9)
        if time.monotonic() - dernier < 600:
            return False
        self._dernier_maillage[msg.message_id] = time.monotonic()
        with contextlib.suppress(Exception):
            return await self.maillage.emettre(peer.peer_id, msg.to_bytes())
        return False

    async def inviter_au_groupe(self, ref_groupe: str, peer_ids: list[str]) -> dict:
        """
        Invite des correspondants dans un groupe.

        Rapport 17.10 : « si le nœud invité n'est pas connecté, comment va se
        comporter l'invitation ? » — elle était perdue, et l'interface disait
        « réessayez plus tard ». Elle attend désormais dans la file hors ligne
        (7 jours) et part dès que l'invité se manifeste.
        """
        from ..protocol.groups import GroupError
        groupe = self.groups.get(ref_groupe)
        if groupe is None:
            raise KernelError(f"Groupe inconnu : {ref_groupe}")
        remises, en_attente = [], []
        for peer_id in peer_ids:
            peer = self.registry.get(peer_id)
            if peer is None or peer.blocked:
                continue
            try:
                invitation = self.groups.build_invite(groupe.group_id, peer_id)
            except GroupError:
                continue
            await self.security.preparer(invitation, self.identity.signing_key)
            brut = invitation.to_bytes()
            remis = bool(peer.endpoint) and await self.transport.send(peer.endpoint, brut)
            if not remis and peer.onion_address:
                remis = await self.transport.send(peer.onion_address, brut)
            if not remis and self.maillage is not None and self.maillage.actif:
                remis = await self.maillage.emettre(peer.peer_id, brut)
            if remis:
                remises.append(peer.label)
            else:
                await self.offline.enqueue(peer.peer_id, invitation)
                en_attente.append(peer.label)
        self.groups_repo.save(self.groups.get(groupe.group_id))
        return {"remises": remises, "en_attente": en_attente}

    # ------------------------------------------------- intégrité de config.json

    def _verifier_config(self, report: dict) -> None:
        """
        config.json a-t-il été modifié hors de NKUL depuis la dernière fois ?
        Les clés sensibles modifiées sont neutralisées (dernière valeur connue)
        jusqu'à la décision de l'utilisateur : voir integrite_config.
        """
        from ..storage import integrite_config as integrite
        try:
            ecart = integrite.comparer(self.db, self.config)
            if integrite.temoin(self.db) is None:
                integrite.enregistrer(self.db, self.config)      # premier lancement en 17.11
            if ecart is not None:
                ecart["neutralisees"] = integrite.neutraliser(self.config, ecart)
                report["config_modifiee"] = ecart
                self._ecart_config = ecart
                self.noter_acces(f"config.json modifié hors de NKUL : {len(ecart['changements'])} "
                                 f"réglage(s), dont {ecart['sensibles']} sensible(s)",
                                 gravite="alerte")
        except Exception as exc:
            from .. import erreurs
            erreurs.signaler("contrôle d'intégrité de config.json", exc)
        if self._temoin_config not in self.config.apres_sauvegarde:
            self.config.apres_sauvegarde.append(self._temoin_config)
        with contextlib.suppress(OSError):
            self._mtime_config = self.config.path.stat().st_mtime if self.config.path else None

    def _temoin_config(self) -> None:
        """Après chaque enregistrement fait par NKUL : nouvelle copie témoin."""
        from ..storage import integrite_config as integrite
        if self.db is not None and not getattr(self, "_ecart_config", None):
            integrite.enregistrer(self.db, self.config)
        with contextlib.suppress(OSError):
            self._mtime_config = self.config.path.stat().st_mtime if self.config.path else None

    def decider_config(self, accepter: bool) -> None:
        """« C'est moi » (accepter) ou « ce n'est pas moi » (restaurer la copie témoin)."""
        from ..storage import integrite_config as integrite
        self._ecart_config = None
        if accepter:
            integrite.accepter(self.db, self.config)
        else:
            integrite.restaurer(self.db, self.config)
        self.noter_acces("modification de config.json " + ("acceptée" if accepter else "annulée"),
                         gravite="info")
        with contextlib.suppress(OSError):
            self._mtime_config = self.config.path.stat().st_mtime if self.config.path else None

    async def _veiller_config(self) -> None:
        """Pendant le fonctionnement : le fichier changé sur le disque est signalé aussitôt."""
        from ..storage import integrite_config as integrite
        while self.running:
            await asyncio.sleep(30)
            if self.db is None or self.config.path is None or self.is_locked:
                continue
            try:
                mtime = self.config.path.stat().st_mtime
            except OSError:
                continue
            if mtime == getattr(self, "_mtime_config", None):
                continue
            self._mtime_config = mtime
            ecart = integrite.comparer(self.db, self.config, fichier=True)
            if ecart is not None:
                self._ecart_config = ecart
                self.noter_acces(f"config.json modifié pendant le fonctionnement : "
                                 f"{len(ecart['changements'])} réglage(s)", gravite="alerte")
                self.bus.emit("config.modifiee", ecart=ecart, au_demarrage=False)

    async def flush_offline(self, ref: str | None = None) -> int:
        """
        Réémet les messages en attente vers les pairs redevenus joignables.

        Un correspondant injoignable par Internet mais présent dans le maillage
        reçoit aussi ses messages en attente par le maillage (17.13), au plus
        toutes les 10 minutes par message, jusqu'à l'accusé de réception.
        """
        if ref:
            targets = [self.registry.resolve(ref)]
        else:
            targets = list(self.registry.alive())
            if self.maillage is not None and self.maillage.actif:
                vus = {p.peer_id for p in targets}
                targets += [p for p in self.registry.all()
                            if p.peer_id not in vus and self._file_en_attente(p.peer_id)]
        sent = 0
        for peer in targets:
            if peer is None:
                continue
            for msg in self.offline.take_pending_messages(peer.peer_id):
                msg._depuis_file_locale = True
                if getattr(msg, "_a_resigner", False):
                    await self.security.preparer(msg, self.identity.signing_key)
                par_maillage = (peer.endpoint or "").startswith("maille://")
                if par_maillage or not (peer.endpoint
                                        and await self.transport.send(peer.endpoint, msg.to_bytes())):
                    await self._reconfier_au_maillage(peer, msg)
                    continue
                self.offline.remove(msg.message_id)
                if (getattr(msg, "ouverte", False)
                        and msg.header.msg_type is MessageType.GROUP_INVITE):
                    groupe = self.groups.get(msg.header.group_id or "")
                    self.bus.emit("group.invite_delivered", peer=peer,
                                  group=groupe, name=groupe.name if groupe else "")
                else:
                    self.messages.mark_delivered(msg.message_id)
                    self.bus.emit("message.delivered",
                                  message_id=msg.message_id, peer=peer)
                sent += 1
        return sent

    async def start_background(self) -> dict:
        """
        Démarre les services de fond, après le retour de boot().

        À appeler une fois la boucle d'événements rendue à son régime normal :
        en console, juste après boot ; en interface graphique, après que
        run_until_complete(boot) a rendu la main. Séparer ce démarrage évite la
        ré-entrance de tâches réseau à l'intérieur d'un run_until_complete
        imbriqué, fatale sous Windows.

        Idempotent : un second appel ne relance rien.
        """
        if getattr(self, "_background_started", False):
            return {"already": True}
        self._background_started = True

        await self.discovery.start()
        await self.mixer.start()
        self._tasks.append(asyncio.create_task(self._maintenance_loop()))
        # Sondage initial : sans lui, tous les correspondants restaurés
        # paraissent hors-ligne jusqu'au premier échange.
        self._tasks.append(asyncio.create_task(self._initial_probe()))
        # Ouverture du port sur la box : en tâche de fond, car la découverte
        # UPnP prend quelques secondes et ne doit jamais retarder le démarrage.
        self._tasks.append(asyncio.create_task(self._veiller_ports_box()))
        # Partages par lien : reprise des téléchargements inachevés, puis
        # annonce périodique des fichiers que ce nœud a choisi de servir.
        self.essaim.reprendre()
        self._tasks.append(asyncio.create_task(self._veiller_partages()))
        self._tasks.append(asyncio.create_task(self._veiller_donnees()))
        self._tasks.append(asyncio.create_task(self._veiller_ephemeres()))
        self._tasks.append(asyncio.create_task(self._veiller_relais()))
        self._tasks.append(asyncio.create_task(self._veiller_config()))
        await self.demarrer_proximite()
        self._tasks.append(asyncio.create_task(self._veiller_bluetooth()))
        self._tasks.append(asyncio.create_task(self._veiller_passerelles()))
        if self.config.get("proximite.bluetooth", False) and \
                self.config.get("proximite.decouverte_auto", True):
            asyncio.ensure_future(self.decouvrir_bluetooth())
        self._demarre_a = time.time()
        self._brancher_journal()
        self.noter_acces("démarrage du nœud")
        return {"discovery": True, "mixer": True}

    async def _veiller_ephemeres(self) -> None:
        """Toutes les 15 s : les messages éphémères échus sont effacés (recouverts de zéros)."""
        while self.running:
            await asyncio.sleep(15)
            if self.db is None or self.is_locked:
                continue
            with contextlib.suppress(Exception):
                pairs = self.messages.expirer()
                if pairs:
                    self.bus.emit("messages.expires", peer_ids=pairs)

    async def _limiter_sonnerie(self, call_id: str) -> None:
        """
        Un appel qui sonne sans réponse s'arrête au bout de 30 s (réglable), des deux côtés.

        La constante existait sans être appliquée : un appel sans réponse
        sonnait indéfiniment, et l'appelant attendait sans fin.
        """
        from ..media.call import EXPIRATION_SONNERIE_S
        reglage = self.config.get("calls.sonnerie_s")
        await asyncio.sleep(float(reglage) if reglage else EXPIRATION_SONNERIE_S)
        session = self.calls.get(call_id)
        if session is None or session.state not in (CallState.PROPOSE, CallState.SONNE):
            return
        if session.sortant:
            await self.end_call(call_id, "sans réponse")
        else:
            self.calls.pop(call_id, None)
            await session.stop("manqué")
            self.bus.emit("call.ended", peer=self.registry.get(session.peer_id),
                          session=session, resume=session.snapshot())

    async def _veiller_donnees(self) -> None:
        """
        Entretien des données : corbeille échue, données orphelines, et
        sauvegarde automatique si elle est demandée. Une minute après le
        démarrage, puis toutes les six heures.
        """
        await asyncio.sleep(60)
        while self.running:
            if self.db is not None and not self.is_locked:
                try:
                    self.donnees.entretien()
                    self.purger_acces()
                    self._sauvegarde_auto_si_due()
                except Exception as exc:
                    from .. import erreurs
                    erreurs.signaler("entretien des données", exc)
            await asyncio.sleep(6 * 3600)

    def dossier_sauvegardes(self) -> Path:
        dossier = self.config.get("donnees.sauvegarde_dossier")
        return Path(dossier).expanduser() if dossier else self.data_dir / "sauvegardes"

    def _sauvegarde_auto_si_due(self) -> dict | None:
        from ..storage import sauvegarde

        jours = int(self.config.get("donnees.sauvegarde_auto_jours", 0) or 0)
        if jours <= 0:
            return None
        existantes = sauvegarde.sauvegardes_existantes(self.dossier_sauvegardes())
        if existantes and time.time() - existantes[-1].stat().st_mtime < jours * 86400 - 3600:
            return None
        return sauvegarde.sauvegarde_automatique(self, self.dossier_sauvegardes())

    def sauvegarder(self, destination, phrase: str | None = None,
                    inclure_fichiers: bool = True) -> dict:
        """Sauvegarde chiffrée du nœud. Sans phrase : celle du nœud (clé dérivée au démarrage)."""
        from ..storage import sauvegarde
        self.persist_all()
        if phrase:
            return sauvegarde.creer(self, Path(destination), phrase=phrase,
                                    inclure_fichiers=inclure_fichiers)
        if self._cle_sauvegarde is None:
            raise KernelError("Clé de sauvegarde indisponible : indiquez une phrase.")
        return sauvegarde.creer(self, Path(destination), cle=self._cle_sauvegarde,
                                inclure_fichiers=inclure_fichiers)

    async def restaurer(self, source, phrase: str) -> dict:
        """
        Prépare la restauration d'une sauvegarde, SANS arrêter le nœud : la
        sauvegarde est vérifiée et extraite à côté du dossier de données ; elle
        remplacera ce dossier au prochain lancement (17.11). Un échec ici ne
        touche à rien. Les correspondants effacés depuis la sauvegarde le resteront.
        """
        from ..storage import sauvegarde
        empreintes = self.donnees.empreintes() if self.db is not None else []
        boucle = asyncio.get_running_loop()
        return await boucle.run_in_executor(
            None, sauvegarde.preparer_restauration, Path(source), phrase, self.data_dir, empreintes)

    async def _veiller_partages(self) -> None:
        while self.running:
            with contextlib.suppress(Exception):
                await self.essaim.annoncer()
            await asyncio.sleep(20 * 60)

    async def envoyer_partage(self, peer_id: str, adresse: str, corps: dict,
                              canal: str | None = None) -> bool:
        """
        Émet un message de l'essaim vers un pair, connu ou non.

        Les réponses d'une source (description, fragments) sont sollicitées
        par le demandeur : elles portent la preuve allégée. Les demandes, qui
        ne le sont pas, portent la preuve complète.
        """
        msg = Message.create(self.identity.peer_id, peer_id,
                             cbor2.dumps(corps, canonical=True), MessageType.PARTAGE)
        await self.security.preparer(
            msg, self.identity.signing_key,
            allegee=corps.get("op") in ("frag", "info", "absent"))
        if canal is None:
            return await self.transport.send(adresse, msg.to_bytes())
        return await self.transport.send(adresse, msg.to_bytes(), canal=canal)

    # ------------------------------------------------- ouverture sur la box

    def _ouverture_box_voulue(self) -> bool:
        """
        L'ouverture automatique a-t-elle un sens ici ?

        Non si l'utilisateur l'a désactivée, si Tor est actif (le nœud est
        alors joint par son adresse .onion, et ouvrir un port révélerait son
        adresse réelle), ou si le nœud n'écoute que sur la boucle locale.
        """
        if not self.config.get("network.ouverture_auto_port", True):
            return False
        if self.config.get("tor.enabled", False):
            return False
        return self.transport is not None and self.transport.host not in (
            "127.0.0.1", "localhost", "::1")

    async def ouvrir_ports_box(self) -> dict:
        """Ouvre le port de transport (TCP) et celui de l'annuaire (UDP) sur la box."""
        from ...services.port_mapping import EXPLICATIONS, PortMapper, PortMappingError

        if self.ports_box is None:
            fabrique = self._fabrique_mapper or (lambda: PortMapper(
                self.config.get("network.passerelle") or None))
            self.ports_box = fabrique()
        erreurs = []
        try:
            await self.ports_box.ouvrir(self.transport.port, "TCP")
        except PortMappingError as erreur:
            erreurs.append(str(erreur))
        if self.ports_box.redirections and getattr(self.dht, "listening", False):
            try:
                await self.ports_box.ouvrir(self.dht.port, "UDP")
            except PortMappingError as erreur:
                erreurs.append(f"annuaire : {erreur}")

        etat = self.ports_box.diagnostic(self.public_ip)
        etat["explication"] = EXPLICATIONS.get(etat["etat"], "")
        etat["erreurs"] = erreurs
        self.etat_box = etat

        ancienne = self.adresse_publique
        if etat["etat"] == "ouvert":
            self.adresse_publique = f"{etat['adresse_externe']}:{self.transport.port}"
            self.public_ip = self.public_ip or etat["adresse_externe"]
        else:
            # Port fermé, CGNAT ou double traduction : aucune adresse publique
            # n'est annoncée — elle ne mènerait nulle part.
            self.adresse_publique = None
        if self.discovery:
            self.discovery.adresse_publique = self.adresse_publique
            self.discovery.public_ip = self.public_ip
            if self.adresse_publique != ancienne:
                with contextlib.suppress(Exception):
                    await self.discovery.announce_dht()
        self.bus.emit("nat.box", etat=etat)
        return etat

    async def _veiller_ports_box(self) -> None:
        """Ouvre le port au démarrage, puis renouvelle le bail tant que le nœud tourne."""
        if not self._ouverture_box_voulue():
            self.etat_box = {"etat": "désactivé"}
            return
        with contextlib.suppress(Exception):
            await self.ouvrir_ports_box()
        if self.config.get("relais.maison", False):
            with contextlib.suppress(Exception):
                await self._ouvrir_relais_maison()
        while self.running:
            await asyncio.sleep(60)
            if self.ports_box is not None and self.ports_box.redirections:
                with contextlib.suppress(Exception):
                    if await self.ports_box.renouveler():
                        self.etat_box = {**self.etat_box,
                                         **self.ports_box.diagnostic(self.public_ip)}

    def oublier_session(self, peer_id: str) -> bool:
        """
        Efface la session à cliquet d'un correspondant.

        Appelé au blocage et à la rotation d'identité : conserver l'état d'une
        session dont on ne veut plus reviendrait à garder de quoi déchiffrer.
        """
        return bool(self.ratchets and self.ratchets.oublier(peer_id))

    def rotate_identity(self, passphrase: str) -> dict:
        """
        Remplace l'identité de long terme du nœud.

        L'identifiant étant un pseudonyme permanent, une seule corrélation
        réussie suivait l'utilisateur indéfiniment. La rotation était annoncée
        dans l'interface mais n'existait pas : la commande se contentait
        d'expliquer comment faire à la main.

        L'ancienne clé est archivée plutôt que détruite : sans elle, l'historique
        chiffré pour l'ancienne identité deviendrait illisible. La base et les
        messages sont conservés — ils dépendent de la phrase secrète, pas de
        l'identité.
        """
        from ..crypto.keystore import KeyStore

        ancienne = self.identity.peer_id
        keystore = KeyStore(self.data_dir / self.config.get("node.salt_file",
                                                            "keystore.salt"))
        keyfile = self.data_dir / self.config.get("node.identity_file", "identity.key")
        archive = keyfile.with_suffix(f".key.old-{int(time.time())}")
        if keyfile.exists():
            archive.write_bytes(keyfile.read_bytes())
            _restrict_file(archive)

        nouvelle = Identity.generate(keyfile)
        nouvelle.save(passphrase, keystore)
        self.identity = nouvelle

        # Rebrancher tous les composants qui portaient l'ancienne identité.
        self.sessions.clear()
        if self.ratchets is not None:
            # Les sessions à cliquet sont liées à l'ancienne identité : les
            # conserver les rendrait inutilisables et laisserait du matériel
            # sensible en base.
            self.ratchets.tout_oublier()
            self.ratchets.identity = nouvelle
        self.groups.identity = nouvelle
        self.handshake = Handshake(nouvelle)
        self.validator = MessageValidator(
            self.security.replay, nouvelle.peer_id,
            self.config.get("security.max_clock_drift", 300))
        self.offline.identity = nouvelle
        if self.discovery is not None:
            self.discovery.identity = nouvelle

        for peer in self.registry.all():
            peer.authenticated = False   # l'authentification portait sur l'ancienne clé

        self.log.log("warn", "IDENTITY_ROTATED", None, ancienne=ancienne[:16])
        self.bus.emit("identity.rotated", ancien=ancienne, nouveau=nouvelle.peer_id)
        return {"ancien": ancienne, "nouveau": nouvelle.peer_id,
                "archive": archive.name, "empreinte": nouvelle.fingerprint}

    def lock(self) -> None:
        """Verrouille le nœud : le réseau continue, l'interface se ferme."""
        self.access.lock()
        self.bus.emit("access.locked", raison="demande")

    def unlock(self, passphrase: str, code: str | None = None) -> None:
        """Déverrouille le nœud. Lève AccessError en cas de refus."""
        try:
            self.access.unlock(passphrase, code)
        except Exception:
            self.noter_acces("déverrouillage refusé (phrase ou code erroné)", gravite="alerte")
            raise
        self.noter_acces("déverrouillage du poste")
        self.bus.emit("access.unlocked")

    @property
    def is_locked(self) -> bool:
        return self.access.locked

    # ----------------------------------------------------------- appels

    async def place_call(self, ref: str, video: bool = False) -> dict:
        """
        Propose un appel à un correspondant.

        La signalisation emprunte le canal de messagerie — chiffrée, signée, et
        acheminée par le routage anonyme s'il est actif. Le flux, lui, ira en
        direct : c'est une contrainte de latence, non un choix de commodité, et
        elle a une conséquence que l'interface doit rappeler à l'utilisateur.
        """
        peer = self.registry.resolve(ref)
        if peer is None:
            raise PeerNotFoundError(f"Pair introuvable : {ref}")
        if peer.blocked:
            raise KernelError(f"Le pair {peer.label} est bloqué localement.")
        if not peer.authenticated:
            raise KernelError(
                f"{peer.label} n'est pas authentifié. Un appel révèle votre "
                "adresse réseau : authentifiez-le d'abord.")
        if any(s.actif for s in self.calls.values()):
            raise KernelError("Un appel est déjà en cours.")

        from ...services.rendezvous import shared_secret

        adresses = [self.config.get("network.transport_host", "0.0.0.0")]
        hote_pair = (peer.endpoint or "").rsplit(":", 1)[0].strip("[]")
        locale = self._adresse_locale(hote_pair if hote_pair and "://" not in (peer.endpoint or "")
                                      else None)
        if locale:
            adresses.insert(0, locale)
        if self.public_ip:
            adresses.append(self.public_ip)

        from ..media.packet import MediaCipher

        call_id = nouvel_identifiant()
        masquer = self._appel_masque(peer)
        secret = shared_secret(self.identity, peer.peer_id)
        session = CallSession(call_id, peer.peer_id,
                              derive_media_key(secret, call_id),
                              sortant=True, video=video,
                              on_state=self._on_call_state)
        try:
            port = await session.bind(
                self.config.get("network.transport_host", "0.0.0.0"))
            session.state = CallState.PROPOSE

            from ..media.pipeline import codecs_locaux
            adresses = [a for a in adresses if a not in ("0.0.0.0", "::", "")]
            rel = None
            if masquer:
                # Adresse cachée : un passage UDP sur notre relais, et AUCUNE de
                # nos adresses dans la proposition.
                rel, adresses, port_annonce = await self._passage_appel(session, call_id)
            else:
                port_annonce = port
            corps = nouvelle_proposition(
                call_id, video, port_annonce, adresses, codecs=codecs_locaux(),
                candidats=[] if masquer else await self._candidats_media(session), rel=rel,
                masque=masquer and rel is None)
            charge = ECCrypto.encrypt_for(corps, curve_public_key(peer.peer_id))
            session._proposition = charge          # gardée pour une relance
            via = await self._envoyer_signal(peer, charge, MessageType.CALL_OFFER)
            if via is None:
                self._journal_signal(call_id, peer, "proposition NON remise : correspondant injoignable")
                raise KernelError(f"{peer.label} est injoignable.")
        except Exception:
            await session.stop("échec de la proposition")
            raise

        self.calls[call_id] = session
        session.etape = "remis"
        self._journal_signal(call_id, peer, f"proposition remise ({via}) — adresses annoncées : "
                             + (", ".join(adresses) or "aucune") + f", port {port_annonce}")
        asyncio.ensure_future(self._limiter_sonnerie(call_id))
        asyncio.ensure_future(self._surveiller_accuse(call_id))
        self.bus.emit("call.outgoing", peer=peer, session=session)
        self.bus.emit("call.progress", session=session, etape="remis", peer=peer)
        return {"call_id": call_id, "peer": peer.label, "video": video,
                "port": port}

    async def answer_call(self, call_id: str, accepter: bool = True) -> dict:
        """Accepte ou refuse un appel entrant."""
        session = self.calls.get(call_id)
        if session is None:
            raise KernelError("Cet appel n'est plus en cours.")
        peer = self.registry.get(session.peer_id)

        from ..media.pipeline import codecs_locaux
        rel_reponse = None
        if accepter and (session.rel_distant is not None or session.masque_distant
                         or self._appel_masque(peer)):
            rel_reponse = await self._passage_reponse(session, peer)
        masque = session.relais_udp is not None or session.masque
        candidats = await self._candidats_media(session) if (accepter and not masque) else []
        corps = cbor2.dumps({"id": call_id, "ok": bool(accepter),
                             "port": session.port_local,
                             "codecs": codecs_locaux(),
                             "cand": candidats,
                             **({"rel": rel_reponse} if rel_reponse else {}),
                             **({"masque": True} if masque else {})}, canonical=True)
        if peer is not None:
            charge = ECCrypto.encrypt_for(corps, curve_public_key(peer.peer_id))
            via = await self._envoyer_signal(peer, charge, MessageType.CALL_ANSWER)
            self._journal_signal(call_id, peer, f"{'acceptation' if accepter else 'refus'} "
                                 f"{'remis' if via else 'NON remis'}{f' ({via})' if via else ''}")

        if not accepter:
            await session.stop("refusé")
            self.calls.pop(call_id, None)
            return {"call_id": call_id, "accepté": False}

        self._preparer_chemin(session, peer)
        await session.start()
        self._demarrer_media(session)
        self.bus.emit("call.active", peer=peer, session=session)
        return {"call_id": call_id, "accepté": True}

    async def end_call(self, call_id: str | None = None,
                       motif: str = "raccroché") -> int:
        """Raccroche un appel, ou tous s'il n'en est précisé aucun."""
        cibles = [call_id] if call_id else list(self.calls)
        termines = 0
        for identifiant in cibles:
            session = self.calls.pop(identifiant, None)
            if session is None:
                continue
            peer = self.registry.get(session.peer_id)
            if peer is not None:
                corps = cbor2.dumps({"id": identifiant, "motif": motif},
                                    canonical=True)
                charge = ECCrypto.encrypt_for(corps, curve_public_key(peer.peer_id))
                with contextlib.suppress(Exception):
                    await self._envoyer_signal(peer, charge, MessageType.CALL_END)
            resume = session.snapshot()
            self._arreter_media(session)
            if getattr(session, "passage_alloue", False):
                with contextlib.suppress(Exception):
                    await self.envoyer_au_relais({"op": "liberer", "appel": session.call_id})
            await session.stop(motif)
            self.bus.emit("call.ended", peer=peer, session=session, resume=resume)
            termines += 1
        return termines

    async def _on_call_offer(self, peer, msg) -> None:
        """
        Traite une proposition d'appel entrante.

        Un appel n'est jamais accepté d'office : il révèle l'adresse réseau des
        deux correspondants. Le nœud prépare la session et laisse l'utilisateur
        décider, comme pour un transfert de fichier.
        """
        from ...services.rendezvous import shared_secret

        try:
            proposition = lire_proposition(
                ECCrypto(self.identity.private_key).decrypt(msg.payload))
        except DecryptionError:
            self._journal_signal("", peer, "proposition d'appel reçue mais indéchiffrable")
            self._reject("DECRYPT_FAIL", peer.peer_id, "", -5.0)
            return
        except CallError as exc:
            # Écartée — mais l'appelant en est prévenu (il croyait sonner dans
            # le vide), et sans sanction : c'est un défaut de son poste, pas
            # une attaque. L'identifiant est relu tel quel pour la réponse.
            self._journal_signal("", peer, f"proposition d'appel reçue mais écartée : {exc}")
            self._reject("MALFORMED", peer.peer_id, "", 0.0)
            with contextlib.suppress(Exception):
                brut = cbor2.loads(ECCrypto(self.identity.private_key).decrypt(msg.payload))
                if isinstance(brut, dict) and isinstance(brut.get("id"), str) and len(brut["id"]) == 16:
                    await self._refuser_appel(peer, brut["id"], f"proposition illisible : {exc}")
            return

        deja = self.calls.get(proposition["id"])
        if deja is not None and deja.peer_id == peer.peer_id:
            # Relance de l'appelant (notre accusé s'est perdu) : on accuse à nouveau.
            if deja.state is CallState.SONNE and proposition.get("accuse"):
                await self._accuser_sonnerie(peer, deja.call_id)
            return
        en_cours = self.__dict__.setdefault("_offres_en_traitement", set())
        if proposition["id"] in en_cours:
            return          # relance arrivée pendant la ré-authentification : une seule sonnerie
        en_cours.add(proposition["id"])
        try:
            await self._traiter_proposition(peer, proposition)
        finally:
            en_cours.discard(proposition["id"])

    async def _traiter_proposition(self, peer, proposition: dict) -> None:
        from ...services.rendezvous import shared_secret
        self._journal_signal(proposition["id"], peer,
                             f"proposition d'appel {'vidéo' if proposition['video'] else 'audio'} reçue"
                             f" — adresses : {', '.join(proposition['adresses']) or 'aucune'}")

        if not peer.authenticated and self._est_connu(peer):
            # Correspondant connu, simplement oublié : l'authentification ne
            # survit pas au redémarrage. L'appelant, lui, nous croit encore
            # authentifiés et appelle ; on rejetait l'appel en silence — le
            # poste ne sonnait jamais. On le ré-authentifie, puis on sonne.
            await self._reauthentifier(peer)
        if not peer.authenticated:
            # Un inconnu ne doit pas pouvoir faire sonner un poste, ni obtenir
            # l'adresse réseau de son occupant. Mais l'appelant est prévenu,
            # au lieu de sonner dans le vide, et l'utilisateur est averti.
            connu = self._est_connu(peer)
            self._reject("PEER_UNTRUSTED", peer.peer_id, "", 0.0 if connu else -2.0)
            await self._refuser_appel(peer, proposition["id"], "non authentifié")
            self.bus.emit("call.refused_untrusted", peer=peer, connu=connu)
            return
        if any(s.actif for s in self.calls.values()):
            await self._refuser_appel(peer, proposition["id"], "occupé")
            return

        call_id = proposition["id"]
        cle = derive_media_key(shared_secret(self.identity, peer.peer_id), call_id)
        session = CallSession(call_id, peer.peer_id, cle, sortant=False,
                              video=proposition["video"],
                              on_state=self._on_call_state)
        await session.bind(self.config.get("network.transport_host", "0.0.0.0"))
        session.codecs_distants = proposition.get("codecs", ["pcm"])
        session.rel_distant = proposition.get("rel")
        session.masque_distant = bool(proposition.get("rel") or proposition.get("masque"))
        hote_pair = (peer.endpoint or "").rsplit(":", 1)[0].strip("[]")
        annoncees = [a for a in proposition["adresses"] if a not in ("0.0.0.0", "::", "")]
        session.set_remote(self._adresse_media(annoncees or ([hote_pair] if hote_pair else [])),
                           proposition["port"])
        session.candidats = self._candidats_utiles(
            proposition.get("candidats", []) + [
                (h, proposition["port"]) for h in (annoncees or ([hote_pair] if hote_pair else []))],
            (peer.endpoint or "").rsplit(":", 1)[0].strip("[]"))
        session.state = CallState.SONNE
        self.calls[call_id] = session
        asyncio.ensure_future(self._limiter_sonnerie(call_id))

        self.bus.emit("call.incoming", peer=peer, session=session,
                      video=proposition["video"])
        self._journal_signal(call_id, peer, "le poste sonne")
        if proposition.get("accuse"):
            await self._accuser_sonnerie(peer, call_id)

    async def _accuser_sonnerie(self, peer, call_id: str) -> None:
        """« Ça sonne chez moi » : l'appelant sait que sa proposition est arrivée."""
        corps = cbor2.dumps({"id": call_id, "etat": "sonne"}, canonical=True)
        charge = ECCrypto.encrypt_for(corps, curve_public_key(peer.peer_id))
        with contextlib.suppress(Exception):
            await self._envoyer_signal(peer, charge, MessageType.CALL_RINGING)

    async def _on_call_ringing(self, peer, msg) -> None:
        """L'appelé accuse réception : son poste sonne."""
        try:
            corps = cbor2.loads(ECCrypto(self.identity.private_key).decrypt(msg.payload))
        except Exception:
            self._reject("DECRYPT_FAIL", peer.peer_id, "", -2.0)
            return
        if not isinstance(corps, dict):
            return
        session = self.calls.get(str(corps.get("id", "")))
        if (session is None or session.peer_id != peer.peer_id or not session.sortant
                or session.state is not CallState.PROPOSE
                or getattr(session, "etape", "") == "sonne"):
            return
        session.etape = "sonne"
        self._journal_signal(session.call_id, peer, "le poste du correspondant sonne")
        self.bus.emit("call.progress", session=session, etape="sonne", peer=peer)

    async def _surveiller_accuse(self, call_id: str, delai_s: float = 6.0) -> None:
        """
        Sans accusé de sonnerie, la proposition est renvoyée une fois ; sans
        accusé ensuite, un correspondant récent (17.11+) est déclaré
        injoignable au lieu de « sonner » 30 s dans le vide. Un correspondant
        plus ancien ne sait pas accuser : l'appel continue, l'interface dit
        seulement qu'elle n'a pas de nouvelles.
        """
        await asyncio.sleep(delai_s)
        session = self.calls.get(call_id)
        if session is None or session.state is not CallState.PROPOSE \
                or getattr(session, "etape", "") == "sonne":
            return
        peer = self.registry.get(session.peer_id)
        if peer is None:
            return
        via = await self._envoyer_signal(peer, session._proposition, MessageType.CALL_OFFER)
        self._journal_signal(call_id, peer, f"pas d'accusé de sonnerie : proposition renvoyée "
                             f"({via or 'NON remise'})")
        session.etape = "relance"
        self.bus.emit("call.progress", session=session, etape="relance", peer=peer)
        await asyncio.sleep(delai_s)
        session = self.calls.get(call_id)
        if session is None or session.state is not CallState.PROPOSE \
                or getattr(session, "etape", "") == "sonne":
            return
        if self._version_au_moins(peer, "17.11"):
            self._journal_signal(call_id, peer, "toujours aucun accusé : appel arrêté (injoignable)")
            video = session.video
            await self.end_call(call_id, "injoignable")
            if self.config.get("calls.prevenir_injoignable", True):
                # Son poste ne sonnait pas : il ne saura rien de l'appel. Un mot
                # part par la messagerie (file hors ligne s'il le faut).
                with contextlib.suppress(Exception):
                    await self.send_text(peer.peer_id,
                                         f"📞 J'ai essayé de vous joindre "
                                         f"({'appel vidéo' if video else 'appel'} à "
                                         f"le {time.strftime('%d/%m/%Y à %H:%M')}).")
        else:
            session.etape = "sans_accuse"
            self.bus.emit("call.progress", session=session, etape="sans_accuse", peer=peer)

    async def _envoyer_signal(self, peer, charge: bytes, type_message) -> str | None:
        """
        Émet un message de signalisation d'appel, chiffré pour le correspondant.

        L'appel ne tentait que l'adresse directe, quand les messages essayaient
        aussi l'adresse .onion et le maillage : un correspondant joignable par
        message ne l'était pas forcément par appel. Retourne le chemin employé,
        ou None si aucun n'a abouti.
        """
        msg = Message.create(self.identity.peer_id, peer.peer_id, charge, type_message, ttl=60)
        await self.security.preparer(msg, self.identity.signing_key)
        brut = msg.to_bytes()
        if peer.endpoint and await self.transport.send(peer.endpoint, brut):
            return "direct" if not peer.endpoint.startswith("maille://") else "maillage"
        if peer.onion_address and await self.transport.send(peer.onion_address, brut):
            return "tor"
        if self.maillage is not None and self.maillage.actif \
                and not (peer.endpoint or "").startswith("maille://"):
            if await self.maillage.emettre(peer.peer_id, brut):
                return "maillage"
        return None

    def _journal_signal(self, call_id: str, peer, evenement: str) -> None:
        """
        Une ligne dans nkul-appels.log pour chaque étape de la signalisation.

        Le journal n'était écrit qu'à la fin d'un appel, et seulement par
        l'appelant : quand « l'autre nœud ne reçoit rien », rien ne disait
        si la proposition était partie, arrivée, écartée — ni pourquoi.
        """
        from .. import erreurs
        fichier = erreurs.chemin_journal()
        if fichier is None:
            return
        fichier = fichier.with_name("nkul-appels.log")
        nom = peer.label if peer is not None else "?"
        ligne = (f"{time.strftime('%Y-%m-%d %H:%M:%S')}  {nom} "
                 f"({call_id[:8] or '--------'})  {evenement}\n")
        try:
            with open(fichier, "a", encoding="utf-8") as sortie:
                sortie.write(ligne)
        except OSError:
            pass

    async def _refuser_appel(self, peer, call_id: str, motif: str) -> None:
        corps = cbor2.dumps({"id": call_id, "ok": False, "motif": motif},
                            canonical=True)
        charge = ECCrypto.encrypt_for(corps, curve_public_key(peer.peer_id))
        self._journal_signal(call_id, peer, f"appel refusé d'office : {motif}")
        with contextlib.suppress(Exception):
            await self._envoyer_signal(peer, charge, MessageType.CALL_ANSWER)

    async def _on_call_answer(self, peer, msg) -> None:
        """Traite l'acceptation ou le refus de notre proposition."""
        try:
            corps = cbor2.loads(
                ECCrypto(self.identity.private_key).decrypt(msg.payload))
        except Exception:
            self._reject("DECRYPT_FAIL", peer.peer_id, "", -5.0)
            return

        session = self.calls.get(str(corps.get("id", "")))
        if session is None or session.peer_id != peer.peer_id:
            return
        self._journal_signal(session.call_id, peer, "réponse reçue : " + (
            "acceptation" if corps.get("ok") else f"refus ({corps.get('motif', 'refusé')})"))
        if not corps.get("ok"):
            motif = str(corps.get("motif", "refusé"))
            self.calls.pop(session.call_id, None)
            await session.stop(motif)
            self.bus.emit("call.rejected", peer=peer, session=session, motif=motif)
            return

        port = corps.get("port")
        if not isinstance(port, int) or not (1 <= port <= 65535):
            return
        from ..network.relais import lire_udp
        rel = corps.get("rel")
        if session.relais_udp is None and isinstance(rel, dict):
            adresse = lire_udp(rel.get("udp"))
            jeton = rel.get("j")
            if adresse and isinstance(jeton, bytes) and len(jeton) == 16:
                # L'appelé cache son adresse : nous passons par son relais.
                session.relais_udp = (adresse, jeton)
        if corps.get("masque") and session.relais_udp is None:
            session.masque = True              # l'appelé n'a pas de passage UDP : messagerie
        if session.relais_udp is not None or session.masque:
            from ..media.pipeline import codecs_locaux  # noqa: F401
            session.codecs_distants = [c for c in corps.get("codecs", ["pcm"])
                                       if isinstance(c, str) and len(c) <= 8][:12] or ["pcm"]
            self._preparer_chemin(session, peer)
            await session.start()
            self._demarrer_media(session)
            self.bus.emit("call.active", peer=peer, session=session)
            return
        hote = (peer.endpoint or "").rsplit(":", 1)[0].strip("[]") or "127.0.0.1"
        session.codecs_distants = [c for c in corps.get("codecs", ["pcm"])
                                   if isinstance(c, str) and len(c) <= 8][:12] or ["pcm"]
        session.set_remote(self._adresse_media([hote]), port)
        from ..media.call import lire_candidats
        session.candidats = self._candidats_utiles(
            lire_candidats(corps.get("cand")) + [(hote, port)], hote)
        self._preparer_chemin(session, peer)
        await session.start()
        self._demarrer_media(session)
        self.bus.emit("call.active", peer=peer, session=session)

    def _noter_version(self, peer, msg) -> None:
        """Retient la version du correspondant ; prévient si elle diffère."""
        from ..protocol.handshake import version_annoncee
        import nkul

        sienne = version_annoncee(msg)
        precedente = getattr(peer, "version", None)
        peer.version = sienne or "antérieure à 15.1"
        if peer.version != nkul.__version__ and peer.version != precedente:
            self.bus.emit("peer.version", peer=peer, version=peer.version,
                          locale=nkul.__version__)

    def _verifier_preuve_groupe(self, peer, manifest):
        """
        Groupe auquel rattacher un fichier reçu — ou None s'il n'y a pas droit.

        La liste locale des membres est incomplète : on n'y connaît que ceux
        qui nous ont invités ou que l'on a invités. Ce qui fait un membre,
        c'est la possession de la clé du groupe — règle déjà appliquée aux
        messages. L'offre doit donc prouver cette possession.
        """
        groupe = self.groups.get(manifest.groupe_id)
        if groupe is None or not manifest.groupe_preuve:
            return None
        try:
            clair = self.groups.decrypt_from_group(groupe.group_id,
                                                   manifest.groupe_preuve)
        except Exception:
            return None
        if clair != manifest.transfer_id.encode("utf-8"):
            return None
        self._apprendre_membre(groupe, peer)
        return groupe

    def _apprendre_membre(self, groupe, peer) -> None:
        """Inscrit comme membre un expéditeur qui a prouvé détenir la clé."""
        if groupe is None or peer.peer_id in groupe.members:
            return
        groupe.members.add(peer.peer_id)
        try:
            self.groups_repo.save(groupe)
        except Exception:
            pass

    def _attente_de(self, peer_id: str) -> bool:
        """Ce nœud attend-il des données en masse de ce pair ?"""
        if any(t.peer_id == peer_id and t.direction == "in"
               and t.state not in ("offert", "refusé", "complet")
               for t in self.transfers.all()):
            return True
        if self._appel_actif_avec(peer_id) is not None:
            return True
        return bool(self.essaim is not None and self.essaim.attend_de(peer_id))

    def _connexion_attendue(self, origin: str | None, canal: str | None) -> bool:
        """
        La connexion d'arrivée est-elle de celles où des données sont attendues ?

        Connue AVANT l'ouverture du sceau — c'est tout l'intérêt : c'est ce qui
        permet de décider, dès l'entrée, si la preuve allégée est admissible.
        """
        t = self.transport
        if t is None:
            return False
        if origin and origin.startswith(("bt://", "sim://", "maille:")):
            # Lien de proximité (un voisin à quelques mètres) ou trame venue de
            # proche en proche : la preuve allégée suffit ; le quota par
            # correspondant, après la signature, borne chacun.
            return True
        if origin and origin.startswith("relais:"):
            # Remise par notre relais : l'expéditeur réel est encore scellé. On
            # admet la preuve allégée si ce nœud attend des données de quelqu'un
            # (transfert, appel, partage) — c'est le cas où elle est employée.
            return any(self._attente_de(p.peer_id) for p in self.registry.all())
        if canal is None:
            # Trame reçue sur une connexion que ce nœud a ouverte : il y a
            # contacté ce pair de lui-même, pour lui demander quelque chose.
            return bool(origin) and origin in getattr(t, "_outbound", {})
        if canal in getattr(t, "canaux_ecrits", ()):
            return True           # connexion sur laquelle ce nœud a écrit
        for point, c in getattr(t, "_retours", {}).items():
            if c != canal:
                continue
            pair = next((p for p in self.registry.all() if p.endpoint == point), None)
            if pair is not None and self._attente_de(pair.peer_id):
                return True
            if self.essaim is not None and any(
                    point in s.adresses for p in self.essaim.partages.values()
                    if not p.complet for s in p.sources.values()):
                return True
        return False

    def _trame_sollicitee(self, sender: str, msg) -> bool:
        """
        Trame attendue : un fragment d'un transfert accepté, une réponse de
        source à un téléchargement en cours, ou le courrier d'un correspondant
        connu et authentifié.
        """
        kind = msg.header.msg_type
        if kind is MessageType.FILE_CHUNK:
            return any(t.peer_id == sender and t.direction == "in"
                       and t.state not in ("offert", "refusé")
                       for t in self.transfers.all())
        essaim = getattr(self, "essaim", None)
        if essaim is not None and kind.value == "partage" and essaim.attend_de(sender):
            return True
        if kind.value == "media" and self._appel_actif_avec(sender) is not None:
            return True
        if kind is MessageType.RELAIS:
            # Notre relais nous écrit, ou l'un de nos inscrits écrit à son relais.
            client = getattr(self, "client_relais", None)
            if client is not None and ((client.relais and client.relais[0] == sender)
                                       or getattr(client, "_essai", None) == sender):
                return True
            serveur = getattr(self, "serveur_relais", None)
            if serveur is not None and serveur.inscrit(sender) is not None:
                return True
        peer = self.registry.get(sender)
        return bool(peer is not None and peer.authenticated and self._est_connu(peer))

    def _est_connu(self, peer) -> bool:
        """
        Correspondant que l'utilisateur a déjà adopté : nommé, approuvé, ajouté
        lui-même ou par carte, ou avec qui une conversation existe.
        """
        if peer.blocked:
            return False
        if peer.alias or peer.trusted or peer.source in ("manuel", "carte"):
            return True
        try:
            return bool(self.messages.conversation(peer.peer_id, 1))
        except Exception:
            return False

    async def _reauthentifier(self, peer, delai_s: float = 6.0) -> bool:
        """Relance l'authentification avec un pair et en attend l'issue."""
        if peer.authenticated:
            return True
        try:
            await self.connect(peer.peer_id)
        except Exception:
            return False
        fin = time.monotonic() + delai_s
        while time.monotonic() < fin and not peer.authenticated:
            await asyncio.sleep(0.1)
        return peer.authenticated

    async def _candidats_media(self, session: CallSession) -> list[str]:
        """
        Adresses où le correspondant pourra joindre le port média de cet appel.

          • locales — pour un correspondant du même réseau (ou de la même machine) ;
          • réflexive — l'adresse publique que STUN voit pour CE port ;
          • ouverte sur la box — si elle accepte d'ouvrir ce port en UDP.

        Sous Tor, aucune : révéler l'adresse réelle contredirait l'anonymat
        demandé ; l'appel passe alors par le relais de la messagerie.
        """
        if self.config.get("tor.enabled", False) or session.relais_udp is not None or session.masque:
            return []
        from ..network.discovery import adresses_locales
        from ...services.port_mapping import est_publique

        port = session.port_local
        candidats = [f"{ip}:{port}" for ip in sorted(adresses_locales())]
        serveurs = self.config.get("network.stun_servers") or []
        try:
            reflexive = await session.adresse_reflexive(serveurs)
        except Exception:
            reflexive = None
        if reflexive and est_publique(reflexive[0]):
            candidats.insert(0, f"{reflexive[0]}:{reflexive[1]}")
        if (self.ports_box is not None and self.etat_box.get("etat") == "ouvert"
                and self.etat_box.get("adresse_externe")):
            try:
                await self.ports_box.ouvrir(port, "UDP")
                session.port_box = port
                candidats.insert(0, f"{self.etat_box['adresse_externe']}:{port}")
            except Exception:
                pass
        return list(dict.fromkeys(candidats))[:8]

    def _candidats_utiles(self, candidats, hote_pair: str) -> list[tuple[str, int]]:
        """
        Adresses du correspondant qui méritent d'être sondées.

        La boucle locale (127.0.0.1) ne désigne le correspondant que s'il tourne
        sur CETTE machine ; sinon elle mènerait chez nous. On ne la garde que
        dans ce cas — où elle est alors le meilleur chemin, à l'abri du pare-feu.
        """
        import ipaddress
        from ..network.discovery import adresses_locales

        def bouclage(h):
            try:
                return ipaddress.ip_address(h).is_loopback
            except ValueError:
                return False

        locales = set(adresses_locales()) - {"127.0.0.1"}
        meme_machine = bouclage(hote_pair) or any(
            h in locales for h, _ in candidats if not bouclage(h))
        retenus = [(h, p) for h, p in candidats if meme_machine or not bouclage(h)]
        return list(dict.fromkeys(retenus))[:12]

    def _preparer_chemin(self, session: CallSession, peer) -> None:
        """Branche le relais par la messagerie, repli si l'UDP ne passe pas."""
        if peer is None or not self.config.get("calls.relais", True):
            return

        def relayer(datagramme: bytes) -> None:
            asyncio.ensure_future(self._relayer_media(peer, session.call_id, datagramme))

        session.relais = relayer

    async def _relayer_media(self, peer, call_id: str, datagramme: bytes) -> None:
        if not peer.endpoint:
            return
        msg = Message.create(self.identity.peer_id, peer.peer_id,
                             cbor2.dumps({"c": call_id, "d": datagramme}, canonical=True),
                             MessageType.MEDIA)
        # Trafic sollicité — l'appel est en cours et accepté : preuve allégée.
        await self.security.preparer(msg, self.identity.signing_key, allegee=True)
        with contextlib.suppress(Exception):
            await self.transport.send(peer.endpoint, msg.to_bytes())

    def _appel_actif_avec(self, peer_id: str):
        return next((s for s in self.calls.values()
                     if s.peer_id == peer_id and s.actif), None)

    def _adresse_media(self, candidates: list[str]) -> str:
        """
        Adresse à laquelle envoyer le flux média d'un correspondant.

        Une candidate qui désigne cette machine (adresse locale, IP publique de
        la box) est jointe par 127.0.0.1 : le pare-feu filtre souvent l'UDP
        entrant sur l'interface réseau, jamais sur la boucle locale. Le flux se
        cale de toute façon ensuite sur l'adresse d'où arrivent réellement les
        paquets authentifiés.
        """
        propres = self._adresses_propres()
        utiles = [c for c in candidates if c and c not in ("0.0.0.0", "::")]
        for candidate in utiles:
            if candidate in propres:
                return "127.0.0.1"
        return utiles[0] if utiles else "127.0.0.1"

    def _demarrer_media(self, session: CallSession) -> dict:
        """
        Ouvre micro, haut-parleur et, pour un appel vidéo, la caméra.

        C'était le maillon absent : sans lui, un appel « actif » circulait à
        vide. Chaque organe indisponible est rapporté à l'interface plutôt que
        de faire échouer l'appel — un appel sans caméra reste un appel.
        """
        from ..media.pipeline import AudioPipeline, VideoPipeline

        boucle = asyncio.get_running_loop()
        audio = AudioPipeline(
            session, boucle, opus_distant="opus" in session.codecs_distants,
            source=getattr(self, "_source_micro", None),
            sortie=getattr(self, "_sortie_son", None),
            on_niveau=lambda n: self.bus.emit("call.level", session=session, niveau=n),
            traitement={"echo": self.config.get("calls.annulation_echo", True),
                        "bruit": self.config.get("calls.reduction_bruit", False),
                        "gain": self.config.get("calls.gain_automatique", True)})
        def _micro_muet(muet: bool) -> None:
            self.bus.emit("call.micro_muet", session=session, muet=muet)
            if muet:
                session._noter(f"micro muet : {audio.stats.get('micro_db_max', '?')} dB au plus en 3 s")
                if not getattr(session, "_recherche_micro", None):
                    session._recherche_micro = asyncio.ensure_future(
                        self._trouver_micro_qui_capte(session, audio))
        audio.on_micro_muet = _micro_muet
        if getattr(self, "_fabrique_micro", None) is not None:
            audio.fabrique_micro = self._fabrique_micro          # essais
        session._on_frame = lambda _s, trame: audio.recevoir(trame)
        etat = {"audio": audio.demarrer()}

        video = None
        fabrique_video = getattr(self, "_fabrique_video", None)
        if session.video and fabrique_video is not None:
            # Hôte qui filme lui-même (Android : la caméra et l'affichage sont
            # du côté Kotlin) — même protocole, mêmes fragments, même débit.
            video = fabrique_video(session, boucle, voix=audio)
            session._on_video = lambda _s, paquet: video.recevoir(paquet)
            etat["video"] = video.demarrer()
        elif session.video:
            video = VideoPipeline(
                session, boucle, source=getattr(self, "_source_camera", None),
                reglages={"resolution_max": self.config.get("calls.resolution_max", "1080p"),
                          "codec_video": self.config.get("calls.codec_video", "auto"),
                          "ameliorer_image": self.config.get("calls.ameliorer_image", True)},
                on_local=lambda jpeg: self.bus.emit(
                    "call.video_local", session=session, image=jpeg),
                on_distant=lambda jpeg: self.bus.emit(
                    "call.video_remote", session=session, image=jpeg),
                voix=audio)                      # la voix d'abord : la vidéo cède sous charge
            session._on_video = lambda _s, paquet: video.recevoir(paquet)
            etat["video"] = video.demarrer()

        session.media = {"audio": audio, "video": video}
        # Conservé sur la session : l'événement part avant que l'interface
        # n'ait ouvert son panneau d'appel, qui le relira à l'ouverture.
        session.media_etat = etat
        self.bus.emit("call.media", session=session, etat=etat)
        return etat

    async def _trouver_micro_qui_capte(self, session: CallSession, audio) -> None:
        """
        Le micro de l'appel ne capte presque rien (17.15.1) : NKUL écoute chaque
        micro du poste, et bascule sur celui qui capte vraiment — comme le font
        d'autres logiciels. Le choix est retenu pour les appels suivants.
        Trois essais au plus par appel, espacés : il faut que l'on parle.
        """
        from ..media import peripheriques
        sonder = getattr(self, "_sonder_micros", None) or peripheriques.sonder_micros
        boucle = asyncio.get_running_loop()
        try:
            for essai in range(3):
                if not session.actif or not getattr(audio, "micro_muet", False):
                    return
                resultats = await boucle.run_in_executor(None, sonder)
                meilleur = peripheriques.meilleur_micro(resultats)
                actuel = getattr(audio.source, "peripherique", None)
                if meilleur is not None and meilleur["choix"] != actuel:
                    ok = await boucle.run_in_executor(None, audio.changer_micro, meilleur["choix"])
                    if ok:
                        session._noter(f"micro changé : {meilleur['choix']} ({meilleur['niveau_db']} dB)")
                        self.config.set("calls.micro", meilleur["choix"])
                        peripheriques.PREFERENCES["entree"] = meilleur["choix"]
                        with contextlib.suppress(Exception):
                            self.config.save()
                        self.bus.emit("call.micro_change", session=session, nom=meilleur["nom"],
                                      niveau=meilleur["niveau_db"])
                        return
                session._noter("recherche du micro : " + ("; ".join(
                    f"{r['choix']} {r['niveau_db']} dB" for r in resultats[:6]) or "aucun micro"))
                await asyncio.sleep(8)
        except asyncio.CancelledError:
            pass
        except Exception as exc:
            session._noter(f"recherche du micro impossible : {exc!r}")
        finally:
            session._recherche_micro = None

    def _ecrire_journal_appel(self, session: CallSession) -> None:
        """Ajoute le journal du chemin de cet appel à nkul-appels.log."""
        from .. import erreurs

        if getattr(session, "_journal_ecrit", False) or not getattr(session, "journal", None):
            return
        session._journal_ecrit = True
        fichier = erreurs.chemin_journal()
        if fichier is None:
            return
        fichier = fichier.with_name("nkul-appels.log")
        peer = self.registry.get(session.peer_id)
        entete = (f"==== {time.strftime('%Y-%m-%d %H:%M:%S')} — appel "
                  f"{'vidéo' if session.video else 'audio'} "
                  f"{'vers' if session.sortant else 'de'} "
                  f"{peer.label if peer else session.peer_id[:16]} ({session.call_id[:8]})")
        audio = (getattr(session, "media", None) or {}).get("audio")
        bilan = getattr(session, "_bilan_audio", None) or (audio.bilan() if audio is not None else [])
        try:
            if fichier.exists() and fichier.stat().st_size > 512_000:
                fichier.replace(fichier.with_suffix(".log.ancien"))
            with open(fichier, "a", encoding="utf-8") as sortie:
                sortie.write(entete + "\n" + "\n".join(session.journal + bilan) + "\n\n")
        except OSError:
            pass

    def _arreter_media(self, session: CallSession) -> None:
        port_box = getattr(session, "port_box", None)
        if port_box and self.ports_box is not None:
            session.port_box = None
            asyncio.ensure_future(self.ports_box.fermer("UDP", port_box))
        self._arreter_media_seul(session)

    def _arreter_media_seul(self, session: CallSession) -> None:
        media = getattr(session, "media", None) or {}
        recherche = getattr(session, "_recherche_micro", None)
        if recherche is not None:
            recherche.cancel()
        if media.get("audio") is not None:
            # Bilan du son (17.15.1), gardé pour le journal écrit à la fin.
            with contextlib.suppress(Exception):
                session._bilan_audio = media["audio"].bilan()
        for chaine in media.values():
            if chaine is not None:
                try:
                    chaine.arreter()
                except Exception:
                    pass
        session.media = None

    def active_call(self) -> CallSession | None:
        return next((s for s in self.calls.values() if s.actif), None)

    def _on_call_state(self, session, etat, motif) -> None:
        if etat is CallState.TERMINE:
            session._motif_fin = motif
            self._ecrire_journal_appel(session)
            self.enregistrer_appel(session)
        self.bus.emit("call.state", session=session, etat=etat.value, motif=motif)

    def _adresse_locale(self, vers: str | None = None) -> str | None:
        """
        Adresse de ce nœud sur son réseau, pour un appel sans passer dehors.

        Rapport du 30/10 : sur un réseau local SANS accès Internet, la route
        vers 8.8.8.8 n'existe pas — l'adresse locale restait inconnue, la
        proposition d'appel partait sans aucune adresse, et l'appelé l'écartait
        (« Aucune adresse candidate »). On demande d'abord la route vers le
        correspondant lui-même, puis vers Internet, puis les adresses de la
        machine.
        """
        import ipaddress
        import socket as _socket
        for cible in (vers, "8.8.8.8"):
            if not cible:
                continue
            with contextlib.suppress(Exception):
                if ipaddress.ip_address(cible).is_loopback:
                    continue
                with _socket.socket(_socket.AF_INET, _socket.SOCK_DGRAM) as sonde:
                    sonde.connect((cible, 9))
                    adresse = sonde.getsockname()[0]
                    if adresse and not adresse.startswith(("0.", "127.")):
                        return adresse
        with contextlib.suppress(Exception):
            for adresse in _socket.gethostbyname_ex(_socket.gethostname())[2]:
                if not adresse.startswith(("127.", "169.254.")):
                    return adresse
        return None

    def link_state(self, peer) -> str:
        """
        État du lien avec un pair, tel que l'interface doit le présenter.

        L'authentification est volontairement oubliée à chaque redémarrage —
        elle porte sur une session, pas sur une identité. L'interface doit donc
        distinguer « jamais authentifié » de « authentifié dans cette session »,
        au lieu de proposer indéfiniment de se connecter.
        """
        if peer is None:
            return "inconnu"
        if peer.blocked:
            return "bloqué"
        if peer.authenticated:
            connecte = (self.transport is not None and peer.endpoint
                        and self.transport.is_connected(peer.endpoint))
            return "connecté" if connecte else "authentifié"
        if peer.endpoint:
            return "joignable"
        return "sans adresse"

    def rotate_keys(self, ref: str | None = None) -> int:
        peer = self.registry.resolve(ref) if ref else None
        return self.sessions.rotate(peer.peer_id if peer else None)

    # ------------------------------------------------------------ persistance

    def _persist_peer(self, peer) -> None:
        if self.peers_repo is None:
            return
        self.peers_repo.upsert(
            peer.peer_id, endpoint=peer.endpoint, alias=peer.alias,
            onion_address=peer.onion_address, source=peer.source,
            trusted=peer.trusted, blocked=peer.blocked,
            reputation=self.security.reputation.score(peer.peer_id))

    def persist_all(self) -> None:
        for peer in self.registry.all():
            self._persist_peer(peer)
        if self.groups:
            for group in self.groups.list_groups():
                self.groups_repo.save(group)

    def _identite_clonee(self, adresse: str) -> None:
        """Un autre poste, sur ce réseau, utilise NOTRE identité (dossier copié)."""
        self.noter_acces(f"identité dupliquée : un autre poste ({adresse}) utilise la même "
                         "identité que ce nœud", gravite="alerte")
        self.bus.emit("identite.dupliquee", adresse=adresse)

    def _on_discovered(self, peer) -> None:
        self._persist_peer(peer)
        self.bus.emit("peer.discovered", peer=peer)

    # ------------------------------------------------------------- entretien

    async def _initial_probe(self) -> None:
        """Sonde les correspondants peu après le démarrage du transport."""
        with contextlib.suppress(Exception):
            await asyncio.sleep(1.0)
            await self.probe_peers()

    async def _maintenance_loop(self) -> None:
        """Tâches périodiques : sondes, purges, rotation, persistance."""
        interval = self.config.get("network.keepalive_interval", 60)
        last_rotation = time.time()
        rotation_period = self.config.get("security.session_rotation", 86400)
        while self.running:
            try:
                await asyncio.sleep(interval)
                if self.access.should_autolock():
                    self.access.lock()
                    self.bus.emit("access.locked", raison="inactivité")
                self.security.replay.purge()
                self.sessions.purge_expired()
                self.handshake.purge_expired()
                self.offline.purge_expired()
                await self.flush_offline()
                await self.probe_peers()
                self.persist_all()
                if time.time() - last_rotation > rotation_period:
                    rotated = self.sessions.rotate()
                    last_rotation = time.time()
                    if rotated:
                        self.bus.emit("keys.rotated", count=rotated)
            except asyncio.CancelledError:
                break
            except Exception:
                continue

    # ---------------------------------------------------------------- rapport

    def status(self) -> dict:
        uptime = int(time.time() - self.started_at) if self.started_at else 0
        return {
            "peer_id": self.identity.peer_id if self.identity else "—",
            "fingerprint": self.identity.fingerprint if self.identity else "—",
            "uptime": uptime,
            "transport": (f"ws://{self.transport.host}:{self.transport.port}"
                          if self.transport else "arrêté"),
            "connexions": len(self.transport.connections()) if self.transport else 0,
            "dht": self.dht.status(),
            "ipfs": self.ipfs.available,
            "tor": self.tor.status() if self.tor else {"actif": False},
            "tor_demande": bool(self.config.get("tor.enabled", False)),
            "public_ip": self.public_ip,
            "pairs": len(self.registry),
            "pairs_actifs": len(self.registry.alive()),
            "groupes": len(self.groups.list_groups()) if self.groups else 0,
            "sessions": len(self.sessions),
            "file_hors_ligne": self.offline.count() if self.offline else 0,
            "stats": dict(self.stats),
            "anonymat": self.anonymity_snapshot(),
            "accès": self.access.snapshot(),
            "cliquet": self.ratchets.snapshot() if self.ratchets else {},
            "mémoire": etat_durcissement(),
            "relais": self.etat_relais() if getattr(self, "client_relais", None) else {},
            "maillage": self.maillage.etat() if getattr(self, "maillage", None) else {},
        }

    def anonymity_snapshot(self) -> dict:
        """État de la couche d'anonymat, pour la commande /anon."""
        return {
            "actif": self.anonymity_enabled,
            "sauts": self.hops,
            "politique_relais": self.relay_policy,
            "relais_disponibles": len([
                p for p in self.registry.alive()
                if p.endpoint and p.authenticated
                and p.peer_id != self.identity.peer_id]),
            **self.anon_stats,
            **self.mixer.snapshot(),
        }

    # ------------------------------------------------------------------ arrêt

    async def shutdown(self) -> None:
        """Arrêt ordonné : vidage, fermeture, persistance."""
        self.running = False
        for task in self._tasks:
            task.cancel()
        self._tasks.clear()

        if getattr(self, "_point_acces", None) is not None:
            # Le réseau Wi-Fi ouvert par ce poste se ferme avec NKUL (17.15).
            with contextlib.suppress(Exception):
                self._point_acces.arreter()
        if getattr(self, "essaim", None) is not None:
            with contextlib.suppress(Exception):
                await self.essaim.fermer()
        with contextlib.suppress(Exception):
            await self.flush_offline()
        with contextlib.suppress(Exception):
            await self.mixer.stop()
        if getattr(self, "serveur_relais", None) is not None:
            self.serveur_relais.arreter()
        if getattr(self, "maillage", None) is not None:
            for lien in self.maillage.liens:
                with contextlib.suppress(Exception):
                    await lien.stop()
        if getattr(self, "client_relais", None) is not None and self.client_relais.inscrit:
            with contextlib.suppress(Exception):
                await asyncio.wait_for(self.envoyer_au_relais({"op": "quitter"}), 1.0)
        if self.discovery:
            await self.discovery.stop()
        if self.tor:
            with contextlib.suppress(Exception):
                await self.tor.deactivate()
        if self.ports_box is not None and self.ports_box.redirections:
            # Refermer ce qu'on a ouvert : un port laissé ouvert sur la box
            # après l'arrêt pointerait vers une machine qui n'écoute plus.
            await self.ports_box.fermer_tout()
        if self.transport:
            await self.transport.stop()
        await self.dht.stop()

        with contextlib.suppress(Exception):
            self.persist_all()

        # Après la persistance : l'état du cliquet a été scellé en base, les
        # copies en mémoire n'ont plus lieu d'être.
        with contextlib.suppress(Exception):
            self.effacer_secrets()
            self.log.log("info", "NODE_STOP")
        self.sessions.clear()
        if self.db:
            self.db.close()
        self.bus.emit("node.stopped")

    def panic(self) -> dict:
        """
        Effacement immédiat des secrets déchiffrables (commande /panic).

        Les sessions à cliquet sont effacées **en mémoire** avant d'être
        supprimées de la base : les retirer de la base seule laisserait de quoi
        déchiffrer dans le processus encore vivant.
        """
        cliquet = 0
        if self.ratchets is not None:
            for session in list(self.ratchets._sessions.values()):
                session.ratchet.close()
                cliquet += 1
            self.ratchets.tout_oublier()

        counts = {
            "sessions": self.sessions.clear(),
            "cliquet": cliquet,
            "groupes": self.groups.clear() if self.groups else 0,
            "messages": self.messages.clear() if self.messages else 0,
            "journal": self.log.clear() if self.log else 0,
        }
        if self.groups_repo:
            self.groups_repo.clear()
        if self.db:
            self.db.vacuum()
        return counts
