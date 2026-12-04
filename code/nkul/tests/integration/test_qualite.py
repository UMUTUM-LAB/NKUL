"""
tests/integration/test_qualite.py — Qualité audio et vidéo (lot 2, 17.3).

Codecs modernes réellement employés, débit tenu, images clés réclamées après
une perte, redondance audio qui répare les trames perdues, compatibilité avec
les versions antérieures, plafond de résolution, latence contenue.

    pytest tests/integration/test_qualite.py -v
"""

from __future__ import annotations

import asyncio
import random
import sys
import time
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
sys.path.insert(0, str(Path(__file__).resolve().parent))

np = pytest.importorskip("numpy")
av = pytest.importorskip("av")

from nkul.core.crypto.identity import Identity  # noqa: E402
from nkul.core.media import CallSession, derive_media_key  # noqa: E402
from nkul.core.media import codecs  # noqa: E402
from nkul.core.media.flow import PALIERS, RateController  # noqa: E402
from nkul.core.media.pipeline import AudioPipeline, VideoPipeline, codecs_locaux  # noqa: E402
from nkul.services.rendezvous import shared_secret  # noqa: E402
from test_calls import _FauxHautParleur, _FauxMicro  # noqa: E402


class CameraMobile:
    """Caméra synthétique : une scène qui bouge, pour que l'encodeur travaille."""

    def __init__(self, largeur=1280, hauteur=720, couleur=(40, 160, 220)):
        self.largeur, self.hauteur, self.couleur, self.n = largeur, hauteur, couleur, 0

    def ouvrir(self):
        pass

    def lire(self):
        self.n += 1
        image = np.zeros((self.hauteur, self.largeur, 3), np.uint8)
        image[:, :, 0] = (np.arange(self.largeur)[None, :] // 4 + self.n * 3) % 256
        image[:, :, 1] = (np.arange(self.hauteur)[:, None] // 3 + self.n) % 256
        x = (self.n * 9) % (self.largeur - 200)
        image[self.hauteur // 3:self.hauteur // 3 + 160, x:x + 200] = self.couleur
        time.sleep(0.005)
        return image

    def fermer(self):
        pass


def _paire(nom, codecs_a=None, codecs_b=None):
    a_id, b_id = Identity.generate(), Identity.generate()
    cle = derive_media_key(shared_secret(a_id, b_id.peer_id), nom)
    a = CallSession(nom, "b", cle, sortant=True, video=True)
    b = CallSession(nom, "a", cle, sortant=False, video=True)
    a.codecs_distants = codecs_b or codecs_locaux()
    b.codecs_distants = codecs_a or codecs_locaux()
    return a, b


async def _demarrer(a, b):
    pa, pb = await a.bind("127.0.0.1"), await b.bind("127.0.0.1")
    a.set_remote("127.0.0.1", pb)
    b.set_remote("127.0.0.1", pa)
    await a.start()
    await b.start()


# =================================================================== codecs

def test_codecs_modernes_disponibles_et_annonces():
    dispo = codecs.inventaire()
    assert dispo["opus"] and dispo["vp9"] and dispo["h264"], dispo
    annonce = codecs_locaux()
    assert "opus" in annonce[:4], "les versions < 17.3 ne lisent que 4 éléments"
    assert "v2" in annonce and "vp9" in annonce and "red" in annonce


def test_choix_du_codec_video_commun():
    assert codecs.choisir_video(["vp9", "h264", "jpeg"], ["h264", "jpeg"]) == "h264"
    assert codecs.choisir_video(["vp9", "h264", "jpeg"], ["vp9", "h264", "jpeg"]) == "vp9"
    assert codecs.choisir_video(["vp9", "h264", "jpeg"], ["vp9", "h264"], "h264") == "h264"
    assert codecs.choisir_video(["vp9"], ["pcm", "opus"]) == "jpeg"


@pytest.mark.parametrize("nom,largeur,debit", [("vp9", 854, 620_000), ("vp9", 1280, 1_150_000),
                                               ("h264", 1280, 1_150_000)])
def test_encodeur_tient_le_debit(nom, largeur, debit):
    """Le débit produit reste à ±35 % de la consigne : l'image ne déborde plus du réseau."""
    camera = CameraMobile()
    hauteur = largeur * 9 // 16
    encodeur = codecs.EncodeurVideo(nom, largeur, hauteur, debit, 25)
    decodeur = codecs.DecodeurVideo(nom)
    total = decodees = 0
    for i in range(75):
        for donnees, _cle in encodeur.encoder(camera.lire(), forcer_cle=(i == 0)):
            total += len(donnees)
            decodees += decodeur.decoder(donnees) is not None
    produit = total * 8 / 3.0
    assert 0.65 * debit <= produit <= 1.35 * debit, f"{produit / 1000:.0f} kbit/s pour {debit // 1000}"
    assert decodees >= 70


def test_image_cle_sur_demande():
    encodeur = codecs.EncodeurVideo("vp9", 640, 360, 340_000, 20)
    camera = CameraMobile(640, 360)
    cles = [cle for i in range(10) for _d, cle in encodeur.encoder(camera.lire(), forcer_cle=(i in (0, 6)))]
    assert cles[0] and cles[6] and not any(cles[1:6])


def test_opus_par_pyav_sans_dll_separee():
    """Opus vient de PyAV (libopus embarquée) : plus besoin d'opus.dll sous Windows."""
    encodeur, decodeur = codecs.EncodeurOpus(24_000), codecs.DecodeurOpus()
    pcm = (np.sin(np.arange(320) * 0.15) * 9000).astype("<i2").tobytes()
    trames = [encodeur.encoder(pcm) for _ in range(50)]
    assert all(trames) and sum(map(len, trames)) * 8 / 1.0 < 40_000      # < 40 kbit/s
    assert len(decodeur.decoder(trames[-1])) == 640


# ================================================================== paliers

def test_paliers_de_360p_a_1080p():
    noms = [p.nom for p in PALIERS]
    for attendu in ("vidéo 1080p", "vidéo 720p", "vidéo 480p", "vidéo 360p", "audio seul"):
        assert attendu in noms
    regulateur = RateController(debit_initial=2_800_000)
    assert regulateur.palier().largeur == 1920
    regulateur.largeur_max = 1280                        # réglage « 720p » ou processeur lent
    assert regulateur.palier().largeur == 1280
    regulateur.debit = 450_000
    assert regulateur.palier().largeur == 640


# =========================================================== vidéo de bout en bout

async def _appel_video(a, b, duree=3.0, perte_fragments=None, reglages=None):
    boucle = asyncio.get_running_loop()
    recues = {"a": [], "b": []}
    va = VideoPipeline(a, boucle, source=CameraMobile(couleur=(0, 0, 255)),
                       on_distant=lambda im: recues["a"].append(im), reglages=reglages)
    vb = VideoPipeline(b, boucle, source=CameraMobile(couleur=(0, 255, 0)),
                       on_distant=lambda im: recues["b"].append(im), reglages=reglages)
    a._on_video = lambda _s, p: va.recevoir(p)
    b._on_video = lambda _s, p: vb.recevoir(p)
    if perte_fragments is not None:
        reel = a._transport.sendto

        def perdre(d, adr):
            if d[0] == 1 and perte_fragments():                # voie vidéo
                return
            reel(d, adr)
        a._transport.sendto = perdre
    va.demarrer()
    vb.demarrer()
    await asyncio.sleep(duree)
    va.arreter()
    vb.arreter()
    return va, vb, recues


@pytest.mark.asyncio
async def test_appel_video_vp9_de_bout_en_bout():
    a, b = _paire("qual-video-0001")
    await _demarrer(a, b)
    a.debit.debit = b.debit.debit = 800_000
    va, vb, recues = await _appel_video(a, b)
    assert va.codec == vb.codec == "vp9"
    assert len(recues["b"]) >= 30 and len(recues["a"]) >= 30
    image = recues["b"][-1]
    h = image.shape[0]                                   # le palier peut être 360p, 480p ou 720p
    centre = image[h // 3 + h * 80 // 720, :].reshape(-1, 3)   # milieu du rectangle, quelle que soit la taille
    assert any(abs(int(p[2]) - 255) < 40 and int(p[1]) < 60 for p in centre), \
        "Bob doit voir la scène d'Alice (rectangle rouge)"
    await a.stop()
    await b.stop()


@pytest.mark.asyncio
async def test_image_perdue_image_cle_reclamee_et_flux_repris():
    """Une image perdue fausserait les suivantes : on réclame une image clé, l'image revient."""
    a, b = _paire("qual-video-0002")
    await _demarrer(a, b)
    a.debit.debit = b.debit.debit = 500_000
    compteur = {"n": 0}

    def perdre():
        compteur["n"] += 1
        return compteur["n"] in (60, 61, 140)            # quelques fragments, en plein flux
    va, vb, recues = await _appel_video(a, b, duree=4.0, perte_fragments=perdre)
    assert vb.stats["demandes_cle"] >= 1, vb.etat()
    assert va.stats["images_cles"] >= 2, "l'émetteur doit avoir répondu par une image clé"
    assert len(recues["b"]) >= 40, "le flux doit reprendre"
    await a.stop()
    await b.stop()


@pytest.mark.asyncio
async def test_compatibilite_avec_une_version_anterieure():
    """Un correspondant en 17.2 n'annonce ni « v2 » ni VP9 : il reçoit du JPEG, comme avant."""
    ancien = ["pcm", "opus"]
    a, b = _paire("qual-video-0003", codecs_a=ancien, codecs_b=ancien)
    await _demarrer(a, b)
    va, vb, recues = await _appel_video(a, b, duree=2.0)
    assert va.codec == "jpeg" and not va.v2
    assert len(recues["b"]) >= 15
    await a.stop()
    await b.stop()


@pytest.mark.asyncio
async def test_resolution_plafonnee_par_le_reglage():
    a, b = _paire("qual-video-0004")
    await _demarrer(a, b)
    a.debit.debit = b.debit.debit = 2_800_000
    va, vb, _ = await _appel_video(a, b, duree=1.5, reglages={"resolution_max": "480p"})
    largeur = int(va.stats["resolution"].split("×")[0])
    # Le plafond est tenu ; le processeur, s'il peine, peut descendre plus bas.
    assert 426 <= largeur <= 854, va.stats
    await a.stop()
    await b.stop()


@pytest.mark.asyncio
async def test_processeur_lent_fait_baisser_la_resolution(monkeypatch):
    a, b = _paire("qual-video-0005")
    await _demarrer(a, b)
    a.debit.debit = b.debit.debit = 1_500_000
    encoder = codecs.EncodeurVideo.encoder

    def lent(self, image, forcer_cle=False):
        time.sleep(0.03 if self.largeur >= 1280 else 0.0)  # 720p : 30 ms pour 33 de budget
        return encoder(self, image, forcer_cle)
    monkeypatch.setattr(codecs.EncodeurVideo, "encoder", lent)
    monkeypatch.setattr("nkul.core.media.pipeline.time.monotonic",
                        lambda _m=time.monotonic: _m() + 10.0)   # pas d'attente de 3 s
    va, vb, _ = await _appel_video(a, b, duree=2.5)
    assert a.debit.largeur_max < 1280, f"plafond {a.debit.largeur_max}"
    await a.stop()
    await b.stop()


# ============================================================= audio

@pytest.mark.asyncio
async def test_redondance_audio_repare_les_pertes():
    """Sous 12 % de perte, les copies jointes reconstituent des trames perdues."""
    a, b = _paire("qual-audio-0001")
    a.video = b.video = False
    await _demarrer(a, b)
    boucle = asyncio.get_running_loop()
    hp = _FauxHautParleur()
    pa = AudioPipeline(a, boucle, opus_distant=True, source=_FauxMicro(440),
                       sortie=_FauxHautParleur())
    pb = AudioPipeline(b, boucle, opus_distant=True, source=_FauxMicro(660), sortie=hp)
    a._on_frame = lambda _s, t: pa.recevoir(t)
    b._on_frame = lambda _s, t: pb.recevoir(t)
    assert pa.redondance_permise
    random.seed(4)
    reel = a._transport.sendto
    a._transport.sendto = lambda d, adr: None if (d[0] == 0 and random.random() < 0.12) else reel(d, adr)
    a.stats.perte_distante = 0.12          # ce que le rapport de Bob annoncera
    pa.demarrer()
    pb.demarrer()
    await asyncio.sleep(4.0)
    pa.arreter()
    pb.arreter()
    assert pb.stats["recuperees"] >= 10, pb.etat()
    assert pa.etat()["debit_audio"] <= 20_000, "le débit Opus est partagé avec la redondance"
    await a.stop()
    await b.stop()


@pytest.mark.asyncio
async def test_pas_de_latence_accumulee_apres_les_pertes():
    """Après chaque perte, le tampon de gigue se vide : la latence ne s'accumule plus."""
    a, b = _paire("qual-audio-0002")
    a.video = b.video = False
    await _demarrer(a, b)
    livrees = []
    b._on_frame = lambda _s, t: livrees.append(t.sequence)
    random.seed(5)
    reel = a._transport.sendto
    a._transport.sendto = lambda d, adr: None if (d[0] == 0 and random.random() < 0.08) else reel(d, adr)
    for i in range(250):
        a.send_frame(bytes([0]) + bytes(40))
        await asyncio.sleep(0.02)
    await asyncio.sleep(0.2)
    assert b.tampon.profondeur_ms <= 60, f"{b.tampon.profondeur_ms} ms restés dans le tampon"
    assert len(livrees) >= 200
    await a.stop()
    await b.stop()


def test_trafic_marque_temps_reel():
    import socket

    async def verifier():
        a, _b = _paire("qual-qos-000001")
        await a.bind("127.0.0.1")
        prise = a._transport.get_extra_info("socket")
        valeur = prise.getsockopt(socket.IPPROTO_IP, socket.IP_TOS)
        await a.stop()
        return valeur
    assert asyncio.run(verifier()) == 46 << 2


@pytest.mark.asyncio
async def test_trames_malformees_sans_effet():
    """
    Un correspondant malveillant (ou un bogue) envoie des trames forgées :
    redondance aux longueurs fausses, en-tête vidéo inconnu, données VP9
    aléatoires. Rien ne doit lever, rien ne doit être joué ou affiché de faux.
    """
    from nkul.core.media.packet import MediaPacket, AUDIO, VIDEO

    a, b = _paire("qual-fuzz-00001")
    boucle = asyncio.get_running_loop()
    audio = AudioPipeline(b, boucle, opus_distant=True, source=None, sortie=None)
    images = []
    video = VideoPipeline(b, boucle, source=CameraMobile(), on_distant=images.append)
    rng = random.Random(7)
    for i in range(3000):
        corps = bytes(rng.getrandbits(8) for _ in range(rng.randint(0, 300)))
        if i % 3 == 0:
            corps = bytes([2, rng.randint(0, 255)]) + corps          # redondance forgée
        paquet = MediaPacket(payload_type=AUDIO, sequence=i & 0xFFFF, timestamp=i, payload=corps)
        audio._sur_arrivee(paquet)
        audio.recevoir(paquet)
        audio._sur_perte(b, i)
        fragment = bytes([0, i & 0xFF, 0, 1]) + bytes([rng.choice([0, 1, 2, 3, 9]), rng.getrandbits(8)]) + corps
        video.recevoir(MediaPacket(payload_type=VIDEO, sequence=i & 0xFFFF, timestamp=i, payload=fragment))
    assert len(audio._copies) <= 64, "les copies forgées ne s'accumulent pas"
    assert all(hasattr(im, "shape") for im in images)
    await a.stop()
    await b.stop()
