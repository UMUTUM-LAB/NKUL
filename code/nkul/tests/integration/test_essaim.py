"""
tests/integration/test_essaim.py — Partage par lien (essaim), et les deux
corrections découvertes en le construisant : preuve de travail allégée pour le
trafic sollicité, et sanctions jamais imputées à une identité non prouvée.
"""

from __future__ import annotations

import asyncio
import hashlib
import os
import time

import pytest

from nkul.core.kernel import ConfigManager, Kernel
from nkul.core.transfer.essaim import (
    ECHECS_AVANT_EXCLUSION, Lien, PartageError, TERMINE, ouvrir_annonce,
    ouvrir_description, preparer, sceller_annonce,
)

PASS = "phrase-de-test"


def _config(port, dht=False):
    return ConfigManager({
        "network": {"dht_port": port, "transport_port": port + 1000,
                    "transport_host": "127.0.0.1", "enable_dht": dht,
                    "enable_lan_discovery": False, "enable_ipfs_discovery": False,
                    "keepalive_interval": 3600, "stun_servers": []},
        "ipfs": {"enabled": False}, "security": {"pow_difficulty": 4}})


async def _noeuds(tmp_path, base, noms):
    noeuds = {}
    for i, nom in enumerate(noms):
        noeud = Kernel(_config(base + 2 * i), tmp_path / nom)
        await noeud.boot(PASS)
        await noeud.start_background()
        noeuds[nom] = noeud
    return noeuds


async def _fin(partage, delai=60.0):
    debut = time.monotonic()
    while time.monotonic() - debut < delai and partage.etat not in (TERMINE, "échoué"):
        await asyncio.sleep(0.1)
    return partage.etat


def _sha(chemin):
    return hashlib.sha256(chemin.read_bytes()).digest()


async def _arreter(noeuds):
    for noeud in noeuds.values():
        await noeud.shutdown()


# =============================================================== le lien

def test_lien_aller_retour(tmp_path):
    fichier = tmp_path / "concert.mp4"
    fichier.write_bytes(os.urandom(200_000))
    lien, bloc, description = preparer(fichier)
    lien.sources = [("a" * 64, "192.168.1.10:9468")]
    relu = Lien.lire("Tiens, écoute ça : " + lien.texte() + " (merci)")
    assert (relu.empreinte, relu.cle, relu.nom, relu.taille) == (
        lien.empreinte, lien.cle, "concert.mp4", 200_000)
    assert relu.sources == [("a" * 64, "192.168.1.10:9468")]
    assert ouvrir_description(bloc, relu.cle, relu.empreinte).taille == 200_000


@pytest.mark.parametrize("texte, attendu", [
    ("https://exemple.org/", "Ce n'est pas un lien"),
    ("nkul:partage?h=zz&k=AAAA", "Empreinte"),
    ("nkul:partage?h=" + "a" * 64 + "&k=AAAA", "longueur"),
    ("nkul:partage?h=" + "a" * 64 + "&k=%%%", "Clé"),
])
def test_liens_invalides_refuses(texte, attendu):
    with pytest.raises(PartageError, match=attendu):
        Lien.lire(texte)


def test_lien_hostile_neutralise():
    """Nom piégé, sources malformées : neutralisés, jamais exécutés."""
    lien = Lien.lire("nkul:partage?h=" + "b" * 64 + "&k=" + "A" * 43
                     + "&n=..%2F..%2Fetc%2Fpasswd&t=99999999999999"
                     + "&s=pasbon@x;" + "c" * 64 + "@hote;evil:1'or'1")
    assert "/" not in (lien.nom or "") and ".." not in (lien.nom or "")
    assert lien.taille is None, "une taille aberrante est ignorée"
    assert lien.sources == [("c" * 64, None)], "seules les sources bien formées restent"


def test_description_falsifiee_refusee(tmp_path):
    fichier = tmp_path / "f.bin"
    fichier.write_bytes(os.urandom(100_000))
    lien, bloc, _ = preparer(fichier)
    altere = bytearray(bloc)
    altere[-1] ^= 1
    with pytest.raises(PartageError, match="ne correspond pas"):
        ouvrir_description(bytes(altere), lien.cle, lien.empreinte)
    # Bon bloc, mauvaise clé : l'empreinte concorde, le déchiffrement échoue.
    with pytest.raises(PartageError, match="indéchiffrable"):
        ouvrir_description(bloc, os.urandom(32), lien.empreinte)


def test_annonce_d_annuaire_chiffree_et_signee():
    from nkul.core.crypto.identity import Identity

    identite = Identity.generate()
    cle, h = os.urandom(32), "d" * 64
    valeur = sceller_annonce(identite, h, cle, ["192.168.1.10:9468"])
    assert ouvrir_annonce(valeur, h, cle) == (identite.peer_id, ["192.168.1.10:9468"])
    assert ouvrir_annonce(valeur, h, os.urandom(32)) is None, "illisible sans le lien"
    assert ouvrir_annonce(valeur, "e" * 64, cle) is None, "liée à son partage"


# ================================================================ l'essaim

@pytest.mark.asyncio
async def test_essaim_deux_sources(tmp_path):
    """Bob télécharge et reste source ; Eric télécharge chez Alice ET chez Bob."""
    n = await _noeuds(tmp_path, 19420, ("alice", "bob", "eric"))
    fichier = tmp_path / "film.mp4"
    fichier.write_bytes(os.urandom(3 * 1024 * 1024))
    lien = (await n["alice"].essaim.creer(fichier)).lien.texte()

    bob = n["bob"].essaim.ouvrir(lien, devenir_source=True)
    assert await _fin(bob) == TERMINE
    assert _sha(bob.chemin) == _sha(fichier)
    assert n["bob"].identity.peer_id not in n["alice"].registry, \
        "un pair de l'essaim n'est pas inscrit parmi les correspondants"

    await asyncio.sleep(0.5)
    eric = n["eric"].essaim.ouvrir(lien)
    assert await _fin(eric) == TERMINE
    assert _sha(eric.chemin) == _sha(fichier)
    recus = {pid: s.recus for pid, s in eric.sources.items()}
    assert recus.get(n["alice"].identity.peer_id, 0) > 0
    assert recus.get(n["bob"].identity.peer_id, 0) > 0, "Bob doit avoir servi des fragments"
    await asyncio.sleep(1.0)
    for noeud in n.values():
        assert not noeud.security.snapshot()["rejections"], noeud.security.snapshot()
    await _arreter(n)


@pytest.mark.asyncio
async def test_pas_source_sans_consentement(tmp_path):
    n = await _noeuds(tmp_path, 19440, ("alice", "bob", "eric"))
    fichier = tmp_path / "f.bin"
    fichier.write_bytes(os.urandom(600_000))
    lien = (await n["alice"].essaim.creer(fichier)).lien.texte()
    bob = n["bob"].essaim.ouvrir(lien)                  # sans --source
    assert await _fin(bob) == TERMINE and not bob.source

    # Eric apprend l'existence de Bob et le sollicite : Bob doit refuser.
    lien_bob = Lien.lire(lien)
    lien_bob.sources = [(n["bob"].identity.peer_id, f"127.0.0.1:{n['bob'].transport.port}")]
    eric = n["eric"].essaim.ouvrir(lien_bob.texte())
    await asyncio.sleep(3.0)
    assert not eric.possede, "Bob n'a pas accepté d'être source : il ne sert rien"
    assert eric.sources[n["bob"].identity.peer_id].absente
    await _arreter(n)


@pytest.mark.asyncio
async def test_source_malveillante_ecartee(tmp_path):
    """
    Une source qui envoie des fragments faux est écartée après trois ; le
    fichier arrive intact depuis la source honnête.
    """
    n = await _noeuds(tmp_path, 19460, ("alice", "menteur", "eric"))
    fichier = tmp_path / "f.bin"
    fichier.write_bytes(os.urandom(1024 * 1024))
    lien_texte = (await n["alice"].essaim.creer(fichier)).lien.texte()
    menteur = n["menteur"]
    partage_faux = menteur.essaim.ouvrir(lien_texte, devenir_source=True)
    assert await _fin(partage_faux) == TERMINE

    envoyer = menteur.essaim.envoyer

    async def mentir(source, corps, *reste):
        if corps.get("op") == "frag":
            corps = {**corps, "d": os.urandom(len(corps["d"]))}
        return await envoyer(source, corps, *reste)

    menteur.essaim.envoyer = mentir
    lien = Lien.lire(lien_texte)
    lien.sources = [(menteur.identity.peer_id, f"127.0.0.1:{menteur.transport.port}"),
                    *lien.sources]
    eric = n["eric"].essaim.ouvrir(lien.texte())
    assert await _fin(eric) == TERMINE
    assert _sha(eric.chemin) == _sha(fichier), "aucun fragment faux ne doit passer"
    assert eric.sources[menteur.identity.peer_id].echecs >= ECHECS_AVANT_EXCLUSION
    await _arreter(n)


@pytest.mark.asyncio
async def test_fichier_modifie_n_est_plus_servi(tmp_path):
    n = await _noeuds(tmp_path, 19480, ("alice", "bob"))
    fichier = tmp_path / "f.bin"
    fichier.write_bytes(os.urandom(400_000))
    partage = await n["alice"].essaim.creer(fichier)
    fichier.write_bytes(os.urandom(400_000))            # modifié après le partage
    bob = n["bob"].essaim.ouvrir(partage.lien.texte())
    await asyncio.sleep(3.0)
    assert not bob.possede, "aucun fragment d'un fichier modifié ne doit partir"
    assert not partage.source, "Alice doit cesser de servir ce partage"
    await _arreter(n)


@pytest.mark.asyncio
async def test_reprise_apres_redemarrage(tmp_path):
    n = await _noeuds(tmp_path, 19500, ("alice", "bob"))
    fichier = tmp_path / "f.bin"
    fichier.write_bytes(os.urandom(3 * 1024 * 1024))
    lien = (await n["alice"].essaim.creer(fichier)).lien.texte()
    bob = n["bob"].essaim.ouvrir(lien)
    while len(bob.possede) < 12:
        await asyncio.sleep(0.02)
    await n["bob"].shutdown()                            # interrompu en cours de route

    repris = Kernel(_config(19502), tmp_path / "bob")
    await repris.boot(PASS)
    partage = repris.essaim.partages[Lien.lire(lien).empreinte]
    assert partage.possede, "l'avancement doit survivre au redémarrage"
    await repris.start_background()
    assert await _fin(partage) == TERMINE
    assert _sha(partage.chemin) == _sha(fichier)
    await repris.shutdown()
    await n["alice"].shutdown()


@pytest.mark.asyncio
async def test_sources_trouvees_par_l_annuaire(tmp_path):
    """Un lien sans source indiquée : les sources viennent de l'annuaire."""
    class Annuaire:
        available = True
        valeurs: dict = {}

        async def set(self, cle, valeur):
            Annuaire.valeurs[cle] = valeur
            return True

        async def get(self, cle):
            return Annuaire.valeurs.get(cle)

        async def stop(self):
            pass

    n = await _noeuds(tmp_path, 19520, ("alice", "eric"))
    for noeud in n.values():
        noeud.dht = Annuaire()
    fichier = tmp_path / "f.bin"
    fichier.write_bytes(os.urandom(500_000))
    lien = (await n["alice"].essaim.creer(fichier)).lien
    assert Annuaire.valeurs, "la source doit s'être annoncée"
    lien.sources = []                                    # aucune piste dans le lien
    eric = n["eric"].essaim.ouvrir(lien.texte())
    assert await _fin(eric) == TERMINE
    assert _sha(eric.chemin) == _sha(fichier)
    await _arreter(n)


# ================================================ débit et preuve allégée

@pytest.mark.asyncio
async def test_transfert_direct_sans_rejet_par_origine(tmp_path):
    """
    Non-régression : un transfert de 30 Mo perdait plus de 500 fragments au
    quota par origine, appliqué avant de savoir qu'ils étaient attendus.
    """
    n = await _noeuds(tmp_path, 19540, ("alice", "bob"))
    a, b = n["alice"], n["bob"]
    for source, cible, nom in ((a, b, "bob"), (b, a, "alice")):
        source.registry.add(cible.identity.peer_id,
                            endpoint=f"127.0.0.1:{cible.transport.port}", source="manuel")
        source.registry.set_alias(cible.identity.peer_id, nom)
    await a.connect("bob")
    await asyncio.sleep(0.8)
    offres = {}
    b.bus.subscribe("transfer.offered",
                    lambda peer, transfer: offres.setdefault("t", transfer.transfer_id))
    fichier = tmp_path / "gros.bin"
    fichier.write_bytes(os.urandom(20 * 1024 * 1024))
    await a.send_file("bob", fichier)
    await asyncio.sleep(0.5)
    await b.respond_to_offer(offres["t"], True)
    debut = time.monotonic()
    while b.transfers.get(offres["t"]).state != "complet" and time.monotonic() - debut < 60:
        await asyncio.sleep(0.1)
    assert b.transfers.get(offres["t"]).state == "complet"
    assert "RATE_LIMIT_ORIGIN" not in b.security.snapshot()["rejections"]
    await _arreter(n)


@pytest.mark.asyncio
async def test_preuve_allegee_refusee_au_trafic_non_sollicite(tmp_path):
    """Un message ordinaire à preuve allégée est écarté — sans sanction."""
    from nkul.core.protocol.message import Message, MessageType

    n = await _noeuds(tmp_path, 19560, ("alice", "eve"))
    alice, eve = n["alice"], n["eve"]
    msg = Message.create(eve.identity.peer_id, alice.identity.peer_id,
                         b"inondation bon marche", MessageType.TEXT)
    eve.security.prepare_outbound(msg, eve.identity.signing_key, allegee=True)
    await alice.handle_raw(msg.to_bytes(), "127.0.0.1:40100")
    rejets = alice.security.snapshot()["rejections"]
    # Refusé dès l'entrée : cette connexion n'attend rien d'Ève.
    assert rejets.get("BAD_POW", 0) + rejets.get("NON_SOLLICITE", 0) == 1, rejets
    assert not alice.messages.conversation(eve.identity.peer_id, 5)
    assert alice.security.reputation.score(eve.identity.peer_id) == 0, \
        "un refus à l'entrée n'est imputé à personne"
    await _arreter(n)


# ======================================= sanctions : identités prouvées seulement

@pytest.mark.asyncio
async def test_messages_forges_ne_font_pas_bannir_la_victime(tmp_path):
    """
    Non-régression (vulnérabilité) : deux messages FORGÉS au nom d'Alice
    suffisaient à la faire bannir — la sanction d'une fausse signature était
    imputée au nom écrit dans le message.
    """
    import cbor2
    from nacl.public import SealedBox

    from nkul.core.crypto.identity import curve_public_key
    from nkul.core.protocol.message import Message, MessageType

    n = await _noeuds(tmp_path, 19580, ("alice", "bob", "eve"))
    alice, bob, eve = n["alice"], n["bob"], n["eve"]
    for _ in range(6):
        faux = Message.create(alice.identity.peer_id, bob.identity.peer_id,
                              b"faux", MessageType.TEXT)
        eve.security.prepare_outbound(faux, eve.identity.signing_key)  # signé par Ève
        await bob.handle_raw(faux.to_bytes(), "127.0.0.1:40200")
    assert bob.security.snapshot()["rejections"].get("BAD_SIGNATURE") == 6
    assert not bob.security.reputation.is_banned(alice.identity.peer_id), \
        "Alice ne doit pas payer les faux d'Ève"
    assert bob.security.reputation.score(alice.identity.peer_id) >= 0

    # Et Alice peut toujours écrire à Bob.
    bob.registry.add(alice.identity.peer_id, endpoint=f"127.0.0.1:{alice.transport.port}",
                     source="manuel")
    alice.registry.add(bob.identity.peer_id, endpoint=f"127.0.0.1:{bob.transport.port}",
                       source="manuel")
    alice.registry.set_alias(bob.identity.peer_id, "bob")
    await alice.connect("bob")
    await asyncio.sleep(0.8)
    assert (await alice.send_text("bob", "c'est bien moi"))["delivered"]
    await asyncio.sleep(0.5)
    assert any("bien moi" in m.content for m in bob.messages.conversation(alice.identity.peer_id, 5))
    await _arreter(n)


@pytest.mark.asyncio
async def test_rejeu_ne_fait_pas_bannir_le_signataire(tmp_path):
    """Rejouer quatre fois un vrai message d'Alice ne doit pas la faire bannir."""
    n = await _noeuds(tmp_path, 19600, ("alice", "bob"))
    alice, bob = n["alice"], n["bob"]
    captures = []
    envoi = alice.transport.send

    async def espion(point, donnees):
        captures.append(donnees)
        return await envoi(point, donnees)

    alice.transport.send = espion
    try:
        alice.registry.add(bob.identity.peer_id, endpoint=f"127.0.0.1:{bob.transport.port}",
                           source="manuel")
        alice.registry.set_alias(bob.identity.peer_id, "bob")
        await alice.connect("bob")
        await asyncio.sleep(0.8)
        avant = len(captures)
        await alice.send_text("bob", "authentique")
        await asyncio.sleep(0.5)
        # La trame du message est la première émise par send_text ; une sonde
        # ou un accusé partis ensuite ne doivent pas être rejoués à sa place.
        message = captures[avant]
        for _ in range(6):
            await bob.handle_raw(message, "127.0.0.1:40300")
        assert bob.security.snapshot()["rejections"].get("REPLAY", 0) >= 6
        assert not bob.security.reputation.is_banned(alice.identity.peer_id)
    finally:
        await _arreter(n)
