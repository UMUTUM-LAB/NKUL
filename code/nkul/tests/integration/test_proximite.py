"""
tests/integration/test_proximite.py — Sans Internet : lien de proximité et
relais de proche en proche (lot 6, 17.7).

Le Bluetooth réel exige du matériel : on emploie ici le lien simulé, qui suit
le même contrat (mêmes trames, même maillage). Trois nœuds en file :
A — B — C ; A et C sont hors de portée l'un de l'autre.

    pytest tests/integration/test_proximite.py -v
"""

from __future__ import annotations

import asyncio
import sys
import types
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from nkul.core.kernel import ConfigManager, Kernel  # noqa: E402
from nkul.core.network.proximite import LienSimule, lire_bt, ecrire_bt  # noqa: E402

PASS = "phrase-secrete-de-test"


def _config(port, nom):
    return ConfigManager({
        "network": {"dht_port": port, "transport_port": port + 1000,
                    "transport_host": "127.0.0.1", "enable_dht": False,
                    "enable_lan_discovery": False, "enable_ipfs_discovery": False,
                    "keepalive_interval": 3600, "stun_servers": []},
        "ipfs": {"enabled": False}, "security": {"pow_difficulty": 1},
        "relais": {"adresse_cachee": False, "proches": False},
        "proximite": {"simule": nom}})


def test_adresses_bluetooth():
    assert lire_bt("bt://AABBCCDDEEFF/7") == ("AA:BB:CC:DD:EE:FF", 7)
    assert lire_bt("bt://aa:bb:cc:dd:ee:ff") == ("AA:BB:CC:DD:EE:FF", 5)
    assert lire_bt("bt://zz") is None
    assert ecrire_bt("AA:BB:CC:DD:EE:FF", 3) == "bt://AABBCCDDEEFF/3"


@pytest.mark.asyncio
async def test_message_de_proche_en_proche(tmp_path):
    LienSimule.reinitialiser()
    a = Kernel(_config(19800, "a"), tmp_path / "a")
    b = Kernel(_config(19802, "b"), tmp_path / "b")
    c = Kernel(_config(19804, "c"), tmp_path / "c")
    for k in (a, b, c):
        await k.boot(PASS)
    # Portées radio : A—B et B—C seulement.
    LienSimule.a_portee("a", "b")
    LienSimule.a_portee("b", "c")
    # Chacun connaît ses voisins par leur carte (identifiant + adresse de proximité),
    # et A connaît C par sa seule clé (carte reçue plus tôt, sans adresse joignable).
    for x, y, nom in ((a, b, "b"), (b, a, "a"), (b, c, "c"), (c, b, "b")):
        p = x.registry.add(y.identity.peer_id, endpoint=f"sim://{nom}", source="carte")
        x.registry.set_alias(y.identity.peer_id, nom)
        x._persist_peer(p)
    p = a.registry.add(c.identity.peer_id, endpoint=f"maille://{c.identity.peer_id}", source="carte")
    a.registry.set_alias(c.identity.peer_id, "c")
    a._persist_peer(p)
    for k in (a, b, c):
        await k.start_background()
    await asyncio.sleep(1.0)
    assert b.maillage.voisins, "les voisins se sont présentés"

    # A s'authentifie auprès de C à travers B, puis lui écrit.
    await a.connect("c")
    for _ in range(80):
        await asyncio.sleep(0.1)
        if a.registry.resolve("c").authenticated:
            break
    assert a.registry.resolve("c").authenticated, "authentification de proche en proche"

    recus = []
    c.bus.subscribe("message.received", lambda peer, message, **_: recus.append(message))
    resultat = await a.send_text("c", "Le réseau est coupé, mais B passe par là.")
    for _ in range(60):
        await asyncio.sleep(0.1)
        if recus:
            break
    assert recus
    assert any("B passe" in m.content for m in c.messages.conversation(a.identity.peer_id, 10))
    assert b.maillage.stats["relayees"] >= 2, "B a fait suivre sans pouvoir lire"
    # Ni B ni personne n'a lu le texte : B n'a aucun message de A pour C dans sa base.
    assert not any("B passe" in m.content for m in b.messages.conversation(a.identity.peer_id, 50))
    # L'accusé de remise revient par le même chemin.
    for _ in range(40):
        await asyncio.sleep(0.1)
        if a.messages.find(resultat["message_id"]).delivered:
            break
    assert a.messages.find(resultat["message_id"]).delivered
    for k in (a, b, c):
        await k.shutdown()
    LienSimule.reinitialiser()


@pytest.mark.asyncio
async def test_message_garde_pour_un_voisin_qui_arrive(tmp_path):
    """C n'est à portée de personne : B garde la trame et la lui remet quand il arrive."""
    LienSimule.reinitialiser()
    a = Kernel(_config(19810, "a"), tmp_path / "a")
    b = Kernel(_config(19812, "b"), tmp_path / "b")
    c = Kernel(_config(19814, "c"), tmp_path / "c")
    for k in (a, b, c):
        await k.boot(PASS)
    LienSimule.a_portee("a", "b")
    for x, y, nom in ((a, b, "b"), (b, a, "a"), (b, c, "c"), (c, b, "b"), (a, c, "c"), (c, a, "a")):
        p = x.registry.add(y.identity.peer_id,
                           endpoint=f"sim://{nom}" if {x, y} != {a, c} else f"maille://{y.identity.peer_id}",
                           source="carte")
        x.registry.set_alias(y.identity.peer_id, nom)
        x._persist_peer(p)
    for k in (a, b, c):
        await k.start_background()
    await asyncio.sleep(0.6)
    # Sans session établie, A envoie quand même : la trame part dans le maillage.
    envoi = await a.maillage.emettre(c.identity.peer_id, b"trame-scellee-pour-c")
    await asyncio.sleep(0.3)
    assert envoi and b.maillage._gardees, "B garde la trame pour C"
    LienSimule.a_portee("b", "c")             # C arrive à portée de B
    await asyncio.sleep(0.2)
    await c._saluer_voisin(b.identity.peer_id)
    await asyncio.sleep(0.6)
    assert b.maillage.stats["remises_tardives"] >= 1
    for k in (a, b, c):
        await k.shutdown()
    LienSimule.reinitialiser()


# ====================================================== découverte automatique (17.8)

@pytest.mark.asyncio
async def test_decouverte_automatique_puis_message(tmp_path):
    """Deux nœuds qui ne se connaissent pas, à portée : ils se découvrent, puis s'écrivent."""
    LienSimule.reinitialiser()
    a = Kernel(_config(19820, "a"), tmp_path / "a")
    b = Kernel(_config(19822, "b"), tmp_path / "b")
    b.config.set("node.alias", "Bachir")
    for k in (a, b):
        await k.boot(PASS)
        await k.start_background()
    LienSimule.a_portee("a", "b")                  # appairés par le système
    decouverts = []
    a.bus.subscribe("peer.discovered", lambda peer, **_: decouverts.append(peer.peer_id))
    rapport = await a.decouvrir_bluetooth()
    assert rapport["appareils"] == 1
    assert [t["adresse"] for t in rapport["nkul"]] == ["sim://b"]
    assert decouverts == [b.identity.peer_id], "le nœud voisin est découvert"
    assert a.registry.get(b.identity.peer_id).endpoint == "sim://b"
    # Le nom que B s'est donné voyage dans le salut signé ; il est marqué « annoncé ».
    assert a.registry.get(b.identity.peer_id).label == "Bachir (annoncé)"
    assert b.registry.get(a.identity.peer_id) is not None, "la découverte est réciproque"

    a.registry.set_alias(b.identity.peer_id, "b")
    assert a.registry.get(b.identity.peer_id).label == "b", "le nom que VOUS donnez prime"
    await a.connect("b")
    for _ in range(60):
        await asyncio.sleep(0.1)
        if a.registry.resolve("b").authenticated:
            break
    recus = []
    b.bus.subscribe("message.received", lambda peer, message, **_: recus.append(message))
    await a.send_text("b", "trouvé par Bluetooth")
    for _ in range(60):
        await asyncio.sleep(0.1)
        if recus:
            break
    assert recus
    assert any("trouvé par Bluetooth" in m.content
               for m in b.messages.conversation(a.identity.peer_id, 10))
    for k in (a, b):
        await k.shutdown()


def test_salut_falsifie_refuse():
    """Un salut au nom d'un autre (signature d'une autre clé) est ignoré."""
    import cbor2
    from nkul.core.crypto.identity import Identity
    from nkul.core.network.proximite import MAGIC_SALUT, fabriquer_salut, lire_salut
    vrai, usurpateur = Identity.generate(), Identity.generate()
    assert lire_salut(fabriquer_salut(vrai))["peer_id"] == vrai.peer_id
    enveloppe = cbor2.loads(fabriquer_salut(usurpateur)[len(MAGIC_SALUT):])
    corps = cbor2.loads(enveloppe["body"])
    corps["peer_id"] = vrai.peer_id                   # se faire passer pour « vrai »
    corps_brut = cbor2.dumps(corps, canonical=True)
    faux = MAGIC_SALUT + cbor2.dumps({"body": corps_brut, "sig": usurpateur.sign(corps_brut)},
                                     canonical=True)
    assert lire_salut(faux) is None


# ============ question de l'auteur (06/11) : un message vers un nœud d'une autre maille (17.13)

async def _trio_maille(tmp_path, base, internet_bc=False):
    """A—B à portée ; C loin de tous. A connaît C par sa clé ; B connaît C (par Internet si demandé)."""
    LienSimule.reinitialiser()
    a = Kernel(_config(base, "a"), tmp_path / "a")
    b = Kernel(_config(base + 2, "b"), tmp_path / "b")
    c = Kernel(_config(base + 4, "c"), tmp_path / "c")
    for k in (a, b, c):
        await k.boot(PASS)
    LienSimule.a_portee("a", "b")
    liens = [(a, b, "b", "sim://b"), (b, a, "a", "sim://a"),
             (a, c, "c", f"maille://{c.identity.peer_id}"),
             (c, a, "a", f"maille://{a.identity.peer_id}"),
             (b, c, "c", f"127.0.0.1:{c.transport.port}" if internet_bc else "sim://c"),
             (c, b, "b", f"127.0.0.1:{b.transport.port}" if internet_bc else "sim://b")]
    for x, y, nom, point in liens:
        p = x.registry.add(y.identity.peer_id, endpoint=point, source="carte")
        x.registry.set_alias(y.identity.peer_id, nom)
        p.authenticated = p.trusted = True
        x._persist_peer(p)
    for k in (a, b, c):
        await k.start_background()
    await asyncio.sleep(0.8)
    return a, b, c


async def _attendre(condition, delai=6.0):
    for _ in range(int(delai / 0.1)):
        if condition():
            return True
        await asyncio.sleep(0.1)
    return condition()


@pytest.mark.asyncio
async def test_message_porte_plus_de_cinq_minutes_est_lu(tmp_path):
    """
    B garde pour C une trame écrite par A ; C n'arrive que 20 minutes plus
    tard. Avant 17.13, toute trame de plus de 5 minutes était rejetée
    (« CLOCK_DRIFT ») : la garde de 30 minutes ne servait à rien.
    """
    import time as _time
    from nkul.core.protocol.message import Message, MessageType
    a, b, c = await _trio_maille(tmp_path, 19830)
    # La trame telle qu'elle est après vingt minutes de garde : écrite à
    # l'époque (horodatage ancien, signée), confiée aujourd'hui au maillage.
    vieille = Message.create(a.identity.peer_id, c.identity.peer_id,
                             a.sceller_pour(c.identity.peer_id, "Écrit il y a vingt minutes.".encode(),
                                            b"texte"), MessageType.TEXT)
    vieille.header.timestamp = int(_time.time()) - 20 * 60
    a.security.prepare_outbound(vieille, a.identity.signing_key)
    assert await a.maillage.emettre(c.identity.peer_id, vieille.to_bytes())
    await asyncio.sleep(0.4)
    assert b.maillage._gardees, "B garde la trame pour C"
    LienSimule.a_portee("b", "c")                       # C arrive
    await c._saluer_voisin(b.identity.peer_id)
    assert await _attendre(lambda: any("vingt minutes" in m.content
                                       for m in c.messages.conversation(a.identity.peer_id, 5)))
    assert not c.security.snapshot()["rejections"].get("CLOCK_DRIFT")
    for k in (a, b, c):
        await k.shutdown()
    LienSimule.reinitialiser()


@pytest.mark.asyncio
async def test_confie_au_maillage_n_est_pas_remis_avant_l_accuse(tmp_path):
    """
    Avant 17.13 : dès qu'il était confié au maillage — ou seulement gardé —,
    le message s'affichait « ✓ remis » et ne restait pas en file d'attente.
    """
    a, b, c = await _trio_maille(tmp_path, 19870)
    envoi = await a.send_text("c", "Pour C, hors de portée.")
    assert not envoi["delivered"] and envoi["maillage"]
    assert not a.messages.find(envoi["message_id"]).delivered, "pas « ✓ remis » sur parole"
    assert a.offline.pending_count(c.identity.peer_id) == 1, "gardé aussi en file d'attente"
    LienSimule.a_portee("b", "c")
    await c._saluer_voisin(b.identity.peer_id)
    assert await _attendre(lambda: any("hors de portée" in m.content
                                       for m in c.messages.conversation(a.identity.peer_id, 5)))
    assert await _attendre(lambda: a.messages.find(envoi["message_id"]).delivered), \
        "remis à l'accusé de C"
    assert a.offline.pending_count(c.identity.peer_id) == 0, "et sorti de la file"
    for k in (a, b, c):
        await k.shutdown()
    LienSimule.reinitialiser()


@pytest.mark.asyncio
async def test_rejeu_d_une_trame_tardive_reconnu_meme_apres_redemarrage(tmp_path):
    a, b, c = await _trio_maille(tmp_path, 19840)
    LienSimule.a_portee("b", "c")
    await c._saluer_voisin(b.identity.peer_id)
    await asyncio.sleep(0.4)
    import nkul.core.protocol.message as module_message
    from nkul.core.protocol.message import Message, MessageType
    vieux = Message.create(a.identity.peer_id, c.identity.peer_id,
                           a.sceller_pour(c.identity.peer_id, "Ancien".encode(), b"texte"),
                           MessageType.TEXT)
    vieux.header.timestamp = int(module_message.time.time()) - 900
    a.security.prepare_outbound(vieux, a.identity.signing_key)
    brut = vieux.to_bytes()
    await c.handle_raw(brut, f"maille:{b.identity.peer_id}", None)
    assert any(m.content == "Ancien" for m in c.messages.conversation(a.identity.peer_id, 5))
    # Mémoire anti-rejeu perdue (redémarrage) : la base, elle, se souvient.
    c.security.replay._seen.clear()
    avant = c.security.snapshot()["rejections"].get("REPLAY", 0)
    await c.handle_raw(brut, f"maille:{b.identity.peer_id}", None)
    assert c.security.snapshot()["rejections"].get("REPLAY", 0) == avant + 1
    assert len([m for m in c.messages.conversation(a.identity.peer_id, 10) if m.content == "Ancien"]) == 1
    # Hors maillage, un message de 15 minutes reste refusé (fraîcheur ordinaire).
    autre = Message.create(a.identity.peer_id, c.identity.peer_id, b"x", MessageType.TEXT)
    autre.header.timestamp = int(module_message.time.time()) - 900
    a.security.prepare_outbound(autre, a.identity.signing_key)
    avant = c.security.snapshot()["rejections"].get("CLOCK_DRIFT", 0)
    await c.handle_raw(autre.to_bytes(), "127.0.0.1:1", None)
    assert c.security.snapshot()["rejections"].get("CLOCK_DRIFT", 0) == avant + 1
    for k in (a, b, c):
        await k.shutdown()
    LienSimule.reinitialiser()


@pytest.mark.asyncio
async def test_pont_vers_internet_entre_deux_mailles(tmp_path):
    """
    A n'a que le Bluetooth ; C est dans une autre maille, hors de portée. B,
    voisin de A, a Internet et connaît C : il fait le pont, sans lire.
    """
    a, b, c = await _trio_maille(tmp_path, 19850, internet_bc=True)
    envoi = await a.send_text("c", "Par la maille de A, puis Internet chez B.")
    assert await _attendre(lambda: any("Internet chez B" in m.content
                                       for m in c.messages.conversation(a.identity.peer_id, 5)))
    assert b.maillage.stats["pontees"] >= 1
    assert not any("Internet chez B" in m.content
                   for m in b.messages.conversation(a.identity.peer_id, 20)), "le pont ne lit pas"
    assert await _attendre(lambda: a.messages.find(envoi["message_id"]).delivered), \
        "l'accusé de C revient à A"
    for k in (a, b, c):
        await k.shutdown()
    LienSimule.reinitialiser()
