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

    def solve(self, payload: bytes, max_iterations: int = 50_000_000) -> int:
        """Cherche un nonce satisfaisant la contrainte de difficulté."""
        if self.difficulty == 0:
            return 0
        prefix = "0" * self.difficulty
        for nonce in range(max_iterations):
            if hashlib.sha256(payload + str(nonce).encode()).hexdigest().startswith(prefix):
                return nonce
        raise RuntimeError("Preuve de travail introuvable dans la limite fixée.")

    def verify(self, payload: bytes, nonce: int) -> bool:
        """Vérifie un nonce. L'opération est un unique condensat : instantanée."""
        if self.difficulty == 0:
            return True
        if not isinstance(nonce, int) or nonce < 0:
            return False
        digest = hashlib.sha256(payload + str(nonce).encode()).hexdigest()
        return digest.startswith("0" * self.difficulty)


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
        self.replay = ReplayCache(replay_ttl, replay_max)
        self.reputation = ReputationManager(ban_threshold)
        self.max_message_size = max_message_size
        self.blocked: set[str] = set()
        self.rejections: dict[str, int] = {}
        self.accepted = 0

    # ------------------------------------------------------------- contrôles

    def check_size(self, raw: bytes) -> bool:
        return len(raw) <= self.max_message_size

    def check_inbound(self, peer_id: str, msg) -> str | None:
        """
        Contrôles amont sur un message décodé.

        Retourne None si le message est recevable, ou le code de rejet.
        """
        if peer_id in self.blocked:
            return "PEER_BLOCKED"
        if self.reputation.is_banned(peer_id):
            return "PEER_BANNED"
        if not self.limiter.allow(peer_id):
            return "RATE_LIMIT"
        if not self.pow.verify(msg.digest_source(), msg.header.pow_nonce):
            return "POW_INVALID"
        return None

    def prepare_outbound(self, msg):
        """Calcule et appose la preuve de travail avant signature."""
        msg.header.pow_nonce = self.pow.solve(msg.digest_source())
        return msg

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
