"""
nkul/core/media/packet.py — Format de paquet pour les flux temps réel.

Les messages de NKUL voyagent dans une enveloppe CBOR signée : robuste, mais
trop lourde pour un flux qui émet cinquante paquets par seconde. Une signature
Ed25519 pèse soixante-quatre octets pour une trame audio qui en compte quatre-
vingts, et la vérifier cinquante fois par seconde consommerait inutilement.

Les paquets média emploient donc un en-tête compact et un chiffrement
authentifié : l'intégrité est assurée par le sceau du chiffrement, pas par une
signature séparée. C'est le compromis retenu par SRTP, pour les mêmes raisons.

La clé provient de la session déjà établie entre les deux correspondants : un
appel n'ouvre aucun canal moins protégé que la messagerie.
"""

from __future__ import annotations

import struct
from dataclasses import dataclass

import nacl.secret
import nacl.utils
from nacl.exceptions import CryptoError

# Types de charge
AUDIO = 0
VIDEO = 1
CONTROLE = 2          # rapports de réception, demandes de débit
SILENCE = 3           # trame de confort, émise pendant les silences

# En-tête : type (1), indicateurs (1), séquence (2), horodatage (4), débit (2)
FORMAT_ENTETE = ">BBHIH"
TAILLE_ENTETE = struct.calcsize(FORMAT_ENTETE)

DRAPEAU_CLE = 0x01        # trame clé (vidéo) : décodable sans les précédentes
DRAPEAU_REDONDANT = 0x02  # porte une copie de la trame précédente
DRAPEAU_FIN = 0x04        # dernier paquet du flux

MAX_CHARGE = 1200         # tient dans un datagramme sans fragmentation IP


class MediaError(Exception):
    """Paquet illisible, altéré, ou hors séquence irrécupérable."""


@dataclass
class MediaPacket:
    """Un paquet de flux temps réel."""

    payload_type: int
    sequence: int
    timestamp: int          # millisecondes depuis le début de l'appel
    payload: bytes
    flags: int = 0
    bitrate: int = 0        # débit courant annoncé, en centaines de bits/s

    @property
    def est_cle(self) -> bool:
        return bool(self.flags & DRAPEAU_CLE)

    def to_bytes(self) -> bytes:
        """Sérialise l'en-tête et la charge."""
        if len(self.payload) > MAX_CHARGE:
            raise MediaError(
                f"Charge de {len(self.payload)} octets : maximum {MAX_CHARGE}, "
                "au-delà le datagramme serait fragmenté.")
        entete = struct.pack(FORMAT_ENTETE, self.payload_type, self.flags,
                             self.sequence & 0xFFFF, self.timestamp & 0xFFFFFFFF,
                             min(65535, self.bitrate))
        return entete + self.payload

    @classmethod
    def from_bytes(cls, brut: bytes) -> "MediaPacket":
        if len(brut) < TAILLE_ENTETE:
            raise MediaError("Paquet tronqué.")
        type_charge, drapeaux, sequence, horodatage, debit = struct.unpack(
            FORMAT_ENTETE, brut[:TAILLE_ENTETE])
        if type_charge not in (AUDIO, VIDEO, CONTROLE, SILENCE):
            raise MediaError(f"Type de charge inconnu : {type_charge}")
        return cls(payload_type=type_charge, sequence=sequence,
                   timestamp=horodatage, payload=brut[TAILLE_ENTETE:],
                   flags=drapeaux, bitrate=debit)


# Voies de chiffrement. Chaque type de flux a son propre domaine de nonces et son
# propre compteur de séquence : la voie audio ne voit plus de « trous » laissés
# par les fragments vidéo ou les trames de silence — trous que le tampon de
# gigue comptait comme des pertes, dégradant à tort la qualité de l'appel.
VOIE_AUDIO = 0
VOIE_VIDEO = 1
VOIE_SIGNAL = 2          # silence de confort et rapports de réception


def voie_de(payload_type: int) -> int:
    """Voie de chiffrement d'un type de charge."""
    if payload_type == AUDIO:
        return VOIE_AUDIO
    if payload_type == VIDEO:
        return VOIE_VIDEO
    return VOIE_SIGNAL


class MediaCipher:
    """
    Chiffrement authentifié d'un flux, à clé de session.

    Le nonce dérive du numéro de séquence et du sens du flux : deux paquets ne
    peuvent donc jamais le réutiliser, y compris entre les deux sens de l'appel.
    Une réutilisation de nonce compromettrait la confidentialité de l'ensemble
    du flux, pas seulement du paquet fautif.
    """

    def __init__(self, key: bytes, sortant: bool) -> None:
        if len(key) != nacl.secret.SecretBox.KEY_SIZE:
            raise MediaError("Clé de flux de dimension incorrecte.")
        self.box = nacl.secret.SecretBox(key)
        self.sens = 0x01 if sortant else 0x02
        # Cycles et dernière séquence, par voie.
        self._cycles_voie: dict[int, int] = {}
        self._derniere_voie: dict[int, int] = {}

    def _nonce(self, sequence: int, cycles: int, voie: int = VOIE_AUDIO) -> bytes:
        """
        Nonce de vingt-quatre octets : sens, voie, cycles, séquence.

        Le sens et la voie séparent les domaines : deux paquets de sens ou de
        voies différents ne peuvent jamais partager un nonce, même à numéro de
        séquence égal. La séquence tenant sur seize bits, elle repasse par zéro
        toutes les 65 536 trames ; le compteur de cycles garantit l'unicité
        au-delà.
        """
        return (bytes([self.sens, voie]) + cycles.to_bytes(6, "big")
                + sequence.to_bytes(2, "big") + b"\x00" * 14)

    def seal(self, packet: MediaPacket) -> bytes:
        voie = voie_de(packet.payload_type)
        derniere = self._derniere_voie.get(voie, -1)
        if packet.sequence < derniere:
            self._cycles_voie[voie] = self._cycles_voie.get(voie, 0) + 1
        self._derniere_voie[voie] = packet.sequence
        return self.box.encrypt(
            packet.to_bytes(),
            self._nonce(packet.sequence, self._cycles_voie.get(voie, 0), voie)
        ).ciphertext

    def open(self, brut: bytes, sequence_attendue: int = 0,
             voie: int = VOIE_AUDIO) -> MediaPacket:
        """
        Déchiffre un paquet.

        Le numéro de séquence figure en clair dans le nonce, qu'il faut donc
        reconstituer. Les cycles voisins sont essayés afin de tolérer un paquet
        arrivé juste avant ou après un rebouclage du compteur.
        """
        courant = self._cycles_voie.get(voie, 0)
        for cycles in (courant, courant + 1, max(0, courant - 1)):
            try:
                clair = self.box.decrypt(
                    brut, self._nonce(sequence_attendue & 0xFFFF, cycles, voie))
            except CryptoError:
                continue
            paquet = MediaPacket.from_bytes(clair)
            if voie_de(paquet.payload_type) != voie:
                raise MediaError("Paquet annonçant une voie qui n'est pas la sienne.")
            self._cycles_voie[voie] = cycles
            return paquet
        raise MediaError("Paquet média illisible : clé, séquence ou intégrité.")


def seal_with_sequence(cipher: MediaCipher, packet: MediaPacket) -> bytes:
    """
    Émet un paquet en préfixant sa séquence en clair.

    Le récepteur en a besoin pour reconstituer le nonce. Divulguer un numéro de
    séquence ne renseigne pas sur le contenu — un observateur compte de toute
    façon les paquets qui passent.
    """
    return (bytes([voie_de(packet.payload_type)])
            + packet.sequence.to_bytes(2, "big") + cipher.seal(packet))


def open_with_sequence(cipher: MediaCipher, brut: bytes) -> MediaPacket:
    """Lit un paquet émis par `seal_with_sequence` : voie, séquence, sceau."""
    if len(brut) < 4:
        raise MediaError("Datagramme trop court.")
    voie = brut[0]
    if voie not in (VOIE_AUDIO, VOIE_VIDEO, VOIE_SIGNAL):
        raise MediaError("Voie inconnue.")
    sequence = int.from_bytes(brut[1:3], "big")
    return cipher.open(brut[3:], sequence, voie)
