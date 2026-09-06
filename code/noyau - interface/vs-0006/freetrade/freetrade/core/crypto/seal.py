"""
core/crypto/seal.py — Motif d'identité déterministe.

Le calcul du motif est ici, hors de toute dépendance graphique : il sert
également au tracé de la carte d'identité, produite sans Qt. L'interface
graphique et le générateur de carte partagent donc exactement le même motif,
ce qui est indispensable — deux motifs divergents pour une même clé ruineraient
l'intérêt de la comparaison visuelle.
"""

from __future__ import annotations

import hashlib

GRID = 7  # 7 colonnes : 4 générées, 3 obtenues par miroir


def seal_bytes(peer_id: str) -> bytes:
    """
    Flux d'octets stable servant de source au motif.

    SHAKE-256 fournit exactement le nombre d'octets voulu : une cellule ne
    réutilise jamais les bits d'une autre, sinon des régularités apparaissent et
    deux sceaux différents finissent par se ressembler.
    """
    try:
        raw = bytes.fromhex(peer_id)
    except ValueError:
        raw = peer_id.encode("utf-8", errors="replace")
    half = GRID // 2 + 1
    return hashlib.shake_256(b"FREETRADE-SEAL-v1" + raw).digest(GRID * half)


def seal_matrix(peer_id: str) -> list[list[int]]:
    """
    Matrice 7×7 de valeurs 0 à 3 : vide, léger, moyen, plein.

    Seules les quatre premières colonnes sont tirées du condensat ; les trois
    autres en sont le miroir. La symétrie rend le motif reconnaissable d'un coup
    d'œil plutôt que déchiffrable cellule par cellule.

    La répartition est volontairement dense — un octet sur huit seulement laisse
    une cellule vide. Un motif clairsemé se lit mal, et deux motifs clairsemés
    se ressemblent.
    """
    flux = seal_bytes(peer_id)
    half = GRID // 2 + 1
    matrix = [[0] * GRID for _ in range(GRID)]
    for row in range(GRID):
        for col in range(half):
            rang = flux[row * half + col] & 0b111
            if rang == 0:
                value = 0
            elif rang <= 2:
                value = 1
            elif rang <= 5:
                value = 2
            else:
                value = 3
            matrix[row][col] = value
            matrix[row][GRID - 1 - col] = value
    return matrix
