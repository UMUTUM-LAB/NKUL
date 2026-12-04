"""
core/anonymity/onion.py — Routage en oignon sur les pairs du réseau.

Principe, identique à celui de Tor : le message est enveloppé dans autant de
couches de chiffrement qu'il y a de relais sur le chemin. Chaque relais ne peut
ouvrir que la sienne, et n'y trouve que l'identité du saut suivant. Aucun relais
ne connaît simultanément l'origine et la destination.

Ce que cette couche protège réellement :

  · le destinataire n'apprend plus l'adresse réseau de l'expéditeur ;
  · un relais isolé ne peut reconstituer le couple expéditeur/destinataire ;
  · un observateur d'un seul lien ne voit qu'un saut, jamais le chemin.

Ce qu'elle ne protège pas, et il faut le dire :

  · l'anonymat est une propriété statistique. Sur un réseau de trente nœuds,
    l'ensemble d'anonymat vaut trente. La mécanique de Tor sans la population
    de Tor offre une protection très inférieure ;
  · un adversaire observant l'ensemble des liens corrèle les temps d'émission
    et de réception. Seuls le brassage et le trafic de couverture y opposent
    une résistance, partielle ;
  · si tous les relais du chemin sont contrôlés par le même adversaire, la
    protection est nulle. D'où le choix de relais issus de sources distinctes.

Le destinataire continue d'apprendre *qui* lui écrit : la signature de bout en
bout est indispensable à l'authenticité. C'est l'adresse réseau qui est
dissimulée, pas l'identité.
"""

from __future__ import annotations

import cbor2

from ..crypto.ecc import DecryptionError, ECCrypto
from ..crypto.identity import IdentityError, curve_public_key
from .padding import CELL_SIZE, HEADER, from_cell, pad_to, to_cell, unpad

MAX_HOPS = 5
DEFAULT_HOPS = 3

# Marge réservée au scellement et à l'encodage d'une couche. La charge utile
# doit tenir dans une cellule après ajout de ces octets à chaque saut.
LAYER_OVERHEAD = 160


class OnionError(Exception):
    """Chemin invalide, ou couche illisible."""


def inner_room(hops: int = DEFAULT_HOPS, cell: int = CELL_SIZE) -> int:
    """Place réservée à la charge utile, remplissage compris."""
    return cell - LAYER_OVERHEAD * (hops + 1)


def max_payload(hops: int = DEFAULT_HOPS, cell: int = CELL_SIZE) -> int:
    """Charge utile maximale transportable pour un nombre de sauts donné."""
    return inner_room(hops, cell) - HEADER


def build(payload: bytes, path: list[str], destination: str,
          cell: int = CELL_SIZE) -> tuple[str, bytes]:
    """
    Construit l'oignon et retourne le couple (premier relais, cellule à émettre).

    Les couches sont posées de l'intérieur vers l'extérieur : la plus interne
    s'adresse au dernier relais et lui indique le destinataire final, la plus
    externe s'adresse au premier relais.

    La cellule émise fait exactement `cell` octets. Chaque relais la re-remplit
    à cette même taille avant de la transmettre, de sorte que toutes les unités
    circulant sur le réseau soient indistinguables — y compris pour un
    observateur cherchant à déduire combien de sauts restent à parcourir.
    """
    if not path:
        raise OnionError("Chemin vide : au moins un relais est nécessaire.")
    if len(path) > MAX_HOPS:
        raise OnionError(f"Chemin de {len(path)} relais : maximum {MAX_HOPS}.")
    if len(set(path)) != len(path):
        raise OnionError("Un relais figure deux fois dans le chemin.")
    if destination in path:
        raise OnionError("Le destinataire ne peut pas être son propre relais.")

    limite = max_payload(len(path), cell)
    if len(payload) > limite:
        raise OnionError(
            f"Charge de {len(payload)} octets : maximum {limite} pour "
            f"{len(path)} saut(s). Employez le transfert de fichier.")

    # Couche la plus interne : le dernier relais remet le message au destinataire.
    # La charge est portée à une taille fixe, et non au palier supérieur : la
    # cellule étant déjà de taille constante, un remplissage par paliers
    # n'apporterait rien et pourrait déborder de la cellule.
    layer = cbor2.dumps(
        {"n": destination, "f": True, "b": pad_to(payload, inner_room(len(path), cell))},
        canonical=True)

    for index in range(len(path) - 1, -1, -1):
        relay = path[index]
        try:
            sealed = ECCrypto.encrypt_for(layer, curve_public_key(relay))
        except IdentityError as exc:
            raise OnionError(f"Clé de relais inexploitable : {relay[:16]}…") from exc
        if index == 0:
            return relay, to_cell(sealed, cell)
        layer = cbor2.dumps({"n": relay, "f": False, "b": sealed}, canonical=True)

    raise OnionError("Construction impossible.")  # inatteignable


def peel(cell: bytes, private_key) -> tuple[str, bool, bytes]:
    """
    Ouvre une cellule et retourne (saut suivant, remise finale, contenu).

    Lorsque `remise finale` vaut True, le contenu est une enveloppe complète à
    remettre au destinataire. Sinon, c'est la couche suivante, que l'appelant
    doit remettre au format cellule avant de la transmettre.
    """
    try:
        sealed = from_cell(cell)
    except Exception as exc:
        raise OnionError("Cellule mal formée.") from exc

    try:
        layer = cbor2.loads(ECCrypto(private_key).decrypt(sealed))
    except DecryptionError as exc:
        raise OnionError("Couche illisible : elle ne nous est pas destinée.") from exc
    except Exception as exc:
        raise OnionError("Couche malformée.") from exc

    if not isinstance(layer, dict) or not {"n", "f", "b"} <= set(layer):
        raise OnionError("Structure de couche invalide.")

    next_hop, final, blob = layer["n"], layer["f"], layer["b"]
    if not isinstance(next_hop, str) or not isinstance(final, bool):
        raise OnionError("Champs de couche de type incorrect.")
    if not isinstance(blob, bytes):
        raise OnionError("Contenu de couche de type incorrect.")

    if final:
        try:
            blob = unpad(blob)
        except Exception as exc:
            raise OnionError("Remplissage final incohérent.") from exc
    return next_hop, final, blob


def forward_cell(content: bytes, cell_size: int = CELL_SIZE) -> bytes:
    """
    Remet une couche épluchée au format cellule avant réémission.

    C'est ce re-remplissage qui empêche la taille de décroître le long du
    chemin, et donc de trahir la position d'un relais dans le circuit.
    """
    return to_cell(content, cell_size)


def select_path(registry, own_id: str, destination: str, hops: int = DEFAULT_HOPS,
                require_authenticated: bool = True) -> list[str]:
    """
    Choisit un chemin de relais dans le registre.

    Deux règles gouvernent le choix. Les relais doivent être joignables et
    authentifiés — un relais injoignable fait perdre le message, un relais non
    authentifié peut être une identité forgée. Et le chemin privilégie des
    sources de découverte distinctes : trois relais découverts par le même
    canal ont plus de chances d'appartenir au même opérateur, ce qui annulerait
    la protection.
    """
    import random

    candidats = [
        peer for peer in registry.all()
        if peer.peer_id not in (own_id, destination)
        and peer.endpoint and not peer.blocked and peer.is_alive()
        and not peer.endpoint.startswith("lora://")      # radio : textes courts seulement (17.15)
        and (peer.authenticated or not require_authenticated)
    ]
    if len(candidats) < hops:
        raise OnionError(
            f"{len(candidats)} relais utilisable(s) pour un chemin de {hops} : "
            "il faut davantage de pairs authentifiés et joignables.")

    # Regrouper par source, puis piocher en alternant les groupes.
    groupes: dict[str, list] = {}
    for peer in candidats:
        groupes.setdefault(peer.source, []).append(peer)
    for membres in groupes.values():
        random.shuffle(membres)

    chemin: list[str] = []
    ordre = list(groupes)
    random.shuffle(ordre)
    while len(chemin) < hops:
        progresse = False
        for source in ordre:
            if groupes[source] and len(chemin) < hops:
                chemin.append(groupes[source].pop().peer_id)
                progresse = True
        if not progresse:
            break
    if len(chemin) < hops:
        raise OnionError("Chemin incomplet : diversité de relais insuffisante.")
    return chemin


def diversity(registry, path: list[str]) -> int:
    """Nombre de sources de découverte distinctes représentées dans un chemin."""
    sources = set()
    for peer_id in path:
        peer = registry.get(peer_id)
        if peer is not None:
            sources.add(peer.source)
    return len(sources)
