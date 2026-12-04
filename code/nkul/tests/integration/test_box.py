"""
tests/integration/test_box.py — Ouverture automatique du port sur la box.

Contre une box simulée (tests/integration/box_simulee.py) : NAT-PMP, UPnP,
refus, port réservé, baux permanents, CGNAT, double traduction — et les
réponses hostiles qu'un appareil quelconque du réseau local pourrait envoyer.
"""

from __future__ import annotations

import asyncio
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).parent))

from box_simulee import BoxSimulee  # noqa: E402

from nkul.core.kernel import ConfigManager, Kernel  # noqa: E402
from nkul.services.port_mapping import (  # noqa: E402
    PortMappingError, analyser_reponse_ssdp, est_privee, est_publique,
)

PASS = "phrase-de-test"


# ================================================================ protocoles

@pytest.mark.asyncio
async def test_natpmp_ouvre_et_referme():
    box = await BoxSimulee().demarrer()
    mapper = box.mapper()
    redirection = await mapper.ouvrir(9468, "TCP")
    assert redirection.methode == "NAT-PMP"
    assert redirection.port_externe == 9468
    assert redirection.adresse_externe == "41.202.100.7"
    assert ("TCP", 9468) in box.table
    await mapper.fermer_tout()
    assert box.table == {}, "le port doit être refermé à l'arrêt"
    await box.arreter()


@pytest.mark.asyncio
async def test_upnp_quand_natpmp_ne_repond_pas():
    box = await BoxSimulee(natpmp=False).demarrer()
    mapper = box.mapper()
    redirection = await mapper.ouvrir(9468, "TCP")
    assert redirection.methode == "UPnP"
    assert box.table[("TCP", 9468)]["client"], "l'adresse interne doit être transmise"
    await mapper.fermer_tout()
    assert box.table == {}
    await box.arreter()


@pytest.mark.asyncio
async def test_upnp_baux_permanents():
    """Erreur 725 : certaines box n'acceptent que des baux permanents."""
    box = await BoxSimulee(natpmp=False, baux_permanents=True).demarrer()
    redirection = await box.mapper().ouvrir(9468, "TCP")
    assert redirection.bail_s == 0
    await box.arreter()


@pytest.mark.asyncio
@pytest.mark.parametrize("natpmp", [True, False])
async def test_port_deja_reserve_refuse_clairement(natpmp):
    """
    Un port déjà réservé à un autre appareil n'est pas remplacé par un autre
    numéro : le nœud annonce ce port-là, une adresse incohérente ne mènerait
    nulle part.
    """
    box = await BoxSimulee(natpmp=natpmp, ports_reserves={9468}).demarrer()
    with pytest.raises(PortMappingError, match="réserve déjà le port 9468"):
        await box.mapper().ouvrir(9468, "TCP")
    # Rien ne doit rester ouvert au nom de NKUL : le port de substitution
    # proposé par la box lui a été rendu aussitôt.
    assert box.table == {}
    await box.arreter()


@pytest.mark.asyncio
async def test_aucune_box():
    box = await BoxSimulee(natpmp=False, upnp=False).demarrer()
    with pytest.raises(PortMappingError, match="UPnP"):
        await box.mapper().ouvrir(9468, "TCP")
    await box.arreter()


# ============================================================ verdicts honnêtes

@pytest.mark.asyncio
async def test_cgnat_detecte():
    """La box obtient une adresse de l'opérateur (100.64/10) : rien n'est joignable."""
    box = await BoxSimulee(adresse_externe="100.72.14.9").demarrer()
    mapper = box.mapper()
    await mapper.ouvrir(9468)
    assert mapper.diagnostic(None)["etat"] == "cgnat"
    await box.arreter()


@pytest.mark.asyncio
async def test_double_traduction_detectee():
    box = await BoxSimulee().demarrer()
    mapper = box.mapper()
    await mapper.ouvrir(9468)
    assert mapper.diagnostic("41.202.100.7")["etat"] == "ouvert"
    assert mapper.diagnostic("154.72.1.2")["etat"] == "double"
    await box.arreter()


def test_classification_des_adresses():
    assert est_publique("41.202.100.7")
    for adresse in ("192.168.1.1", "10.0.0.1", "100.72.14.9", "127.0.0.1", "", None):
        assert not est_publique(adresse), adresse
    assert est_privee("192.168.1.1") and not est_privee("41.202.100.7")


# ======================================================== réponses hostiles

def test_ssdp_location_etrangere_refusee():
    """
    N'importe quel appareil du réseau peut répondre à la découverte. Une
    description n'est acceptée que servie par celui qui a répondu, en local.
    """
    def reponse(lieu):
        return f"HTTP/1.1 200 OK\r\nLOCATION: {lieu}\r\n\r\n".encode()

    assert analyser_reponse_ssdp(reponse("http://192.168.1.1:5000/d.xml"), "192.168.1.1")
    # Redirection vers un tiers du réseau :
    assert analyser_reponse_ssdp(reponse("http://192.168.1.9/d.xml"), "192.168.1.1") is None
    # Redirection vers Internet :
    assert analyser_reponse_ssdp(reponse("http://41.202.100.7/d.xml"), "41.202.100.7") is None
    # Autre schéma :
    assert analyser_reponse_ssdp(reponse("file:///etc/passwd"), "192.168.1.1") is None


@pytest.mark.asyncio
async def test_description_avec_entites_refusee():
    """Pas de « bombe XML » : aucune déclaration d'entité n'est admise."""
    bombe = ('<?xml version="1.0"?><!DOCTYPE r [<!ENTITY a "aaaaaaaa">'
             '<!ENTITY b "&a;&a;&a;&a;&a;&a;&a;&a;">]><root>&b;</root>')
    box = await BoxSimulee(natpmp=False, description_hostile=bombe).demarrer()
    mapper = box.mapper()
    with pytest.raises(PortMappingError):
        await mapper.ouvrir(9468)
    assert any("illisible" in ligne for ligne in mapper.journal)
    await box.arreter()


@pytest.mark.asyncio
async def test_url_de_controle_hors_box_ignoree():
    """Une description qui renvoie les commandes vers un autre hôte est écartée."""
    detournee = BoxSimulee.DESCRIPTION.replace(
        "<controlURL>/ctl/IPConn</controlURL>",
        "<controlURL>http://192.168.1.66/ctl</controlURL>")
    box = await BoxSimulee(natpmp=False, description_hostile=detournee).demarrer()
    with pytest.raises(PortMappingError):
        await box.mapper().ouvrir(9468)
    assert box.table == {}
    await box.arreter()


# ================================================================== noyau

def _config(port, host="0.0.0.0", tor=False):
    return ConfigManager({
        "network": {"dht_port": port, "transport_port": port + 1000,
                    "transport_host": host, "enable_dht": False,
                    "enable_lan_discovery": False, "enable_ipfs_discovery": False,
                    "keepalive_interval": 3600, "stun_servers": []},
        "ipfs": {"enabled": False}, "security": {"pow_difficulty": 1},
        "tor": {"enabled": tor}})


async def _noeud(tmp_path, port, box, **options):
    noeud = Kernel(_config(port, **options), tmp_path / f"n{port}")
    noeud._fabrique_mapper = box.mapper
    await noeud.boot(PASS)
    await noeud.start_background()
    for _ in range(50):
        await asyncio.sleep(0.1)
        if noeud.etat_box.get("etat") != "non essayé":
            break
    return noeud


@pytest.mark.asyncio
async def test_noyau_ouvre_annonce_et_referme(tmp_path):
    from nkul.services import identity_card as carte

    box = await BoxSimulee().demarrer()
    noeud = await _noeud(tmp_path, 19140, box)
    assert noeud.etat_box["etat"] == "ouvert"
    assert noeud.adresse_publique == f"41.202.100.7:{noeud.transport.port}"
    assert ("TCP", noeud.transport.port) in box.table

    lue = carte.parse(carte.build(noeud.identity, "eric", noeud.adresse_a_partager(),
                                  None, noeud.adresse_publique_a_partager()))
    assert lue.endpoint_public == noeud.adresse_publique

    await noeud.shutdown()
    assert box.table == {}, "l'arrêt doit refermer le port sur la box"
    await box.arreter()


@pytest.mark.asyncio
async def test_noyau_n_annonce_rien_derriere_un_cgnat(tmp_path):
    box = await BoxSimulee(adresse_externe="100.72.14.9").demarrer()
    noeud = await _noeud(tmp_path, 19150, box)
    assert noeud.etat_box["etat"] == "cgnat"
    assert noeud.adresse_publique is None, "une adresse qui ne mène nulle part n'est pas annoncée"
    await noeud.shutdown()
    await box.arreter()


@pytest.mark.asyncio
@pytest.mark.parametrize("options", [{"host": "127.0.0.1"}, {"tor": True}])
async def test_noyau_n_ouvre_rien_en_local_ni_sous_tor(tmp_path, options):
    """Sous Tor, ouvrir un port révélerait l'adresse réelle du nœud."""
    box = await BoxSimulee().demarrer()
    noeud = await _noeud(tmp_path, 19160 + (10 if "tor" in options else 0), box, **options)
    assert noeud.etat_box["etat"] == "désactivé"
    assert box.table == {}
    await noeud.shutdown()
    await box.arreter()


# ================================================ deux adresses pour un pair

def test_ordre_des_adresses_selon_le_reseau():
    from nkul.core.network.transport import ordonner_adresses

    adresses = ["41.202.100.7:9468", "192.168.1.10:9468"]
    # Même réseau local : la locale d'abord.
    assert ordonner_adresses(adresses, {"192.168.1.23"})[0] == "192.168.1.10:9468"
    # Ailleurs : l'adresse Internet d'abord.
    assert ordonner_adresses(adresses, {"10.0.0.4"})[0] == "41.202.100.7:9468"


def test_adresses_de_repli_essayees_apres_la_principale():
    from nkul.core.network.transport import WebSocketTransport

    t = WebSocketTransport("0.0.0.0", 9000)
    t.adresses_propres = lambda: {"127.0.0.1", "192.168.1.23", "41.202.100.7"}
    t.ajouter_alternatives("41.202.100.9:9468", ["192.168.1.10:9468"])
    assert t._candidats("41.202.100.9:9468") == ["41.202.100.9:9468", "192.168.1.10:9468"]
    # Un voisin derrière NOTRE box, publié sous notre IP publique : sa locale
    # passe avant l'adresse publique, que la box ne renvoie pas vers l'intérieur.
    t.ajouter_alternatives("41.202.100.7:9470", ["192.168.1.10:9470"])
    assert t._candidats("41.202.100.7:9470") == [
        "127.0.0.1:9470", "192.168.1.10:9470", "41.202.100.7:9470"]


@pytest.mark.asyncio
async def test_annuaire_publie_les_deux_adresses():
    from nkul.core.crypto.identity import Identity
    from nkul.core.network.discovery import PeerDiscovery
    from nkul.core.network.registry import PeerRegistry

    class AnnuaireFactice:
        available = True

        def __init__(self):
            self.valeurs = {}

        async def announce(self, peer_id, valeur):
            self.valeurs[peer_id] = valeur
            return True

        async def resolve(self, peer_id):
            return self.valeurs.get(peer_id)

    annuaire = AnnuaireFactice()
    identite = Identity.generate()
    emetteur = PeerDiscovery(identity=identite, registry=PeerRegistry(), dht=annuaire,
                             ipfs=None, transport_port=9468, enable_lan=False)
    emetteur.adresse_publique = "41.202.100.7:9468"
    await emetteur.announce_dht()
    assert annuaire.valeurs[identite.peer_id].endswith(",41.202.100.7:9468")

    replis = {}
    lecteur = PeerDiscovery(identity=Identity.generate(), registry=PeerRegistry(),
                            dht=annuaire, ipfs=None, transport_port=9470, enable_lan=False)
    lecteur.enregistrer_alternatives = lambda p, a: replis.update({p: a})
    principale = await lecteur.resolve(identite.peer_id)
    assert principale and replis.get(principale), "l'autre adresse doit servir de repli"
    assert len({principale, *replis[principale]}) == 2


def test_carte_ancienne_sans_adresse_publique():
    """Une carte produite avant cette version reste lisible."""
    from nkul.core.crypto.identity import Identity
    from nkul.services import identity_card as carte

    identite = Identity.generate()
    lue = carte.parse(carte.build(identite, "ancien", "192.168.1.10:9468"))
    assert lue.endpoint == "192.168.1.10:9468" and lue.endpoint_public is None
