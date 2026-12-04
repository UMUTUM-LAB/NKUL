"""
tests/integration/test_relais.py — Adresse cachée par un relais (lot 6, 17.7).

    pytest tests/integration/test_relais.py -v

Trois nœuds : R sert de relais, B cache son adresse derrière R, A est un
correspondant ordinaire. On vérifie que A et B s'écrivent et que A n'apprend
JAMAIS une adresse de B : ni dans les enveloppes, ni par une connexion.
"""

from __future__ import annotations

import asyncio
import sys
import time
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
sys.path.insert(0, str(Path(__file__).resolve().parent))

from nkul.core.kernel import ConfigManager, Kernel  # noqa: E402

PASS = "phrase-secrete-de-test"


def _config(port: int, **extra) -> ConfigManager:
    base = {
        "network": {"dht_port": port, "transport_port": port + 1000,
                    "transport_host": "127.0.0.1", "enable_dht": False,
                    "enable_lan_discovery": False, "enable_ipfs_discovery": False,
                    "keepalive_interval": 3600, "stun_servers": []},
        "ipfs": {"enabled": False}, "security": {"pow_difficulty": 2},
        "relais": {"adresse_cachee": False, "proches": False, "pour_reseau_local": True},
    }
    for section, valeurs in extra.items():
        base.setdefault(section, {}).update(valeurs)
    return ConfigManager(base)


async def _authentifier(x, y, nom_y):
    p = x.registry.add(y.identity.peer_id, endpoint=f"127.0.0.1:{y.transport.port}", source="manuel")
    x.registry.set_alias(y.identity.peer_id, nom_y)
    x._persist_peer(p)
    await x.connect(nom_y)
    for _ in range(60):
        await asyncio.sleep(0.1)
        if x.registry.resolve(nom_y).authenticated:
            return True
    return False


async def _trio(tmp_path, port):
    r = Kernel(_config(port, relais={"servir": "contacts"}), tmp_path / "r")
    a = Kernel(_config(port + 2), tmp_path / "a")
    b = Kernel(_config(port + 4), tmp_path / "b")
    for k in (r, a, b):
        await k.boot(PASS)
        await k.start_background()
    # B connaît son relais ; R connaît B (contacts) ; A connaît B par sa seule clé.
    assert await _authentifier(b, r, "relais")
    assert await _authentifier(r, b, "bob")
    b.config.set("relais.serveurs", [f"{r.identity.peer_id}@127.0.0.1:{r.transport.port}"])
    b.config.set("relais.adresse_cachee", True)
    etat = await b.activer_relais()
    assert etat["cachee"], etat
    return r, a, b


@pytest.mark.asyncio
async def test_messagerie_par_le_relais(tmp_path):
    r, a, b = await _trio(tmp_path, 19700)
    adresse_b = b.security.local_endpoint
    assert adresse_b.startswith("relais:") and r.identity.peer_id in adresse_b

    # A apprend l'adresse de B — telle que B l'annonce : celle du relais.
    p = a.registry.add(b.identity.peer_id, endpoint=adresse_b, source="carte")
    a.registry.set_alias(b.identity.peer_id, "bob")
    a._persist_peer(p)
    await a.connect("bob")
    for _ in range(60):
        await asyncio.sleep(0.1)
        if a.registry.resolve("bob").authenticated and b.registry.get(a.identity.peer_id) \
                and b.registry.get(a.identity.peer_id).authenticated:
            break
    assert a.registry.resolve("bob").authenticated, "authentification à travers le relais"

    recus_b, recus_a = [], []
    b.bus.subscribe("message.received", lambda peer, message, **_: recus_b.append(message))
    a.bus.subscribe("message.received", lambda peer, message, **_: recus_a.append(message))
    await a.send_text("bob", "Bonjour Bob, par le relais.")
    for _ in range(40):
        await asyncio.sleep(0.1)
        if recus_b:
            break
    pair_a_chez_b = b.registry.get(a.identity.peer_id)
    b.registry.set_alias(a.identity.peer_id, "alice")
    await b.send_text("alice", "Bien reçu, Alice.")
    for _ in range(40):
        await asyncio.sleep(0.1)
        if recus_a:
            break
    assert recus_b and recus_a, "les messages passent dans les deux sens"

    # Ce que A sait de B : uniquement l'adresse du relais.
    assert a.registry.resolve("bob").endpoint == adresse_b
    # Et A n'a jamais eu de connexion avec le port de B — seulement avec R.
    port_b = b.transport.port
    connexions_a = a.transport.connections()
    assert all(not c.endswith(f":{port_b}") for c in connexions_a), connexions_a
    assert any(c.endswith(f":{r.transport.port}") for c in connexions_a)
    assert r.serveur_relais.stats["trames"] >= 2
    for k in (a, b, r):
        await k.shutdown()


@pytest.mark.asyncio
async def test_relais_refuse_un_inconnu_et_ne_sert_pas_de_relais_ouvert(tmp_path):
    r, a, b = await _trio(tmp_path, 19710)
    # A n'est pas un contact de R : son inscription est refusée.
    a.config.set("relais.serveurs", [f"{r.identity.peer_id}@127.0.0.1:{r.transport.port}"])
    a.config.set("relais.adresse_cachee", True)
    etat = await a.activer_relais()
    assert not etat["cachee"]
    # A tente de faire émettre R vers une adresse quelconque : refusé (non inscrit).
    avant = r.serveur_relais.stats["refus"]
    await a.envoyer_a_un_relais(r.identity.peer_id, f"127.0.0.1:{r.transport.port}",
                                {"op": "vers", "adr": f"127.0.0.1:{b.transport.port}", "d": b"x" * 40})
    await asyncio.sleep(0.4)
    assert r.serveur_relais.stats["refus"] > avant
    journal = r.journal_acces()
    assert any("refusé" in l["evenement"] for l in journal)
    for k in (a, b, r):
        await k.shutdown()


@pytest.mark.asyncio
async def test_relais_qui_s_arrete_l_adresse_redevient_directe(tmp_path):
    r, a, b = await _trio(tmp_path, 19720)
    assert b.adresse_cachee()
    await r.shutdown()
    b.client_relais.inscrit = False
    etat = await b.activer_relais()
    assert not etat["cachee"]
    assert not b.security.local_endpoint.startswith("relais:")
    for k in (a, b):
        await k.shutdown()


# ================================================================ appels

async def _cacher(client, relais, nom_relais):
    assert await _authentifier(client, relais, nom_relais)
    relais.registry.set_alias(client.identity.peer_id, f"client-{nom_relais}")
    relais._persist_peer(relais.registry.get(client.identity.peer_id))
    client.config.set("relais.serveurs", [f"{relais.identity.peer_id}@127.0.0.1:{relais.transport.port}"])
    client.config.set("relais.adresse_cachee", True)
    etat = await client.activer_relais()
    assert etat["cachee"], etat


async def _se_connaitre(x, y, nom_y):
    """x apprend y par l'adresse que y annonce (cachée ou non), puis s'authentifie."""
    p = x.registry.add(y.identity.peer_id, endpoint=y.security.local_endpoint, source="carte")
    x.registry.set_alias(y.identity.peer_id, nom_y)
    x._persist_peer(p)
    await x.connect(nom_y)
    for _ in range(60):
        await asyncio.sleep(0.1)
        if x.registry.resolve(nom_y).authenticated:
            break
    assert x.registry.resolve(nom_y).authenticated


async def _appeler(appelant, appele, nom_appele, duree=2.5):
    from test_calls import _FauxHautParleur, _FauxMicro
    parleurs = {}
    for noeud, f in ((appelant, 440), (appele, 660)):
        noeud._source_micro = _FauxMicro(f)
        parleurs[noeud] = noeud._sortie_son = _FauxHautParleur()
    entrant = {}
    appele.bus.subscribe("call.incoming", lambda peer, session, video: entrant.setdefault("id", session.call_id))
    appel = await appelant.place_call(nom_appele)
    for _ in range(30):
        await asyncio.sleep(0.1)
        if entrant:
            break
    await appele.answer_call(entrant["id"])
    await asyncio.sleep(duree)
    sessions = (appelant.calls[appel["call_id"]], appele.calls[entrant["id"]])
    return appel["call_id"], sessions, parleurs


def _verifier_flux(sessions, parleurs, chemin_attendu):
    for session in sessions:
        assert session.chemin == chemin_attendu, (session.chemin, session.journal[-5:])
        assert session.stats.paquets_emis > 50 and session.stats.paquets_recus > 50, \
            (session.stats.paquets_emis, session.stats.paquets_recus)
    for hp in parleurs.values():
        assert hp.audibles > hp.total * 0.4, f"son audible ({hp.audibles}/{hp.total})"


@pytest.mark.asyncio
async def test_appel_vers_un_correspondant_cache(tmp_path):
    """A (visible) appelle B (caché derrière R) : le flux passe par le passage UDP de R."""
    r, a, b = await _trio(tmp_path, 19740)
    await _se_connaitre(a, b, "bob")
    await _se_connaitre(b, a, "alice")
    call_id, sessions, parleurs = await _appeler(a, b, "bob")
    _verifier_flux(sessions, parleurs, "relais tiers")
    port_relais = r.serveur_relais.passage.port
    assert sessions[0].relais_udp[0][1] == port_relais and sessions[1].relais_udp[0][1] == port_relais
    assert not sessions[0].candidats and not sessions[0].valides, "A n'a jamais sondé B"
    assert r.serveur_relais.passage.stats["paquets"] > 100
    await a.end_call(call_id)
    for k in (a, b, r):
        await k.shutdown()


@pytest.mark.asyncio
async def test_appel_depuis_un_correspondant_cache(tmp_path):
    """B (caché) appelle A (visible) : la proposition ne porte AUCUNE adresse de B."""
    r, a, b = await _trio(tmp_path, 19750)
    await _se_connaitre(a, b, "bob")
    await _se_connaitre(b, a, "alice")
    propositions = []
    from nkul.core.media import call as module_appel
    lire = module_appel.lire_proposition

    def espion(brut):
        resultat = lire(brut)
        propositions.append(resultat)
        return resultat
    import nkul.core.kernel.kernel as module_noyau
    module_noyau.lire_proposition = espion
    try:
        call_id, sessions, parleurs = await _appeler(b, a, "alice")
    finally:
        module_noyau.lire_proposition = lire
    _verifier_flux(sessions, parleurs, "relais tiers")
    port_relais = r.serveur_relais.passage.port
    assert propositions and propositions[0]["rel"] is not None
    assert propositions[0]["candidats"] == [] and propositions[0]["port"] == port_relais, \
        "seul le passage du relais est annoncé"
    await b.end_call(call_id)
    await asyncio.sleep(0.3)
    assert not r.serveur_relais.passage.allocations, "le passage est libéré en fin d'appel"
    for k in (a, b, r):
        await k.shutdown()


@pytest.mark.asyncio
async def test_appel_entre_deux_caches_par_deux_relais(tmp_path):
    """A derrière R1, B derrière R2 : le flux traverse R2 puis R1 ; personne ne voit personne."""
    r1 = Kernel(_config(19760, relais={"servir": "contacts"}), tmp_path / "r1")
    r2 = Kernel(_config(19762, relais={"servir": "contacts"}), tmp_path / "r2")
    a = Kernel(_config(19764), tmp_path / "a")
    b = Kernel(_config(19766), tmp_path / "b")
    for k in (r1, r2, a, b):
        await k.boot(PASS)
        await k.start_background()
    await _cacher(a, r1, "r1")
    await _cacher(b, r2, "r2")
    await _se_connaitre(a, b, "bob")
    await _se_connaitre(b, a, "alice")
    call_id, sessions, parleurs = await _appeler(a, b, "bob")
    _verifier_flux(sessions, parleurs, "relais tiers")
    assert sessions[0].relais_udp[0][1] == r1.serveur_relais.passage.port
    assert sessions[1].relais_udp[0][1] == r2.serveur_relais.passage.port
    assert r1.serveur_relais.passage.stats["paquets"] > 50 and r2.serveur_relais.passage.stats["paquets"] > 50
    await a.end_call(call_id)
    for k in (a, b, r1, r2):
        await k.shutdown()


@pytest.mark.asyncio
async def test_relais_sur_serveur_sans_presentation_prealable(tmp_path):
    """Un VPS (politique « tous ») : le poste n'a que la ligne « id@hôte:port » ; aucune poignée de main préalable."""
    vps = Kernel(_config(19780, relais={"servir": "tous"}), tmp_path / "vps")
    poste = Kernel(_config(19782), tmp_path / "poste")
    ami = Kernel(_config(19784), tmp_path / "ami")
    for k in (vps, poste, ami):
        await k.boot(PASS)
        await k.start_background()
    poste.config.set("relais.serveurs", [f"{vps.identity.peer_id}@127.0.0.1:{vps.transport.port}"])
    poste.config.set("relais.adresse_cachee", True)
    etat = await poste.activer_relais()
    assert etat["cachee"], etat
    assert poste.identity.peer_id not in vps.registry, "le relais n'inscrit pas ses clients en contacts"
    await _se_connaitre(ami, poste, "poste")
    await _se_connaitre(poste, ami, "ami")
    call_id, sessions, parleurs = await _appeler(ami, poste, "poste")
    _verifier_flux(sessions, parleurs, "relais tiers")
    await ami.end_call(call_id)
    for k in (vps, poste, ami):
        await k.shutdown()


@pytest.mark.asyncio
async def test_adresse_cachee_stable_malgre_un_renouvellement_perdu(tmp_path):
    """
    Rapport 17.10 : « le système affiche parfois adresse visible, et adresse
    cachée — pourquoi cela n'est pas stable ? » Un renouvellement resté sans
    réponse suffisait à basculer en « visible » jusqu'au tour suivant.
    """
    r = Kernel(_config(19790, relais={"servir": "contacts"}), tmp_path / "r")
    a = Kernel(_config(19792), tmp_path / "a")
    for k in (r, a):
        await k.boot(PASS)
        await k.start_background()
    await _cacher(a, r, "r")
    etats = []
    a.bus.subscribe("relais.etat", lambda etat: etats.append(etat["cachee"]))
    recevoir = r.serveur_relais.recevoir
    muet = {"n": 0}

    async def sourd(emetteur, corps, retour, canal):      # le relais « oublie » de répondre
        if corps.get("op") == "inscrire" and muet["n"] < 2:
            muet["n"] += 1
            return
        await recevoir(emetteur, corps, retour, canal)
    r.serveur_relais.recevoir = sourd
    a.client_relais.inscrire.__func__.__defaults__ = (0.4,)
    try:
        etat = await a.activer_relais()
    finally:
        a.client_relais.inscrire.__func__.__defaults__ = (6.0,)
    assert muet["n"] == 2
    assert etat["cachee"] and a.adresse_cachee(), "toujours caché : l'inscription court encore"
    assert False not in etats, f"aucun passage par « visible » ({etats})"
    # Relais réellement disparu, inscription échue : là seulement, on redevient visible.
    r.serveur_relais.recevoir = lambda *x: asyncio.sleep(0)
    a.client_relais.valable_jusqua = 0.0
    a.client_relais.inscrire.__func__.__defaults__ = (0.3,)
    try:
        etat = await a.activer_relais()
    finally:
        a.client_relais.inscrire.__func__.__defaults__ = (6.0,)
    assert not etat["cachee"]
    for k in (a, r):
        await k.shutdown()
