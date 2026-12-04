"""
core/protocol/validator.py — Chaîne de contrôle des enveloppes entrantes.

Les contrôles sont ordonnés par coût croissant : taille, structure et fraîcheur
d'abord, qui ne coûtent presque rien ; signature Ed25519 ensuite, qui est
coûteuse. Un adversaire qui inonde le nœud est ainsi arrêté par les contrôles les
moins chers, avant d'avoir pu imposer le moindre calcul cryptographique.

Le résultat est un objet explicite plutôt qu'un booléen : le motif du rejet
alimente la journalisation et la réputation, sans jamais être renvoyé à
l'émetteur (le renvoyer permettrait de sonder l'état interne du nœud).
"""

from __future__ import annotations

import time
from dataclasses import dataclass

from ..crypto.identity import verify_signature
from .message import PROTOCOL_VERSION, Message, MessageType

DEFAULT_CLOCK_DRIFT = 300  # 5 minutes


@dataclass(frozen=True)
class ValidationResult:
    """Issue d'une validation : succès, ou code de rejet normalisé."""

    ok: bool
    code: str = "OK"
    detail: str = ""
    reputation_delta: float = 0.0

    def __bool__(self) -> bool:
        return self.ok


OK = ValidationResult(True, "OK", "", 0.1)

# Codes de rejet et impact sur la réputation (dossier §27)
REJECTIONS: dict[str, tuple[str, float]] = {
    "SIZE_EXCEEDED": ("Trame supérieure à la taille maximale admise", -1.0),
    "MALFORMED": ("Enveloppe illisible ou champ obligatoire manquant", -1.0),
    "UNSUPPORTED_VERSION": ("Version de protocole inconnue", 0.0),
    "PEER_BLOCKED": ("Émetteur figurant dans la liste de blocage", 0.0),
    "PEER_BANNED": ("Réputation sous le seuil de bannissement", 0.0),
    "RATE_LIMIT": ("Quota de débit dépassé", -0.5),
    # Un transfert trop rapide n'est pas une attaque : on écarte le fragment,
    # le destinataire le redemandera. Aucune sanction.
    "RATE_LIMIT_CHUNK": ("Fragments de fichier trop rapides", 0.0),
    "NON_SOLLICITE": ("Trame à preuve allégée qui n'était pas attendue", 0.0),
    "ERREUR_INTERNE": ("Défaut interne à ce nœud, non imputable au pair", 0.0),
    "POW_INVALID": ("Preuve de travail absente ou insuffisante", -2.0),
    "UNKNOWN_SENDER": ("Clé publique de l'émetteur non résoluble", 0.0),
    "BAD_SIGNATURE": ("Signature Ed25519 invalide", -5.0),
    "CLOCK_DRIFT": ("Écart d'horodatage hors tolérance", -0.5),
    "REPLAY": ("Identifiant de message déjà traité", -3.0),
    "EXPIRED": ("Durée de vie du message dépassée", 0.0),
    "DECRYPT_FAIL": ("Déchiffrement impossible ou intégrité rompue", -5.0),
    "NOT_MEMBER": ("Message de groupe sans appartenance au groupe", -1.0),
    "WRONG_RECIPIENT": ("Destinataire différent du nœud local", -0.5),
}


def reject(code: str, detail: str = "") -> ValidationResult:
    """Construit un rejet normalisé à partir de son code."""
    label, delta = REJECTIONS.get(code, ("Rejet non catégorisé", -1.0))
    return ValidationResult(False, code, detail or label, delta)


class MessageValidator:
    """
    Applique les contrôles cryptographiques et temporels sur une enveloppe.

    Les contrôles de recevabilité amont — taille, blocage, quota, preuve de
    travail — relèvent de SecurityManager et sont appliqués avant cet objet.
    """

    def __init__(self, replay_cache, local_peer_id: str,
                 max_clock_drift: int = DEFAULT_CLOCK_DRIFT) -> None:
        self.replay = replay_cache
        self.local_peer_id = local_peer_id
        self.max_clock_drift = max_clock_drift

    @staticmethod
    def signature_valide(msg: Message) -> bool:
        """
        La signature seule, sans rien mémoriser.

        Vérifiée AVANT tout contrôle nominatif (quota, réputation, blocage) :
        tant qu'elle ne l'est pas, l'expéditeur déclaré n'est qu'une
        prétention — n'importe qui peut écrire le nom d'Alice dans un message.
        """
        from .message import LEGACY_VERSION

        if not msg.ouverte or msg.header.version not in (PROTOCOL_VERSION, LEGACY_VERSION):
            return False
        signe = (msg.contenu_signe() if msg.header.version >= PROTOCOL_VERSION
                 else msg.body_bytes())
        return bool(msg.signature) and verify_signature(msg.header.sender, signe, msg.signature)

    def validate(self, msg: Message, retard_admis: int = 0) -> ValidationResult:
        """
        Déroule la chaîne de validation et retourne le premier échec rencontré.

        ``retard_admis`` (17.13) : secondes de retard tolérées EN PLUS de la
        dérive d'horloge, pour une trame portée de main en main par le maillage
        (garde de 30 min par nœud). L'avance sur notre horloge reste bornée à
        la dérive, et l'échéance du message (horodatage + durée de vie) reste
        absolue. Le noyau ne l'accorde qu'aux trames du maillage, et retient
        alors leurs identifiants au-delà d'un redémarrage (anti-rejeu).
        """
        from .message import LEGACY_VERSION

        if msg.header.version not in (PROTOCOL_VERSION, LEGACY_VERSION):
            return reject("UNSUPPORTED_VERSION", f"version {msg.header.version}")

        # Rétrogradation refusée depuis le réseau. Le format hérité (version 2)
        # exposait l'expéditeur et le destinataire en clair : accepter un tel
        # message reçu du réseau permettrait à un attaquant de forcer la fuite
        # de métadonnées en forgeant une enveloppe d'ancienne version. La
        # version 2 n'est tolérée que pour relire la file hors-ligne locale, qui
        # emprunte un autre chemin — jamais handle_raw.
        if msg.header.version == LEGACY_VERSION and not getattr(
                msg, "_depuis_file_locale", False):
            return reject("DOWNGRADE", "format hérité refusé sur le réseau")

        if not msg.ouverte:
            # Le sceau n'a pas été levé : l'en-tête est encore vide, et valider
            # des champs inconnus n'aurait aucun sens.
            return reject("SEALED", "sceau non ouvert")

        # Signature avant tout le reste des contrôles sémantiques : sans elle,
        # aucun champ de l'en-tête n'est digne de confiance. Elle porte sur le
        # corps interne depuis que l'expéditeur est scellé — laissée dehors,
        # elle désignait l'expéditeur aussi sûrement que son nom.
        signe = (msg.contenu_signe() if msg.header.version >= PROTOCOL_VERSION
                 else msg.body_bytes())
        if not verify_signature(msg.header.sender, signe, msg.signature):
            return reject("BAD_SIGNATURE")

        now = int(time.time())
        ecart = now - msg.header.timestamp
        if ecart < -self.max_clock_drift or ecart > self.max_clock_drift + max(0, retard_admis):
            return reject("CLOCK_DRIFT", f"écart de {abs(ecart)} s")

        # L'échéance tolère le même écart d'horloge que l'horodatage (17.11) :
        # sans quoi deux postes dont les horloges diffèrent d'une minute
        # s'authentifiaient mal (durée de vie 30 s) et ne pouvaient plus
        # s'appeler (60 s), alors que leurs messages (1 h) passaient. Le rejeu
        # reste exclu : le cache anti-rejeu couvre une heure.
        if msg.header.is_expired(now - self.max_clock_drift):
            return reject("EXPIRED")

        # Le contrôle anti-rejeu vient après la signature : mémoriser
        # l'identifiant d'un message non authentifié permettrait à un tiers
        # d'empoisonner le cache et de faire rejeter de vrais messages.
        if self.replay.seen(msg.header.message_id):
            return reject("REPLAY", msg.header.message_id[:8])
        self.replay.remember(msg.header.message_id)

        # Un message de groupe est diffusé : son destinataire nominal peut
        # différer du nœud local, la vérification d'appartenance prend le relais.
        if msg.header.msg_type is not MessageType.GROUP:
            if msg.header.recipient not in ("", self.local_peer_id):
                return reject("WRONG_RECIPIENT")

        return OK
