"""
tests/integration/test_passerelle_lora.py — Passerelle LoRa automatique (17.17).

Demande du 27/11 : « un nœud connecté sur LoRa sert de point d'accès local
(Wi-Fi, réseau local) qui transmet les messages dans le réseau, sans
intercepter ni voir les messages et les destinataires… Tous les nœuds
possédant un réseau LoRa actif deviennent automatiquement des relais. »

Quatre nœuds complets, deux réseaux locaux que seule la radio relie :

    A (sans radio) ── réseau 1 ── G1 (radio) ~~~ radio ~~~ G2 (radio) ── réseau 2 ── B (sans radio)

On vérifie : le message passe, l'accusé revient ; G1 et G2 ne peuvent pas le
lire ; ni le destinataire ni l'expéditeur ne sont lisibles dans ce que voient
les passerelles et une oreille posée sur la radio ; tout est automatique.

    pytest tests/integration/test_passerelle_lora.py -v
"""

from __future__ import annotations

import asyncio
import sys
from pathlib import Path

import cbor2
import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
sys.path.insert(0, str(Path(__file__).resolve().parent))

from nkul.core.kernel import ConfigManager, Kernel  # noqa: E402
from nkul.core.network import proximite  # noqa: E402
from nkul.core.network.lora import RadioSimulee, Reassembleur, lire_fragment  # noqa: E402

PASS = "phrase-secrete-de-test"


def _config(port, radio=None):
    config = {
        "network": {"dht_port": port, "transport_port": port + 1000,
                    "transport_host": "127.0.0.1", "enable_dht": False,
                    "enable_lan_discovery": False, "enable_ipfs_discovery": False,
                    "keepalive_interval": 3600, "stun_servers": []},
        "ipfs": {"enabled": False}, "security": {"pow_difficulty": 1},
        "relais": {"adresse_cachee": False, "proches": False}}
    if radio:
        config["lora"] = {"simule": radio, "intervalle_s": 0.0}
    return ConfigManager(config)


async def _attendre(condition, delai=10.0):
    for _ in range(int(delai / 0.05)):
        if condition():
            return True
        await asyncio.sleep(0.05)
    return condition()


def _annonce(k) -> dict:
    """Le corps (signé) de l'annonce locale d'un nœud."""
    from nkul.core.network.discovery import MAGIC
    return cbor2.loads(cbor2.loads(k.discovery._payload()[len(MAGIC):])["body"])


def _voir(qui, autre):
    """`qui` connaît l'adresse réseau local de `autre` (ce que fait la découverte locale)."""
    p = qui.registry.add(autre.identity.peer_id, endpoint=f"127.0.0.1:{autre.transport.port}",
                         source="lan")
    p.touch()


@pytest.fixture
async def reseaux(tmp_path):
    RadioSimulee.reinitialiser()
    a = Kernel(_config(19900), tmp_path / "a")
    g1 = Kernel(_config(19902, "g1"), tmp_path / "g1")
    g2 = Kernel(_config(19904, "g2"), tmp_path / "g2")
    b = Kernel(_config(19906), tmp_path / "b")
    noyaux = (a, g1, g2, b)
    for k in noyaux:
        await k.boot(PASS)
    RadioSimulee.a_portee("g1", "g2")
    # Oreille sur la radio : sur l'air, même un envoi « à une radio » s'entend —
    # on capte donc TOUT ce qui est émis, diffusé ou non.
    entendu = []
    emettre = RadioSimulee.envoyer

    def ecouter(radio, destination, paquet):
        entendu.append(bytes(paquet))
        return emettre(radio, destination, paquet)
    RadioSimulee.envoyer = ecouter
    # Réseau 1 : A et G1 ; réseau 2 : B et G2. A connaît B par sa carte, sans adresse.
    # G1 ne connaît pas A d'avance (poste « discret », qui ne s'annonce pas) :
    # l'inscription de A suffit à ce que sa passerelle sache le joindre.
    _voir(a, g1), _voir(b, g2), _voir(g2, b)
    for qui, autre in ((a, b), (b, a)):
        p = qui.registry.add(autre.identity.peer_id, endpoint=f"maille://{autre.identity.peer_id}",
                             source="carte")
        qui.registry.set_alias(autre.identity.peer_id, "b" if autre is b else "a")
        qui._persist_peer(p)
    for k in noyaux:
        await k.start_background()
    for g in (g1, g2):
        await g.lien_lora().annoncer_maintenant()
    yield a, g1, g2, b, entendu
    for k in noyaux:
        await k.shutdown()
    RadioSimulee.envoyer = emettre
    RadioSimulee.reinitialiser()


@pytest.mark.asyncio
async def test_passerelle_automatique_et_aveugle(reseaux):
    a, g1, g2, b, entendu = reseaux
    # Toute radio active fait une passerelle ; un poste sans radio n'en est pas une.
    assert g1.maillage.est_passerelle() and g2.maillage.est_passerelle()
    assert not a.maillage.est_passerelle() and not a.maillage.actif
    # La passerelle l'annonce dans sa présentation locale (signée)…
    corps = _annonce(g1)
    assert corps.get("pass") == 1 and "pass" not in _annonce(a)
    # …et les postes qui l'entendent s'y inscrivent d'eux-mêmes.
    a.discovery._on_lan_announce(corps, "127.0.0.1")
    b.discovery._on_lan_announce(_annonce(g2), "127.0.0.1")
    assert a.maillage.passerelles_actives() == [g1.identity.peer_id] and a.maillage.actif
    assert await _attendre(lambda: a.identity.peer_id in g1.maillage.clients
                           and b.identity.peer_id in g2.maillage.clients)
    assert g1.registry.get(a.identity.peer_id).endpoint.startswith("127.0.0.1:")
    assert await _attendre(lambda: g1.maillage.voisins and g2.maillage.voisins)

    # A écrit à B : par sa passerelle, la radio, la passerelle d'en face.
    await a.connect("b")
    assert await _attendre(lambda: a.registry.resolve("b").authenticated, 20)
    recus = []
    b.bus.subscribe("message.received", lambda peer, message, **_: recus.append(message))
    await a.send_text("b", "Le réseau est tombé au port ; je passe par la radio.")
    assert await _attendre(lambda: recus, 20)
    assert any(m.content.endswith("par la radio.")
               for m in b.messages.conversation(a.identity.peer_id, 10))
    # L'accusé revient par le même chemin : « remis ».
    assert await _attendre(lambda: any(m.delivered for m in a.messages.conversation(b.identity.peer_id, 10)
                                       if m.direction == "out"), 20)
    assert g1.maillage.stats["vers_radio"] >= 1 and g2.maillage.stats["vers_clients"] >= 1

    # Les passerelles n'ont rien lu…
    for g in (g1, g2):
        assert not g.messages.conversation(a.identity.peer_id, 50)
        assert not g.messages.conversation(b.identity.peer_id, 50)
        assert g.maillage.stats["scellees_recues"] == 0
    # …et rien sur la radio ne nomme A ni B, ni ne laisse lire le texte.
    trames = _reassembler(entendu)
    assert trames, "l'oreille a bien entendu des trames"
    for ident in (a.identity.peer_id, b.identity.peer_id):
        cle = bytes.fromhex(ident)
        assert not any(cle in t or ident.encode() in t for t in trames), "identité visible sur la radio"
    assert not any(b"par la radio" in t for t in trames)


def _reassembler(paquets):
    r, sorties = Reassembleur(), []
    for p in paquets:
        trame = r.ajouter("lora://!00000001", p)
        if trame:
            sorties.append(trame)
    return sorties


@pytest.mark.asyncio
async def test_passerelle_desactivable_et_inscriptions_bornees(reseaux):
    a, g1, g2, b, _ = reseaux
    g1.config.set("lora.passerelle", False)
    assert not g1.maillage.est_passerelle()
    assert "pass" not in _annonce(g1)
    g1.config.set("lora.passerelle", True)
    # Une inscription par la radio (non par le réseau local) est refusée.
    await g1.maillage.recevoir(b.identity.peer_id, cbor2.dumps({"v": 2, "inscription": 1, "id": "x"}),
                               "lora://!0badf00d")
    assert b.identity.peer_id not in g1.maillage.clients
    # Plafond : une passerelle ne sert pas plus de CLIENTS_MAX postes.
    for i in range(proximite.CLIENTS_MAX + 20):
        await g1.maillage.recevoir(f"{i:064x}", cbor2.dumps({"v": 2, "inscription": 1, "id": str(i)}),
                                   "127.0.0.1:5000")
    assert len(g1.maillage.clients) <= proximite.CLIENTS_MAX
    # Une trame scellée qui n'est pour personne ici, rejouée : ignorée la 2e fois.
    trame = {"v": 2, "id": "rejeu", "ttl": 3, "s": b"\x00" * 80}
    avant = g2.maillage.stats["relayees"]
    for _ in range(3):
        await g2.maillage.recevoir(g1.identity.peer_id, cbor2.dumps(trame), "lora://!0badf00d")
    assert g2.maillage.stats["relayees"] - avant == 1
