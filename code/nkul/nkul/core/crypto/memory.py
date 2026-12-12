"""
nkul/core/crypto/memory.py — Hygiène mémoire.

Ce module traite la dernière faiblesse structurelle du projet, et il faut dire
d'emblée ce qu'il peut et ce qu'il ne peut pas.

**Ce que Python rend impossible.** Un objet `bytes` est immuable : on ne peut pas
l'effacer, seulement l'abandonner au ramasse-miettes, qui libère sans remettre à
zéro. Toute opération — concaténation, tranche, passage à une bibliothèque C —
produit des copies dont nous perdons la trace. Une chaîne de caractères est de
surcroît susceptible d'être internée, donc de survivre à toute tentative
d'effacement. Il n'existe aucun moyen, depuis Python, de garantir qu'un secret a
disparu de la mémoire du processus.

**Ce que ce module obtient malgré tout.** Un secret placé dans `SecretBytes` vit
dans un tampon *muable* que nous possédons : il est verrouillé en mémoire vive,
donc jamais écrit dans la zone d'échange, et il est réellement remis à zéro
lorsqu'on le ferme. Le nombre de copies incontrôlées est réduit par construction,
et le processus refuse de produire un fichier d'image mémoire.

C'est une atténuation sérieuse, non une garantie. La seule garantie viendrait
d'un cœur cryptographique écrit dans un langage à mémoire maîtrisée, ou d'un
élément sécurisé matériel — l'un et l'autre hors du périmètre de ce projet.
"""

from __future__ import annotations

import ctypes
import ctypes.util
import hmac
import os
import sys

TAILLE_CLE = 32

# --------------------------------------------------------- primitives système

_libc = None
_MLOCK = _MUNLOCK = None


#: Python embarqué dans une application Android (Chaquopy) : ce module y
#: expose sys.getandroidapilevel(). Plusieurs protections pensées pour un PC
#: y sont nuisibles — voir durcir_processus().
SUR_ANDROID = hasattr(sys, "getandroidapilevel")


def _charger_libc():
    """Charge la bibliothèque C, une seule fois, sans jamais échouer."""
    global _libc, _MLOCK, _MUNLOCK
    if _libc is not None:
        return _libc
    try:
        if sys.platform.startswith("win"):
            _libc = ctypes.windll.kernel32
            _MLOCK = getattr(_libc, "VirtualLock", None)
            _MUNLOCK = getattr(_libc, "VirtualUnlock", None)
        elif SUR_ANDROID:
            # find_library() lancerait ldconfig dans un sous-processus : un
            # fork dans une application Android perturbe son ramasse-miettes.
            _libc = ctypes.CDLL("libc.so")
        else:
            _libc = ctypes.CDLL(ctypes.util.find_library("c") or None)
            _MLOCK = getattr(_libc, "mlock", None)
            _MUNLOCK = getattr(_libc, "munlock", None)
    except Exception:
        _libc = False
    return _libc


def _verrouiller(adresse: int, longueur: int) -> bool:
    """
    Épingle une plage mémoire pour qu'elle ne parte pas en zone d'échange.

    Un secret écrit sur le disque par le système d'exploitation y survit à
    l'extinction du processus, et parfois à celle de la machine. Le verrouillage
    est plafonné par le système ; l'échec n'est pas une erreur, seulement une
    protection en moins, et il est rapporté comme tel.
    """
    _charger_libc()
    if not _MLOCK:
        return False
    try:
        return _MLOCK(ctypes.c_void_p(adresse), ctypes.c_size_t(longueur)) == 0
    except Exception:
        return False


def _deverrouiller(adresse: int, longueur: int) -> None:
    _charger_libc()
    if not _MUNLOCK:
        return
    try:
        _MUNLOCK(ctypes.c_void_p(adresse), ctypes.c_size_t(longueur))
    except Exception:
        pass


def effacer(tampon) -> bool:
    """
    Remet un tampon muable à zéro, réellement.

    Écrire `tampon[:] = b"\\x00" * n` fonctionnerait aussi, mais passe par un
    objet intermédiaire — une copie de plus. `memset` écrit sur place.
    """
    if not isinstance(tampon, (bytearray, memoryview)):
        return False
    try:
        vue = (ctypes.c_char * len(tampon)).from_buffer(tampon)
        ctypes.memset(ctypes.addressof(vue), 0, len(tampon))
        del vue
        return True
    except Exception:
        try:
            for i in range(len(tampon)):
                tampon[i] = 0
            return True
        except Exception:
            return False


# ------------------------------------------------------------ secret effaçable

class SecretBytes:
    """
    Un secret dans un tampon que nous possédons et pouvons effacer.

    Trois différences avec `bytes` : le contenu est muable donc effaçable, la
    plage est verrouillée en mémoire vive, et la représentation textuelle ne
    divulgue rien — un secret ne doit jamais apparaître dans une trace d'erreur
    ni dans un journal.
    """

    __slots__ = ("_data", "_ancre", "_adresse", "_verrouille", "_ferme", "_nom")

    def __init__(self, source=None, *, taille: int = 0, nom: str = "secret") -> None:
        if source is None:
            self._data = bytearray(taille)
        elif isinstance(source, SecretBytes):
            self._data = bytearray(source.view())
        else:
            self._data = bytearray(source)

        self._nom = nom
        self._ferme = False
        # L'ancre maintient le tampon à une adresse stable : un bytearray dont
        # une vue est exportée ne peut plus être redimensionné ni déplacé.
        self._ancre = (ctypes.c_char * len(self._data)).from_buffer(self._data)
        self._adresse = ctypes.addressof(self._ancre)
        self._verrouille = _verrouiller(self._adresse, len(self._data))

    # ------------------------------------------------------------- lecture

    def view(self) -> memoryview:
        """Vue directe, sans copie — à privilégier partout où c'est possible."""
        self._controler()
        return memoryview(self._data)

    def to_bytes(self) -> bytes:
        """
        Copie immuable, pour les bibliothèques qui n'acceptent que `bytes`.

        Cette copie **ne pourra pas être effacée** : PyNaCl, par exemple,
        conserve la clé qu'on lui remet. L'appel est donc volontairement
        explicite, afin qu'il se voie à la relecture.
        """
        self._controler()
        return bytes(self._data)

    def __len__(self) -> int:
        return 0 if self._ferme else len(self._data)

    def __bool__(self) -> bool:
        return not self._ferme and len(self._data) > 0

    def __eq__(self, autre) -> bool:
        """Comparaison en temps constant : une comparaison naïve fuit."""
        if self._ferme:
            return False
        if isinstance(autre, SecretBytes):
            autre = autre.to_bytes()
        if not isinstance(autre, (bytes, bytearray, memoryview)):
            return NotImplemented
        return hmac.compare_digest(bytes(self._data), bytes(autre))

    def __hash__(self):
        raise TypeError("Un secret ne doit pas servir de clé de dictionnaire.")

    def __repr__(self) -> str:
        etat = "fermé" if self._ferme else f"{len(self._data)} octets"
        verrou = "" if self._verrouille else ", non verrouillé"
        return f"<SecretBytes {self._nom} — {etat}{verrou}>"

    __str__ = __repr__

    # ------------------------------------------------------------ écriture

    def remplacer(self, source) -> "SecretBytes":
        """Remplace le contenu, en effaçant l'ancien avant d'écrire le nouveau."""
        self._controler()
        if len(source) != len(self._data):
            raise ValueError("Le remplacement doit être de même longueur.")
        effacer(self._data)
        self._data[:] = source
        return self

    # ------------------------------------------------------------- fermeture

    def close(self) -> bool:
        """Efface le secret et libère le verrou. Idempotent."""
        if self._ferme:
            return False
        efface = effacer(self._data)
        if self._verrouille:
            _deverrouiller(self._adresse, len(self._data))
            self._verrouille = False
        # L'ancre doit disparaître avant le tampon, sinon le bytearray reste
        # exporté et sa libération lève une exception.
        self._ancre = None
        self._ferme = True
        return efface

    def _controler(self) -> None:
        if self._ferme:
            raise ValueError(f"Secret « {self._nom} » déjà effacé.")

    def __enter__(self) -> "SecretBytes":
        return self

    def __exit__(self, *_) -> None:
        self.close()

    def __del__(self) -> None:
        try:
            self.close()
        except Exception:
            pass

    # ------------------------------------------------------------- fabrique

    @classmethod
    def aleatoire(cls, taille: int = TAILLE_CLE, nom: str = "aléatoire") -> "SecretBytes":
        return cls(os.urandom(taille), nom=nom)


# --------------------------------------------------- durcissement du processus

_durci = {"core": False, "verrou_global": False, "trace": False}


def durcir_processus() -> dict:
    """
    Réduit les fuites de mémoire hors du processus.

    Trois mesures. L'image mémoire est interdite : sans cela, un plantage écrit
    sur le disque l'intégralité des secrets. Le verrouillage global évite la zone
    d'échange, lorsque le système l'autorise. Et le suivi d'exécution par un
    autre processus est refusé là où c'est possible.
    """
    rapport = dict(_durci)

    try:
        import resource
        resource.setrlimit(resource.RLIMIT_CORE, (0, 0))
        rapport["core"] = True
    except Exception:
        pass

    # Sous Android, ni verrou global ni prctl. mlockall(MCL_FUTURE) épinglerait
    # toute la mémoire de l'application, tas Java et tampons graphiques compris :
    # plus d'un gigaoctet résident, un téléphone qui rame, et le ramasse-miettes
    # d'Android (qui déplace les pages par userfaultfd) s'arrête en erreur — le
    # processus est tué. Android n'a d'ailleurs pas de zone d'échange sur disque
    # (zram, en mémoire), et protège déjà ses processus contre le suivi.
    if SUR_ANDROID:
        _durci.update(rapport)
        return rapport

    _charger_libc()
    if _libc and not sys.platform.startswith("win"):
        try:                       # mlockall(MCL_CURRENT | MCL_FUTURE)
            rapport["verrou_global"] = _libc.mlockall(3) == 0
        except Exception:
            pass
        try:                       # prctl(PR_SET_DUMPABLE, 0)
            rapport["trace"] = _libc.prctl(4, 0, 0, 0, 0) == 0
        except Exception:
            pass

    _durci.update(rapport)
    return rapport


def etat_durcissement() -> dict:
    """État des protections, tel que l'interface doit le présenter."""
    return dict(_durci)


def rapport_memoire() -> list[dict]:
    """
    Inventaire honnête : ce qui est protégé, et ce qui ne peut pas l'être.

    Présenté à l'utilisateur sans enjolivement. Une protection annoncée mais
    inexistante est pire qu'une protection absente : elle fonde des décisions.
    """
    return [
        {"élément": "Clé maîtresse de la base — notre copie", "protégé": True,
         "moyen": "Verrouillée en mémoire, effacée dès que le chiffreur est "
                  "construit"},
        {"élément": "Clé maîtresse — copie retenue par « cryptography »",
         "protégé": False,
         "moyen": "Fernet conserve la clé qu'on lui remet, en mémoire immuable. "
                  "Aucun moyen de l'effacer depuis Python."},
        {"élément": "Clés de chaîne et de message du cliquet", "protégé": True,
         "moyen": "SecretBytes — effacées dès consommation"},
        {"élément": "Réserve de clés hors séquence", "protégé": True,
         "moyen": "Effacées à l'éviction comme à la fermeture"},
        {"élément": "Image mémoire en cas de plantage", "protégé": _durci["core"],
         "moyen": "RLIMIT_CORE à zéro"},
        {"élément": "Zone d'échange", "protégé": _durci["verrou_global"],
         "moyen": "mlockall, si le système l'autorise"},
        {"élément": "Phrase secrète saisie", "protégé": False,
         "moyen": "Chaîne Python, potentiellement internée — non effaçable. "
                  "Elle n'est plus conservée après le démarrage."},
        {"élément": "Copies internes de PyNaCl", "protégé": False,
         "moyen": "La bibliothèque conserve les clés qu'on lui remet, en "
                  "mémoire immuable hors de notre portée."},
        {"élément": "Copies intermédiaires de l'interpréteur", "protégé": False,
         "moyen": "Concaténations et tranches produisent des objets que le "
                  "ramasse-miettes libère sans remise à zéro."},
    ]
