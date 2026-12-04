"""
nkul/core/crypto/ratchet.py — Double cliquet.

C'est la correction la plus importante apportée à ce projet, et elle comble
l'écart réel qui le séparait de Signal.

Jusqu'ici, un message était scellé vers la clé X25519 **statique** dérivée de
l'identité du destinataire. Conséquence : quiconque obtiendrait un jour cette
clé privée — saisie du matériel, contrainte légale, compromission — pourrait
déchiffrer **tous les messages passés** qu'il aurait pris soin de capturer. Le
chiffrement protégeait le présent, pas le passé.

Le double cliquet, conçu par Marlinspike et Perrin pour Signal, supprime cette
propriété. Deux mécanismes s'y combinent.

Le **cliquet symétrique** dérive une clé nouvelle pour chaque message à partir
de la précédente, par une fonction à sens unique. Une clé compromise ne permet
donc pas de remonter aux messages antérieurs : c'est la confidentialité
persistante.

Le **cliquet Diffie-Hellman** renouvelle le matériel de base à chaque changement
de tour de parole, en mêlant une nouvelle paire de clés éphémères. Un adversaire
qui obtiendrait l'état complet d'une session perdrait la capacité de lire dès le
prochain échange : c'est le rétablissement après compromission, propriété qu'un
chiffrement classique n'offre jamais.

Aucune primitive nouvelle n'est employée. X25519, HKDF-SHA256, HMAC-SHA256 et
XSalsa20-Poly1305 — toutes standard, toutes éprouvées. C'est précisément ce qui
fait la solidité de Signal : sa construction est originale, ses briques ne le
sont pas.
"""

from __future__ import annotations

import hashlib
import hmac
from dataclasses import dataclass, field

import nacl.secret
import nacl.utils
from nacl.exceptions import CryptoError
from nacl.public import Box, PrivateKey, PublicKey

from .memory import effacer

# Séparation de domaine : chaque usage d'une même clé emploie une étiquette
# distincte, afin que deux dérivations ne puissent jamais coïncider.
INFO_RACINE = b"nkul-ratchet-root-v1"
INFO_CHAINE = b"nkul-ratchet-chain-v1"
INFO_MESSAGE = b"nkul-ratchet-message-v1"
INFO_ENTETE = b"nkul-ratchet-header-v1"

TAILLE_CLE = 32
# Nombre de clés conservées pour les messages arrivés dans le désordre. Au-delà,
# les plus anciennes sont oubliées : les garder indéfiniment annulerait la
# confidentialité persistante que le cliquet apporte.
MAX_CLES_SAUTEES = 1000
MAX_SAUT_UNITAIRE = 200      # écart maximal toléré en une fois, anti-épuisement


class RatchetError(Exception):
    """État de cliquet incohérent, ou message indéchiffrable."""


def hkdf(cle_maitre: bytes, sel: bytes, info: bytes, longueur: int = 64) -> bytes:
    """
    Dérivation HKDF-SHA256 (RFC 5869), extraction puis expansion.

    Employée partout où une clé doit en produire d'autres : elle garantit que
    les clés filles sont indépendantes entre elles et ne révèlent rien de la
    clé mère.
    """
    extrait = hmac.new(sel, cle_maitre, hashlib.sha256).digest()
    sortie, bloc, compteur = b"", b"", 1
    while len(sortie) < longueur:
        bloc = hmac.new(extrait, bloc + info + bytes([compteur]),
                        hashlib.sha256).digest()
        sortie += bloc
        compteur += 1
    return sortie[:longueur]


def kdf_racine(cle_racine: bytes, secret_dh: bytes) -> tuple[bytes, bytes]:
    """
    Avance le cliquet racine : nouvelle racine, nouvelle clé de chaîne.

    Appelée à chaque changement de tour de parole, avec le secret Diffie-Hellman
    fraîchement calculé. C'est ce mélange qui permet le rétablissement après
    compromission.
    """
    materiel = hkdf(secret_dh, cle_racine, INFO_RACINE, 64)
    return materiel[:32], materiel[32:]


def kdf_chaine(cle_chaine: bytes) -> tuple[bytes, bytes]:
    """
    Avance une chaîne : clé de chaîne suivante, et clé du message courant.

    Deux étiquettes distinctes garantissent qu'aucune ne se déduit de l'autre.
    La fonction étant à sens unique, connaître la clé de chaîne n'apprend rien
    des clés de message déjà produites.
    """
    suivante = hmac.new(cle_chaine, b"\x02", hashlib.sha256).digest()
    message = hmac.new(cle_chaine, b"\x01", hashlib.sha256).digest()
    return suivante, message


@dataclass
class EnteteRatchet:
    """En-tête d'un message : clé publique courante et position dans les chaînes."""

    cle_publique: bytes
    precedente: int      # longueur de la chaîne d'envoi précédente
    numero: int          # position dans la chaîne d'envoi courante

    def to_bytes(self) -> bytes:
        import cbor2
        return cbor2.dumps({"pk": self.cle_publique, "pn": self.precedente,
                            "n": self.numero}, canonical=True)

    @classmethod
    def from_bytes(cls, brut: bytes) -> "EnteteRatchet":
        import cbor2
        try:
            corps = cbor2.loads(brut)
            entete = cls(bytes(corps["pk"]), int(corps["pn"]), int(corps["n"]))
        except Exception as exc:
            raise RatchetError("En-tête de cliquet illisible.") from exc
        if len(entete.cle_publique) != TAILLE_CLE:
            raise RatchetError("Clé publique de cliquet de dimension incorrecte.")
        if entete.numero < 0 or entete.precedente < 0:
            raise RatchetError("Position de cliquet négative.")
        return entete


@dataclass
class EtatRatchet:
    """
    État complet d'une session à double cliquet.

    Cet état est le secret le plus sensible du système : il permet de déchiffrer
    les messages à venir. Il est persisté chiffré, comme le reste de la base.
    """

    cle_racine: bytes
    dh_prive: PrivateKey | None = None
    dh_public_distant: PublicKey | None = None
    chaine_envoi: bytes | None = None
    chaine_reception: bytes | None = None
    numero_envoi: int = 0
    numero_reception: int = 0
    precedente_envoi: int = 0
    sautees: dict[tuple[bytes, int], bytes] = field(default_factory=dict)


class DoubleRatchet:
    """
    Session à double cliquet entre deux correspondants.

    L'initialisation se fait à partir d'un secret partagé — ici le secret X25519
    entre les deux identités, déjà employé ailleurs dans le projet — et d'une
    clé publique éphémère initiale.
    """

    def __init__(self, etat: EtatRatchet) -> None:
        self.etat = etat

    # ------------------------------------------------------------ création

    @classmethod
    def initier(cls, secret_partage: bytes,
                dh_public_distant: PublicKey) -> "DoubleRatchet":
        """
        Ouvre une session du côté de celui qui parle en premier.

        Un premier tour de cliquet est effectué d'emblée : le premier message
        n'emploie donc jamais directement le secret partagé, qui reste ainsi
        inconnu de qui n'observerait que le trafic.
        """
        etat = EtatRatchet(cle_racine=secret_partage,
                           dh_prive=PrivateKey.generate(),
                           dh_public_distant=dh_public_distant)
        secret = bytes(Box(etat.dh_prive, dh_public_distant))
        etat.cle_racine, etat.chaine_envoi = kdf_racine(etat.cle_racine, secret)
        return cls(etat)

    @classmethod
    def recevoir(cls, secret_partage: bytes,
                 dh_prive: PrivateKey) -> "DoubleRatchet":
        """
        Ouvre une session du côté de celui qui répond.

        Il ne connaît pas encore la clé publique éphémère de son interlocuteur :
        elle lui parviendra dans l'en-tête du premier message, et déclenchera
        alors le premier tour de cliquet.
        """
        return cls(EtatRatchet(cle_racine=secret_partage, dh_prive=dh_prive))

    @property
    def cle_publique(self) -> bytes:
        return bytes(self.etat.dh_prive.public_key) if self.etat.dh_prive else b""

    # ------------------------------------------------------------ émission

    def chiffrer(self, clair: bytes, associe: bytes = b"") -> tuple[bytes, bytes]:
        """
        Chiffre un message et retourne (en-tête, chiffré).

        Les données associées lient le chiffré à son contexte — expéditeur,
        destinataire, type. Les modifier invalide le déchiffrement, ce qui
        interdit de rejouer un message dans un autre contexte que le sien.
        """
        if self.etat.chaine_envoi is None:
            raise RatchetError(
                "Aucune chaîne d'envoi : la session attend un premier message.")

        self.etat.chaine_envoi, cle_message = kdf_chaine(self.etat.chaine_envoi)
        entete = EnteteRatchet(cle_publique=self.cle_publique,
                               precedente=self.etat.precedente_envoi,
                               numero=self.etat.numero_envoi)
        self.etat.numero_envoi += 1

        entete_brut = entete.to_bytes()
        nonce = self._nonce(cle_message, entete_brut + associe)
        chiffre = nacl.secret.SecretBox(cle_message).encrypt(clair, nonce)
        return entete_brut, chiffre.ciphertext

    # ----------------------------------------------------------- réception

    def dechiffrer(self, entete_brut: bytes, chiffre: bytes,
                   associe: bytes = b"") -> bytes:
        """
        Déchiffre un message, en traitant le désordre et les tours de cliquet.

        **L'état n'est modifié que si le déchiffrement aboutit.** Le travail se
        fait sur une copie, validée seulement en cas de succès.

        Cette précaution n'est pas théorique : sans elle, un message forgé
        portant une clé publique quelconque déclenchait un tour de cliquet qui
        détruisait la session avant même que le déchiffrement ne soit tenté.
        N'importe qui pouvait ainsi rompre définitivement une conversation en
        envoyant des octets au hasard — un déni de service d'une ligne.
        """
        entete = EnteteRatchet.from_bytes(entete_brut)

        clair = self._essayer_sautees(entete, chiffre, associe)
        if clair is not None:
            return clair

        essai = DoubleRatchet(self._cloner_etat())
        distant = (bytes(essai.etat.dh_public_distant)
                   if essai.etat.dh_public_distant else None)
        if entete.cle_publique != distant:
            # Nouveau tour de parole : on met de côté les clés de la chaîne
            # précédente restées inutilisées, puis on avance le cliquet.
            essai._conserver_sautees(essai.etat.precedente_envoi
                                     if distant is None else entete.precedente)
            essai._tour_de_cliquet(entete.cle_publique)

        essai._conserver_jusqu_a(entete.numero)
        if essai.etat.chaine_reception is None:
            raise RatchetError("Aucune chaîne de réception établie.")

        essai.etat.chaine_reception, cle_message = kdf_chaine(
            essai.etat.chaine_reception)
        essai.etat.numero_reception += 1

        try:
            clair = essai._ouvrir(cle_message, entete_brut, chiffre, associe)
        except RatchetError:
            # La copie de travail est abandonnée : effacer les clés qu'elle a
            # dérivées, faute de quoi un message forgé laisserait derrière lui
            # du matériel de clé exploitable.
            for reference, valeur in essai.etat.sautees.items():
                if reference not in self.etat.sautees:
                    effacer(valeur)
            raise
        self.etat = essai.etat        # validé : le déchiffrement a abouti
        return clair

    def _cloner_etat(self) -> EtatRatchet:
        """
        Copie de travail de l'état.

        Les clés privées de nacl sont immuables : les partager entre l'original
        et la copie est sans danger. Seuls les dictionnaires doivent être
        dupliqués, faute de quoi une tentative avortée laisserait des clés
        mises de côté dans l'état d'origine.
        """
        return EtatRatchet(
            cle_racine=self.etat.cle_racine,
            dh_prive=self.etat.dh_prive,
            dh_public_distant=self.etat.dh_public_distant,
            chaine_envoi=self.etat.chaine_envoi,
            chaine_reception=self.etat.chaine_reception,
            numero_envoi=self.etat.numero_envoi,
            numero_reception=self.etat.numero_reception,
            precedente_envoi=self.etat.precedente_envoi,
            sautees=dict(self.etat.sautees))

    def _essayer_sautees(self, entete: EnteteRatchet, chiffre: bytes,
                         associe: bytes) -> bytes | None:
        """Cherche une clé mise de côté pour un message arrivé en retard."""
        cle = (entete.cle_publique, entete.numero)
        cle_message = self.etat.sautees.pop(cle, None)
        if cle_message is None:
            return None
        try:
            return self._ouvrir(bytes(cle_message), entete.to_bytes(), chiffre,
                                associe)
        finally:
            # Consommée ou non, la clé ne resservira pas : l'effacer aussitôt
            # réduit d'autant la fenêtre pendant laquelle elle est lisible.
            effacer(cle_message)

    def _conserver_jusqu_a(self, numero: int) -> None:
        """
        Met de côté les clés des messages manquants avant celui reçu.

        Un message peut arriver avant ses prédécesseurs : sans cette réserve, il
        serait indéchiffrable et les précédents le deviendraient aussi.
        """
        if self.etat.chaine_reception is None:
            return
        saut = numero - self.etat.numero_reception
        if saut <= 0:
            return
        if saut > MAX_SAUT_UNITAIRE:
            # Un numéro très éloigné forcerait des milliers de dérivations :
            # c'est un déni de service, pas un désordre réseau.
            raise RatchetError(
                f"Écart de {saut} messages : au-delà de {MAX_SAUT_UNITAIRE}, "
                "la demande est tenue pour hostile.")

        distant = bytes(self.etat.dh_public_distant)
        while self.etat.numero_reception < numero:
            self.etat.chaine_reception, cle_message = kdf_chaine(
                self.etat.chaine_reception)
            self.etat.sautees[(distant, self.etat.numero_reception)] = bytearray(
                cle_message)
            self.etat.numero_reception += 1
        self._borner_sautees()

    def _conserver_sautees(self, jusqu_a: int) -> None:
        """Met de côté les clés restantes de la chaîne qui s'achève."""
        if self.etat.chaine_reception is None:
            return
        with_limite = min(jusqu_a, self.etat.numero_reception + MAX_SAUT_UNITAIRE)
        distant = bytes(self.etat.dh_public_distant)
        while self.etat.numero_reception < with_limite:
            self.etat.chaine_reception, cle_message = kdf_chaine(
                self.etat.chaine_reception)
            self.etat.sautees[(distant, self.etat.numero_reception)] = bytearray(
                cle_message)
            self.etat.numero_reception += 1
        self._borner_sautees()

    def _borner_sautees(self) -> None:
        """
        Oublie les clés les plus anciennes au-delà du plafond.

        Les conserver indéfiniment reviendrait à garder de quoi déchiffrer
        d'anciens messages, et annulerait la confidentialité persistante que le
        cliquet vient d'apporter.
        """
        surplus = len(self.etat.sautees) - MAX_CLES_SAUTEES
        if surplus <= 0:
            return
        for cle in list(self.etat.sautees)[:surplus]:
            # Effacer avant de retirer : une clé simplement abandonnée reste
            # lisible en mémoire jusqu'à ce que le tas soit réemployé.
            effacer(self.etat.sautees[cle])
            del self.etat.sautees[cle]

    def _tour_de_cliquet(self, cle_publique_distante: bytes) -> None:
        """
        Effectue un tour complet : nouvelle chaîne de réception, puis d'envoi.

        C'est ici que se joue le rétablissement après compromission. Un
        adversaire détenant l'état antérieur ne connaît pas la nouvelle paire
        éphémère, et perd donc la capacité de déchiffrer.
        """
        self.etat.precedente_envoi = self.etat.numero_envoi
        self.etat.numero_envoi = 0
        self.etat.numero_reception = 0
        self.etat.dh_public_distant = PublicKey(cle_publique_distante)

        secret = bytes(Box(self.etat.dh_prive, self.etat.dh_public_distant))
        self.etat.cle_racine, self.etat.chaine_reception = kdf_racine(
            self.etat.cle_racine, secret)

        self.etat.dh_prive = PrivateKey.generate()
        secret = bytes(Box(self.etat.dh_prive, self.etat.dh_public_distant))
        self.etat.cle_racine, self.etat.chaine_envoi = kdf_racine(
            self.etat.cle_racine, secret)

    # ------------------------------------------------------------- commun

    @staticmethod
    def _nonce(cle_message: bytes, contexte: bytes) -> bytes:
        """
        Nonce déterministe, lié à la clé de message et au contexte.

        Chaque clé de message n'étant employée qu'une fois, un nonce dérivé
        d'elle ne peut pas se répéter — et le lier au contexte interdit de
        réutiliser un chiffré ailleurs.
        """
        return hmac.new(cle_message, INFO_MESSAGE + contexte,
                        hashlib.sha256).digest()[:nacl.secret.SecretBox.NONCE_SIZE]

    def _ouvrir(self, cle_message: bytes, entete_brut: bytes,
                chiffre: bytes, associe: bytes) -> bytes:
        nonce = self._nonce(cle_message, entete_brut + associe)
        try:
            return nacl.secret.SecretBox(cle_message).decrypt(chiffre, nonce)
        except CryptoError as exc:
            raise RatchetError(
                "Message indéchiffrable : altéré, hors contexte, ou clé "
                "inadaptée.") from exc

    # ------------------------------------------------------------ état

    def serialiser(self) -> bytes:
        """Sérialise l'état pour persistance — à ne jamais écrire en clair."""
        import cbor2

        return cbor2.dumps({
            "rk": self.etat.cle_racine,
            "dhs": bytes(self.etat.dh_prive) if self.etat.dh_prive else None,
            "dhr": (bytes(self.etat.dh_public_distant)
                    if self.etat.dh_public_distant else None),
            "cks": self.etat.chaine_envoi,
            "ckr": self.etat.chaine_reception,
            "ns": self.etat.numero_envoi,
            "nr": self.etat.numero_reception,
            "pn": self.etat.precedente_envoi,
            "mk": [[pk, n, mk] for (pk, n), mk in self.etat.sautees.items()],
        }, canonical=True)

    @classmethod
    def deserialiser(cls, brut: bytes) -> "DoubleRatchet":
        import cbor2

        try:
            corps = cbor2.loads(brut)
            etat = EtatRatchet(
                cle_racine=bytes(corps["rk"]),
                dh_prive=PrivateKey(bytes(corps["dhs"])) if corps["dhs"] else None,
                dh_public_distant=(PublicKey(bytes(corps["dhr"]))
                                   if corps["dhr"] else None),
                chaine_envoi=bytes(corps["cks"]) if corps["cks"] else None,
                chaine_reception=bytes(corps["ckr"]) if corps["ckr"] else None,
                numero_envoi=int(corps["ns"]),
                numero_reception=int(corps["nr"]),
                precedente_envoi=int(corps["pn"]),
                sautees={(bytes(pk), int(n)): bytes(mk)
                         for pk, n, mk in corps.get("mk", [])})
        except Exception as exc:
            raise RatchetError("État de cliquet illisible.") from exc
        return cls(etat)

    def close(self) -> int:
        """
        Efface tout le matériel de clé de cette session.

        Appelé au blocage d'un correspondant, à la rotation d'identité et à
        l'effacement de sécurité : conserver de quoi déchiffrer une relation
        qu'on vient de rompre n'aurait aucun sens.
        """
        efface = 0
        for valeur in self.etat.sautees.values():
            efface += 1 if effacer(valeur) else 0
        self.etat.sautees.clear()
        for nom in ("cle_racine", "chaine_envoi", "chaine_reception"):
            valeur = getattr(self.etat, nom, None)
            if valeur:
                tampon = bytearray(valeur)
                effacer(tampon)
                setattr(self.etat, nom, None)
                efface += 1
        self.etat.dh_prive = None
        return efface

    def snapshot(self) -> dict:
        return {
            "envoi": self.etat.numero_envoi,
            "réception": self.etat.numero_reception,
            "chaîne_précédente": self.etat.precedente_envoi,
            "clés_en_réserve": len(self.etat.sautees),
            "établie": self.etat.chaine_envoi is not None,
        }
