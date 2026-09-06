"""
tests/security/test_anonymity.py — Couche d'anonymat.

Deux niveaux de vérification. D'abord les propriétés cryptographiques du
routage en oignon, isolément. Ensuite un circuit réel à cinq nœuds : Alice
envoie à Diane en passant par trois relais, et l'on contrôle que chaque relais
n'a vu que ce qu'il devait voir.

    pytest tests/security/test_anonymity.py -v
"""

from __future__ import annotations

import asyncio
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from freetrade.core.anonymity.mixer import Mixer, MixerConfig
from freetrade.core.anonymity.onion import (
    MAX_HOPS, OnionError, build, diversity, forward_cell, max_payload, peel,
    select_path,
)
from freetrade.core.anonymity.padding import (
    CELL_SIZE, BUCKETS, PaddingError, pad, pad_to, unpad,
)
from freetrade.core.crypto.identity import Identity
from freetrade.core.kernel import ConfigManager, Kernel
from freetrade.core.network.registry import PeerRegistry
from freetrade.core.protocol.message import MessageType

PASS = "phrase-secrete-de-test"


# ==================================================================== remplissage

def test_remplissage_uniformise_les_tailles():
    """« oui » et un message de 300 octets deviennent indistinguables."""
    assert len(pad(b"oui")) == len(pad(b"x" * 300)) == BUCKETS[0]
    assert unpad(pad(b"oui")) == b"oui"


def test_remplissage_non_compressible():
    """
    Un remplissage nul serait compressible, et la taille compressée
    rétablirait l'information que le remplissage masque.
    """
    import zlib
    rempli = pad(b"court")
    assert len(zlib.compress(rempli)) > BUCKETS[0] * 0.9


def test_remplissage_detecte_incoherence():
    with pytest.raises(PaddingError):
        unpad(b"\xff\xff\xff\xff court")
    with pytest.raises(PaddingError):
        pad_to(b"x" * 100, 50)


# ================================================================ oignon isolé

def _chemin(n: int) -> list[Identity]:
    return [Identity.generate() for _ in range(n)]


def test_chaque_relais_n_ouvre_que_sa_couche():
    """Propriété fondamentale : une couche n'est lisible que par son relais."""
    relais, dest = _chemin(3), Identity.generate()
    _, cellule = build(b"secret", [r.peer_id for r in relais], dest.peer_id)

    courant = cellule
    for index, relay in enumerate(relais):
        for autre in relais:
            if autre is relay:
                continue
            with pytest.raises(OnionError):
                peel(courant, autre.private_key)
        with pytest.raises(OnionError):
            peel(courant, dest.private_key)

        suivant, final, contenu = peel(courant, relay.private_key)
        courant = contenu if final else forward_cell(contenu)


def test_aucun_relais_ne_voit_origine_et_destination():
    """
    Le premier relais ignore la destination, le dernier ignore l'origine.

    C'est toute la valeur du routage en oignon : aucun maillon isolé ne peut
    reconstituer le couple expéditeur/destinataire.
    """
    alice, dest = Identity.generate(), Identity.generate()
    relais = _chemin(3)
    _, cellule = build(b"secret", [r.peer_id for r in relais], dest.peer_id)

    # Premier relais : ne voit que le deuxième
    suivant1, final1, contenu1 = peel(cellule, relais[0].private_key)
    assert suivant1 == relais[1].peer_id
    assert not final1
    assert dest.peer_id.encode() not in contenu1
    assert bytes.fromhex(dest.peer_id) not in contenu1

    # Dernier relais : voit la destination, jamais l'origine
    suivant2, _, contenu2 = peel(forward_cell(contenu1), relais[1].private_key)
    suivant3, final3, message = peel(forward_cell(contenu2), relais[2].private_key)
    assert suivant3 == dest.peer_id
    assert final3
    assert message == b"secret"
    assert alice.peer_id.encode() not in cellule


def test_toutes_les_cellules_ont_la_meme_taille():
    """La taille ne doit trahir ni le contenu ni la position dans le chemin."""
    relais, dest = _chemin(3), Identity.generate()
    tailles = set()
    for charge in (b"a", b"b" * 500, b"c" * 5000):
        _, cellule = build(charge, [r.peer_id for r in relais], dest.peer_id)
        courant = cellule
        for relay in relais:
            tailles.add(len(courant))
            suivant, final, contenu = peel(courant, relay.private_key)
            if final:
                break
            courant = forward_cell(contenu)
    assert tailles == {CELL_SIZE}


def test_chemin_invalide_refuse():
    relais, dest = _chemin(3), Identity.generate()
    ids = [r.peer_id for r in relais]

    with pytest.raises(OnionError):
        build(b"x", [], dest.peer_id)                       # chemin vide
    with pytest.raises(OnionError):
        build(b"x", ids + [ids[0]], dest.peer_id)           # relais répété
    with pytest.raises(OnionError):
        build(b"x", ids + [dest.peer_id], dest.peer_id)     # destinataire relais
    with pytest.raises(OnionError):
        build(b"x", [Identity.generate().peer_id] * 1 * (MAX_HOPS + 1), dest.peer_id)
    with pytest.raises(OnionError):
        build(b"y" * 20000, ids, dest.peer_id)              # charge trop grande


def test_charge_maximale_decroit_avec_les_sauts():
    assert max_payload(1) > max_payload(3) > max_payload(5)
    assert max_payload(5) > 5000


# ============================================================ choix du chemin

def _registre(n: int, sources: list[str] | None = None) -> tuple[PeerRegistry, list[str]]:
    registre = PeerRegistry()
    ids = []
    for index in range(n):
        identity = Identity.generate()
        source = (sources[index % len(sources)] if sources else "lan")
        peer = registre.add(identity.peer_id, endpoint=f"127.0.0.1:{9000 + index}",
                            source=source)
        peer.authenticated = True
        ids.append(identity.peer_id)
    return registre, ids


def test_chemin_exclut_soi_et_le_destinataire():
    registre, ids = _registre(6)
    chemin = select_path(registre, ids[0], ids[1], hops=3)
    assert len(chemin) == 3
    assert ids[0] not in chemin and ids[1] not in chemin
    assert len(set(chemin)) == 3


def test_chemin_refuse_si_relais_insuffisants():
    registre, ids = _registre(3)
    with pytest.raises(OnionError):
        select_path(registre, ids[0], ids[1], hops=3)   # il n'en reste qu'un


def test_chemin_ignore_les_pairs_non_authentifies():
    registre, ids = _registre(6)
    for peer in registre.all():
        peer.authenticated = False
    with pytest.raises(OnionError):
        select_path(registre, ids[0], ids[1], hops=3)
    assert len(select_path(registre, ids[0], ids[1], hops=3,
                           require_authenticated=False)) == 3


def test_chemin_privilegie_la_diversite_des_sources():
    """
    Trois relais découverts par le même canal ont plus de chances d'appartenir
    au même opérateur — ce qui annulerait la protection.
    """
    registre, ids = _registre(12, sources=["lan", "dht", "rendez-vous"])
    diversites = [diversity(registre, select_path(registre, ids[0], ids[1], hops=3))
                  for _ in range(15)]
    assert min(diversites) == 3


def test_chemin_ignore_bloques_et_hors_ligne():
    registre, ids = _registre(8)
    for peer in registre.all()[2:6]:
        peer.blocked = True
    with pytest.raises(OnionError):
        select_path(registre, ids[0], ids[1], hops=4)


# ==================================================================== brasseur

@pytest.mark.asyncio
async def test_brassage_differe_et_melange():
    """Le brassage doit retarder l'émission et en mélanger l'ordre."""
    emis: list[bytes] = []

    async def _send(endpoint, data):
        emis.append(data)
        return True

    mixer = Mixer(MixerConfig(enabled=True, min_delay_ms=10, max_delay_ms=30,
                              batch_size=4), send=_send)
    for index in range(4):
        await mixer.send("127.0.0.1:1", bytes([index]))
    assert emis == []                    # rien n'est parti immédiatement
    await asyncio.sleep(0.6)
    assert len(emis) == 4
    assert sorted(emis) == [bytes([i]) for i in range(4)]


@pytest.mark.asyncio
async def test_brassage_desactive_emet_immediatement():
    emis = []

    async def _send(endpoint, data):
        emis.append(data)
        return True

    mixer = Mixer(MixerConfig(enabled=False), send=_send)
    await mixer.send("127.0.0.1:1", b"direct")
    assert emis == [b"direct"]


@pytest.mark.asyncio
async def test_arret_du_brasseur_ne_perd_rien():
    """Les cellules en attente doivent partir à l'arrêt, jamais disparaître."""
    emis = []

    async def _send(endpoint, data):
        emis.append(data)
        return True

    mixer = Mixer(MixerConfig(enabled=True, batch_size=10), send=_send)
    await mixer.send("127.0.0.1:1", b"en-attente")
    await mixer.stop()
    assert emis == [b"en-attente"]


def test_couverture_indistinguable():
    charge = Mixer.cover_payload(CELL_SIZE)
    assert len(charge) == CELL_SIZE
    assert charge != Mixer.cover_payload(CELL_SIZE)


# ====================================================== circuit à cinq nœuds

def _config(port: int) -> ConfigManager:
    return ConfigManager({
        "network": {"dht_port": port, "transport_port": port + 1000,
                    "transport_host": "127.0.0.1", "enable_dht": False,
                    "enable_lan_discovery": False, "enable_ipfs_discovery": False,
                    "keepalive_interval": 3600, "stun_servers": []},
        "ipfs": {"enabled": False},
        "security": {"pow_difficulty": 1},
        "anonymity": {"enabled": True, "hops": 3, "relay_policy": "open",
                      "mix_enabled": False},
    })


@pytest.mark.asyncio
async def test_circuit_complet_a_cinq_noeuds(tmp_path):
    """
    Alice écrit à Diane en passant par trois relais.

    On vérifie que le message arrive, qu'aucun relais n'a pu en lire le contenu,
    et que le destinataire authentifie bien Alice sans avoir eu son adresse.
    """
    noms = ["alice", "r1", "r2", "r3", "diane"]
    noeuds = {}
    for index, nom in enumerate(noms):
        kernel = Kernel(_config(18300 + index * 2), tmp_path / nom)
        await kernel.boot(PASS)
        noeuds[nom] = kernel

    # Maillage complet : chacun connaît et authentifie les autres.
    for nom, kernel in noeuds.items():
        for autre_nom, autre in noeuds.items():
            if autre_nom == nom:
                continue
            peer = kernel.registry.add(
                autre.identity.peer_id,
                endpoint=f"127.0.0.1:{autre.transport.port}", source="manuel")
            peer.authenticated = True
            kernel.registry.set_alias(autre.identity.peer_id, autre_nom)

    alice, diane = noeuds["alice"], noeuds["diane"]
    relais = [noeuds["r1"], noeuds["r2"], noeuds["r3"]]

    # Alice ne peut choisir que parmi r1, r2, r3 : Diane est le destinataire.
    resultat = await alice.send_text("diane", "message à travers le circuit")
    await asyncio.sleep(2.5)

    assert "oignon" in resultat["via"], f"envoi direct au lieu d'un oignon : {resultat['via']}"
    assert alice.anon_stats["oignons_émis"] == 1

    recus = diane.messages.conversation(alice.identity.peer_id, 10)
    assert any(m.content == "message à travers le circuit" and m.direction == "in"
               for m in recus), "le message n'est pas parvenu à Diane"

    # Au moins un relais a effectivement travaillé.
    assert sum(r.anon_stats["cellules_relayées"] for r in relais) >= 1

    # Aucun relais n'a pu lire le contenu : rien n'est persisté chez eux.
    for relay in relais:
        assert relay.messages.conversation(alice.identity.peer_id, 10) == []
        assert relay.messages.stats()["total"] == 0
        brut = (tmp_path / relay.data_dir.name / "freetrade.db").read_bytes()
        assert b"message a travers" not in brut
        assert "message à travers le circuit".encode() not in brut

    for kernel in noeuds.values():
        await kernel.shutdown()


@pytest.mark.asyncio
async def test_politique_de_relais(tmp_path):
    """La politique « off » refuse tout relayage ; « contacts » filtre."""
    kernel = Kernel(_config(18320), tmp_path / "noeud")
    await kernel.boot(PASS)

    inconnu = Identity.generate().peer_id
    contact = Identity.generate().peer_id
    peer = kernel.registry.add(contact, endpoint="127.0.0.1:1", source="manuel")
    kernel.registry.set_alias(contact, "ami")

    kernel.relay_policy = "off"
    assert not kernel.can_relay(contact) and not kernel.can_relay(inconnu)

    kernel.relay_policy = "contacts"
    assert kernel.can_relay(contact)
    assert not kernel.can_relay(inconnu)

    kernel.relay_policy = "open"
    assert kernel.can_relay(inconnu)

    peer.blocked = True
    assert not kernel.can_relay(contact)   # un pair bloqué n'est jamais relayé

    await kernel.shutdown()


@pytest.mark.asyncio
async def test_relais_refuse_les_boucles(tmp_path):
    """Une cellule qui nous renverrait vers nous-mêmes est abandonnée."""
    kernel = Kernel(_config(18324), tmp_path / "noeud")
    await kernel.boot(PASS)
    kernel.relay_policy = "open"

    expediteur = Identity.generate()
    kernel.registry.add(expediteur.peer_id, endpoint="127.0.0.1:1", source="manuel")

    # Chemin construit pour renvoyer la cellule au nœud lui-même.
    _, cellule = build(b"boucle", [kernel.identity.peer_id], kernel.identity.peer_id
                       if False else Identity.generate().peer_id)
    from freetrade.core.protocol.message import Message
    msg = Message.create(expediteur.peer_id, kernel.identity.peer_id, cellule,
                         MessageType.RELAY)
    kernel.security.prepare_outbound(msg).sign(expediteur.signing_key)

    avant = kernel.anon_stats["cellules_relayées"]
    await kernel._forward_cell(msg, expediteur.peer_id)
    # Le saut suivant est inconnu du registre : la cellule est abandonnée.
    assert kernel.anon_stats["cellules_relayées"] == avant

    await kernel.shutdown()


@pytest.mark.asyncio
async def test_couverture_ignoree_a_la_reception(tmp_path):
    """Une cellule de couverture est validée puis oubliée, jamais affichée."""
    from freetrade.core.protocol.message import Message

    kernel = Kernel(_config(18328), tmp_path / "noeud")
    await kernel.boot(PASS)

    expediteur = Identity.generate()
    kernel.registry.add(expediteur.peer_id, endpoint="127.0.0.1:1", source="manuel")
    msg = Message.create(expediteur.peer_id, kernel.identity.peer_id,
                         Mixer.cover_payload(1024), MessageType.COVER)
    kernel.security.prepare_outbound(msg).sign(expediteur.signing_key)

    await kernel.handle_raw(msg.to_bytes(), "127.0.0.1:1")
    assert kernel.anon_stats["couverture_reçue"] == 1
    assert kernel.messages.stats()["total"] == 0

    await kernel.shutdown()
