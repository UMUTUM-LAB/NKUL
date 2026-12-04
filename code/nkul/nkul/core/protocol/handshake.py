"""
core/protocol/handshake.py — Authentification mutuelle par défi-réponse (V-12).

Échange en trois temps. Chaque partie signe une concaténation contenant le nonce
de l'autre, ce qui interdit le rejeu d'une preuve capturée lors d'une session
antérieure. L'inclusion de la clé publique du destinataire empêche par ailleurs
qu'une preuve destinée à un pair soit réutilisée auprès d'un autre.

Limite : cet échange prouve la possession de la clé privée annoncée, pas
l'identité de la personne qui la détient. Seule la comparaison d'empreintes hors
bande écarte l'attaque de l'homme du milieu (dossier §21.4).
"""

from __future__ import annotations

import os
import time

import cbor2

from ..crypto.identity import Identity, verify_signature
from .message import Message, MessageType

NONCE_SIZE = 32
# 120 s (30 s jusqu'en 17.14) : par radio LoRa, défi et réponse font chacun
# plusieurs paquets d'une à deux secondes d'antenne, avec répétitions (17.15).
HANDSHAKE_TIMEOUT = 120  # secondes


def _version() -> str:
    """
    Version logicielle annoncée au correspondant.

    Deux nœuds de versions différentes peuvent ne pas se comprendre ; annoncer
    la version permet de le dire à l'utilisateur, au lieu de le laisser devant
    une authentification qui échoue sans explication. Un nœud plus ancien
    ignore simplement ce champ.
    """
    try:
        import nkul
        return str(nkul.__version__)
    except Exception:
        return "?"


def version_annoncee(msg) -> str | None:
    """Version annoncée par un message d'établissement, s'il en porte une."""
    try:
        valeur = cbor2.loads(msg.payload).get("ver")
    except Exception:
        return None
    return str(valeur)[:20] if valeur else None


class HandshakeError(Exception):
    """Échec d'une étape de l'authentification mutuelle."""


def _proof_source(nonce_a: bytes, nonce_b: bytes, target_peer: str) -> bytes:
    """Séquence signée comme preuve, liée aux deux nonces et au destinataire."""
    return b"NKUL-HS-v2" + nonce_a + nonce_b + bytes.fromhex(target_peer)


class Handshake:
    """Pilote les authentifications en cours, côté initiateur comme répondeur."""

    def __init__(self, identity: Identity) -> None:
        self.identity = identity
        # peer_id -> (nonce local, horodatage) pour les échanges que nous avons ouverts
        self._pending: dict[str, tuple[bytes, float]] = {}
        # peer_id -> (nonce distant, nonce local, horodatage) pour ceux auxquels
        # nous répondons. L'horodatage permet enfin de purger ces entrées.
        self._answered: dict[str, tuple[bytes, bytes, float]] = {}

    # ------------------------------------------------------------ initiateur

    def initiate(self, peer_id: str) -> Message:
        """
        Étape 1 : émettre un défi vers un pair.

        Idempotent pendant la durée de validité d'un échange : une seconde
        demande (double clic, relance) réémet le MÊME défi au lieu d'en créer un
        nouveau. Écraser le défi en cours rendait invalides les réponses déjà en
        route, et l'authentification échouait des deux côtés.
        """
        en_cours = self._pending.get(peer_id)
        if en_cours is not None and time.time() - en_cours[1] <= HANDSHAKE_TIMEOUT:
            nonce_a = en_cours[0]
        else:
            nonce_a = os.urandom(NONCE_SIZE)
            self._pending[peer_id] = (nonce_a, time.time())
        payload = cbor2.dumps({"nonce": nonce_a, "ver": _version()}, canonical=True)
        msg = Message.create(self.identity.peer_id, peer_id, payload,
                             MessageType.HANDSHAKE_INIT, ttl=HANDSHAKE_TIMEOUT)
        return msg.sign(self.identity.signing_key)

    def finalize(self, msg: Message) -> Message:
        """
        Étape 3 : vérifier la preuve du répondeur et produire la nôtre.

        Lève HandshakeError si aucun défi n'est en attente pour ce pair, si le
        délai est écoulé, ou si la preuve reçue est invalide.
        """
        peer_id = msg.header.sender
        entry = self._pending.pop(peer_id, None)
        if entry is None:
            raise HandshakeError("Aucun défi en attente pour ce pair.")

        nonce_a, started = entry
        if time.time() - started > HANDSHAKE_TIMEOUT:
            raise HandshakeError("Délai d'authentification dépassé.")

        try:
            body = cbor2.loads(msg.payload)
            nonce_b, proof = body["nonce"], body["proof"]
        except Exception as exc:
            raise HandshakeError("Réponse d'authentification malformée.") from exc

        expected = _proof_source(nonce_a, nonce_b, self.identity.peer_id)
        if not verify_signature(peer_id, expected, proof):
            raise HandshakeError("Preuve d'authentification invalide.")

        # Notre propre preuve, dans l'ordre inverse des nonces.
        own = self.identity.sign(_proof_source(nonce_b, nonce_a, peer_id))
        payload = cbor2.dumps({"proof": own}, canonical=True)
        ack = Message.create(self.identity.peer_id, peer_id, payload,
                             MessageType.ACK, ttl=HANDSHAKE_TIMEOUT)
        return ack.sign(self.identity.signing_key)

    # ------------------------------------------------------------- répondeur

    def respond(self, msg: Message) -> Message:
        """Étape 2 : répondre à un défi en prouvant la possession de notre clé."""
        peer_id = msg.header.sender
        try:
            nonce_a = cbor2.loads(msg.payload)["nonce"]
        except Exception as exc:
            raise HandshakeError("Défi d'authentification malformé.") from exc
        if not isinstance(nonce_a, bytes) or len(nonce_a) != NONCE_SIZE:
            raise HandshakeError("Nonce de défi invalide.")

        # Un défi déjà reçu (demande répétée) reçoit la MÊME réponse : sinon la
        # première réponse, déjà en route, deviendrait invérifiable.
        deja = self._answered.get(peer_id)
        if deja is not None and deja[0] == nonce_a:
            nonce_b = deja[1]
        else:
            nonce_b = os.urandom(NONCE_SIZE)
        self._answered[peer_id] = (nonce_a, nonce_b, time.time())

        proof = self.identity.sign(_proof_source(nonce_a, nonce_b, peer_id))
        payload = cbor2.dumps({"nonce": nonce_b, "proof": proof, "ver": _version()},
                              canonical=True)
        resp = Message.create(self.identity.peer_id, peer_id, payload,
                              MessageType.HANDSHAKE_RESP, ttl=HANDSHAKE_TIMEOUT)
        return resp.sign(self.identity.signing_key)

    def confirm(self, msg: Message) -> bool:
        """
        Étape 3 côté répondeur : vérifier la preuve finale de l'initiateur.

        Retourne True si l'authentification mutuelle est établie.
        """
        peer_id = msg.header.sender
        entry = self._answered.get(peer_id)
        if entry is None:
            return False

        # Le type ACK sert aussi d'accusé de réception ordinaire. Un tel accusé,
        # arrivé pendant l'authentification, ne doit RIEN consommer : autrefois
        # il retirait l'état d'attente avant vérification, et le vrai ACK,
        # arrivé ensuite, ne trouvait plus rien à confirmer — l'initiateur
        # était authentifié, le répondeur jamais.
        try:
            corps = cbor2.loads(msg.payload)
        except Exception:
            return False
        if not isinstance(corps, dict) or "proof" not in corps:
            return False

        nonce_a, nonce_b, _ = entry
        valide = verify_signature(
            peer_id, _proof_source(nonce_b, nonce_a, self.identity.peer_id),
            corps["proof"])
        if valide:
            # Consommé seulement une fois la preuve vérifiée. Une preuve
            # invalide (ACK périmé d'un échange précédent) laisse l'état intact.
            self._answered.pop(peer_id, None)
        return valide

    # --------------------------------------------------------------- entretien

    def purge_expired(self) -> int:
        """Abandonne les échanges dont le délai est écoulé."""
        now = time.time()
        stale = [p for p, (_, t) in self._pending.items() if now - t > HANDSHAKE_TIMEOUT]
        for peer in stale:
            del self._pending[peer]
        repondus = [p for p, (_, _, t) in self._answered.items()
                    if now - t > HANDSHAKE_TIMEOUT]
        for peer in repondus:
            del self._answered[peer]
        return len(stale) + len(repondus)

    def is_pending(self, peer_id: str) -> bool:
        return peer_id in self._pending
