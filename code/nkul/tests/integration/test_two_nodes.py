"""
tests/integration/test_two_nodes.py — Scénario complet entre deux nœuds.

Couvre TI-01, TI-03, TI-04, TI-06 et TI-11 du plan de validation : découverte,
authentification mutuelle, échange chiffré, groupe tribal, file hors-ligne,
rotation de clés et persistance après redémarrage.

Exécution directe :  python tests/integration/test_two_nodes.py
"""

from __future__ import annotations

import asyncio
import shutil
import sys
import tempfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from nkul.core.kernel import ConfigManager, Kernel  # noqa: E402

PASS = "phrase-secrete-de-test"
_results: list[tuple[bool, str]] = []


def check(condition: bool, label: str) -> bool:
    _results.append((bool(condition), label))
    print(f"  {'✓' if condition else '✗'}  {label}")
    return bool(condition)


def make_kernel(directory: Path, dht_port: int, transport_port: int) -> Kernel:
    """Nœud de test : DHT et IPFS désactivés, preuve de travail allégée."""
    config = ConfigManager({
        "network": {
            "dht_port": dht_port,
            "transport_port": transport_port,
            "transport_host": "127.0.0.1",
            "enable_dht": False,
            "enable_lan_discovery": False,
            "enable_ipfs_discovery": False,
            "keepalive_interval": 3600,
            "stun_servers": [],
        },
        "ipfs": {"enabled": False},
        "security": {"pow_difficulty": 2},
        "ui": {"color": False},
    })
    return Kernel(config, directory)


async def scenario(workdir: Path) -> None:
    dir_a, dir_b = workdir / "alice", workdir / "bob"
    alice, bob = make_kernel(dir_a, 18468, 19468), make_kernel(dir_b, 18469, 19469)

    print("\n▸ Démarrage des deux nœuds")
    report_a = await alice.boot(PASS)
    report_b = await bob.boot(PASS)
    check(alice.running and bob.running, "les deux nœuds démarrent")
    check(report_a["identity_created"], "identité d'Alice créée et scellée")
    check(alice.identity.peer_id != bob.identity.peer_id, "identités distinctes")
    check(len(alice.identity.fingerprint.split()) == 8, "empreinte lisible en 8 groupes")

    # Découverte simulée : en conditions réelles, elle vient du LAN ou du DHT.
    alice.registry.add(bob.identity.peer_id, endpoint="127.0.0.1:19469", source="manuel")
    bob.registry.add(alice.identity.peer_id, endpoint="127.0.0.1:19468", source="manuel")
    alice.registry.set_alias(bob.identity.peer_id, "bob")
    bob.registry.set_alias(alice.identity.peer_id, "alice")

    print("\n▸ Authentification mutuelle")
    await alice.connect("bob")
    await asyncio.sleep(1.5)
    peer_b = alice.registry.resolve("bob")
    peer_a = bob.registry.resolve("alice")
    check(peer_b.authenticated, "Alice a authentifié Bob")
    check(peer_a is not None and peer_a.authenticated, "Bob a authentifié Alice")

    print("\n▸ Message privé chiffré")
    result = await alice.send_text("bob", "Bonjour Bob, on se voit demain ?")
    await asyncio.sleep(1.0)
    check(result["delivered"], "message remis en direct")
    received = bob.messages.conversation(alice.identity.peer_id, 10)
    check(any(m.content == "Bonjour Bob, on se voit demain ?" and m.direction == "in"
              for m in received), "Bob a déchiffré le message")

    reply = await bob.send_text("alice", "Oui, 10 h au même endroit.")
    await asyncio.sleep(1.0)
    check(reply["delivered"], "réponse remise")
    check(any(m.content == "Oui, 10 h au même endroit." for m in
              alice.messages.conversation(bob.identity.peer_id, 10)),
          "Alice a déchiffré la réponse")

    print("\n▸ Confidentialité au repos")
    raw = (dir_b / "nkul.db").read_bytes()
    check(b"Bonjour Bob" not in raw, "aucun texte clair dans la base de Bob")
    check(b"10 h au" not in raw, "aucun texte clair du message sortant")
    identity_blob = (dir_a / "identity.key").read_bytes()
    check(bytes.fromhex(alice.identity.peer_id) not in identity_blob,
          "clé privée non déductible du fichier d'identité")

    print("\n▸ Groupe tribal à totem")
    group = alice.groups.create_group("baobab", "TotemPartageOralement")
    alice.groups_repo.save(group)
    invite = alice.groups.build_invite("baobab", bob.identity.peer_id)
    alice.security.prepare_outbound(invite, alice.identity.signing_key)
    await alice.transport.send("127.0.0.1:19469", invite.to_bytes())
    await asyncio.sleep(0.8)

    refused = False
    try:
        bob.groups.join_group("baobab", "mauvais-totem")
    except Exception:
        refused = True
    check(refused, "un totem incorrect refuse l'adhésion")

    joined = bob.groups.join_group("baobab", "TotemPartageOralement")
    bob.groups_repo.save(joined)
    check(joined.group_id == group.group_id, "Bob rejoint le groupe avec le bon totem")

    alice.groups.get("baobab").add_member(bob.identity.peer_id)
    diffusion = await alice.send_group("baobab", "Réunion confirmée demain 10 h.")
    await asyncio.sleep(1.0)
    check(diffusion["delivered"] >= 1, "diffusion émise vers les membres")
    check(any("Réunion confirmée" in m.content for m in
              bob.messages.group_history(group.group_id, 10)),
          "Bob a déchiffré le message de groupe")

    print("\n▸ Résistance aux abus")
    from nkul.core.crypto.identity import Identity, curve_public_key
    from nkul.core.crypto.ecc import ECCrypto
    from nkul.core.protocol.message import Message, MessageType

    intruder = Identity.generate()
    payload = ECCrypto.encrypt_for(b"message forge", curve_public_key(bob.identity.peer_id))
    forged = Message.create(alice.identity.peer_id, bob.identity.peer_id,
                            payload, MessageType.TEXT)
    bob.security.prepare_outbound(forged, intruder.signing_key)  # signé par un tiers
    before = bob.stats["rejetés"]
    await bob.handle_raw(forged.to_bytes(), "127.0.0.1:19468")
    check(bob.stats["rejetés"] > before, "usurpation d'identité rejetée")
    check(bob.security.rejections.get("BAD_SIGNATURE", 0) >= 1, "rejet codé BAD_SIGNATURE")

    legit = Message.create(alice.identity.peer_id, bob.identity.peer_id,
                           ECCrypto.encrypt_for(b"rejeu", curve_public_key(bob.identity.peer_id)),
                           MessageType.TEXT)
    bob.security.prepare_outbound(legit, alice.identity.signing_key)
    frame = legit.to_bytes()
    await bob.handle_raw(frame, "127.0.0.1:19468")
    await asyncio.sleep(0.3)
    replays = bob.security.rejections.get("REPLAY", 0)
    await bob.handle_raw(frame, "127.0.0.1:19468")
    check(bob.security.rejections.get("REPLAY", 0) > replays, "rejeu détecté et rejeté")

    oversized = b"\x00" * (bob.security.max_message_size + 1)
    before = bob.stats["rejetés"]
    await bob.handle_raw(oversized, "127.0.0.1:19468")
    check(bob.security.rejections.get("SIZE_EXCEEDED", 0) >= 1, "trame surdimensionnée rejetée")

    await bob.handle_raw(b"\xff\xfe ceci n'est pas du CBOR", "127.0.0.1:19468")
    check(bob.security.rejections.get("MALFORMED", 0) >= 1, "trame malformée rejetée")
    check(bob.running, "le nœud reste opérationnel après les attaques")

    print("\n▸ Quota de débit non bloquant")
    import time as _t
    start = _t.monotonic()
    allowed = sum(bob.security.limiter.allow("pair-de-charge") for _ in range(200))
    elapsed = _t.monotonic() - start
    check(allowed <= bob.security.limiter.capacity + 2, "le quota plafonne les acceptations")
    check(elapsed < 0.5, f"aucun blocage de la boucle ({elapsed * 1000:.0f} ms pour 200 appels)")

    print("\n▸ Rotation des clés de session")
    session_before = alice.sessions.get_or_create(bob.identity.peer_id)
    key_before = session_before.ecc.public_bytes
    rotated = alice.rotate_keys()
    key_after = alice.sessions.get_or_create(bob.identity.peer_id).ecc.public_bytes
    check(rotated >= 1 and key_before != key_after, "les clés de session sont renouvelées")
    post = await alice.send_text("bob", "Message après rotation.")
    await asyncio.sleep(0.8)
    check(post["delivered"], "la conversation se poursuit après rotation")

    print("\n▸ File hors-ligne")
    carol = Identity.generate()
    alice.registry.add(carol.peer_id, endpoint="127.0.0.1:19999", source="manuel")
    alice.registry.set_alias(carol.peer_id, "carol")
    offline = await alice.send_text("carol", "Message pour un pair hors-ligne.")
    check(not offline["delivered"], "pair injoignable détecté")
    check(alice.offline.count() >= 1, "message conservé dans la file")

    refused_invalid = False
    try:
        alice.registry.add("ff" * 32, endpoint="127.0.0.1:19999", source="manuel")
        await alice.send_text("ff" * 32, "clé publique invalide")
    except Exception:
        refused_invalid = True
    check(refused_invalid, "une clé publique invalide est refusée proprement")

    print("\n▸ Persistance après redémarrage")
    await alice.shutdown()
    await bob.shutdown()
    await asyncio.sleep(0.4)

    revived = make_kernel(dir_a, 18470, 19470)
    await revived.boot(PASS)
    check(revived.identity.peer_id == alice.identity.peer_id, "identité rechargée à l'identique")
    history = revived.messages.conversation(bob.identity.peer_id, 20)
    check(any("Bonjour Bob" in m.content for m in history),
          "historique relu après redémarrage (non-régression V-01)")
    check(revived.registry.resolve("bob") is not None, "contacts restaurés")
    check(revived.groups.get("baobab") is not None, "groupes et clés restaurés")

    wrong = make_kernel(workdir / "alice2", 18471, 19471)
    shutil.copytree(dir_a, workdir / "alice2", dirs_exist_ok=True)
    refused = False
    try:
        await wrong.boot("mauvaise-phrase-secrete")
    except Exception:
        refused = True
    check(refused, "une phrase secrète erronée refuse le démarrage")

    await revived.shutdown()


# ------------------------------------------------------------------ pytest

try:
    import pytest

    @pytest.mark.asyncio
    async def test_scenario_deux_noeuds(tmp_path):
        """Expose le scénario ci-dessus à pytest (BNF-11 : couverture)."""
        _results.clear()
        await scenario(tmp_path)
        echecs = [libelle for ok, libelle in _results if not ok]
        assert not echecs, "vérifications en échec : " + " ; ".join(echecs)
except ImportError:  # pytest absent : le fichier reste exécutable directement
    pass


async def main() -> int:
    workdir = Path(tempfile.mkdtemp(prefix="nkul-test-"))
    print("═" * 68)
    print("  NKUL — test d'intégration à deux nœuds")
    print("═" * 68)
    try:
        await scenario(workdir)
    finally:
        shutil.rmtree(workdir, ignore_errors=True)

    passed = sum(1 for ok, _ in _results if ok)
    total = len(_results)
    print("\n" + "═" * 68)
    print(f"  {passed} / {total} vérifications réussies")
    if passed < total:
        print("\n  Échecs :")
        for ok, label in _results:
            if not ok:
                print(f"    ✗ {label}")
    print("═" * 68)
    return 0 if passed == total else 1


if __name__ == "__main__":
    sys.exit(asyncio.run(main()))


@pytest.mark.asyncio
async def test_confidentialite_persistante_de_bout_en_bout(tmp_path):
    """
    Une clé d'identité compromise ne doit pas ouvrir la correspondance passée.

    C'était l'écart le plus grave avec Signal : chaque message était scellé vers
    la clé X25519 statique du destinataire, si bien que la révélation de cette
    clé — saisie, contrainte, compromission — livrait d'un coup tous les
    messages antérieurs qu'un adversaire aurait pris soin de capturer.
    """
    from nkul.core.crypto.ecc import DecryptionError, ECCrypto
    from nkul.core.protocol.message import Message

    config_a = ConfigManager({
        "network": {"dht_port": 18950, "transport_port": 19950,
                    "transport_host": "127.0.0.1", "enable_dht": False,
                    "enable_lan_discovery": False, "enable_ipfs_discovery": False,
                    "keepalive_interval": 3600, "stun_servers": []},
        "ipfs": {"enabled": False}, "security": {"pow_difficulty": 1}})
    config_b = ConfigManager({
        "network": {"dht_port": 18952, "transport_port": 19952,
                    "transport_host": "127.0.0.1", "enable_dht": False,
                    "enable_lan_discovery": False, "enable_ipfs_discovery": False,
                    "keepalive_interval": 3600, "stun_servers": []},
        "ipfs": {"enabled": False}, "security": {"pow_difficulty": 1}})

    alice = Kernel(config_a, tmp_path / "alice")
    bob = Kernel(config_b, tmp_path / "bob")
    await alice.boot(PASS)
    await bob.boot(PASS)
    for source, cible, nom in ((alice, bob, "bob"), (bob, alice, "alice")):
        pair = source.registry.add(cible.identity.peer_id,
                                   endpoint=f"127.0.0.1:{cible.transport.port}",
                                   source="manuel")
        pair.authenticated = pair.trusted = True
        source.registry.set_alias(cible.identity.peer_id, nom)

    # Un adversaire capture les trames sur le réseau.
    capturees = []
    envoi_reel = alice.transport.send

    async def espionner(endpoint, donnees):
        capturees.append(donnees)
        return await envoi_reel(endpoint, donnees)

    alice.transport.send = espionner

    for index in range(3):
        await alice.send_text("bob", f"message confidentiel {index}")
        await asyncio.sleep(0.4)

    recus = bob.messages.conversation(alice.identity.peer_id, 10)
    assert len([m for m in recus if "confidentiel" in m.content]) == 3

    # L'adversaire obtient ensuite la clé privée de Bob et rejoue ses captures.
    cle_volee = bob.identity.private_key
    ouverts = 0
    for brut in capturees:
        try:
            message = Message.from_bytes(brut)
        except Exception:
            continue
        try:
            ECCrypto(cle_volee).decrypt(message.payload)
            ouverts += 1
        except (DecryptionError, Exception):
            continue

    assert ouverts == 0, (
        f"{ouverts} message(s) déchiffré(s) avec la seule clé d'identité : "
        "la confidentialité persistante n'est pas assurée")

    # Les sessions sont bien établies de part et d'autre.
    assert alice.ratchets.session(bob.identity.peer_id) is not None
    assert bob.ratchets.session(alice.identity.peer_id) is not None

    await alice.shutdown()
    await bob.shutdown()


@pytest.mark.asyncio
async def test_sessions_restaurees_au_redemarrage(tmp_path):
    """La conversation doit se poursuivre après redémarrage des deux nœuds."""
    config = lambda port: ConfigManager({
        "network": {"dht_port": port, "transport_port": port + 1000,
                    "transport_host": "127.0.0.1", "enable_dht": False,
                    "enable_lan_discovery": False, "enable_ipfs_discovery": False,
                    "keepalive_interval": 3600, "stun_servers": []},
        "ipfs": {"enabled": False}, "security": {"pow_difficulty": 1}})

    alice = Kernel(config(18960), tmp_path / "alice")
    bob = Kernel(config(18962), tmp_path / "bob")
    await alice.boot(PASS)
    await bob.boot(PASS)
    for source, cible, nom in ((alice, bob, "bob"), (bob, alice, "alice")):
        pair = source.registry.add(cible.identity.peer_id,
                                   endpoint=f"127.0.0.1:{cible.transport.port}",
                                   source="manuel")
        pair.authenticated = pair.trusted = True
        source.registry.set_alias(cible.identity.peer_id, nom)

    await alice.send_text("bob", "avant redémarrage")
    await asyncio.sleep(0.5)
    await alice.shutdown()
    await bob.shutdown()

    alice2 = Kernel(config(18964), tmp_path / "alice")
    bob2 = Kernel(config(18966), tmp_path / "bob")
    rapport_a = await alice2.boot(PASS)
    await bob2.boot(PASS)
    assert rapport_a["ratchet_sessions"] >= 1, "la session doit être restaurée"

    for source, cible in ((alice2, bob2), (bob2, alice2)):
        pair = source.registry.get(cible.identity.peer_id)
        pair.endpoint = f"127.0.0.1:{cible.transport.port}"
        pair.authenticated = pair.trusted = True

    await alice2.send_text(bob2.identity.peer_id, "après redémarrage")
    await asyncio.sleep(0.6)
    recus = bob2.messages.conversation(alice2.identity.peer_id, 10)
    assert any("après redémarrage" in m.content for m in recus), \
        "la session restaurée doit permettre de poursuivre la conversation"

    await alice2.shutdown()
    await bob2.shutdown()


@pytest.mark.asyncio
async def test_observateur_ne_reconstitue_pas_le_graphe(tmp_path):
    """
    Le trafic capturé ne doit pas révéler qui parle à qui.

    C'était le dernier grand écart avec Signal : le contenu était protégé, les
    métadonnées ne l'étaient pas. Un observateur d'une liaison directe — ou le
    dernier relais d'un circuit en oignon — lisait l'expéditeur, le destinataire
    et la nature de chaque message.
    """
    import cbor2

    config = lambda port: ConfigManager({
        "network": {"dht_port": port, "transport_port": port + 1000,
                    "transport_host": "127.0.0.1", "enable_dht": False,
                    "enable_lan_discovery": False, "enable_ipfs_discovery": False,
                    "keepalive_interval": 3600, "stun_servers": []},
        "ipfs": {"enabled": False}, "security": {"pow_difficulty": 1}})

    alice = Kernel(config(18970), tmp_path / "alice")
    bob = Kernel(config(18972), tmp_path / "bob")
    await alice.boot(PASS)
    await bob.boot(PASS)
    for source, cible, nom in ((alice, bob, "bob"), (bob, alice, "alice")):
        pair = source.registry.add(cible.identity.peer_id,
                                   endpoint=f"127.0.0.1:{cible.transport.port}",
                                   source="manuel")
        pair.authenticated = pair.trusted = True
        source.registry.set_alias(cible.identity.peer_id, nom)

    capturees = []
    envoi_reel = alice.transport.send

    async def espionner(endpoint, donnees):
        capturees.append(donnees)
        return await envoi_reel(endpoint, donnees)

    alice.transport.send = espionner

    fichier = tmp_path / "releve.pdf"
    fichier.write_bytes(b"%PDF-" + b"0" * 4000)
    await alice.send_text("bob", "rendez-vous demain")
    await asyncio.sleep(0.4)
    await alice.send_file("bob", fichier)
    await asyncio.sleep(0.8)

    assert capturees, "des trames doivent avoir été capturées"

    for brut in capturees:
        assert alice.identity.peer_id.encode() not in brut
        assert bob.identity.peer_id.encode() not in brut
        for nature in (b"text", b"file", b"call_offer"):
            assert nature not in brut, f"la nature « {nature.decode()} » transparaît"

        enveloppe = cbor2.loads(brut)
        assert "seal" in enveloppe, "toute trame doit être scellée"
        public = cbor2.loads(enveloppe["h"])
        assert set(public) <= {"v", "mid", "ts", "ttl", "pow"}

    # Et les messages sont bien arrivés.
    recus = bob.messages.conversation(alice.identity.peer_id, 10)
    assert any("rendez-vous demain" in m.content for m in recus)

    await alice.shutdown()
    await bob.shutdown()


@pytest.mark.asyncio
async def test_authentification_apres_decouverte_unilaterale(tmp_path):
    """
    L'authentification doit aboutir même si le correspondant ne nous connaît pas.

    C'est le cas normal après une découverte : Alice trouve Bob et l'authentifie,
    mais Bob ne sait rien d'Alice. Il recevait bien la demande — et ne pouvait
    pas y répondre, faute d'adresse : l'origine d'une connexion entrante est un
    port éphémère sur lequel rien n'écoute.

    Symptômes observés : le bouton « Authentifier » restait affiché, l'initiateur
    pouvait écrire, et le correspondant ne pouvait pas répondre.
    """
    config = lambda port: ConfigManager({
        "network": {"dht_port": port, "transport_port": port + 1000,
                    "transport_host": "127.0.0.1", "enable_dht": False,
                    "enable_lan_discovery": False, "enable_ipfs_discovery": False,
                    "keepalive_interval": 3600, "stun_servers": []},
        "ipfs": {"enabled": False}, "security": {"pow_difficulty": 1}})

    alice = Kernel(config(18980), tmp_path / "alice")
    bob = Kernel(config(18982), tmp_path / "bob")
    await alice.boot(PASS)
    await bob.boot(PASS)

    # Seule Alice connaît Bob : elle vient de le découvrir.
    alice.registry.add(bob.identity.peer_id,
                       endpoint=f"127.0.0.1:{bob.transport.port}",
                       source="découvert")
    alice.registry.set_alias(bob.identity.peer_id, "bob")
    assert bob.registry.get(alice.identity.peer_id) is None

    await alice.connect("bob")
    await asyncio.sleep(1.5)

    cote_alice = alice.registry.resolve("bob")
    cote_bob = bob.registry.get(alice.identity.peer_id)
    assert cote_bob is not None, "Bob doit avoir enregistré Alice"
    assert cote_alice.authenticated, "Alice doit voir Bob authentifié"
    assert cote_bob.authenticated, "Bob doit voir Alice authentifiée"
    assert alice.link_state(cote_alice) == "connecté"
    assert bob.link_state(cote_bob) == "connecté"

    # L'adresse apprise est celle d'écoute, non le port éphémère de la connexion.
    assert cote_bob.endpoint == f"127.0.0.1:{alice.transport.port}"

    # Et l'échange fonctionne dans les deux sens.
    assert (await alice.send_text("bob", "de Alice"))["delivered"]
    await asyncio.sleep(0.4)
    assert (await bob.send_text(alice.identity.peer_id, "de Bob"))["delivered"]
    await asyncio.sleep(0.4)

    assert any("de Bob" in m.content
               for m in alice.messages.conversation(bob.identity.peer_id, 5))
    assert any("de Alice" in m.content
               for m in bob.messages.conversation(alice.identity.peer_id, 5))

    await alice.shutdown()
    await bob.shutdown()


@pytest.mark.asyncio
async def test_adresse_annoncee_reste_scellee(tmp_path):
    """L'adresse annoncée ne doit pas fuir hors du sceau."""
    import cbor2

    from nkul.core.protocol.message import Message, MessageType

    config = ConfigManager({
        "network": {"dht_port": 18990, "transport_port": 19990,
                    "transport_host": "127.0.0.1", "enable_dht": False,
                    "enable_lan_discovery": False, "enable_ipfs_discovery": False,
                    "keepalive_interval": 3600, "stun_servers": []},
        "ipfs": {"enabled": False}, "security": {"pow_difficulty": 1}})
    alice = Kernel(config, tmp_path / "alice")
    await alice.boot(PASS)

    from nkul.core.crypto.identity import Identity
    destinataire = Identity.generate()
    message = Message.create(alice.identity.peer_id, destinataire.peer_id,
                             b"charge", MessageType.TEXT)
    alice.security.prepare_outbound(message, alice.identity.signing_key)
    brut = message.to_bytes()

    annoncee = alice.security.local_endpoint
    assert annoncee, "le nœud doit annoncer une adresse"
    assert annoncee.encode() not in brut, \
        "l'adresse annoncée doit rester à l'intérieur du sceau"

    relu = Message.from_bytes(brut).unseal(destinataire.private_key)
    assert relu.header.advertised_endpoint == annoncee

    await alice.shutdown()


@pytest.mark.asyncio
async def test_boot_ne_lance_aucune_tache_de_fond(tmp_path):
    """
    Non-régression Windows : boot ne doit créer aucune tâche de fond.

    En interface graphique, boot s'exécute dans un run_until_complete imbriqué.
    Y créer des tâches réseau à longue durée provoquait, sous le proactor IOCP
    de Windows, « Cannot enter into task … while another task is being
    executed ». Les tâches de fond sont désormais démarrées séparément, par
    start_background(), une fois la boucle rendue à son régime normal.
    """
    config = ConfigManager({
        "network": {"dht_port": 18700, "transport_port": 19700,
                    "transport_host": "127.0.0.1", "enable_dht": False,
                    "enable_lan_discovery": True, "enable_ipfs_discovery": False,
                    "keepalive_interval": 3600, "stun_servers": []},
        "ipfs": {"enabled": False}, "security": {"pow_difficulty": 1}})
    noeud = Kernel(config, tmp_path / "n")
    await noeud.boot(PASS)

    assert noeud._tasks == [], \
        "boot ne doit lancer aucune tâche de fond avant start_background()"
    assert not noeud._background_started

    resultat = await noeud.start_background()
    assert resultat.get("discovery") is True
    assert noeud._tasks, "start_background doit lancer les tâches de fond"
    assert noeud._background_started

    # Idempotent : un second appel ne relance rien.
    nombre = len(noeud._tasks)
    encore = await noeud.start_background()
    assert encore.get("already") is True
    assert len(noeud._tasks) == nombre

    await noeud.shutdown()


@pytest.mark.asyncio
async def test_adresse_annoncee_selon_ecoute(tmp_path):
    """
    L'adresse annoncée doit correspondre à ce sur quoi le transport écoute.

    Sur boucle locale explicite (127.0.0.1), on annonce la boucle locale — deux
    instances sur la même machine doivent se joindre. Sur écoute générale
    (0.0.0.0), on annonce une adresse routable — sans quoi un correspondant
    distant répondrait dans le vide, et l'authentification échouerait sans
    erreur visible.
    """
    def config(host, port):
        return ConfigManager({
            "network": {"dht_port": port, "transport_port": port + 1000,
                        "transport_host": host, "enable_dht": False,
                        "enable_lan_discovery": False, "enable_ipfs_discovery": False,
                        "keepalive_interval": 3600, "stun_servers": []},
            "ipfs": {"enabled": False}, "security": {"pow_difficulty": 1}})

    local = Kernel(config("127.0.0.1", 18880), tmp_path / "local")
    await local.boot(PASS)
    assert local.security.local_endpoint.startswith("127.0.0.1:"), \
        "sur boucle locale explicite, on annonce la boucle locale"
    await local.shutdown()

    ouvert = Kernel(config("0.0.0.0", 18882), tmp_path / "ouvert")
    await ouvert.boot(PASS)
    annonce = ouvert.security.local_endpoint
    assert not annonce.startswith(("0.0.0.0:", "::")), \
        "on n'annonce jamais un joker : il faut une adresse à laquelle répondre"
    await ouvert.shutdown()


@pytest.mark.asyncio
async def test_authentification_malgre_pare_feu(tmp_path):
    """
    L'authentification doit aboutir même si le répondant ne peut pas ouvrir de
    connexion vers l'initiateur.

    C'est le cas du pare-feu Windows, qui bloque par défaut les connexions
    entrantes sur l'interface réseau pour python.exe — y compris entre deux
    instances d'une même machine. La réponse doit donc emprunter la connexion
    que l'initiateur a lui-même ouverte, qui a déjà prouvé qu'elle passe.

    Symptôme d'origine : « un nœud lance l'authentification, l'autre attend
    sans réponse ».
    """
    config = lambda port: ConfigManager({
        "network": {"dht_port": port, "transport_port": port + 1000,
                    "transport_host": "0.0.0.0", "enable_dht": False,
                    "enable_lan_discovery": False, "enable_ipfs_discovery": False,
                    "keepalive_interval": 3600, "stun_servers": []},
        "ipfs": {"enabled": False}, "security": {"pow_difficulty": 1}})

    alice = Kernel(config(18930), tmp_path / "alice")
    bob = Kernel(config(18932), tmp_path / "bob")
    await alice.boot(PASS)
    await bob.boot(PASS)

    # Pare-feu : Bob ne peut ouvrir AUCUNE connexion neuve vers Alice.
    ouvrir = bob.transport._open

    async def pare_feu(endpoint):
        if endpoint.endswith(f":{alice.transport.port}"):
            return None
        return await ouvrir(endpoint)

    bob.transport._open = pare_feu

    alice.registry.add(bob.identity.peer_id,
                       endpoint=f"127.0.0.1:{bob.transport.port}",
                       source="découvert")
    alice.registry.set_alias(bob.identity.peer_id, "bob")

    await alice.connect("bob")
    await asyncio.sleep(1.5)

    assert alice.registry.resolve("bob").authenticated, \
        "la réponse doit revenir par la connexion ouverte par l'initiateur"
    assert bob.registry.get(alice.identity.peer_id).authenticated

    assert (await bob.send_text(alice.identity.peer_id, "retour"))["delivered"]
    await asyncio.sleep(0.4)
    assert any("retour" in m.content
               for m in alice.messages.conversation(bob.identity.peer_id, 5))

    await alice.shutdown()
    await bob.shutdown()


def _pare_feu_windows(noeud):
    """Seule la boucle locale passe ; l'adresse réseau local est avalée (DROP)."""
    ouvrir = noeud.transport._open

    async def filtre(endpoint):
        if endpoint.startswith("127.0.0.1:"):
            return await ouvrir(endpoint)
        await asyncio.sleep(8)
        return None

    noeud.transport._open = filtre


@pytest.mark.asyncio
async def test_messagerie_rapide_malgre_pare_feu_et_annonces(tmp_path):
    """
    Non-régression : « plus d'une minute pour envoyer un message ».

    Deux défauts combinés faisaient basculer un pair joint par 127.0.0.1 vers
    son adresse réseau local, que le pare-feu Windows avale : l'adresse annoncée
    écrasait l'adresse observée, et l'annonce locale périodique écrasait tout.
    Chaque envoi échouait alors et partait en file, réessayée toutes les 60 s.
    """
    import time as _time

    config = lambda port: ConfigManager({
        "network": {"dht_port": port, "transport_port": port + 1000,
                    "transport_host": "0.0.0.0", "enable_dht": False,
                    "enable_lan_discovery": False, "enable_ipfs_discovery": False,
                    "keepalive_interval": 60, "stun_servers": []},
        "ipfs": {"enabled": False}, "security": {"pow_difficulty": 2}})
    alice = Kernel(config(18740), tmp_path / "alice")
    bob = Kernel(config(18742), tmp_path / "bob")
    await alice.boot(PASS)
    await bob.boot(PASS)
    await alice.start_background()
    await bob.start_background()
    _pare_feu_windows(alice)
    _pare_feu_windows(bob)

    for source, cible, nom in ((alice, bob, "bob"), (bob, alice, "alice")):
        source.registry.add(cible.identity.peer_id,
                            endpoint=f"127.0.0.1:{cible.transport.port}",
                            source="manuel")
        source.registry.set_alias(cible.identity.peer_id, nom)

    await alice.connect("bob")
    await asyncio.sleep(1.5)
    assert alice.registry.resolve("bob").authenticated
    assert bob.registry.resolve("alice").authenticated

    # Une annonce locale tente d'imposer l'adresse réseau : elle doit échouer.
    for noeud, autre in ((alice, bob), (bob, alice)):
        noeud.registry.add(autre.identity.peer_id,
                           endpoint=f"192.0.2.99:{autre.transport.port}",
                           source="lan")
    assert alice.registry.resolve("bob").endpoint.startswith("127.0.0.1:"), \
        "une adresse vivante ne doit pas être écrasée"

    for emetteur, recepteur, nom in ((alice, bob, "bob"), (bob, alice, "alice")):
        debut = _time.monotonic()
        resultat = await emetteur.send_text(nom, f"rapide-{nom}")
        assert resultat["delivered"], "l'envoi direct doit réussir"
        while _time.monotonic() - debut < 5:
            if any(m.content == f"rapide-{nom}" for m in
                   recepteur.messages.conversation(emetteur.identity.peer_id, 10)):
                break
            await asyncio.sleep(0.05)
        duree = _time.monotonic() - debut
        assert duree < 2.0, f"message reçu en {duree:.1f} s — trop lent"

    await alice.shutdown()
    await bob.shutdown()


def test_registre_ne_remplace_pas_une_adresse_vivante():
    from nkul.core.crypto.identity import Identity
    from nkul.core.network.registry import PeerRegistry

    registre = PeerRegistry()
    pair = Identity.generate().peer_id
    registre.add(pair, endpoint="127.0.0.1:9000", source="manuel")
    registre.est_vivante = lambda ep: ep == "127.0.0.1:9000"
    registre.add(pair, endpoint="192.168.1.5:9000", source="lan")
    assert registre.get(pair).endpoint == "127.0.0.1:9000"

    # Une adresse morte, elle, peut être remplacée.
    registre.est_vivante = lambda ep: False
    registre.add(pair, endpoint="192.168.1.5:9000", source="lan")
    assert registre.get(pair).endpoint == "192.168.1.5:9000"


def test_annonce_de_la_meme_machine_vers_boucle_locale():
    from nkul.core.network.discovery import adresses_locales

    locales = adresses_locales()
    assert "127.0.0.1" in locales
    assert len(locales) >= 1


@pytest.mark.asyncio
async def test_carte_avec_ip_publique_meme_machine(tmp_path, monkeypatch):
    """
    Non-régression : « l'authentification s'arrête sans erreur ; Alice écrit à
    Eric, Eric ne peut pas écrire à Alice ».

    La carte d'identité portait l'IP publique de la box. Deux nœuds d'une même
    machine s'y joignaient donc via Internet ; la box ne renvoyant pas vers
    l'intérieur le trafic adressé à elle-même, la connexion se perdait jusqu'au
    délai d'attente, sans message clair.
    """
    import aiohttp

    from nkul.services import identity_card as carte

    ip_box = "203.0.113.7"
    origine = aiohttp.ClientSession.ws_connect

    def reseau(self, url, *args, **kwargs):
        if f"//{ip_box}:" in str(url):
            async def perdu():
                await asyncio.sleep(3)
                raise aiohttp.ClientConnectionError("délai dépassé")
            return perdu()
        return origine(self, url, *args, **kwargs)

    monkeypatch.setattr(aiohttp.ClientSession, "ws_connect", reseau)

    config = lambda port: ConfigManager({
        "network": {"dht_port": port, "transport_port": port + 1000,
                    "transport_host": "0.0.0.0", "enable_dht": False,
                    "enable_lan_discovery": False, "enable_ipfs_discovery": False,
                    "keepalive_interval": 3600, "stun_servers": []},
        "ipfs": {"enabled": False}, "security": {"pow_difficulty": 1}})

    for tour, ancienne in enumerate((True, False)):
        eric = Kernel(config(18760 + tour * 10), tmp_path / f"eric{tour}")
        alice = Kernel(config(18762 + tour * 10), tmp_path / f"alice{tour}")
        for noeud in (eric, alice):
            await noeud.boot(PASS)
            noeud.public_ip = ip_box

        point = (f"{ip_box}:{alice.transport.port}" if ancienne
                 else alice.adresse_a_partager())
        if not ancienne:
            assert not point.startswith(ip_box), \
                "la carte ne doit plus porter l'IP publique par défaut"

        fichier = tmp_path / f"carte{tour}.png"
        carte.render(alice.identity, fichier, alias="alice", endpoint=point)
        lue = carte.load(str(fichier)).card
        eric.registry.add(lue.peer_id, endpoint=lue.endpoint, source="carte")
        eric.registry.set_alias(lue.peer_id, "alice")

        await eric.connect("alice")
        await asyncio.sleep(1.5)
        assert eric.registry.resolve("alice").authenticated, \
            f"{'ancienne' if ancienne else 'nouvelle'} carte : Eric doit authentifier Alice"
        assert alice.registry.get(eric.identity.peer_id).authenticated
        assert (await eric.send_text("alice", "bonjour"))["delivered"]

        await eric.shutdown()
        await alice.shutdown()


def test_adresses_de_cette_machine_par_boucle_locale():
    from nkul.core.network.transport import WebSocketTransport

    t = WebSocketTransport("0.0.0.0", 9000)
    t.adresses_propres = lambda: {"127.0.0.1", "192.168.1.10", "203.0.113.7"}
    assert t._candidats("203.0.113.7:9100") == ["127.0.0.1:9100", "203.0.113.7:9100"]
    assert t._candidats("192.168.1.10:9100") == ["127.0.0.1:9100", "192.168.1.10:9100"]
    # Notre propre port sur l'IP publique : un autre ordinateur derrière la box.
    assert t._candidats("203.0.113.7:9000") == ["203.0.113.7:9000"]
    # Une adresse étrangère reste telle quelle.
    assert t._candidats("198.51.100.4:9100") == ["198.51.100.4:9100"]


@pytest.mark.asyncio
async def test_deux_noeuds_ne_partagent_jamais_un_port(tmp_path):
    """
    Non-régression Windows : « eric n'a pas répondu à l'authentification ».

    Le port était ouvert avec SO_REUSEADDR. Sous Windows, cette option permet à
    plusieurs programmes d'écouter sur le même port : deux nœuds de même port
    se volaient leurs connexions, et une demande « vers Eric » arrivait chez
    Alice, qui la rejetait en silence. Le second nœud doit désormais refuser de
    démarrer, avec un message qui dit quoi faire.
    """
    from nkul.core.kernel.kernel import KernelError

    def config(dht, explicite=False):
        return ConfigManager({
            "network": {"dht_port": dht, "transport_port": 19880,
                        "transport_host": "0.0.0.0", "enable_dht": False,
                        "enable_lan_discovery": False, "enable_ipfs_discovery": False,
                        "keepalive_interval": 3600, "stun_servers": [],
                        "ports_explicites": explicite},
            "ipfs": {"enabled": False}, "security": {"pow_difficulty": 1}})

    eric = Kernel(config(18880), tmp_path / "eric")
    await eric.boot(PASS)

    # Port imposé en ligne de commande et déjà pris : refus clair.
    impose = Kernel(config(18882, explicite=True), tmp_path / "impose")
    with pytest.raises(KernelError, match="déjà utilisé"):
        await impose.boot(PASS)

    # Port venu de la configuration commune : le nœud prend le suivant libre,
    # jamais le même que son voisin.
    alice = Kernel(config(18884), tmp_path / "alice")
    rapport = await alice.boot(PASS)
    assert alice.transport.port != eric.transport.port
    assert any("déjà pris" in w for w in rapport["warnings"])
    await alice.shutdown()
    await eric.shutdown()


def test_ouverture_exclusive_demandee_sous_windows(monkeypatch):
    """Là où SO_EXCLUSIVEADDRUSE existe (Windows), il doit être demandé."""
    import socket as vrai_socket

    from nkul.core.network import transport as module

    options = []

    class PriseEspionne:
        def __init__(self, *a, **k):
            pass

        def setsockopt(self, niveau, option, valeur):
            options.append(option)

        def bind(self, adresse):
            raise OSError(98, "arrêt volontaire du test")

        def close(self):
            pass

    boucle = asyncio.new_event_loop()          # créée AVANT l'espion
    monkeypatch.setattr(module.socket, "SO_EXCLUSIVEADDRUSE", 0x7FFF, raising=False)
    monkeypatch.setattr(module.socket, "socket", PriseEspionne)

    t = module.WebSocketTransport("0.0.0.0", 19890)
    try:
        with pytest.raises(module.TransportError):
            boucle.run_until_complete(t.start())
    finally:
        monkeypatch.undo()
        boucle.close()
    assert 0x7FFF in options, "SO_EXCLUSIVEADDRUSE doit être demandé"
    assert vrai_socket.SO_REUSEADDR not in options, \
        "SO_REUSEADDR ne doit jamais être posé là où il permet le partage"



@pytest.mark.asyncio
async def test_chaque_noeud_garde_son_port(tmp_path):
    """
    Deux nœuds d'une même machine lisent le même config.json. Chacun doit avoir
    son port, et le GARDER d'un démarrage à l'autre, dans n'importe quel ordre :
    sinon ses correspondants garderaient une adresse périmée.
    """
    def config():
        return ConfigManager({
            "network": {"dht_port": 18950, "transport_port": 19950,
                        "transport_host": "127.0.0.1", "enable_dht": False,
                        "enable_lan_discovery": False, "enable_ipfs_discovery": False,
                        "keepalive_interval": 3600, "stun_servers": []},
            "ipfs": {"enabled": False}, "security": {"pow_difficulty": 1}})

    eric, alice = Kernel(config(), tmp_path / "eric"), Kernel(config(), tmp_path / "alice")
    await eric.boot(PASS)
    await alice.boot(PASS)
    ports = {"eric": eric.transport.port, "alice": alice.transport.port}
    assert ports["eric"] != ports["alice"]
    await alice.shutdown()
    await eric.shutdown()

    # Redémarrage dans l'ordre INVERSE.
    alice2, eric2 = Kernel(config(), tmp_path / "alice"), Kernel(config(), tmp_path / "eric")
    await alice2.boot(PASS)
    await eric2.boot(PASS)
    assert alice2.transport.port == ports["alice"], "Alice doit retrouver son port"
    assert eric2.transport.port == ports["eric"], "Eric doit retrouver son port"
    await alice2.shutdown()
    await eric2.shutdown()
