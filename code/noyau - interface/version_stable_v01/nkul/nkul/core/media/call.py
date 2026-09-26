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
EXPIRATION_SONNERIE_S = 45.0
SILENCE_AVANT_FIN_S = 12.0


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
        self.codecs_distants: list[str] = ["pcm"]
        self.media = None          # chaînes audio et vidéo, posées par le noyau

    # ------------------------------------------------------------- états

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
        return self.port_local

    def set_remote(self, host: str, port: int) -> None:
        self._distant = (host, port)

    async def start(self) -> None:
        """Démarre l'émission des rapports et la surveillance de l'appel."""
        if self._distant is None:
            raise CallError("Aucun point de terminaison média pour ce correspondant.")
        self._debut_media = time.monotonic()
        self._derniere_reception = time.monotonic()
        self._changer(CallState.ACTIF)
        self._taches.append(asyncio.create_task(self._boucle_rapports()))

    async def stop(self, motif: str = "raccroché") -> None:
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
        self._transport.sendto(datagramme, self._distant)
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
        self._transport.sendto(
            seal_with_sequence(self._chiffre_sortant, paquet), self._distant)
        self.stats.paquets_emis += 1
        return True

    # --------------------------------------------------------- réception

    def on_datagram(self, data: bytes, addr) -> None:
        """Traite un datagramme reçu : déchiffre, mesure, range dans le tampon."""
        arrivee = time.monotonic()
        try:
            paquet = open_with_sequence(self._chiffre_entrant, data)
        except MediaError:
            return          # paquet d'un autre appel, ou altéré : ignoré

        self._derniere_reception = arrivee
        self.stats.paquets_recus += 1
        # Le paquet vient d'être authentifié par la clé de l'appel : son
        # adresse d'origine est une route qui fonctionne. On y répond désormais,
        # quelle que soit l'adresse annoncée — un pare-feu ou une box peut
        # rendre celle-ci injoignable alors que celle-là passe.
        if addr and tuple(addr[:2]) != self._distant:
            self._distant = (addr[0], addr[1])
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

        self.tampon.push(self._derouler(paquet.sequence), paquet, arrivee=arrivee)
        if self._on_frame:
            trame = self.tampon.pop()
            if trame is not None:
                self._on_frame(self, trame)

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

    def _traiter_rapport(self, paquet: MediaPacket) -> None:
        """Exploite un rapport de réception émis par le correspondant."""
        try:
            corps = cbor2.loads(paquet.payload)
        except Exception:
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
                self._transport.sendto(
                    seal_with_sequence(self._chiffre_sortant, paquet), self._distant)

    # ------------------------------------------------------------ rapport

    def snapshot(self) -> dict:
        return {
            "appel": self.call_id[:8],
            "correspondant": self.peer_id[:16],
            "état": self.state.value,
            "vidéo": self.video,
            "redondance": redondance_conseillee(self.tampon.taux_perte),
            **self.stats.resume(),
            "tampon": self.tampon.snapshot(),
            "flux": self.debit.snapshot(self.video),
        }


# ----------------------------------------------------------- signalisation

def nouvel_identifiant() -> str:
    """Identifiant d'appel, tiré au sort et lié à une seule session."""
    return secrets.token_hex(8)


def nouvelle_proposition(call_id: str, video: bool, port_media: int,
                         adresses: list[str],
                         codecs: list[str] | None = None) -> bytes:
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
    if not adresses:
        raise CallError("Aucune adresse candidate.")

    horodatage = corps.get("ts", 0)
    if isinstance(horodatage, int) and abs(time.time() - horodatage) > 120:
        raise CallError("Proposition périmée — appel probablement abandonné.")

    return {"id": call_id, "video": bool(corps.get("v")), "port": port,
            "adresses": adresses,
        "codecs": [c for c in corps.get("codecs", ["pcm"]) if isinstance(c, str)][:4] or ["pcm"],
    }
