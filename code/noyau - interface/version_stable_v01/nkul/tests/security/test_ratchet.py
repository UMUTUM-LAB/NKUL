"""
tests/security/test_ratchet.py — Double cliquet.

Ces tests portent sur les deux propriétés qui séparaient NKUL de Signal, et sur
les défauts qu'une mise en œuvre naïve du cliquet introduit.

La **confidentialité persistante** : un adversaire qui obtient l'état d'une
session ne peut pas lire les messages antérieurs. Sans cliquet, obtenir la clé
d'identité suffisait à déchiffrer toute la correspondance passée.

Le **rétablissement après compromission** : ce même adversaire perd la session
dès qu'un aller-retour complet a eu lieu. Aucun chiffrement classique n'offre
cette propriété.

    pytest tests/security/test_ratchet.py -v
"""

from __future__ import annotations

import sys
from pathlib import Path

import pytest
from nacl.public import PrivateKey

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from nkul.core.crypto.identity import Identity
from nkul.core.crypto.ratchet import (
    DoubleRatchet, EnteteRatchet, MAX_CLES_SAUTEES, MAX_SAUT_UNITAIRE,
    RatchetError, hkdf, kdf_chaine, kdf_racine,
)
from nkul.core.crypto.ratchet_manager import RatchetManager

SECRET = b"S" * 32


def _paire() -> tuple[DoubleRatchet, DoubleRatchet]:
    """Deux cliquets appariés, prêts à converser."""
    receveur = PrivateKey.generate()
    initiateur = DoubleRatchet.initier(SECRET, receveur.public_key)
    return initiateur, DoubleRatchet.recevoir(SECRET, receveur)


# ==================================================================== dérivation

def test_hkdf_conforme_et_separe():
    """Deux étiquettes distinctes doivent produire des clés indépendantes."""
    a = hkdf(b"cle", b"sel", b"usage-a", 64)
    b = hkdf(b"cle", b"sel", b"usage-b", 64)
    assert len(a) == 64 and a != b
    assert hkdf(b"cle", b"sel", b"usage-a", 64) == a      # déterministe


def test_kdf_chaine_a_sens_unique():
    """
    Connaître la clé de chaîne ne doit rien apprendre des clés déjà produites.

    C'est la propriété sur laquelle repose toute la confidentialité persistante.
    """
    chaine = b"C" * 32
    suivante, message = kdf_chaine(chaine)
    assert suivante != chaine and message != chaine and suivante != message
    # Depuis la chaîne suivante, on ne retrouve pas la clé de message précédente.
    assert kdf_chaine(suivante)[1] != message


def test_kdf_racine_melange_le_secret():
    racine_a, chaine_a = kdf_racine(b"R" * 32, b"D" * 32)
    racine_b, chaine_b = kdf_racine(b"R" * 32, b"E" * 32)
    assert racine_a != racine_b and chaine_a != chaine_b


# ================================================================ conversation

def test_conversation_ordinaire():
    alice, bob = _paire()
    for index in range(5):
        entete, chiffre = alice.chiffrer(f"alice {index}".encode())
        assert bob.dechiffrer(entete, chiffre) == f"alice {index}".encode()
    for index in range(3):
        entete, chiffre = bob.chiffrer(f"bob {index}".encode())
        assert alice.dechiffrer(entete, chiffre) == f"bob {index}".encode()
    entete, chiffre = alice.chiffrer("après le tour de parole".encode())
    assert bob.dechiffrer(entete, chiffre) == "après le tour de parole".encode()


def test_chaque_message_emploie_une_cle_distincte():
    """Deux messages identiques ne doivent pas produire le même chiffré."""
    alice, _ = _paire()
    premiers = [alice.chiffrer(b"identique")[1] for _ in range(5)]
    assert len(set(premiers)) == 5


def test_messages_dans_le_desordre():
    alice, bob = _paire()
    paquets = [alice.chiffrer(f"m{i}".encode()) for i in range(6)]
    for index in (5, 1, 0, 4, 2, 3):
        assert bob.dechiffrer(*paquets[index]) == f"m{index}".encode()


def test_message_perdu_n_empeche_pas_la_suite():
    alice, bob = _paire()
    paquets = [alice.chiffrer(f"m{i}".encode()) for i in range(4)]
    # Le message 1 n'arrive jamais.
    assert bob.dechiffrer(*paquets[0]) == b"m0"
    assert bob.dechiffrer(*paquets[2]) == b"m2"
    assert bob.dechiffrer(*paquets[3]) == b"m3"
    # Et s'il arrive plus tard, il reste lisible.
    assert bob.dechiffrer(*paquets[1]) == b"m1"


def test_donnees_associees_liees_au_contexte():
    """Un chiffré ne doit pas pouvoir être rejoué dans un autre contexte."""
    alice, bob = _paire()
    entete, chiffre = alice.chiffrer(b"secret", associe=b"alice->bob:texte")
    with pytest.raises(RatchetError):
        bob.dechiffrer(entete, chiffre, associe=b"alice->bob:fichier")
    assert bob.dechiffrer(entete, chiffre, associe=b"alice->bob:texte") == b"secret"


def test_alteration_detectee():
    alice, bob = _paire()
    entete, chiffre = alice.chiffrer(b"message")
    altere = bytearray(chiffre)
    altere[-1] ^= 0xFF
    with pytest.raises(RatchetError):
        bob.dechiffrer(entete, bytes(altere))


# ==================================================== propriétés de sécurité

def test_confidentialite_persistante():
    """
    L'état volé ne doit pas ouvrir les messages antérieurs.

    Sans cliquet, la clé d'identité suffisait à déchiffrer toute la
    correspondance passée qu'un adversaire aurait capturée.
    """
    alice, bob = _paire()
    anciens = []
    for index in range(3):
        entete, chiffre = alice.chiffrer(f"ancien {index}".encode())
        bob.dechiffrer(entete, chiffre)
        anciens.append((entete, chiffre))

    voleur = DoubleRatchet.deserialiser(bob.serialiser())
    for entete, chiffre in anciens:
        with pytest.raises(RatchetError):
            voleur.dechiffrer(entete, chiffre)


def test_retablissement_apres_compromission():
    """
    L'adversaire perd la session après un aller-retour complet.

    La nuance compte : le rétablissement n'est pas immédiat. Il exige que la
    partie compromise ait engendré une paire neuve *et* que son interlocuteur
    s'en soit servi. Tant que cet aller-retour n'a pas eu lieu, l'adversaire
    suit encore — et l'annoncer autrement serait tromper l'utilisateur.
    """
    alice, bob = _paire()
    entete, chiffre = alice.chiffrer(b"amorce")
    bob.dechiffrer(entete, chiffre)

    voleur = DoubleRatchet.deserialiser(bob.serialiser())

    # Premier tour : l'adversaire suit encore, c'est attendu.
    entete, chiffre = alice.chiffrer(b"m1")
    assert bob.dechiffrer(entete, chiffre) == b"m1"
    assert voleur.dechiffrer(entete, chiffre) == b"m1"

    # Bob répond, puis Alice écrit : Bob engendre une paire neuve au passage.
    entete, chiffre = bob.chiffrer(b"m2")
    alice.dechiffrer(entete, chiffre)
    entete, chiffre = alice.chiffrer(b"m3")
    bob.dechiffrer(entete, chiffre)
    voleur.dechiffrer(entete, chiffre)      # suit toujours

    # Second aller-retour : l'adversaire décroche.
    entete, chiffre = bob.chiffrer(b"m4")
    alice.dechiffrer(entete, chiffre)
    entete, chiffre = alice.chiffrer(b"m5")
    assert bob.dechiffrer(entete, chiffre) == b"m5"
    with pytest.raises(RatchetError):
        voleur.dechiffrer(entete, chiffre)


def test_message_forge_ne_detruit_pas_la_session():
    """
    Non-régression sur un déni de service découvert à la mise au point.

    Le tour de cliquet était appliqué avant toute vérification : un message
    portant une clé publique quelconque suffisait à détruire une session
    établie, et donc à rompre définitivement une conversation.
    """
    alice, bob = _paire()
    entete, chiffre = alice.chiffrer(b"avant")
    assert bob.dechiffrer(entete, chiffre) == b"avant"

    forge = EnteteRatchet(cle_publique=bytes(PrivateKey.generate().public_key),
                          precedente=0, numero=0).to_bytes()
    for _ in range(5):
        with pytest.raises(RatchetError):
            bob.dechiffrer(forge, b"\x00" * 48)

    entete, chiffre = alice.chiffrer("après".encode())
    assert bob.dechiffrer(entete, chiffre) == "après".encode(), \
        "la session doit survivre à des messages forgés"


def test_saut_excessif_refuse():
    """
    Un numéro de séquence très éloigné forcerait des milliers de dérivations.

    C'est une demande d'épuisement, pas un désordre réseau.
    """
    alice, bob = _paire()
    entete, chiffre = alice.chiffrer(b"amorce")
    bob.dechiffrer(entete, chiffre)

    lointain = EnteteRatchet(cle_publique=alice.cle_publique, precedente=0,
                             numero=MAX_SAUT_UNITAIRE + 500).to_bytes()
    with pytest.raises(RatchetError, match="hostile"):
        bob.dechiffrer(lointain, b"\x00" * 48)


def test_reserve_de_cles_bornee():
    """
    Les clés mises de côté ne s'accumulent pas indéfiniment.

    Les conserver sans limite reviendrait à garder de quoi déchiffrer d'anciens
    messages, et annulerait la confidentialité persistante.
    """
    alice, bob = _paire()
    for _ in range(MAX_CLES_SAUTEES // MAX_SAUT_UNITAIRE + 4):
        paquets = [alice.chiffrer(b"x") for _ in range(MAX_SAUT_UNITAIRE - 1)]
        dernier = alice.chiffrer(b"dernier")
        bob.dechiffrer(*dernier)            # saute tous les précédents
        del paquets
    assert len(bob.etat.sautees) <= MAX_CLES_SAUTEES


# ================================================================ persistance

def test_etat_serialise_et_relu():
    alice, bob = _paire()
    entete, chiffre = alice.chiffrer(b"avant sauvegarde")
    bob.dechiffrer(entete, chiffre)

    relu = DoubleRatchet.deserialiser(bob.serialiser())
    entete, chiffre = alice.chiffrer("après sauvegarde".encode())
    assert relu.dechiffrer(entete, chiffre) == "après sauvegarde".encode()


def test_etat_illisible_refuse():
    for brut in (b"", b"\xff\xfe", b"\x00" * 40):
        with pytest.raises(RatchetError):
            DoubleRatchet.deserialiser(brut)


# ============================================================== gestionnaire

def test_gestionnaire_ouvre_sans_negociation():
    """
    Le premier message suffit : aucun échange préalable n'est nécessaire.

    Signal emploie un serveur de clés prépubliées ; sans serveur, la clé
    publique statique du destinataire joue ce rôle.
    """
    a, b = Identity.generate(), Identity.generate()
    gestion_a, gestion_b = RatchetManager(a), RatchetManager(b)

    entete, chiffre = gestion_a.chiffrer(b.peer_id, b"premier contact")
    assert gestion_b.dechiffrer(a.peer_id, entete, chiffre) == b"premier contact"
    assert gestion_b.session(a.peer_id) is not None


def test_gestionnaire_conversation_bidirectionnelle():
    a, b = Identity.generate(), Identity.generate()
    A, B = RatchetManager(a), RatchetManager(b)
    for tour in range(4):
        entete, chiffre = A.chiffrer(b.peer_id, f"a{tour}".encode())
        assert B.dechiffrer(a.peer_id, entete, chiffre) == f"a{tour}".encode()
        entete, chiffre = B.chiffrer(a.peer_id, f"b{tour}".encode())
        assert A.dechiffrer(b.peer_id, entete, chiffre) == f"b{tour}".encode()


def test_initiation_simultanee_converge():
    """
    Deux correspondants qui écrivent en même temps doivent finir par se lire.

    Le départage se fait par comparaison des identifiants : arbitraire, mais
    identique des deux côtés — sans quoi les deux céderaient, ou aucun.
    """
    for _ in range(10):
        a, b = Identity.generate(), Identity.generate()
        A, B = RatchetManager(a), RatchetManager(b)

        entete_a, chiffre_a = A.chiffrer(b.peer_id, b"de A")
        entete_b, chiffre_b = B.chiffrer(a.peer_id, b"de B")
        for gestion, source, entete, chiffre in (
                (B, a, entete_a, chiffre_a), (A, b, entete_b, chiffre_b)):
            try:
                gestion.dechiffrer(source.peer_id, entete, chiffre)
            except RatchetError:
                pass          # un conflit est attendu d'un côté

        derniers = []
        for _ in range(3):
            for emetteur, recepteur, source in ((A, B, a), (B, A, b)):
                entete, chiffre = emetteur.chiffrer(
                    recepteur.identity.peer_id, b"suite")
                try:
                    recepteur.dechiffrer(source.peer_id, entete, chiffre)
                    derniers.append(True)
                except RatchetError:
                    derniers.append(False)
        assert derniers[-2:] == [True, True], \
            "la conversation doit reprendre après le départage"


def test_gestionnaire_oublie_une_session():
    """Oublier un correspondant doit effacer de quoi le déchiffrer."""
    a, b = Identity.generate(), Identity.generate()
    A = RatchetManager(a)
    A.chiffrer(b.peer_id, b"message")
    assert A.session(b.peer_id) is not None
    assert A.oublier(b.peer_id)
    assert A.session(b.peer_id) is None


def test_gestionnaire_efface_tout():
    a = Identity.generate()
    A = RatchetManager(a)
    for _ in range(5):
        A.chiffrer(Identity.generate().peer_id, b"message")
    assert A.tout_oublier() == 5
    assert A.snapshot()["sessions"] == 0
