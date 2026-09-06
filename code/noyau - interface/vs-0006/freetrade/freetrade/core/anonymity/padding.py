"""
core/anonymity/padding.py — Uniformisation de la taille des messages.

La taille d'un message chiffré est visible de tout observateur du réseau, et
elle en dit beaucoup : un accusé de réception, un message court et un transfert
de fichier se distinguent au premier coup d'œil. Sur une conversation suivie,
la suite des tailles constitue une signature exploitable.

Chaque charge utile est donc portée à la taille du palier supérieur d'une grille
fixe. Le coût est une bande passante gaspillée ; le bénéfice est qu'un
observateur ne distingue plus « oui » de « rendez-vous annulé, ne viens pas ».
"""

from __future__ import annotations

import os
import struct

# Paliers en octets. Le premier absorbe la quasi-totalité des messages
# conversationnels ; les suivants montent géométriquement pour éviter de
# gaspiller des mégaoctets sur un transfert de fichier.
BUCKETS = (512, 2_048, 8_192, 32_768, 131_072, 524_288, 1_048_576)

HEADER = 4  # entier non signé de 32 bits portant la longueur utile


class PaddingError(Exception):
    """Charge utile trop volumineuse, ou remplissage illisible."""


def bucket_for(size: int) -> int:
    """Palier retenu pour une taille donnée."""
    for bucket in BUCKETS:
        if size + HEADER <= bucket:
            return bucket
    raise PaddingError(
        f"Charge de {size} octets : au-delà du plus grand palier ({BUCKETS[-1]}).")


def pad(payload: bytes) -> bytes:
    """
    Porte une charge utile à la taille du palier supérieur.

    Le remplissage est aléatoire plutôt que nul : des octets nuls seraient
    compressibles, et la taille compressée rétablirait l'information que le
    remplissage cherche justement à masquer.
    """
    target = bucket_for(len(payload))
    filler = target - HEADER - len(payload)
    return struct.pack(">I", len(payload)) + payload + os.urandom(filler)


def unpad(blob: bytes) -> bytes:
    """Retire le remplissage. Lève PaddingError si la structure est incohérente."""
    if len(blob) < HEADER:
        raise PaddingError("Bloc trop court pour contenir un en-tête de longueur.")
    (length,) = struct.unpack(">I", blob[:HEADER])
    if length > len(blob) - HEADER:
        raise PaddingError("Longueur annoncée supérieure au bloc reçu.")
    return blob[HEADER:HEADER + length]


# Taille de cellule employée par le routage en oignon. Toute unité transmise
# entre deux relais fait exactement cette taille, quel que soit le nombre de
# sauts restants : sans cela, la décroissance des tailles le long du chemin
# révélerait la position de chaque relais dans le circuit.
CELL_SIZE = 8_192


def pad_to(payload: bytes, size: int) -> bytes:
    """Porte une charge utile à une taille imposée."""
    if len(payload) + HEADER > size:
        raise PaddingError(
            f"Charge de {len(payload)} octets : ne tient pas dans {size}.")
    return (struct.pack(">I", len(payload)) + payload
            + os.urandom(size - HEADER - len(payload)))


def to_cell(blob: bytes, size: int = CELL_SIZE) -> bytes:
    """Met un blob au format cellule, de taille fixe."""
    return pad_to(blob, size)


def from_cell(cell: bytes) -> bytes:
    """Extrait le contenu utile d'une cellule."""
    return unpad(cell)


def overhead(payload_size: int) -> int:
    """Nombre d'octets de remplissage ajoutés pour une charge donnée."""
    return bucket_for(payload_size) - payload_size - HEADER
