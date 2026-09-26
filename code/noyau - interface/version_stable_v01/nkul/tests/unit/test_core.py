"""
tests/unit/test_core.py — Tests unitaires du socle (TU-01 à TU-20 du dossier).

    pytest tests/unit/ -v
"""

from __future__ import annotations

import sys
import time
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from nkul.core.crypto.ecc import DecryptionError, ECCrypto
from nkul.core.crypto.identity import (
    Identity, IdentityError, curve_public_key, fingerprint_of, verify_signature,
)
from nkul.core.crypto.keystore import KeyStore, KeyStoreError, derive_key, seal, unseal
from nkul.core.crypto.session import SessionManager
from nkul.core.protocol.groups import GroupError, GroupManager
from nkul.core.protocol.handshake import Handshake, HandshakeError
from nkul.core.protocol.message import Message, MessageType, ProtocolError
from nkul.core.protocol.validator import MessageValidator
from nkul.core.security.manager import (
    ProofOfWork, RateLimiter, ReplayCache, ReputationManager, SecurityManager,
)
from nkul.core.storage.database import EncryptedDB
from nkul.core.storage.repositories import MessageRepository

PASS = "phrase-secrete-de-test"


# ------------------------------------------------------------------ identité

def test_tu01_identite_persistee_et_rechargee(tmp_path):
    """L'identité rechargée avec la bonne phrase est identique à l'originale."""
    keystore = KeyStore(tmp_path / "salt")
    original, created = Identity.load_or_create(tmp_path / "id.key", PASS, keystore)
    assert created
    rechargee, created2 = Identity.load_or_create(tmp_path / "id.key", PASS, keystore)
    assert not created2
    assert original.peer_id == rechargee.peer_id


def test_tu02_phrase_incorrecte_refusee(tmp_path):
    """Une phrase erronée lève une erreur sans jamais exposer de clé."""
    keystore = KeyStore(tmp_path / "salt")
    Identity.load_or_create(tmp_path / "id.key", PASS, keystore)
    with pytest.raises(IdentityError):
        Identity.load_or_create(tmp_path / "id.key", "mauvaise-phrase", keystore)


def test_cle_privee_absente_du_fichier(tmp_path):
    """Le fichier d'identité ne contient la clé sous aucune forme lisible."""
    keystore = KeyStore(tmp_path / "salt")
    identity, _ = Identity.load_or_create(tmp_path / "id.key", PASS, keystore)
    blob = (tmp_path / "id.key").read_bytes()
    assert bytes(identity.signing_key) not in blob
    assert bytes.fromhex(identity.peer_id) not in blob


def test_empreinte_stable_et_lisible():
    identity = Identity.generate()
    groupes = identity.fingerprint.split()
    assert len(groupes) == 8 and all(len(g) == 4 for g in groupes)
    assert identity.fingerprint == fingerprint_of(identity.peer_id)


def test_derivation_deterministe_et_salee():
    sel = b"0123456789abcdef"
    assert derive_key(PASS, sel) == derive_key(PASS, sel)
    assert derive_key(PASS, sel) != derive_key(PASS, b"fedcba9876543210")
    with pytest.raises(KeyStoreError):
        derive_key("", sel)


def test_scellement_detecte_alteration():
    cle = derive_key(PASS, b"0123456789abcdef")
    blob = bytearray(seal(b"secret", cle))
    assert unseal(bytes(blob), cle) == b"secret"
    blob[-1] ^= 0x01
    with pytest.raises(KeyStoreError):
        unseal(bytes(blob), cle)


# --------------------------------------------------------------- chiffrement

def test_tu03_chiffrement_aller_retour():
    bob = Identity.generate()
    clair = b"x" * 1024
    chiffre = ECCrypto.encrypt_for(clair, curve_public_key(bob.peer_id))
    assert ECCrypto(bob.private_key).decrypt(chiffre) == clair


def test_tu04_alteration_du_chiffre_detectee():
    bob = Identity.generate()
    chiffre = bytearray(ECCrypto.encrypt_for(b"message", curve_public_key(bob.peer_id)))
    chiffre[20] ^= 0xFF
    with pytest.raises(DecryptionError):
        ECCrypto(bob.private_key).decrypt(bytes(chiffre))


def test_chiffrement_non_deterministe():
    """Deux chiffrements du même texte ne sont pas corrélables."""
    bob = Identity.generate()
    cle = curve_public_key(bob.peer_id)
    assert ECCrypto.encrypt_for(b"idem", cle) != ECCrypto.encrypt_for(b"idem", cle)


def test_tu05_rotation_change_les_cles():
    manager = SessionManager()
    avant = manager.get_or_create("pair").ecc.public_bytes
    assert manager.rotate() == 1
    assert manager.get_or_create("pair").ecc.public_bytes != avant


def test_session_expiree_est_remplacee():
    manager = SessionManager(rotation_period=1)
    session = manager.get_or_create("pair")
    session.created_at = time.time() - 10
    assert manager.get("pair") is None


# ------------------------------------------------------------------ protocole

def _enveloppe(expediteur, destinataire, texte=b"bonjour", difficulte=1):
    charge = ECCrypto.encrypt_for(texte, curve_public_key(destinataire.peer_id))
    msg = Message.create(expediteur.peer_id, destinataire.peer_id, charge)
    msg.header.pow_nonce = ProofOfWork(difficulte).solve(msg.digest_source())
    return msg.sign(expediteur.signing_key)


def test_tu06_encodage_decodage_complet():
    """
    L'aller-retour restitue l'enveloppe — mais seulement au destinataire.

    L'identifiant et l'horodatage restent publics : ils servent au contrôle
    anti-rejeu et à la fraîcheur, qui doivent précéder tout déchiffrement.
    """
    alice, bob = Identity.generate(), Identity.generate()
    msg = _enveloppe(alice, bob)
    brut = msg.to_bytes()

    public = Message.from_bytes(brut)
    assert public.message_id == msg.message_id
    assert public.header.sender == "", "l'expéditeur reste scellé"

    relu = _recevoir(brut, bob)
    assert relu.header.sender == alice.peer_id
    assert relu.header.recipient == bob.peer_id
    assert relu.payload == msg.payload

    # Un tiers ne lève pas le sceau, même en connaissant les deux identités.
    with pytest.raises(ProtocolError):
        Message.from_bytes(brut).unseal(Identity.generate().private_key)


def test_tu07_encodage_canonique_stable():
    """Deux encodages du même contenu sont binairement identiques."""
    alice, bob = Identity.generate(), Identity.generate()
    msg = _enveloppe(alice, bob)
    assert msg.body_bytes() == msg.body_bytes()
    assert msg.to_bytes() == msg.to_bytes()


def test_enveloppe_malformee_rejetee():
    for brut in (b"", b"\xff\xfe pas du cbor", b"\x00" * 50):
        with pytest.raises(ProtocolError):
            Message.from_bytes(brut)


def test_tu08_signature_tierce_rejetee():
    alice, bob, intrus = Identity.generate(), Identity.generate(), Identity.generate()
    charge = ECCrypto.encrypt_for(b"forge", curve_public_key(bob.peer_id))
    msg = Message.create(alice.peer_id, bob.peer_id, charge).sign(intrus.signing_key)
    validator = MessageValidator(ReplayCache(), bob.peer_id)
    resultat = validator.validate(_recevoir(msg.to_bytes(), bob))
    assert not resultat and resultat.code == "BAD_SIGNATURE"


def _recevoir(brut: bytes, destinataire) -> Message:
    """
    Décode une enveloppe et lève son sceau, comme le ferait le nœud.

    Depuis l'expéditeur scellé, une enveloppe décodée ne porte plus ni
    expéditeur ni type tant que le destinataire ne l'a pas ouverte : la valider
    sans cela n'aurait aucun sens, et le validateur le refuse explicitement.
    """
    return Message.from_bytes(brut).unseal(destinataire.private_key)


def test_enveloppe_scellee_refusee_sans_ouverture():
    """Non-régression : valider une enveloppe close doit être impossible."""
    alice, bob = Identity.generate(), Identity.generate()
    brut = _enveloppe(alice, bob).to_bytes()
    resultat = MessageValidator(ReplayCache(), bob.peer_id).validate(
        Message.from_bytes(brut))
    assert not resultat and resultat.code == "SEALED"


def test_enveloppe_ne_revele_ni_expediteur_ni_type():
    """
    Un observateur ne doit lire que ce qui sert à trier avant déchiffrement.

    L'enveloppe portait auparavant l'expéditeur, le destinataire et la nature du
    message en clair : de quoi dresser le graphe complet des communications sans
    déchiffrer une seule charge.
    """
    alice, bob = Identity.generate(), Identity.generate()
    brut = _enveloppe(alice, bob).to_bytes()

    assert alice.peer_id.encode() not in brut, "l'expéditeur ne doit pas figurer"
    assert bob.peer_id.encode() not in brut, "le destinataire ne doit pas figurer"
    assert b"text" not in brut, "la nature du message ne doit pas figurer"

    public = Message.from_bytes(brut)
    assert public.header.sender == ""
    assert not public.ouverte
    assert public.header.message_id and public.header.timestamp


def test_tu09_rejeu_detecte():
    alice, bob = Identity.generate(), Identity.generate()
    validator = MessageValidator(ReplayCache(), bob.peer_id)
    brut = _enveloppe(alice, bob).to_bytes()
    assert validator.validate(_recevoir(brut, bob))
    assert validator.validate(_recevoir(brut, bob)).code == "REPLAY"


def test_tu10_derive_horloge_rejetee():
    alice, bob = Identity.generate(), Identity.generate()
    charge = ECCrypto.encrypt_for(b"ancien", curve_public_key(bob.peer_id))
    msg = Message.create(alice.peer_id, bob.peer_id, charge)
    msg.header.timestamp = int(time.time()) - 900
    msg.sign(alice.signing_key)
    validator = MessageValidator(ReplayCache(), bob.peer_id)
    assert validator.validate(_recevoir(msg.to_bytes(), bob)).code == "CLOCK_DRIFT"


def test_mauvais_destinataire_rejete():
    alice, bob, carol = Identity.generate(), Identity.generate(), Identity.generate()
    msg = _enveloppe(alice, bob)
    validator = MessageValidator(ReplayCache(), carol.peer_id)
    assert validator.validate(_recevoir(msg.to_bytes(), bob)).code == "WRONG_RECIPIENT"


def test_tu20_handshake_mutuel():
    alice, bob = Identity.generate(), Identity.generate()
    ha, hb = Handshake(alice), Handshake(bob)
    ack = ha.finalize(hb.respond(ha.initiate(bob.peer_id)))
    assert hb.confirm(ack)


def test_handshake_preuve_forgee_rejetee():
    alice, bob, intrus = Identity.generate(), Identity.generate(), Identity.generate()
    ha, hb = Handshake(alice), Handshake(bob)
    defi = ha.initiate(bob.peer_id)
    reponse = hb.respond(defi)
    reponse.header.sender = intrus.peer_id  # preuve détournée vers une autre identité
    with pytest.raises(HandshakeError):
        ha.finalize(reponse)


# --------------------------------------------------------------------- groupes

def test_tu14_tu15_groupe_totem():
    alice, bob = Identity.generate(), Identity.generate()
    ga, gb = GroupManager(alice), GroupManager(bob)
    groupe = ga.create_group("baobab", "TotemPartageOralement")
    gb.accept_invite(ga.build_invite("baobab", bob.peer_id))

    with pytest.raises(GroupError):
        gb.join_group("baobab", "mauvais-totem")

    rejoint = gb.join_group("baobab", "TotemPartageOralement")
    assert rejoint.group_id == groupe.group_id
    _, chiffre = ga.encrypt_for_group("baobab", b"message de groupe")
    assert gb.decrypt_from_group(groupe.group_id, chiffre) == b"message de groupe"


def test_totem_trop_court_refuse():
    with pytest.raises(GroupError):
        GroupManager(Identity.generate()).create_group("g", "court")


def test_non_membre_ne_dechiffre_pas():
    alice, carol = Identity.generate(), Identity.generate()
    ga, gc = GroupManager(alice), GroupManager(carol)
    groupe = ga.create_group("baobab", "TotemPartageOralement")
    _, chiffre = ga.encrypt_for_group("baobab", b"secret")
    with pytest.raises(GroupError):
        gc.decrypt_from_group(groupe.group_id, chiffre)


# -------------------------------------------------------------------- sécurité

def test_tu11_preuve_de_travail():
    pow_engine = ProofOfWork(3)
    nonce = pow_engine.solve(b"charge")
    assert pow_engine.verify(b"charge", nonce)
    assert not pow_engine.verify(b"charge", nonce + 1)
    assert not pow_engine.verify(b"autre charge", nonce)


def test_tu12_quota_non_bloquant():
    """Le quota plafonne les acceptations sans jamais suspendre l'exécution."""
    limiter = RateLimiter(capacity=50, refill_rate=0.83)
    debut = time.monotonic()
    acceptes = sum(limiter.allow("pair") for _ in range(200))
    duree = time.monotonic() - debut
    assert acceptes <= 51
    assert duree < 0.2  # non-régression sur V-04


def test_quota_independant_par_pair():
    limiter = RateLimiter(capacity=5, refill_rate=0.1)
    for _ in range(5):
        limiter.allow("a")
    assert not limiter.allow("a")
    assert limiter.allow("b")


def test_tu13_cache_rejeu_borne():
    cache = ReplayCache(ttl=3600, max_entries=1000)
    for i in range(1500):
        cache.remember(f"id-{i}")
    assert len(cache) <= 1000       # non-régression sur V-09
    assert cache.seen("id-1499")
    assert not cache.seen("id-0")   # le plus ancien a été évincé


def test_reputation_et_bannissement():
    reputation = ReputationManager(ban_threshold=-10.0)
    assert not reputation.is_banned("pair")
    for _ in range(2):
        reputation.debit("pair", 5.0)
    assert reputation.is_banned("pair")
    assert "pair" in reputation.banned()


def test_manager_bloque_et_debloque():
    manager = SecurityManager(pow_difficulty=1)
    manager.block("pair")
    assert manager.unblock("pair")
    assert not manager.unblock("pair")


def test_taille_maximale_appliquee():
    manager = SecurityManager(max_message_size=100)
    assert manager.check_size(b"x" * 100)
    assert not manager.check_size(b"x" * 101)


# ------------------------------------------------------------------ stockage

def test_tu16_persistance_apres_reouverture(tmp_path):
    """Non-régression sur V-01 : la clé n'est plus régénérée à chaque ouverture."""
    keystore = KeyStore(tmp_path / "salt")
    db = EncryptedDB.open(tmp_path / "test.db", PASS, keystore)
    MessageRepository(db).save(message_id="m1", peer_id="p1", direction="in",
                               msg_type="text", content="message persistant")
    db.close()

    db2 = EncryptedDB.open(tmp_path / "test.db", PASS, keystore)
    messages = MessageRepository(db2).conversation("p1", 10)
    assert len(messages) == 1 and messages[0].content == "message persistant"
    db2.close()


def test_tu17_aucun_texte_clair_sur_disque(tmp_path):
    keystore = KeyStore(tmp_path / "salt")
    db = EncryptedDB.open(tmp_path / "test.db", PASS, keystore)
    MessageRepository(db).save(message_id="m1", peer_id="p1", direction="in",
                               msg_type="text", content="TEXTE-TRES-CONFIDENTIEL")
    db.close()
    contenu = (tmp_path / "test.db").read_bytes()
    assert b"TEXTE-TRES-CONFIDENTIEL" not in contenu


def test_message_duplique_ignore(tmp_path):
    keystore = KeyStore(tmp_path / "salt")
    db = EncryptedDB.open(tmp_path / "test.db", PASS, keystore)
    repo = MessageRepository(db)
    assert repo.save(message_id="m1", peer_id="p1", direction="in",
                     msg_type="text", content="premier")
    assert not repo.save(message_id="m1", peer_id="p1", direction="in",
                         msg_type="text", content="doublon")
    db.close()


def test_purge_par_anciennete(tmp_path):
    keystore = KeyStore(tmp_path / "salt")
    db = EncryptedDB.open(tmp_path / "test.db", PASS, keystore)
    repo = MessageRepository(db)
    ancien = int(time.time()) - 40 * 86400
    repo.save(message_id="vieux", peer_id="p1", direction="in", msg_type="text",
              content="ancien", timestamp=ancien)
    repo.save(message_id="recent", peer_id="p1", direction="in", msg_type="text",
              content="récent")
    assert repo.purge_older_than(30) == 1
    assert len(repo.conversation("p1", 10)) == 1
    db.close()


# ------------------------------------------------------------------- registre

def test_tu19_registre_de_commandes():
    from nkul.ui.console import CommandRegistry
    from nkul.ui.console.commands import ALL_COMMANDS

    registry = CommandRegistry()
    registry.register_all(ALL_COMMANDS)
    assert len(registry) >= 70
    assert registry.resolve("/m") is registry.resolve("/msg")
    assert registry.suggest("/mgs") == "/msg"
    assert all(c.summary and c.usage for c in registry.all())


def test_configuration_validee():
    from nkul.core.kernel import ConfigManager

    assert ConfigManager().validate() == []
    invalide = ConfigManager({"network": {"dht_port": 99999}})
    assert invalide.validate()
    conflit = ConfigManager({"network": {"dht_port": 9000, "transport_port": 9000}})
    assert any("différer" in e for e in conflit.validate())
