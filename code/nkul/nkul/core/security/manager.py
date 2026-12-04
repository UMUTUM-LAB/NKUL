"""
core/security/manager.py — Protections opérationnelles contre les abus.

Quatre mécanismes complémentaires, tous fonctionnant sans autorité centrale :
preuve de travail à l'émission, quota de débit par pair, cache anti-rejeu et
réputation distribuée.

Corrige V-04 : le quota de débit employait `time.sleep(1)`, appel synchrone qui
gèle la totalité de la boucle asyncio. Un attaquant n'avait qu'à dépasser
volontairement le quota pour suspendre le nœud entier — la protection
anti-déni de service en était devenue le vecteur. Le seau à jetons ci-dessous
rejette immédiatement, sans jamais suspendre l'exécution.

Corrige V-09 : le cache anti-rejeu est désormais borné en taille et purgé par
ancienneté, alors qu'il croissait sans limite.
"""

from __future__ import annotations

import hashlib
import time
from collections import OrderedDict
from dataclasses import dataclass, field


# ------------------------------------------------------------- preuve de travail

class ProofOfWork:
    """
    Impose à l'émetteur un calcul dont le coût est négligeable à l'unité et
    prohibitif en masse. Difficulté 4 représente environ 30 ms sur un poste
    ordinaire, soit près de huit heures pour un million de messages.
    """

    def __init__(self, difficulty: int = 4) -> None:
        self.difficulty = max(0, min(difficulty, 8))

    def solve(self, payload: bytes, max_iterations: int = 50_000_000,
              difficulty: int | None = None) -> int:
        """Cherche un nonce satisfaisant la contrainte de difficulté."""
        difficulte = self.difficulty if difficulty is None else min(difficulty, self.difficulty)
        if difficulte == 0:
            return 0
        # 17.14 — même contrainte (les `difficulte` premiers chiffres
        # hexadécimaux du condensat sont nuls), calculée 2 à 3 fois plus vite :
        # le début du condensat est préparé une fois, et l'on compare des
        # octets au lieu de fabriquer une chaîne hexadécimale à chaque essai.
        # Sur un poste modeste, chaque message bloquait l'interface ~0,3 s.
        octets_nuls, demi = divmod(difficulte, 2)
        zero = bytes(octets_nuls)
        debut = hashlib.sha256(payload)
        for nonce in range(max_iterations):
            h = debut.copy()
            h.update(b"%d" % nonce)
            d = h.digest()
            if d[:octets_nuls] == zero and (not demi or d[octets_nuls] < 16):
                return nonce
        raise RuntimeError("Preuve de travail introuvable dans la limite fixée.")

    def verify(self, payload: bytes, nonce: int, difficulty: int | None = None) -> bool:
        """Vérifie un nonce. L'opération est un unique condensat : instantanée."""
        difficulte = self.difficulty if difficulty is None else min(difficulty, self.difficulty)
        if difficulte == 0:
            return True
        if not isinstance(nonce, int) or nonce < 0:
            return False
        digest = hashlib.sha256(payload + str(nonce).encode()).hexdigest()
        return digest.startswith("0" * difficulte)


# Difficulté de la preuve ALLÉGÉE, réservée au trafic sollicité : fragments
# d'un transfert que le destinataire a accepté, réponses aux demandes de son
# propre téléchargement par lien. Une preuve complète coûte ~30 ms ; payée sur
# chaque fragment de 64 Kio, elle plafonnait un transfert à 1,7 Mo/s. Tout le
# trafic non sollicité reste soumis à la preuve complète.
DIFFICULTE_ALLEGEE = 1


# --------------------------------------------------------------- quota de débit

@dataclass
class TokenBucket:
    """Seau à jetons : capacité fixe, recharge continue, consommation unitaire."""

    capacity: float
    refill_rate: float
    tokens: float = field(init=False)
    last_refill: float = field(default_factory=time.monotonic)

    def __post_init__(self) -> None:
        self.tokens = float(self.capacity)

    def _refill(self) -> None:
        now = time.monotonic()
        self.tokens = min(self.capacity, self.tokens + (now - self.last_refill) * self.refill_rate)
        self.last_refill = now

    def consume(self, amount: float = 1.0) -> bool:
        """Retire un jeton si disponible. Ne bloque jamais."""
        self._refill()
        if self.tokens >= amount:
            self.tokens -= amount
            return True
        return False

    def remaining(self) -> int:
        self._refill()
        return int(self.tokens)

    def rendre(self, amount: float = 1.0) -> None:
        """Restitue un jeton consommé à tort — sans jamais dépasser la capacité."""
        self._refill()
        self.tokens = min(float(self.capacity), self.tokens + amount)


class RateLimiter:
    """Applique un seau à jetons indépendant à chaque pair."""

    def __init__(self, capacity: int = 50, refill_rate: float = 0.83) -> None:
        self.capacity = capacity
        self.refill_rate = refill_rate
        self._buckets: dict[str, TokenBucket] = {}

    def allow(self, peer_id: str) -> bool:
        bucket = self._buckets.get(peer_id)
        if bucket is None:
            bucket = TokenBucket(self.capacity, self.refill_rate)
            self._buckets[peer_id] = bucket
        return bucket.consume()

    def remaining(self, peer_id: str) -> int:
        bucket = self._buckets.get(peer_id)
        return self.capacity if bucket is None else bucket.remaining()

    def rendre(self, peer_id: str) -> None:
        bucket = self._buckets.get(peer_id)
        if bucket is not None:
            bucket.rendre()

    def reset(self, peer_id: str | None = None) -> None:
        if peer_id is None:
            self._buckets.clear()
        else:
            self._buckets.pop(peer_id, None)

    def tracked(self) -> int:
        return len(self._buckets)


# ----------------------------------------------------------------- anti-rejeu

class ReplayCache:
    """
    Mémorise les identifiants de messages déjà traités.

    Borné en taille et purgé par ancienneté : la structure ordonnée permet
    d'évincer les plus anciens en temps constant lorsque le plafond est atteint.
    """

    def __init__(self, ttl: int = 3600, max_entries: int = 100_000) -> None:
        self.ttl = ttl
        self.max_entries = max_entries
        self._seen: OrderedDict[str, float] = OrderedDict()

    def seen(self, message_id: str) -> bool:
        self._purge_if_needed()
        timestamp = self._seen.get(message_id)
        if timestamp is None:
            return False
        if time.time() - timestamp > self.ttl:
            del self._seen[message_id]
            return False
        return True

    def remember(self, message_id: str) -> None:
        self._seen[message_id] = time.time()
        self._seen.move_to_end(message_id)
        while len(self._seen) > self.max_entries:
            self._seen.popitem(last=False)

    def purge(self) -> int:
        now = time.time()
        stale = [k for k, t in self._seen.items() if now - t > self.ttl]
        for key in stale:
            del self._seen[key]
        return len(stale)

    def _purge_if_needed(self) -> None:
        if len(self._seen) > self.max_entries * 0.9:
            self.purge()

    def __len__(self) -> int:
        return len(self._seen)

    def __bool__(self) -> bool:
        """
        Un conteneur vide reste un objet valide.

        Sans cette méthode, Python déduit la véracité de `__len__` et un
        registre vide devient falsy : une écriture aussi banale que
        `registre or Registre()` en fabrique alors silencieusement un second.
        """
        return True


# ----------------------------------------------------------------- réputation

class ReputationManager:
    """
    Score de comportement par pair, sans autorité centrale.

    Le score est local : il traduit l'expérience de ce nœud avec ce pair, et
    n'est ni publié ni négocié. Sous le seuil, le pair est ignoré d'emblée.
    """

    def __init__(self, ban_threshold: float = -10.0) -> None:
        self.ban_threshold = ban_threshold
        self._scores: dict[str, float] = {}

    def adjust(self, peer_id: str, delta: float) -> float:
        if delta == 0.0:
            return self._scores.get(peer_id, 0.0)
        score = self._scores.get(peer_id, 0.0) + delta
        score = max(-100.0, min(100.0, score))  # bornes, pour éviter la dérive
        self._scores[peer_id] = score
        return score

    def credit(self, peer_id: str, amount: float = 0.1) -> float:
        return self.adjust(peer_id, abs(amount))

    def debit(self, peer_id: str, amount: float = 1.0) -> float:
        return self.adjust(peer_id, -abs(amount))

    def score(self, peer_id: str) -> float:
        return self._scores.get(peer_id, 0.0)

    def is_banned(self, peer_id: str) -> bool:
        return self.score(peer_id) <= self.ban_threshold

    def banned(self) -> set[str]:
        return {p for p, s in self._scores.items() if s <= self.ban_threshold}

    def all_scores(self) -> dict[str, float]:
        return dict(self._scores)

    def reset(self, peer_id: str) -> None:
        self._scores.pop(peer_id, None)


# ------------------------------------------------------------------- façade

class SecurityManager:
    """
    Orchestre les contrôles de recevabilité amont et tient les compteurs.

    L'ordre des contrôles est celui du dossier §21.2 : du moins coûteux au plus
    coûteux, afin qu'une inondation soit arrêtée avant d'imposer le moindre
    calcul cryptographique.
    """

    def __init__(self, *, pow_difficulty: int = 4, rate_capacity: int = 50,
                 rate_refill: float = 0.83, replay_ttl: int = 3600,
                 replay_max: int = 100_000, ban_threshold: float = -10.0,
                 max_message_size: int = 1_048_576) -> None:
        self.pow = ProofOfWork(pow_difficulty)
        self.limiter = RateLimiter(rate_capacity, rate_refill)
        # Quota par origine de connexion : seul rempart avant l'ouverture du
        # sceau, puisque l'expéditeur y est encore inconnu.
        self.origin_limiter = RateLimiter(capacity=240, refill_rate=4.0)
        # Quota PROPRE aux fragments de fichier. Le quota ordinaire (50 puis
        # 0,83/s) est taillé pour des messages ; un fichier en produit des
        # centaines par seconde. Ils y étaient rejetés et sanctionnés : une
        # vingtaine de fragments suffisaient à BANNIR le correspondant, après
        # quoi plus aucun de ses messages ne passait.
        self.chunk_limiter = RateLimiter(capacity=1200, refill_rate=300.0)
        # Adresse annoncée dans chaque enveloppe scellée, renseignée par le
        # noyau une fois le transport ouvert.
        self.local_endpoint: str | None = None
        self.replay = ReplayCache(replay_ttl, replay_max)
        self.reputation = ReputationManager(ban_threshold)
        self.max_message_size = max_message_size
        self.blocked: set[str] = set()
        self.rejections: dict[str, int] = {}
        self.accepted = 0

    # ------------------------------------------------------------- contrôles

    def check_size(self, raw: bytes) -> bool:
        return len(raw) <= self.max_message_size

    def check_inbound(self, peer_id: str, msg, sollicitee: bool = False) -> str | None:
        """
        Contrôles amont sur un message décodé.

        Retourne None si le message est recevable, ou le code de rejet.
        """
        if peer_id in self.blocked:
            return "PEER_BLOCKED"
        if self.reputation.is_banned(peer_id):
            return "PEER_BANNED"
        fragment = getattr(getattr(msg, "header", None), "msg_type", None)
        if fragment is not None and getattr(fragment, "value", "") in ("file_chunk", "partage", "media"):
            if not self.chunk_limiter.allow(peer_id):
                return "RATE_LIMIT_CHUNK"        # jamais sanctionné : voir REJECTIONS
        elif not self.limiter.allow(peer_id):
            return "RATE_LIMIT"
        if self.pow.verify(msg.digest_source(), msg.header.pow_nonce):
            return None
        if self.pow.verify(msg.digest_source(), msg.header.pow_nonce, DIFFICULTE_ALLEGEE):
            # Preuve allégée : admise pour le trafic sollicité. Sinon écartée,
            # SANS sanction — c'est le cas d'un fragment arrivé juste après la
            # fin d'un téléchargement, ce qui n'a rien d'une faute.
            return None if sollicitee else "NON_SOLLICITE"
        return "POW_INVALID"

    def rendre_origine(self, origin: str | None) -> None:
        """
        Restitue le jeton d'origine d'une trame qui s'est révélée sollicitée.

        Le quota par origine s'applique avant l'ouverture du sceau, faute de
        connaître l'expéditeur : il ne distingue donc pas un fragment de
        fichier ACCEPTÉ d'une inondation. Un transfert de 30 Mo y perdait plus
        de 500 fragments. Une fois la trame ouverte et reconnue comme attendue,
        son jeton est rendu : seul le trafic non sollicité épuise le quota.
        """
        if origin:
            self.origin_limiter.rendre(origin)

    def check_public(self, msg, origin: str | None = None,
                     allegee_admise: bool = False) -> str | None:
        """
        Contrôles réalisables sans connaître l'expéditeur.

        Avec l'expéditeur scellé, le quota par pair ne peut plus s'appliquer
        avant déchiffrement : l'identité n'est pas encore connue. Un quota par
        origine de connexion prend le relais — moins précis, mais il suffit à
        empêcher qu'un flux d'ouvertures de sceau n'épuise le nœud.

        La preuve de travail reste vérifiable d'emblée : c'est pour cela qu'elle
        porte sur des champs publics.
        """
        # Avant l'ouverture du sceau, seule la CONNEXION renseigne : une trame
        # arrivée sur une connexion que ce nœud a lui-même ouverte pour
        # demander quelque chose, ou sur une connexion déjà rattachée à un pair
        # dont il attend des données, peut porter la preuve allégée. Toute
        # autre connexion paie la preuve complète dès l'entrée — sans quoi une
        # inondation de trames presque gratuites atteindrait le déchiffrement.
        if msg.header.pow_nonce is not None and self.pow.difficulty > 0:
            if not self.pow.verify(msg.digest_source(), msg.header.pow_nonce,
                                   DIFFICULTE_ALLEGEE if allegee_admise else None):
                return "BAD_POW"
        # Trame remise par NOTRE relais (origine « relais:… », posée par le noyau
        # après authentification du relais) : le quota par origine a déjà joué
        # sur la connexion du relais ; le quota par correspondant suivra.
        if (origin and not origin.startswith("relais:") and not _bouclage(origin)
                and not self.origin_limiter.allow(origin)):
            return "RATE_LIMIT_ORIGIN"
        return None

    def prepare_outbound(self, msg, signing_key=None, recipient_key=None,
                         allegee: bool = False):
        """
        Prépare une enveloppe pour l'émission, de bout en bout.

        L'ordre importe et n'est pas interchangeable : renseigner l'adresse
        annoncée, **puis** signer le corps interne, **puis** sceller ce corps
        signé, **puis** calculer la preuve de travail sur le condensat du sceau.

        Ce point d'entrée unique existe précisément parce que l'ordre est
        fragile : poser l'adresse après la signature invalidait celle-ci, et le
        message était rejeté à l'arrivée sans que rien n'en explique la cause.
        La clé de signature passe donc ici, et non plus en amont.
        """
        from ..protocol.message import PROTOCOL_VERSION

        if msg.signature and signing_key is None:
            # L'enveloppe est déjà signée : toucher à l'en-tête invaliderait la
            # signature, et le message serait rejeté à l'arrivée sans que rien
            # n'en explique la cause. Mieux vaut refuser tout de suite.
            if (msg.header.advertised_endpoint is None
                    and self.local_endpoint is not None):
                raise ValueError(
                    "Enveloppe déjà signée : passez la clé de signature à "
                    "prepare_outbound plutôt que de signer en amont, faute de "
                    "quoi l'adresse annoncée invaliderait la signature.")
        else:
            if msg.header.advertised_endpoint is None:
                msg.header.advertised_endpoint = self.local_endpoint
            if signing_key is not None:
                msg.sign(signing_key)

        if not msg.signature:
            raise ValueError(
                "prepare_outbound exige une enveloppe signée, ou la clé de "
                "signature en argument.")
        if msg.header.version >= PROTOCOL_VERSION and not msg.sealed:
            from ..crypto.identity import curve_public_key
            msg.seal(recipient_key or curve_public_key(msg.header.recipient))
        msg.header.pow_nonce = self.pow.solve(
            msg.digest_source(), difficulty=DIFFICULTE_ALLEGEE if allegee else None)
        return msg

    async def preparer(self, msg, signing_key=None, recipient_key=None, allegee: bool = False):
        """
        Comme prepare_outbound, mais la preuve de travail est calculée HORS de
        la boucle (17.14) : sur un poste modeste, elle gelait l'interface à
        chaque message envoyé, accusé ou sonde.
        """
        import asyncio
        if allegee or self.pow.difficulty <= 2:
            return self.prepare_outbound(msg, signing_key, recipient_key, allegee)
        boucle = asyncio.get_running_loop()
        return await boucle.run_in_executor(
            None, self.prepare_outbound, msg, signing_key, recipient_key, allegee)

    # ------------------------------------------------------------- comptage

    def record_rejection(self, code: str, peer_id: str | None = None,
                         delta: float = 0.0) -> None:
        self.rejections[code] = self.rejections.get(code, 0) + 1
        if peer_id and delta:
            self.reputation.adjust(peer_id, delta)

    def record_acceptance(self, peer_id: str) -> None:
        self.accepted += 1
        self.reputation.credit(peer_id)

    # ------------------------------------------------------------- blocage

    def block(self, peer_id: str) -> None:
        self.blocked.add(peer_id)

    def unblock(self, peer_id: str) -> bool:
        if peer_id in self.blocked:
            self.blocked.remove(peer_id)
            return True
        return False

    def snapshot(self) -> dict:
        """État courant des protections, pour la commande /security."""
        return {
            "pow_difficulty": self.pow.difficulty,
            "rate_capacity": self.limiter.capacity,
            "rate_refill": self.limiter.refill_rate,
            "peers_tracked": self.limiter.tracked(),
            "replay_entries": len(self.replay),
            "replay_max": self.replay.max_entries,
            "blocked": len(self.blocked),
            "banned": len(self.reputation.banned()),
            "accepted": self.accepted,
            "rejections": dict(self.rejections),
        }


def _bouclage(origin: str) -> bool:
    """
    Origine sur CETTE machine (127.0.0.1, ::1).

    Le quota par origine compte par adresse IP : toutes les instances de NKUL
    d'une même machine le partageaient, et l'activité de l'une (un appel
    relayé, un gros transfert) faisait taire les autres — l'attaque O-04
    l'a montré. Le trafic local en est exempté ; le quota par correspondant,
    appliqué après la vérification de signature, continue de borner chacun.
    """
    import ipaddress

    hote = origin.strip()
    if hote.startswith("["):
        hote = hote[1:].split("]", 1)[0]
    elif hote.count(":") == 1:
        hote = hote.rsplit(":", 1)[0]
    try:
        return ipaddress.ip_address(hote).is_loopback
    except ValueError:
        return False
