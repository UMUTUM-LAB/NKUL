"""
tests/integration/test_calls.py — Appel audio et vidéo.

L'appel ne peut être éprouvé de bout en bout ici : ce conteneur n'a ni micro, ni
haut-parleur, ni caméra. Ce qui est vérifiable l'est intégralement — et c'est
l'essentiel, car la qualité perçue d'un appel se joue bien plus dans le
transport et la régulation que dans le codec.

Sont donc éprouvés : le format de paquet et son chiffrement, le tampon de gigue
face à un réseau irrégulier, la régulation de débit face à la congestion, la
signalisation entre deux nœuds réels, et un flux complet sur boucle locale avec
perte et gigue simulées.

    pytest tests/integration/test_calls.py -v
"""

from __future__ import annotations

import asyncio
import random
import sys
import time
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from nkul.core.crypto.identity import Identity
from nkul.core.kernel import ConfigManager, Kernel
from nkul.core.media import (
    AUDIO, CONTROLE, CallError, CallSession, CallState, JitterBuffer,
    MediaCipher, MediaError, MediaPacket, RateController, derive_media_key,
    redondance_conseillee,
)
from nkul.core.media.call import lire_proposition, nouvelle_proposition
from nkul.services.rendezvous import shared_secret

PASS = "phrase-secrete-de-test"


def _config(port: int) -> ConfigManager:
    return ConfigManager({
        "network": {"dht_port": port, "transport_port": port + 1000,
                    "transport_host": "127.0.0.1", "enable_dht": False,
                    "enable_lan_discovery": False, "enable_ipfs_discovery": False,
                    "keepalive_interval": 3600, "stun_servers": []},
        "ipfs": {"enabled": False}, "security": {"pow_difficulty": 1},
    })


async def _paire(tmp_path, port: int):
    alice = Kernel(_config(port), tmp_path / "alice")
    bob = Kernel(_config(port + 2), tmp_path / "bob")
    await alice.boot(PASS)
    await bob.boot(PASS)
    for source, cible, nom in ((alice, bob, "bob"), (bob, alice, "alice")):
        peer = source.registry.add(cible.identity.peer_id,
                                   endpoint=f"127.0.0.1:{cible.transport.port}",
                                   source="manuel")
        peer.authenticated = peer.trusted = True
        source.registry.set_alias(cible.identity.peer_id, nom)
    return alice, bob


# ================================================================ paquet média

def test_paquet_aller_retour():
    paquet = MediaPacket(payload_type=AUDIO, sequence=1234, timestamp=98765,
                         payload=b"x" * 80, bitrate=320)
    relu = MediaPacket.from_bytes(paquet.to_bytes())
    assert relu.sequence == 1234
    assert relu.timestamp == 98765
    assert relu.payload == b"x" * 80
    assert relu.bitrate == 320


def test_paquet_refuse_une_charge_trop_grande():
    with pytest.raises(MediaError):
        MediaPacket(AUDIO, 1, 0, b"x" * 5000).to_bytes()


def test_chiffrement_de_flux():
    import nacl.utils
    cle = nacl.utils.random(32)
    emetteur = MediaCipher(cle, sortant=True)
    recepteur = MediaCipher(cle, sortant=True)   # même sens pour relire

    paquet = MediaPacket(AUDIO, 42, 840, b"charge confidentielle")
    scelle = emetteur.seal(paquet)
    assert b"charge confidentielle" not in scelle
    assert recepteur.open(scelle, 42).payload == b"charge confidentielle"


def test_alteration_de_flux_detectee():
    import nacl.utils
    cle = nacl.utils.random(32)
    chiffre = MediaCipher(cle, sortant=True)
    scelle = bytearray(chiffre.seal(MediaPacket(AUDIO, 7, 140, b"trame")))
    scelle[-1] ^= 0xFF
    with pytest.raises(MediaError):
        MediaCipher(cle, sortant=True).open(bytes(scelle), 7)


def test_nonce_distinct_par_sens():
    """
    Les deux sens d'un appel ne doivent jamais réutiliser un nonce.

    Une réutilisation compromettrait la confidentialité de tout le flux, pas
    seulement du paquet fautif.
    """
    import nacl.utils
    cle = nacl.utils.random(32)
    aller = MediaCipher(cle, sortant=True)
    retour = MediaCipher(cle, sortant=False)
    paquet = MediaPacket(AUDIO, 5, 100, b"identique")
    assert aller.seal(paquet) != retour.seal(paquet)


def test_cle_media_distincte_de_la_messagerie():
    alice, bob = Identity.generate(), Identity.generate()
    secret = shared_secret(alice, bob.peer_id)
    cle_a = derive_media_key(secret, "appel-0001")
    cle_b = derive_media_key(secret, "appel-0002")
    assert cle_a != cle_b, "chaque appel doit employer sa propre clé"
    assert cle_a != secret, "la clé média ne doit pas être le secret partagé"


# ============================================================ tampon de gigue

def test_tampon_absorbe_le_desordre():
    tampon = JitterBuffer(frame_ms=20)
    for sequence in (0, 2, 1, 3):
        tampon.push(sequence, f"t{sequence}")
    assert [tampon.pop() for _ in range(4)] == ["t0", "t1", "t2", "t3"]


def test_tampon_s_adapte_a_la_gigue():
    """
    Le retard doit monter quand le réseau devient irrégulier.

    Un retard fixe est soit trop court — et l'on entend des trous — soit trop
    long, et la conversation devient pénible.
    """
    tampon = JitterBuffer(frame_ms=20, retard_initial_ms=40)
    horloge = 0.0
    random.seed(11)
    for sequence in range(60):
        horloge += 0.020 + random.uniform(-0.002, 0.002)
        tampon.push(sequence, sequence, arrivee=horloge)
    calme = tampon.retard_ms

    for sequence in range(60, 200):
        horloge += 0.020 + random.uniform(-0.050, 0.050)
        tampon.push(sequence, sequence, arrivee=horloge)
    assert tampon.retard_ms > calme, "le retard doit s'allonger sous la gigue"
    assert tampon.retard_ms <= 400, "et rester en deçà du seuil de conversation"


def test_tampon_ne_bloque_pas_sur_une_trame_perdue():
    """Une trame manquante ne doit jamais figer la lecture."""
    tampon = JitterBuffer(frame_ms=20)
    tampon.push(0, "t0")
    for sequence in range(2, 12):          # la trame 1 ne viendra jamais
        tampon.push(sequence, f"t{sequence}")
    assert tampon.pop() == "t0"
    assert tampon.pop() is None            # trame 1 déclarée perdue
    assert tampon.pop() == "t2"
    assert tampon.stats["perdus"] == 1


# ========================================================= régulation de débit

def test_debit_baisse_sur_la_perte():
    regulateur = RateController(debit_initial=600_000)
    horloge = 0.0
    for _ in range(5):
        horloge += 1.1
        regulateur.mettre_a_jour(0.20, horloge)
    assert regulateur.debit < 600_000
    assert regulateur.etat == "perte"


def test_debit_baisse_sur_la_derive_avant_toute_perte():
    """
    La dérive du délai précède la perte de plusieurs centaines de millisecondes.

    Attendre la perte pour réagir, c'est réagir trop tard : la file est déjà
    pleine et la latence déjà installée.
    """
    regulateur = RateController(debit_initial=600_000)
    horloge = 0.0
    for _ in range(4):
        horloge += 1.1
        regulateur._derives.extend([4.0] * 10)       # congestion naissante
        regulateur.mettre_a_jour(0.0, horloge)       # aucune perte encore
    assert regulateur.debit < 600_000
    assert regulateur.etat == "dérive"


def test_debit_remonte_sur_un_reseau_sain():
    regulateur = RateController(debit_initial=200_000)
    horloge = 0.0
    for _ in range(8):
        horloge += 1.1
        regulateur.mettre_a_jour(0.0, horloge)
    assert regulateur.debit > 200_000


def test_degradation_ordonnee():
    """La voix doit être sacrifiée en dernier, jamais avant l'image."""
    regulateur = RateController()
    paliers = []
    for debit in (1_500_000, 700_000, 300_000, 150_000, 30_000, 9_000):
        regulateur.debit = debit
        paliers.append(regulateur.palier(video_demandee=True))

    assert paliers[0].video_bps > 0 and paliers[0].largeur == 1280
    assert [p.largeur for p in paliers[:4]] == sorted(
        [p.largeur for p in paliers[:4]], reverse=True), \
        "la résolution doit décroître avant tout"
    assert paliers[4].video_bps == 0, "l'image tombe avant la voix"
    assert paliers[5].audio_bps > 0, "la voix subsiste au dernier palier"


def test_redondance_suit_la_perte():
    assert redondance_conseillee(0.0) == 0
    assert redondance_conseillee(0.05) == 1
    assert redondance_conseillee(0.25) == 2


# ================================================================ signalisation

def test_proposition_aller_retour():
    from nkul.core.media.call import nouvel_identifiant

    identifiant = nouvel_identifiant()
    corps = nouvelle_proposition(identifiant, True, 41234,
                                 ["192.168.1.42", "41.202.18.7"])
    lue = lire_proposition(corps)
    assert lue["id"] == identifiant
    assert lue["video"] is True
    assert lue["port"] == 41234
    assert lue["adresses"][0] == "192.168.1.42"


def test_proposition_malformee_refusee():
    import cbor2

    from nkul.core.media.call import nouvel_identifiant

    for corps in (b"", b"\xff\xfe",
                  cbor2.dumps({"id": "court", "port": 1, "adr": ["a"]}),
                  cbor2.dumps({"id": nouvel_identifiant(), "port": 0,
                               "adr": ["a"]}),
                  cbor2.dumps({"id": nouvel_identifiant(), "port": 9999,
                               "adr": []})):
        with pytest.raises(CallError):
            lire_proposition(corps)


def test_proposition_perimee_refusee():
    import cbor2

    from nkul.core.media.call import nouvel_identifiant

    corps = cbor2.dumps({"id": nouvel_identifiant(), "v": False, "port": 9999,
                         "adr": ["127.0.0.1"], "ts": int(time.time()) - 600},
                        canonical=True)
    with pytest.raises(CallError, match="périmée"):
        lire_proposition(corps)


# ====================================================== flux sur boucle locale

@pytest.mark.asyncio
async def test_flux_complet_entre_deux_sessions():
    """Un flux audio synthétique traverse deux sessions et parvient au lecteur."""
    alice, bob = Identity.generate(), Identity.generate()
    cle = derive_media_key(shared_secret(alice, bob.peer_id), "essai-0001")

    recues: list = []
    emetteur = CallSession("essai-0001", bob.peer_id, cle, sortant=True)
    recepteur = CallSession("essai-0001", alice.peer_id, cle, sortant=False,
                            on_frame=lambda s, t: recues.append(t))
    port_a = await emetteur.bind("127.0.0.1")
    port_b = await recepteur.bind("127.0.0.1")
    emetteur.set_remote("127.0.0.1", port_b)
    recepteur.set_remote("127.0.0.1", port_a)
    await emetteur.start()
    await recepteur.start()

    for index in range(100):
        assert emetteur.send_frame(bytes([index % 256]) * 80)
        await asyncio.sleep(0.005)
    await asyncio.sleep(0.4)

    assert emetteur.stats.paquets_emis == 100
    assert recepteur.stats.paquets_recus >= 95
    assert len(recues) >= 90, f"seulement {len(recues)} trames livrées"

    await emetteur.stop()
    await recepteur.stop()


@pytest.mark.asyncio
async def test_flux_resiste_a_la_perte():
    """
    Sous 15 % de perte, le flux doit se poursuivre et le débit s'abaisser.

    Un appel dégradé reste utile ; un appel interrompu ne l'est pas.
    """
    alice, bob = Identity.generate(), Identity.generate()
    cle = derive_media_key(shared_secret(alice, bob.peer_id), "essai-0002")

    recues: list = []
    emetteur = CallSession("essai-0002", bob.peer_id, cle, sortant=True)
    recepteur = CallSession("essai-0002", alice.peer_id, cle, sortant=False,
                            on_frame=lambda s, t: recues.append(t))
    port_a = await emetteur.bind("127.0.0.1")
    port_b = await recepteur.bind("127.0.0.1")
    emetteur.set_remote("127.0.0.1", port_b)
    recepteur.set_remote("127.0.0.1", port_a)
    await emetteur.start()
    await recepteur.start()

    # Perte simulée à l'émission : un datagramme sur sept est abandonné.
    envoi_reel = emetteur._transport.sendto
    random.seed(3)
    emetteur._transport.sendto = lambda d, a: (
        None if random.random() < 0.15 else envoi_reel(d, a))

    for index in range(150):
        emetteur.send_frame(bytes([index % 256]) * 80)
        await asyncio.sleep(0.004)
    await asyncio.sleep(0.4)

    assert len(recues) > 100, "le flux doit se poursuivre malgré la perte"
    assert recepteur.tampon.stats["perdus"] > 0, "la perte doit être constatée"
    assert redondance_conseillee(recepteur.tampon.taux_perte) >= 1, \
        "la redondance doit être conseillée sous perte"

    await emetteur.stop()
    await recepteur.stop()


# ====================================================== appel entre deux nœuds

@pytest.mark.asyncio
async def test_appel_complet_entre_deux_noeuds(tmp_path):
    """Proposition, acceptation, flux, raccrochage — entre deux nœuds réels."""
    alice, bob = await _paire(tmp_path, 18900)

    entrants: list = []
    bob.bus.subscribe("call.incoming",
                      lambda peer, session, video: entrants.append(session))
    actifs: list = []
    alice.bus.subscribe("call.active",
                        lambda peer, session: actifs.append(session))

    resultat = await alice.place_call("bob")
    await asyncio.sleep(1.0)

    assert entrants, "Bob doit être averti de l'appel entrant"
    session_bob = entrants[0]
    assert session_bob.state is CallState.SONNE

    await bob.answer_call(session_bob.call_id, True)
    await asyncio.sleep(1.0)

    assert actifs, "Alice doit apprendre que l'appel est accepté"
    session_alice = alice.calls[resultat["call_id"]]
    assert session_alice.actif and session_bob.actif

    for index in range(60):
        session_alice.send_frame(bytes([index % 256]) * 80)
        await asyncio.sleep(0.005)
    await asyncio.sleep(0.4)
    assert session_bob.stats.paquets_recus >= 50

    termines = await alice.end_call(resultat["call_id"])
    await asyncio.sleep(0.8)
    assert termines == 1
    assert not alice.calls
    assert session_bob.state is CallState.TERMINE

    await alice.shutdown()
    await bob.shutdown()


@pytest.mark.asyncio
async def test_appel_refuse(tmp_path):
    alice, bob = await _paire(tmp_path, 18910)
    refus: list = []
    alice.bus.subscribe("call.rejected",
                        lambda peer, session, motif: refus.append(motif))

    resultat = await alice.place_call("bob")
    await asyncio.sleep(0.8)
    identifiant = next(iter(bob.calls))
    await bob.answer_call(identifiant, False)
    await asyncio.sleep(0.8)

    assert refus, "le refus doit être signalé à l'appelant"
    assert not bob.calls
    await alice.shutdown()
    await bob.shutdown()


@pytest.mark.asyncio
async def test_appel_refuse_si_pair_non_authentifie(tmp_path):
    """
    Un appel révèle l'adresse réseau : il exige une authentification préalable.

    Sans cette règle, un inconnu ferait sonner n'importe quel poste et
    obtiendrait l'adresse de son occupant.
    """
    alice, bob = await _paire(tmp_path, 18920)
    alice.registry.get(bob.identity.peer_id).authenticated = False

    from nkul.core.kernel.kernel import KernelError
    with pytest.raises(KernelError, match="authentifié"):
        await alice.place_call("bob")

    await alice.shutdown()
    await bob.shutdown()


@pytest.mark.asyncio
async def test_un_seul_appel_a_la_fois(tmp_path):
    alice, bob = await _paire(tmp_path, 18930)
    from nkul.core.kernel.kernel import KernelError

    await alice.place_call("bob")
    await asyncio.sleep(0.6)
    identifiant = next(iter(bob.calls))
    await bob.answer_call(identifiant, True)
    await asyncio.sleep(0.6)

    with pytest.raises(KernelError, match="déjà en cours"):
        await alice.place_call("bob")

    await alice.end_call()
    await alice.shutdown()
    await bob.shutdown()


# ============================================ chaîne média de bout en bout

import threading as _threading
import time as _time


class _FauxMicro:
    """
    Micro synthétique : de la PAROLE (syllabes voisées, consonnes, courtes
    pauses), une trame toutes les 20 ms, depuis un fil séparé.

    Une tonalité continue ne convient plus depuis la 17.3 : la réduction de
    bruit la reconnaît — à raison — comme un bruit stationnaire et l'efface,
    comme elle effacerait un ventilateur.
    """

    def __init__(self, frequence):
        self.frequence, self._stop = frequence, _threading.Event()

    def demarrer(self, rappel):
        import sys as _sys
        _sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "unit"))
        from voix_synthetique import en_trames, parole

        voix = parole(12, graine=self.frequence, f0=(self.frequence * 0.25, self.frequence * 0.4),
                      niveau=0.5, pauses=(0.04, 0.12))
        trames = list(en_trames(voix))
        from nkul.core.media.devices import niveau_sonore
        # Part des trames où l'on parle : ce qu'un haut-parleur doit restituer.
        self.taux_actif = sum(niveau_sonore(t) > 0.1 for t in trames) / len(trames)

        def boucle():
            rang = 0
            while not self._stop.is_set():
                rappel(trames[rang % len(trames)])
                rang += 1
                _time.sleep(0.02)
        _threading.Thread(target=boucle, daemon=True).start()

    def arreter(self):
        self._stop.set()


class _FauxHautParleur:
    def __init__(self):
        self._stop, self.audibles, self.total = _threading.Event(), 0, 0

    def demarrer(self, fournir):
        from nkul.core.media.devices import niveau_sonore

        def boucle():
            while not self._stop.is_set():
                pcm = fournir(640)
                self.total += 1
                if niveau_sonore(pcm) > 0.1:
                    self.audibles += 1
                _time.sleep(0.02)
        _threading.Thread(target=boucle, daemon=True).start()

    def arreter(self):
        self._stop.set()


class _FausseCamera:
    def __init__(self, couleur):
        self.couleur = couleur

    def ouvrir(self):
        pass

    def lire(self):
        import numpy as np
        image = np.zeros((480, 640, 3), np.uint8)
        image[:] = self.couleur
        return image

    def fermer(self):
        pass


@pytest.mark.asyncio
async def test_appel_video_de_bout_en_bout(tmp_path):
    """
    Non-régression : « pas de vidéo, pas de son, zéro paquet émis ».

    La session d'appel savait chiffrer et transporter, mais rien n'ouvrait le
    micro, n'alimentait le haut-parleur ni ne capturait la caméra. Ce test fait
    passer une tonalité et des images reconnaissables dans les deux sens, et
    vérifie que chacun reçoit ce que l'AUTRE émet.
    """
    import cv2
    import numpy as np

    from nkul.core.kernel import ConfigManager, Kernel

    def config(port):
        return ConfigManager({
            "network": {"dht_port": port, "transport_port": port + 1000,
                        "transport_host": "0.0.0.0", "enable_dht": False,
                        "enable_lan_discovery": False, "enable_ipfs_discovery": False,
                        "keepalive_interval": 3600, "stun_servers": []},
            "ipfs": {"enabled": False}, "security": {"pow_difficulty": 1}})

    alice = Kernel(config(18780), tmp_path / "alice")
    bob = Kernel(config(18782), tmp_path / "bob")
    for noeud in (alice, bob):
        await noeud.boot("phrase-de-test")
        await noeud.start_background()
    for source, cible, nom in ((alice, bob, "bob"), (bob, alice, "alice")):
        source.registry.add(cible.identity.peer_id,
                            endpoint=f"127.0.0.1:{cible.transport.port}", source="m")
        source.registry.set_alias(cible.identity.peer_id, nom)
    await alice.connect("bob")
    await asyncio.sleep(1.2)

    haut_parleurs, images = {}, {alice: [], bob: []}
    for noeud, frequence, couleur in ((alice, 440, (0, 0, 255)), (bob, 660, (0, 255, 0))):
        noeud._source_micro = _FauxMicro(frequence)
        haut_parleurs[noeud] = noeud._sortie_son = _FauxHautParleur()
        noeud._source_camera = _FausseCamera(couleur)
        noeud.bus.subscribe("call.video_remote",
                            lambda session, image, n=noeud: images[n].append(image))

    entrant = {}
    bob.bus.subscribe("call.incoming",
                      lambda peer, session, video: entrant.setdefault("id", session.call_id))
    appel = await alice.place_call("bob", video=True)
    await asyncio.sleep(0.8)
    await bob.answer_call(entrant["id"])
    await asyncio.sleep(2.5)

    def couleur(image):
        # Depuis la 17.3, l'image remise à l'interface est déjà décodée.
        if isinstance(image, (bytes, bytearray)):
            image = cv2.imdecode(np.frombuffer(image, np.uint8), 1)
        return tuple(int(x) for x in image[image.shape[0] // 2, image.shape[1] // 2])

    for noeud, session_id, attendue in ((alice, appel["call_id"], (0, 255, 0)),
                                        (bob, entrant["id"], (0, 0, 255))):
        session = noeud.calls[session_id]
        assert session.stats.paquets_emis > 50, "des paquets doivent être émis"
        assert session.stats.paquets_recus > 50, "des paquets doivent être reçus"
        hp = haut_parleurs[noeud]
        assert hp.audibles > hp.total * 0.5, \
            f"le son reçu doit être audible ({hp.audibles}/{hp.total})"
        assert images[noeud], "des images du correspondant doivent arriver"
        recue = couleur(images[noeud][-1])
        assert all(abs(a - b) < 20 for a, b in zip(recue, attendue)), \
            f"chacun doit voir la caméra de l'AUTRE ({recue} ≠ {attendue})"

    await alice.end_call(appel["call_id"])
    await asyncio.sleep(0.3)
    assert alice.calls.get(appel["call_id"]) is None or \
        alice.calls[appel["call_id"]].media is None, "les organes doivent être libérés"
    await alice.shutdown()
    await bob.shutdown()


def test_voies_ne_partagent_jamais_un_nonce():
    """Audio, vidéo et signalisation ont des domaines de nonces disjoints."""
    import os

    from nkul.core.media.packet import MediaCipher, VOIE_AUDIO, VOIE_SIGNAL, VOIE_VIDEO

    chiffreur = MediaCipher(os.urandom(32), sortant=True)
    nonces = {chiffreur._nonce(sequence, 0, voie)
              for voie in (VOIE_AUDIO, VOIE_VIDEO, VOIE_SIGNAL)
              for sequence in range(50)}
    assert len(nonces) == 150


def test_sequence_audio_deroulee_apres_65536():
    """Le son ne doit pas s'éteindre après ~22 minutes d'appel."""
    import os

    from nkul.core.media.call import CallSession

    session = CallSession("d" * 16, "p", os.urandom(32), sortant=True)
    valeurs = [session._derouler(s) for s in (65533, 65534, 65535, 0, 1, 2)]
    assert valeurs == sorted(valeurs), f"séquence non monotone : {valeurs}"
    assert valeurs[-1] == 65538


def test_fragmentation_et_image_incomplete_abandonnee():
    import os

    from nkul.core.media.pipeline import Reassembleur, fragmenter

    image = os.urandom(9000)
    fragments = fragmenter(7, image)
    assert len(fragments) > 1 and all(len(f) <= 1104 for f in fragments)

    r = Reassembleur()
    for fragment in fragments[:-1]:
        assert r.ajouter(fragment) is None
    assert r.ajouter(fragments[-1]) == image

    incomplet = Reassembleur(delai_s=0.0)
    for fragment in fragmenter(8, image)[1:]:
        assert incomplet.ajouter(fragment) is None
    incomplet.ajouter(fragmenter(9, b"x")[0])
    assert incomplet.stats["abandonnees"] >= 1


def test_opus_seulement_si_le_correspondant_sait_le_decoder():
    """Envoyer de l'Opus à qui ne le décode pas produirait un bruit strident."""
    from nkul.core.media.pipeline import AudioPipeline

    class _S:
        pass

    sans = AudioPipeline(_S(), None, opus_distant=False, source=None, sortie=None)
    assert sans.opus_sortant is False


# ================================ appel après redémarrage de l'appelé

def _config_appel(port):
    from nkul.core.kernel import ConfigManager
    return ConfigManager({
        "network": {"dht_port": port, "transport_port": port + 1000,
                    "transport_host": "127.0.0.1", "enable_dht": False,
                    "enable_lan_discovery": False, "enable_ipfs_discovery": False,
                    "keepalive_interval": 3600, "stun_servers": []},
        "ipfs": {"enabled": False}, "security": {"pow_difficulty": 1}})


@pytest.mark.asyncio
async def test_appel_sonne_apres_redemarrage_de_l_appele(tmp_path):
    """
    Non-régression : « l'appel est lancé, mais le nœud appelé ne reçoit pas ».

    L'authentification ne survit pas au redémarrage. Après celui de l'appelé,
    l'appelant le croyait encore authentifié et appelait ; l'appelé rejetait la
    proposition en silence — son poste ne sonnait jamais. Un correspondant
    connu est désormais ré-authentifié, puis le poste sonne.
    """
    from nkul.core.kernel import Kernel

    alice = Kernel(_config_appel(18960), tmp_path / "alice")
    eric = Kernel(_config_appel(18962), tmp_path / "eric")
    for noeud in (alice, eric):
        await noeud.boot("phrase-de-test")
        await noeud.start_background()
    for source, cible, nom in ((alice, eric, "eric"), (eric, alice, "alice")):
        source.registry.add(cible.identity.peer_id,
                            endpoint=f"127.0.0.1:{cible.transport.port}", source="manuel")
        source.registry.set_alias(cible.identity.peer_id, nom)
        source._persist_peer(source.registry.get(cible.identity.peer_id))
    await alice.connect("eric")
    await asyncio.sleep(1.0)

    await eric.shutdown()                                   # Eric redémarre
    eric = Kernel(_config_appel(18962), tmp_path / "eric")
    await eric.boot("phrase-de-test")
    await eric.start_background()
    assert alice.registry.resolve("eric").authenticated      # Alice n'en sait rien
    assert not eric.registry.get(alice.identity.peer_id).authenticated

    sonneries = []
    eric.bus.subscribe("call.incoming",
                       lambda peer, session, video: sonneries.append(session.call_id))
    await alice.place_call("eric", video=True)
    await asyncio.sleep(2.0)

    assert sonneries, "le poste de l'appelé doit sonner"
    assert "PEER_UNTRUSTED" not in eric.security.snapshot()["rejections"]
    await alice.shutdown()
    await eric.shutdown()


@pytest.mark.asyncio
async def test_inconnu_refuse_explicitement(tmp_path):
    """Un inconnu ne fait pas sonner — mais il reçoit un refus, au lieu du silence."""
    from nkul.core.kernel import Kernel

    alice = Kernel(_config_appel(18970), tmp_path / "alice")
    eric = Kernel(_config_appel(18972), tmp_path / "eric")
    for noeud in (alice, eric):
        await noeud.boot("phrase-de-test")
        await noeud.start_background()
    alice.registry.add(eric.identity.peer_id,
                       endpoint=f"127.0.0.1:{eric.transport.port}", source="manuel")
    alice.registry.set_alias(eric.identity.peer_id, "eric")
    await alice.connect("eric")
    await asyncio.sleep(1.0)
    fiche = eric.registry.get(alice.identity.peer_id)
    fiche.authenticated, fiche.alias, fiche.source = False, None, "entrant"

    refus, sonneries, avis = [], [], []
    alice.bus.subscribe("call.rejected", lambda **k: refus.append(k.get("motif")))
    eric.bus.subscribe("call.incoming", lambda **k: sonneries.append(1))
    eric.bus.subscribe("call.refused_untrusted", lambda peer, connu: avis.append(connu))
    await alice.place_call("eric")
    await asyncio.sleep(1.5)

    assert not sonneries, "un inconnu ne doit pas faire sonner"
    assert refus, "l'appelant doit recevoir un refus, pas un silence"
    assert avis == [False], "l'appelé doit être averti"
    await alice.shutdown()
    await eric.shutdown()
