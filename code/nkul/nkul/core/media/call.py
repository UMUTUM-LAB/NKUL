"""
nkul/core/media/call.py — Session d'appel audio et vidéo.

Un appel se compose de deux canaux de nature opposée, et les confondre serait
l'erreur de conception.

La **signalisation** — proposer, accepter, raccrocher — emprunte le canal de
messagerie ordinaire : chiffrée de bout en bout, signée, et acheminée par le
routage en oignon ou par Tor si l'utilisateur les a activés. Elle est rare et
tolère parfaitement la latence.

Le **flux média** voyage en direct, par datagrammes UDP. Ce n'est pas un choix
de facilité mais une contrainte arithmétique : sur notre routage en oignon, une
trame audio de quatre-vingts octets occuperait une cellule de 8 192 octets, soit
un facteur cent deux, et le brassage ajouterait six cent soixante millisecondes
— quand la conversation cesse d'être naturelle au-delà de quatre cents.

Conséquence à énoncer sans détour : **passer un appel révèle votre adresse
réseau à votre correspondant**. Le mode relayé l'atténue en faisant transiter le
flux par un pair de confiance, au prix d'un aller-retour supplémentaire.
"""

from __future__ import annotations

import asyncio
import hashlib
import hmac
import secrets
import time
from dataclasses import dataclass, field
from enum import Enum

import cbor2

from .flow import JitterBuffer, RateController, redondance_conseillee
from .packet import (
    AUDIO, CONTROLE, MediaCipher, MediaError, MediaPacket, SILENCE, VIDEO,
    VOIE_AUDIO, VOIE_SIGNAL, VOIE_VIDEO, open_with_sequence, seal_with_sequence,
    voie_de,
)

CONTEXTE_CLE_MEDIA = b"nkul-media-key-v1"
INTERVALLE_RAPPORT_S = 1.0
EXPIRATION_SONNERIE_S = 30.0
SILENCE_AVANT_FIN_S = 12.0

# Recherche du chemin (à la manière d'ICE). Chaque extrémité sonde toutes les
# adresses candidates de l'autre ; une adresse n'est retenue qu'une fois
# PROUVÉE DANS LES DEUX SENS : la sonde y est arrivée ET sa réponse en est
# revenue. Recevoir un paquet par un chemin ne prouve pas qu'on peut y répondre
# — une box qui renvoie vers sa propre adresse publique le fait souvent dans un
# seul sens, et l'appel devenait muet des deux côtés (régression de la 17.1).
INTERVALLE_SONDE_S = 0.1
DUREE_SONDAGE_S = 10.0
# Passé la recherche intensive, on continue de sonder doucement : un chemin
# direct qui s'ouvre plus tard est repris, et un relais n'est jamais définitif.
INTERVALLE_SONDE_LENT_S = 1.0
# Sans chemin prouvé passé ce délai, le flux emprunte la connexion de
# messagerie — plus lente, mais elle passe partout où la messagerie passe.
DELAI_BASCULE_RELAIS_S = 4.0
MAGIC_STUN = 0x2112A442
# Un chemin coupé dans un seul sens n'est jamais prouvé : les deux extrémités
# passent alors d'elles-mêmes au relais. (Ancien réglage, conservé pour
# compatibilité de configuration.)
DELAI_SUIVRE_RELAIS_S = 2.0
# Un meilleur chemin prouvé remplace la route en place ; un chemin moins bon ne
# la remplace que si elle est muette depuis ce délai.
DELAI_ROUTE_MUETTE_S = 1.5
# Route prouvée dont les sondes d'entretien ne reviennent plus depuis ce délai
# (trois sondes perdues) : elle est perdue ; relais immédiat, et on cherche.
DELAI_ROUTE_PERDUE_S = 3.5
# Adresses découvertes en cours d'appel (paquet authentique venu d'ailleurs).
MAX_CANDIDATS_DECOUVERTS = 4


def priorite(adresse: tuple[str, int] | None) -> int:
    """
    Préférence d'un chemin : la boucle locale, puis le réseau local, puis
    l'Internet. Les deux extrémités appliquent la même règle et convergent
    donc vers le même chemin.
    """
    import ipaddress

    if not adresse:
        return 0
    try:
        ip = ipaddress.ip_address(adresse[0])
    except ValueError:
        return 0
    if ip.is_loopback:
        return 4
    if ip.is_private or ip.is_link_local:
        return 3
    if ip in ipaddress.ip_network("100.64.0.0/10"):
        return 2          # traduction d'adresses de l'opérateur
    return 1


class CallState(Enum):
    """États d'un appel, du plus précoce au plus tardif."""

    REPOS = "repos"
    PROPOSE = "proposé"          # nous appelons, en attente de réponse
    SONNE = "sonne"              # on nous appelle
    ETABLISSEMENT = "établissement"
    ACTIF = "actif"
    TERMINE = "terminé"
    ECHOUE = "échoué"


class CallError(Exception):
    """Appel impossible, refusé, ou interrompu."""


def derive_media_key(shared_secret: bytes, call_id: str) -> bytes:
    """
    Clé du flux média, dérivée du secret partagé et de l'identifiant d'appel.

    Distincte de la clé de messagerie : la compromission d'un enregistrement
    d'appel ne doit pas livrer l'historique écrit, et chaque appel emploie une
    clé qui lui est propre.
    """
    return hmac.new(shared_secret, CONTEXTE_CLE_MEDIA + call_id.encode(),
                    hashlib.sha256).digest()


@dataclass
class CallStats:
    """Mesures d'un appel en cours, telles que l'interface les présente."""

    debut: float = field(default_factory=time.monotonic)
    paquets_emis: int = 0
    paquets_recus: int = 0
    octets_emis: int = 0
    octets_recus: int = 0
    perte_distante: float = 0.0
    aller_retour_ms: float = 0.0

    @property
    def duree_s(self) -> float:
        return time.monotonic() - self.debut

    def resume(self) -> dict:
        return {
            "durée_s": round(self.duree_s, 1),
            "émis": self.paquets_emis, "reçus": self.paquets_recus,
            "ko_émis": round(self.octets_emis / 1024, 1),
            "ko_reçus": round(self.octets_recus / 1024, 1),
            "perte_distante": round(self.perte_distante, 4),
            "aller_retour_ms": round(self.aller_retour_ms, 1),
        }


class _MediaProtocol(asyncio.DatagramProtocol):
    """Réception des datagrammes média d'un appel."""

    def __init__(self, session: "CallSession") -> None:
        self.session = session
        self.transport = None

    def connection_made(self, transport) -> None:
        self.transport = transport

    def datagram_received(self, data: bytes, addr) -> None:
        self.session.on_datagram(data, addr)

    def error_received(self, exc) -> None:
        pass          # un datagramme perdu n'est pas un incident


class CallSession:
    """
    Un appel, de la proposition au raccrochage.

    La session ne capture ni ne restitue le son : elle transporte des trames
    déjà encodées et livre celles qu'elle reçoit. Cette séparation permet de
    l'éprouver intégralement avec des trames synthétiques, sans microphone ni
    carte son — et de changer de codec sans toucher au transport.
    """

    def __init__(self, call_id: str, peer_id: str, media_key: bytes,
                 sortant: bool, video: bool = False,
                 on_frame=None, on_state=None, on_video=None) -> None:
        self.call_id = call_id
        self.peer_id = peer_id
        self.sortant = sortant
        self.video = video
        self.state = CallState.REPOS
        self.cree_a = time.time()          # pour l'historique des appels
        self.a_ete_actif = False

        self._chiffre_sortant = MediaCipher(media_key, sortant=True)
        self._chiffre_entrant = MediaCipher(media_key, sortant=False)
        # Les deux sens emploient des nonces distincts : c'est le sens qui les
        # sépare, non la clé, qui reste commune.
        if not sortant:
            self._chiffre_sortant.sens, self._chiffre_entrant.sens = (
                self._chiffre_entrant.sens, self._chiffre_sortant.sens)

        self.tampon = JitterBuffer()
        self.debit = RateController()
        self.stats = CallStats()

        self._transport = None
        self._protocole = None
        self.port_local = 0
        self._distant: tuple[str, int] | None = None
        # Un compteur par voie : la voie audio reste contiguë, sans les trous
        # que laissaient les fragments vidéo et les trames de silence.
        self._sequences = {VOIE_AUDIO: 0, VOIE_VIDEO: 0, VOIE_SIGNAL: 0}
        # Séquence audio reçue « déroulée » au-delà des 65 536 trames : sans
        # cela, après une vingtaine de minutes, chaque trame paraissait arrivée
        # en retard et le son s'éteignait.
        self._audio_etendue = -1
        self._debut_media = 0.0
        self._derniere_reception = 0.0
        self._dernier_rapport = 0.0
        self._taches: list[asyncio.Task] = []
        self._on_frame = on_frame
        self._on_state = on_state
        self._on_video = on_video
        self.on_perte = None       # rappel(session, séquence) : trame audio perdue
        self.on_arrivee = None     # rappel(paquet) : trame audio reçue, avant le tampon
        self.on_image_cle = None   # rappel() : le correspondant réclame une image clé
        self._derniere_demande_cle = 0.0
        self.codecs_distants: list[str] = ["pcm"]
        self.media = None          # chaînes audio et vidéo, posées par le noyau
        # Chemin du flux
        self.candidats: list[tuple[str, int]] = []   # adresses à sonder
        self.relais = None         # fonction(datagramme) : repli par la messagerie
        self.via_relais = False
        # Adresse cachée (17.7) : le flux passe par le passage UDP d'un relais
        # tiers — (adresse du relais, jeton de notre jambe). Aucune sonde, aucun
        # chemin direct : le correspondant ne voit que l'adresse du relais.
        self.relais_udp: tuple[tuple[str, int], bytes] | None = None
        # Masqué sans passage UDP : tout le flux emprunte la messagerie relayée.
        self.masque = False
        self.rel_distant: dict | None = None      # passage proposé par l'appelant
        self.masque_distant = False
        self.passage_alloue = False                # à libérer sur NOTRE relais en fin d'appel
        self._recu_direct = False  # un chemin direct est prouvé dans les deux sens
        self._derniere_directe = 0.0
        self._plus_recent: dict[int, int] = {}      # séquence étendue la plus récente, par voie
        self._stun: dict[tuple[str, int], asyncio.Future] = {}
        self._sondes: dict[bytes, tuple[tuple[str, int], float]] = {}   # en attente de réponse
        self.valides: dict[tuple[str, int], float] = {}   # chemin prouvé -> aller-retour (s)
        self._decouverts: list[tuple[str, int]] = []
        self._relance = None                                # réveille la recherche
        # Journal du chemin : ce qui a été sondé, prouvé, abandonné. Écrit dans
        # nkul-appels.log à la fin de l'appel — de quoi comprendre un appel
        # muet chez l'utilisateur sans avoir à le reproduire.
        self.journal: list[str] = []

    # ------------------------------------------------------------- états

    def _noter(self, texte: str) -> None:
        horodatage = time.monotonic() - (self._debut_media or time.monotonic())
        self.journal.append(f"+{horodatage:6.2f}s  {texte}")
        del self.journal[:-80]

    def _changer(self, etat: CallState, motif: str = "") -> None:
        if self.state is etat:
            return
        self.state = etat
        if self._on_state:
            self._on_state(self, etat, motif)

    @property
    def actif(self) -> bool:
        return self.state is CallState.ACTIF

    # --------------------------------------------------------- transport

    async def bind(self, host: str = "0.0.0.0", port: int = 0) -> int:
        """Ouvre le point d'écoute média et retourne le port obtenu."""
        boucle = asyncio.get_running_loop()
        self._transport, self._protocole = await boucle.create_datagram_endpoint(
            lambda: _MediaProtocol(self), local_addr=(host, port))
        self.port_local = self._transport.get_extra_info("sockname")[1]
        self._marquer_priorite()
        return self.port_local

    def _marquer_priorite(self) -> None:
        """
        Marque le flux comme temps réel (DSCP « EF », 46).

        Les box et réseaux qui gèrent la qualité de service font alors passer
        la voix avant les téléchargements. Sans effet là où ce n'est pas géré
        (Windows l'ignore hors stratégie de groupe), mais jamais nuisible.
        """
        import socket as _socket

        prise = self._transport.get_extra_info("socket") if self._transport else None
        if prise is None:
            return
        try:
            prise.setsockopt(_socket.IPPROTO_IP, _socket.IP_TOS, 46 << 2)
        except (OSError, AttributeError):
            pass

    def set_remote(self, host: str, port: int) -> None:
        self._distant = (host, port)

    async def start(self) -> None:
        """Démarre l'émission des rapports et la surveillance de l'appel."""
        if self.relais_udp is not None:
            self._distant = self.relais_udp[0]
        elif self.masque and self._distant is None:
            self._distant = ("0.0.0.0", 9)           # jamais employé : tout passe par la messagerie
        if self._distant is None:
            raise CallError("Aucun point de terminaison média pour ce correspondant.")
        self._debut_media = time.monotonic()
        self._derniere_reception = time.monotonic()
        self.a_ete_actif = True
        self._changer(CallState.ACTIF)
        self._taches.append(asyncio.create_task(self._boucle_rapports()))
        self._relance = asyncio.Event()
        if self.relais_udp is not None:
            self._noter(f"début · adresse cachée · passage UDP du relais {self.relais_udp[0]}")
            return
        if self.masque:
            # Pas de passage UDP : la messagerie relayée porte le flux, et l'on
            # ne sonde RIEN — une sonde directe donnerait notre adresse.
            self.via_relais = self.relais is not None
            self._noter("début · adresse cachée · flux par la messagerie relayée")
            return
        self._noter(f"début · route initiale {self._distant} · candidats {self._cibles()}"
                    f" · relais {'disponible' if self.relais else 'absent'}")
        self._taches.append(asyncio.create_task(self._sonder()))

    async def stop(self, motif: str = "raccroché") -> None:
        if self.state is not CallState.TERMINE:
            self._noter(f"fin · {motif} · chemin {self.chemin} · reçus {self.stats.paquets_recus}"
                        f" · émis {self.stats.paquets_emis}")
        for tache in self._taches:
            tache.cancel()
        self._taches.clear()
        if self._transport is not None:
            self._transport.close()
            self._transport = None
        self._changer(CallState.TERMINE, motif)

    # ---------------------------------------------------------- émission

    def _numero(self, payload_type: int) -> int:
        """Prochain numéro de séquence de la voie correspondant au type."""
        voie = voie_de(payload_type)
        numero = self._sequences[voie] & 0xFFFF
        self._sequences[voie] += 1
        return numero

    def _emettre(self, datagramme: bytes) -> None:
        """Émet un datagramme, en direct ou par le relais de la messagerie."""
        if self.relais_udp is not None:
            if self._transport is not None:
                adresse, jeton = self.relais_udp
                self._transport.sendto(jeton + datagramme, adresse)
            return
        if self.masque:
            if self.relais is not None:
                self.relais(datagramme)
            return
        if self.via_relais and self.relais is not None:
            self.relais(datagramme)
        elif self._transport is not None and self._distant is not None:
            self._transport.sendto(datagramme, self._distant)

    def send_frame(self, payload: bytes, video: bool = False,
                   cle: bool = False) -> bool:
        """
        Émet une trame déjà encodée.

        Retourne False si l'appel n'est pas actif : l'appelant n'a pas à
        connaître l'état interne pour éviter une exception sur chaque trame.
        """
        if not self.actif or self._transport is None or self._distant is None:
            return False

        paquet = MediaPacket(
            payload_type=VIDEO if video else AUDIO,
            sequence=self._numero(VIDEO if video else AUDIO),
            timestamp=int((time.monotonic() - self._debut_media) * 1000),
            payload=payload,
            flags=0x01 if cle else 0,
            bitrate=self.debit.debit // 100)

        datagramme = seal_with_sequence(self._chiffre_sortant, paquet)
        self._emettre(datagramme)
        self.stats.paquets_emis += 1
        self.stats.octets_emis += len(datagramme)
        return True

    def send_silence(self) -> bool:
        """
        Émet une trame de confort pendant un silence.

        Cesser toute émission économiserait de la bande passante mais empêcherait
        de distinguer un correspondant silencieux d'un appel coupé, et ferait
        perdre la mesure du réseau au moment où elle sert à préparer la reprise.
        """
        if not self.actif or self._transport is None or self._distant is None:
            return False
        paquet = MediaPacket(
            payload_type=SILENCE, sequence=self._numero(SILENCE),
            timestamp=int((time.monotonic() - self._debut_media) * 1000),
            payload=b"", bitrate=self.debit.debit // 100)
        self._emettre(seal_with_sequence(self._chiffre_sortant, paquet))
        self.stats.paquets_emis += 1
        return True

    # --------------------------------------------------------- réception

    def on_datagram(self, data: bytes, addr) -> None:
        """Traite un datagramme reçu : déchiffre, mesure, range dans le tampon."""
        arrivee = time.monotonic()
        if addr and self._stun and self._reponse_stun(data, addr):
            return
        try:
            paquet = open_with_sequence(self._chiffre_entrant, data)
        except MediaError:
            return          # paquet d'un autre appel, ou altéré : ignoré

        if addr and (self.relais_udp is not None or self.masque):
            # Adresse cachée : seul le passage du relais est une source admise ;
            # on n'apprend aucune autre adresse, et l'on ne répond à aucune sonde
            # (une réponse donnerait notre adresse).
            if self.relais_udp is None or (addr[0], addr[1]) != self.relais_udp[0]:
                return
            addr = None
        if addr is None and paquet.payload_type == CONTROLE and (self.relais_udp or self.masque):
            if self._sonde_ou_reponse_masquee(paquet):
                return
        # Sondes et réponses de sonde : traitées avant toute règle de route.
        # Elles ne déplacent jamais la route par elles-mêmes — seule une
        # réponse à NOTRE sonde, revenue de l'adresse sondée, prouve un chemin.
        if paquet.payload_type == CONTROLE and self._sonde_ou_reponse(paquet, addr, arrivee):
            return

        # Fraîcheur : un paquet authentique peut avoir été capturé puis rejoué.
        voie = data[0]
        etendu = (self._chiffre_entrant._cycles_voie.get(voie, 0) << 16) | paquet.sequence
        frais = etendu > self._plus_recent.get(voie, -1)
        if frais:
            self._plus_recent[voie] = etendu

        if addr:                               # arrivé en direct (pas par le relais)
            adresse = (addr[0], addr[1])
            if adresse == self._distant:
                if self._recu_direct:
                    self._derniere_directe = arrivee
            elif frais:
                # Un paquet authentique et nouveau, venu d'une adresse que la
                # route n'emploie pas : son contenu est bon, mais le chemin est
                # à ÉPROUVER, pas à suivre — il peut ne fonctionner que dans un
                # sens.
                self._decouvrir(adresse, arrivee)
            else:
                return                         # rejeu d'ailleurs : il ne prouve rien

        self._derniere_reception = arrivee
        self.stats.paquets_recus += 1
        self.stats.octets_recus += len(data)
        self.debit.observer(paquet.timestamp, arrivee)

        if paquet.payload_type == CONTROLE:
            self._traiter_rapport(paquet)
            return
        if paquet.payload_type == SILENCE:
            return
        if paquet.payload_type == VIDEO:
            # Les fragments d'image contournent le tampon de gigue, conçu pour
            # des trames audio de vingt millisecondes : ils sont réassemblés à
            # part, et une image incomplète est simplement abandonnée.
            if self._on_video:
                self._on_video(self, paquet)
            return

        if self.on_arrivee is not None:
            self.on_arrivee(paquet)               # dès l'arrivée, avant le tampon
        self.tampon.push(self._derouler(paquet.sequence), paquet, arrivee=arrivee)
        # On vide le tampon de tout ce qui est jouable. Ne retirer qu'UNE trame
        # par paquet reçu laissait, après chaque perte, des trames bloquées
        # dans le tampon : la latence s'accumulait de perte en perte.
        while self._on_frame:
            attendue = self.tampon._prochaine_sequence
            trame = self.tampon.pop()
            if trame is not None:
                self._on_frame(self, trame)
                continue
            if self.tampon._prochaine_sequence == attendue:
                break                                   # elle peut encore arriver
            if self.on_perte is not None:               # déclarée perdue
                self.on_perte(self, attendue)

    # ------------------------------------------------ recherche du chemin

    @property
    def chemin(self) -> str:
        if self.relais_udp is not None:
            return "relais tiers"
        if self.masque:
            return "relais (messagerie)"
        if self.via_relais:
            return "relais"
        return "direct" if self._recu_direct else "recherche"

    def _sonde(self, cible: tuple[str, int], arrivee: float) -> None:
        """Émet une sonde vers une adresse : une demande de réponse, chiffrée."""
        if self._transport is None:
            return
        jeton = secrets.token_bytes(8)
        self._sondes[jeton] = (cible, arrivee)
        if len(self._sondes) > 256:                       # sondes restées sans réponse
            for vieux in list(self._sondes)[:64]:
                self._sondes.pop(vieux, None)
        paquet = MediaPacket(
            payload_type=CONTROLE, sequence=self._numero(CONTROLE),
            timestamp=int((arrivee - self._debut_media) * 1000),
            payload=cbor2.dumps({"sonde": jeton}))
        try:
            self._transport.sendto(seal_with_sequence(self._chiffre_sortant, paquet), cible)
        except Exception:
            pass

    def _sonde_ou_reponse_masquee(self, paquet: MediaPacket) -> bool:
        """En mode caché, les sondes du correspondant sont ignorées (sans réponse)."""
        try:
            corps = cbor2.loads(paquet.payload)
        except Exception:
            return False
        return isinstance(corps, dict) and ("sonde" in corps or "vu" in corps)

    def _sonde_ou_reponse(self, paquet: MediaPacket, addr, arrivee: float) -> bool:
        """Traite une sonde (on répond) ou une réponse (un chemin est prouvé)."""
        try:
            corps = cbor2.loads(paquet.payload)
        except Exception:
            return False
        if not isinstance(corps, dict):
            return False
        jeton = corps.get("sonde")
        if isinstance(jeton, bytes) and len(jeton) == 8:
            # On répond à l'adresse d'où vient la sonde : c'est ce qui prouve
            # au sondeur le chemin RETOUR. Une sonde rejouée par un tiers lui
            # vaut une réponse chiffrée qu'il ne sait pas lire, sans plus.
            if addr and self._transport is not None:
                reponse = MediaPacket(
                    payload_type=CONTROLE, sequence=self._numero(CONTROLE),
                    timestamp=int((arrivee - self._debut_media) * 1000),
                    payload=cbor2.dumps({"vu": jeton}))
                try:
                    self._transport.sendto(
                        seal_with_sequence(self._chiffre_sortant, reponse), addr)
                except Exception:
                    pass
            return True
        jeton = corps.get("vu")
        if isinstance(jeton, bytes):
            attendue = self._sondes.pop(jeton, None)
            if attendue is not None and addr and (addr[0], addr[1]) == attendue[0]:
                self._prouver(attendue[0], arrivee - attendue[1], arrivee)
            return True
        return False

    def _prouver(self, adresse: tuple[str, int], aller_retour: float, arrivee: float) -> None:
        """Un chemin est prouvé dans les deux sens : on le prend s'il est meilleur."""
        if adresse not in self.valides:
            self._noter(f"chemin prouvé {adresse} (aller-retour {aller_retour * 1000:.0f} ms)")
        self.valides[adresse] = aller_retour
        actuel = self._distant if self._recu_direct else None
        route_muette = arrivee - self._derniere_directe > DELAI_ROUTE_MUETTE_S
        if (actuel is None or priorite(adresse) > priorite(actuel)
                or (route_muette and adresse != actuel)):
            self._distant = adresse
        if self._distant == adresse:
            if not self._recu_direct or self.via_relais:
                self._noter(f"route directe : {adresse}")
            self._recu_direct = True
            self._derniere_directe = arrivee
            self.via_relais = False            # le chemin direct s'est ouvert

    def _decouvrir(self, adresse: tuple[str, int], arrivee: float) -> None:
        """Adresse inconnue d'où arrive le correspondant : on l'éprouve aussitôt."""
        if adresse not in self.candidats and adresse not in self._decouverts:
            self._decouverts.append(adresse)
            del self._decouverts[:-MAX_CANDIDATS_DECOUVERTS]
            self._noter(f"adresse découverte {adresse} : à éprouver")
        self._sonde(adresse, arrivee)

    def _cibles(self) -> list[tuple[str, int]]:
        cibles = self.candidats + self._decouverts + ([self._distant] if self._distant else [])
        # Les meilleures d'abord : sur la même machine, la boucle locale passe
        # devant l'adresse publique de la box.
        return sorted(dict.fromkeys(cibles), key=priorite, reverse=True)

    async def _sonder(self) -> None:
        """
        Sonde les adresses candidates jusqu'à prouver un chemin, puis veille.

        Envoyées des deux côtés à la fois, les sondes ouvrent chacune le passage
        dans la box de l'expéditeur — c'est le « perçage ». Sans chemin prouvé
        au bout de DELAI_BASCULE_RELAIS_S, le flux passe par le relais ; la
        recherche continue doucement, et le direct est repris dès qu'il s'ouvre.
        Un chemin prouvé qui se tait est remis en question.
        """
        debut = time.monotonic()
        while self.actif:
            maintenant = time.monotonic()
            if self._recu_direct and maintenant - self._derniere_directe > DELAI_ROUTE_PERDUE_S:
                # Les sondes d'entretien ne reviennent plus : le chemin est
                # perdu (box redémarrée, changement de réseau). Le flux passe
                # aussitôt par le relais, et la recherche reprend.
                self._recu_direct = False
                debut = maintenant
                self._noter(f"route {self._distant} perdue")
                if self.relais is not None:
                    self.via_relais = True
                    self._noter("relais (le temps de retrouver un chemin)")
            if not self._recu_direct:
                for cible in self._cibles():
                    self._sonde(cible, maintenant)
                if (not self.via_relais and self.relais is not None
                        and maintenant - debut > DELAI_BASCULE_RELAIS_S):
                    self.via_relais = True
                    self._noter(f"aucun chemin prouvé en {DELAI_BASCULE_RELAIS_S:.0f} s : relais")
            elif self.via_relais:
                self.via_relais = False
            intensif = maintenant - debut < DUREE_SONDAGE_S and not self._recu_direct
            try:
                await asyncio.wait_for(self._relance.wait(),
                                       INTERVALLE_SONDE_S if intensif else INTERVALLE_SONDE_LENT_S)
                self._relance.clear()
            except asyncio.TimeoutError:
                pass
            if self._recu_direct:
                # Sondes d'entretien : elles gardent les box ouvertes et
                # mesurent les chemins meilleurs que celui en place.
                meilleurs = [c for c in self._cibles() if priorite(c) > priorite(self._distant)]
                for cible in [self._distant] + meilleurs:
                    self._sonde(cible, time.monotonic())

    async def adresse_reflexive(self, serveurs, delai_s: float = 1.5):
        """
        Adresse publique de CE port média, telle qu'un serveur STUN la voit.

        Interrogé depuis la prise de l'appel elle-même : c'est l'adresse que la
        box a attribuée à ce port précis — celle que le correspondant doit
        sonder. Une requête depuis une autre prise donnerait un autre port.
        """
        import os
        import struct

        if self._transport is None:
            return None
        boucle = asyncio.get_running_loop()
        for serveur in serveurs or []:
            try:
                hote, port = serveur[0], int(serveur[1])
                infos = await asyncio.wait_for(
                    boucle.getaddrinfo(hote, port, family=2, type=2), 1.0)
                cible = infos[0][4][:2]
            except Exception:
                continue
            transaction = os.urandom(12)
            futur = boucle.create_future()
            self._stun[(cible[0], cible[1])] = futur
            futur.transaction = transaction
            try:
                self._transport.sendto(struct.pack(">HHI", 1, 0, MAGIC_STUN) + transaction,
                                       cible)
                return await asyncio.wait_for(futur, delai_s)
            except Exception:
                continue
            finally:
                self._stun.pop((cible[0], cible[1]), None)
        return None

    def _reponse_stun(self, data: bytes, addr) -> bool:
        """Réponse STUN attendue, venue du serveur interrogé — et d'aucun autre."""
        import struct

        futur = self._stun.get(tuple(addr[:2]))
        if futur is None or futur.done() or len(data) < 20:
            return False
        if struct.unpack(">I", data[4:8])[0] != MAGIC_STUN or \
                data[8:20] != getattr(futur, "transaction", b""):
            return False
        from ...services.nat_traversal import NATTraverser
        futur.set_result(NATTraverser._parse(data))
        return True

    def _derouler(self, sequence: int) -> int:
        """Séquence audio étendue, qui continue de croître après 65 535."""
        if self._audio_etendue < 0:
            self._audio_etendue = sequence
            return sequence
        base = self._audio_etendue & ~0xFFFF
        candidats = (base + sequence, base + 0x10000 + sequence,
                     base - 0x10000 + sequence)
        etendue = min(candidats, key=lambda c: abs(c - self._audio_etendue))
        self._audio_etendue = max(self._audio_etendue, etendue)
        return etendue

    def demander_image_cle(self) -> bool:
        """
        Réclame une image clé au correspondant (une image vidéo s'est perdue).

        Une image VP9 ou H.264 se décode à partir des précédentes : après une
        perte, tout ce qui suit est faux jusqu'à la prochaine image clé. On la
        réclame au lieu d'attendre la suivante spontanée (dix secondes). Au plus
        une demande toutes les 300 ms.
        """
        maintenant = time.monotonic()
        if not self.actif or maintenant - self._derniere_demande_cle < 0.3:
            return False
        self._derniere_demande_cle = maintenant
        paquet = MediaPacket(
            payload_type=CONTROLE, sequence=self._numero(CONTROLE),
            timestamp=int((maintenant - self._debut_media) * 1000),
            payload=cbor2.dumps({"cle": 1}))
        self._emettre(seal_with_sequence(self._chiffre_sortant, paquet))
        return True

    def _traiter_rapport(self, paquet: MediaPacket) -> None:
        """Exploite un rapport de réception émis par le correspondant."""
        try:
            corps = cbor2.loads(paquet.payload)
        except Exception:
            return
        if not isinstance(corps, dict):
            return
        if corps.get("cle"):
            if self.on_image_cle is not None:
                self.on_image_cle()
            return
        self.stats.perte_distante = float(corps.get("perte", 0.0))
        emis_a = corps.get("echo")
        if isinstance(emis_a, (int, float)):
            self.stats.aller_retour_ms = max(
                0.0, (time.monotonic() - self._debut_media) * 1000 - emis_a)
        # Le correspondant annonce ce qu'il observe : sa perte pèse sur notre
        # décision de débit autant que nos propres mesures.
        self.debit.mettre_a_jour(max(self.stats.perte_distante,
                                     self.tampon.taux_perte))

    async def _boucle_rapports(self) -> None:
        """
        Émet périodiquement un rapport de réception, et surveille le silence.

        Sans rapport, chaque extrémité ne connaîtrait que sa propre réception :
        l'émetteur ignorerait que ses paquets se perdent, et n'aurait aucune
        raison de réduire son débit.
        """
        while self.actif:
            await asyncio.sleep(INTERVALLE_RAPPORT_S)
            if not self.actif:
                return

            if time.monotonic() - self._derniere_reception > SILENCE_AVANT_FIN_S:
                await self.stop("correspondant injoignable")
                return

            self.debit.mettre_a_jour(self.tampon.taux_perte)
            corps = cbor2.dumps({
                "perte": round(self.tampon.taux_perte, 4),
                "gigue": round(self.tampon.retard_ms, 1),
                "echo": int((time.monotonic() - self._debut_media) * 1000),
                "debit": self.debit.debit,
            }, canonical=True)

            paquet = MediaPacket(
                payload_type=CONTROLE, sequence=self._numero(CONTROLE),
                timestamp=int((time.monotonic() - self._debut_media) * 1000),
                payload=corps)
            if self._transport is not None and self._distant is not None:
                self._emettre(seal_with_sequence(self._chiffre_sortant, paquet))

    # ------------------------------------------------------------ rapport

    def snapshot(self) -> dict:
        return {
            "appel": self.call_id[:8],
            "correspondant": self.peer_id[:16],
            "état": self.state.value,
            "vidéo": self.video,
            "chemin": self.chemin,
            "redondance": redondance_conseillee(self.tampon.taux_perte),
            **self.stats.resume(),
            "tampon": self.tampon.snapshot(),
            "flux": self.debit.snapshot(self.video),
        }


# ----------------------------------------------------------- signalisation

def nouvel_identifiant() -> str:
    """Identifiant d'appel, tiré au sort et lié à une seule session."""
    return secrets.token_hex(8)


def lire_candidats(valeur) -> list[tuple[str, int]]:
    """Adresses candidates reçues du réseau : contrôlées une à une, huit au plus."""
    import ipaddress

    candidats = []
    for element in (valeur if isinstance(valeur, list) else [])[:8]:
        if not isinstance(element, str) or ":" not in element:
            continue
        hote, _, port = element.rpartition(":")
        try:
            ipaddress.ip_address(hote.strip("[]"))
        except ValueError:
            continue
        if port.isdigit() and 1 <= int(port) <= 65535:
            candidats.append((hote.strip("[]"), int(port)))
    return candidats


def nouvelle_proposition(call_id: str, video: bool, port_media: int,
                         adresses: list[str],
                         codecs: list[str] | None = None,
                         candidats: list[str] | None = None,
                         rel: dict | None = None, masque: bool = False,
                         accuse: bool = True) -> bytes:
    """
    Compose une proposition d'appel.

    Les adresses candidates sont annoncées à la manière d'ICE : l'adresse locale
    permet un appel sur le même réseau sans passer par l'extérieur, l'adresse
    publique couvre le cas général.
    """
    return cbor2.dumps({
        "id": call_id, "v": bool(video), "port": int(port_media),
        "adr": [str(a) for a in adresses], "ts": int(time.time()),
        "codecs": list(codecs or ["pcm"]),
        **({"cand": list(candidats)[:8]} if candidats else {}),
        # Adresse cachée (17.7) : le passage UDP du relais de l'appelant, ou
        # « masque » s'il n'en a pas (flux par la messagerie relayée).
        **({"rel": rel} if rel else {}),
        **({"masque": True} if masque else {}),
        # Accusé de sonnerie demandé (17.11). Un poste plus ancien ignore la
        # clé ; un poste récent ne répond par CALL_RINGING qu'à ce signal —
        # un ancien appelant ne connaîtrait pas ce type de message.
        **({"acc": True} if accuse else {}),
    }, canonical=True)


def lire_proposition(brut: bytes) -> dict:
    """Relit une proposition en contrôlant chaque champ."""
    try:
        corps = cbor2.loads(brut)
    except Exception as exc:
        raise CallError("Proposition d'appel illisible.") from exc
    if not isinstance(corps, dict):
        raise CallError("Proposition malformée.")

    call_id = corps.get("id")
    port = corps.get("port")
    if not isinstance(call_id, str) or len(call_id) != 16:
        raise CallError("Identifiant d'appel invalide.")
    if not isinstance(port, int) or not (1 <= port <= 65535):
        raise CallError("Port média invalide.")
    adresses = [a for a in corps.get("adr", []) if isinstance(a, str)][:8]
    # Liste vide tolérée (17.11.1) : un poste 17.11 sans accès Internet en
    # envoyait une ; l'appelé se rabat sur l'adresse d'où vient l'appelant.

    horodatage = corps.get("ts", 0)
    # Même tolérance d'horloge que l'enveloppe (5 min, 17.11) : à 120 s, un
    # poste mal réglé voyait ses appels écartés en silence.
    if isinstance(horodatage, int) and abs(time.time() - horodatage) > 360:
        raise CallError("Proposition périmée — appel probablement abandonné.")

    rel = corps.get("rel")
    if not (isinstance(rel, dict) and isinstance(rel.get("udp"), str)
            and isinstance(rel.get("j"), bytes) and len(rel["j"]) == 16):
        rel = None
    return {"id": call_id, "video": bool(corps.get("v")), "port": port,
            "adresses": adresses, "rel": rel, "masque": bool(corps.get("masque")),
            "accuse": corps.get("acc") is True,
        "codecs": [c for c in corps.get("codecs", ["pcm"]) if isinstance(c, str) and len(c) <= 8][:12] or ["pcm"],
        "candidats": lire_candidats(corps.get("cand")),
    }
