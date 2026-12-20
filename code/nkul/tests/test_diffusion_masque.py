"""Réseau d'entreprise (rapport du 20/12) : diffusion vers le vrai sous-réseau, pas seulement le /24."""
from nkul.core.network import discovery as d


def _poser(adresses, masques):
    d._ADRESSES_LOCALES, d._ADRESSES_DEPUIS = set(adresses), 1e18
    d._MASQUES, d._MASQUES_DEPUIS = dict(masques), 1e18


def test_masque_connu():
    _poser({"127.0.0.1", "10.20.29.7"}, {"10.20.29.7": 22})
    cibles = d.PeerDiscovery.destinations_diffusion()
    assert "10.20.31.255" in cibles and "255.255.255.255" in cibles and "10.20.29.255" in cibles


def test_masque_inconnu_tailles_courantes():
    _poser({"172.16.5.9"}, {})
    cibles = d.PeerDiscovery.destinations_diffusion()
    for attendu in ("172.16.5.255", "172.16.7.255", "172.16.15.255", "172.16.255.255"):
        assert attendu in cibles, cibles


def test_masques_lus_sur_cette_machine():
    d._MASQUES = None
    m = d.masques_locaux()
    assert all(0 <= p <= 32 for p in m.values())


def teardown_module(_):
    d._ADRESSES_LOCALES, d._MASQUES = None, None
