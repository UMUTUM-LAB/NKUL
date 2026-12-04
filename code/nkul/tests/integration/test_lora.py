"""
tests/integration/test_lora.py — Radio LoRa Meshtastic (17.15).

Une vraie radio exige du matériel : la radio simulée suit le même contrat
(paquets de 233 octets au plus, diffusion ou envoi à une radio, portée), et
l'adaptateur Meshtastic est vérifié contre une fausse bibliothèque qui imite
celle de Meshtastic (mêmes noms, mêmes arguments).

    pytest tests/integration/test_lora.py -v
"""

from __future__ import annotations

import asyncio
import sys
import types
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from nkul.core.kernel import ConfigManager, Kernel  # noqa: E402
from nkul.core.network import lora  # noqa: E402
from nkul.core.network.lora import (  # noqa: E402
    EN_TETE, FRAGMENTS_MAX, MTU_RADIO, TAILLE_MAX_LORA, LienLoRa, RadioSimulee, Reassembleur,
    ecrire_lora, fragmenter, lire_fragment, lire_lora)

PASS = "phrase-secrete-de-test"


def _config(port, nom, **lora_extra):
    return ConfigManager({
        "network": {"dht_port": port, "transport_port": port + 1000,
                    "transport_host": "127.0.0.1", "enable_dht": False,
                    "enable_lan_discovery": False, "enable_ipfs_discovery": False,
                    "keepalive_interval": 3600, "stun_servers": []},
        "ipfs": {"enabled": False}, "security": {"pow_difficulty": 1},
        "relais": {"adresse_cachee": False, "proches": False},
        "lora": {"simule": nom, "intervalle_s": 0.0, **lora_extra}})


async def _attendre(condition, delai=8.0):
    for _ in range(int(delai / 0.05)):
        if condition():
            return True
        await asyncio.sleep(0.05)
    return condition()


# ================================================================ unitaires

def test_adresses_radio():
    assert lire_lora("lora://!A1B2C3D4") == "!a1b2c3d4"
    assert lire_lora("lora://a1b2c3d4") == "!a1b2c3d4"
    assert lire_lora("lora://!a1b2") is None
    assert lire_lora("lora://!a1b2c3d4/../x") is None
    assert lire_lora("bt://AABBCCDDEEFF") is None
    assert ecrire_lora(0xA1B2C3D4) == "lora://!a1b2c3d4"
    with pytest.raises(ValueError):
        ecrire_lora("!zz")


def test_fragmentation_aller_retour():
    import os
    trame = os.urandom(1000)
    fragments = fragmenter(trame)
    assert all(len(f) <= MTU_RADIO for f in fragments)
    assert len(fragments) == -(-1000 // (MTU_RADIO - EN_TETE))
    r = Reassembleur()
    resultat = None
    for f in reversed(fragments):                      # l'ordre d'arrivée importe peu
        resultat = r.ajouter("lora://!00000001", f) or resultat
    assert resultat == (trame, False)
    assert len(r) == 0
    # Un fragment répété par la radio ne refait pas une trame.
    assert r.ajouter("lora://!00000001", fragments[0]) is None


def test_trame_trop_longue_refusee_au_decoupage():
    with pytest.raises(ValueError):
        fragmenter(b"x" * (TAILLE_MAX_LORA + 1))
    assert len(fragmenter(b"x" * TAILLE_MAX_LORA)) == FRAGMENTS_MAX


def test_fragments_malformes_rejetes():
    bon = fragmenter(b"y" * 500, ident=7)
    assert lire_fragment(bon[0]) is not None
    assert lire_fragment(b"") is None
    assert lire_fragment(b"X" + bon[0][1:]) is None                 # mauvais repère
    mauvais_rang = bytearray(bon[0])
    mauvais_rang[6] = 5                                              # rang 5 sur 3
    assert lire_fragment(bytes(mauvais_rang)) is None
    trop = bytearray(bon[0])
    trop[7] = FRAGMENTS_MAX + 1
    assert lire_fragment(bytes(trop)) is None
    assert lire_fragment(bon[0] + b"z" * MTU_RADIO) is None          # plus long que la radio
    # Total incohérent pour une même trame : ignoré.
    r = Reassembleur()
    r.ajouter("lora://!00000002", bon[0])
    autre = bytearray(bon[1])
    autre[7] = 4
    assert r.ajouter("lora://!00000002", bytes(autre)) is None
    assert r.stats["rejetes"] == 1


def test_reassemblage_borne():
    """Une radio hostile qui n'envoie que des débuts de trames ne remplit pas la mémoire."""
    r = Reassembleur()
    for i in range(500):
        r.ajouter("lora://!0000dead", fragmenter(b"z" * 600, ident=i)[0])
    assert len(r) <= lora.ASSEMBLAGES_PAR_RADIO
    for i in range(200):
        r.ajouter(f"lora://!{i:08x}", fragmenter(b"z" * 600, ident=i)[0])
    assert len(r) <= lora.ASSEMBLAGES_MAX


@pytest.mark.asyncio
async def test_lien_refuse_trop_long_et_file_pleine():
    RadioSimulee.reinitialiser()
    lien = LienLoRa(RadioSimulee("seul"), intervalle_s=60, annoncer=False)
    await lien.start()
    try:
        assert not await lien.send("lora://!00000001", b"x" * (TAILLE_MAX_LORA + 1))
        assert lien.stats["refusees_trop_longues"] == 1
        assert not await lien.send("bt://AABBCCDDEEFF", b"x")
        acceptees = 0
        for _ in range(40):
            acceptees += await lien.send("lora://!00000001", b"x" * 2000)
        assert acceptees < 40 and lien.stats["refusees_file_pleine"] > 0
        assert lien._en_file <= lora.FILE_MAX_FRAGMENTS
    finally:
        await lien.stop()
        RadioSimulee.reinitialiser()


# ============================================================ de bout en bout

@pytest.mark.asyncio
async def test_decouverte_puis_message_par_radio(tmp_path):
    """Deux NKUL à portée radio se découvrent par le salut diffusé, puis échangent."""
    RadioSimulee.reinitialiser()
    a = Kernel(_config(19850, "ra"), tmp_path / "a")
    b = Kernel(_config(19852, "rb"), tmp_path / "b")
    for k in (a, b):
        await k.boot(PASS)
    RadioSimulee.a_portee("ra", "rb")
    for k in (a, b):
        await k.start_background()
    lien_a, lien_b = a.lien_lora(), b.lien_lora()
    assert lien_a is not None and lien_b is not None
    await lien_a.annoncer_maintenant()
    assert await _attendre(lambda: b.identity.peer_id in a.registry
                           and a.identity.peer_id in b.registry)
    pair_b = a.registry.get(b.identity.peer_id)
    assert pair_b.endpoint == lien_b.adresse
    # Les paquets sur l'air ne dépassent jamais la taille d'un paquet radio.
    assert all(t <= MTU_RADIO for _d, t in lien_a.radio.emis + lien_b.radio.emis)

    a.registry.set_alias(b.identity.peer_id, "b")
    await a.connect("b")
    assert await _attendre(lambda: a.registry.resolve("b").authenticated)
    recus = []
    b.bus.subscribe("message.received", lambda peer, message, **_: recus.append(message))
    resultat = await a.send_text("b", "Rendez-vous au puits à 6 h, la piste est coupée.")
    assert await _attendre(lambda: recus)
    assert any("puits" in m.content for m in b.messages.conversation(a.identity.peer_id, 10))
    assert await _attendre(lambda: a.messages.find(resultat["message_id"]).delivered)
    # Rien n'a été diffusé à part les saluts : le message est parti vers UNE radio.
    diffusions = [d for d, _t in lien_a.radio.emis if d is None]
    assert len(diffusions) <= 2
    for k in (a, b):
        await k.shutdown()
    RadioSimulee.reinitialiser()


@pytest.mark.asyncio
async def test_maillage_par_radio(tmp_path):
    """A — B — C par radio : B fait suivre sans pouvoir lire."""
    RadioSimulee.reinitialiser()
    noyaux = [Kernel(_config(19860 + 2 * i, f"m{i}"), tmp_path / f"m{i}") for i in range(3)]
    a, b, c = noyaux
    for k in noyaux:
        await k.boot(PASS)
    RadioSimulee.a_portee("m0", "m1")
    RadioSimulee.a_portee("m1", "m2")
    # A connaît C par sa seule carte (clé, sans adresse joignable).
    p = a.registry.add(c.identity.peer_id, endpoint=f"maille://{c.identity.peer_id}", source="carte")
    a.registry.set_alias(c.identity.peer_id, "c")
    a._persist_peer(p)
    for k in noyaux:
        await k.start_background()
    for k in noyaux:
        await k.lien_lora().annoncer_maintenant()
    assert await _attendre(lambda: len(b.maillage.voisins) >= 2 and a.maillage.voisins
                           and c.maillage.voisins)
    await a.connect("c")
    assert await _attendre(lambda: a.registry.resolve("c").authenticated, 15)
    recus = []
    c.bus.subscribe("message.received", lambda peer, message, **_: recus.append(message))
    await a.send_text("c", "Le réseau mobile est tombé ; la radio passe.")
    assert await _attendre(lambda: recus, 15)
    assert b.maillage.stats["relayees"] >= 1
    assert not any("radio passe" in m.content
                   for m in b.messages.conversation(a.identity.peer_id, 50))
    for k in noyaux:
        await k.shutdown()
    RadioSimulee.reinitialiser()


@pytest.mark.asyncio
async def test_salut_falsifie_par_radio_ignore(tmp_path):
    """Une radio qui diffuse un salut au nom d'un autre n'entre dans aucun annuaire."""
    import cbor2
    import time
    from nkul.core.crypto.identity import Identity
    from nkul.core.network.proximite import MAGIC_SALUT
    RadioSimulee.reinitialiser()
    a = Kernel(_config(19870, "fa"), tmp_path / "a")
    await a.boot(PASS)
    await a.start_background()
    victime = Identity.generate()
    corps = cbor2.dumps({"peer_id": victime.peer_id, "ts": int(time.time()), "canal": 0},
                        canonical=True)
    faux = MAGIC_SALUT + cbor2.dumps({"body": corps, "sig": b"\x00" * 64}, canonical=True)
    pirate = RadioSimulee("pirate")
    pirate.ouvrir(lambda *_: None)
    RadioSimulee.a_portee("fa", "pirate")
    for f in fragmenter(faux, diffusee=True):
        pirate.envoyer(None, f)
    await asyncio.sleep(0.5)
    assert victime.peer_id not in a.registry
    await a.shutdown()
    RadioSimulee.reinitialiser()


@pytest.mark.asyncio
async def test_sonde_par_radio_espacee(tmp_path):
    """Les sondes de présence ne passent par la radio qu'une fois par quart d'heure."""
    RadioSimulee.reinitialiser()
    a = Kernel(_config(19880, "sa"), tmp_path / "a")
    await a.boot(PASS)
    p = a.registry.add("ab" * 32, endpoint="lora://!0badcafe", source="lora")
    assert not a._sonde_radio_permise(p)                 # simple découverte : jamais sondée
    p.authenticated = True
    assert a._sonde_radio_permise(p)
    assert not a._sonde_radio_permise(p)
    p.endpoint = "127.0.0.1:9"
    assert a._sonde_radio_permise(p) and a._sonde_radio_permise(p)
    await a.shutdown()


# ======================================================== adaptateur Meshtastic

class _FausseInterface:
    instances: list = []

    def __init__(self, devPath=None, timeout=300, **_):
        self.devPath = devPath
        self.myInfo = types.SimpleNamespace(my_node_num=0x1234ABCD)
        self.envois = []
        self.fermee = False
        _FausseInterface.instances.append(self)

    def sendData(self, data, destinationId="^all", portNum=256, wantAck=False, **_):
        self.envois.append((bytes(data), destinationId, portNum, wantAck))

    def close(self):
        self.fermee = True


def _fausse_bibliotheque(monkeypatch, ports=("COM7",)):
    abonnes = {}
    pub = types.SimpleNamespace(
        subscribe=lambda f, sujet: abonnes.setdefault(sujet, []).append(f),
        unsubscribe=lambda f, sujet: abonnes.get(sujet, []).remove(f))
    mesh = types.ModuleType("meshtastic")
    mesh.util = types.SimpleNamespace(findPorts=lambda _e=False: list(ports))
    mesh.serial_interface = types.SimpleNamespace(SerialInterface=_FausseInterface)
    pubsub = types.ModuleType("pubsub")
    pubsub.pub = pub
    monkeypatch.setitem(sys.modules, "meshtastic", mesh)
    monkeypatch.setitem(sys.modules, "meshtastic.util", mesh.util)
    monkeypatch.setitem(sys.modules, "meshtastic.serial_interface", mesh.serial_interface)
    monkeypatch.setitem(sys.modules, "pubsub", pubsub)
    monkeypatch.setitem(sys.modules, "pubsub.pub", pub)
    return abonnes


def test_adaptateur_meshtastic(monkeypatch):
    abonnes = _fausse_bibliotheque(monkeypatch)
    recus = []
    radio = lora.RadioMeshtastic("")
    assert radio.ouvrir(lambda o, p, d: recus.append((o, p, d))) == "!1234abcd"
    interface = _FausseInterface.instances[-1]
    assert interface.devPath == "COM7"                      # détection automatique
    radio.envoyer(None, b"salut")
    radio.envoyer("!0000beef", b"trame")
    assert interface.envois == [(b"salut", "^all", 256, False), (b"trame", 0xBEEF, 256, True)]
    rappel = abonnes["meshtastic.receive"][0]
    rappel({"from": 0xBEEF, "to": 0xFFFFFFFF,
            "decoded": {"portnum": "PRIVATE_APP", "payload": b"N..."}}, interface)
    rappel({"from": 0xBEEF, "to": 0x1234ABCD,
            "decoded": {"portnum": "TEXT_MESSAGE_APP", "payload": b"bonjour"}}, interface)
    rappel({"from": "pas un nombre", "decoded": {"portnum": "PRIVATE_APP", "payload": b"x"}},
           interface)
    rappel({"from": 0xBEEF, "decoded": {"portnum": "PRIVATE_APP", "payload": b"x"}}, object())
    assert recus == [("!0000beef", b"N...", True)]
    radio.fermer()
    assert interface.fermee and not abonnes["meshtastic.receive"]


def test_adaptateur_meshtastic_erreurs(monkeypatch):
    _fausse_bibliotheque(monkeypatch, ports=())
    with pytest.raises(OSError, match="Aucune radio"):
        lora.RadioMeshtastic().ouvrir(lambda *_: None)
    _fausse_bibliotheque(monkeypatch, ports=("COM3", "COM4"))
    with pytest.raises(OSError, match="Plusieurs ports"):
        lora.RadioMeshtastic().ouvrir(lambda *_: None)

    class _Quitte(_FausseInterface):
        def __init__(self, *a, **k):
            raise SystemExit("our_exit")        # ce que fait parfois la bibliothèque
    abonnes = _fausse_bibliotheque(monkeypatch)
    sys.modules["meshtastic.serial_interface"].SerialInterface = _Quitte
    with pytest.raises(OSError, match="impossible"):
        lora.RadioMeshtastic("COM5").ouvrir(lambda *_: None)
    assert not abonnes


@pytest.mark.asyncio
async def test_bibliotheque_absente_signalee(tmp_path, monkeypatch):
    monkeypatch.setitem(sys.modules, "meshtastic", None)
    k = Kernel(ConfigManager({
        "network": {"dht_port": 19890, "transport_port": 20890, "transport_host": "127.0.0.1",
                    "enable_dht": False, "enable_lan_discovery": False,
                    "enable_ipfs_discovery": False, "keepalive_interval": 3600,
                    "stun_servers": []},
        "ipfs": {"enabled": False}, "security": {"pow_difficulty": 1},
        "relais": {"adresse_cachee": False, "proches": False},
        "lora": {"actif": True}}), tmp_path / "k")
    await k.boot(PASS)
    rapport = await k.demarrer_proximite()
    assert "meshtastic" in rapport["lora"] and k.lien_lora() is None
    await k.shutdown()


@pytest.mark.asyncio
async def test_decouvertes_par_radio_plafonnees(tmp_path):
    """Mille identités fabriquées à portée de radio n'entrent pas toutes dans l'annuaire."""
    from nkul.core.crypto.identity import Identity
    from nkul.core.network.proximite import fabriquer_salut
    RadioSimulee.reinitialiser()
    a = Kernel(_config(19884, "pa"), tmp_path / "a")
    await a.boot(PASS)
    await a.start_background()
    avant = len(a.registry)
    pirate = RadioSimulee("pirate")
    pirate.ouvrir(lambda *_: None)
    RadioSimulee.a_portee("pa", "pirate")
    for i in range(60):
        pirate.noeud = f"!{0xE0000000 + i:08x}"
        for f in fragmenter(fabriquer_salut(Identity.generate(), 0, ""), diffusee=True):
            pirate.envoyer(None, f)
    await asyncio.sleep(0.5)
    assert len(a.registry) - avant == a.DECOUVERTES_RADIO_PAR_HEURE
    await a.shutdown()
    RadioSimulee.reinitialiser()
