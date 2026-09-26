"""
core/crypto/session.py — Clés de session éphémères et confidentialité persistante.

La séparation entre identité et session est ce qui rend possible la
confidentialité persistante : la clé Ed25519 de long terme prouve l'identité mais
ne chiffre rien ; les clés X25519 éphémères chiffrent le contenu et sont
remplacées périodiquement. La compromission future de l'identité ne permet donc
pas de relire les sessions passées, à condition que leurs clés aient disparu.

Limite documentée (dossier §34) : Python n'offre aucune garantie d'effacement
mémoire. Le remplacement d'une clé la rend inaccessible au programme, mais un
vidage mémoire pourrait encore en contenir des résidus.
"""

from __future__ import annotations

import time
from dataclasses import dataclass, field

from .ecc import ECCrypto

DEFAULT_ROTATION = 86_400  # 24 heures


@dataclass
class SessionKey:
    """Clé éphémère dédiée à un correspondant, avec sa fenêtre de validité."""

    peer_id: str
    ecc: ECCrypto = field(default_factory=ECCrypto)
    created_at: float = field(default_factory=time.time)
    lifetime: int = DEFAULT_ROTATION

    @property
    def expires_at(self) -> float:
        return self.created_at + self.lifetime

    def is_expired(self, now: float | None = None) -> bool:
        return (now if now is not None else time.time()) >= self.expires_at

    def age(self) -> float:
        return time.time() - self.created_at


class SessionManager:
    """
    Tient une clé de session par correspondant et pilote leur renouvellement.

    Les sessions sont créées à la demande : le premier échange avec un pair
    déclenche la création de sa clé, qui vit ensuite jusqu'à la rotation suivante.
    """

    def __init__(self, rotation_period: int = DEFAULT_ROTATION) -> None:
        self.rotation_period = rotation_period
        self._sessions: dict[str, SessionKey] = {}

    def get(self, peer_id: str) -> SessionKey | None:
        """Retourne la session en cours, ou None si elle n'existe pas ou a expiré."""
        session = self._sessions.get(peer_id)
        if session is not None and session.is_expired():
            self._sessions.pop(peer_id, None)
            return None
        return session

    def create(self, peer_id: str) -> SessionKey:
        """Ouvre une session neuve, remplaçant toute session antérieure."""
        session = SessionKey(peer_id=peer_id, lifetime=self.rotation_period)
        self._sessions[peer_id] = session
        return session

    def get_or_create(self, peer_id: str) -> SessionKey:
        """Accès nominal : réutilise la session valide ou en ouvre une."""
        return self.get(peer_id) or self.create(peer_id)

    def drop(self, peer_id: str) -> bool:
        """Ferme une session. Retourne True si une session existait."""
        return self._sessions.pop(peer_id, None) is not None

    def rotate(self, peer_id: str | None = None) -> int:
        """
        Renouvelle les clés de session et retourne le nombre de clés remplacées.

        Sans argument, toutes les sessions actives sont renouvelées. Les anciennes
        instances deviennent inatteignables et sont collectées par le ramasse-miettes.
        """
        targets = [peer_id] if peer_id else list(self._sessions.keys())
        rotated = 0
        for pid in targets:
            if pid in self._sessions:
                self._sessions[pid] = SessionKey(peer_id=pid, lifetime=self.rotation_period)
                rotated += 1
        return rotated

    def purge_expired(self) -> int:
        """Supprime les sessions échues. Retourne le nombre de suppressions."""
        now = time.time()
        expired = [pid for pid, s in self._sessions.items() if s.is_expired(now)]
        for pid in expired:
            del self._sessions[pid]
        return len(expired)

    def active(self) -> list[SessionKey]:
        """Liste des sessions valides, les plus récentes d'abord."""
        self.purge_expired()
        return sorted(self._sessions.values(), key=lambda s: s.created_at, reverse=True)

    def clear(self) -> int:
        """Efface toutes les sessions — employé par la commande /panic."""
        count = len(self._sessions)
        self._sessions.clear()
        return count

    def __len__(self) -> int:
        return len(self._sessions)

    def __bool__(self) -> bool:
        """
        Un conteneur vide reste un objet valide.

        Sans cette méthode, Python déduit la véracité de `__len__` et un
        registre vide devient falsy : une écriture aussi banale que
        `registre or Registre()` en fabrique alors silencieusement un second.
        """
        return True
