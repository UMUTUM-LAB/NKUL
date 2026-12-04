"""
tests/security/test_memory.py — Hygiène mémoire.

Ces tests ne se contentent pas de vérifier qu'une méthode d'effacement a été
appelée : ils lisent la mémoire à l'adresse du tampon, avant et après, et
constatent que les octets ont réellement changé. C'est la seule manière
d'éprouver un effacement — une assertion sur un objet Python dirait seulement
que la référence a disparu, ce qui ne prouve rien.

Ils vérifient aussi, et c'est aussi important, que le projet **ne prétend pas**
protéger ce qu'il ne peut pas protéger.

    pytest tests/security/test_memory.py -v
"""

from __future__ import annotations

import ctypes
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from nkul.core.crypto.memory import (
    SecretBytes, durcir_processus, effacer, etat_durcissement, rapport_memoire,
)


def _lire(adresse: int, longueur: int) -> bytes:
    """Lit la mémoire du processus à une adresse donnée."""
    return ctypes.string_at(adresse, longueur)


# ============================================================ effacement réel

def test_secret_reellement_efface_en_memoire():
    """
    Après fermeture, les octets à l'adresse du tampon doivent être nuls.

    Vérifier que l'objet Python a disparu ne prouverait rien : le ramasse-miettes
    libère sans remettre à zéro, et le contenu reste lisible jusqu'à ce que le
    tas soit réemployé.
    """
    motif = b"SECRET-DE-TRENTE-DEUX-OCTETS-XYZ"
    secret = SecretBytes(motif, nom="essai")
    adresse = secret._adresse

    assert _lire(adresse, len(motif)) == motif
    assert secret.close()
    assert _lire(adresse, len(motif)) == b"\x00" * len(motif), \
        "le tampon doit être réellement remis à zéro"


def test_fermeture_idempotente():
    secret = SecretBytes(b"x" * 32)
    assert secret.close()
    assert secret.close() is False
    assert not secret
    with pytest.raises(ValueError):
        secret.view()


def test_gestionnaire_de_contexte_efface():
    with SecretBytes(b"A" * 32) as secret:
        adresse = secret._adresse
        assert _lire(adresse, 32) == b"A" * 32
    assert _lire(adresse, 32) == b"\x00" * 32


def test_effacer_un_bytearray():
    tampon = bytearray(b"contenu sensible")
    adresse = ctypes.addressof((ctypes.c_char * len(tampon)).from_buffer(tampon))
    assert effacer(tampon)
    assert _lire(adresse, len(tampon)) == b"\x00" * len(tampon)


def test_effacer_refuse_un_objet_immuable():
    """Un `bytes` ne peut pas être effacé — le dire plutôt que de le prétendre."""
    assert effacer(b"immuable") is False
    assert effacer("chaîne") is False


# ======================================================= discrétion de l'objet

def test_representation_ne_divulgue_rien():
    """
    Un secret ne doit jamais apparaître dans une trace d'erreur ni un journal.

    C'est une fuite classique : l'objet finit dans un message d'exception, qui
    finit dans un fichier de journal, qui finit dans une sauvegarde.
    """
    secret = SecretBytes(b"MOT-DE-PASSE-TRES-CONFIDENTIEL!!", nom="clé maîtresse")
    for rendu in (repr(secret), str(secret), f"{secret}"):
        assert "MOT-DE-PASSE" not in rendu
        assert "clé maîtresse" in rendu
    secret.close()


def test_secret_non_hachable():
    """Employer un secret comme clé de dictionnaire en laisserait une copie."""
    secret = SecretBytes(b"x" * 32)
    with pytest.raises(TypeError):
        {secret: 1}
    secret.close()


def test_comparaison_en_temps_constant():
    secret = SecretBytes(b"A" * 32)
    assert secret == b"A" * 32
    assert not secret == b"B" * 32
    assert secret == SecretBytes(b"A" * 32)
    secret.close()
    assert not secret == b"A" * 32, "un secret fermé ne peut égaler quoi que ce soit"


def test_remplacement_efface_l_ancien():
    secret = SecretBytes(b"A" * 32)
    adresse = secret._adresse
    secret.remplacer(b"B" * 32)
    assert _lire(adresse, 32) == b"B" * 32
    with pytest.raises(ValueError):
        secret.remplacer(b"trop court")
    secret.close()


# ======================================================= durcissement processus

def test_durcissement_interdit_l_image_memoire():
    """
    Un plantage ne doit pas écrire les secrets sur le disque.

    Sans cette mesure, une image mémoire contient l'intégralité des clés en
    clair, et survit indéfiniment dans un répertoire système.
    """
    rapport = durcir_processus()
    assert rapport["core"], "l'image mémoire doit être interdite"

    import resource
    assert resource.getrlimit(resource.RLIMIT_CORE) == (0, 0)


def test_etat_durcissement_rapporte_les_echecs():
    """
    Les protections qui échouent doivent être rapportées comme telles.

    Le verrouillage global de la mémoire exige souvent un privilège : annoncer
    une protection absente serait pire que de ne pas l'avoir.
    """
    durcir_processus()
    etat = etat_durcissement()
    assert set(etat) == {"core", "verrou_global", "trace"}
    assert all(isinstance(v, bool) for v in etat.values())


# ================================================================== franchise

def test_inventaire_reconnait_ce_qui_n_est_pas_protege():
    """
    L'inventaire doit nommer les expositions résiduelles.

    Une protection annoncée mais inexistante est pire qu'une protection
    absente : elle fonde des décisions.
    """
    inventaire = rapport_memoire()
    assert len(inventaire) >= 6

    non_proteges = [e["élément"] for e in inventaire if not e["protégé"]]
    assert any("hrase secrète" in e for e in non_proteges), \
        "la phrase secrète n'est pas effaçable et doit être signalée"
    assert any("PyNaCl" in e for e in non_proteges), \
        "les copies internes de la bibliothèque doivent être signalées"
    assert any("interpréteur" in e for e in non_proteges), \
        "les copies de l'interpréteur doivent être signalées"
    assert any("cryptography" in e for e in non_proteges), \
        "la copie retenue par Fernet doit être signalée"

    for entree in inventaire:
        assert entree["moyen"], f"« {entree['élément'] } » sans explication"


# ============================================================ cliquet et noyau

def test_cles_du_cliquet_effacees_a_la_consommation():
    """Une clé de message consommée doit disparaître aussitôt."""
    from nacl.public import PrivateKey

    from nkul.core.crypto.ratchet import DoubleRatchet

    receveur = PrivateKey.generate()
    alice = DoubleRatchet.initier(b"S" * 32, receveur.public_key)
    bob = DoubleRatchet.recevoir(b"S" * 32, receveur)

    paquets = [alice.chiffrer(f"m{i}".encode()) for i in range(12)]
    bob.dechiffrer(*paquets[11])            # met les onze premières en réserve
    assert len(bob.etat.sautees) == 11

    reference, tampon = next(iter(bob.etat.sautees.items()))
    adresse = ctypes.addressof((ctypes.c_char * len(tampon)).from_buffer(tampon))
    assert _lire(adresse, 8) != b"\x00" * 8

    bob.dechiffrer(*paquets[reference[1]])  # consomme cette clé
    assert reference not in bob.etat.sautees
    assert _lire(adresse, len(tampon)) == b"\x00" * len(tampon), \
        "une clé consommée doit être effacée, non simplement abandonnée"


def test_fermeture_de_session_efface_tout():
    from nacl.public import PrivateKey

    from nkul.core.crypto.ratchet import DoubleRatchet

    receveur = PrivateKey.generate()
    alice = DoubleRatchet.initier(b"S" * 32, receveur.public_key)
    bob = DoubleRatchet.recevoir(b"S" * 32, receveur)
    paquets = [alice.chiffrer(f"m{i}".encode()) for i in range(10)]
    bob.dechiffrer(*paquets[9])

    assert bob.close() >= 9
    assert not bob.etat.sautees
    assert bob.etat.chaine_reception is None
    assert bob.etat.cle_racine is None
    assert bob.etat.dh_prive is None


def test_message_forge_ne_laisse_pas_de_cles_derivees():
    """
    Une tentative avortée doit effacer ce qu'elle a dérivé.

    Sans cela, un message forgé laisserait derrière lui du matériel de clé
    exploitable — un moyen de transformer un déni de service en fuite.
    """
    from nacl.public import PrivateKey

    from nkul.core.crypto.ratchet import (
        DoubleRatchet, EnteteRatchet, RatchetError,
    )

    receveur = PrivateKey.generate()
    alice = DoubleRatchet.initier(b"S" * 32, receveur.public_key)
    bob = DoubleRatchet.recevoir(b"S" * 32, receveur)
    entete, chiffre = alice.chiffrer(b"amorce")
    bob.dechiffrer(entete, chiffre)

    avant = len(bob.etat.sautees)
    forge = EnteteRatchet(cle_publique=alice.cle_publique, precedente=0,
                          numero=30).to_bytes()
    with pytest.raises(RatchetError):
        bob.dechiffrer(forge, b"\x00" * 48)

    assert len(bob.etat.sautees) == avant, \
        "une tentative avortée ne doit rien laisser dans la réserve"


def test_phrase_secrete_non_conservee():
    """
    Non-régression : les interfaces conservaient la phrase toute la session.

    Une chaîne Python ne peut pas être effacée et peut être internée : la garder
    en attribut la laissait lisible dans la mémoire du processus des heures
    durant, pour un usage exceptionnel.
    """
    import inspect

    from nkul.ui.console.interface import ConsoleInterface

    source = inspect.getsource(ConsoleInterface.__init__)
    assert "self.passphrase = None" in source, \
        "la console ne doit pas conserver la phrase secrète"


def test_cle_de_base_effacee_apres_construction():
    """
    Notre copie de la clé de base ne doit pas survivre à l'ouverture.

    La copie que `cryptography` conserve à l'intérieur de Fernet demeure — c'est
    une limite de la bibliothèque, et l'inventaire le dit. Mais la nôtre, nous
    la maîtrisons, et rien ne justifie de la laisser en mémoire.
    """
    import inspect
    import tempfile

    from nkul.core.crypto.keystore import KeyStore
    from nkul.core.storage.database import EncryptedDB

    source = inspect.getsource(EncryptedDB.open)
    assert "SecretBytes" in source and "effacer(" in source, \
        "la clé dérivée doit être placée dans un tampon effaçable"

    # Et la base reste fonctionnelle après cet effacement.
    dossier = Path(tempfile.mkdtemp())
    keystore = KeyStore(dossier / "sel")
    base = EncryptedDB.open(dossier / "base.db", "phrase-de-test", keystore)
    scelle = base.encrypt(b"contenu sensible")
    assert base.decrypt(scelle) == b"contenu sensible"

    relue = EncryptedDB.open(dossier / "base.db", "phrase-de-test",
                             KeyStore(dossier / "sel"))
    assert relue.decrypt(scelle) == b"contenu sensible"


def test_dialogue_phrase_peut_etre_efface():
    """
    Non-régression : le dialogue de phrase secrète doit pouvoir être vidé.

    `passphrase` est une propriété en lecture seule ; lui affecter None levait
    « property has no setter » au démarrage graphique. L'effacement passe par
    une méthode dédiée qui vide les champs de saisie.
    """
    import os
    os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
    from PyQt5.QtWidgets import QApplication

    from nkul.ui.qt.dialogs import PassphraseDialog

    app = QApplication.instance() or QApplication([])
    dialogue = PassphraseDialog(creating=True, data_dir="/tmp")
    dialogue.first.setText("phrase-secrete")
    dialogue.second.setText("phrase-secrete")
    assert dialogue.passphrase == "phrase-secrete"

    dialogue.effacer_phrase()
    assert dialogue.passphrase == "", "les champs doivent être vidés"
    assert dialogue.first.text() == "" and dialogue.second.text() == ""
