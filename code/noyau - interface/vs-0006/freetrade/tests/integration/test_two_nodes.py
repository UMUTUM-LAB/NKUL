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

from freetrade.core.kernel import ConfigManager, Kernel  # noqa: E402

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
    raw = (dir_b / "freetrade.db").read_bytes()
    check(b"Bonjour Bob" not in raw, "aucun texte clair dans la base de Bob")
    check(b"10 h au" not in raw, "aucun texte clair du message sortant")
    identity_blob = (dir_a / "identity.key").read_bytes()
    check(bytes.fromhex(alice.identity.peer_id) not in identity_blob,
          "clé privée non déductible du fichier d'identité")

    print("\n▸ Groupe tribal à totem")
    group = alice.groups.create_group("baobab", "TotemPartageOralement")
    alice.groups_repo.save(group)
    invite = alice.groups.build_invite("baobab", bob.identity.peer_id)
    alice.security.prepare_outbound(invite).sign(alice.identity.signing_key)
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
    from freetrade.core.crypto.identity import Identity, curve_public_key
    from freetrade.core.crypto.ecc import ECCrypto
    from freetrade.core.protocol.message import Message, MessageType

    intruder = Identity.generate()
    payload = ECCrypto.encrypt_for(b"message forge", curve_public_key(bob.identity.peer_id))
    forged = Message.create(alice.identity.peer_id, bob.identity.peer_id,
                            payload, MessageType.TEXT)
    bob.security.prepare_outbound(forged).sign(intruder.signing_key)  # signé par un tiers
    before = bob.stats["rejetés"]
    await bob.handle_raw(forged.to_bytes(), "127.0.0.1:19468")
    check(bob.stats["rejetés"] > before, "usurpation d'identité rejetée")
    check(bob.security.rejections.get("BAD_SIGNATURE", 0) >= 1, "rejet codé BAD_SIGNATURE")

    legit = Message.create(alice.identity.peer_id, bob.identity.peer_id,
                           ECCrypto.encrypt_for(b"rejeu", curve_public_key(bob.identity.peer_id)),
                           MessageType.TEXT)
    bob.security.prepare_outbound(legit).sign(alice.identity.signing_key)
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
    workdir = Path(tempfile.mkdtemp(prefix="freetrade-test-"))
    print("═" * 68)
    print("  FreeTrade — test d'intégration à deux nœuds")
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
