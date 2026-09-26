"""Balayage : aucun événement réseau ne doit lancer de boucle Qt imbriquée."""
import sys, os, asyncio, tempfile; RACINE = __import__('pathlib').Path(__file__).resolve().parents[2]
sys.path.insert(0, str(RACINE)); sys.path.insert(0, str(RACINE / 'tests' / 'integration'))
os.environ['QT_QPA_PLATFORM']='offscreen'
from pathlib import Path
from PyQt5.QtWidgets import QApplication, QDialog
app = QApplication([])
import sentinelle_qt as sentinelle, qasync
import threading, time
import numpy as np
from nkul.core.kernel import ConfigManager

class FauxMicro:
    def __init__(self, f): self._stop = threading.Event()
    def demarrer(self, rappel):
        from nkul.core.media.devices import tonalite
        t = tonalite(440, amplitude=0.5)
        def b():
            while not self._stop.is_set(): rappel(t); time.sleep(0.02)
        threading.Thread(target=b, daemon=True).start()
    def arreter(self): self._stop.set()

class FauxHautParleur:
    def __init__(self): self._stop = threading.Event()
    def demarrer(self, fournir):
        def b():
            while not self._stop.is_set(): fournir(640); time.sleep(0.02)
        threading.Thread(target=b, daemon=True).start()
    def arreter(self): self._stop.set()

class FausseCamera:
    def __init__(self, c): self.c = c
    def ouvrir(self): pass
    def lire(self):
        i = np.zeros((240, 320, 3), np.uint8); i[:] = self.c; return i
    def fermer(self): pass

def cfg(p): return ConfigManager({'network':{'dht_port':p,'transport_port':p+1000,
  'transport_host':'0.0.0.0','enable_dht':False,'enable_lan_discovery':False,
  'enable_ipfs_discovery':False,'keepalive_interval':3600,'stun_servers':[]},
  'ipfs':{'enabled':False},'security':{'pow_difficulty':1}})
from nkul.core.kernel import Kernel
from nkul.ui.qt.main_window import MainWindow

def dialogues():
    return [w for w in app.topLevelWidgets() if isinstance(w, QDialog) and w.isVisible()]

async def main():
    d = Path(tempfile.mkdtemp())
    a = Kernel(cfg(19500), d/'a'); b = Kernel(cfg(19502), d/'b')
    ra = await a.boot('p'); await b.boot('p'); await a.start_background(); await b.start_background()
    for s_,c_,n in ((a,b,'bob'),(b,a,'alice')):
        s_.registry.add(c_.identity.peer_id, endpoint=f"127.0.0.1:{c_.transport.port}", source='m')
        s_.registry.set_alias(c_.identity.peer_id, n)
    w = MainWindow(a, None, ra); w.show()
    def etape(nom): print(f"  {nom:42} fautes cumulées : {len(sentinelle.FAUTES)}")

    await b.connect('alice'); await asyncio.sleep(1.2);            etape("1. Bob authentifie Alice")
    await a.connect('bob'); await asyncio.sleep(1.0);              etape("2. Alice authentifie Bob")
    await b.send_text('alice', 'bonjour'); await asyncio.sleep(0.5); etape("3. message reçu")
    f = d/'doc.txt'; f.write_text('contenu')
    await b.send_file('alice', f); await asyncio.sleep(0.8);       etape("4. fichier proposé")
    for x in dialogues(): x.reject()
    g = b.groups.create_group('cercle', 'TotemAssezLong')
    inv = b.groups.build_invite('cercle', a.identity.peer_id)
    b.security.prepare_outbound(inv, b.identity.signing_key)
    await b.transport.send(f"127.0.0.1:{a.transport.port}", inv.to_bytes()); await asyncio.sleep(0.6)
    etape("5. invitation de groupe reçue")
    for x in dialogues(): x.reject()
    for k in (a, b):
        k._source_micro = FauxMicro(440); k._sortie_son = FauxHautParleur(); k._source_camera = FausseCamera((9,9,9))
    r = await b.place_call('alice', video=True); await asyncio.sleep(0.8); etape("6. appel entrant (sonnerie)")
    for x in dialogues():
        if 'Incoming' in type(x).__name__: x.accept()
    await asyncio.sleep(2.2);                                       etape("7. appel décroché")
    await b.end_call(r['call_id']); await asyncio.sleep(0.8);        etape("8. raccrochage par le correspondant")
    for x in dialogues(): x.accept()
    a.lock(); await asyncio.sleep(0.3);                              etape("9. verrouillage")
    await b.send_text('alice', 'pendant le verrou'); await asyncio.sleep(0.5); etape("10. message pendant le verrou")
    # 11. l'écran de verrouillage disparaît, puis clic sur l'icône
    verrou = w._lock_dialog
    print(f"  écran de verrouillage : parent={verrou.parent()} visible={verrou.isVisible()}")
    verrou.hide(); w._reveler(); await asyncio.sleep(0.1)
    print(f"  après disparition + clic sur l'icône : visible={verrou.isVisible()}")
    verrou.passphrase.setText('p'); verrou._try(); await asyncio.sleep(0.3)
    print(f"  après déverrouillage : fenêtre visible={w.isVisible()} verrouillé={a.is_locked}")
    w._closing = True; w._timer.stop(); w.hide()
    await a.shutdown(); await b.shutdown()

loop = qasync.QSelectorEventLoop(app); asyncio.set_event_loop(loop)
with loop:
    loop.run_until_complete(main())
print(f"\n  BOUCLES QT IMBRIQUÉES DANS UNE TÂCHE : {len(sentinelle.FAUTES)}")
for nom, pile in sentinelle.FAUTES[:6]:
    print(f"   - {nom}"); [print("       " + l.split(', in ')[-1]) for l in pile]
for x in app.topLevelWidgets(): x.deleteLater()
app.processEvents()
