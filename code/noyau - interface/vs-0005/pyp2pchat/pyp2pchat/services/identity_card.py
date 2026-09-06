"""
services/identity_card.py — Carte d'identité échangeable.

Un correspondant vous envoie une image par courriel ou messagerie ; vous la
chargez, et le système en extrait son identifiant, son adresse et sa signature.
C'est commode, et cela supprime la saisie de soixante-quatre caractères
hexadécimaux — source d'erreurs et de renoncement.

Il faut cependant énoncer clairement ce que cela apporte, et ce que cela
n'apporte pas.

La carte est **signée** par la clé qu'elle annonce. Cela garantit qu'elle n'a
pas été altérée en route et qu'elle a bien été fabriquée par le détenteur de
cette clé privée. Un attaquant purement passif ne peut donc pas en forger une.

En revanche, **une carte valide ne prouve pas l'identité de son porteur**. Si
l'attaquant contrôle le canal — votre boîte de courriel, votre messagerie — il
remplace la carte par la sienne, parfaitement signée par *sa* clé. Le système
n'y verra que du feu, car il n'a aucun moyen de savoir quelle clé vous
attendiez.

La carte est donc un accélérateur de saisie, pas une preuve. La preuve, c'est le
code court partagé (cf. core/crypto/sas.py), qui dépend des deux clés à la fois
et qu'un intercepteur ne peut pas faire concorder. La carte l'affiche d'ailleurs
en clair pour inviter à la vérification.
"""

from __future__ import annotations

import base64
import time
from dataclasses import dataclass
from pathlib import Path

import cbor2

from ..core.crypto.identity import Identity, fingerprint_of, verify_signature
from ..core.crypto.seal import GRID, seal_matrix

PREFIX = "PYP2P1:"
CARD_VERSION = 1
MAX_CARD_AGE = 90 * 86400        # au-delà, l'adresse annoncée est probablement caduque

# Verdicts d'importation
AUTHENTIQUE = "authentique"          # signature valide, pair inconnu jusqu'ici
CONCORDE = "concorde"                # signature valide, correspond au pair déjà connu
CONFLIT = "conflit"                  # pair connu, mais sous une autre clé
INVALIDE = "invalide"                # signature fausse ou carte illisible


class CardError(Exception):
    """Carte illisible, malformée ou dont la signature ne vérifie pas."""


@dataclass
class IdentityCard:
    """Contenu d'une carte d'identité."""

    peer_id: str
    alias: str = ""
    endpoint: str | None = None
    onion: str | None = None
    created_at: int = 0
    version: int = CARD_VERSION

    @property
    def fingerprint(self) -> str:
        return fingerprint_of(self.peer_id)

    @property
    def age_days(self) -> int:
        return max(0, int((time.time() - self.created_at) / 86400))

    @property
    def stale(self) -> bool:
        return self.created_at > 0 and (time.time() - self.created_at) > MAX_CARD_AGE


@dataclass
class CardVerdict:
    """Issue d'une importation, et ce qu'elle autorise à conclure."""

    level: str
    card: IdentityCard | None
    message: str
    known_peer_id: str | None = None

    @property
    def usable(self) -> bool:
        return self.level in (AUTHENTIQUE, CONCORDE)


# ------------------------------------------------------------------ fabrication

def build(identity: Identity, alias: str = "", endpoint: str | None = None,
          onion: str | None = None) -> str:
    """
    Compose une carte signée, sous forme de texte transportable.

    La signature couvre l'ensemble des champs : modifier l'adresse annoncée sans
    disposer de la clé privée est impossible.
    """
    corps = cbor2.dumps({
        "v": CARD_VERSION, "pid": identity.peer_id, "alias": alias or "",
        "ep": endpoint, "onion": onion, "ts": int(time.time()),
    }, canonical=True)
    enveloppe = cbor2.dumps({"b": corps, "s": identity.sign(corps)}, canonical=True)
    return PREFIX + base64.urlsafe_b64encode(enveloppe).decode().rstrip("=")


def parse(texte: str) -> IdentityCard:
    """
    Relit une carte et vérifie sa signature.

    Lève CardError si la carte est illisible ou si la signature ne correspond pas
    à l'identifiant qu'elle annonce.
    """
    texte = texte.strip()
    if not texte.startswith(PREFIX):
        raise CardError("Ce n'est pas une carte PyP2PChat.")
    brut = texte[len(PREFIX):].strip()
    try:
        remplissage = "=" * (-len(brut) % 4)
        enveloppe = cbor2.loads(base64.urlsafe_b64decode(brut + remplissage))
        corps_raw, signature = enveloppe["b"], enveloppe["s"]
        corps = cbor2.loads(corps_raw)
    except Exception as exc:
        raise CardError("Carte illisible ou tronquée.") from exc

    peer_id = corps.get("pid")
    if not isinstance(peer_id, str) or len(peer_id) != 64:
        raise CardError("Identifiant absent ou de longueur incorrecte.")
    try:
        bytes.fromhex(peer_id)
    except ValueError as exc:
        raise CardError("Identifiant non hexadécimal.") from exc

    if not verify_signature(peer_id, corps_raw, signature):
        raise CardError(
            "Signature invalide : la carte a été altérée, ou elle a été forgée "
            "par quelqu'un qui ne détient pas cette clé.")

    return IdentityCard(
        peer_id=peer_id, alias=str(corps.get("alias") or "")[:40],
        endpoint=corps.get("ep"), onion=corps.get("onion"),
        created_at=int(corps.get("ts", 0) or 0), version=int(corps.get("v", 1)))


def evaluate(card: IdentityCard, registry) -> CardVerdict:
    """
    Confronte une carte au registre local et rend un verdict circonstancié.

    Le cas important est le conflit : un correspondant déjà connu qui se présente
    sous une autre clé. C'est le symptôme d'une interception, ou d'une rotation
    d'identité légitime — l'utilisateur doit trancher, et jamais le système à sa
    place.
    """
    connu = registry.get(card.peer_id) if registry else None
    if connu is not None:
        return CardVerdict(
            CONCORDE, card,
            f"Cette carte correspond à {connu.label}, déjà enregistré.",
            known_peer_id=card.peer_id)

    homonyme = None
    if registry and card.alias:
        homonyme = next((p for p in registry.all()
                         if p.alias and p.alias.lower() == card.alias.lower()), None)
    if homonyme is not None:
        return CardVerdict(
            CONFLIT, card,
            f"Vous connaissez déjà « {card.alias} » sous une autre clé.\n"
            "Deux explications : ce correspondant a changé d'identité, ou "
            "quelqu'un se fait passer pour lui.\n"
            "Ne remplacez rien avant d'avoir confirmé de vive voix.",
            known_peer_id=homonyme.peer_id)

    return CardVerdict(
        AUTHENTIQUE, card,
        "Carte authentique : elle n'a pas été altérée et provient bien du "
        "détenteur de cette clé.\n"
        "Cela ne prouve pas encore qui il est : confirmez le code court de "
        "vive voix avant d'échanger quoi que ce soit de sensible.")


# ------------------------------------------------------------------- rendu image

def render(identity: Identity, path: Path, alias: str = "",
           endpoint: str | None = None, onion: str | None = None,
           sas: str | None = None) -> Path:
    """
    Produit l'image de la carte : sceau, empreinte, code-barres et consignes.

    L'image est lisible par un humain autant que par la machine. Un
    correspondant sans PyP2PChat peut recopier l'empreinte à la main ; un
    correspondant équipé charge simplement l'image.
    """
    from PIL import Image, ImageDraw, ImageFont

    texte_carte = build(identity, alias, endpoint, onion)

    largeur, hauteur = 1000, 620
    encre, petrol, ardoise = (16, 21, 25), (20, 83, 94), (90, 102, 114)
    image = Image.new("RGB", (largeur, hauteur), (228, 233, 229))
    dessin = ImageDraw.Draw(image)

    def police(taille: int, gras: bool = False):
        chemins = ([
            "/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf",
            "/usr/share/fonts/truetype/liberation/LiberationSans-Bold.ttf",
        ] if gras else [
            "/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf",
            "/usr/share/fonts/truetype/liberation/LiberationSans-Regular.ttf",
        ])
        for chemin in chemins:
            try:
                return ImageFont.truetype(chemin, taille)
            except OSError:
                continue
        return ImageFont.load_default()

    def mono(taille: int):
        for chemin in ("/usr/share/fonts/truetype/dejavu/DejaVuSansMono-Bold.ttf",
                       "/usr/share/fonts/truetype/liberation/LiberationMono-Bold.ttf"):
            try:
                return ImageFont.truetype(chemin, taille)
            except OSError:
                continue
        return ImageFont.load_default()

    dessin.rectangle([0, 0, largeur, 76], fill=petrol)
    dessin.text((36, 22), "PyP2PChat — carte d'identité", font=police(26, True),
                fill=(255, 255, 255))

    _draw_seal(dessin, 40, 116, 190, identity.peer_id)

    x = 268
    dessin.text((x, 116), alias or "Sans nom", font=police(30, True), fill=encre)
    dessin.text((x, 162), "Empreinte — à comparer de vive voix",
                font=police(15), fill=ardoise)
    groupes = identity.fingerprint.split()
    dessin.text((x, 186), " ".join(groupes[:4]), font=mono(25), fill=petrol)
    dessin.text((x, 220), " ".join(groupes[4:]), font=mono(25), fill=petrol)

    ligne = 268
    dessin.text((x, ligne), f"Identifiant : {identity.peer_id[:32]}…",
                font=mono(13), fill=ardoise)
    if endpoint:
        ligne += 22
        dessin.text((x, ligne), f"Adresse     : {endpoint}", font=mono(13), fill=ardoise)
    if onion:
        ligne += 22
        dessin.text((x, ligne), f"Service caché : {onion}", font=mono(13), fill=ardoise)

    _draw_qr(image, texte_carte, 40, 330, 250)

    xt = 320
    dessin.text((xt, 340), "Comment s'en servir", font=police(19, True), fill=encre)
    consignes = [
        "1. Votre correspondant charge cette image dans PyP2PChat.",
        "2. Vous vous appelez, et vous comparez le code court à voix haute.",
        "3. Les codes concordent : vous pouvez vous approuver mutuellement.",
    ]
    for index, texte in enumerate(consignes):
        dessin.text((xt, 374 + index * 26), texte, font=police(15), fill=ardoise)

    dessin.line([(xt, 462), (largeur - 40, 462)], fill=(200, 210, 204), width=1)
    dessin.text((xt, 476), "Code court attendu", font=police(15), fill=ardoise)
    dessin.text((xt, 500), sas or "— visible dans PyP2PChat après le premier contact —",
                font=mono(21) if sas else police(15), fill=petrol if sas else ardoise)

    dessin.text((xt, 546),
                "Une carte reçue par courriel ou messagerie ne prouve pas qui vous",
                font=police(13), fill=(150, 34, 42))
    dessin.text((xt, 566),
                "écrit : seule la comparaison du code court, de vive voix, le fait.",
                font=police(13), fill=(150, 34, 42))

    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    image.save(path, "PNG")
    return path


def _draw_seal(dessin, x: int, y: int, taille: int, peer_id: str) -> None:
    """Trace le sceau, avec exactement le même motif que l'interface."""
    dessin.rounded_rectangle([x, y, x + taille, y + taille], radius=int(taille * 0.16),
                             fill=(247, 249, 246), outline=(15, 107, 79), width=4)
    marge = taille * 0.08
    cellule = (taille - 2 * marge) / GRID
    for ligne, rangee in enumerate(seal_matrix(peer_id)):
        for colonne, valeur in enumerate(rangee):
            if valeur == 0:
                continue
            cx = x + marge + colonne * cellule + cellule / 2
            cy = y + marge + ligne * cellule + cellule / 2
            proportion, melange = ((0.44, 0.72), (0.70, 0.38), (0.94, 0.0))[valeur - 1]
            cote = cellule * proportion / 2
            couleur = tuple(int(20 + (228 - 20) * melange) if i == 0 else
                            int(c + (233 - c) * melange)
                            for i, c in enumerate((20, 83, 94)))
            dessin.polygon([(cx, cy - cote), (cx + cote, cy),
                            (cx, cy + cote), (cx - cote, cy)], fill=couleur)


def _draw_qr(image, texte: str, x: int, y: int, taille: int) -> None:
    """Insère le code-barres contenant la carte signée."""
    import qrcode

    code = qrcode.QRCode(error_correction=qrcode.constants.ERROR_CORRECT_M, box_size=4,
                         border=2)
    code.add_data(texte)
    code.make(fit=True)
    vignette = code.make_image(fill_color="#14535E", back_color="#F7F9F6").convert("RGB")
    image.paste(vignette.resize((taille, taille)), (x, y))


# ------------------------------------------------------------------- lecture

def read_text(chemin_ou_texte: str) -> str:
    """Extrait le texte d'une carte depuis un fichier texte ou une saisie directe."""
    candidat = Path(chemin_ou_texte)
    if candidat.exists() and candidat.suffix.lower() in (".txt", ".card", ""):
        return candidat.read_text(encoding="utf-8", errors="replace").strip()
    return chemin_ou_texte.strip()


def read_image(path: Path) -> str:
    """
    Lit le code-barres d'une image de carte.

    Retourne le texte brut de la carte ; la vérification de signature relève de
    `parse`, afin que la lecture reste une opération purement mécanique.
    """
    try:
        import cv2
    except ImportError as exc:  # pragma: no cover
        raise CardError(
            "La lecture d'image exige OpenCV : pip install opencv-python-headless") from exc

    path = Path(path)
    if not path.exists():
        raise CardError(f"Image introuvable : {path}")

    image = cv2.imread(str(path))
    if image is None:
        raise CardError("Image illisible ou format non reconnu.")

    detecteur = cv2.QRCodeDetector()
    texte, _, _ = detecteur.detectAndDecode(image)
    if not texte:
        # Une photographie d'écran est souvent trop petite ou trop contrastée :
        # un agrandissement suffit généralement à rendre le code lisible.
        agrandie = cv2.resize(image, None, fx=2.0, fy=2.0, interpolation=cv2.INTER_CUBIC)
        texte, _, _ = detecteur.detectAndDecode(agrandie)
    if not texte:
        gris = cv2.cvtColor(image, cv2.COLOR_BGR2GRAY)
        _, seuillee = cv2.threshold(gris, 0, 255, cv2.THRESH_BINARY + cv2.THRESH_OTSU)
        texte, _, _ = detecteur.detectAndDecode(seuillee)
    if not texte:
        raise CardError(
            "Aucun code-barres lisible dans cette image.\n"
            "Une capture d'écran nette fonctionne mieux qu'une photographie.")
    return texte


def load(source: str, registry=None) -> CardVerdict:
    """
    Charge une carte depuis une image, un fichier texte ou une saisie directe.

    Point d'entrée unique employé par la console et par l'interface graphique.
    """
    chemin = Path(source)
    if chemin.exists() and chemin.suffix.lower() in (".png", ".jpg", ".jpeg",
                                                     ".bmp", ".webp"):
        texte = read_image(chemin)
    else:
        texte = read_text(source)

    try:
        card = parse(texte)
    except CardError as exc:
        return CardVerdict(INVALIDE, None, str(exc))
    return evaluate(card, registry)
