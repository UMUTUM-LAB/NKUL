"""Correctifs 17.14 — rapport de l'auteur du 13/11 (exécutable, Bluetooth, découverte) et chasse aux bugs."""
from __future__ import annotations

import asyncio
import socket
import sys
import types
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from nkul.core import erreurs  # noqa: E402
from nkul.core.network import proximite  # noqa: E402


# ============================================ Bluetooth : fils dédiés et journal

class LienTCP(proximite.LienBluetooth):
    """Le lien Bluetooth réel, dont seule la famille de socket change (TCP local)."""

    annuaire: dict[str, int] = {}

    def __init__(self, mac: str):
        super().__init__(5)
        self.mac = mac

    def _nouvelle_prise(self):
        return socket.socket(socket.AF_INET, socket.SOCK_STREAM)

    def _adresse_ecoute(self):
        return ("127.0.0.1", 0)

    async def start(self):
        await super().start()
        LienTCP.annuaire[self.mac] = self._serveur.getsockname()[1]

    def _cible(self, adresse):
        mac = proximite.lire_bt(adresse)
        return ("127.0.0.1", LienTCP.annuaire[mac[0]]) if mac and mac[0] in LienTCP.annuaire else None

    def _adresse_de(self, distant):
        # Les essais n'ont pas l'adresse MAC de l'appelant : on la lit dans son salut.
        port = f"{distant[1]:08X}"
        return proximite.ecrire_bt("DE:AD:" + ":".join(port[i:i + 2] for i in range(0, 8, 2)))


@pytest.fixture
def journal(tmp_path, monkeypatch):
    monkeypatch.setattr(erreurs, "_dossier", tmp_path)
    return tmp_path / "nkul-bluetooth.log"


@pytest.mark.asyncio
async def test_lien_bluetooth_par_fils_echange_dans_les_deux_sens(journal):
    a, b = LienTCP("AA:AA:AA:AA:AA:01"), LienTCP("BB:BB:BB:BB:BB:02")
    recus_a, recus_b = [], []

    async def chez_a(trame, origine):
        recus_a.append((trame, origine))

    async def chez_b(trame, origine):
        recus_b.append((trame, origine))
    a.on_message, b.on_message = chez_a, chez_b
    a.salut = lambda: proximite.MAGIC_SALUT + b"salut-de-a"
    b.salut = lambda: proximite.MAGIC_SALUT + b"salut-de-b"
    await a.start()
    await b.start()
    adresse_b = proximite.ecrire_bt("BB:BB:BB:BB:BB:02")
    assert await a.send(adresse_b, b"bonjour B")
    for _ in range(50):
        await asyncio.sleep(0.05)
        if recus_b:
            break
    assert recus_b and recus_b[0][0] == b"bonjour B", "trame reçue par le fil de lecture"
    # Réponse par la connexion entrante (B n'ouvre pas de seconde liaison).
    origine = recus_b[0][1]
    assert await b.send(origine, b"bonjour A")
    for _ in range(50):
        await asyncio.sleep(0.05)
        if recus_a:
            break
    assert recus_a and recus_a[0][0] == b"bonjour A"
    assert a.stats["connexions_sortantes"] == 1 and b.stats["connexions_entrantes"] == 1
    texte = journal.read_text(encoding="utf-8")
    for etape in ("écoute ouverte", "connexion vers", "connecté à", "connexion entrante",
                  "→ trame vers", "← trame de"):
        assert etape in texte, f"« {etape} » dans nkul-bluetooth.log"
    await a.stop()
    await b.stop()


@pytest.mark.asyncio
async def test_echec_de_connexion_bluetooth_est_journalise(journal):
    a = LienTCP("AA:AA:AA:AA:AA:03")
    await a.start()
    LienTCP.annuaire["CC:CC:CC:CC:CC:04"] = 1               # personne n'écoute
    assert not await a.send(proximite.ecrire_bt("CC:CC:CC:CC:CC:04"), b"x", delai_s=1)
    assert a.stats["echecs_connexion"] == 1
    assert "ÉCHEC de connexion vers bt://CCCCCCCCCC04/5" in journal.read_text(encoding="utf-8")
    await a.stop()


# ================================================ messages différés par IPFS

class _IPFSFaux:
    def __init__(self, magasin):
        self.magasin, self.available = magasin, True

    async def add_bytes(self, data):
        cle = f"cid{len(self.magasin)}"
        self.magasin[cle] = data
        return cle

    async def pin(self, cid):
        return True

    async def unpin(self, cid):
        return True

    async def cat(self, cid):
        return self.magasin.get(cid)


class _DHTFaux:
    def __init__(self, boites):
        self.boites, self.available = boites, True

    async def put_inbox(self, cle, valeur):
        self.boites[cle] = valeur
        return True

    async def get_inbox(self, cle):
        return self.boites.get(cle)

    async def stop(self):
        pass


def _config(port):
    from nkul.core.kernel import ConfigManager
    return ConfigManager({
        "network": {"dht_port": port, "transport_port": port + 1000,
                    "transport_host": "127.0.0.1", "enable_dht": False,
                    "enable_lan_discovery": False, "enable_ipfs_discovery": False,
                    "keepalive_interval": 3600, "stun_servers": []},
        "ipfs": {"enabled": False}, "security": {"pow_difficulty": 1}})


@pytest.mark.asyncio
async def test_message_differe_par_ipfs_releve_des_jours_plus_tard(tmp_path, monkeypatch):
    """
    17.14 — la relève ne relevait RIEN : le message déposé était scellé et
    jamais ouvert ; et il expirait au bout d'une heure, pour un dépôt de 7 jours.
    """
    import nkul.core.protocol.message as module_message
    from nkul.core.kernel import Kernel
    alice = Kernel(_config(19880), tmp_path / "alice")
    bob = Kernel(_config(19882), tmp_path / "bob")
    for k in (alice, bob):
        await k.boot("phrase-secrete-de-test")
    magasin, boites = {}, {}
    for k in (alice, bob):
        k.ipfs = k.offline.ipfs = _IPFSFaux(magasin)
        k.dht = _DHTFaux(boites)
    for x, y, nom in ((alice, bob, "bob"), (bob, alice, "alice")):
        p = x.registry.add(y.identity.peer_id, endpoint="127.0.0.1:1", source="manuel")
        x.registry.set_alias(y.identity.peer_id, nom)
        x._persist_peer(p)
    vrai = module_message.time
    monkeypatch.setattr(module_message, "time",
                        types.SimpleNamespace(time=lambda: vrai.time() - 2 * 86400))
    envoi = await alice.send_text("bob", "Déposé il y a deux jours.")
    monkeypatch.setattr(module_message, "time", vrai)
    assert not envoi["delivered"] and envoi["cid"], "déposé dans la boîte différée"
    assert boites, "annonce publiée dans l'annuaire"
    assert await bob.collect_offline() == 1
    assert any(m.content == "Déposé il y a deux jours." for m in
               bob.messages.conversation(alice.identity.peer_id, 5))
    assert await bob.collect_offline() == 0, "une seule fois"
    for k in (alice, bob):
        await k.shutdown()


# ======================================== découverte : diffusion, réponse, clone

def test_diffusion_par_chaque_reseau(monkeypatch):
    from nkul.core.network import discovery
    monkeypatch.setattr(discovery, "adresses_locales",
                        lambda: {"127.0.0.1", "192.168.43.17", "10.0.75.1", "169.254.3.4"})
    # Masques connus (/24, cas d'une box) : exactement une diffusion par réseau.
    # Masques plus larges : voir tests/test_diffusion_masque.py (rapport du 20/12).
    monkeypatch.setattr(discovery, "masques_locaux", lambda: {"192.168.43.17": 24, "10.0.75.1": 24})
    cibles = discovery.PeerDiscovery.destinations_diffusion()
    assert cibles[0] == "255.255.255.255"
    assert set(cibles) == {"255.255.255.255", "192.168.43.255", "10.0.75.255"}


@pytest.mark.asyncio
async def test_reponse_directe_et_identite_dupliquee(tmp_path):
    from nkul.core.crypto.identity import Identity
    from nkul.core.network.discovery import PeerDiscovery
    from nkul.core.network.registry import PeerRegistry
    moi = Identity.generate()
    envois = []

    class Udp:
        def sendto(self, donnees, cible):
            envois.append(cible)
    d = PeerDiscovery(identity=moi, registry=PeerRegistry(), dht=types.SimpleNamespace(available=False),
                      enable_dht=False, enable_ipfs=False)
    d._udp_transport = Udp()
    clones = []
    d.on_clone = clones.append
    import time as _t
    autre = Identity.generate()
    d._on_lan_announce({"peer_id": autre.peer_id, "port": 9468, "ts": int(_t.time())}, "192.168.43.20")
    assert ("192.168.43.20", d.broadcast_port) in envois, "réponse directe au nouveau venu"
    envois.clear()
    d._on_lan_announce({"peer_id": autre.peer_id, "port": 9468, "ts": int(_t.time()) + 1}, "192.168.43.20")
    assert not envois, "pas d'écho : une réponse au plus par période"
    # Notre identifiant, un autre lancement : le dossier a été copié.
    d._on_lan_announce({"peer_id": moi.peer_id, "port": 9468, "ts": int(_t.time()), "inst": "ailleurs"},
                       "192.168.43.30")
    assert clones == ["192.168.43.30"]
    d._on_lan_announce({"peer_id": moi.peer_id, "port": 9468, "ts": int(_t.time()), "inst": d.instance},
                       "192.168.43.17")
    assert clones == ["192.168.43.30"], "notre propre écho n'est pas un clone"


# ============================================================ pare-feu Windows

SORTIE_NETSH_FR = """
Nom de la règle :                       NKUL
----------------------------------------------------------------------
Activé :                                Oui
Direction :                             Entrée
Profils :                               Privé
Action :                                Autoriser
Programme :                             C:\\NKUL\\NKUL.exe

Nom de la règle :                       nkul.exe
----------------------------------------------------------------------
Activé :                                Oui
Direction :                             Entrée
Profils :                               Public
Action :                                Bloquer
Programme :                             C:\\NKUL\\NKUL.exe
"""


def test_parefeu_reconnait_le_blocage_sur_reseau_public(monkeypatch):
    from nkul.core import parefeu
    monkeypatch.setattr(parefeu, "concerne", lambda: True)
    monkeypatch.setattr(parefeu, "programme", lambda: r"C:\NKUL\NKUL.exe")
    monkeypatch.setattr(parefeu, "_netsh", lambda *a: (0, SORTIE_NETSH_FR))
    etat = parefeu.etat()
    assert not etat["autorise"] and etat["bloque"]
    monkeypatch.setattr(parefeu, "_netsh", lambda *a: (0, SORTIE_NETSH_FR.split("Nom de la règle :                       nkul.exe")[0]))
    etat = parefeu.etat()
    assert not etat["autorise"] and "publics" in etat["detail"]
    tous = SORTIE_NETSH_FR.split("Nom de la règle :                       nkul.exe")[0].replace("Privé", "Domaine,Privé,Public")
    monkeypatch.setattr(parefeu, "_netsh", lambda *a: (0, tous))
    assert parefeu.etat()["autorise"]
    commande = parefeu.commande_correction()
    assert "delete rule name=all" in commande and "profile=any" in commande


# ====================================================== exécutable et divers

def test_dossier_de_donnees_de_l_executable(monkeypatch, tmp_path):
    import importlib.util
    spec = importlib.util.spec_from_file_location("gui_nkul", Path(__file__).resolve().parents[2] / "gui.py")
    gui = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(gui)
    assert gui.dossier_donnees_par_defaut() == Path("."), "code source : inchangé"
    monkeypatch.setattr(gui, "EMPAQUETE", True)
    programme = tmp_path / "dist" / "NKUL"
    programme.mkdir(parents=True)
    monkeypatch.setattr(sys, "executable", str(programme / "NKUL.exe"))
    monkeypatch.setenv("LOCALAPPDATA", str(tmp_path / "local"))
    assert gui.dossier_donnees_par_defaut() == tmp_path / "local" / "NKUL", \
        "les données ne voyagent plus avec le programme"
    (programme / "identity.key").write_bytes(b"x")
    assert gui.dossier_donnees_par_defaut() == programme, "une installation existante est conservée"


def test_preuve_de_travail_inchangee_et_plus_rapide():
    import hashlib
    import os
    from nkul.core.security.manager import ProofOfWork
    for difficulte in (1, 2, 3, 4):
        p = ProofOfWork(difficulte)
        for _ in range(10):
            charge = os.urandom(32)
            nonce = p.solve(charge)
            assert hashlib.sha256(charge + str(nonce).encode()).hexdigest().startswith("0" * difficulte)
            assert p.verify(charge, nonce)


@pytest.mark.asyncio
async def test_commandes_console_ne_plantent_plus_sur_un_transfert_inconnu(tmp_path):
    from types import SimpleNamespace
    from nkul.core.kernel import Kernel
    from nkul.ui.console.commands import chat_cmds
    from nkul.ui.console.registry import CommandError
    k = Kernel(_config(19890), tmp_path / "k")
    await k.boot("phrase-secrete-de-test")
    for commande in (chat_cmds.AcceptCommand(), chat_cmds.RejectCommand()):
        with pytest.raises(CommandError):           # NameError avant 17.14
            await commande.execute(SimpleNamespace(kernel=k), ["inexistant"])
    await k.shutdown()


_APP = None


def test_accuse_de_lecture_mis_a_jour_sur_place():
    """17.14 — « ✓✓ lu » ne reconstruit plus la conversation : la bulle change seule."""
    from PyQt5.QtWidgets import QApplication
    global _APP
    # Gardée au niveau du module : une QApplication ramassée en fin de test
    # fait avorter le test Qt suivant.
    _APP = app = QApplication.instance() or QApplication(["test"])
    from nkul.ui.qt.widgets import MessageView
    vue = MessageView()
    bulle = vue.add_message("Bonjour", True, 1_700_000_000, delivered=False, message_id="m1")
    assert vue.bulles["m1"] is bulle
    avant = bulle.pied.text()
    bulle.maj_statut(delivered=True)
    remis = bulle.pied.text()
    bulle.maj_statut(lu=True)
    assert avant != remis != bulle.pied.text()
    assert "✓✓" in bulle.pied.text()
    vue.clear()
    assert not vue.bulles
    app.processEvents()


def test_bilan_des_composants_ne_plante_jamais(monkeypatch):
    from nkul.core import composants
    monkeypatch.setattr(composants, "COMPOSANTS", composants.COMPOSANTS + (
        ("module_qui_n_existe_pas", None, "fonction factice"),))
    manque = composants.manquants()
    assert any(r["module"] == "module_qui_n_existe_pas" for r in manque)
    assert "fonction factice" in composants.resume(manque)
    assert composants.resume([]) == "Tous les composants sont présents."


def test_verification_differee_sans_avortement_apres_fermeture():
    """
    17.14 — une fenêtre fermée dans les 4 s du démarrage : la vérification du
    pare-feu partait sur une boucle fermée, et l'exception dans un slot Qt
    faisait avorter le programme.
    """
    import time as _t
    from PyQt5.QtCore import QObject
    from PyQt5.QtWidgets import QApplication
    from nkul.ui.qt.main_window import MainWindow
    global _APP
    _APP = app = QApplication.instance() or QApplication(["test"])
    lances = []

    async def verification():
        lances.append(1)
    boucle = asyncio.new_event_loop()
    asyncio.set_event_loop(boucle)
    boucle.close()                                   # NKUL fermé entre-temps
    parent = QObject()
    MainWindow._plus_tard(parent, 10, verification)
    fin = _t.monotonic() + 0.3
    while _t.monotonic() < fin:
        app.processEvents()
    assert not lances
    # Fenêtre détruite avant l'échéance : rien ne part.
    asyncio.set_event_loop(asyncio.new_event_loop())
    parent = QObject()
    MainWindow._plus_tard(parent, 50, verification)
    parent.deleteLater()
    del parent
    fin = _t.monotonic() + 0.3
    while _t.monotonic() < fin:
        app.processEvents()
    assert not lances
    asyncio.get_event_loop().close()
    asyncio.set_event_loop(None)
