"""
tests/security/test_identity_access.py — Vérification d'identité et contrôle d'accès.

Deux sujets. D'abord la vérification d'un correspondant : carte échangeable et
code court. Le test central est le scénario d'interception — il montre que la
carte seule ne protège pas, et que le code court, lui, protège.

Ensuite le verrouillage du nœud : phrase secrète, second facteur, temporisation.

    pytest tests/security/test_identity_access.py -v
"""

from __future__ import annotations

import sys
import time
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from pyp2pchat.core.crypto.identity import Identity
from pyp2pchat.core.crypto.sas import (
    WORDLIST, compare, entropy_bits, sas_digits, sas_phrase, sas_words,
)
from pyp2pchat.core.crypto.seal import seal_matrix
from pyp2pchat.core.kernel import ConfigManager, Kernel
from pyp2pchat.core.network.registry import PeerRegistry
from pyp2pchat.core.security.access import (
    AccessError, AccessGuard, totp_code, totp_secret, totp_uri, totp_verify,
)
from pyp2pchat.services import identity_card as carte

PASS = "phrase-secrete-de-test"


# ============================================================ code court (SAS)

def test_liste_de_mots_saine():
    assert len(WORDLIST) == 256
    assert len(set(WORDLIST)) == 256
    assert all(w == w.lower() and " " not in w and 3 <= len(w) <= 12 for w in WORDLIST)


def test_code_concorde_entre_les_deux_correspondants():
    alice, bob = Identity.generate(), Identity.generate()
    assert sas_phrase(alice, bob.peer_id) == sas_phrase(bob, alice.peer_id)
    assert sas_digits(alice, bob.peer_id) == sas_digits(bob, alice.peer_id)


def test_code_demasque_une_interception():
    """
    Le point décisif. Ève s'interpose entre Alice et Bob.

    Alice croit parler à Bob mais négocie avec Ève ; Bob de même. Leurs codes
    dérivant de deux secrets partagés différents, ils ne peuvent pas concorder :
    la lecture à voix haute révèle l'interception.
    """
    alice, bob, eve = Identity.generate(), Identity.generate(), Identity.generate()

    vu_par_alice = sas_phrase(alice, eve.peer_id)   # Ève se fait passer pour Bob
    vu_par_bob = sas_phrase(bob, eve.peer_id)       # Ève se fait passer pour Alice

    assert vu_par_alice != vu_par_bob
    assert vu_par_alice != sas_phrase(alice, bob.peer_id)
    assert vu_par_bob != sas_phrase(bob, alice.peer_id)


def test_code_propre_a_chaque_paire():
    alice, bob, carol = Identity.generate(), Identity.generate(), Identity.generate()
    assert sas_phrase(alice, bob.peer_id) != sas_phrase(alice, carol.peer_id)


def test_comparaison_tolerante_a_la_mise_en_forme():
    alice, bob = Identity.generate(), Identity.generate()
    mots = sas_words(alice, bob.peer_id)
    for variante in (" ".join(mots), " · ".join(mots), "-".join(mots),
                     "  ".join(mots).upper()):
        assert compare(alice, bob.peer_id, variante)
    assert not compare(alice, bob.peer_id, " ".join(reversed(mots)))
    assert compare(alice, bob.peer_id, sas_digits(alice, bob.peer_id))


def test_entropie_annoncee():
    assert entropy_bits(4) == 32
    assert entropy_bits(6) == 48


# ================================================================ carte d'identité

def test_carte_signee_et_relue():
    alice = Identity.generate()
    texte = carte.build(alice, alias="alice", endpoint="41.202.18.7:9468")
    lue = carte.parse(texte)
    assert lue.peer_id == alice.peer_id
    assert lue.alias == "alice"
    assert lue.endpoint == "41.202.18.7:9468"
    assert lue.fingerprint == alice.fingerprint


def test_carte_alteree_rejetee():
    """Modifier un seul caractère invalide la signature."""
    texte = carte.build(Identity.generate(), alias="alice")
    for altere in (texte[:-6] + "AAAAAA", texte[:40] + "B" + texte[41:]):
        with pytest.raises(carte.CardError):
            carte.parse(altere)


def test_carte_non_pyp2pchat_rejetee():
    for entree in ("bonjour", "PYP2P1:pas-du-base64!!", ""):
        with pytest.raises(carte.CardError):
            carte.parse(entree)


def test_carte_ne_prouve_pas_l_identite():
    """
    Ce test consigne une limite, et non une fonctionnalité.

    Ève forge une carte parfaitement valide au nom « alice », avec sa propre
    clé. La signature vérifie, car elle signe bien avec la clé qu'elle annonce.
    Le système ne peut pas distinguer cette carte de la vraie : c'est
    exactement pourquoi le code court est nécessaire.
    """
    alice, eve = Identity.generate(), Identity.generate()
    forgee = carte.parse(carte.build(eve, alias="alice", endpoint="6.6.6.6:9468"))
    assert forgee.peer_id == eve.peer_id
    assert forgee.peer_id != alice.peer_id
    assert forgee.alias == "alice"          # rien ne trahit la substitution


def test_conflit_de_cle_signale():
    """Un correspondant connu qui se présente sous une autre clé doit alerter."""
    alice, eve = Identity.generate(), Identity.generate()
    registre = PeerRegistry()
    registre.add(alice.peer_id, source="manuel")
    registre.set_alias(alice.peer_id, "alice")

    verdict = carte.evaluate(carte.parse(carte.build(eve, alias="alice")), registre)
    assert verdict.level == carte.CONFLIT
    assert not verdict.usable
    assert "autre clé" in verdict.message

    connu = carte.evaluate(carte.parse(carte.build(alice, alias="alice")), registre)
    assert connu.level == carte.CONCORDE


def test_carte_image_produite_et_relue(tmp_path):
    """Le cycle complet : image produite, puis code-barres relu."""
    alice, bob = Identity.generate(), Identity.generate()
    chemin = carte.render(alice, tmp_path / "alice.png", alias="alice",
                          endpoint="192.168.1.42:9468",
                          sas=sas_phrase(alice, bob.peer_id))
    assert chemin.exists() and chemin.stat().st_size > 10_000

    verdict = carte.load(str(chemin))
    assert verdict.level == carte.AUTHENTIQUE
    assert verdict.card.peer_id == alice.peer_id
    assert verdict.card.endpoint == "192.168.1.42:9468"


def test_image_sans_code_barres_rejetee(tmp_path):
    from PIL import Image
    quelconque = tmp_path / "photo.png"
    Image.new("RGB", (400, 300), (120, 120, 120)).save(quelconque)
    with pytest.raises(carte.CardError):
        carte.read_image(quelconque)


def test_sceau_identique_partout():
    """
    Le motif de la carte doit être exactement celui de l'interface.

    Deux motifs divergents pour une même clé ruineraient la comparaison visuelle.
    """
    peer_id = Identity.generate().peer_id
    assert seal_matrix(peer_id) == seal_matrix(peer_id)
    assert len(seal_matrix(peer_id)) == 7


# ============================================================== contrôle d'accès

def test_verrouillage_et_deverrouillage(tmp_path):
    garde = AccessGuard(tmp_path / "access.json")
    garde.configure(PASS)
    garde.lock()
    assert garde.locked

    with pytest.raises(AccessError):
        garde.unlock("mauvaise-phrase")
    assert garde.locked

    garde.unlock(PASS)
    assert not garde.locked


def test_phrase_absente_du_fichier(tmp_path):
    """Seul un vérificateur dérivé est écrit, jamais la phrase."""
    chemin = tmp_path / "access.json"
    AccessGuard(chemin).configure(PASS)
    contenu = chemin.read_bytes()
    assert PASS.encode() not in contenu


def test_temporisation_croissante(tmp_path):
    """Après trois échecs, chaque tentative supplémentaire coûte plus cher."""
    garde = AccessGuard(tmp_path / "access.json")
    garde.configure(PASS)
    garde.lock()
    for _ in range(3):
        with pytest.raises(AccessError):
            garde.unlock("faux")
    assert garde.penalty() > 0
    with pytest.raises(AccessError, match="Trop de tentatives"):
        garde.unlock(PASS)          # même la bonne phrase doit attendre


def test_second_facteur(tmp_path):
    garde = AccessGuard(tmp_path / "access.json")
    garde.configure(PASS)
    secret = garde.enable_totp()
    garde.lock()

    with pytest.raises(AccessError):
        garde.unlock(PASS)                       # code manquant
    with pytest.raises(AccessError):
        garde.unlock(PASS, "000000")             # code faux
    garde.unlock(PASS, totp_code(secret))
    assert not garde.locked

    assert garde.disable_totp()
    garde.lock()
    garde.unlock(PASS)


def test_totp_conforme():
    """Vecteur de la RFC 6238 : la clé « 12345678901234567890 » en base32."""
    secret = "GEZDGNBVGY3TQOJQGEZDGNBVGY3TQOJQ"
    assert totp_code(secret, at=59) == "287082"
    assert totp_code(secret, at=1111111109) == "081804"
    assert totp_verify(secret, totp_code(secret))
    assert not totp_verify(secret, "999999")
    assert "otpauth://totp/" in totp_uri(totp_secret())


def test_verrouillage_automatique(tmp_path):
    garde = AccessGuard(tmp_path / "access.json")
    garde.configure(PASS, autolock_s=1)
    garde.touch()
    assert not garde.should_autolock()
    garde.last_activity = time.time() - 2
    assert garde.should_autolock()

    garde.set_autolock(0)
    garde.last_activity = time.time() - 10_000
    assert not garde.should_autolock()      # zéro désactive


def test_etat_persiste(tmp_path):
    chemin = tmp_path / "access.json"
    premier = AccessGuard(chemin)
    premier.configure(PASS, autolock_s=120)
    premier.enable_totp()

    second = AccessGuard(chemin)
    assert second.load()
    assert second.has_totp
    assert second.state.autolock_s == 120
    second.lock()
    second.unlock(PASS, totp_code(second.state.totp_secret))


def test_effacement_de_securite(tmp_path):
    """Le déclenchement de l'effacement doit appeler le rappel fourni."""
    garde = AccessGuard(tmp_path / "access.json")
    garde.configure(PASS)
    garde.set_wipe_after(2)
    declenche = []
    garde.on_wipe(lambda: declenche.append(True))
    garde.lock()

    with pytest.raises(AccessError):
        garde.unlock("faux")
    with pytest.raises(AccessError, match="effacement"):
        garde.unlock("faux")
    assert declenche == [True]


# ================================================== intégration avec le noyau

def _config(port: int) -> ConfigManager:
    return ConfigManager({
        "network": {"dht_port": port, "transport_port": port + 1000,
                    "transport_host": "127.0.0.1", "enable_dht": False,
                    "enable_lan_discovery": False, "enable_ipfs_discovery": False,
                    "keepalive_interval": 3600, "stun_servers": []},
        "ipfs": {"enabled": False}, "security": {"pow_difficulty": 1},
    })


@pytest.mark.asyncio
async def test_noeud_verrouillable(tmp_path):
    kernel = Kernel(_config(18400), tmp_path / "noeud")
    rapport = await kernel.boot(PASS)
    assert rapport["access"]["installé"]
    assert not kernel.is_locked

    kernel.lock()
    assert kernel.is_locked
    with pytest.raises(AccessError):
        kernel.unlock("mauvaise")
    kernel.unlock(PASS)
    assert not kernel.is_locked

    await kernel.shutdown()


@pytest.mark.asyncio
async def test_console_refuse_les_commandes_verrouillee(tmp_path):
    """
    Un poste verrouillé ne doit rien livrer.

    Le nœud continue de recevoir sur le réseau, mais l'interface se tait.
    """
    import io
    from contextlib import redirect_stdout

    from pyp2pchat.ui.console import ConsoleInterface
    from pyp2pchat.ui.console.registry import EXIT_OK, EXIT_REFUSED

    kernel = Kernel(_config(18404), tmp_path / "noeud")
    await kernel.boot(PASS)
    console = ConsoleInterface(kernel, PASS)

    with redirect_stdout(io.StringIO()):
        assert await console.dispatch("/status") == EXIT_OK

    kernel.lock()
    for interdite in ("/status", "/peers", "/history bob", "/id"):
        with redirect_stdout(io.StringIO()) as sortie:
            code = await console.dispatch(interdite)
        assert code == EXIT_REFUSED, f"{interdite} aurait dû être refusée"
        assert "verrouillé" in sortie.getvalue()

    with redirect_stdout(io.StringIO()):
        assert await console.dispatch("/help") == EXIT_OK   # aide toujours accessible

    assert console._current_prompt() == "[verrouillé] "

    kernel.unlock(PASS)
    with redirect_stdout(io.StringIO()):
        assert await console.dispatch("/status") == EXIT_OK

    await kernel.shutdown()


@pytest.mark.asyncio
async def test_carte_importee_enregistre_le_pair(tmp_path):
    """Le parcours complet : Bob produit sa carte, Alice la charge."""
    alice = Kernel(_config(18408), tmp_path / "alice")
    await alice.boot(PASS)
    bob = Identity.generate()

    chemin = carte.render(bob, tmp_path / "bob.png", alias="bob",
                          endpoint="127.0.0.1:19999")
    verdict = carte.load(str(chemin), alice.registry)
    assert verdict.level == carte.AUTHENTIQUE

    pair = alice.registry.add(verdict.card.peer_id,
                              endpoint=verdict.card.endpoint, source="carte")
    alice.registry.set_alias(pair.peer_id, verdict.card.alias)
    assert alice.registry.resolve("bob") is not None
    assert alice.registry.resolve("bob").endpoint == "127.0.0.1:19999"

    # Le code court reste à comparer : la carte seule ne suffit pas.
    assert not alice.registry.resolve("bob").trusted
    assert sas_phrase(alice.identity, bob.peer_id) == sas_phrase(bob, alice.identity.peer_id)

    await alice.shutdown()
