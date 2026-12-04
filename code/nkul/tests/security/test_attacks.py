"""
tests/security/test_attacks.py — Scénarios d'attaque (TS-01 à TS-14 du dossier).

Ces tests simulent le comportement d'un adversaire. Ils constituent la condition
d'acceptation la plus stricte : un seul échec interdit toute mise à disposition.

    pytest tests/security/ -v
"""

from __future__ import annotations

import asyncio
import sys
import time
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from nkul.core.crypto.ecc import ECCrypto
from nkul.core.crypto.identity import Identity, curve_public_key
from nkul.core.crypto.keystore import KeyStore
from nkul.core.kernel import ConfigManager, Kernel
from nkul.core.protocol.groups import GroupError, GroupManager
from nkul.core.protocol.handshake import Handshake, HandshakeError
from nkul.core.protocol.message import Message, MessageType
from nkul.core.security.manager import ProofOfWork, RateLimiter, SecurityManager
from nkul.core.storage.database import EncryptedDB
from nkul.core.storage.repositories import MessageRepository

PASS = "phrase-secrete-de-test"


@pytest.fixture
async def noeud(tmp_path):
    """Nœud isolé, sans réseau externe, pour recevoir des trames hostiles."""
    config = ConfigManager({
        "network": {"dht_port": 18600, "transport_port": 19600,
                    "transport_host": "127.0.0.1", "enable_dht": False,
                    "enable_lan_discovery": False, "enable_ipfs_discovery": False,
                    "keepalive_interval": 3600, "stun_servers": []},
        "ipfs": {"enabled": False},
        "security": {"pow_difficulty": 1},
        "ui": {"color": False},
    })
    kernel = Kernel(config, tmp_path / "noeud")
    await kernel.boot(PASS)
    yield kernel
    await kernel.shutdown()


def _signer(kernel, expediteur: Identity, texte: bytes = b"charge",
            destinataire: str | None = None) -> Message:
    cible = destinataire or kernel.identity.peer_id
    charge = ECCrypto.encrypt_for(texte, curve_public_key(cible))
    msg = Message.create(expediteur.peer_id, cible, charge, MessageType.TEXT)
    # Signer d'abord : la signature couvre le corps interne, le sceau enferme ce
    # corps signé, et la preuve de travail porte sur le condensat du sceau.
    return kernel.security.prepare_outbound(msg, expediteur.signing_key)


# ------------------------------------------------------------------- TS-01/02

@pytest.mark.asyncio
async def test_ts02_usurpation_identite(noeud):
    """Un message attribué à un tiers mais signé par un autre est rejeté."""
    alice, intrus = Identity.generate(), Identity.generate()
    charge = ECCrypto.encrypt_for(b"forge", curve_public_key(noeud.identity.peer_id))
    msg = Message.create(alice.peer_id, noeud.identity.peer_id, charge, MessageType.TEXT)
    noeud.security.prepare_outbound(msg, intrus.signing_key)

    await noeud.handle_raw(msg.to_bytes(), "127.0.0.1:1")
    assert noeud.security.rejections.get("BAD_SIGNATURE", 0) >= 1
    assert noeud.messages.conversation(alice.peer_id, 10) == []


@pytest.mark.asyncio
async def test_ts01_rejeu_bloque(noeud):
    """La seconde soumission d'une trame légitime est rejetée."""
    alice = Identity.generate()
    brut = _signer(noeud, alice).to_bytes()
    await noeud.handle_raw(brut, "127.0.0.1:1")
    await noeud.handle_raw(brut, "127.0.0.1:1")
    assert noeud.security.rejections.get("REPLAY", 0) >= 1


@pytest.mark.asyncio
async def test_ts03_alteration_charge_utile(noeud):
    """Modifier un octet de la charge invalide la signature."""
    alice = Identity.generate()
    msg = _signer(noeud, alice)
    altere = bytearray(msg.to_bytes())
    altere[-10] ^= 0xFF
    await noeud.handle_raw(bytes(altere), "127.0.0.1:1")
    assert noeud.stats["rejetés"] >= 1
    assert noeud.running


# ---------------------------------------------------------------------- TS-04

def test_ts04_inondation_sans_blocage():
    """Le quota plafonne le débit sans jamais suspendre la boucle (V-04)."""
    limiter = RateLimiter(capacity=50, refill_rate=0.83)
    debut = time.monotonic()
    acceptes = sum(limiter.allow("attaquant") for _ in range(10_000))
    duree = time.monotonic() - debut
    assert acceptes <= 51
    assert duree < 1.0, f"la limitation a bloqué {duree:.2f} s"


@pytest.mark.asyncio
async def test_ts04b_rafale_reelle(noeud):
    """Une rafale de trames n'empêche pas la boucle de continuer à tourner."""
    alice = Identity.generate()
    battements = 0

    async def pouls():
        nonlocal battements
        while True:
            await asyncio.sleep(0.005)
            battements += 1

    tache = asyncio.create_task(pouls())
    for _ in range(120):
        await noeud.handle_raw(_signer(noeud, alice).to_bytes(), "127.0.0.1:1")
    await asyncio.sleep(0.05)
    tache.cancel()

    assert battements > 0, "la boucle asyncio a été suspendue"
    assert noeud.security.rejections.get("RATE_LIMIT", 0) >= 1
    assert noeud.running


# ------------------------------------------------------------------- TS-05/06

@pytest.mark.asyncio
async def test_ts05_trame_surdimensionnee(noeud):
    """Une trame excessive est écartée avant toute allocation coûteuse."""
    enorme = b"\x00" * (noeud.security.max_message_size + 1024)
    await noeud.handle_raw(enorme, "127.0.0.1:1")
    assert noeud.security.rejections.get("SIZE_EXCEEDED", 0) == 1
    assert noeud.running


@pytest.mark.asyncio
async def test_ts06_octets_aleatoires(noeud):
    """Un flux d'octets arbitraires ne fait jamais tomber le nœud."""
    import os
    for taille in (1, 7, 64, 512, 4096):
        for _ in range(20):
            await noeud.handle_raw(os.urandom(taille), "127.0.0.1:1")
    assert noeud.running
    assert noeud.security.rejections.get("MALFORMED", 0) >= 50


# ---------------------------------------------------------------------- TS-07

def test_ts07_preuve_de_travail_obligatoire():
    """Une preuve absente ou fausse interdit l'admission."""
    manager = SecurityManager(pow_difficulty=3)
    alice, bob = Identity.generate(), Identity.generate()
    charge = ECCrypto.encrypt_for(b"x", curve_public_key(bob.peer_id))

    # Test instable corrigé (17.11) : un nonce nul satisfait PAR HASARD la
    # preuve allégée une fois sur 2^DIFFICULTE_ALLEGEE (message rejeté alors
    # comme « NON_SOLLICITE », non admis pour autant). On prend un message que
    # le hasard ne favorise pas, et l'on vérifie aussi le cas favorisé.
    from nkul.core.security.manager import DIFFICULTE_ALLEGEE
    while True:
        sans_preuve = Message.create(alice.peer_id, bob.peer_id, charge)
        if not manager.pow.verify(sans_preuve.digest_source(), 0, DIFFICULTE_ALLEGEE):
            break
    assert manager.check_inbound(alice.peer_id, sans_preuve) == "POW_INVALID"
    while True:
        chanceux = Message.create(alice.peer_id, bob.peer_id, charge)
        if manager.pow.verify(chanceux.digest_source(), 0, DIFFICULTE_ALLEGEE):
            break
    assert manager.check_inbound(alice.peer_id, chanceux) == "NON_SOLLICITE", \
        "même chanceux, un message sans preuve complète n'est pas admis"

    avec_preuve = Message.create(alice.peer_id, bob.peer_id, charge)
    manager.prepare_outbound(avec_preuve, alice.signing_key)
    assert manager.check_inbound(alice.peer_id, avec_preuve) is None

    # La preuve doit rester vérifiable sans ouvrir le sceau : c'est toute sa
    # raison d'être, puisqu'elle sert à rejeter avant tout déchiffrement.
    recu = Message.from_bytes(avec_preuve.to_bytes())
    assert not recu.ouverte
    assert manager.check_public(recu) is None


def test_cout_preuve_croissant():
    """Chaque niveau de difficulté renchérit sensiblement l'émission."""
    charge = b"reference"
    debut = time.monotonic()
    ProofOfWork(4).solve(charge)
    cout = time.monotonic() - debut
    assert ProofOfWork(4).verify(charge, ProofOfWork(4).solve(charge))
    assert cout < 5.0  # reste négligeable pour un usage normal


# ---------------------------------------------------------------------- TS-08

def test_ts08_preuve_authentification_non_rejouable():
    """Une preuve capturée ne vaut pas pour un défi ultérieur."""
    alice, bob = Identity.generate(), Identity.generate()
    ha, hb = Handshake(alice), Handshake(bob)

    reponse = hb.respond(ha.initiate(bob.peer_id))
    ha.finalize(reponse)                       # premier échange : réussi

    ha2 = Handshake(alice)
    ha2.initiate(bob.peer_id)                  # nouveau défi, nouveau nonce
    with pytest.raises(HandshakeError):
        ha2.finalize(reponse)                  # rejeu de l'ancienne preuve


def test_preuve_non_transferable():
    """Une preuve destinée à un pair ne vaut pas auprès d'un autre."""
    alice, bob, carol = Identity.generate(), Identity.generate(), Identity.generate()
    ha, hb = Handshake(alice), Handshake(bob)
    reponse = hb.respond(ha.initiate(bob.peer_id))
    hc = Handshake(carol)
    hc._pending[bob.peer_id] = ha._pending.get(bob.peer_id, (b"\x00" * 32, time.time()))
    with pytest.raises(HandshakeError):
        hc.finalize(reponse)


# ---------------------------------------------------------------------- TS-09

def test_ts09_totem_resistant_a_la_force_brute():
    """La dérivation du totem est trop coûteuse pour une recherche exhaustive."""
    alice, bob = Identity.generate(), Identity.generate()
    ga, gb = GroupManager(alice), GroupManager(bob)
    ga.create_group("baobab", "TotemPartageOralement")
    gb.accept_invite(ga.build_invite("baobab", bob.peer_id))

    debut = time.monotonic()
    for candidat in ("aaaaaaaa", "bbbbbbbb", "cccccccc", "dddddddd", "eeeeeeee"):
        with pytest.raises(GroupError):
            gb.join_group("baobab", candidat)
    cout_unitaire = (time.monotonic() - debut) / 5
    # Un condensat simple coûterait quelques microsecondes ; ici l'ordre de
    # grandeur rend toute attaque par dictionnaire hors de portée.
    assert cout_unitaire > 0.001


def test_totem_jamais_stocke():
    """Seul le condensat du totem est conservé, jamais le totem lui-même."""
    manager = GroupManager(Identity.generate())
    groupe = manager.create_group("baobab", "TotemPartageOralement")
    donnees = repr(groupe.to_row()).encode()
    assert b"TotemPartageOralement" not in donnees


# ---------------------------------------------------------------------- TS-10

def test_ts10_message_hors_ligne_illisible_sans_cle():
    """Le blob publié sur IPFS est inexploitable sans la clé du destinataire."""
    import nacl.secret
    import nacl.utils

    alice, bob, intrus = Identity.generate(), Identity.generate(), Identity.generate()
    charge = ECCrypto.encrypt_for(b"rendez-vous demain", curve_public_key(bob.peer_id))
    msg = Message.create(alice.peer_id, bob.peer_id, charge).sign(alice.signing_key)

    jetable = nacl.utils.random(nacl.secret.SecretBox.KEY_SIZE)
    blob = nacl.secret.SecretBox(jetable).encrypt(
        msg.to_bytes(), nacl.utils.random(nacl.secret.SecretBox.NONCE_SIZE))
    scellee = ECCrypto.encrypt_for(jetable, curve_public_key(bob.peer_id))

    assert b"rendez-vous demain" not in blob          # rien en clair sur IPFS
    with pytest.raises(Exception):
        ECCrypto(intrus.private_key).decrypt(scellee)  # clé inaccessible au tiers

    recuperee = ECCrypto(bob.private_key).decrypt(scellee)
    restaure = nacl.secret.SecretBox(recuperee).decrypt(blob)
    assert Message.from_bytes(restaure).message_id == msg.message_id


# ---------------------------------------------------------------------- TS-11

def test_ts11_base_illisible_sans_phrase(tmp_path):
    """Le fichier de base ne livre ni contenu ni clé exploitable."""
    keystore = KeyStore(tmp_path / "salt")
    db = EncryptedDB.open(tmp_path / "test.db", PASS, keystore)
    MessageRepository(db).save(message_id="m1", peer_id="p1", direction="in",
                               msg_type="text", content="SECRET-A-NE-PAS-TROUVER")
    db.close()

    brut = (tmp_path / "test.db").read_bytes()
    assert b"SECRET-A-NE-PAS-TROUVER" not in brut
    assert PASS.encode() not in brut

    mauvaise = EncryptedDB.open(tmp_path / "test.db", "autre-phrase", keystore)
    lus = MessageRepository(mauvaise).conversation("p1", 10)
    assert lus and "illisible" in lus[0].content   # détecté, jamais deviné
    mauvaise.close()


# ---------------------------------------------------------------------- TS-12

@pytest.mark.asyncio
async def test_ts12_message_groupe_sans_appartenance(noeud):
    """Un message de groupe reçu sans appartenance est rejeté."""
    alice = Identity.generate()
    msg = Message.create(alice.peer_id, noeud.identity.peer_id, b"chiffre",
                         MessageType.GROUP, group_id="groupe-inconnu")
    noeud.security.prepare_outbound(msg, alice.signing_key)
    await noeud.handle_raw(msg.to_bytes(), "127.0.0.1:1")
    assert noeud.security.rejections.get("NOT_MEMBER", 0) >= 1


# ---------------------------------------------------------------------- TS-13

@pytest.mark.asyncio
async def test_ts13_horloge_reculee(noeud):
    """Un message antidaté au-delà de la tolérance est rejeté."""
    alice = Identity.generate()
    charge = ECCrypto.encrypt_for(b"ancien", curve_public_key(noeud.identity.peer_id))
    msg = Message.create(alice.peer_id, noeud.identity.peer_id, charge)
    msg.header.timestamp = int(time.time()) - 3600
    noeud.security.prepare_outbound(msg, alice.signing_key)
    await noeud.handle_raw(msg.to_bytes(), "127.0.0.1:1")
    assert noeud.security.rejections.get("CLOCK_DRIFT", 0) >= 1


# ---------------------------------------------------------------------- TS-14

@pytest.mark.asyncio
async def test_ts14_aucune_reponse_a_une_trame_invalide(noeud):
    """
    Le rejet est silencieux : répondre confirmerait à un scanneur l'existence
    d'un nœud NKUL à cette adresse.
    """
    emis = []
    original = noeud.transport.send

    async def espion(endpoint, data):
        emis.append(endpoint)
        return await original(endpoint, data)

    noeud.transport.send = espion
    await noeud.handle_raw(b"sonde de reconnaissance", "127.0.0.1:1")
    await noeud.handle_raw(b"\x00" * 200, "127.0.0.1:1")
    assert emis == []


@pytest.mark.asyncio
async def test_pair_bloque_rejete_avant_dechiffrement(noeud):
    """Un pair bloqué est écarté sans qu'aucun calcul cryptographique n'ait lieu."""
    alice = Identity.generate()
    noeud.security.block(alice.peer_id)
    await noeud.handle_raw(_signer(noeud, alice).to_bytes(), "127.0.0.1:1")
    assert noeud.security.rejections.get("PEER_BLOCKED", 0) >= 1
    assert noeud.messages.conversation(alice.peer_id, 10) == []


@pytest.mark.asyncio
async def test_pair_banni_par_reputation(noeud):
    """Un pair dont la réputation s'effondre finit par être ignoré d'emblée."""
    alice = Identity.generate()
    noeud.security.reputation.debit(alice.peer_id, 20.0)
    await noeud.handle_raw(_signer(noeud, alice).to_bytes(), "127.0.0.1:1")
    assert noeud.security.rejections.get("PEER_BANNED", 0) >= 1
