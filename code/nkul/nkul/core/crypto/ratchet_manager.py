"""
nkul/core/crypto/ratchet_manager.py — Sessions à cliquet par correspondant.

Le cliquet lui-même ne sait rien des correspondants : il chiffre et déchiffre.
Ce gestionnaire lui donne un contexte — une session par pair, persistée, ouverte
à la demande.

Deux difficultés pratiques sont traitées ici, et aucune n'est propre à NKUL.

**L'ouverture sans négociation préalable.** Signal emploie X3DH et un serveur de
clés prépubliées. Sans serveur, NKUL emploie le secret partagé X25519 entre les
deux identités, déjà calculable de part et d'autre, et la clé publique statique
du destinataire comme premier terme du cliquet. Aucun échange préalable n'est
donc nécessaire : le premier message porte tout ce qu'il faut.

**L'initiation simultanée.** Si les deux correspondants écrivent en même temps
sans session établie, chacun en ouvre une et ne peut lire celle de l'autre. Le
conflit est tranché par comparaison des identifiants : celui dont l'identifiant
est le plus grand cède, adopte la session de son interlocuteur et réémet ce qui
n'a pas été lu. C'est arbitraire, mais déterministe — et un départage arbitraire
vaut mieux qu'un échange bloqué.
"""

from __future__ import annotations

import time
from dataclasses import dataclass, field

from nacl.public import PublicKey

from .identity import Identity, curve_public_key
from .ratchet import DoubleRatchet, RatchetError

CONTEXTE_SESSION = b"nkul-ratchet-session-v1"


@dataclass
class SessionCliquet:
    """Session persistée avec un correspondant."""

    peer_id: str
    ratchet: DoubleRatchet
    initiee: bool                    # nous avons ouvert la session
    creee_le: float = field(default_factory=time.time)
    utilisee_le: float = field(default_factory=time.time)
    messages_emis: int = 0
    messages_recus: int = 0


class RatchetManager:
    """
    Tient une session à cliquet par correspondant.

    Le dépôt est optionnel : sans base, les sessions vivent en mémoire, ce qui
    permet d'éprouver le gestionnaire sans monter un nœud complet.
    """

    def __init__(self, identity: Identity, repo=None) -> None:
        self.identity = identity
        self.repo = repo
        self._sessions: dict[str, SessionCliquet] = {}
        self.stats = {"ouvertes": 0, "adoptées": 0, "conflits": 0, "échecs": 0}

    # ------------------------------------------------------------ secret

    def _secret(self, peer_id: str) -> bytes:
        """
        Secret partagé servant de racine initiale.

        Dérivé du secret X25519 entre les deux identités, avec une étiquette
        propre au cliquet : la même racine ne doit jamais servir à deux usages.
        """
        import hashlib
        import hmac

        from nacl.public import Box

        brut = bytes(Box(self.identity.private_key, curve_public_key(peer_id)))
        return hmac.new(brut, CONTEXTE_SESSION, hashlib.sha256).digest()

    # ---------------------------------------------------------- ouverture

    def session(self, peer_id: str) -> SessionCliquet | None:
        return self._sessions.get(peer_id)

    def ouvrir(self, peer_id: str) -> SessionCliquet:
        """
        Ouvre une session pour émettre vers un correspondant.

        La clé publique statique du destinataire sert de premier terme : elle est
        connue de tous, ce qui évite un aller-retour de négociation avant le
        premier message.
        """
        existante = self._sessions.get(peer_id)
        if existante is not None:
            return existante

        ratchet = DoubleRatchet.initier(self._secret(peer_id),
                                        curve_public_key(peer_id))
        session = SessionCliquet(peer_id=peer_id, ratchet=ratchet, initiee=True)
        self._sessions[peer_id] = session
        self.stats["ouvertes"] += 1
        self._persister(session)
        return session

    def _accueillir(self, peer_id: str) -> SessionCliquet:
        """Ouvre une session en réception, sur message entrant."""
        ratchet = DoubleRatchet.recevoir(self._secret(peer_id),
                                         self.identity.private_key)
        session = SessionCliquet(peer_id=peer_id, ratchet=ratchet, initiee=False)
        self._sessions[peer_id] = session
        self.stats["ouvertes"] += 1
        self._persister(session)
        return session

    # ------------------------------------------------------------ usage

    def chiffrer(self, peer_id: str, clair: bytes,
                 associe: bytes = b"") -> tuple[bytes, bytes]:
        """Chiffre un message, en ouvrant la session si besoin."""
        session = self._sessions.get(peer_id) or self.ouvrir(peer_id)
        if session.ratchet.etat.chaine_envoi is None:
            # Session ouverte en réception qui n'a pas encore reçu : elle n'a
            # pas de chaîne d'envoi. On en ouvre une en initiation.
            session = self.ouvrir_forcee(peer_id)
        entete, chiffre = session.ratchet.chiffrer(clair, associe)
        session.messages_emis += 1
        session.utilisee_le = time.time()
        self._persister(session)
        return entete, chiffre

    def ouvrir_forcee(self, peer_id: str) -> SessionCliquet:
        """Remplace la session courante par une session initiée."""
        self._sessions.pop(peer_id, None)
        return self.ouvrir(peer_id)

    def dechiffrer(self, peer_id: str, entete: bytes, chiffre: bytes,
                   associe: bytes = b"") -> bytes:
        """
        Déchiffre un message entrant.

        Trois tentatives successives, de la plus probable à la moins probable :
        la session courante, puis une session d'accueil neuve — cas du premier
        message reçu d'un correspondant — puis le départage d'une initiation
        simultanée.
        """
        session = self._sessions.get(peer_id)

        if session is not None:
            try:
                clair = session.ratchet.dechiffrer(entete, chiffre, associe)
                session.messages_recus += 1
                session.utilisee_le = time.time()
                self._persister(session)
                return clair
            except RatchetError:
                if session.initiee and not self._doit_ceder(peer_id):
                    # Nous avons la priorité : le message provient sans doute
                    # d'une session concurrente que le correspondant abandonnera.
                    self.stats["conflits"] += 1
                    raise
                self.stats["conflits"] += 1

        accueil = self._accueillir(peer_id)
        try:
            clair = accueil.ratchet.dechiffrer(entete, chiffre, associe)
        except RatchetError:
            self._sessions.pop(peer_id, None)
            if session is not None:
                self._sessions[peer_id] = session   # restaurer l'état antérieur
            self.stats["échecs"] += 1
            raise
        accueil.messages_recus += 1
        self.stats["adoptées"] += 1
        self._persister(accueil)
        return clair

    def _doit_ceder(self, peer_id: str) -> bool:
        """
        Départage une initiation simultanée.

        Celui dont l'identifiant est le plus grand cède. Le critère est
        arbitraire ; ce qui compte est qu'il soit identique des deux côtés, sans
        quoi les deux céderaient — ou aucun.
        """
        return self.identity.peer_id > peer_id

    # ------------------------------------------------------- persistance

    def _persister(self, session: SessionCliquet) -> None:
        if self.repo is None:
            return
        try:
            self.repo.save(session)
        except Exception:
            pass   # la persistance ne doit jamais faire échouer un échange

    def restaurer(self) -> int:
        """Recharge les sessions depuis la base au démarrage du nœud."""
        if self.repo is None:
            return 0
        for session in self.repo.all():
            self._sessions[session.peer_id] = session
        return len(self._sessions)

    def oublier(self, peer_id: str) -> bool:
        """
        Efface la session d'un correspondant.

        Employé au blocage et à la rotation d'identité : conserver l'état d'une
        session dont on ne veut plus reviendrait à garder de quoi déchiffrer.
        """
        session = self._sessions.pop(peer_id, None)
        if session is not None:
            session.ratchet.close()
        parti = session is not None
        if self.repo is not None:
            try:
                self.repo.delete(peer_id)
            except Exception:
                pass
        return parti

    def tout_oublier(self) -> int:
        """Efface toutes les sessions — employé par l'effacement de sécurité."""
        nombre = len(self._sessions)
        for peer_id in list(self._sessions):
            self.oublier(peer_id)
        return nombre

    def snapshot(self) -> dict:
        return {
            "sessions": len(self._sessions),
            **self.stats,
            "détail": {
                pid[:12]: {"initiée": s.initiee, "émis": s.messages_emis,
                           "reçus": s.messages_recus, **s.ratchet.snapshot()}
                for pid, s in list(self._sessions.items())[:10]
            },
        }
