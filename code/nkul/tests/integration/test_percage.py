"""
tests/integration/test_percage.py — Chemin du flux d'appel : perçage et relais.

Un appel cherche d'abord un chemin direct en sondant toutes les adresses
candidates du correspondant (locales, réflexive STUN, port ouvert sur la box),
des deux côtés à la fois — c'est ce qui ouvre le passage dans chaque box. Si
rien ne passe, le flux bascule sur le relais de la messagerie, et revient au
direct dès qu'un paquet direct arrive.

Les pare-feu sont simulés en interceptant l'émission UDP des sessions.

    pytest tests/integration/test_percage.py -v
"""

from __future__ import annotations

import asyncio
import socket
import struct
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
sys.path.insert(0, str(Path(__file__).resolve().parent))

from box_simulee import BoxSimulee  # noqa: E402

from nkul.core.crypto.identity import Identity
from nkul.core.kernel import ConfigManager, Kernel
from nkul.core.media import CallSession, derive_media_key
from nkul.core.media import call as module_appel
from nkul.core.media.call import (
    MAGIC_STUN, lire_candidats, lire_proposition, nouvelle_proposition,
)
from nkul.services.rendezvous import shared_secret

PASS = "phrase-secrete-de-test"


# ============================================================ outils de test

def _cle(call_id: str) -> bytes:
    a, b = Identity.generate(), Identity.generate()
    return derive_media_key(shared_secret(a, b.peer_id), call_id)


def _bloquer(session: CallSession, vers_port: int | None = None) -> dict:
    """
    Pare-feu : l'UDP émis par la session est jeté (vers tous les ports, ou
    seulement vers `vers_port`). Retourne un interrupteur pour le lever.
    """
    etat = {"actif": True, "jetes": 0}
    reel = session._transport.sendto

    def filtre(donnees, adresse):
        if etat["actif"] and (vers_port is None or adresse[1] == vers_port):
            etat["jetes"] += 1
            return None
        return reel(donnees, adresse)

    session._transport.sendto = filtre
    return etat


def _relier(a: CallSession, b: CallSession) -> dict:
    """Relais de messagerie simulé : ce qu'émet l'un est remis à l'autre."""
    compte = {"a": 0, "b": 0}

    def de_a(d):
        compte["a"] += 1
        b.on_datagram(d, None)

    def de_b(d):
        compte["b"] += 1
        a.on_datagram(d, None)

    a.relais, b.relais = de_a, de_b
    return compte


async def _paire_sessions(call_id: str, recues: list):
    cle = _cle(call_id)
    a = CallSession(call_id, "b", cle, sortant=True)
    b = CallSession(call_id, "a", cle, sortant=False,
                    on_frame=lambda s, t: recues.append(t))
    port_a = await a.bind("127.0.0.1")
    port_b = await b.bind("127.0.0.1")
    return a, b, port_a, port_b


async def _emettre(session, n=40, pas=0.005):
    for index in range(n):
        session.send_frame(bytes([index % 256]) * 80)
        await asyncio.sleep(pas)


@pytest.fixture
def bascule_rapide(monkeypatch):
    """Délais raccourcis : la logique est la même, le test dure moins."""
    monkeypatch.setattr(module_appel, "DELAI_BASCULE_RELAIS_S", 0.6)
    monkeypatch.setattr(module_appel, "DUREE_SONDAGE_S", 2.0)
    monkeypatch.setattr(module_appel, "DELAI_SUIVRE_RELAIS_S", 0.5)


# ========================================================= candidats reçus

def test_candidats_controles_un_a_un():
    lus = lire_candidats(["41.202.100.7:40000", "[2001:db8::1]:5000",
                          "pas-une-ip:80", "10.0.0.1:0", "10.0.0.1:70000",
                          "exemple.com:443", 12, None, "192.168.1.4:x"])
    assert lus == [("41.202.100.7", 40000), ("2001:db8::1", 5000)]


def test_candidats_limites_a_huit():
    assert len(lire_candidats([f"10.0.0.{i}:4000" for i in range(1, 40)])) == 8
    assert lire_candidats("10.0.0.1:4000") == []          # pas une liste


def test_candidats_transportes_par_la_proposition():
    brut = nouvelle_proposition("0123456789abcdef", False, 40000, ["127.0.0.1"],
                                candidats=["41.202.100.7:40000", "192.168.1.4:40000"])
    lue = lire_proposition(brut)
    assert lue["candidats"] == [("41.202.100.7", 40000), ("192.168.1.4", 40000)]


# ============================================================ chemin direct

@pytest.mark.asyncio
async def test_sonde_trouve_le_chemin_direct():
    """
    L'adresse annoncée ne mène nulle part, mais une candidate est la bonne :
    les sondes la trouvent, et le flux s'y fixe.
    """
    recues: list = []
    a, b, port_a, port_b = await _paire_sessions("perc-0000000001", recues)
    a.set_remote("127.0.0.1", 9)                     # adresse morte
    a.candidats = [("127.0.0.1", 9), ("127.0.0.1", port_b)]
    b.set_remote("127.0.0.1", 9)
    b.candidats = [("127.0.0.1", port_a)]
    await a.start()
    await b.start()
    await asyncio.sleep(0.5)

    assert a.chemin == "direct" and b.chemin == "direct"
    assert a._distant == ("127.0.0.1", port_b), "la route qui marche est retenue"
    await _emettre(a)
    await asyncio.sleep(0.3)
    assert len(recues) >= 30
    await a.stop()
    await b.stop()


@pytest.mark.asyncio
async def test_pas_de_relais_quand_le_direct_passe(bascule_rapide):
    recues: list = []
    a, b, port_a, port_b = await _paire_sessions("perc-0000000002", recues)
    compte = _relier(a, b)
    a.set_remote("127.0.0.1", port_b)
    b.set_remote("127.0.0.1", port_a)
    await a.start()
    await b.start()
    await asyncio.sleep(1.2)                         # au-delà du délai de bascule
    await _emettre(a)
    await asyncio.sleep(0.3)

    assert a.chemin == b.chemin == "direct"
    assert compte == {"a": 0, "b": 0}, "rien ne doit transiter par le relais"
    assert len(recues) >= 30
    await a.stop()
    await b.stop()


# ============================================================= repli relais

@pytest.mark.asyncio
async def test_bascule_sur_le_relais_quand_l_udp_est_bloque(bascule_rapide):
    """Deux box qui ne se laissent pas percer : l'appel passe quand même."""
    recues: list = []
    a, b, port_a, port_b = await _paire_sessions("perc-0000000003", recues)
    compte = _relier(a, b)
    a.set_remote("127.0.0.1", port_b)
    b.set_remote("127.0.0.1", port_a)
    mur_a, mur_b = _bloquer(a), _bloquer(b)
    await a.start()
    await b.start()
    await asyncio.sleep(1.0)

    assert a.chemin == b.chemin == "relais"
    await _emettre(a)
    await asyncio.sleep(0.3)
    assert len(recues) >= 30, "le flux doit passer par le relais"
    assert compte["a"] >= 40
    assert mur_a["jetes"] > 0 and mur_b["jetes"] > 0, "le direct a bien été tenté"
    await a.stop()
    await b.stop()


@pytest.mark.asyncio
async def test_retour_au_direct_des_qu_il_s_ouvre(bascule_rapide):
    recues: list = []
    a, b, port_a, port_b = await _paire_sessions("perc-0000000004", recues)
    compte = _relier(a, b)
    a.set_remote("127.0.0.1", port_b)
    b.set_remote("127.0.0.1", port_a)
    mur_a, mur_b = _bloquer(a), _bloquer(b)
    await a.start()
    await b.start()
    await asyncio.sleep(1.0)
    assert a.chemin == "relais"

    mur_a["actif"] = mur_b["actif"] = False          # la box finit par s'ouvrir
    await asyncio.sleep(0.5)                         # les sondes passent
    assert a.chemin == b.chemin == "direct"

    avant = compte["a"]
    await _emettre(a)
    await asyncio.sleep(0.3)
    assert compte["a"] == avant, "revenu au direct, plus rien par le relais"
    assert len(recues) >= 30
    await a.stop()
    await b.stop()


@pytest.mark.asyncio
async def test_chemin_coupe_dans_un_seul_sens(bascule_rapide):
    """
    A → B passe, B → A est bloqué. B reçoit en direct et croit le chemin
    ouvert ; c'est en voyant A relayer sans rien recevoir de direct qu'il
    comprend, et le suit sur le relais.
    """
    recues_a: list = []
    cle = _cle("perc-0000000005")
    a = CallSession("perc-0000000005", "b", cle, sortant=True,
                    on_frame=lambda s, t: recues_a.append(t))
    b = CallSession("perc-0000000005", "a", cle, sortant=False)
    port_a = await a.bind("127.0.0.1")
    port_b = await b.bind("127.0.0.1")
    _relier(a, b)
    a.set_remote("127.0.0.1", port_b)
    b.set_remote("127.0.0.1", port_a)
    _bloquer(b)                                      # B ne peut rien envoyer
    await a.start()
    await b.start()
    await asyncio.sleep(3.2)                         # fin du sondage + délai de suivi

    assert a.chemin == "relais"
    assert b.chemin == "relais", "B doit suivre A sur le relais"
    await _emettre(b)
    await asyncio.sleep(0.3)
    assert len(recues_a) >= 30, "A doit enfin entendre B"
    await a.stop()
    await b.stop()


@pytest.mark.asyncio
async def test_sans_relais_on_reste_sur_le_direct(bascule_rapide):
    """Relais désactivé : pas de bascule, le flux n'est jamais détourné."""
    a, b, port_a, port_b = await _paire_sessions("perc-0000000006", [])
    a.set_remote("127.0.0.1", port_b)
    _bloquer(a)
    await a.start()
    await asyncio.sleep(1.0)
    assert a.chemin == "recherche"
    assert not a.via_relais
    await a.stop()
    await b.stop()


# ==================================================================== STUN

class _StunFactice(asyncio.DatagramProtocol):
    """Serveur STUN minimal : répond l'adresse observée, en XOR-MAPPED-ADDRESS."""

    def __init__(self, adresse_vue=None):
        self.adresse_vue = adresse_vue

    def connection_made(self, transport):
        self.transport = transport

    def datagram_received(self, data, addr):
        ip, port = self.adresse_vue or addr
        valeur = struct.pack(">BBH", 0, 1, port ^ (MAGIC_STUN >> 16)) + bytes(
            x ^ y for x, y in zip(socket.inet_aton(ip), struct.pack(">I", MAGIC_STUN)))
        attribut = struct.pack(">HH", 0x0020, len(valeur)) + valeur
        entete = struct.pack(">HHI", 0x0101, len(attribut), MAGIC_STUN) + data[8:20]
        self.transport.sendto(entete + attribut, addr)


@pytest.mark.asyncio
async def test_adresse_reflexive_vue_depuis_la_prise_de_l_appel():
    """STUN est interrogé depuis le port média lui-même : c'est ce port que la box a traduit."""
    boucle = asyncio.get_running_loop()
    transport, _ = await boucle.create_datagram_endpoint(
        _StunFactice, local_addr=("127.0.0.1", 0))
    port_stun = transport.get_extra_info("sockname")[1]

    session = CallSession("perc-0000000007", "b", _cle("perc-0000000007"), sortant=True)
    port = await session.bind("127.0.0.1")
    assert await session.adresse_reflexive([("127.0.0.1", port_stun)]) == ("127.0.0.1", port)
    assert not session._stun, "la demande en cours est oubliée"
    transport.close()
    await session.stop()


@pytest.mark.asyncio
async def test_reponse_stun_usurpee_ignoree():
    """Une réponse venue d'ailleurs que du serveur interrogé ne fixe pas l'adresse."""
    boucle = asyncio.get_running_loop()
    muet, _ = await boucle.create_datagram_endpoint(
        asyncio.DatagramProtocol, local_addr=("127.0.0.1", 0))  # serveur qui ne répond pas
    port_muet = muet.get_extra_info("sockname")[1]
    faux, faux_proto = await boucle.create_datagram_endpoint(
        lambda: _StunFactice(("6.6.6.6", 666)), local_addr=("127.0.0.1", 0))

    session = CallSession("perc-0000000008", "b", _cle("perc-0000000008"), sortant=True)
    port = await session.bind("127.0.0.1")
    demande = asyncio.ensure_future(
        session.adresse_reflexive([("127.0.0.1", port_muet)], delai_s=0.6))
    await asyncio.sleep(0.1)
    # L'usurpateur connaît même l'identifiant de transaction : la source trahit.
    transaction = next(iter(session._stun.values())).transaction
    faux_proto.datagram_received(b"\x00" * 8 + transaction, ("127.0.0.1", port))
    assert await demande is None
    muet.close()
    faux.close()
    await session.stop()


@pytest.mark.asyncio
async def test_serveur_stun_injoignable_sans_blocage():
    session = CallSession("perc-0000000009", "b", _cle("perc-0000000009"), sortant=True)
    await session.bind("127.0.0.1")
    debut = asyncio.get_running_loop().time()
    assert await session.adresse_reflexive(
        [("127.0.0.1", 9), ("nom.invalide.", 3478)], delai_s=0.3) is None
    assert asyncio.get_running_loop().time() - debut < 3
    await session.stop()


# ===================================================== entre deux nœuds réels

def _config(port, host="127.0.0.1", tor=False, relais=True):
    return ConfigManager({
        "network": {"dht_port": port, "transport_port": port + 1000,
                    "transport_host": host, "enable_dht": False,
                    "enable_lan_discovery": False, "enable_ipfs_discovery": False,
                    "keepalive_interval": 3600, "stun_servers": []},
        "ipfs": {"enabled": False}, "security": {"pow_difficulty": 1},
        "tor": {"enabled": tor}, "calls": {"relais": relais}})


async def _paire(tmp_path, port):
    alice = Kernel(_config(port), tmp_path / "alice")
    bob = Kernel(_config(port + 2), tmp_path / "bob")
    for noeud in (alice, bob):
        await noeud.boot(PASS)
        await noeud.start_background()
    for source, cible, nom in ((alice, bob, "bob"), (bob, alice, "alice")):
        source.registry.add(cible.identity.peer_id,
                            endpoint=f"127.0.0.1:{cible.transport.port}", source="manuel")
        source.registry.set_alias(cible.identity.peer_id, nom)
    await alice.connect("bob")
    for _ in range(50):
        await asyncio.sleep(0.1)
        if (alice.registry.resolve("bob").authenticated
                and bob.registry.resolve("alice").authenticated):
            break
    return alice, bob


async def _appeler(alice, bob):
    entrants: list = []
    bob.bus.subscribe("call.incoming", lambda peer, session, video: entrants.append(session))
    resultat = await alice.place_call("bob")
    for _ in range(30):
        await asyncio.sleep(0.1)
        if entrants:
            break
    assert entrants, "le poste de Bob doit sonner"
    await bob.answer_call(entrants[0].call_id, True)
    for _ in range(30):
        await asyncio.sleep(0.1)
        if alice.calls[resultat["call_id"]].actif:
            break
    return alice.calls[resultat["call_id"]], entrants[0]


@pytest.mark.asyncio
async def test_appel_entre_noeuds_par_le_relais(tmp_path, monkeypatch, bascule_rapide):
    """
    Aucun datagramme UDP ne passe entre les deux nœuds : l'appel s'établit et
    le son circule par la messagerie — chiffré de bout en bout par la clé de
    l'appel, comme en direct.
    """
    liaison = CallSession.bind

    async def bind_derriere_un_mur(self, host="0.0.0.0", port=0):
        obtenu = await liaison(self, host, port)
        _bloquer(self)
        return obtenu

    monkeypatch.setattr(CallSession, "bind", bind_derriere_un_mur)
    alice, bob = await _paire(tmp_path, 19300)
    session_alice, session_bob = await _appeler(alice, bob)
    assert session_alice.candidats, "des candidats doivent être échangés"
    await asyncio.sleep(1.2)

    assert session_alice.chemin == session_bob.chemin == "relais"
    await _emettre(session_alice, n=60, pas=0.02)
    await asyncio.sleep(0.8)
    assert session_bob.stats.paquets_recus >= 50, \
        f"seulement {session_bob.stats.paquets_recus} paquets relayés"
    assert session_bob.actif, "l'appel relayé ne doit pas être coupé pour silence"
    rejets = bob.security.snapshot()["rejections"]
    assert not any(k in rejets for k in ("RATE_LIMIT", "INVALID_POW", "ERREUR_INTERNE")), rejets

    await alice.end_call(session_alice.call_id)
    await asyncio.sleep(0.5)
    await alice.shutdown()
    await bob.shutdown()


@pytest.mark.asyncio
async def test_flux_relaye_d_un_tiers_ignore(tmp_path):
    """Un tiers qui connaît l'identifiant d'appel ne peut rien y injecter."""
    alice, bob = await _paire(tmp_path, 19320)
    session_alice, session_bob = await _appeler(alice, bob)
    relayes: list = []
    reel = session_bob.on_datagram
    session_bob.on_datagram = lambda d, a: (relayes.append(d) if a is None else None, reel(d, a))

    import cbor2
    from nkul.core.protocol.message import Message, MessageType

    intrus = Kernel(_config(19324), tmp_path / "intrus")
    await intrus.boot(PASS)
    await intrus.start_background()
    for _ in range(20):
        msg = Message.create(intrus.identity.peer_id, bob.identity.peer_id,
                             cbor2.dumps({"c": session_bob.call_id, "d": b"\x00" * 64}),
                             MessageType.MEDIA)
        intrus.security.prepare_outbound(msg, intrus.identity.signing_key, allegee=True)
        try:
            await intrus.transport.send(f"127.0.0.1:{bob.transport.port}", msg.to_bytes())
        except Exception:
            pass
    await asyncio.sleep(0.8)
    assert relayes == [], "rien de l'intrus ne doit parvenir à la session d'appel"
    assert session_bob.actif

    await intrus.shutdown()
    await alice.shutdown()
    await bob.shutdown()


@pytest.mark.asyncio
async def test_sous_tor_aucune_adresse_reelle_annoncee(tmp_path):
    noeud = Kernel(_config(19340, tor=True), tmp_path / "n")
    await noeud.boot(PASS)
    session = CallSession("perc-000000000a", "x", _cle("perc-000000000a"), sortant=True)
    await session.bind("127.0.0.1")
    assert await noeud._candidats_media(session) == []
    await session.stop()
    await noeud.shutdown()


@pytest.mark.asyncio
async def test_port_media_ouvert_puis_referme_sur_la_box(tmp_path):
    """La box ouvre le port UDP de l'appel, et le referme au raccrochage."""
    box = await BoxSimulee().demarrer()
    noeud = Kernel(_config(19360, host="0.0.0.0"), tmp_path / "n")
    noeud._fabrique_mapper = box.mapper
    await noeud.boot(PASS)
    await noeud.start_background()
    for _ in range(50):
        await asyncio.sleep(0.1)
        if noeud.etat_box.get("etat") == "ouvert":
            break
    assert noeud.etat_box["etat"] == "ouvert"

    session = CallSession("perc-000000000b", "x", _cle("perc-000000000b"), sortant=True)
    port = await session.bind("0.0.0.0")
    candidats = await noeud._candidats_media(session)
    assert candidats[0] == f"41.202.100.7:{port}", "l'adresse de la box vient en tête"
    assert ("UDP", port) in box.table

    noeud.calls[session.call_id] = session
    resultat = noeud._arreter_media(session)
    if asyncio.iscoroutine(resultat):
        await resultat
    await asyncio.sleep(0.3)
    assert ("UDP", port) not in box.table, "le port d'appel doit être refermé"

    await session.stop()
    await noeud.shutdown()
    await box.arreter()


# ================================================= rejeu (pentest O-01, O-02)

@pytest.mark.asyncio
async def test_rejeu_depuis_une_autre_adresse_ne_detourne_pas_le_flux():
    a, b, port_a, port_b = await _paire_sessions("perc-000000000c", [])
    vus: list = []
    reel = a._transport.sendto
    a._transport.sendto = lambda d, adr: (vus.append(d), reel(d, adr))[1]
    a.set_remote("127.0.0.1", port_b)
    b.set_remote("127.0.0.1", port_a)
    await a.start()
    await b.start()
    await asyncio.sleep(0.5)
    boucle = asyncio.get_running_loop()
    pirate, _ = await boucle.create_datagram_endpoint(
        asyncio.DatagramProtocol, local_addr=("127.0.0.1", 0))
    for d in vus[:5]:
        pirate.sendto(d, ("127.0.0.1", port_b))
    await asyncio.sleep(0.2)
    assert b._distant == ("127.0.0.1", port_a)
    pirate.close()
    await a.stop()
    await b.stop()


@pytest.mark.asyncio
async def test_changement_d_adresse_legitime_suivi_apres_silence():
    """La box du correspondant change son port : la route suit, une fois l'ancienne tue."""
    a, b, port_a, port_b = await _paire_sessions("perc-000000000d", [])
    a.set_remote("127.0.0.1", port_b)
    b.set_remote("127.0.0.1", port_a)
    await a.start()
    await b.start()
    await asyncio.sleep(0.4)
    assert b.chemin == "direct"

    # A « change de port » : nouvelle prise, même clé, mêmes séquences qui continuent.
    ancien = a._transport
    await a.bind("127.0.0.1")
    ancien.close()
    await asyncio.sleep(module_appel.DELAI_ROUTE_MUETTE_S + 0.3)
    for i in range(5):
        a.send_frame(bytes([i]) * 80)
    await asyncio.sleep(0.2)
    assert b._distant == ("127.0.0.1", a.port_local)
    await a.stop()
    await b.stop()


# ============================== chemin prouvé dans les deux sens (lot 1, 17.2)

@pytest.mark.asyncio
async def test_epingle_a_sens_unique_ne_rend_pas_l_appel_muet():
    """
    Non-régression 17.1 : « les appels ne fonctionnent plus, ni en audio ni en vidéo ».

    Une box renvoie vers la machine les paquets adressés à sa propre adresse
    publique, mais sous une autre adresse source, et perd les réponses. La 17.1
    suivait le premier paquet reçu : les deux côtés se calaient sur ce chemin
    sans retour, affichaient « direct » et ne s'entendaient plus. Un chemin
    n'est plus retenu qu'une fois prouvé dans les deux sens.
    """
    import socket as _socket

    recues_a, recues_b = [], []
    cle = _cle("perc-epingle-01")
    a = CallSession("perc-epingle-01", "b", cle, sortant=True,
                    on_frame=lambda s, t: recues_a.append(t))
    b = CallSession("perc-epingle-01", "a", cle, sortant=False,
                    on_frame=lambda s, t: recues_b.append(t))
    port_a, port_b = await a.bind("0.0.0.0"), await b.bind("0.0.0.0")
    renvoi = _socket.socket(_socket.AF_INET, _socket.SOCK_DGRAM)
    renvoi.bind(("127.0.0.5", 0))
    renvoi.setblocking(False)

    def epingle(session):
        reel = session._transport.sendto

        def envoyer(d, adr):
            if adr[0] == "41.202.100.7":
                renvoi.sendto(d, ("127.0.0.1", adr[1]))
            else:
                reel(d, adr)
        session._transport.sendto = envoyer

    for s in (a, b):
        epingle(s)
    a.candidats = [("41.202.100.7", port_b), ("127.0.0.1", port_b)]
    b.candidats = [("41.202.100.7", port_a), ("127.0.0.1", port_a)]
    a.set_remote("127.0.0.1", port_b)
    b.set_remote("127.0.0.1", port_a)
    await a.start()
    await b.start()
    for _ in range(100):
        a.send_frame(b"\x01" * 80)
        b.send_frame(b"\x02" * 80)
        await asyncio.sleep(0.02)
    await asyncio.sleep(0.3)

    assert a._distant == ("127.0.0.1", port_b) and b._distant == ("127.0.0.1", port_a), \
        "le chemin sans retour ne doit pas être retenu"
    assert len(recues_a) > 80 and len(recues_b) > 80, \
        f"chacun doit entendre l'autre ({len(recues_a)}, {len(recues_b)})"
    renvoi.close()
    await a.stop()
    await b.stop()


@pytest.mark.asyncio
async def test_meilleur_chemin_prefere():
    """Sur la même machine, la boucle locale l'emporte sur toute autre adresse prouvée."""
    a, b, port_a, port_b = await _paire_sessions("perc-priorite01", [])
    a.candidats = [(ip, port_b) for ip in ("127.0.0.1",)]
    a.set_remote("127.0.0.1", port_b)
    b.set_remote("127.0.0.1", port_a)
    await a.start()
    await b.start()
    await asyncio.sleep(0.4)
    assert a.chemin == "direct" and a._distant == ("127.0.0.1", port_b)
    assert ("127.0.0.1", port_b) in a.valides
    assert module_appel.priorite(("127.0.0.1", 1)) > module_appel.priorite(("192.168.1.4", 1)) \
        > module_appel.priorite(("100.72.1.1", 1)) > module_appel.priorite(("41.202.100.7", 1))
    await a.stop()
    await b.stop()


@pytest.mark.asyncio
async def test_chemin_perdu_relais_puis_retour(monkeypatch):
    """
    Le chemin direct se coupe en plein appel (box redémarrée) : le son passe
    aussitôt par le relais, puis revient au direct quand il se rouvre.
    """
    monkeypatch.setattr(module_appel, "DELAI_ROUTE_PERDUE_S", 1.0)
    monkeypatch.setattr(module_appel, "INTERVALLE_SONDE_LENT_S", 0.3)
    recues: list = []
    a, b, port_a, port_b = await _paire_sessions("perc-coupure-01", recues)
    _relier(a, b)
    a.set_remote("127.0.0.1", port_b)
    b.set_remote("127.0.0.1", port_a)
    await a.start()
    await b.start()
    await asyncio.sleep(0.5)
    assert a.chemin == "direct"

    mur_a, mur_b = _bloquer(a), _bloquer(b)           # la box redémarre
    await asyncio.sleep(1.8)
    assert a.chemin == "relais" and b.chemin == "relais"
    avant = len(recues)
    await _emettre(a)
    await asyncio.sleep(0.3)
    assert len(recues) - avant >= 30, "pendant la coupure, le relais porte la voix"

    mur_a["actif"] = mur_b["actif"] = False           # la box revient
    await asyncio.sleep(1.2)
    assert a.chemin == "direct" and b.chemin == "direct"
    await a.stop()
    await b.stop()


@pytest.mark.asyncio
async def test_boucle_locale_seulement_pour_la_meme_machine(tmp_path):
    noeud = Kernel(_config(19380), tmp_path / "n")
    await noeud.boot(PASS)
    distants = [("127.0.0.1", 4000), ("82.10.4.2", 4000), ("10.9.9.9", 4000)]
    assert ("127.0.0.1", 4000) not in noeud._candidats_utiles(distants, "82.10.4.2"), \
        "la boucle locale d'un correspondant distant mènerait chez nous"
    assert ("127.0.0.1", 4000) in noeud._candidats_utiles(distants, "127.0.0.1")
    await noeud.shutdown()


def test_barriere_l_appel_passe_par_l_interface():
    """
    BARRIÈRE : deux fenêtres, réglages par défaut, box ordinaire avec épingle à
    sens unique ; un appel audio et un appel vidéo, chacun dans un sens, sons
    et images mesurés de chaque côté. Exécutée après chaque lot.
    """
    import os
    import subprocess

    script = Path(__file__).parent / "barriere_appel.py"
    env = {**os.environ, "QT_QPA_PLATFORM": "offscreen"}
    sortie = subprocess.run([sys.executable, str(script)], capture_output=True,
                            text=True, timeout=240, env=env).stdout
    lignes = [l for l in sortie.splitlines() if l.startswith("BARRIÈRE")]
    assert len(lignes) == 2, sortie[-2000:]
    for ligne in lignes:
        assert ": OK" in ligne, ligne
    assert "ERREURS INTERNES : 0" in sortie, sortie[-1500:]
