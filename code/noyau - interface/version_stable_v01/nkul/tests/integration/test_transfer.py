"""
tests/integration/test_transfer.py — Transfert de fichiers et de médias.

Couvre les quatre défauts de la première version : dépendance à IPFS, clés de
déchiffrement perdues au redémarrage, chargement intégral en mémoire, absence de
gestion des médias.

    pytest tests/integration/test_transfer.py -v
"""

from __future__ import annotations

import asyncio
import hashlib
import os
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from nkul.core.kernel import ConfigManager, Kernel
from nkul.core.transfer.manager import (
    ACCEPTE, COMPLET, OFFERT, REFUSE, TransferManager,
)
from nkul.core.transfer.manifest import (
    FileManifest, TransferError, decrypt_chunk, encrypt_chunk, safe_name, verify,
)
from nkul.core.transfer.media import (
    detect_mime, family, human_size, is_executable, is_image, make_thumbnail,
)

PASS = "phrase-secrete-de-test"


def _config(port: int) -> ConfigManager:
    return ConfigManager({
        "network": {"dht_port": port, "transport_port": port + 1000,
                    "transport_host": "127.0.0.1", "enable_dht": False,
                    "enable_lan_discovery": False, "enable_ipfs_discovery": False,
                    "keepalive_interval": 3600, "stun_servers": []},
        "ipfs": {"enabled": False},          # aucun démon IPFS : c'est le point
        "security": {"pow_difficulty": 1},
    })


async def _paire(tmp_path, port=18200):
    alice = Kernel(_config(port), tmp_path / "alice")
    bob = Kernel(_config(port + 2), tmp_path / "bob")
    await alice.boot(PASS)
    await bob.boot(PASS)
    for source, cible, nom in ((alice, bob, "bob"), (bob, alice, "alice")):
        peer = source.registry.add(cible.identity.peer_id,
                                   endpoint=f"127.0.0.1:{cible.transport.port}",
                                   source="manuel")
        peer.authenticated = True
        peer.trusted = True
        source.registry.set_alias(cible.identity.peer_id, nom)
    return alice, bob


# ==================================================================== manifeste

def test_manifeste_decrit_le_fichier(tmp_path):
    fichier = tmp_path / "rapport.txt"
    fichier.write_bytes(b"x" * 200_000)
    manifest = FileManifest.from_file(fichier)

    assert manifest.name == "rapport.txt"
    assert manifest.size == 200_000
    assert manifest.chunk_count == (200_000 + manifest.chunk_size - 1) // manifest.chunk_size
    assert manifest.sha256 == hashlib.sha256(b"x" * 200_000).digest()
    assert len(manifest.key) == 32


def test_manifeste_aller_retour(tmp_path):
    fichier = tmp_path / "essai.bin"
    fichier.write_bytes(os.urandom(5000))
    original = FileManifest.from_file(fichier)
    relu = FileManifest.from_bytes(original.to_bytes())
    assert relu.transfer_id == original.transfer_id
    assert relu.sha256 == original.sha256
    assert relu.key == original.key


def test_manifeste_incoherent_refuse(tmp_path):
    import cbor2
    fichier = tmp_path / "essai.bin"
    fichier.write_bytes(b"y" * 1000)
    corps = cbor2.loads(FileManifest.from_file(fichier).to_bytes())

    corps["cc"] = 9999                                   # fragments incohérents
    with pytest.raises(TransferError):
        FileManifest.from_bytes(cbor2.dumps(corps, canonical=True))

    corps["cc"] = 1
    corps["size"] = 10**12                               # taille aberrante
    with pytest.raises(TransferError):
        FileManifest.from_bytes(cbor2.dumps(corps, canonical=True))


def test_nom_de_fichier_neutralise():
    """
    Un nom venu du réseau ne doit jamais permettre d'écrire hors du dossier.

    C'est la vulnérabilité classique du transfert de fichiers.
    """
    assert safe_name("../../etc/passwd") == "passwd"
    assert safe_name("/absolu/chemin.txt") == "chemin.txt"
    assert safe_name("..\\\\windows\\\\system32\\\\cmd.exe") == "cmd.exe"
    assert safe_name("...") == "fichier"
    assert safe_name("") == "fichier"


# ==================================================================== fragments

def test_fragment_chiffre_et_authentifie():
    import nacl.utils
    cle = nacl.utils.random(32)
    fragment = b"contenu du fragment"
    chiffre = encrypt_chunk(fragment, cle, 7)
    assert decrypt_chunk(chiffre, cle, 7) == fragment

    altere = bytearray(chiffre)
    altere[-1] ^= 0xFF
    with pytest.raises(TransferError):
        decrypt_chunk(bytes(altere), cle, 7)


def test_fragment_ne_peut_etre_deplace():
    """
    Le nonce dérivant de l'indice, un fragment ne peut pas être réinséré
    ailleurs dans le fichier.
    """
    import nacl.utils
    cle = nacl.utils.random(32)
    chiffre = encrypt_chunk(b"fragment", cle, 3)
    with pytest.raises(TransferError):
        decrypt_chunk(chiffre, cle, 4)


# ======================================================================= médias

def test_detection_par_les_octets_de_tete(tmp_path):
    """L'extension est déclarative ; les octets de tête ne le sont pas."""
    piege = tmp_path / "photo.jpg"
    piege.write_bytes(b"\x7fELF" + os.urandom(500))
    assert detect_mime(piege) == "application/x-executable"
    assert is_executable(detect_mime(piege))


def test_vignette_produite_pour_une_image(tmp_path):
    from PIL import Image
    image = tmp_path / "photo.png"
    Image.new("RGB", (1600, 1200), (30, 90, 100)).save(image)

    manifest = FileManifest.from_file(image)
    assert is_image(manifest.mime)
    assert manifest.thumbnail is not None
    assert len(manifest.thumbnail) <= 24_000
    assert manifest.width == 1600 and manifest.height == 1200


def test_pas_de_vignette_pour_un_document(tmp_path):
    document = tmp_path / "note.txt"
    document.write_text("bonjour")
    assert FileManifest.from_file(document).thumbnail is None


def test_familles_et_tailles_lisibles():
    assert family("image/png") == "image"
    assert family("audio/mpeg") == "son"
    assert family("video/mp4") == "vidéo"
    assert human_size(1536) == "1.5 Kio"


# =============================================== politique d'acceptation

def test_acceptation_automatique_prudente(tmp_path):
    from types import SimpleNamespace

    fichier = tmp_path / "petit.txt"
    fichier.write_bytes(b"z" * 1000)
    gestionnaire = TransferManager(files_dir=tmp_path / "recus")

    approuve = SimpleNamespace(trusted=True)
    inconnu = SimpleNamespace(trusted=False)

    transfert = gestionnaire.offer(FileManifest.from_file(fichier), "pair", "in")
    assert gestionnaire.should_auto_accept(transfert, approuve)
    assert not gestionnaire.should_auto_accept(transfert, inconnu)
    assert not gestionnaire.should_auto_accept(transfert, None)

    # Un exécutable n'est jamais accepté sans décision, même d'un pair approuvé.
    binaire = tmp_path / "outil.bin"
    binaire.write_bytes(b"\x7fELF" + os.urandom(500))
    dangereux = gestionnaire.offer(FileManifest.from_file(binaire), "pair", "in")
    assert not gestionnaire.should_auto_accept(dangereux, approuve)

    # Un fichier volumineux non plus.
    gros = tmp_path / "gros.bin"
    gros.write_bytes(b"0" * (5 * 1024 * 1024))
    volumineux = gestionnaire.offer(FileManifest.from_file(gros), "pair", "in")
    assert not gestionnaire.should_auto_accept(volumineux, approuve)


def test_reception_ne_remplace_jamais_un_fichier(tmp_path):
    recus = tmp_path / "recus"
    recus.mkdir()
    (recus / "note.txt").write_text("contenu existant")

    fichier = tmp_path / "note.txt"
    fichier.write_bytes(b"nouveau contenu")
    gestionnaire = TransferManager(files_dir=recus)
    transfert = gestionnaire.offer(FileManifest.from_file(fichier), "pair", "in")
    gestionnaire.accept(transfert.transfer_id)

    assert transfert.path.name == "note (1).txt"
    assert (recus / "note.txt").read_text() == "contenu existant"


def test_integrite_rompue_ecarte_le_fichier(tmp_path):
    fichier = tmp_path / "donnees.bin"
    fichier.write_bytes(os.urandom(3000))
    manifest = FileManifest.from_file(fichier)
    manifest.sha256 = b"\x00" * 32          # condensat faux : reconstitution invalide

    gestionnaire = TransferManager(files_dir=tmp_path / "recus")
    transfert = gestionnaire.offer(manifest, "pair", "in")
    gestionnaire.accept(transfert.transfer_id)
    for index in range(manifest.chunk_count):
        from nkul.core.transfer.manifest import read_chunk
        brut = read_chunk(fichier, index, manifest.chunk_size)
        gestionnaire.write_chunk(transfert.transfer_id, index,
                                 encrypt_chunk(brut, manifest.key, index))

    assert transfert.state != COMPLET
    assert not transfert.path.exists()


# ============================================ transfert réel entre deux nœuds

@pytest.mark.asyncio
async def test_transfert_sans_ipfs(tmp_path):
    """
    Un fichier passe d'un nœud à l'autre sans démon IPFS.

    C'était impossible auparavant : la première version refusait tout transfert
    en l'absence d'IPFS.
    """
    alice, bob = await _paire(tmp_path, 18200)
    assert not alice.ipfs.available

    source = tmp_path / "document.pdf"
    contenu = b"%PDF-" + os.urandom(300_000)
    source.write_bytes(contenu)

    resultat = await alice.send_file("bob", source)
    assert resultat["fragments"] > 1
    await asyncio.sleep(6)

    recu = bob.transfers.get(resultat["transfer_id"])
    assert recu is not None
    assert recu.state == COMPLET, f"état {recu.state}, {recu.progress:.0%} reçu"
    assert recu.path.exists()
    assert recu.path.read_bytes() == contenu
    assert verify(recu.path, recu.manifest.sha256)
    assert recu.manifest.mime == "application/pdf"

    await alice.shutdown()
    await bob.shutdown()


@pytest.mark.asyncio
async def test_image_transmise_avec_vignette(tmp_path):
    """La vignette accompagne l'offre : le destinataire voit avant d'accepter."""
    from PIL import Image

    alice, bob = await _paire(tmp_path, 18210)
    image = tmp_path / "photo.png"
    Image.new("RGB", (1200, 800), (200, 60, 30)).save(image)

    resultat = await alice.send_file("bob", image)
    await asyncio.sleep(4)

    recu = bob.transfers.get(resultat["transfer_id"])
    assert recu.manifest.thumbnail is not None
    assert recu.manifest.width == 1200
    assert recu.state == COMPLET
    assert recu.path.read_bytes() == image.read_bytes()

    await alice.shutdown()
    await bob.shutdown()


@pytest.mark.asyncio
async def test_offre_refusee(tmp_path):
    """Un fichier refusé n'est jamais écrit sur le disque du destinataire."""
    alice, bob = await _paire(tmp_path, 18220)
    bob.registry.get(alice.identity.peer_id).trusted = False   # pas d'acceptation auto

    source = tmp_path / "inconnu.bin"
    source.write_bytes(os.urandom(50_000))
    resultat = await alice.send_file("bob", source)
    await asyncio.sleep(1.5)

    offre = bob.transfers.get(resultat["transfer_id"])
    assert offre.state == OFFERT, "le transfert aurait dû attendre une décision"

    await bob.respond_to_offer(offre.transfer_id, False)
    await asyncio.sleep(1.5)
    assert offre.state == REFUSE
    assert not list((tmp_path / "bob" / "files").glob("inconnu*"))

    await alice.shutdown()
    await bob.shutdown()


@pytest.mark.asyncio
async def test_cle_survit_au_redemarrage(tmp_path):
    """
    Non-régression sur le défaut le plus gênant : les clés ne vivaient qu'en
    mémoire, et un fichier reçu devenait irrécupérable après un redémarrage.
    """
    alice, bob = await _paire(tmp_path, 18230)
    source = tmp_path / "archive.zip"
    contenu = b"PK\x03\x04" + os.urandom(120_000)
    source.write_bytes(contenu)

    resultat = await alice.send_file("bob", source)
    await asyncio.sleep(4)
    assert bob.transfers.get(resultat["transfer_id"]).state == COMPLET

    await alice.shutdown()
    await bob.shutdown()

    # Bob redémarre : le transfert et sa clé doivent être retrouvés.
    bob2 = Kernel(_config(18234), tmp_path / "bob")
    rapport = await bob2.boot(PASS)
    assert rapport["transfers_restored"] >= 1

    restaure = bob2.transfers.get(resultat["transfer_id"])
    assert restaure is not None
    assert restaure.state == COMPLET
    assert restaure.manifest.key == resultat["manifest"].key
    assert restaure.path.read_bytes() == contenu

    await bob2.shutdown()


@pytest.mark.asyncio
async def test_transfert_lourd_sans_bannir_ni_bloquer(tmp_path):
    """
    Non-régression : transfert figé à quelques pour cent, puis nœud sourd.

    Les fragments passaient par le quota anti-inondation taillé pour des
    messages (50, puis 0,83/s) alors qu'un fichier en produit des centaines par
    seconde. Chaque fragment rejeté coûtait 0,5 point de réputation : une
    vingtaine suffisaient à BANNIR l'expéditeur, après quoi plus aucun de ses
    messages ne passait — ni fichier, ni texte, ni authentification. Et aucun
    fragment perdu n'était jamais redemandé.
    """
    import os
    import time as _time

    def config(port):
        return ConfigManager({
            "network": {"dht_port": port, "transport_port": port + 1000,
                        "transport_host": "127.0.0.1", "enable_dht": False,
                        "enable_lan_discovery": False, "enable_ipfs_discovery": False,
                        "keepalive_interval": 3600, "stun_servers": []},
            "ipfs": {"enabled": False}, "security": {"pow_difficulty": 2}})

    alice = Kernel(config(18910), tmp_path / "alice")
    bob = Kernel(config(18912), tmp_path / "bob")
    for noeud in (alice, bob):
        await noeud.boot(PASS)
        await noeud.start_background()
    for source, cible, nom in ((alice, bob, "bob"), (bob, alice, "alice")):
        source.registry.add(cible.identity.peer_id,
                            endpoint=f"127.0.0.1:{cible.transport.port}", source="m")
        source.registry.set_alias(cible.identity.peer_id, nom)
    await alice.connect("bob")
    await asyncio.sleep(1.0)

    offres = {}
    bob.bus.subscribe("transfer.offered",
                      lambda peer, transfer: offres.setdefault("id", transfer.transfer_id))

    fichier = tmp_path / "video.mp4"
    fichier.write_bytes(os.urandom(3 * 1024 * 1024))
    depart = _time.monotonic()
    envoi = await alice.send_file("bob", fichier)
    await asyncio.sleep(1.0)
    assert "id" in offres, "le destinataire doit recevoir l'offre (événement transfer.offered)"
    await bob.respond_to_offer(offres["id"], True)

    recu = None
    while _time.monotonic() - depart < 60:
        await asyncio.sleep(0.5)
        recu = bob.transfers.get(offres["id"])
        if recu is not None and recu.state == "complet":
            break

    assert recu is not None and recu.state == "complet", \
        f"transfert non terminé : {getattr(recu, 'state', 'absent')}"
    assert not bob.security.reputation.is_banned(alice.identity.peer_id), \
        "un transfert ne doit jamais bannir l'expéditeur"
    assert "RATE_LIMIT" not in bob.security.snapshot()["rejections"]

    # Et le nœud entend toujours.
    assert (await alice.send_text("bob", "après le transfert"))["delivered"]
    await asyncio.sleep(0.5)
    assert any("après le transfert" in m.content
               for m in bob.messages.conversation(alice.identity.peer_id, 5))

    await alice.shutdown()
    await bob.shutdown()


@pytest.mark.asyncio
async def test_arret_ne_laisse_ni_tache_ni_port(tmp_path):
    """Arrêter le nœud doit tout arrêter : tâches de fond et port d'écoute."""
    import socket

    config = ConfigManager({
        "network": {"dht_port": 18920, "transport_port": 19920,
                    "transport_host": "127.0.0.1", "enable_dht": False,
                    "enable_lan_discovery": True, "enable_ipfs_discovery": False,
                    "keepalive_interval": 60, "stun_servers": []},
        "ipfs": {"enabled": False}, "security": {"pow_difficulty": 1}})
    noeud = Kernel(config, tmp_path / "n")
    await noeud.boot(PASS)
    await noeud.start_background()
    await asyncio.sleep(0.5)
    await noeud.shutdown()
    await asyncio.sleep(0.5)

    restantes = [t for t in asyncio.all_tasks()
                 if not t.done() and t is not asyncio.current_task()
                 and "Kernel" in str(t.get_coro())]
    assert not restantes, f"tâches encore actives : {restantes}"

    prise = socket.socket()
    try:
        prise.bind(("127.0.0.1", 19920))          # doit être libre
    finally:
        prise.close()
