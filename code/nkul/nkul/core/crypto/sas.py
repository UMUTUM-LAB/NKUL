"""
core/crypto/sas.py — Code d'authentification court (SAS).

Le problème que ce module résout est le seul que la cryptographie ne résout pas
toute seule : savoir que la clé publique en face appartient bien à la personne
attendue, et non à quelqu'un qui se serait interposé au premier contact.

Comparer une empreinte hexadécimale de trente-deux caractères fonctionne mais
n'est pas fait. Comparer une carte reçue par courriel ne fonctionne pas du tout
si l'attaquant contrôle ce courriel : il remplace la carte.

Le code court retenu ici emploie le procédé de ZRTP et de Signal. Il est dérivé
du **secret partagé X25519 entre les deux identités**, donc des deux clés à la
fois. Un intercepteur Ève parle à Alice avec le secret(Alice, Ève) et à Bob avec
le secret(Ève, Bob) : les deux codes diffèrent nécessairement. Alice et Bob
lisent leurs six mots à voix haute, constatent qu'ils ne concordent pas, et
l'interception est démasquée.

C'est la raison pour laquelle ce code doit être comparé par un canal où la voix
est reconnaissable — un appel, une rencontre — et non par écrit sur le canal
suspect lui-même.
"""

from __future__ import annotations

import hashlib
import hmac

from nacl.public import Box

from .identity import Identity, curve_public_key

_SAS_CONTEXT = b"nkul-sas-v1"
# Un mot vaut un octet de condensat, soit huit bits. Le passage de quatre à six
# mots porte l'entropie de 32 à 48 bits : la chance d'un intercepteur de tomber
# juste passe d'une sur 4,3 milliards à une sur 281 000 milliards, soit un
# facteur 65 536 — pour deux mots de plus à dicter.
#
# Le choix n'est pas gratuit : un code trop long n'est pas lu jusqu'au bout, et
# une vérification qu'on abandonne ne protège de rien. Six mots courts tiennent
# sur une ligne et se dictent en une respiration ; au-delà, l'attention faiblit.
DEFAULT_WORDS = 6
DEFAULT_DIGITS = 15

# 256 mots français courts et phonétiquement distincts : un octet par mot.
# Six mots représentent 48 bits — une chance sur 281 000 milliards qu'un
# intercepteur produise par hasard le même code. Voir la note sur DEFAULT_WORDS
# pour le raisonnement qui a conduit à six plutôt que quatre.
WORDLIST: tuple[str, ...] = (
    "abricot", "acacia", "acier", "affiche", "agenda", "aiguille", "album", "alcool",
    "amande", "ancre", "anneau", "antenne", "araignee", "arbuste", "archet", "argile",
    "armoire", "arome", "asphalte", "atelier", "atlas", "aurore", "avalanche", "avion",
    "bagage", "baleine", "balcon", "bambou", "banane", "bandeau", "banquise", "barrage",
    "basalte", "bateau", "beton", "bibelot", "bijou", "biscuit", "blindage", "bocage",
    "bocal", "bougie", "boulon", "bourgeon", "boussole", "brindille", "brique", "brochure",
    "bronze", "brouette", "bruine", "bureau", "cabane", "cactus", "cadran", "cahier",
    "caillou", "calcul", "camion", "canapé", "canari", "candeur", "canoe", "capsule",
    "carafe", "carbone", "cargaison", "carotte", "cascade", "casque", "cavale", "cedre",
    "ceinture", "cendrier", "cerise", "chalet", "chameau", "chandelle", "chapiteau", "charbon",
    "chariot", "chaudron", "chemin", "chenille", "cheville", "chiffre", "chorale", "cigogne",
    "ciment", "citerne", "citron", "clairon", "clavier", "clocher", "cobalt", "cocon",
    "colibri", "colline", "comete", "compas", "confetti", "corail", "cordage", "corniche",
    "coupole", "courroie", "cratere", "crayon", "crinière", "cristal", "crochet", "cuivre",
    "cumulus", "cyclone", "dahlia", "damier", "dauphin", "dedale", "delta", "diamant",
    "dolmen", "domino", "dorade", "douane", "drapeau", "dune", "ebene", "echarpe",
    "echelle", "eclair", "ecluse", "ecorce", "ecran", "ecureuil", "edredon", "eglise",
    "elastique", "email", "emeraude", "encrier", "enclume", "epave", "epingle", "erable",
    "escalier", "escargot", "essaim", "estuaire", "etable", "etendard", "etoile", "etrier",
    "eventail", "falaise", "fanion", "fantome", "faucon", "fenetre", "ferraille", "festin",
    "feutre", "figue", "filet", "flacon", "flamant", "flanelle", "fleuve", "flocon",
    "flute", "fontaine", "forge", "fossile", "fougere", "foulard", "fourmi", "fresque",
    "frimas", "fusain", "galet", "galerie", "gantelet", "garage", "gazelle", "geyser",
    "girafe", "givre", "glacier", "gobelet", "goeland", "gouffre", "goutte", "granit",
    "grelot", "grenade", "grillage", "grotte", "guepard", "guirlande", "hameau", "hangar",
    "harpon", "hibou", "horizon", "houblon", "hublot", "iceberg", "igloo", "iguane",
    "ivoire", "jachere", "jardin", "jasmin", "jonquille", "jument", "kayak", "labyrinthe",
    "lagune", "lamelle", "lanterne", "lasso", "lavande", "levier", "lezard", "liane",
    "lichen", "limace", "linceul", "lingot", "loriot", "losange", "lucarne", "lupin",
    "lustre", "machoire", "madrier", "magnolia", "maillon", "malle", "mandarine", "manteau",
    "marbre", "marmite", "matelas", "medaille", "meduse", "melodie", "menhir", "mercure",
    "meridien", "mesange", "meteore", "minerai", "mirage", "module", "moineau", "moisson",
)


def _shared(identity: Identity, peer_id: str) -> bytes:
    """Secret partagé X25519, identique des deux côtés et d'eux seuls."""
    return bytes(Box(identity.private_key, curve_public_key(peer_id)))


def _digest(identity: Identity, peer_id: str) -> bytes:
    """
    Condensat du code, lié aux deux identités.

    Les identifiants sont triés afin que les deux correspondants obtiennent la
    même valeur, quel que soit celui qui a initié la conversation.
    """
    premier, second = sorted((identity.peer_id, peer_id))
    message = _SAS_CONTEXT + bytes.fromhex(premier) + bytes.fromhex(second)
    return hmac.new(_shared(identity, peer_id), message, hashlib.sha256).digest()


def sas_words(identity: Identity, peer_id: str, count: int = DEFAULT_WORDS) -> list[str]:
    """
    Code d'authentification, sous forme de mots prononçables.

    Des mots plutôt que des chiffres : lire « chalet · givre · lucarne · sardine »
    au téléphone est fiable, épeler trente-deux caractères hexadécimaux ne l'est
    pas — et une vérification qu'on ne fait pas ne protège de rien.
    """
    if not 3 <= count <= 8:
        raise ValueError("Le code doit comporter de 3 à 8 mots.")
    condensat = _digest(identity, peer_id)
    return [WORDLIST[condensat[i] % len(WORDLIST)] for i in range(count)]


def sas_phrase(identity: Identity, peer_id: str, count: int = DEFAULT_WORDS) -> str:
    """Code prêt à être lu à voix haute."""
    return " · ".join(sas_words(identity, peer_id, count))


def sas_digits(identity: Identity, peer_id: str,
               count: int = DEFAULT_DIGITS) -> str:
    """
    Variante numérique, pour les correspondants ne partageant pas la langue.

    Deux défauts corrigés. Elle ne comptait que six chiffres — un million de
    valeurs, soit vingt bits — quand la variante en mots en offrait trente-deux :
    quatre mille fois plus faible, pour un dispositif présenté comme
    équivalent. Et la valeur était tirée de quatre octets seulement, ce qui
    plafonnait l'entropie quel que soit le nombre de chiffres demandé.

    Quinze chiffres offrent près de cinquante bits, à parité avec les six mots,
    et se dictent par groupes de cinq.
    """
    if not 6 <= count <= 24:
        raise ValueError("Le code numérique compte de 6 à 24 chiffres.")
    condensat = _digest(identity, peer_id)
    # Assez d'octets pour couvrir la plage demandée : sinon l'entropie est
    # bornée par la troncature, non par le nombre de chiffres.
    octets = min(len(condensat), (count * 10 // 3 + 7) // 8 + 1)
    valeur = int.from_bytes(condensat[:octets], "big") % (10 ** count)
    return str(valeur).zfill(count)


def sas_digits_groupes(identity: Identity, peer_id: str,
                       count: int = DEFAULT_DIGITS) -> str:
    """Code numérique groupé par cinq, pour être dicté sans se perdre."""
    brut = sas_digits(identity, peer_id, count)
    return " ".join(brut[i:i + 5] for i in range(0, len(brut), 5))


def compare(identity: Identity, peer_id: str, propose: str,
            count: int = DEFAULT_WORDS) -> bool:
    """
    Compare un code annoncé au code attendu, en tolérant la mise en forme.

    La comparaison s'effectue en temps constant : une comparaison naïve
    divulguerait, par sa durée, le nombre de mots corrects — information
    exploitable pour deviner le code mot à mot.
    """
    def normaliser(texte: str) -> str:
        import unicodedata
        sans_accent = "".join(
            c for c in unicodedata.normalize("NFD", texte.lower())
            if unicodedata.category(c) != "Mn")
        return " ".join(sans_accent.replace("·", " ").replace("-", " ").split())

    if propose.strip().isdigit():
        return hmac.compare_digest(normaliser(propose),
                                   sas_digits(identity, peer_id, len(propose.strip())))
    attendu = normaliser(" ".join(sas_words(identity, peer_id, count)))
    return hmac.compare_digest(normaliser(propose), attendu)


def digits_entropy_bits(count: int = DEFAULT_DIGITS) -> float:
    """Entropie réelle de la variante numérique, en bits."""
    import math

    condensat_bits = 8 * min(32, (count * 10 // 3 + 7) // 8 + 1)
    return min(condensat_bits, math.log2(10 ** count))


def entropy_bits(count: int = DEFAULT_WORDS) -> int:
    """Entropie du code, en bits : huit bits par mot."""
    return count * 8
