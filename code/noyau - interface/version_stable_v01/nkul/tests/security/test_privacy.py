"""
tests/security/test_privacy.py — Corrections de confidentialité.

Cinq fuites de métadonnées avaient été identifiées après l'écriture du noyau.
Ces tests vérifient qu'elles sont bien colmatées, et servent de non-régression :
chacune peut réapparaître à la faveur d'une modification innocente.

    pytest tests/security/test_privacy.py -v
"""

from __future__ import annotations

import sys
import time
from pathlib import Path

import cbor2
import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from nkul.core.crypto.identity import Identity, verify_signature
from nkul.core.crypto.keystore import KeyStore
from nkul.core.kernel import ConfigManager, Kernel
from nkul.core.network.discovery import (
    MAGIC, PeerDiscovery, VISIBILITY_ANNOUNCE, VISIBILITY_LISTEN, VISIBILITY_OFF,
    _BroadcastProtocol,
)
from nkul.core.network.registry import PeerRegistry
from nkul.services.rendezvous import (
    inbox_key, own_inbox_keys, rendezvous_topic, shared_secret,
)

PASS = "phrase-secrete-de-test"


def _discovery(identity, registry=None, visibility=VISIBILITY_ANNOUNCE):
    """Service de découverte isolé, sans réseau."""
    from nkul.core.network.dht import DHTService
    return PeerDiscovery(
        identity=identity,
        # « registry or PeerRegistry() » serait fautif : un registre vide était
        # falsy, ce qui en fabriquait silencieusement un second.
        registry=registry if registry is not None else PeerRegistry(),
        dht=DHTService(0), ipfs=None, visibility=visibility)


# =================================================== 1. annonces locales signées

def test_annonce_locale_est_signee():
    """L'annonce n'est plus un JSON en clair : elle porte une signature Ed25519."""
    alice = Identity.generate()
    payload = _discovery(alice)._payload()

    assert payload.startswith(MAGIC)
    envelope = cbor2.loads(payload[len(MAGIC):])
    assert set(envelope) == {"body", "sig"}
    body = cbor2.loads(envelope["body"])
    assert body["peer_id"] == alice.peer_id
    assert verify_signature(alice.peer_id, envelope["body"], envelope["sig"])


def test_annonce_usurpee_est_rejetee():
    """
    Un nœud du segment ne peut plus annoncer une adresse au nom d'un tiers.

    C'était la faille la plus directe : les annonces circulaient sans signature,
    et détourner le trafic destiné à un pair ne demandait qu'un datagramme.
    """
    alice, intrus = Identity.generate(), Identity.generate()
    body = cbor2.dumps({"peer_id": alice.peer_id, "port": 9468,
                        "ts": int(time.time())}, canonical=True)
    forgee = MAGIC + cbor2.dumps(
        {"body": body, "sig": intrus.sign(body)}, canonical=True)

    recues, rejets = [], []
    protocole = _BroadcastProtocol(lambda p, ip: recues.append(p),
                                   lambda: rejets.append(1))
    protocole.datagram_received(forgee, ("192.168.1.9", 37020))

    assert recues == []
    assert len(rejets) == 1


def test_annonce_rejouee_est_rejetee():
    """Une annonce capturée puis réémise n'est plus acceptée deux fois."""
    alice, bob = Identity.generate(), Identity.generate()
    registry = PeerRegistry()
    service = _discovery(bob, registry)

    annonce = {"peer_id": alice.peer_id, "port": 9468, "ts": int(time.time())}
    service._on_lan_announce(annonce, "192.168.1.10")
    assert alice.peer_id in registry

    avant = service.rejected_announces
    service._on_lan_announce(annonce, "192.168.1.99")   # rejeu, adresse différente
    assert service.rejected_announces > avant
    assert registry.get(alice.peer_id).endpoint == "192.168.1.10:9468"


def test_annonce_antidatee_est_rejetee():
    alice, bob = Identity.generate(), Identity.generate()
    service = _discovery(bob)
    service._on_lan_announce(
        {"peer_id": alice.peer_id, "port": 9468, "ts": int(time.time()) - 7200},
        "192.168.1.10")
    assert service.rejected_announces == 1


# ============================================= 2. visibilité locale maîtrisable

@pytest.mark.parametrize("mode,annonce_attendue", [
    (VISIBILITY_ANNOUNCE, True),
    (VISIBILITY_LISTEN, False),
    (VISIBILITY_OFF, False),
])
def test_visibilite_gouverne_la_diffusion(mode, annonce_attendue):
    """En mode « listen » ou « off », le nœud ne se signale plus."""
    service = _discovery(Identity.generate(), visibility=mode)

    class _Faux:
        def __init__(self):
            self.envois = 0

        def sendto(self, *args):
            self.envois += 1

    service._udp_transport = _Faux()
    service.broadcast_once()
    assert (service._udp_transport.envois > 0) is annonce_attendue


def test_mode_listen_recoit_toujours():
    """Écouter sans se signaler reste utile : les autres restent découvrables."""
    alice, bob = Identity.generate(), Identity.generate()
    registry = PeerRegistry()
    service = _discovery(bob, registry, visibility=VISIBILITY_LISTEN)
    service._on_lan_announce(
        {"peer_id": alice.peer_id, "port": 9468, "ts": int(time.time())},
        "192.168.1.10")
    assert alice.peer_id in registry


# ================================== 3. rendez-vous IPFS propre à chaque paire

def test_sujet_de_rendezvous_non_devinable():
    """
    Un sujet unique et connu de tous exposerait chaque utilisateur à quiconque
    s'y abonnerait. La non-régression porte sur les deux nomenclatures : celle
    d'avant le renommage et celle d'aujourd'hui.

    Un sujet dérivé du secret partagé ne peut être calculé que par les deux
    correspondants concernés.
    """
    alice, bob, observateur = Identity.generate(), Identity.generate(), Identity.generate()

    assert rendezvous_topic(alice, bob.peer_id) == rendezvous_topic(bob, alice.peer_id)
    assert rendezvous_topic(alice, bob.peer_id) != rendezvous_topic(alice, observateur.peer_id)

    # L'observateur connaît les deux identifiants publics et ne peut rien en tirer.
    tiers = {rendezvous_topic(observateur, alice.peer_id),
             rendezvous_topic(observateur, bob.peer_id)}
    assert rendezvous_topic(alice, bob.peer_id) not in tiers


def test_sujet_global_supprime():
    """Non-régression : plus aucune référence au sujet unique."""
    racine = Path(__file__).resolve().parents[2] / "nkul"
    fautifs = [f.name for f in racine.rglob("*.py")
               if any(motif in f.read_text(encoding="utf-8")
                      for motif in ("p2pchat/peers", "nkul/peers"))]
    assert not fautifs, f"sujet global encore référencé dans {fautifs}"


def test_abonnement_ipfs_implemente():
    """L'annonce publiait sans que rien ne soit jamais lu en retour."""
    from nkul.core.storage.offline import IPFSStorage
    assert hasattr(IPFSStorage, "pubsub_collect")
    assert hasattr(PeerDiscovery, "collect_rendezvous")


def test_annonce_de_rendezvous_verifiee():
    """Une annonce de rendez-vous signée par un tiers est écartée."""
    alice, bob, intrus = Identity.generate(), Identity.generate(), Identity.generate()
    service = _discovery(bob)

    body = cbor2.dumps({"peer_id": alice.peer_id, "endpoint": "10.0.0.5:9468",
                        "ts": int(time.time())}, canonical=True)
    forgee = cbor2.dumps({"body": body, "sig": intrus.sign(body)}, canonical=True)
    assert not service._absorb_rendezvous(forgee, alice.peer_id)

    valide = cbor2.dumps({"body": body, "sig": alice.sign(body)}, canonical=True)
    assert service._absorb_rendezvous(valide, alice.peer_id)
    # Une annonce authentique mais attribuée au mauvais pair est refusée.
    assert not service._absorb_rendezvous(valide, intrus.peer_id)


# ================================================ 4. boîtes hors-ligne masquées

def test_boite_non_sondable():
    """
    La clé `inbox:<identifiant>` permettait de sonder n'importe qui.

    Un identifiant étant public, il suffisait d'interroger le DHT pour savoir si
    telle personne avait du courrier en attente, et combien.
    """
    alice, bob, observateur = Identity.generate(), Identity.generate(), Identity.generate()
    depot = inbox_key(alice, bob.peer_id)

    assert bob.peer_id not in depot          # l'identifiant n'apparaît plus
    assert alice.peer_id not in depot

    # Bob retrouve la boîte, l'observateur non.
    assert own_inbox_keys(bob, [alice.peer_id]).get(depot) == alice.peer_id
    assert depot not in own_inbox_keys(observateur, [alice.peer_id, bob.peer_id])


def test_sens_de_boite_distincts():
    """Les deux sens d'une conversation n'écrivent pas dans la même boîte."""
    alice, bob = Identity.generate(), Identity.generate()
    assert inbox_key(alice, bob.peer_id) != inbox_key(bob, alice.peer_id)


def test_secret_partage_symetrique_et_prive():
    alice, bob, tiers = Identity.generate(), Identity.generate(), Identity.generate()
    assert shared_secret(alice, bob.peer_id) == shared_secret(bob, alice.peer_id)
    assert shared_secret(alice, bob.peer_id) != shared_secret(alice, tiers.peer_id)


def test_prefixe_inbox_public_supprime():
    """Non-régression : plus de clé DHT construite sur l'identifiant en clair."""
    dht = (Path(__file__).resolve().parents[2]
           / "nkul/core/network/dht.py").read_text(encoding="utf-8")
    for motif in ("p2pchat:inbox:", "nkul:inbox:"):
        assert motif not in dht


# ================================================== 5. rotation de l'identité

@pytest.mark.asyncio
async def test_rotation_identite(tmp_path):
    """
    L'identifiant était un pseudonyme permanent : une corrélation réussie
    suivait l'utilisateur indéfiniment. La rotation existe désormais réellement.
    """
    config = ConfigManager({
        "network": {"dht_port": 18950, "transport_port": 19950,
                    "transport_host": "127.0.0.1", "enable_dht": False,
                    "enable_lan_discovery": False, "enable_ipfs_discovery": False,
                    "keepalive_interval": 3600, "stun_servers": []},
        "ipfs": {"enabled": False}, "security": {"pow_difficulty": 1},
    })
    kernel = Kernel(config, tmp_path / "noeud")
    await kernel.boot(PASS)

    contact = Identity.generate()
    peer = kernel.registry.add(contact.peer_id, endpoint="127.0.0.1:1", source="manuel")
    peer.authenticated = True
    kernel.messages.save(message_id="m1", peer_id=contact.peer_id, direction="in",
                         msg_type="text", content="message antérieur")

    ancien = kernel.identity.peer_id
    resultat = kernel.rotate_identity(PASS)

    assert resultat["ancien"] == ancien
    assert resultat["nouveau"] != ancien
    assert kernel.identity.peer_id == resultat["nouveau"]

    # Les composants portant l'identité ont bien été rebranchés.
    assert kernel.validator.local_peer_id == resultat["nouveau"]
    assert kernel.groups.identity.peer_id == resultat["nouveau"]
    assert kernel.handshake.identity.peer_id == resultat["nouveau"]
    assert kernel.offline.identity.peer_id == resultat["nouveau"]

    # L'authentification portait sur l'ancienne clé : elle est invalidée.
    assert not kernel.registry.get(contact.peer_id).authenticated

    # L'historique dépend de la phrase secrète, pas de l'identité : il survit.
    assert kernel.messages.conversation(contact.peer_id, 10)[0].content == "message antérieur"

    # L'ancienne clé est archivée, pas détruite.
    archives = list((tmp_path / "noeud").glob("identity.key.old-*"))
    assert len(archives) == 1

    await kernel.shutdown()


@pytest.mark.asyncio
async def test_identite_rechargee_apres_rotation(tmp_path):
    """Après redémarrage, c'est bien la nouvelle identité qui est chargée."""
    config = ConfigManager({
        "network": {"dht_port": 18951, "transport_port": 19951,
                    "transport_host": "127.0.0.1", "enable_dht": False,
                    "enable_lan_discovery": False, "enable_ipfs_discovery": False,
                    "keepalive_interval": 3600, "stun_servers": []},
        "ipfs": {"enabled": False}, "security": {"pow_difficulty": 1},
    })
    kernel = Kernel(config, tmp_path / "noeud")
    await kernel.boot(PASS)
    nouveau = kernel.rotate_identity(PASS)["nouveau"]
    await kernel.shutdown()

    keystore = KeyStore(tmp_path / "noeud" / "keystore.salt")
    rechargee, creee = Identity.load_or_create(
        tmp_path / "noeud" / "identity.key", PASS, keystore)
    assert not creee
    assert rechargee.peer_id == nouveau


def test_un_nom_ne_designe_qu_un_correspondant():
    """
    Deux correspondants ne peuvent pas porter le même nom court.

    Sur un carnet de quelques contacts, deux homonymes sont improbables ; sur un
    réseau d'un million de nœuds, ils sont certains. Un message confidentiel
    adressé au mauvais « bob » est une faute qu'aucun chiffrement ne rattrape :
    la réattribution retire donc le nom au précédent, et le signale.
    """
    from nkul.core.crypto.identity import Identity
    from nkul.core.network.registry import PeerRegistry

    registre = PeerRegistry()
    premier, second = Identity.generate(), Identity.generate()
    for identite in (premier, second):
        registre.add(identite.peer_id, endpoint="127.0.0.1:1", source="manuel")

    assert registre.alias_libre("bob")
    assert registre.set_alias(premier.peer_id, "bob") == []
    assert not registre.alias_libre("bob")

    depossedes = registre.set_alias(second.peer_id, "bob")
    assert depossedes == [premier.peer_id], \
        "la réattribution doit signaler qui perd le nom"
    assert registre.get(premier.peer_id).alias is None
    assert registre.resolve("bob").peer_id == second.peer_id


def test_reference_ambigue_ne_designe_personne():
    """
    Un préfixe partagé ne doit jamais désigner arbitrairement un pair.

    Les préfixes de moins de six caractères sont refusés d'emblée : quatre
    caractères hexadécimaux ne font que seize bits, et sur un réseau d'un
    million de nœuds des milliers de correspondants les partageraient.
    """
    from nkul.core.network.registry import PeerRegistry

    registre = PeerRegistry()
    for suffixe in ("aa", "ab"):
        registre.add("cafedec" + suffixe + "0" * 55, endpoint="127.0.0.1:1",
                     source="manuel")

    assert registre.ambiguous("cafedec"), "le préfixe commun doit être ambigu"
    assert registre.resolve("cafedec") is None, \
        "une référence ambiguë ne doit désigner personne"
    assert len(registre.candidates("cafedec")) == 2
    assert registre.resolve("cafedecaa") is not None

    # Un préfixe trop court ne désigne personne, même sans homonyme.
    assert registre.candidates("cafe") == []


# ==================================================== M-06 : expéditeur scellé

def test_enveloppe_ne_livre_aucune_identite():
    """
    Une enveloppe captée ne doit révéler ni qui écrit, ni à qui, ni quoi.

    L'enveloppe portait auparavant `snd`, `rcp` et `typ` en clair. Le contenu
    était protégé, mais un observateur d'une liaison directe — ou le dernier
    relais d'un circuit en oignon — dressait le graphe complet des
    communications sans déchiffrer une seule charge.
    """
    import cbor2

    from nkul.core.crypto.identity import Identity
    from nkul.core.protocol.message import Message, MessageType

    alice, bob = Identity.generate(), Identity.generate()
    message = Message.create(alice.peer_id, bob.peer_id, b"charge chiffree",
                             MessageType.FILE)
    brut = message.sign(alice.signing_key).to_bytes()

    assert alice.peer_id.encode() not in brut
    assert bob.peer_id.encode() not in brut
    assert b"file" not in brut

    # Seul subsiste ce qui sert à trier avant déchiffrement.
    public = cbor2.loads(cbor2.loads(brut)["h"])
    assert set(public) <= {"v", "mid", "ts", "ttl", "pow"}


def test_seul_le_destinataire_ouvre_le_sceau():
    from nkul.core.crypto.identity import Identity
    from nkul.core.protocol.message import Message, ProtocolError

    alice, bob, eve = (Identity.generate() for _ in range(3))
    brut = Message.create(alice.peer_id, bob.peer_id,
                          b"charge").sign(alice.signing_key).to_bytes()

    assert Message.from_bytes(brut).unseal(
        bob.private_key).header.sender == alice.peer_id
    with pytest.raises(ProtocolError):
        Message.from_bytes(brut).unseal(eve.private_key)


def test_preuve_de_travail_verifiable_avant_ouverture():
    """
    Le tri anti-inondation doit précéder le déchiffrement.

    Si la preuve n'était vérifiable qu'après ouverture du sceau, un attaquant
    forcerait le nœud à déchiffrer chaque message avant de pouvoir le rejeter —
    l'inverse exact de ce que la preuve est censée obtenir.
    """
    from nkul.core.crypto.identity import Identity
    from nkul.core.protocol.message import Message
    from nkul.core.security.manager import SecurityManager

    manager = SecurityManager(pow_difficulty=3)
    alice, bob = Identity.generate(), Identity.generate()
    message = Message.create(alice.peer_id, bob.peer_id, b"charge")
    manager.prepare_outbound(message, alice.signing_key)

    recu = Message.from_bytes(message.to_bytes())
    assert not recu.ouverte
    assert manager.check_public(recu) is None

    # Une preuve altérée est repérée sans rien ouvrir.
    recu.header.pow_nonce += 1
    assert manager.check_public(recu) == "BAD_POW"


def test_preuve_de_travail_liee_au_contenu():
    """Une preuve ne doit pas pouvoir être recyclée sur un autre message."""
    from nkul.core.crypto.identity import Identity
    from nkul.core.protocol.message import Message
    from nkul.core.security.manager import SecurityManager

    manager = SecurityManager(pow_difficulty=3)
    alice, bob = Identity.generate(), Identity.generate()

    premier = Message.create(alice.peer_id, bob.peer_id, b"un")
    manager.prepare_outbound(premier, alice.signing_key)

    second = Message.create(alice.peer_id, bob.peer_id, b"deux")
    second.sign(alice.signing_key).to_bytes()          # scelle sans résoudre
    second.header.pow_nonce = premier.header.pow_nonce  # preuve recyclée
    assert manager.check_public(second) == "BAD_POW"


def test_signature_ne_designe_plus_l_expediteur():
    """
    La signature a migré à l'intérieur du sceau.

    Laissée dehors, elle identifiait l'expéditeur aussi sûrement que son nom :
    il suffisait de l'essayer contre les clés publiques connues.
    """
    import cbor2

    from nkul.core.crypto.identity import Identity
    from nkul.core.protocol.message import Message

    alice, bob = Identity.generate(), Identity.generate()
    message = Message.create(alice.peer_id, bob.peer_id, b"charge")
    brut = message.sign(alice.signing_key).to_bytes()

    assert message.signature not in brut, "la signature ne doit pas être exposée"
    assert "sig" not in cbor2.loads(brut)
