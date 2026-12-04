"""Correctifs 17.11 : rapport de bugs 17.10 de l'auteur (plantages, base fermée, appels…)."""
import gc
import os
import threading
import time

import pytest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")


@pytest.fixture(scope="module")
def app():
    from PyQt5.QtWidgets import QApplication
    return QApplication.instance() or QApplication([])


def _attendre(app, condition, delai=5.0):
    fin = time.monotonic() + delai
    while time.monotonic() < fin and not condition():
        app.processEvents()
        time.sleep(0.01)
    return condition()


# ================================================ plantages : ramasse-miettes

def _objets_qt_en_cycle(nombre, morts):
    """Des objets Qt pris dans des cycles de références ; leur mort est datée par fil."""
    from PyQt5.QtCore import QObject

    class Cyclique(QObject):
        def __init__(self):
            super().__init__()
            self.moi = self                       # cycle : seule la collecte le libère

        def __del__(self):
            morts.append(threading.get_ident())

    for _ in range(nombre):
        Cyclique()


def _allouer_dans_un_fil():
    def travail():
        dechets = []
        for i in range(200_000):                  # le solde d'allocations dépasse le seuil (2000)
            dechets.append([i])
            if len(dechets) > 10_000:
                dechets.clear()
    fil = threading.Thread(target=travail)
    fil.start()
    fil.join()
    return fil.ident


def test_sans_protection_la_collecte_survient_dans_un_autre_fil(app):
    """Le défaut d'origine : un objet Qt meurt dans le fil qui alloue (ici, pas l'interface)."""
    gc.enable()
    gc.collect()
    morts = []
    _objets_qt_en_cycle(50, morts)
    _allouer_dans_un_fil()
    assert morts, "la collecte automatique a eu lieu pendant le travail du fil"
    assert threading.get_ident() not in set(morts), "…et c'est ce fil-là qui a détruit les objets Qt"


def test_avec_protection_les_objets_qt_meurent_dans_le_fil_de_l_interface(app):
    from nkul.ui.qt.ramasse_miettes import RamasseMiettes
    gc.collect()
    garde = RamasseMiettes(intervalle_ms=50, balayage_s=0.3)
    try:
        assert not gc.isenabled()
        morts = []
        _objets_qt_en_cycle(50, morts)
        _allouer_dans_un_fil()
        assert morts == [], "aucune collecte hors du fil de l'interface"
        assert _attendre(app, lambda: len(morts) == 50, delai=5)
        assert set(morts) == {threading.get_ident()}, "toutes détruites dans le fil de l'interface"
    finally:
        garde.arreter()
        gc.enable()


# ================================================ micro à −70 dB (rapport 17.10)

def _faux_sounddevice(monkeypatch):
    from nkul.core.media import peripheriques as P

    class SD:
        def query_devices(self, *a):
            return [{"name": "Microphone (Realtek)", "max_input_channels": 2, "hostapi": 0},
                    {"name": "Microphone (Realtek)", "max_input_channels": 2, "hostapi": 1},
                    {"name": "Mix stéréo (Realtek)", "max_input_channels": 2, "hostapi": 0},
                    {"name": "Haut-parleurs", "max_input_channels": 0, "hostapi": 0}]

        def query_hostapis(self):
            return [{"name": "MME"}, {"name": "Windows WASAPI"}]

        class default:
            device = (0, 3)
    monkeypatch.setattr(P, "HAS_AUDIO", True)
    monkeypatch.setattr(P, "sounddevice", SD(), raising=False)
    return P


def test_canal_le_plus_fort_et_non_la_moyenne():
    import numpy as np
    from nkul.core.media.peripheriques import niveau_db, reduire_canaux
    t = np.arange(16000)
    voix = (np.sin(t / 7) * 6000).astype(np.int16)
    # Micro « stéréo » dont le second canal est en opposition de phase : la moyenne l'annulait.
    bloc = np.stack([voix, -voix], axis=1)
    assert niveau_db(bloc.mean(axis=1).astype("<i2").tobytes()) < -90
    assert niveau_db(reduire_canaux(bloc).astype("<i2").tobytes()) > -20
    vide = np.stack([np.zeros_like(voix), voix], axis=1)
    assert np.array_equal(reduire_canaux(vide), voix.astype(np.float32))


def test_sondage_trouve_le_micro_qui_capte(monkeypatch):
    import numpy as np
    P = _faux_sounddevice(monkeypatch)
    rng = np.random.default_rng(1)
    amplitude = {0: 2, 1: 5000, 2: 9000}            # MME muet, WASAPI capte, Mix stéréo très fort

    def ecouter(index):
        bloc = np.zeros((16000, 2), np.int16)
        bloc[:, 0] = (rng.standard_normal(16000) * amplitude[index]).astype(np.int16)
        return bloc
    resultats = P.sonder_micros(ecouter=ecouter)
    assert [r["index"] for r in resultats] == [2, 1, 0]
    meilleur = P.meilleur_micro(resultats)
    assert meilleur["index"] == 1, "« Mix stéréo » capte l'ordinateur, pas la voix"
    assert meilleur["choix"] == "Microphone (Realtek) [Windows WASAPI]"
    assert P.resoudre(meilleur["choix"], "entree") == 1, "l'interface précise est retrouvée"
    assert P.resoudre("Microphone (Realtek)", "entree") == 0
    assert P.meilleur_micro([dict(r, niveau_db=-75.0) for r in resultats]) is None


def test_chercheur_retient_l_interface_qui_capte(app, monkeypatch):
    _faux_sounddevice(monkeypatch)
    from PyQt5.QtWidgets import QComboBox
    from nkul.ui.qt.spectre import ChercheurMicro, remplir_micros
    liste = QComboBox()
    remplir_micros(liste, None)
    vus = []
    chercheur = ChercheurMicro(liste, apres=lambda m, cr: vus.append((m, cr)))
    chercheur._conclure([
        {"nom": "Microphone (Realtek)", "api": "Windows WASAPI", "index": 1, "niveau_db": -18.0,
         "choix": "Microphone (Realtek) [Windows WASAPI]", "defaut": False},
        {"nom": "Microphone (Realtek)", "api": "MME", "index": 0, "niveau_db": -71.0,
         "choix": "Microphone (Realtek) [MME]", "defaut": True}])
    assert liste.currentData() == "Microphone (Realtek) [Windows WASAPI]"
    assert vus and "Microphone (Realtek)" in vus[0][1]
    # Le choix mémorisé est relu au prochain affichage de la liste.
    autre = QComboBox()
    remplir_micros(autre, "Microphone (Realtek) [Windows WASAPI]")
    assert autre.currentData() == "Microphone (Realtek) [Windows WASAPI]"
    assert "absent" not in autre.currentText()


def test_fenetre_d_enregistrement_sans_clignotement_ni_chevauchement(app, tmp_path):
    from nkul.ui.qt.messages_ui import EnregistrementDialog
    from nkul.ui.qt.spectre import CONSEIL_MUET

    class Muet:
        def demarrer(self, rappel):
            pass

        def arreter(self):
            pass
    dialogue = EnregistrementDialog("djo", tmp_path / "v.ogg", sources={"micro": Muet()})
    dialogue.show()
    app.processEvents()
    assert not hasattr(dialogue, "voyant"), "plus de voyant rouge clignotant"
    dialogue.spectre.muet_change.emit(True)
    for _ in range(5):
        app.processEvents()
    assert dialogue.erreur.text() == CONSEIL_MUET
    spectre = dialogue.spectre.geometry()
    for widget in (dialogue.chrono, dialogue.erreur, dialogue.jauge):
        assert not spectre.intersects(widget.geometry()), f"{widget} recouvre le spectre"
    assert dialogue.spectre.height() == 56
    dialogue._annuler()


# ======================================= horodatage et écoute des vocaux (rapport 17.10)

def test_bulle_vocale_heure_et_statut_d_ecoute(app):
    import time as _t
    from nkul.core.transfer.manager import COMPLET, Transfer
    from nkul.core.transfer.manifest import FileManifest
    from nkul.ui.qt.widgets import MediaBubble

    def transfert(sens, lu_a=0):
        m = FileManifest(transfer_id="t" * 16, name="vocal.ogg", size=4000, mime="audio/ogg",
                         sha256=b"0" * 32, key=b"k" * 32, chunk_size=4000, chunk_count=1,
                         created_at=int(_t.mktime((2026, 10, 30, 14, 5, 0, 0, 0, -1))),
                         nature="vocal", duree_s=4.0)
        t = Transfer(manifest=m, peer_id="p" * 64, direction=sens, state=COMPLET)
        t.lu_a = lu_a
        return t
    envoye = MediaBubble(transfert("out"), True)
    assert envoye.pied.isVisibleTo(envoye) and envoye.pied.text() == "30/10/2026 14:05 · ✓ remis"
    lu = int(_t.mktime((2026, 10, 30, 14, 12, 0, 0, 0, -1)))
    assert MediaBubble(transfert("out", lu), True).pied.text() == "30/10/2026 14:05 · ✓✓ écouté le 30/10/2026 14:12"
    recu = MediaBubble(transfert("in"), False)
    assert recu.pied.text() == "30/10/2026 14:05 · ● non écouté"
    signaux = []
    recu.action.connect(lambda a, tid: signaux.append(a))
    recu._ecoute()
    assert signaux == ["ecoute"]


# ============================================== rapport du 06/11 (17.12)

def test_heure_et_date_sous_chaque_message(app):
    import time as _t
    from nkul.ui.qt.widgets import MessageBubble, horodatage
    ts = int(_t.mktime((2026, 11, 6, 7, 6, 0, 0, 0, -1)))
    assert horodatage(ts) == "06/11/2026 07:06"
    bulle = MessageBubble("Bonjour", True, ts, delivered=True)
    from PyQt5.QtWidgets import QLabel
    assert any(l.text().startswith("06/11/2026 07:06") for l in bulle.findChildren(QLabel))


def test_cadres_video_noirs_expliques(app):
    import time as _t
    from types import SimpleNamespace
    from nkul.ui.qt.calls import CallPanel

    panneau = CallPanel()
    session = SimpleNamespace(video=True, actif=True, peer_id="p" * 64)
    panneau.session = session
    panneau.nom = "eric"
    panneau._vu_locale = panneau._vu_distante = False
    panneau._debut_video = _t.monotonic() - 10            # dix secondes sans image
    panneau._expliquer_cadres_noirs()
    assert "aucune image" in panneau.image_locale.text()
    assert "Aucune image de eric" in panneau.image_distante.text()
    assert "même ordinateur" in panneau.image_distante.text()
    panneau._vu_distante = True                           # l'image arrive : plus d'explication
    panneau.image_distante.setText("")
    panneau._expliquer_cadres_noirs()
    assert panneau.image_distante.text() == ""


# ===================== plantage du 06/11 : flux audio détruits par le ramasse-miettes

class _FluxFactice:
    ouverts = []

    def __init__(self, *a, callback=None, finished_callback=None, **kw):
        self.callback, self.fini = callback, finished_callback
        self.ferme = False
        import weakref
        _FluxFactice.ouverts.append(weakref.ref(self))     # sans le retenir

    def start(self):
        pass

    def stop(self):
        pass

    def close(self):
        self.ferme = True

    def __del__(self):
        # Ce que fait sounddevice : fermer le flux PortAudio au ramassage —
        # dans le fil de la collecte, pendant que le pilote joue peut-être.
        _FluxFactice.detruits = getattr(_FluxFactice, "detruits", 0) + 1


def test_son_de_notification_ferme_explicitement_jamais_par_le_ramasse_miettes(app, monkeypatch):
    import sys
    import types
    faux = types.SimpleNamespace(OutputStream=_FluxFactice, CallbackStop=Exception)
    monkeypatch.setitem(sys.modules, "sounddevice", faux)
    from nkul.core.media import peripheriques
    from nkul.ui.qt.sons import Sons
    gc.collect()
    _FluxFactice.ouverts, _FluxFactice.detruits = [], 0
    sons = Sons(None)
    sons.disponible = True
    assert sons.jouer("message")
    gc.collect()
    assert _FluxFactice.detruits == 0, "un son en cours n'est jamais détruit par la collecte"
    assert len(peripheriques.FLUX_OUVERTS) >= 1
    lecture = sons._en_cours[0]
    lecture._fini.set()                        # le pilote a fini de jouer
    sons.ranger()                              # fil de l'interface : fermeture explicite
    flux = _FluxFactice.ouverts[-1]()
    assert flux is not None and flux.ferme and not sons._en_cours
    assert flux not in peripheriques.FLUX_OUVERTS


def test_micro_abandonne_n_est_pas_ferme_par_le_ramasse_miettes(monkeypatch):
    from nkul.core.media import peripheriques as P

    class Faux:
        def RawInputStream(self, **kw):
            return _FluxFactice(**kw)

        def query_devices(self, *a):
            return {"name": "Micro", "default_samplerate": 16000, "max_input_channels": 1}
    monkeypatch.setattr(P, "HAS_AUDIO", True)
    monkeypatch.setattr(P, "sounddevice", Faux(), raising=False)
    monkeypatch.setattr(P, "resoudre", lambda nom, genre: None)
    gc.collect()                               # restes du test précédent
    _FluxFactice.ouverts, _FluxFactice.detruits = [], 0
    source = P.SourceMicro()
    source.demarrer(lambda pcm: None)
    source.boucle = source                     # cycle, comme le rappel qui tient l'objet
    import weakref
    temoin = weakref.ref(source._flux)
    del source
    _FluxFactice.ouverts = []
    gc.collect()
    flux = temoin()
    assert flux is not None, "le flux d'un micro abandonné n'est pas détruit par la collecte"
    assert not flux.ferme and flux in P.FLUX_OUVERTS
    P.relacher(flux)
