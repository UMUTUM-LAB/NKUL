"""Banc : un fichier joint dans un groupe apparaît DANS le groupe, chez chacun."""
import sys, os, asyncio, tempfile
sys.path.insert(0, str(__import__('pathlib').Path(__file__).resolve().parents[2]))
os.environ['QT_QPA_PLATFORM'] = 'offscreen'
from pathlib import Path
from PyQt5.QtWidgets import QApplication
app = QApplication([])
import qasync
from nkul.core.kernel import ConfigManager, Kernel
from nkul.ui.qt.main_window import MainWindow

def cfg(p): return ConfigManager({'network':{'dht_port':p,'transport_port':p+1000,
  'transport_host':'127.0.0.1','enable_dht':False,'enable_lan_discovery':False,
  'enable_ipfs_discovery':False,'keepalive_interval':3600,'stun_servers':[]},
  'ipfs':{'enabled':False},'security':{'pow_difficulty':1}})

def bulles(fenetre):
    from nkul.ui.qt.widgets import MediaBubble
    return [b for b in fenetre.messages.findChildren(MediaBubble)]

async def main():
    d = Path(tempfile.mkdtemp())
    n = {nom: Kernel(cfg(19980 + 2 * i), d / nom) for i, nom in enumerate(('alice', 'eric', 'bob'))}
    rapports = {}
    for nom, k in n.items():
        rapports[nom] = await k.boot('p'); await k.start_background()
    for nom, k in n.items():
        for autre, j in n.items():
            if nom != autre:
                k.registry.add(j.identity.peer_id, endpoint=f"127.0.0.1:{j.transport.port}", source='manuel')
                k.registry.set_alias(j.identity.peer_id, autre)
    a = n['alice']
    for m in ('eric', 'bob'):
        await a.connect(m)
    await asyncio.sleep(1.2)
    # Vrai parcours : création, invitation, adhésion par le totem
    a.groups.create_group('famille', 'TotemAssezLong')
    for m in ('eric', 'bob'):
        inv = a.groups.build_invite('famille', n[m].identity.peer_id)
        a.security.prepare_outbound(inv, a.identity.signing_key)
        await a.transport.send(f"127.0.0.1:{n[m].transport.port}", inv.to_bytes())
    await asyncio.sleep(0.8)
    for m in ('eric', 'bob'):
        n[m].groups.join_group('famille', 'TotemAssezLong')
    gid = a.groups.get('famille').group_id
    print("  membres vus par Eric :", sorted(n['eric'].registry.get(p).label if n['eric'].registry.get(p) else 'moi'
                                            for p in n['eric'].groups.get(gid).members))

    wa = MainWindow(a, None, rapports['alice']); wa.show()
    we = MainWindow(n['eric'], None, rapports['eric']); we.show()
    wa.open_conversation('group', 'famille')
    we.open_conversation('group', 'famille')
    f = d / 'photo.jpg'; f.write_bytes(os.urandom(200_000))
    await wa.send_file(str(f)); await asyncio.sleep(1.5)

    for nom in ('eric', 'bob'):
        k = n[nom]
        recus = [t for t in k.transfers.all() if t.direction == 'in']
        dans_groupe = [m for m in k.messages.group_history(gid, 10) if m.msg_type == 'file']
        perso = [m for m in k.messages.conversation(a.identity.peer_id, 10) if m.msg_type == 'file']
        print(f"  {nom} : offre reçue={len(recus)} · rangée dans le groupe={bool(recus and recus[0].manifest.groupe_id == gid)}"
              f" · trace groupe={len(dans_groupe)} · trace personnelle={len(perso)} · état={recus[0].state if recus else '-'}")
    print(f"  fenêtre d'Eric, fil du groupe : {len(bulles(we))} fiche(s)")
    we.open_conversation('peer', a.identity.peer_id)
    print(f"  fenêtre d'Eric, fil personnel avec Alice : {len(bulles(we))} fiche(s)")
    print(f"  fenêtre d'Alice, fil du groupe : {len(bulles(wa))} fiche(s) (un envoi à 2 membres)")
    notes = [l.text() for l in wa.messages.findChildren(__import__('PyQt5.QtWidgets', fromlist=['QLabel']).QLabel)
             if 'Joint au groupe' in l.text()]
    print("  avis :", notes[-1][:100] if notes else "—")
    for w in (wa, we): w._closing = True; w._timer.stop(); w.hide()
    for k in n.values(): await k.shutdown()

loop = qasync.QSelectorEventLoop(app); asyncio.set_event_loop(loop)
with loop:
    loop.run_until_complete(main())
for x in app.topLevelWidgets(): x.deleteLater()
app.processEvents()
