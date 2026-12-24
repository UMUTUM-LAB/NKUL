"""
nkul/core/network/relais.py — Adresse cachée : messagerie et appels par un relais.

Sans relais, se parler en pair-à-pair revient à se donner son adresse IP : la
connexion elle-même la révèle, et le flux d'un appel encore plus sûrement.
Avec un relais, chacun ne voit que l'adresse du relais.

Le relais est un nœud NKUL ordinaire qui accepte ce rôle : un correspondant de
confiance, ou un serveur (VPS) lancé par `python relais.py`. Il ne lit rien :

  * les messages qu'il fait suivre sont scellés et signés de bout en bout pour
    leur destinataire — il ne voit ni leur contenu, ni même leur expéditeur
    réel (le sceau couvre l'en-tête) ;
  * les paquets d'appel sont chiffrés et authentifiés (XSalsa20-Poly1305) par
    une clé que seuls les deux correspondants détiennent ; un paquet altéré par
    le relais est rejeté à l'arrivée.

Il voit, en revanche, QUI s'adresse à QUI et quand, ainsi que les deux
adresses IP : c'est pourquoi on choisit un relais à qui l'on fait confiance
(son propre serveur, ou un proche dont on a vérifié l'empreinte).

Adresse d'un client caché :   relais:<id du relais>@<hôte:port>/<id du client>

Protocole (type de message « relais », corps CBOR, opération « op ») :

  client → relais   inscrire                     je me fais joindre par toi
                    vers   {a, adr?, d}          fais suivre la trame d au pair a
                                                 (adr : son adresse, si je suis
                                                 ton inscrit et qu'il n'est pas
                                                 ton inscrit lui-même)
                    allouer {appel, suite?}      ouvre un passage UDP pour un appel
                    liberer {appel}
  relais → client   inscrit {ttl} | refus {motif}
                    de     {d}                    trame arrivée pour toi
                    alloue {appel, udp, jetons}

Passage UDP d'un appel : deux « jambes » liées. Chaque paquet porte en tête le
jeton (16 octets) de sa jambe ; le relais retient l'adresse d'où vient la jambe
et renvoie vers l'adresse de l'autre, SANS jeton. Une jambe peut aussi être
« fixe » : elle mène à un autre relais (celui du correspondant), avec le jeton
de celui-ci en préfixe — l'appel traverse alors deux relais, et aucun des
correspondants n'apprend l'adresse de l'autre.
"""

from __future__ import annotations

import asyncio
import contextlib
import secrets
import time
from dataclasses import dataclass, field

import cbor2

from .proximite import est_proche

PREFIXE = "relais:"
TAILLE_JETON = 16
DUREE_INSCRIPTION_S = 90           # le client renouvelle toutes les 30 s
INTERVALLE_RENOUVELLEMENT_S = 30
INACTIVITE_ALLOCATION_S = 120
MAX_ALLOCATIONS_PAR_CLIENT = 6
MAX_ALLOCATIONS = 400
MAX_INSCRITS = 2000
REAPPRENTISSAGE_S = 5.0            # une jambe muette depuis 5 s peut changer d'adresse


class RelaisError(Exception):
    pass


# ------------------------------------------------------------------ adresses

def adresse_relais(relais_id: str, relais_endpoint: str, client_id: str) -> str:
    return f"{PREFIXE}{relais_id}@{relais_endpoint}/{client_id}"


def lire_adresse(adresse: str | None) -> tuple[str, str, str] | None:
    """(id du relais, adresse du relais, id du client) — ou None."""
    if not adresse or not adresse.startswith(PREFIXE):
        return None
    reste = adresse[len(PREFIXE):]
    relais_id, at, suite = reste.partition("@")
    endpoint, slash, client_id = suite.rpartition("/")
    if not (at and slash and relais_id and endpoint and client_id) or ":" not in endpoint:
        return None
    if len(relais_id) != 64 or len(client_id) != 64:
        return None
    return relais_id, endpoint, client_id


def est_cachee(adresse: str | None) -> bool:
    return bool(adresse) and adresse.startswith(PREFIXE)


# ------------------------------------------------------------- passage UDP

@dataclass
class Jambe:
    jeton: bytes
    client: str                                  # qui l'a demandée
    adresse: tuple[str, int] | None = None       # apprise du premier paquet
    fixe: tuple[tuple[str, int], bytes] | None = None   # vers un autre relais, avec son jeton
    vu: float = field(default_factory=time.monotonic)
    paquets: int = 0
    octets: int = 0


@dataclass
class Allocation:
    appel: str
    client: str
    a: Jambe
    b: Jambe
    creee: float = field(default_factory=time.monotonic)

    def autre(self, jambe: Jambe) -> Jambe:
        return self.b if jambe is self.a else self.a


class PassageUDP(asyncio.DatagramProtocol):
    """Le port UDP du relais : fait suivre les paquets d'appel d'une jambe à l'autre."""

    def __init__(self) -> None:
        self.transport = None
        self.jambes: dict[bytes, tuple[Allocation, Jambe]] = {}
        self.fixes: dict[tuple[str, int], tuple[Allocation, Jambe]] = {}
        self.allocations: dict[str, Allocation] = {}
        self.stats = {"paquets": 0, "octets": 0, "inconnus": 0, "allocations": 0}

    def connection_made(self, transport) -> None:
        self.transport = transport

    @property
    def port(self) -> int:
        return self.transport.get_extra_info("sockname")[1] if self.transport else 0

    def allouer(self, client: str, appel: str,
                suite: tuple[tuple[str, int], bytes] | None = None) -> Allocation:
        self.nettoyer()
        if sum(1 for a in self.allocations.values() if a.client == client) >= MAX_ALLOCATIONS_PAR_CLIENT:
            raise RelaisError("trop de passages ouverts pour ce client")
        if len(self.allocations) >= MAX_ALLOCATIONS:
            raise RelaisError("relais saturé")
        cle = f"{client}:{appel}"
        if cle in self.allocations:
            return self.allocations[cle]
        a = Jambe(secrets.token_bytes(TAILLE_JETON), client)
        b = Jambe(secrets.token_bytes(TAILLE_JETON), client, fixe=suite)
        allocation = Allocation(appel, client, a, b)
        self.allocations[cle] = allocation
        self.jambes[a.jeton] = (allocation, a)
        self.jambes[b.jeton] = (allocation, b)
        if suite is not None:
            self.fixes[suite[0]] = (allocation, b)
        self.stats["allocations"] += 1
        return allocation

    def liberer(self, client: str, appel: str) -> bool:
        allocation = self.allocations.pop(f"{client}:{appel}", None)
        if allocation is None:
            return False
        for jambe in (allocation.a, allocation.b):
            self.jambes.pop(jambe.jeton, None)
            if jambe.fixe is not None:
                self.fixes.pop(jambe.fixe[0], None)
        return True

    def nettoyer(self) -> None:
        maintenant = time.monotonic()
        for cle, allocation in list(self.allocations.items()):
            if maintenant - max(allocation.a.vu, allocation.b.vu, allocation.creee) > INACTIVITE_ALLOCATION_S:
                self.liberer(allocation.client, allocation.appel)

    def datagram_received(self, data: bytes, addr) -> None:
        adresse = (addr[0], addr[1])
        maintenant = time.monotonic()
        # Retour d'un relais suivant (jambe fixe) : pas de jeton, reconnu à l'adresse.
        trouve = self.fixes.get(adresse)
        if trouve is not None:
            allocation, jambe = trouve
            charge = data
        else:
            trouve = self.jambes.get(bytes(data[:TAILLE_JETON]))
            if trouve is None:
                self.stats["inconnus"] += 1
                return
            allocation, jambe = trouve
            charge = data[TAILLE_JETON:]
            # Adresse de la jambe : apprise du premier paquet, puis verrouillée —
            # un tiers qui aurait deviné le jeton ne détourne pas un flux vivant.
            if jambe.adresse != adresse:
                if jambe.adresse is None or maintenant - jambe.vu > REAPPRENTISSAGE_S:
                    jambe.adresse = adresse
                else:
                    self.stats["inconnus"] += 1
                    return
        jambe.vu = maintenant
        jambe.paquets += 1
        jambe.octets += len(charge)
        autre = allocation.autre(jambe)
        if autre.fixe is not None:
            destination, prefixe = autre.fixe
            sortie = prefixe + charge
        elif autre.adresse is not None:
            destination, sortie = autre.adresse, charge
        else:
            return                                   # l'autre jambe n'a pas encore parlé
        if self.transport is not None:
            self.transport.sendto(sortie, destination)
            self.stats["paquets"] += 1
            self.stats["octets"] += len(sortie)


# ------------------------------------------------------------------ serveur

class ServeurRelais:
    """Le rôle de relais d'un nœud : inscriptions, acheminement, passages UDP."""

    def __init__(self, noyau) -> None:
        self.noyau = noyau
        self.inscrits: dict[str, dict] = {}
        self.passage: PassageUDP | None = None
        self._transport_udp = None
        self.stats = {"inscriptions": 0, "trames": 0, "octets": 0, "refus": 0}

    @property
    def politique(self) -> str:
        return self.noyau.config.get("relais.servir", "contacts")

    def accepte(self, pair_id: str) -> bool:
        """
        « off » : personne. « approuves » : correspondants dont l'empreinte est
        vérifiée. « contacts » (défaut) : correspondants connus et authentifiés.
        « tous » : quiconque — pour un serveur dédié ; la liste blanche, si elle
        est active, s'applique encore.
        """
        politique = self.politique
        if politique == "off":
            return False
        peer = self.noyau.registry.get(pair_id)
        if peer is not None and peer.blocked:
            return False
        if not self.noyau.liste_blanche_admet(pair_id):
            return False
        if politique == "tous":
            return True
        if peer is None or not peer.authenticated:
            return False
        if politique == "approuves":
            return bool(peer.trusted)
        return bool(peer.trusted or peer.alias or peer.source in ("manuel", "carte"))

    async def demarrer_udp(self, hote: str = "0.0.0.0", port: int = 0) -> int:
        if self.passage is not None:
            return self.passage.port
        boucle = asyncio.get_running_loop()
        self._transport_udp, self.passage = await boucle.create_datagram_endpoint(
            PassageUDP, local_addr=(hote, port))
        return self.passage.port

    def arreter(self) -> None:
        if self._transport_udp is not None:
            self._transport_udp.close()
            self._transport_udp = None
            self.passage = None

    def inscrit(self, pair_id: str) -> dict | None:
        fiche = self.inscrits.get(pair_id)
        if fiche is None:
            return None
        if time.monotonic() - fiche["vu"] > DUREE_INSCRIPTION_S:
            self.inscrits.pop(pair_id, None)
            return None
        return fiche

    async def recevoir(self, pair_id: str, corps: dict, retour: str | None, canal: str | None) -> None:
        op = corps.get("op")
        if op == "inscrire":
            client = getattr(self.noyau, "client_relais", None)
            mutuel = bool(client is not None and client.inscrit and client.relais
                          and client.relais[0] == pair_id
                          and self.noyau.identity.peer_id < pair_id)
            # Deux nœuds qui se choisissent mutuellement pour relais : un seul des deux
            # sens est gardé (celui du plus petit identifiant vers le plus grand).
            if mutuel or not self.accepte(pair_id) or (
                    pair_id not in self.inscrits and len(self.inscrits) >= MAX_INSCRITS):
                self.stats["refus"] += 1
                await self._repondre(pair_id, retour, canal, {"op": "refus", "motif": "relais refusé"})
                self.noyau.noter_acces("relais refusé", pair_id, retour)
                return
            nouveau = pair_id not in self.inscrits
            self.inscrits[pair_id] = {"retour": retour, "canal": canal, "vu": time.monotonic(),
                                      "depuis": self.inscrits.get(pair_id, {}).get("depuis", time.time())}
            if nouveau:
                self.stats["inscriptions"] += 1
                self.noyau.noter_acces("inscription au relais", pair_id, retour)
            reponse = {"op": "inscrit", "ttl": DUREE_INSCRIPTION_S}
            publique = adresse_internet_noeud(self.noyau)
            if publique:
                # 17.18 : l'adresse où l'on nous joint depuis Internet. Le client
                # s'en sert pour son adresse cachée — celle par laquelle il s'est
                # inscrit est souvent locale, inutile hors de la maison.
                reponse["pub"] = publique
            await self._repondre(pair_id, retour, canal, reponse)
            return
        if op == "quitter":
            self.inscrits.pop(pair_id, None)
            return
        fiche = self.inscrit(pair_id)
        if op == "vers":
            await self._faire_suivre(pair_id, fiche, corps)
            return
        if op == "allouer":
            if fiche is None:
                await self._repondre(pair_id, retour, canal, {"op": "refus", "motif": "non inscrit"})
                return
            await self._allouer(pair_id, fiche, corps)
            return
        if op == "liberer" and self.passage is not None:
            self.passage.liberer(pair_id, str(corps.get("appel", "")))

    async def _faire_suivre(self, emetteur: str, fiche_emetteur: dict | None, corps: dict) -> None:
        donnees = corps.get("d")
        cible = corps.get("a")
        if not isinstance(donnees, bytes) or len(donnees) > 2_000_000:
            return
        if cible is not None and not isinstance(cible, str):
            return
        fiche_cible = self.inscrit(cible) if cible else None
        if fiche_cible is not None:
            # Le destinataire est inscrit ici : remis par la connexion qu'il tient ouverte.
            # Quiconque peut écrire à un inscrit (c'est le but) ; le relais n'est pas
            # pour autant un relais ouvert : la trame ne va QU'À l'inscrit.
            ok = await self.noyau.envoyer_relais(cible, fiche_cible, {"op": "de", "d": donnees})
        elif fiche_emetteur is not None and isinstance(corps.get("adr"), str):
            # Sortie pour un inscrit qui cache son adresse : le relais émet à sa place.
            # Réservé aux inscrits — sans quoi ce serait un relais ouvert à tous.
            ok = await self.noyau.transport.send(corps["adr"], donnees)
        else:
            self.stats["refus"] += 1
            return
        if ok:
            self.stats["trames"] += 1
            self.stats["octets"] += len(donnees)

    async def _allouer(self, client: str, fiche: dict, corps: dict) -> None:
        appel = str(corps.get("appel", ""))[:32]
        suite = None
        brut = corps.get("suite")
        if isinstance(brut, dict) and isinstance(brut.get("udp"), str) and isinstance(brut.get("j"), bytes):
            hote, _, port = brut["udp"].rpartition(":")
            if port.isdigit() and len(brut["j"]) == TAILLE_JETON:
                suite = ((hote.strip("[]"), int(port)), brut["j"])
        try:
            if self.passage is None:
                await self.demarrer_udp(self.noyau.config.get("network.transport_host", "0.0.0.0"),
                                        int(self.noyau.config.get("relais.port_udp", 0) or 0))
            allocation = self.passage.allouer(client, appel, suite)
        except (RelaisError, OSError) as erreur:
            await self.noyau.envoyer_relais(client, fiche, {"op": "refus", "motif": str(erreur), "appel": appel})
            return
        await self.noyau.envoyer_relais(client, fiche, {
            "op": "alloue", "appel": appel, "udp": f"{self.noyau.hote_public()}:{self.passage.port}",
            "jetons": [allocation.a.jeton, allocation.b.jeton]})

    async def _repondre(self, pair_id: str, retour: str | None, canal: str | None, corps: dict) -> None:
        await self.noyau.envoyer_relais(pair_id, {"retour": retour, "canal": canal}, corps)

    def etat(self) -> dict:
        return {"politique": self.politique,
                "inscrits": [p for p in list(self.inscrits) if self.inscrit(p)],
                "passages": len(self.passage.allocations) if self.passage else 0,
                "port_udp": self.passage.port if self.passage else 0,
                **self.stats,
                **({"udp_" + k: v for k, v in self.passage.stats.items()} if self.passage else {})}


# ------------------------------------------------------------------ client

class ClientRelais:
    """Le nœud qui cache son adresse : inscription, renouvellement, allocations."""

    def __init__(self, noyau) -> None:
        self.noyau = noyau
        self.relais: tuple[str, str] | None = None        # (id, adresse) du relais retenu
        self.inscrit = False
        self.essais: dict[str, float] = {}                 # relais refusés récemment
        self._attente_inscription: asyncio.Future | None = None
        self._allocations: dict[str, asyncio.Future] = {}
        self.depuis = 0.0
        self.valable_jusqua = 0.0                          # fin de validité chez le relais
        self._essai: str | None = None                     # relais sollicité en ce moment
        self.publique: str | None = None                   # adresse Internet du relais (17.18)

    @property
    def adresse(self) -> str | None:
        if not (self.inscrit and self.relais):
            return None
        # L'adresse Internet du relais, s'il en a une : c'est elle que nos
        # correspondants hors de notre réseau local peuvent joindre.
        return adresse_relais(self.relais[0], self.publique or self.relais[1],
                              self.noyau.identity.peer_id)

    def candidats(self) -> list[tuple[str, str]]:
        """Relais à essayer, par ordre de préférence : serveurs choisis, puis proches vérifiés."""
        retenus: list[tuple[str, str]] = []
        for texte in self.noyau.config.get("relais.serveurs", []) or []:
            if isinstance(texte, str) and "@" in texte:
                ident, _, endpoint = texte.partition("@")
                if len(ident) == 64 and ":" in endpoint:
                    pair = self.noyau.registry.get(ident)
                    if pair is not None and pair.adresse_internet and pair.adresse_internet != endpoint:
                        # Le relais nous a dit sa nouvelle adresse (box redémarrée) :
                        # elle passe avant celle, peut-être périmée, des réglages.
                        retenus.append((ident, pair.adresse_internet))
                    retenus.append((ident, endpoint))
        if self.noyau.config.get("relais.proches", True):
            proches = [p for p in self.noyau.registry.all()
                       if p.authenticated and not p.blocked
                       and ((p.endpoint and not est_cachee(p.endpoint)) or p.adresse_internet)
                       and self.noyau._version_au_moins(p, "17.7")]
            # Un proche qui a annoncé une adresse Internet est un vrai relais :
            # il passe devant ceux qu'on ne joint que sur le réseau local.
            proches.sort(key=lambda p: (not p.adresse_internet, not p.trusted, -(p.last_seen or 0)))
            for p in proches:
                retenus += [(p.peer_id, a) for a in adresses_pour(p)]
        maintenant = time.monotonic()
        vus, resultat = set(), []
        for ident, endpoint in retenus:
            if (ident, endpoint) in vus or ident == self.noyau.identity.peer_id:
                continue
            if maintenant - self.essais.get(ident, -1e9) < 120:
                continue
            vus.add((ident, endpoint))
            resultat.append((ident, endpoint))
        return resultat

    async def inscrire(self, delai_s: float = 6.0) -> bool:
        """
        Cherche un relais qui accepte ; retourne True une fois inscrit.

        Rapport 17.10 : « adresse visible » et « adresse cachée » alternaient
        sans raison. Un seul renouvellement sans réponse (relais occupé, trame
        perdue) faisait tomber l'état à « visible », puis la recherche d'un
        autre relais le refaisait passer à « cachée ». Or l'inscription reste
        valable chez le relais 90 s : tant qu'elle court, on reste caché, on
        réessaie, et l'on n'abandonne le relais qu'une fois un autre trouvé.
        """
        maintenant = time.monotonic()
        if self.relais is not None and self.inscrit:
            for _ in range(2):                         # une trame perdue n'est pas une panne
                if await self._inscrire_aupres(*self.relais, delai_s):
                    return True
            for ident, endpoint in self.candidats():
                if (ident, endpoint) == self.relais:
                    continue                            # même relais, autre adresse : essayée (17.18)
                if await self._inscrire_aupres(ident, endpoint, delai_s):
                    return True                         # relais remplacé sans passer par « visible »
                self.essais[ident] = time.monotonic()
            if maintenant < self.valable_jusqua:
                return True                            # toujours caché : l'inscription court encore
        else:
            for ident, endpoint in self.candidats():
                if await self._inscrire_aupres(ident, endpoint, delai_s):
                    return True
                self.essais[ident] = time.monotonic()
        self.inscrit = False
        return False

    async def _inscrire_aupres(self, ident: str, endpoint: str, delai_s: float) -> bool:
        """Une demande d'inscription ; ne touche à l'état que si elle aboutit."""
        boucle = asyncio.get_running_loop()
        self._attente_inscription = boucle.create_future()
        self._essai = ident
        try:
            if not await self.noyau.envoyer_a_un_relais(ident, endpoint, {"op": "inscrire"}):
                return False
            try:
                reponse = await asyncio.wait_for(self._attente_inscription, delai_s)
            except asyncio.TimeoutError:
                return False
        finally:
            self._essai = None
        if reponse.get("op") != "inscrit":
            if self.relais is not None and self.relais[0] == ident:
                self.inscrit = False                   # refus explicite de NOTRE relais
            return False
        if not (self.inscrit and self.relais and self.relais[0] == ident):
            self.depuis = time.time()
        publique = adresse_publique_valide(reponse.get("pub"))
        self.publique = publique
        if publique:
            pair = self.noyau.registry.get(ident)
            if pair is not None and pair.adresse_internet != publique:
                pair.adresse_internet = publique
                memoriser = getattr(self.noyau, "memoriser_adresse_internet", None)
                if memoriser is not None:
                    memoriser(pair)
        self.relais = (ident, endpoint)
        self.inscrit = True
        self.valable_jusqua = time.monotonic() + DUREE_INSCRIPTION_S - 10
        return True

    def sur_reponse(self, emetteur: str, corps: dict) -> bool:
        """Réponse d'un relais. Retourne False si elle ne vient pas de NOTRE relais."""
        op = corps.get("op")
        if (emetteur == self._essai and op in ("inscrit", "refus")
                and corps.get("appel") is None and self._attente_inscription is not None
                and not self._attente_inscription.done()):
            self._attente_inscription.set_result(corps)   # relais à l'essai
            return True
        if self.relais is None or emetteur != self.relais[0]:
            return False
        if op in ("inscrit", "refus") and corps.get("appel") is None:
            if self._attente_inscription is not None and not self._attente_inscription.done():
                self._attente_inscription.set_result(corps)
            elif op == "refus":
                self.inscrit = False
        elif op in ("alloue", "refus"):
            attente = self._allocations.pop(str(corps.get("appel", "")), None)
            if attente is not None and not attente.done():
                attente.set_result(corps)
        return True

    async def allouer(self, appel: str, suite: dict | None = None, delai_s: float = 5.0) -> dict | None:
        """Passage UDP pour un appel : {udp: "hôte:port", jetons: [le mien, celui de l'autre]}."""
        if not self.inscrit:
            return None
        attente = asyncio.get_running_loop().create_future()
        self._allocations[appel] = attente
        corps = {"op": "allouer", "appel": appel}
        if suite:
            corps["suite"] = suite
        if not await self.noyau.envoyer_au_relais(corps):
            return None
        with contextlib.suppress(asyncio.TimeoutError):
            reponse = await asyncio.wait_for(attente, delai_s)
            if reponse.get("op") == "alloue":
                jetons = reponse.get("jetons")
                if (isinstance(jetons, list) and len(jetons) == 2
                        and all(isinstance(j, bytes) and len(j) == TAILLE_JETON for j in jetons)
                        and isinstance(reponse.get("udp"), str)):
                    return {"udp": reponse["udp"], "jetons": jetons}
        return None


def lire_udp(texte) -> tuple[str, int] | None:
    if not isinstance(texte, str) or ":" not in texte:
        return None
    hote, _, port = texte.rpartition(":")
    if not port.isdigit() or not 1 <= int(port) <= 65535:
        return None
    return hote.strip("[]"), int(port)


def adresse_publique_valide(texte) -> str | None:
    """« hôte:port » joignable depuis Internet (ni privé, ni caché), ou None."""
    if not isinstance(texte, str) or len(texte) > 80 or est_cachee(texte) or est_proche(texte):
        return None
    if lire_udp(texte) is None or adresse_privee(texte):
        return None
    import ipaddress
    with contextlib.suppress(ValueError):
        if not ipaddress.ip_address(texte.rsplit(":", 1)[0].strip("[]")).is_global:
            return None                      # 100.64/10 (CGNAT), réservées… : non routables
    return texte


def adresse_internet_noeud(noyau) -> str | None:
    """
    Adresse où l'on joint CE nœud depuis Internet (17.18) : son nom fixe
    (DynDNS) s'il en a un, sinon l'adresse publique de la box — seulement si
    le port y est réellement ouvert. None derrière un CGNAT ou un port fermé.
    """
    config = getattr(noyau, "config", None)
    transport = getattr(noyau, "transport", None)
    port = getattr(transport, "port", None)
    nom = str(config.get("relais.nom_public", "") or "").strip() if config else ""
    if nom and port:
        return adresse_publique_valide(nom if ":" in nom else f"{nom}:{port}")
    return adresse_publique_valide(getattr(noyau, "adresse_publique", None))


def adresses_pour(pair) -> list[str]:
    """Adresses d'un pair pour l'atteindre comme relais : la locale si l'on y est, puis l'Internet."""
    from .discovery import adresses_locales
    from .transport import ordonner_adresses
    adresses = [a for a in (pair.endpoint, pair.adresse_internet)
                if a and not est_cachee(a)]
    return ordonner_adresses(list(dict.fromkeys(adresses)), adresses_locales())


def encoder(corps: dict) -> bytes:
    return cbor2.dumps(corps, canonical=True)


# ------------------------------------------------------------ transport enveloppant

def adresse_privee(endpoint: str) -> bool:
    """Adresse de boucle locale ou de réseau privé : rien de public à cacher."""
    import ipaddress
    hote = endpoint.rsplit(":", 1)[0].strip("[]") if ":" in endpoint else endpoint
    if hote.startswith(("ws://", "wss://")):
        return False
    try:
        ip = ipaddress.ip_address(hote)
    except ValueError:
        return hote.endswith(".onion") or hote == "localhost"
    return ip.is_private or ip.is_loopback or ip.is_link_local


class TransportRelaye:
    """
    Enveloppe le transport réel : les adresses « relais:… » passent par leur
    relais, et, quand ce nœud cache son adresse, ses propres envois aussi.

    Tout le reste (port, canaux de retour, connexions) est délégué tel quel au
    transport réel, qui reste accessible par `.interne`.
    """

    _PROPRES = {"interne", "noyau"}

    def __init__(self, interne, noyau) -> None:
        object.__setattr__(self, "interne", interne)
        object.__setattr__(self, "noyau", noyau)

    def __getattr__(self, nom):
        return getattr(self.interne, nom)

    def __setattr__(self, nom, valeur):
        # Ce que l'enveloppe définit elle-même (send, is_connected…) se remplace
        # sur elle — un espion de test qui remplace `send` doit voir les envois.
        if nom in self._PROPRES or hasattr(type(self), nom):
            object.__setattr__(self, nom, valeur)
        else:
            setattr(self.interne, nom, valeur)

    def _cache(self) -> bool:
        client = getattr(self.noyau, "client_relais", None)
        return bool(client is not None and client.inscrit and client.relais
                    and self.noyau.config.get("relais.adresse_cachee", True))

    async def send(self, endpoint: str, data: bytes, canal: str | None = None) -> bool:
        noyau = self.noyau
        maillage = getattr(noyau, "maillage", None)
        if est_proche(endpoint):
            # Sans Internet : lien de proximité direct, ou maillage de proche en proche.
            if maillage is None:
                return False
            if endpoint.startswith("maille://"):
                return await maillage.emettre(endpoint[len("maille://"):], data)
            lien = maillage.lien_pour(endpoint)
            return bool(lien) and await lien.send(endpoint, data)
        cible = lire_adresse(endpoint)
        client = getattr(noyau, "client_relais", None)
        mon_relais = client.relais if (client is not None and client.inscrit) else None
        if cible is not None:
            relais_id, relais_endpoint, client_id = cible
            if client_id == noyau.identity.peer_id:
                return False
            if relais_id == noyau.identity.peer_id:
                # Nous sommes NOUS-MÊMES le relais de ce correspondant : remise directe.
                fiche = noyau.serveur_relais.inscrit(client_id)
                if fiche is not None:
                    return await noyau.envoyer_relais(client_id, fiche, {"op": "de", "d": data})
                # Inscription perdue (nous avons redémarré) : si ce correspondant nous a
                # écrit depuis, la connexion qu'il a ouverte sert de canal de retour.
                if canal is None:
                    return await self.interne.send(endpoint, data)
                return await self.interne.send(endpoint, data, canal)
            corps = {"op": "vers", "a": client_id, "d": data}
            if self._cache() and mon_relais and mon_relais[0] != relais_id:
                # Je me cache moi aussi : mon relais fait suivre jusqu'au sien.
                corps["adr"] = endpoint
                return await noyau.envoyer_au_relais(corps)
            return await noyau.envoyer_a_un_relais(relais_id, relais_endpoint, corps)
        if (self._cache() and mon_relais and endpoint != mon_relais[1]
                and (noyau.config.get("relais.pour_reseau_local", False) or not adresse_privee(endpoint))):
            return await noyau.envoyer_au_relais({"op": "vers", "adr": endpoint, "d": data})
        if canal is None:
            ok = await self.interne.send(endpoint, data)
        else:
            ok = await self.interne.send(endpoint, data, canal)
        if ok:
            return True
        # 17.18 : l'adresse connue de ce pair est souvent celle du réseau local
        # où on l'a rencontré (192.168…). Hors de ce réseau, elle ne mène nulle
        # part : on essaie son adresse Internet, s'il en a annoncé une.
        repli = self._adresse_internet_de(endpoint)
        if repli:
            return await self.send(repli, data)
        return False

    def _adresse_internet_de(self, endpoint: str) -> str | None:
        registre = getattr(self.noyau, "registry", None)
        if registre is None:
            return None
        for pair in registre.all():
            if pair.endpoint == endpoint and pair.adresse_internet \
                    and pair.adresse_internet != endpoint and not pair.blocked:
                return pair.adresse_internet
        return None

    def is_connected(self, endpoint: str) -> bool:
        if est_proche(endpoint) and not endpoint.startswith("maille://"):
            maillage = getattr(self.noyau, "maillage", None)
            lien = maillage.lien_pour(endpoint) if maillage else None
            return bool(lien) and lien.is_connected(endpoint)
        if endpoint and endpoint.startswith("maille://"):
            return False
        cible = lire_adresse(endpoint)
        if cible is not None:
            return self.interne.is_connected(cible[1])
        return self.interne.is_connected(endpoint)
