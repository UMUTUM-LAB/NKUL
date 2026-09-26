<img src="docs/logo/nkul.svg" width="96" align="right" alt="NKUL">

# NKUL

**Le tambour qui parle.** Messagerie pair-à-pair décentralisée, chiffrée de bout
en bout, avec interface console et interface graphique.

Le *nkul* est le tambour à fente des Beti et des Ekang, au Cameroun. Sa résonance
portait les messages d'un village à l'autre, et ces messages n'étaient émis,
décodés et relayés que par les initiés. C'est la description exacte de ce que
fait ce logiciel.

Aucun serveur. Aucune inscription. Aucun numéro de téléphone. Votre identité est
une paire de clés Ed25519 générée sur votre machine et qui n'en sort jamais.

---

## Ce que fait ce projet

| | |
|---|---|
| **Identité** | Ed25519 générée localement, scellée sur disque par une phrase secrète |
| **Confidentialité persistante** | Double cliquet — une clé par message, puis effacée |
| **Chiffrement** | X25519 + XSalsa20-Poly1305 de bout en bout, avec rotation des clés de session |
| **Authenticité** | Signature Ed25519 de l'enveloppe complète, vérifiée avant tout déchiffrement |
| **Découverte** | Diffusion UDP locale, DHT Kademlia et canal IPFS, en parallèle |
| **Hors-ligne** | Messages scellés, publiés sur IPFS, annoncés dans le DHT |
| **Groupes** | Groupes tribaux : l'appartenance découle d'un totem partagé, pas d'une liste administrée |
| **Anonymat** | Routage en oignon interne, brassage, trafic de couverture ; Tor optionnel |
| **Anti-abus** | Preuve de travail, quota par pair, cache anti-rejeu, réputation locale |
| **Appels** | Audio et vidéo — transport temps réel, régulation adaptative |
| **Interface** | Console de 69 commandes, interface graphique Qt, catalogue complet |

Le nœud fonctionne **sans aucun accès à Internet** : sur un réseau local isolé,
la découverte par diffusion et l'échange direct restent pleinement opérationnels.

---

## Installation

```bash
git clone <dépôt> && cd nkul
python -m venv .venv && source .venv/bin/activate
pip install -r requirements.txt
```

Cinq dépendances seulement sont obligatoires : `pynacl`, `cbor2`, `aiohttp`,
`cryptography` et `argon2-cffi`. Les autres élargissent le périmètre :

| Absent | Conséquence |
|---|---|
| `kademlia` | Découverte limitée au réseau local |
| démon IPFS | Messagerie différée et transfert de fichiers désactivés |
| démon Tor | Mode anonyme indisponible — `/tor check` dit précisément ce qui manque |
| `sounddevice`, `opuslib`, `av` | Appels sans voix ni image |
| `pyzbar` | Lecture des cartes moins fiable (OpenCV en secours) |

Dans les trois cas le nœud démarre, signale la restriction, et poursuit.

---

## Démarrage

```bash
# Premier lancement : création de l'identité
python console.py --data ./mon-noeud

# Deux nœuds sur une même machine, pour essayer
python console.py --data ./alice --port 8468
python console.py --data ./bob   --port 8470

# Avec anonymat réseau
python console.py --data ./mon-noeud --tor

# Interface graphique
pip install PyQt5 qasync
python gui.py --data ./mon-noeud
```

Options principales : `--config`, `--data`, `--port`, `--transport-port`,
`--bootstrap HÔTE:PORT`, `--tor`, `--no-dht`, `--no-ipfs`, `--pow N`,
`--passphrase-env VARIABLE` (pour les usages scriptés).

---

## Interface graphique

![Conversation](docs/captures/01-conversation.png)

L'interface est bâtie sur le même noyau que la console : elle n'en réimplémente
aucune logique, et l'onglet **Console** y expose les 69 mêmes commandes, et un catalogue les rend toutes consultables. Les deux
interfaces ne peuvent donc pas diverger.

### Gérer ses correspondants

Clic droit sur un correspondant : ouvrir, renommer, vérifier, tester la
présence, se déconnecter, bloquer, retirer de la liste.

La liste se charge au fil du défilement : soixante lignes d'emblée, la suite à
mesure que vous descendez. Six cents correspondants s'ouvrent en un centième de
seconde, sans plafond — un champ de recherche et un raccourci « Tout charger »
complètent le dispositif. Un rafraîchissement de présence n'annule ni les pages
chargées ni votre position dans la liste.

Au démarrage, le nœud sonde ses correspondants connus : leur état en ligne
apparaît sans qu'il faille les sélectionner un par un.

### Réglages, aide et menus

![Réglages](docs/captures/14-reglages.png)

Tout ce qui se pilotait par commande est accessible par les menus. Chaque
réglage est accompagné d'une phrase qui dit ce qu'il change concrètement, et
ceux dont le mauvais usage est dangereux portent un avertissement. Une aide en
six volets couvre les premiers pas, la vérification d'un correspondant, les
groupes, les fichiers, la confidentialité et les commandes.

### Si Tor ne s'active pas

`/tor check`, ou le bouton **Vérifier que Tor est prêt** dans les réglages,
contrôle chaque condition séparément et indique le geste exact qui la corrige :

```
    ✓  Bibliothèque de routage (aiohttp-socks)
    ✓  Bibliothèque de service caché (stem)
    ✗  Démon Tor sur 127.0.0.1:9050
          → Installez le navigateur Tor depuis torproject.org et laissez-le ouvert
```

Lorsque Tor est demandé mais indisponible, le nœud le signale au démarrage et la
barre d'état affiche « tor indisponible » plutôt que « tor inactif ». Les
communications continuent, chiffrées, sans anonymat réseau.

### Le sceau d'identité

Le point faible de NKUL n'est pas cryptographique, il est humain : rien ne
protège d'une interception au premier contact si personne ne compare les
empreintes hors bande — et personne ne le fait, parce qu'épeler trente-deux
caractères hexadécimaux au téléphone est fastidieux.

Chaque clé publique produit donc un motif géométrique déterministe. Deux
correspondants comparent un dessin au lieu d'épeler du texte. Le motif est
symétrique par miroir, ce qui rend toute différence immédiatement visible.

![Vérification d'empreinte](docs/captures/05-verification.png)

Le sceau ne remplace pas l'empreinte, il la rend praticable : les deux sont
toujours affichés ensemble, et c'est l'empreinte qui fait foi.

### L'état de confiance est toujours visible

Trois couleurs, et elles ne servent qu'à cela :

| | |
|---|---|
| **vert** | approuvé — empreinte vérifiée hors bande |
| **ambre** | authentifié — la clé est prouvée, l'empreinte ne l'est pas |
| **rouge** | bloqué — les trames sont rejetées avant tout déchiffrement |

Tant qu'une empreinte n'a pas été vérifiée, la conversation le rappelle
explicitement plutôt que de laisser croire qu'elle est sûre.

![Pair non vérifié](docs/captures/02-non-verifie.png)

### Groupes et console

![Groupe](docs/captures/03-groupe.png)

![Console intégrée](docs/captures/04-console.png)

---

## Session type

```
  Identifiant : 2ec050dbf8a9ff7a9588ff57d5c298460875ff03564accfc6da7fd1fb5c86ea6
  Empreinte   : CEA8 2AB3 6696 3C15 551F 5E89 51E5 1184
  Transport   : ws://0.0.0.0:9468/ws

nkul> /discover
  3 pairs découverts.

nkul> /add bob 2ec050db… 192.168.1.42:9468
  Contact « bob » enregistré à 192.168.1.42:9468

nkul> /connect bob
  Authentification engagée avec bob.
  Empreinte annoncée : CEA8 2AB3 6696 3C15 551F 5E89 51E5 1184
  Vérifiez-la par un canal distinct, puis approuvez avec /trust.

nkul> /verify bob CEA8 2AB3 6696 3C15 551F 5E89 51E5 1184
  ✓ Empreinte vérifiée. bob est désormais approuvé.

nkul> /msg bob Bonjour, on se voit demain ?
  Envoyé à bob  (id 453e8bae)

[00:45:09] bob › Oui, 10 h au même endroit.

nkul> /group create baobab MonTotemPartageDeVoixAVoix
  Groupe « baobab » créé.
  Transmettez le totem hors-bande — jamais par NKUL.

nkul> /group invite baobab bob
  Invitation envoyée, clé de groupe scellée pour sa clé publique.
```

---

## Commandes

`/help` affiche la liste complète, `/help <commande>` le détail d'une commande.

| Catégorie | Commandes |
|---|---|
| **général** | `/help` `/version` `/status` `/stats` `/clear` `/config` `/quit` |
| **identité** | `/id` `/fingerprint` `/card` `/sas` `/keygen` `/export` `/import` `/rotate` `/sessions` |
| **réseau** | `/connect` `/disconnect` `/peers` `/discover` `/ping` `/bootstrap` `/nat` `/dht` `/onion` |
| **contacts** | `/contacts` `/add` `/del` `/trust` `/untrust` `/block` `/unblock` `/reputation` |
| **messagerie** | `/msg` `/open` `/close` `/reply` `/history` `/unread` `/file` `/transfers` `/accept` `/reject` `/get` `/queue` |
| **groupes** | `/group` `/gmsg` `/ghistory` |
| **sécurité** | `/security` `/audit` `/pow` `/ratelimit` `/verify` `/panic` `/anon` `/lock` `/unlock` `/access` |
| **tor** | `/tor status\|start\|stop\|mode\|newid\|check` |
| **stockage** | `/db` `/ipfs` |
| **diagnostic** | `/log` `/debug` `/trace` |

---

## Architecture

Cinq couches. Une couche n'appelle que la couche immédiatement inférieure et
n'a aucune connaissance des couches supérieures.

```
  ui.console                       présentation
        ↓
  core.kernel                      orchestration, bus d'événements
        ↓
  core.protocol · core.security    enveloppe, validation, quotas
        ↓
  core.crypto                      identité, chiffrement, sessions
        ↓
  core.network · core.storage      transport, DHT, persistance
```

`core.crypto` ne dépend d'aucun autre module du projet : c'est le socle de
confiance, auditable isolément. `core.tor` est optionnel — son absence n'empêche
ni l'importation ni l'exécution.

Le graphe de dépendances est acyclique, ce qui permet de tester la cryptographie
et le protocole entièrement hors réseau.

---

## Emblème et empaquetage

Les fichiers d'icône se trouvent dans `docs/logo` et se régénèrent d'une commande :

```bash
python -m nkul.ui.qt.logo docs/logo
```

| Fichier | Usage |
|---|---|
| `nkul.svg` | vectoriel — site, impression, très grandes définitions |
| `nkul.ico` | Windows — 7 définitions de 16 à 256 px dans un seul fichier |
| `nkul.icns` | macOS |
| `nkul-16.png` … `nkul-512.png` | Linux, documentation |
| `nkul-transparent.png` | sans fond, pour incrustation |

Pour un exécutable Windows :

```bash
pyinstaller --noconsole --icon docs/logo/nkul.ico --name NKUL main.py
```

L'emblème est tracé par le code, non importé : le vectoriel et le rendu de la
fenêtre proviennent de la même géométrie, et un test vérifie qu'ils concordent —
sans quoi l'icône d'un raccourci différerait de celle de l'application.

---

## Tests

```bash
pytest tests -v                              # 140 tests
pytest tests --cov=nkul --cov-report=term

python tests/integration/test_two_nodes.py   # scénario complet à deux nœuds
python tests/integration/test_console.py     # interface console

# Interface graphique : rendu hors écran, aucun serveur X requis
QT_QPA_PLATFORM=offscreen python tests/integration/test_gui.py --captures /tmp/ui
```

Les tests de sécurité simulent un adversaire : usurpation d'identité, rejeu,
inondation, trames surdimensionnées, octets aléatoires, force brute sur un totem,
lecture directe de la base, antidatage, sondage de port.

---

## Deux points d'entrée

```bash
python gui.py      --data ./mon-noeud    # interface de bureau
python console.py  --data ./mon-noeud    # terminal, distant, scriptable
```

Les deux partagent noyau et données : un même répertoire s'ouvre indifféremment
avec l'une ou l'autre.

---

## Vérifier à qui l'on parle — code court

```
/sas bob
      ecureuil · bambou · domino
      ivoire · figue · jasmin

      variante chiffrée : 39376 83907 81483
```

Six mots, **48 bits** : une chance sur 281 000 milliards qu'un intercepteur
produise par hasard le même code. La variante chiffrée compte quinze chiffres
groupés par cinq, à parité d'entropie — elle n'en offrait que vingt bits
auparavant, quatre mille fois moins que les mots, pour un dispositif présenté
comme équivalent.

Le code dérive du secret partagé entre vos **deux** clés : un intercepteur
obtient un secret différent de chaque côté, et ne peut pas vous faire afficher
le même code à tous les deux.

---

## Se trouver et s'authentifier

Après une découverte, un seul des deux nœuds connaît l'autre. L'adresse d'une
connexion entrante étant un **port éphémère sur lequel rien n'écoute**, le
correspondant ne pouvait pas répondre : l'authentification n'aboutissait jamais,
et l'échange restait à sens unique.

Chaque émetteur annonce donc son adresse d'écoute **à l'intérieur du sceau** —
authentifiée par la signature, invisible à un observateur. Une adresse d'écoute
explicitement configurée prime toujours sur celle que le nœud devine.

---

## Expéditeur scellé

L'enveloppe portait `snd`, `rcp` et `typ` en clair. Le contenu était protégé,
**les métadonnées ne l'étaient pas** : un observateur d'une liaison directe, ou
le dernier relais d'un circuit en oignon, dressait le graphe complet des
communications sans déchiffrer une seule charge.

Ne subsiste désormais à l'extérieur que ce qui doit être vérifiable **avant**
tout déchiffrement :

```
  v     3          version
  mid   7f3a…      identifiant — anti-rejeu
  ts    1789…      horodatage — fraîcheur
  ttl   300        durée de vie
  pow   41         preuve de travail — anti-inondation
  seal  <288 octets opaques>
```

Expéditeur, destinataire, nature du message **et la signature elle-même** sont
scellés pour le seul destinataire. La signature laissée dehors identifiait
l'expéditeur aussi sûrement que son nom : il suffisait de l'essayer contre les
clés publiques connues.

| | Avant | Après |
|---|---|---|
| Contenu | protégé | protégé |
| Identité des correspondants | **en clair** | scellée |
| Nature du message | **en clair** | scellée |
| Anti-rejeu, fraîcheur, preuve de travail | avant déchiffrement | avant déchiffrement |

**Ce que cela coûte** : 562 octets pour 200 octets de charge, 5 400 enveloppes
par seconde à l'émission et 16 800 à la réception — un scellement X25519
supplémentaire par message.

**Ce qui change dans les protections** : le quota par pair ne peut plus
s'appliquer avant déchiffrement, puisque l'expéditeur y est inconnu. Un quota par
origine de connexion prend le relais ; le quota par pair s'applique ensuite.

---

## Test d'intrusion

```
python pentest/attaques.py     # rejoue la campagne, affiche chaque verdict
```

Vingt-et-une attaques réparties en douze familles — code qui tente activement de
casser les garanties, non revue de conformité. Une attaque qui perce est une
vulnérabilité ; une attaque qui échoue est une garantie confirmée. Le banc est
intégré à la suite de tests : une garantie qui céderait ferait échouer le build.

| Famille | Ce qui est attaqué |
|---|---|
| A | Contenu et métadonnées — lecture réseau, clé volée contre le passé |
| B | Usurpation d'expéditeur, appel sans authentification |
| C | Rejeu, messages périmés |
| D | Inondation, épuisement, destruction de session par message forgé |
| E–L | Intégrité, fichiers, base au repos, groupes, rétrogradation, contexte |

La campagne a **motivé un durcissement** : le refus du format hérité tenait à un
accident d'implémentation ; il est désormais une règle explicite du validateur.

Toutes les attaques sont repoussées — ce qui ne vaut pas déclaration
d'invulnérabilité : le banc est écrit par la même main que le code, et seul un
**audit externe indépendant** lève cet angle mort.

---

## Hygiène mémoire

```
/memory
```

Ce que Python rend **impossible** : un `bytes` est immuable — on ne peut pas
l'effacer, seulement l'abandonner au ramasse-miettes, qui libère sans remettre à
zéro. Il n'existe aucun moyen, depuis Python, de garantir qu'un secret a disparu
de la mémoire du processus.

Ce qui est obtenu malgré tout :

| | État |
|---|---|
| Clés de chaîne et de message du cliquet | effacées dès consommation |
| Réserve de clés hors séquence | effacée à l'éviction et à la fermeture |
| Notre copie de la clé de base | verrouillée en mémoire, effacée aussitôt |
| Image mémoire en cas de plantage | interdite (`RLIMIT_CORE` à zéro) |
| Zone d'échange | évitée par `mlockall`, si le système l'autorise |
| Phrase secrète | **non effaçable** — mais plus conservée après le démarrage |
| Copies internes de PyNaCl et Fernet | **hors de portée** |
| Copies intermédiaires de l'interpréteur | **hors de portée** |

Les tests ne se contentent pas de vérifier qu'une méthode d'effacement a été
appelée : ils **lisent la mémoire à l'adresse du tampon** et constatent que les
octets sont nuls.

C'est une atténuation sérieuse, non une garantie. Contre un adversaire disposant
de droits privilégiés sur la machine, aucune de ces mesures ne protège.

---

## Confidentialité persistante

Chaque message emploie une clé dérivée de la précédente, puis effacée. Une clé
d'identité compromise **n'ouvre plus la correspondance passée** — c'est le double
cliquet de Signal, bâti sur des primitives standard (X25519, HKDF-SHA256,
HMAC-SHA256, XSalsa20-Poly1305).

```
/ratchet status          # sessions, départages, réserve de clés
/ratchet forget <pair>   # efface de quoi déchiffrer ce correspondant
```

| Propriété | Avant | Après |
|---|---|---|
| Confidentialité du contenu | assurée | assurée |
| Confidentialité persistante | **absente** | assurée |
| Rétablissement après compromission | **absent** | après un aller-retour complet |

Le test décisif capture le trafic réel entre deux nœuds, obtient ensuite la clé
privée du destinataire, et vérifie qu'aucun message ne s'en trouve déchiffré.

**Ce qui manque encore** : l'expéditeur et le destinataire voyagent en clair dans
l'enveloppe — un observateur d'une liaison directe voit qui parle à qui. Signal y
répond par l'expéditeur scellé ; c'est le prochain travail. Et aucun audit externe
n'a eu lieu : tant qu'il n'a pas eu lieu, NKUL ne doit pas être présenté comme
supérieur à Signal en matière de sécurité.

---

## Notifications

Sur poste verrouillé, l'écran de déverrouillage affiche lui-même le nombre de
messages et d'appels en attente — sans nommer les expéditeurs ni montrer le
contenu. Savoir *qui* écrit est déjà une information, souvent la plus sensible ;
et ce compteur ne dépend d'aucune notification système, qui peut être désactivée
ou n'apparaître qu'un instant.


Le nœud continue de recevoir fenêtre fermée, grâce à l'icône de zone de
notification. Aucune alerte pour la conversation que vous regardez ; contenu
masqué sur poste verrouillé, avec un relevé au déverrouillage — dans les deux
interfaces :

```
nkul>   nœud déverrouillé
  3 message(s) pendant le verrouillage — bob (2), carol
  /unread pour la liste, /history <pair> pour lire.
```

---

## Appel audio et vidéo

```
/call bob            # ou le bouton « Appeler » dans la conversation
/call bob --video
/calls               # palier, débit, gigue, perte, aller-retour
/hangup
```

### Le flux voyage en direct, et c'est une contrainte

| Chemin | Amplification | Latence ajoutée |
|---|---|---|
| Liaison directe UDP | ×1 | négligeable |
| Acheminement indirect, 3 relais | **×102** | 660 ms de brassage |
| Réseau Tor | — | 300 à 2000 ms |

Une trame de voix pèse 80 octets ; sur l'acheminement indirect elle occuperait
une cellule de 8 192. Un appel à 32 kbit/s consommerait 10 Mbit/s, et la
conversation cesse d'être naturelle au-delà de 400 ms de latence.

**Conséquence : un appel révèle votre adresse réseau à votre correspondant**,
même si vos messages écrits passent par Tor. L'interface le dit avant chaque
appel, et l'appel est refusé vers un correspondant non authentifié.

### Ce qui tient la qualité

Le **tampon de gigue** vise le 95ᵉ centile de la gigue observée, monte
immédiatement et redescend lentement. Mesuré : de 40 à 106 ms quand la gigue
passe de 2 à 45 ms, sans franchir le seuil de conversation.

La **régulation de débit** croise deux signaux. La dérive du délai
d'inter-arrivée annonce la congestion **avant la première perte** ; la perte
confirme, tardivement. Baisse d'un quart, remontée de 5 % — une congestion mal
traitée s'aggrave d'elle-même.

La **dégradation est ordonnée** : 720p, 480p, 240p, vidéo réduite, audio seul,
audio réduit. La voix est sacrifiée en dernier — un appel sans image reste
utile, l'inverse jamais.

### Ce qui est éprouvé, et ce qui ne l'est pas

Éprouvé : format et chiffrement des paquets, tampon de gigue sous gigue et sous
perte, régulation, dégradation, signalisation, appel complet entre deux nœuds.

**Non éprouvé** : capture microphone, restitution, encodage Opus, vidéo — la
machine de développement n'a ni micro, ni haut-parleur, ni caméra. Ces fonctions
se déclarent indisponibles plutôt que d'échouer en cours d'appel :

```bash
pip install sounddevice opuslib av    # capture, compression, vidéo
```

---

## Vérifier à qui l'on parle

C'est le seul point que la cryptographie ne règle pas seule. L'authentification
mutuelle prouve qu'un correspondant détient la clé privée annoncée ; elle ne
prouve pas que cette clé lui appartient. Si quelqu'un s'est interposé au premier
contact, tout fonctionne parfaitement — avec l'intercepteur.

### La carte d'identité : commode, mais ce n'est pas une preuve

![Carte d'identité](docs/captures/13-exemple-carte.png)

`/card export ma-carte.png` produit cette image, à envoyer par courriel ou
messagerie. Le correspondant la charge — `/card import`, ou le bouton **Carte** —
et le système en extrait identifiant, adresse et signature. Plus de saisie de
soixante-quatre caractères hexadécimaux.

**Il faut être clair sur ce que cela vaut.** La carte est signée : elle n'a pas
été altérée en route, et elle a bien été fabriquée par le détenteur de la clé
qu'elle annonce. Un attaquant passif ne peut pas en forger une.

Mais **si l'attaquant contrôle le canal** — votre boîte de courriel, votre
messagerie — il remplace la carte par la sienne, parfaitement signée par *sa*
clé. Le système n'y verra rien, car il ignore quelle clé vous attendiez. Un QR
envoyé par WhatsApp ne vaut pas plus que du texte envoyé par WhatsApp.

La carte est un accélérateur de saisie. Pas une preuve.

### Le code court : ce qui protège réellement

![Vérification par code court](docs/captures/11-code-court.png)

Le code court est dérivé du **secret partagé entre vos deux clés**. Un
intercepteur Ève négocie un secret avec vous et un autre avec votre
correspondant : les deux codes diffèrent nécessairement, et il ne peut pas vous
en faire afficher un identique.

```
/sas bob                          # affiche votre code
/sas bob fusain ceinture epave avalanche   # confirme celui qu'il annonce
```

Quatre mots français prononçables, 32 bits — une chance sur quatre milliards de
concorder par hasard. Lisez-les à voix haute, par un canal où **la voix est
reconnaissable** : un appel, une rencontre. Pas par écrit sur le canal suspect.

C'est le procédé de ZRTP et de Signal, et c'est la seule mesure qui résiste à
une interception du premier contact.

---

## Accès au poste

La phrase secrète protégeait l'ouverture du nœud, mais l'application restait
ensuite ouverte : quiconque s'asseyait devant la machine lisait les
conversations.

```
/lock                        # verrouille — le réseau continue, l'écran se tait
/unlock                      # phrase secrète, et code TOTP si activé
/access autolock 300         # verrouillage après 5 min d'inactivité
/access totp on              # second facteur, compatible toute application
/access wipe 10              # effacement de sécurité après 10 échecs (désactivé par défaut)
```

Verrouillé, le nœud continue de recevoir et de persister les messages, mais
l'interface n'affiche plus rien et toutes les commandes sont refusées sauf
`/unlock`. La temporisation entre tentatives croît exponentiellement : trois
secondes après le troisième échec, puis six, douze — une recherche exhaustive
devient impraticable sans gêner qui se trompe une fois.

Seul un vérificateur dérivé par Argon2id est écrit sur le disque ; la phrase
elle-même ne l'est jamais.

**Ce que ce verrou protège :** un accès physique à une machine déverrouillée.
**Ce qu'il ne protège pas :** un adversaire disposant de droits privilégiés. Les
clés de session sont en mémoire, le verrou est une décision applicative, et
Python n'offre aucune garantie d'effacement mémoire. Pour cette menace, la
réponse est le chiffrement du disque.

---

## Fichiers et médias

Le transfert ne dépend plus d'IPFS. Le fichier est découpé en fragments de
64 Kio chiffrés séparément, qui empruntent le protocole ordinaire — chiffrement
de bout en bout et routage en oignon compris.

![Transferts](docs/captures/10-transferts.png)

### Une offre avant l'envoi

Un manifeste part d'abord : nom, taille, type, condensat SHA-256 et, pour une
image, une vignette. Le destinataire voit ce qu'on lui propose **avant**
d'accepter des mégaoctets, et peut refuser un exécutable avant qu'il n'atteigne
son disque.

L'acceptation est automatique pour un fichier de moins de 4 Mio venu d'un
correspondant dont l'empreinte a été vérifiée. Tout le reste — pair non approuvé,
fichier volumineux, contenu exécutable — exige une décision explicite.

```
/file bob ./photo.jpg     # propose un fichier
/transfers                # avancement, avec barre de progression
/accept 3f2a8b1c          # accepte une offre
/reject 3f2a8b1c
```

Dans l'interface graphique : bouton **Joindre**, ou glisser-déposer sur la
fenêtre. Les images reçues s'affichent en aperçu dans le fil.

### Le type est déduit du contenu, pas de l'extension

Une extension est déclarative, donc falsifiable. Un exécutable renommé en `.jpg`
est identifié comme tel par ses octets de tête, et signalé en rouge.

### Points de sûreté

| | |
|---|---|
| Nom de fichier | neutralisé à l'entrée — `../../etc/passwd` devient `passwd` |
| Écrasement | jamais : un fichier existant fait basculer sur `note (1).txt` |
| Intégrité | SHA-256 vérifié ; un fichier reconstitué invalide est supprimé |
| Fragments | nonce dérivé de l'indice — un fragment ne peut être déplacé |
| Reprise | l'état est persisté : un transfert interrompu reprend |
| Clés | conservées en base chiffrée, plus seulement en mémoire |

---

## Routage en oignon interne

### Ce que cela apporte, et ce que cela n'apporte pas

Il faut le dire avant tout le reste : **ce qui rend Tor anonyme n'est pas son
chiffrement en couches, c'est la taille de son réseau.** Deux millions
d'utilisateurs, sept mille relais. L'anonymat est une propriété statistique — se
cacher dans une foule. Un réseau NKUL de trente personnes offre un ensemble
d'anonymat de trente, quel que soit le raffinement du routage.

Reproduire la mécanique de Tor sans sa population produit quelque chose qui
*ressemble* à Tor et protège beaucoup moins. Cette couche est donc un
**complément** de Tor, jamais un substitut. Pour un besoin d'anonymat réel,
le service caché Tor reste la réponse.

Cela posé, les gains sont concrets et vérifiés par les tests :

- aucun relais ne connaît simultanément l'origine et la destination ;
- le destinataire n'apprend plus votre adresse réseau, seulement votre identité ;
- toutes les cellules font exactement 8 192 octets, quels que soient le message
  et la position dans le chemin ;
- un observateur d'un seul lien ne voit qu'un saut.

### Usage

```
/anon on                  # active le routage par 3 relais
/anon hops 3              # 1 à 5 sauts
/anon relay contacts      # off | contacts | open — pour qui vous relayez
/anon cover on            # trafic de couverture permanent
/anon status              # compteurs et diagnostic
```

Les relais sont choisis parmi vos pairs **authentifiés et joignables**, en
privilégiant des canaux de découverte distincts : trois relais trouvés par le
même canal ont plus de chances d'appartenir au même opérateur, ce qui annulerait
la protection. Faute de relais suffisants, l'envoi retombe en direct et vous en
êtes informé — jamais de faux sentiment de sécurité.

### Les trois mécanismes

**Chiffrement en couches.** Le message, déjà chiffré de bout en bout, est
enveloppé dans une couche par relais. Chacun n'ouvre que la sienne et n'y trouve
que l'identité du saut suivant.

**Cellules de taille fixe.** La taille d'un message trahit son contenu : un
« oui » et un « rendez-vous annulé, ne viens pas » se distinguent au premier coup
d'œil. Toute unité transmise fait 8 192 octets, et chaque relais re-remplit la
cellule avant de la transmettre — sans quoi la décroissance des tailles le long
du chemin révélerait la position de chaque relais.

**Brassage et couverture.** Le chiffrement cache le contenu et le chemin, pas le
*moment*. Un adversaire qui voit un paquet entrer chez un relais et un autre en
sortir une milliseconde plus tard corrèle les deux sans rien déchiffrer. Le
brassage introduit un délai aléatoire et mélange l'ordre des lots ; le trafic de
couverture émet des cellules factices en permanence, de sorte qu'un nœud
silencieux et un nœud bavard produisent le même profil.

Contre un adversaire observant la totalité du réseau, ces mesures retardent la
corrélation sans l'empêcher. Elles visent l'observateur local ou partiel, qui
est le cas réaliste.

### Le coût

| | |
|---|---|
| Bande passante | un message de 30 octets occupe 8 192 octets par saut |
| Latence | délai de brassage de 40 à 400 ms par saut |
| Disponibilité | il faut au moins autant de relais authentifiés que de sauts |
| Charge utile | 7 548 octets au maximum sur 3 sauts |

---

## Confidentialité des métadonnées

Le chiffrement protège le contenu. Il ne protège pas le fait que vous
communiquiez, ni avec qui. Cinq fuites ont été identifiées après la première
version du noyau et corrigées depuis.

### Les annonces locales sont signées

La découverte sur le réseau local diffusait un JSON en clair et non signé.
N'importe quel nœud du segment pouvait annoncer une adresse au nom d'un tiers et
détourner le trafic qui lui était destiné. Les annonces portent désormais une
signature Ed25519, un horodatage vérifié, et un contrôle de séquence qui écarte
les rejeux.

### La visibilité locale se règle

```
/visibility announce   # annoncer et écouter — tout le segment vous voit
/visibility listen     # écouter sans se signaler
/visibility off        # aucune découverte locale
```

Sur un réseau de confiance, `announce` est le mode voulu. Sur un Wi-Fi partagé,
il vous rend visible de tous les autres utilisateurs. Le réglage s'applique
immédiatement, sans redémarrage.

### Les rendez-vous IPFS sont propres à chaque paire

Le nœud publiait son identifiant et son adresse sur un sujet unique et connu de
tous. S'y abonner suffisait à constituer un annuaire de l'ensemble des
utilisateurs — et comme l'abonnement n'avait jamais été implémenté, cette
annonce ne rapportait rien en retour.

Le sujet est maintenant dérivé du secret partagé X25519 entre deux
correspondants. Seuls eux peuvent le calculer, donc s'y abonner. L'abonnement
manquant a été implémenté.

### Les boîtes hors-ligne ne sont plus sondables

La file de messages différés était indexée dans le DHT par `inbox:<identifiant>`.
L'identifiant étant public, il suffisait d'interroger cette clé pour savoir si
telle personne avait du courrier en attente, et combien. La clé est désormais
dérivée du même secret partagé.

Contrepartie assumée : le destinataire doit dériver une clé par correspondant
connu et les interroger séparément. Un inconnu absolu ne peut donc plus laisser
de message différé — c'est l'effet recherché.

### L'identité peut tourner

L'identifiant est un pseudonyme permanent : une seule corrélation réussie vous
suivait indéfiniment. `/keygen --confirm` génère une identité neuve, archive
l'ancienne, et rebranche à chaud tous les composants. L'historique survit,
puisqu'il dépend de la phrase secrète et non de l'identité.

### Ce qui reste exposé

| | |
|---|---|
| Réseau local en mode `announce` | tous les nœuds du segment vous voient |
| DHT | clé et valeur opaques : un nœud qui les stocke n'apprend ni votre identifiant ni votre adresse |
| Groupes | tous les membres se voient mutuellement |
| Fournisseur d'accès | voit le graphe et les horaires, jamais le contenu |

Le seul remède complet reste le service caché Tor : votre adresse réelle n'est
jamais publiée.

---

## Ce que ce projet ne garantit pas

Cette section est aussi importante que les précédentes.

- **Aucun audit externe.** Les primitives employées sont éprouvées (libsodium),
  mais leur assemblage n'a pas été revu par un tiers indépendant. N'engagez pas
  votre sécurité physique sur ce logiciel.
- **Les métadonnées circulent, sauf sous Tor.** Les corrections ci-dessus
  ferment les fuites d'annuaire, pas l'observation du réseau lui-même. Un
  fournisseur d'accès voit toujours qui communique avec qui, et quand. Le
  contenu reste chiffré, le graphe social ne l'est pas.
- **Python n'efface pas la mémoire.** Les clés de session remplacées restent
  potentiellement récupérables dans un vidage mémoire. C'est une limite
  structurelle du langage, pas un défaut corrigible.
- **L'empreinte doit être vérifiée à la main.** L'authentification mutuelle
  prouve la possession d'une clé, pas l'identité de la personne qui la détient.
  Sans comparaison d'empreinte hors bande, une interception au premier contact
  reste possible.
- **Un poste compromis compromet tout.** Si un adversaire exécute du code sur
  votre machine, aucune protection applicative ne subsiste.

---

## Documentation

Le dossier de conception complet — analyse des besoins, 29 diagrammes UML,
spécification du protocole, modèle de menace STRIDE et plan de validation — est
fourni séparément.

## Licence

MIT.
