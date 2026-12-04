"""
Barrière « l'appel passe » — exécutée après chaque lot de modifications.

Deux fenêtres NKUL réelles sur la même machine, avec les RÉGLAGES PAR DÉFAUT
(config.json) : découverte locale, STUN, ouverture de port sur la box. Le
réseau reproduit une box domestique ordinaire :

  • un serveur STUN qui répond l'adresse publique de la box ;
  • une box qui ouvre les ports demandés (UPnP / NAT-PMP simulés) ;
  • l'« épingle » à sens unique : un paquet envoyé à l'adresse publique de la
    box revient bien sur la machine, mais sous une autre adresse source, et
    les réponses vers celle-ci se perdent. C'est ce qui rendait les appels
    muets en 17.1.

On clique « Appeler » dans la fenêtre comme le ferait l'utilisateur ; micro,
haut-parleur et caméra sont simulés (ce conteneur n'en a pas). Alice appelle
Bob en audio, puis Bob appelle Alice en vidéo. Chaque appel dure assez
longtemps pour franchir toutes les échéances de la recherche de chemin.

Sortie : une ligne « BARRIÈRE <appel> : OK|ÉCHEC — détail » par appel.
"""
import asyncio, json, os, socket, struct, sys, tempfile, time
from pathlib import Path

RACINE = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(RACINE)); sys.path.insert(0, str(RACINE / "tests" / "integration"))
os.environ["QT_QPA_PLATFORM"] = "offscreen"

from PyQt5.QtWidgets import QApplication, QDialog
app = QApplication([])
import qasync

from box_simulee import BoxSimulee
from test_calls import _FauxMicro, _FauxHautParleur, _FausseCamera
from nkul.core.kernel import ConfigManager, Kernel
from nkul.core.media import CallSession
import nkul.ui.qt.main_window as fenetre_principale
from nkul.ui.qt.main_window import MainWindow

# Les organes sont simulés : la vérification de la carte son est sans objet ici.
fenetre_principale.verifier_capacites = lambda parent=None: True

PUBLIQUE = "41.202.100.7"
DUREE_S = float(os.environ.get("NKUL_BARRIERE_DUREE", "13"))
MAGIC = 0x2112A442


class StunPublic(asyncio.DatagramProtocol):
    """Répond, comme un serveur STUN public, l'adresse de la box."""

    def connection_made(self, t):
        self.t = t

    def datagram_received(self, data, addr):
        port = 40000 + addr[1] % 20000
        v = struct.pack(">BBH", 0, 1, port ^ (MAGIC >> 16)) + bytes(
            x ^ y for x, y in zip(socket.inet_aton(PUBLIQUE), struct.pack(">I", MAGIC)))
        a = struct.pack(">HH", 0x0020, len(v)) + v
        self.t.sendto(struct.pack(">HHI", 0x0101, len(a), MAGIC) + data[8:20] + a, addr)


def epingle_a_sens_unique():
    """Tout paquet média vers l'adresse publique ressort par 127.0.0.5, sans retour."""
    renvoi = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    renvoi.bind(("127.0.0.5", 0))
    renvoi.setblocking(False)
    lier = CallSession.bind

    async def bind(self, host="0.0.0.0", port=0):
        obtenu = await lier(self, host, port)
        reel = self._transport.sendto

        def envoyer(donnees, adresse):
            if adresse[0] == PUBLIQUE:
                try:
                    renvoi.sendto(donnees, ("127.0.0.1", adresse[1]))
                except OSError:
                    pass
                return
            reel(donnees, adresse)

        self._transport.sendto = envoyer
        return obtenu

    CallSession.bind = bind


def config(port, stun):
    base = json.loads((RACINE / "config.json").read_text())
    base["network"].update({"dht_port": port, "transport_port": port + 1000,
                            "enable_dht": False, "enable_ipfs_discovery": False,
                            "stun_servers": stun})
    base["ipfs"]["enabled"] = False
    return ConfigManager(base)


async def accepter_dialogues():
    while True:
        await asyncio.sleep(0.1)
        for d in [w for w in app.topLevelWidgets() if isinstance(w, QDialog) and w.isVisible()]:
            d.accept()


async def un_appel(nom, appelant, fenetre, appele, video, hp, images):
    # Organes neufs à chaque appel, comme le fait le noyau avec les vrais.
    for k, f, c in ((appelant, 440, (0, 0, 255)), (appele, 660, (0, 255, 0))):
        k._source_micro = _FauxMicro(f)
        hp[k] = k._sortie_son = _FauxHautParleur()
        k._source_camera = _FausseCamera(c)
        images[k] = 0
    fenetre.active_kind, fenetre.active_id = "peer", appele.identity.peer_id
    debut = time.monotonic()
    await fenetre.place_call(video)
    for _ in range(100):
        await asyncio.sleep(0.1)
        sessions = [next(iter(k.calls.values()), None) for k in (appelant, appele)]
        if all(s is not None and s.actif for s in sessions):
            break
    etabli = time.monotonic() - debut
    depart = {k: (hp[k].audibles, images[k]) for k in (appelant, appele)}
    await asyncio.sleep(DUREE_S)
    problemes, details = [], []
    for k in (appelant, appele):
        s = next(iter(k.calls.values()), None)
        if s is None or not s.actif:
            problemes.append("appel terminé ou absent chez "
                             f"{'appelant' if k is appelant else 'appelé'}")
            continue
        sons = hp[k].audibles - depart[k][0]
        vues = images[k] - depart[k][1]
        # Le correspondant parle (syllabes et pauses). Le gain automatique
        # ramène sa voix forte vers −20 dBFS : les attaques et chutes de
        # syllabe passent alors sous le seuil d'« audible » (mesuré : 91 % des
        # trames parlées le restent avant tout réseau). On exige 70 %.
        autre = appele if k is appelant else appelant
        attendu_sons = int(DUREE_S * 50 * 0.7 * getattr(autre._source_micro, "taux_actif", 1.0))
        media = getattr(s, "media", None) or {}
        audio = media.get("audio").etat() if media.get("audio") else {}
        vid = media.get("video").etat() if media.get("video") else {}
        details.append(f"{'appelant' if k is appelant else 'appelé'} : {sons} trames audibles"
                       + (f", {vues} images" if video else "") + f", chemin {s.chemin}"
                       + f", voix {audio.get('codec', '?')}"
                       + f" [micro {audio.get('trames_micro', 0)} · envoyées {audio.get('trames_envoyees', 0)}"
                       + f" · reçues {audio.get('trames_recues', 0)} · jouées {audio.get('trames_jouees', 0)}"
                       + f" · cycles HP {hp[k].total} · {audio.get('duree_trame_ms', 0)} ms/trame]"
                       + (f", image {vid.get('encodeur', '?')} {vid.get('resolution', '')}"
                          f" (cède à la voix : {vid.get('cede_a_la_voix', 0)})" if video else ""))
        if sons < attendu_sons:
            problemes.append(f"son insuffisant ({sons} < {attendu_sons})")
        if video and vues < DUREE_S * 5:
            problemes.append(f"image insuffisante ({vues})")
    print(f"BARRIÈRE {nom} : {'OK' if not problemes else 'ÉCHEC'} — établi en {etabli:.1f} s ; "
          + " ; ".join(details + problemes), flush=True)
    s = next(iter(appelant.calls.values()), None)
    if s is not None:
        await appelant.end_call(s.call_id)
    await asyncio.sleep(1.0)


async def main():
    boucle = asyncio.get_running_loop()
    tr, _ = await boucle.create_datagram_endpoint(StunPublic, local_addr=("127.0.0.1", 0))
    stun = [["127.0.0.1", tr.get_extra_info("sockname")[1]]]
    epingle_a_sens_unique()
    box = await BoxSimulee(adresse_externe=PUBLIQUE).demarrer()
    dossier = Path(tempfile.mkdtemp())
    alice = Kernel(config(18680, stun), dossier / "alice")
    bob = Kernel(config(18682, stun), dossier / "bob")
    for k in (alice, bob):
        k._fabrique_mapper = box.mapper
    ra, rb = await alice.boot("p"), await bob.boot("p")
    await alice.start_background()
    await bob.start_background()
    for s_, c_, n in ((alice, bob, "bob"), (bob, alice, "alice")):
        s_.registry.add(c_.identity.peer_id, endpoint=f"127.0.0.1:{c_.transport.port}",
                        source="manuel")
        s_.registry.set_alias(c_.identity.peer_id, n)
    fa, fb = MainWindow(alice, None, ra), MainWindow(bob, None, rb)
    fa.show(); fb.show()
    tache = asyncio.ensure_future(accepter_dialogues())
    await alice.connect("bob")
    for _ in range(60):
        await asyncio.sleep(0.1)
        if alice.registry.resolve("bob").authenticated and bob.registry.resolve("alice").authenticated:
            break
    hp, images = {}, {}
    for k in (alice, bob):
        k.bus.subscribe("call.video_remote",
                        lambda session, image, k=k: images.__setitem__(k, images.get(k, 0) + 1))
    await un_appel("audio Alice → Bob", alice, fa, bob, False, hp, images)
    await un_appel("vidéo Bob → Alice", bob, fb, alice, True, hp, images)
    from nkul.core import erreurs
    print(f"ERREURS INTERNES : {len(erreurs.recentes(50))}", flush=True)
    tache.cancel()
    for f in (fa, fb):
        f._closing = True
        f._timer.stop()
        f.hide()
    await alice.shutdown(); await bob.shutdown(); await box.arreter()


boucle = qasync.QSelectorEventLoop(app)
asyncio.set_event_loop(boucle)
with boucle:
    boucle.run_until_complete(main())
