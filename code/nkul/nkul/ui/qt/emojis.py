"""
nkul/ui/qt/emojis.py — Sélecteur d'emojis.

Un emoji est un caractère Unicode comme un autre : il voyage dans le texte
chiffré, sans image ni service extérieur. Chaque emoji porte des mots-clés en
français et en anglais pour la recherche (« rire », « coeur », « cameroun »…).
Les plus employés remontent en tête (« Récents »).
"""

from __future__ import annotations

import unicodedata

from PyQt5.QtCore import QSize, Qt, pyqtSignal
from PyQt5.QtGui import QFont
from PyQt5.QtWidgets import (
    QFrame, QGridLayout, QLabel, QLineEdit, QScrollArea, QTabWidget, QToolButton,
    QVBoxLayout, QWidget,
)

from .theme import C, EMOJI_STACK, ui_font

# (emoji, mots-clés) — les mots-clés servent à la recherche.
CATEGORIES: dict[str, tuple[str, list[tuple[str, str]]]] = {
    "visages": ("😀", [
        ("😀", "sourire content smile happy"), ("😃", "sourire joie grin"),
        ("😄", "rire joie laugh"), ("😁", "dents sourire grin"),
        ("😆", "rire fort laugh"), ("😅", "sueur rire gene sweat"),
        ("🤣", "mort de rire mdr lol rofl"), ("😂", "larmes de joie mdr lol joy"),
        ("🙂", "sourire leger slight smile"), ("😉", "clin d'oeil wink"),
        ("😊", "rougir sourire blush"), ("😇", "ange innocent angel"),
        ("🥰", "amoureux coeurs love"), ("😍", "yeux coeur amour love"),
        ("🤩", "etoiles ebloui star struck"), ("😘", "bisou kiss"),
        ("😋", "miam delicieux yum"), ("😛", "langue tongue"),
        ("😜", "langue clin d'oeil wink tongue"), ("🤪", "fou zany crazy"),
        ("🤗", "calin accolade hug"), ("🤭", "oups main bouche oops"),
        ("🤫", "chut silence shush"), ("🤔", "reflechir hmm think"),
        ("😐", "neutre neutral"), ("😑", "sans expression expressionless"),
        ("😶", "sans voix speechless"), ("🙄", "lever les yeux eye roll"),
        ("😏", "narquois smirk"), ("😬", "grimace gene grimace"),
        ("😌", "soulage relieved"), ("😔", "pensif triste pensive"),
        ("😪", "somnolent sleepy"), ("😴", "dormir sommeil sleep"),
        ("😷", "masque malade mask"), ("🤒", "fievre malade sick"),
        ("🤧", "eternuer rhume sneeze"), ("🥵", "chaud canicule hot"),
        ("🥶", "froid cold"), ("😵", "etourdi dizzy"),
        ("🤯", "explose tete mind blown"), ("🥳", "fete anniversaire party"),
        ("😎", "lunettes cool sunglasses"), ("🤓", "intello nerd"),
        ("😕", "confus confused"), ("😟", "inquiet worried"),
        ("🙁", "triste leger frown"), ("😮", "surpris oh wow"),
        ("😲", "stupefait astonished"), ("😳", "rouge gene flushed"),
        ("🥺", "supplier yeux suppliants pleading"), ("😢", "pleurer larme cry"),
        ("😭", "sanglots pleurer sob"), ("😱", "peur cri scream"),
        ("😖", "contrarie confounded"), ("😞", "decu disappointed"),
        ("😓", "sueur froide downcast"), ("😩", "epuise weary"),
        ("😤", "furieux triomphe huff"), ("😡", "colere rage angry"),
        ("🤬", "insulte jurons cursing"), ("😈", "diable malin devil"),
        ("💀", "crane mort skull"), ("💩", "caca poop"),
        ("🤡", "clown"), ("👻", "fantome ghost"), ("👽", "extraterrestre alien"),
        ("🤖", "robot"), ("🙈", "singe ne pas voir monkey"),
        ("🙉", "singe ne pas entendre"), ("🙊", "singe ne pas parler"),
    ]),
    "gestes": ("👍", [
        ("👍", "pouce oui ok d'accord like thumbs up"), ("👎", "pouce non dislike thumbs down"),
        ("👌", "ok parfait"), ("✌️", "victoire paix peace"), ("🤞", "croiser les doigts chance"),
        ("🤟", "je t'aime love you"), ("🤘", "rock"), ("🤙", "appelle-moi call me"),
        ("👈", "gauche left"), ("👉", "droite right"), ("👆", "haut up"),
        ("👇", "bas down"), ("☝️", "index attention"), ("✋", "main stop"),
        ("🖐️", "main ouverte hand"), ("👋", "salut coucou bonjour wave"),
        ("👏", "applaudir bravo clap"), ("🙌", "hourra celebrer raise hands"),
        ("👐", "mains ouvertes"), ("🤲", "paumes priere doua"), ("🤝", "poignee de main accord deal handshake"),
        ("🙏", "merci priere svp please thanks pray"), ("✍️", "ecrire write"),
        ("💪", "force muscle strong"), ("🦾", "bras mecanique"),
        ("👀", "yeux regarder eyes"), ("👂", "oreille ear"), ("👃", "nez nose"),
        ("🧠", "cerveau brain"), ("🫶", "coeur mains heart hands"),
    ]),
    "personnes": ("👨🏾", [
        ("👶🏾", "bebe baby"), ("🧒🏾", "enfant child"), ("👦🏾", "garcon boy"),
        ("👧🏾", "fille girl"), ("👨🏾", "homme man"), ("👩🏾", "femme woman"),
        ("🧓🏾", "personne agee elder"), ("👴🏾", "grand-pere vieux old man"),
        ("👵🏾", "grand-mere vieille old woman"), ("👨🏾‍⚕️", "medecin docteur doctor"),
        ("👩🏾‍⚕️", "infirmiere medecin nurse"), ("👨🏾‍🏫", "enseignant professeur teacher"),
        ("👩🏾‍🎓", "etudiante diplome student"), ("👨🏾‍🌾", "agriculteur paysan farmer"),
        ("👩🏾‍💻", "informaticienne developpeuse"), ("👨🏾‍💼", "employe bureau"),
        ("👮🏾", "police"), ("👷🏾", "ouvrier chantier"), ("🤰🏾", "enceinte pregnant"),
        ("🤱🏾", "allaiter maman"), ("🙋🏾", "lever la main"), ("🤷🏾", "hausser les epaules shrug"),
        ("🤦🏾", "facepalm desespoir"), ("💃🏾", "danser danse dance"), ("🕺🏾", "danser homme"),
        ("👪", "famille family"), ("💑", "couple"), ("🏃🏾", "courir run"),
        ("🚶🏾", "marcher walk"), ("🧎🏾", "genou"),
    ]),
    "coeurs": ("❤️", [
        ("❤️", "coeur amour rouge heart love"), ("🧡", "coeur orange"), ("💛", "coeur jaune"),
        ("💚", "coeur vert"), ("💙", "coeur bleu"), ("💜", "coeur violet"),
        ("🤎", "coeur marron"), ("🖤", "coeur noir"), ("🤍", "coeur blanc"),
        ("💔", "coeur brise chagrin broken"), ("❣️", "exclamation coeur"),
        ("💕", "deux coeurs"), ("💞", "coeurs tournants"), ("💓", "coeur battant"),
        ("💗", "coeur grandissant"), ("💖", "coeur etincelant"), ("💘", "coeur fleche cupidon"),
        ("💝", "coeur cadeau"), ("💯", "cent pourcent parfait hundred"), ("💋", "bisou levres"),
        ("💌", "lettre d'amour"), ("✨", "etincelles sparkles"), ("🔥", "feu top fire"),
        ("⭐", "etoile star"), ("🌟", "etoile brillante"), ("💫", "vertige etoile"),
        ("💥", "boum explosion"), ("💤", "dodo sommeil zzz"),
    ]),
    "nature": ("🌴", [
        ("🌴", "palmier palm"), ("🌳", "arbre tree"), ("🌱", "pousse plante"),
        ("🌿", "herbe feuille"), ("🍀", "trefle chance"), ("🌺", "hibiscus fleur"),
        ("🌻", "tournesol"), ("🌹", "rose"), ("🌸", "fleur cerisier"), ("🌵", "cactus"),
        ("☀️", "soleil sun"), ("🌤️", "soleil nuage"), ("⛅", "nuageux"), ("🌧️", "pluie rain"),
        ("⛈️", "orage storm"), ("🌈", "arc-en-ciel rainbow"), ("🌙", "lune moon"),
        ("🌊", "vague mer ocean"), ("🌍", "afrique terre monde globe africa"),
        ("🦁", "lion"), ("🐘", "elephant"), ("🦒", "girafe"), ("🦓", "zebre"),
        ("🦍", "gorille"), ("🐒", "singe monkey"), ("🐊", "crocodile"), ("🐍", "serpent"),
        ("🦜", "perroquet"), ("🐓", "coq poulet"), ("🐐", "chevre goat"), ("🐄", "vache"),
        ("🐕", "chien dog"), ("🐈", "chat cat"), ("🐟", "poisson fish"), ("🦋", "papillon"),
        ("🐝", "abeille"), ("🐜", "fourmi"), ("🦟", "moustique"),
    ]),
    "cuisine": ("🍲", [
        ("🍲", "plat ragout ndole marmite stew"), ("🍛", "riz sauce curry"), ("🍚", "riz rice"),
        ("🍗", "poulet cuisse chicken"), ("🍖", "viande meat"), ("🐟", "poisson braise"),
        ("🥘", "poele plat"), ("🍠", "patate douce igname"), ("🌽", "mais corn"),
        ("🥜", "arachide cacahuete peanut"), ("🥥", "noix de coco"), ("🍌", "banane plantain"),
        ("🥭", "mangue mango"), ("🍍", "ananas"), ("🍉", "pasteque"), ("🍊", "orange"),
        ("🍋", "citron"), ("🥑", "avocat"), ("🍅", "tomate"), ("🌶️", "piment pepper"),
        ("🧅", "oignon"), ("🥖", "pain baguette"), ("🍞", "pain"), ("🥚", "oeuf"),
        ("🍳", "omelette cuisiner"), ("🍕", "pizza"), ("🍔", "burger"), ("🍟", "frites"),
        ("🍰", "gateau"), ("🎂", "gateau anniversaire birthday"), ("🍫", "chocolat cacao"),
        ("☕", "cafe coffee"), ("🍵", "the tea"), ("🥤", "boisson soda"),
        ("🍺", "biere beer"), ("🍷", "vin"), ("🥂", "trinquer sante cheers"), ("🍽️", "repas manger"),
    ]),
    "activites": ("⚽", [
        ("⚽", "football foot lions indomptables"), ("🏀", "basket"), ("🏐", "volley"),
        ("🎾", "tennis"), ("🏃🏾‍♂️", "course"), ("🥇", "medaille or premier"),
        ("🏆", "trophee coupe victoire"), ("🎉", "fete bravo party"), ("🎊", "confettis"),
        ("🎈", "ballon"), ("🎁", "cadeau gift"), ("🎶", "musique notes"), ("🎵", "note musique"),
        ("🥁", "tambour nkul tam-tam drum"), ("🎸", "guitare"), ("🎤", "micro chanter"),
        ("🎧", "casque ecouter"), ("📸", "photo"), ("🎬", "film cinema"), ("🎮", "jeu video"),
        ("♟️", "echecs"), ("🎲", "de jeu"), ("📚", "livres etudier"), ("✏️", "crayon"),
    ]),
    "lieux": ("🚕", [
        ("🚕", "taxi"), ("🚗", "voiture car"), ("🚌", "bus car"), ("🏍️", "moto benskin"),
        ("🚲", "velo"), ("🚂", "train"), ("✈️", "avion voyage plane"), ("🚢", "bateau"),
        ("⛽", "essence carburant"), ("🚦", "feu circulation"), ("🏠", "maison home"),
        ("🏡", "maison jardin"), ("🏢", "bureau immeuble"), ("🏥", "hopital"),
        ("🏫", "ecole school"), ("🏦", "banque"), ("🏪", "boutique"), ("⛪", "eglise"),
        ("🕌", "mosquee"), ("🏟️", "stade"), ("🏖️", "plage"), ("⛰️", "montagne mont cameroun"),
        ("🌋", "volcan"), ("🗺️", "carte"), ("📍", "position lieu ici pin"),
    ]),
    "objets": ("📱", [
        ("📱", "telephone portable phone"), ("☎️", "telephone fixe"), ("📞", "appel combine call"),
        ("💻", "ordinateur laptop"), ("🖥️", "ecran"), ("⌨️", "clavier"), ("🔋", "batterie"),
        ("🔌", "prise courant"), ("💡", "idee ampoule"), ("🔦", "lampe torche"),
        ("📷", "appareil photo"), ("🎥", "camera video"), ("📺", "television"),
        ("📻", "radio"), ("⏰", "reveil alarme"), ("⌛", "sablier attente"), ("📅", "calendrier date"),
        ("📝", "note memo"), ("📄", "document page"), ("📎", "trombone piece jointe"),
        ("📌", "punaise"), ("✂️", "ciseaux"), ("🔒", "cadenas securite verrou lock"),
        ("🔓", "deverrouille"), ("🔑", "cle key"), ("🛡️", "bouclier protection"),
        ("💰", "argent sac money"), ("💵", "billet"), ("💳", "carte"), ("✉️", "enveloppe courrier"),
        ("📦", "colis"), ("🎒", "sac a dos"), ("💊", "medicament"), ("🩺", "stethoscope"),
    ]),
    "symboles": ("✅", [
        ("✅", "valide oui fait check"), ("☑️", "case cochee"), ("✔️", "coche"),
        ("❌", "non croix faux"), ("❎", "croix"), ("❓", "question"), ("❗", "exclamation"),
        ("⚠️", "attention danger warning"), ("🚫", "interdit"), ("⛔", "sens interdit"),
        ("🆗", "ok"), ("🆕", "nouveau new"), ("🆘", "sos aide help"), ("ℹ️", "information"),
        ("➡️", "fleche droite"), ("⬅️", "fleche gauche"), ("⬆️", "fleche haut"), ("⬇️", "fleche bas"),
        ("🔄", "actualiser"), ("➕", "plus"), ("➖", "moins"), ("✖️", "multiplier"),
        ("🟢", "vert rond"), ("🟡", "jaune rond"), ("🔴", "rouge rond"), ("🔵", "bleu rond"),
        ("⚫", "noir rond"), ("⚪", "blanc rond"), ("♻️", "recycler"),
    ]),
    "drapeaux": ("🇨🇲", [
        ("🇨🇲", "cameroun cameroon"), ("🇬🇦", "gabon"), ("🇬🇶", "guinee equatoriale"),
        ("🇨🇬", "congo brazzaville"), ("🇨🇩", "congo rdc kinshasa"), ("🇨🇫", "centrafrique"),
        ("🇹🇩", "tchad"), ("🇳🇬", "nigeria"), ("🇸🇳", "senegal"), ("🇨🇮", "cote d'ivoire"),
        ("🇬🇭", "ghana"), ("🇲🇱", "mali"), ("🇧🇫", "burkina faso"), ("🇧🇯", "benin"),
        ("🇹🇬", "togo"), ("🇬🇳", "guinee"), ("🇳🇪", "niger"), ("🇲🇦", "maroc"),
        ("🇩🇿", "algerie"), ("🇹🇳", "tunisie"), ("🇪🇬", "egypte"), ("🇪🇹", "ethiopie"),
        ("🇰🇪", "kenya"), ("🇷🇼", "rwanda"), ("🇿🇦", "afrique du sud"), ("🇦🇴", "angola"),
        ("🇲🇬", "madagascar"), ("🇫🇷", "france"), ("🇧🇪", "belgique"), ("🇨🇦", "canada"),
        ("🇺🇸", "etats-unis usa"), ("🇬🇧", "royaume-uni angleterre"), ("🇩🇪", "allemagne"),
        ("🇨🇳", "chine"), ("🏳️", "drapeau blanc"), ("🏁", "drapeau damier"),
    ]),
}

NOMS_CATEGORIES = {"visages": "Visages", "gestes": "Gestes", "personnes": "Personnes",
                   "coeurs": "Cœurs et étoiles", "nature": "Nature", "cuisine": "Cuisine",
                   "activites": "Activités", "lieux": "Lieux et transports",
                   "objets": "Objets", "symboles": "Symboles", "drapeaux": "Drapeaux"}

MAX_RECENTS = 24


def _sans_accents(texte: str) -> str:
    return "".join(c for c in unicodedata.normalize("NFD", texte.lower())
                   if unicodedata.category(c) != "Mn")


def chercher(texte: str) -> list[str]:
    """Emojis dont un mot-clé commence par le texte saisi (sans accents ni casse)."""
    texte = _sans_accents(texte.strip())
    if not texte:
        return []
    vus, trouves = set(), []
    for _cle, (_icone, liste) in CATEGORIES.items():
        for emoji, mots in liste:
            if emoji in vus:
                continue
            if any(m.startswith(texte) for m in _sans_accents(mots).split()) or texte in _sans_accents(mots):
                vus.add(emoji)
                trouves.append(emoji)
    return trouves


def police_emoji(taille: int = 16) -> QFont:
    font = ui_font(taille)
    font.setFamilies([*EMOJI_STACK, *font.families()])
    return font


class SelecteurEmoji(QFrame):
    """Fenêtre surgissante : recherche, récents, catégories."""

    choisi = pyqtSignal(str)

    def __init__(self, config=None, parent=None) -> None:
        super().__init__(parent, Qt.Popup)
        self.config = config
        self.setObjectName("SelecteurEmoji")
        self.setStyleSheet(f"#SelecteurEmoji {{ background: {C['surface']};"
                           f" border: 1px solid {C['line']}; border-radius: 6px; }}")
        self.setFixedSize(380, 340)
        mise = QVBoxLayout(self)
        mise.setContentsMargins(8, 8, 8, 8)
        mise.setSpacing(6)
        self.recherche = QLineEdit()
        self.recherche.setPlaceholderText("Chercher : rire, cœur, merci, Cameroun…")
        self.recherche.setAccessibleName("Chercher un emoji")
        self.recherche.textChanged.connect(self._filtrer)
        mise.addWidget(self.recherche)
        self.onglets = QTabWidget()
        self.onglets.setDocumentMode(True)
        self.onglets.setUsesScrollButtons(True)
        mise.addWidget(self.onglets, 1)
        self.page_recents = self._grille(self.recents())
        self.onglets.addTab(self.page_recents, "🕘")
        self.onglets.setTabToolTip(0, "Récents")
        for cle, (icone, liste) in CATEGORIES.items():
            index = self.onglets.addTab(self._grille([e for e, _ in liste]), icone)
            self.onglets.setTabToolTip(index, NOMS_CATEGORIES[cle])
        self.onglets.tabBar().setFont(police_emoji(13))
        self.resultats = None
        if not self.recents():
            self.onglets.setCurrentIndex(1)

    def recents(self) -> list[str]:
        if self.config is None:
            return []
        return list(self.config.get("ui.emojis_recents", []) or [])[:MAX_RECENTS]

    def _grille(self, emojis: list[str]) -> QScrollArea:
        zone = QScrollArea()
        zone.setWidgetResizable(True)
        hote = QWidget()
        grille = QGridLayout(hote)
        grille.setSpacing(2)
        grille.setContentsMargins(2, 2, 2, 2)
        if not emojis:
            vide = QLabel("Les emojis employés apparaîtront ici.")
            vide.setStyleSheet(f"color: {C['slate']};")
            grille.addWidget(vide, 0, 0)
        for i, emoji in enumerate(emojis):
            bouton = QToolButton()
            bouton.setText(emoji)
            bouton.setFont(police_emoji(16))
            bouton.setAutoRaise(True)
            bouton.setFixedSize(QSize(38, 36))
            bouton.setToolTip(emoji)
            bouton.setAccessibleName(f"Emoji {emoji}")
            bouton.clicked.connect(lambda _c=False, e=emoji: self._choisir(e))
            grille.addWidget(bouton, i // 8, i % 8)
        grille.setRowStretch(grille.rowCount(), 1)
        zone.setWidget(hote)
        return zone

    def _filtrer(self, texte: str) -> None:
        if self.resultats is not None:
            self.onglets.removeTab(self.onglets.indexOf(self.resultats))
            self.resultats.deleteLater()
            self.resultats = None
        if texte.strip():
            self.resultats = self._grille(chercher(texte))
            self.onglets.insertTab(0, self.resultats, "🔍")
            self.onglets.setCurrentIndex(0)

    def _choisir(self, emoji: str) -> None:
        if self.config is not None:
            recents = [emoji] + [e for e in self.recents() if e != emoji]
            self.config.set("ui.emojis_recents", recents[:MAX_RECENTS])
        self.choisi.emit(emoji)
        self.close()
