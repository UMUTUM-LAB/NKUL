"""
services/rendezvous.py — Points de rendez-vous dérivés par paire.

Deux fuites de métadonnées sont corrigées ici, et elles ont la même cause : des
identifiants publics servaient de clés de rendez-vous.

1. Le canal IPFS employait un sujet unique et connu de tous. S'y abonner
   suffisait à constituer un annuaire de l'ensemble des utilisateurs, avec leur
   adresse. Le sujet devient propre à chaque paire de correspondants.

2. La boîte de messages différés était indexée par `inbox:<identifiant>`. Comme
   l'identifiant est public, n'importe qui pouvait sonder une clé arbitraire et
   savoir si telle personne avait du courrier en attente, et combien. La clé
   devient elle aussi propre à la paire.

Le procédé est le même dans les deux cas : le secret partagé X25519 entre les
deux identités. Alice le calcule avec sa clé privée et la clé publique de Bob,
Bob l'inverse — ils obtiennent la même valeur, et personne d'autre ne le peut
sans posséder l'une des deux clés privées.

Contrepartie assumée : le destinataire ne peut plus interroger une boîte unique.
Il doit dériver une clé par correspondant connu et les interroger séparément.
Un inconnu absolu ne peut donc plus laisser de message différé — ce qui est
précisément l'effet recherché.
"""

from __future__ import annotations

import hashlib
import hmac

from nacl.public import Box

from ..core.crypto.identity import Identity, curve_public_key

RDV_TOPIC_PREFIX = "nkul/rdv/"
_PEER_KEY_CONTEXT = b"nkul-peer-key-v1"
_PEER_VAL_CONTEXT = b"nkul-peer-val-v1"
INBOX_PREFIX = "nkul:box:"

_TOPIC_CONTEXT = b"nkul-rendezvous-v1"
_INBOX_CONTEXT = b"nkul-inbox-v1"


def shared_secret(identity: Identity, peer_id: str) -> bytes:
    """
    Secret partagé X25519 entre notre identité et celle d'un pair.

    La valeur est symétrique : les deux correspondants la calculent à
    l'identique, chacun avec sa propre clé privée.
    """
    return bytes(Box(identity.private_key, curve_public_key(peer_id)))


def _pair_tag(peer_a: str, peer_b: str) -> bytes:
    """Étiquette stable d'une paire, indépendante de l'ordre des identifiants."""
    first, second = sorted((peer_a, peer_b))
    return bytes.fromhex(first) + bytes.fromhex(second)


def rendezvous_topic(identity: Identity, peer_id: str) -> str:
    """
    Sujet de diffusion IPFS propre à une paire de correspondants.

    Remplace le sujet global : un observateur qui ne connaît ni l'une ni l'autre
    des clés privées ne peut pas deviner ce sujet, ni donc s'y abonner.
    """
    secret = shared_secret(identity, peer_id)
    digest = hmac.new(secret, _TOPIC_CONTEXT + _pair_tag(identity.peer_id, peer_id),
                      hashlib.sha256).hexdigest()
    return RDV_TOPIC_PREFIX + digest[:32]


def inbox_key(identity: Identity, recipient_id: str) -> str:
    """
    Clé DHT de la boîte de messages différés destinée à un correspondant.

    L'émetteur la calcule pour déposer, le destinataire pour relever. Le sens
    est fixé par l'identifiant du destinataire inclus dans la dérivation :
    la boîte « d'Alice vers Bob » diffère de celle « de Bob vers Alice », ce qui
    évite qu'un dépôt écrase le courrier de l'autre sens.
    """
    secret = shared_secret(identity, recipient_id)
    digest = hmac.new(secret,
                      _INBOX_CONTEXT + bytes.fromhex(recipient_id)
                      + _pair_tag(identity.peer_id, recipient_id),
                      hashlib.sha256).hexdigest()
    return INBOX_PREFIX + digest[:40]


def own_inbox_keys(identity: Identity, known_peers: list[str]) -> dict[str, str]:
    """
    Clés à interroger pour relever notre propre courrier.

    Pour chaque correspondant connu, on dérive la clé que *lui* emploierait pour
    nous écrire — c'est-à-dire celle dont notre identifiant est le destinataire.
    Retourne un dictionnaire clé DHT → identifiant de l'expéditeur présumé.
    """
    keys: dict[str, str] = {}
    for peer_id in known_peers:
        if peer_id == identity.peer_id:
            continue
        try:
            keys[_inbox_key_from(identity, peer_id, identity.peer_id)] = peer_id
        except Exception:
            continue  # identifiant illisible : ignoré plutôt que bloquant
    return keys


def _inbox_key_from(identity: Identity, peer_id: str, recipient_id: str) -> str:
    """Clé de boîte pour un couple (expéditeur, destinataire) donné."""
    secret = shared_secret(identity, peer_id)
    digest = hmac.new(secret,
                      _INBOX_CONTEXT + bytes.fromhex(recipient_id)
                      + _pair_tag(peer_id, recipient_id),
                      hashlib.sha256).hexdigest()
    return INBOX_PREFIX + digest[:40]


# --------------------------------------------- annuaire : clés et valeurs opaques

def peer_key(peer_id: str) -> str:
    """
    Clé d'annuaire d'un pair, sous forme opaque.

    L'annonce employait la clé lisible « nkul:peer:<identifiant> ». Une table de
    hachage distribuée est publique par construction : les nœuds les plus proches
    d'une clé en stockent la valeur et la voient donc passer. Un adversaire
    faisant tourner de nombreux nœuds pouvait ainsi moissonner identifiants et
    adresses, et repérer au passage que le trafic relevait de NKUL.

    La clé devient un condensat : elle ne se distingue plus d'une clé
    quelconque, et ne permet pas de remonter à l'identifiant. Seul qui connaît
    déjà l'identifiant peut la recalculer — ce qui est précisément le cas de
    celui qui cherche à joindre ce pair.
    """
    return hashlib.sha256(_PEER_KEY_CONTEXT + bytes.fromhex(peer_id)).hexdigest()


def _endpoint_key(peer_id: str) -> bytes:
    return hashlib.sha256(_PEER_VAL_CONTEXT + bytes.fromhex(peer_id)).digest()


def seal_endpoint(peer_id: str, endpoint: str) -> str:
    """Chiffre le point de terminaison avant publication dans l'annuaire."""
    import nacl.secret
    import nacl.utils

    boite = nacl.secret.SecretBox(_endpoint_key(peer_id))
    nonce = nacl.utils.random(nacl.secret.SecretBox.NONCE_SIZE)
    return boite.encrypt(endpoint.encode("utf-8"), nonce).hex()


def unseal_endpoint(peer_id: str, blob: str) -> str | None:
    """
    Déchiffre un point de terminaison lu dans l'annuaire.

    Retourne None si la valeur est illisible : un enregistrement corrompu ou
    forgé ne doit pas interrompre une résolution.
    """
    import nacl.secret

    try:
        return nacl.secret.SecretBox(_endpoint_key(peer_id)).decrypt(
            bytes.fromhex(blob)).decode("utf-8")
    except Exception:
        return None
