"""Banc : partage par lien de bout en bout dans l'interface, sous sentinelle."""
import sys, os, asyncio, tempfile, time, hashlib
RACINE = __import__('pathlib').Path(__file__).resolve().parents[2]
sys.path.insert(0, str(RACINE)); sys.path.insert(0, str(RACINE / 'tests' / 'integration'))
os.environ['QT_QPA_PLATFORM'] = 'offscreen'
from pathlib import Path
from PyQt5.QtWidgets import QApplication, QPushButton
app = QApplication([])
import sentinelle_qt as sentinelle, qasync
from nkul.core.kernel import ConfigManager, Kernel
from nkul.ui.qt.main_window import MainWindow
from nkul.ui.qt import partage as dialogues

def cfg(p): return ConfigManager({'network':{'dht_port':p,'transport_port':p+1000,
  'transport_host':'127.0.0.1','enable_dht':False,'enable_lan_discovery':False,
  'enable_ipfs_discovery':False,'keepalive_interval':3600,'stun_servers':[]},
  'ipfs':{'enabled':False},'security':{'pow_difficulty':2}})

async def main():
    d = Path(tempfile.mkdtemp())
    a = Kernel(cfg(19620), d/'alice'); b = Kernel(cfg(19622), d/'bob')
    ra = await a.boot('p'); rb = await b.boot('p')
    for k in (a, b): await k.start_background()
    for s_, c_, n in ((a, b, 'bob'), (b, a, 'alice')):
        s_.registry.add(c_.identity.peer_id, endpoint=f"127.0.0.1:{c_.transport.port}", source='manuel')
        s_.registry.set_alias(c_.identity.peer_id, n)
    await a.connect('bob'); await asyncio.sleep(1.0)
    wa = MainWindow(a, None, ra); wb = MainWindow(b, None, rb); wa.show(); wb.show()
    wa.open_conversation('peer', b.identity.peer_id); wb.open_conversation('peer', a.identity.peer_id)

    f = d/'concert.mp4'; f.write_bytes(os.urandom(1_500_000))
    await wa._creer_partage(str(f)); await asyncio.sleep(0.3)
    boite = [w for w in app.topLevelWidgets() if isinstance(w, dialogues.LienPartageDialog) and w.isVisible()]
    print("  dialogue du lien affiché :", bool(boite))
    boite[0]._envoyer(); await asyncio.sleep(1.0)

    boutons = [x for x in wb.messages.findChildren(QPushButton) if 'Télécharger' in x.text()]
    print("  bouton chez Bob :", boutons[0].text() if boutons else "aucun")
    from nkul.ui.qt.widgets import TexteCoupable, sans_coupure
    fiches = [sans_coupure(x.text()) for x in wb.messages.findChildren(TexteCoupable) if x.text().startswith("📎")]
    print("  fiche chez Bob :", fiches[0] if fiches else "aucune")
    dialogues.OuvrirLienDialog.exec_ = lambda self: dialogues.OuvrirLienDialog.Accepted
    boutons[0].click()
    debut = time.monotonic(); p = None
    while time.monotonic() - debut < 30:
        await asyncio.sleep(0.2)
        p = next(iter(b.essaim.partages.values()), None)
        if p and p.etat == 'terminé': break
    print("  téléchargement :", p.etat if p else "—",
          "· identique :", bool(p and p.chemin and hashlib.sha256(p.chemin.read_bytes()).digest()
                                == hashlib.sha256(f.read_bytes()).digest()))
    print("  barre d'état de Bob :", wb.statusBar().currentMessage()[:60])
    for w in (wa, wb): w._closing = True; w._timer.stop(); w.hide()
    await a.shutdown(); await b.shutdown()

loop = qasync.QSelectorEventLoop(app); asyncio.set_event_loop(loop)
with loop:
    loop.run_until_complete(main())
print(f"  BOUCLES QT IMBRIQUÉES DANS UNE TÂCHE : {len(sentinelle.FAUTES)}")
for nom, pile in sentinelle.FAUTES[:4]:
    print("   -", nom, pile[-1:] if pile else "")
for x in app.topLevelWidgets(): x.deleteLater()
app.processEvents()
