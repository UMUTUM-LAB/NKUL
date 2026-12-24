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
| `sounddevice`, `av`, `numpy` | Appels sans voix (ou voix non compressée), image en JPEG |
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
pip install PyQt5 qasync pypdfium2 pyspellchecker
python gui.py --data ./mon-noeud
```

Options principales : `--config`, `--data`, `--port`, `--transport-port`,
`--bootstrap HÔTE:PORT`, `--tor`, `--no-dht`, `--no-ipfs`, `--pow N`,
`--passphrase-env VARIABLE` (pour les usages scriptés).

---

## Interface graphique

(Captures de la nouvelle interface : voir « Nouvelle interface (17.16) ».)

L'interface est bâtie sur le même noyau que la console : elle n'en réimplémente
aucune logique, et l'onglet **Console** y expose les mêmes commandes (93 en 17.7), et un catalogue les rend toutes consultables. Les deux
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
| **réseau** | `/connect` `/disconnect` `/peers` `/discover` `/ping` `/bootstrap` `/nat` `/dht` `/onion` `/relais` `/bluetooth` `/lora` `/wifi` |
| **contacts** | `/contacts` `/add` `/del` `/trust` `/untrust` `/block` `/unblock` `/reputation` |
| **messagerie** | `/msg` `/open` `/close` `/reply` `/history` `/unread` `/file` `/transfers` `/accept` `/reject` `/get` `/queue` |
| **groupes** | `/group` `/gmsg` `/ghistory` |
| **sécurité** | `/security` `/audit` `/pow` `/ratelimit` `/verify` `/panic` `/anon` `/lock` `/unlock` `/access` |
| **tor** | `/tor status\|start\|stop\|mode\|newid\|check` |
| **stockage** | `/db` `/ipfs` |
| **diagnostic** | `/log` `/debug` `/trace` |

---

## Partage par lien

Un fichier peut être partagé par un **lien** : quiconque le possède le
télécharge, depuis toutes les sources disponibles à la fois — son auteur, et
chaque nœud qui l'a déjà reçu et a **choisi** d'en rester source.

```
/partage creer ~/Vidéos/concert.mp4     # produit le lien
/partage ouvrir <lien> [--source]       # télécharge ; --source pour servir ensuite
/partage liste                          # avancement
/partage arreter <empreinte>            # cesse de servir ou de télécharger
```

Dans la fenêtre : *Fichier › Partager un fichier par lien…*, et un bouton
« Télécharger » apparaît sous tout message qui contient un lien.

- **Qui a le lien peut lire ; qui n'a que l'empreinte ne voit que du chiffré.**
  Nom, taille et empreintes des fragments sont eux-mêmes chiffrés.
- **Chaque fragment est vérifié à l'arrivée**, quelle que soit sa source ; une
  source qui en envoie de faux est écartée, et le fichier entier est contrôlé.
- **Les sources se trouvent** par les pistes du lien, par l'annuaire (annonces
  chiffrées et signées) et par échange entre sources.
- Devenir source signale au réseau que l'on détient ce fichier (sans en révéler
  le contenu) : ce n'est jamais automatique, sauf pour l'auteur du partage.

## Vos données : suppression, corbeille, sauvegardes (17.4)

**Supprimer un correspondant** (clic droit › Supprimer…, ou `/del`) propose trois
issues, avec le compte de ce qui est concerné (messages, fichiers reçus, appels) :

| | Ce qui se passe | Retour possible |
|---|---|---|
| **Corbeille** (défaut) | masqué, réduit au silence, tout conservé | oui, pendant 5 jours (réglable), puis effacement définitif |
| **Archive** | masqué, tout conservé | oui ; il revient de lui-même s'il écrit |
| **Effacement définitif** | messages, fichiers reçus, appels, clés, file d'attente, journal | non |

**Un effacement qu'on ne peut pas défaire.** Supprimer une ligne ou un fichier
laisse d'ordinaire ses octets sur le disque. NKUL procède en trois couches :

1. *Effacement cryptographique* — depuis la 17.4, chaque correspondant a sa propre
   clé de contenu ; elle est détruite en premier. Toute copie résiduelle (secteur
   d'un SSD, image disque, ancienne sauvegarde du disque) n'est plus que du bruit.
2. *Réécriture* — lignes recouvertes de zéros (`secure_delete`), journal vidé et
   tronqué, base réécrite (`VACUUM`) ; fichiers reçus recouverts d'aléa, renommés,
   supprimés. Vérifié : le chiffré d'un message effacé ne figure plus dans aucun
   fichier de la base.
3. *Empreinte d'effacement* — restaurer une sauvegarde plus ancienne ne fait pas
   revenir un correspondant effacé (attaque P-05 du test d'intrusion).

Les fichiers que vous avez *envoyés* sont vos originaux : ils ne sont jamais touchés.
Les messages d'un correspondant dans un groupe restent dans l'historique du groupe.

**Nettoyage des orphelins** — messages, fichiers et appels dont le correspondant
n'existe plus (l'ancien « Retirer de la liste » conservait l'historique) : effacés
toutes les six heures, ou à la demande (Outils › Nettoyer, `/nettoyer --simulation`).

**Sauvegarde et restauration** — Fichier › Sauvegarder… (`/sauvegarde`) : identité,
correspondants, messages, réglages et, au choix, fichiers reçus, dans un seul
fichier `.nkulsave` chiffré de bout en bout (Argon2id, XChaCha20-Poly1305 en flux ;
une sauvegarde altérée ou tronquée est refusée, jamais restaurée à moitié).
Restaurer (Fichier › Restaurer…, `/restaurer`) met l'état actuel de côté, jamais
ne l'écrase. Sauvegarde automatique réglable (Réglages › Données), chiffrée par
votre phrase secrète, les trois dernières gardées — sur une clé USB de préférence.

**Historique des appels** — chaque appel est inscrit (sens, vidéo, durée, issue :
terminé, manqué, refusé, sans réponse).

## Messages et appels enrichis (17.5)

**Messages éphémères** — bouton ⏳ de l'en-tête de conversation, ou
`/ephemere bob 1h` (5 min, 1 h, 1 jour, 1 semaine ; `off` pour revenir au
permanent). Le réglage est partagé : il s'applique aux messages des deux
correspondants, et chacun voit une mention « messages éphémères : 1 heure » dans
le fil. Un message éphémère porte ⏳ ; à échéance il est effacé des deux côtés
(vérifié toutes les 15 s, même effacement sûr qu'une suppression). Un
correspondant resté sur une version antérieure ne sait pas effacer : NKUL le dit
et envoie alors un message ordinaire, plutôt qu'une promesse non tenue.
Rappel honnête : un message éphémère n'empêche pas une capture d'écran.

**Accusés de lecture** — ✓ remis, ✓✓ lu. Désactivables (Réglages ›
Notifications) ; désactivés, vous ne les envoyez plus.

**Messages vocaux et vidéo** — boutons 🎤 et 🎥 à côté du champ de saisie, ou
`/vocal bob 15` en console. Vocal : Ogg/Opus, quelques Ko par seconde, 3 min au
plus, voix débruitée comme en appel. Vidéo : WebM VP9 + Opus, 640×360, 1 min au
plus. Ils voyagent chiffrés comme des fichiers, mais se lisent sur place (▶ dans
la bulle ; « ▶ Regarder » pour la vidéo). D'un correspondant connu et
authentifié, un message de moins de 25 Mo est accepté d'office.

**Répondeur** — un appel sans réponse vous propose de laisser un message vocal.

**Sonnerie limitée** — un appel sans réponse cesse de sonner (45 s par défaut,
réglable) des deux côtés ; il devient « manqué » chez l'appelé, avec un son et
une notification.

**Historique des appels** — menu Historique des appels, ou `/appels [pair]` :
sens, audio ou vidéo, durée, issue ; « Rappeler » d'un double-clic. Les appels
s'insèrent aussi dans le fil de la conversation, à leur place.

**Recherche** — Ctrl+F dans une conversation, Ctrl+Shift+F partout, ou
`/chercher réunion --avec bob`. Sans tenir compte des majuscules ni des accents
(« eleve » trouve « ÉLÈVE »).

**Catégories** — clic droit › Ranger dans… (Famille, Travail, ou une catégorie à
vous), ou `/categorie bob Famille`. Une liste au-dessus des correspondants filtre
par catégorie dès qu'il en existe une.

**Synchronisation** — au retour d'un correspondant, les messages en attente
partent et les fichiers interrompus reprennent là où ils s'étaient arrêtés.
`/sync bob` le fait à la demande et dit ce qui a été renvoyé.

**Sons et Ne pas déranger** — sonneries synthétisées sur un timbre de balafon :
un motif pour l'appel audio, un plus aigu pour l'appel vidéo, deux notes pour un
message, trois descendantes pour un appel manqué. Chacune peut être remplacée par
un fichier à vous (wav, mp3, ogg…) ou coupée ; volume réglable (Réglages ›
Notifications). « Ne pas déranger » (Outils, icône de la barre des tâches, ou
`/silence on`) coupe sons et fenêtres surgissantes ; les alertes de sécurité
passent toujours.

**Absence** — au démarrage, un relevé dit ce qui est arrivé pendant que NKUL
était fermé : messages reçus, appels manqués.

## Correctif 17.18.1 — l'exécutable Windows ne s'ouvrait plus (24/12)

La 17.18.0 publiée se fermait aussitôt lancée, sans rien afficher. Deux causes,
relevées dans `nkul-plantages.log` et par un essai de démarrage réel sur
GitHub (`.github/workflows/essai-exe-windows.yml`) :

* **PyQt5 5.15.12** et ses binaires Qt récents : violation d'accès dès la
  création de `QApplication` sur Windows 11 ;
* **qasync 0.29** ne définit plus `QSelectorEventLoop` sous Windows.

L'exécutable est de nouveau construit avec l'ensemble qui fonctionnait en
17.17.3 (`empaquetage/contraintes-windows.txt` : PyQt5 5.15.11, Qt 5.15.2,
qasync 0.28.0, av 19.0.2), et l'interface recompose la boucle par sélecteur si
qasync ne la fournit pas (`_boucle_selecteur`). Test :
`test_boucle_par_selecteur_sans_qasync_ancien`.

## Relais de la maison 17.18 — se joindre par Internet sans serveur loué (24/12)

**Le constat.** Deux nœuds se parlent sur le même Wi-Fi, plus du tout dès que
l'un passe en données mobiles. La taille du réseau n'y est pour rien : chaque
appareil est derrière une traduction d'adresses (la box, ou l'opérateur
mobile — *CGNAT*) qui laisse **sortir** les connexions et refuse celles qui
**entrent**. Deux nœuds dans ce cas ne peuvent pas s'appeler l'un l'autre. Il
faut un nœud joignable depuis Internet, par lequel chacun passe *en sortie* :
un relais. Et le téléphone ne connaissait le PC que par son adresse locale
(192.168…), qui ne mène nulle part hors de la maison.

**Ce PC sert de relais Internet** (Réglages › Réseau › Relais de la maison,
`kernel.relais_maison()`). Une case et un bouton « Vérifier » :

* ouvre le port de la box (TCP pour les messages, UDP pour l'annuaire et, sur
  un port fixe, pour le passage des appels) ; le PC cesse de se cacher derrière
  un autre relais — un relais se joint en direct ; il sert ses contacts ;
* donne le **verdict** : *prêt* ; *CGNAT* (la box n'a pas de vraie adresse
  publique — demander une IP publique au fournisseur, ou mettre le relais chez
  un proche) ; *double NAT* ; *port fermé* (UPnP absent : redirection à la main
  et adresse ou nom fixe à indiquer) ;
* affiche la **carte relais** — `nkul-relais:<identifiant>@<adresse>:<port>`,
  en code QR et en texte.

**Nom fixe (facultatif).** Un nom DynDNS gratuit (`maison.duckdns.org`) suit
l'adresse de la box quand elle change (coupure de courant, redémarrage).

**L'adresse Internet circule toute seule.** Un nœud joignable joint son
adresse Internet à ses sondes de présence signées (PING/PONG, clé `ai`, avec
`aid` pour qu'un nœud plus ancien qui renvoie la sonde telle quelle ne fasse
pas prendre notre adresse pour la sienne) ; ses correspondants la gardent en
base (`peers.adresse_internet`). Elle sert :

* de **repli** : un envoi vers l'adresse locale qui échoue est retenté vers
  l'adresse Internet ;
* au **choix du relais** : un proche qui a une adresse Internet passe devant
  les autres ; l'adresse locale d'abord si l'on est sur son réseau, l'Internet
  sinon ; un relais qui a changé d'adresse est retrouvé sans retoucher les
  réglages ;
* à l'**adresse cachée** : le relais renvoie son adresse Internet à
  l'inscription (`pub`). L'adresse cachée d'un téléphone inscrit depuis le Wi-Fi
  désigne donc le relais par son adresse Internet, et reste valable dehors.

**Android.** Réglages › Relais Internet : état clair (« ✓ Joignable par
Internet, via… », « ◐ seulement sur ce réseau local », « ✗ aucun relais
joint »), **Ajouter mon relais** (scanner la carte du PC), et **Tester depuis
ce réseau** — à faire en données mobiles : connexion au relais, puis
inscription, avec la raison précise en cas d'échec (port fermé ou CGNAT ;
téléphone pas encore contact authentifié du PC).

**Limites.** Le PC doit rester allumé (un vieux portable branché fait un bon
relais : sa batterie tient pendant les coupures ; un Raspberry Pi avec
`python relais.py` aussi). Plusieurs relais se secourent : chaque proche
joignable en est un. Sous CGNAT, aucun relais n'est possible à la maison.
Détails : [docs/relais-maison.md](docs/relais-maison.md).

Tests : `tests/integration/test_relais_maison.py` (adresse apprise et gardée,
téléphone hors de la maison inscrit par l'adresse Internet et joint par le
relais, repli d'un envoi direct, carte et test du relais, inconnu refusé,
verdicts CGNAT et port fermé).

## Correctif 17.17.3 — « on dirait un robot » : la voix seulement amplifiée (28/11)

« Pourquoi tu modifies le son au lieu de simplement l'amplifier ? » La
question était juste. Mesuré sur une voix PROPRE, sans aucun bruit autour :
après traitement, la fidélité à la voix d'origine n'était que de 12 dB — une
déformation nettement audible. Deux causes :

* **la réduction de bruit** découpe le son en bandes et en atténue certaines ;
  même sans bruit, elle retouche le timbre — d'où l'effet « robot » ;
* **le gain suivait chaque syllabe** : il baissait sur les fortes, montait sur
  les faibles, aplatissant la voix.

Désormais :

* **la voix est seulement amplifiée** : le gain se règle sur le niveau moyen de
  la parole, mesuré sur plusieurs secondes, et reste stable à l'échelle d'une
  phrase (moins de 3 dB de variation). Fidélité mesurée : ≈ 30 dB. Il glisse en
  douceur d'un instant à l'autre, et un limiteur ne joue que sur les éclats ;
* **la réduction de bruit devient facultative, désactivée par défaut** — en
  appel (Réglages › Appels) comme pour les messages, où la fenêtre propose :
  *Voix — naturelle, seulement amplifiée* · *Voix dans un lieu bruyant* ·
  *Musique ou ambiance*. Elle continue de servir, sans retoucher le son, à
  reconnaître la parole : un souffle seul ne fait jamais monter le volume.

Suivant le document technique joint par l'auteur (« moins c'est mieux », coupe-bas
en tête, réduction modérée, limiteur en dernier) :

* **coupe-bas à 80 Hz** en tête de chaîne : vent, manipulation du portable,
  ronflement du secteur (50 Hz : −9 dB, 30 Hz : −17 dB) ; la voix est intacte
  (0 dB dès 200 Hz) ;
* **réduction de bruit modérée** quand on la choisit : plancher à −10 dB au lieu
  de −20 — moins de « bruit musical » (fidélité 20 dB au lieu de 12) ;
* **l'écho résiduel reste retiré** même sans réduction de bruit (≈ 20 dB
  d'écho en moins) : le filtre ne touche alors qu'aux bandes où l'écho domine,
  la voix et le fond passent tels quels. Sans casque, votre correspondant ne
  s'entend donc toujours pas dans votre haut-parleur.

Les autres pistes du document ont été examinées : RNNoise (réduction de bruit
par réseau de neurones) serait un meilleur choix que la réduction actuelle
pour les lieux bruyants, mais exige une bibliothèque compilée pour Windows ;
elle pourra remplacer l'option « lieu bruyant » dans un lot dédié. aiortc
(WebRTC) remplacerait le transport chiffré de NKUL et ses garanties (oignon,
maillage, expéditeur scellé) : écarté. Un égaliseur ou un compresseur
ajouteraient du traitement là où l'on cherche le naturel : écartés.

## Correctif 17.17.2 — qualité du son, colonne ajustable (28/11)

« J'ai enregistré une musique qui passe sur un autre appareil : le son est
vraiment mauvais ! » Trois défauts, mesurés puis corrigés :

* **Repliement des aigus (voix ET musique, messages ET appels).** Le micro capte
  à 48 kHz ; NKUL ramène le son à 16 kHz. Il le faisait sans filtrer d'abord ce
  qui dépasse 8 kHz : cymbales, aigus — et les « s », « ch » de la voix —
  revenaient en fausses notes dans la bande audible (un son de 10 kHz ressortait
  à 6 kHz, à −13,5 dB). D'où un son métallique, « sale ». Un filtre passe-bas
  (−80 dB hors bande, bande utile intacte jusqu'à 6 kHz) le précède désormais.
* **Clics sur un réseau de micros.** Le canal le plus fort était choisi à chaque
  paquet de 20 ms : passer d'un micro du portable à l'autre faisait un clic. On
  ne change plus de canal que si un autre est nettement plus fort (6 dB)
  pendant un quart de seconde.
* **La chaîne de la voix écrase la musique** (−20 dB sur un accord tenu : la
  réduction de bruit le prend pour du bruit). La fenêtre du message vocal
  propose maintenant **Son : Voix** (réduction de bruit, volume réglé, fichier
  léger) ou **Musique ou ambiance** (48 kHz, aucun traitement, Opus 96 kbit/s,
  aigus conservés). Le choix est retenu. Les messages se lisent à 48 kHz.

Les appels restent réglés pour la voix (le filtre anti-repliement en profite).

**Colonne des discussions ajustable** : tirez la séparation entre la liste et
la conversation (240 à 560 pixels) ; la largeur est retenue.

## Correctif 17.17.1 — « il faut parler fort, trop fort même » (28/11)

Le son passe, mais il fallait forcer la voix, dans les appels comme dans les
messages vocaux. Mesure : une voix normale arrivant faible du micro (−50 dBFS)
sortait à −45 dB la première seconde, −35 dB la deuxième, −27 dB la troisième.
Le gain automatique repartait de zéro à chaque appel et à chaque message, et ne
montait que de 12 dB par seconde de parole : un message vocal de quelques
secondes était presque entièrement trop bas.

* **Montée rapide** : loin du bon niveau, le gain monte jusqu'à 60 dB/s, puis
  s'affine. La même voix sort désormais vers −26 dB dès la première seconde,
  −22 dB ensuite.
* **Gain retenu** : chaque micro repart, à l'appel ou au message suivant, du
  réglage trouvé la fois précédente (un peu en retrait, pour ne jamais saturer).
* **Plus de réserve** : jusqu'à +36 dB (au lieu de +30) pour un micro de
  portable réglé très bas.
* Inchangé : le gain ne monte que pendant la parole ; un souffle seul ne fait
  jamais monter le volume, et une voix forte n'est ni saturée ni « pompée ».

## Réseau 17.17 — passerelle LoRa et Wi-Fi qui s'adapte à la carte (27/11)

**Une radio pour tout un réseau local.** Toute radio LoRa active fait de son
poste une *passerelle* : il l'annonce (annonce locale signée), et les postes du
même Wi-Fi ou du même câble qui n'ont pas de radio s'y inscrivent d'eux-mêmes.
Ils lui confient leurs messages quand le destinataire est hors d'atteinte ; la
radio les porte à la passerelle d'en face, qui les tend aux postes de son
réseau. Rien à régler (Réglages › Réseau › Radio LoRa › « Servir de passerelle »,
coché d'office).

La passerelle est aveugle. Les trames qui passent par elle — et toutes celles
qui passent par la radio — sont **scellées pour le destinataire** (boîte X25519,
« trame version 2 ») et ne portent plus son identifiant : ni les passerelles, ni
un relais, ni une oreille sur la radio ne savent qui écrit à qui. Chaque poste
essaie d'ouvrir la trame ; seul le destinataire y parvient. L'accusé « remis »
revient par le même chemin. Limites : textes courts (≈ 1 kbit/s), 64 postes par
passerelle, l'auteur doit avoir la carte du destinataire. Le *Guide des relais
LoRa solaires* (v1.2, partie 11) explique le montage et le fonctionnement.

**Wi-Fi sans routeur : trois méthodes sous Windows.** « Windows n'a pas pu
ouvrir le réseau Wi-Fi Direct », alors que le Wi-Fi était allumé : l'écoute des
connexions Wi-Fi Direct, posée avant l'ouverture, faisait tout échouer quand
PowerShell la refusait ; elle est désormais facultative. Et NKUL essaie
maintenant, dans l'ordre, Wi-Fi Direct, le Point d'accès mobile de Windows,
puis l'ancien réseau hébergé (si la carte le prend en charge), retient la
méthode qui marche sur ce poste, et refuse proprement si la radio est coupée ou
s'il n'y a pas de carte. Chaque essai — modèle de carte, pilote, réponse de
Windows — est consigné dans `nkul-wifi.log`. Si aucune méthode ne passe, le
message dit quoi faire : faire ouvrir le réseau par un autre poste (ou un
téléphone) et « Rejoindre » ici, ce que toutes les cartes savent faire.

## Nouvelle interface (17.16) — rapport du 27/11

![Conversation](docs/captures/01-conversation.png)

« Celui qui est là est trop plat ! » La fenêtre a été redessinée sans toucher
au code des couleurs de confiance (vert vérifié, ambre non vérifié, rouge
bloqué) ni aux sept thèmes, qui s'appliquent toujours à chaud.

* **Votre identité en tête de la colonne** : sceau, nom, empreinte abrégée
  (entière dans l'infobulle) et trois icônes — copier l'identifiant, *Ma carte*,
  verrouiller. Le titre *Discussions* porte les icônes *Chercher*, *Ajouter* et
  *Carte*. Chaque icône a son infobulle et un nom lu par les lecteurs d'écran.
* **Un seul bouton d'appel** (combiné) : il propose *Appel audio* ou *Appel
  vidéo*. Loupe, sablier (messages éphémères ; il se colore quand ils sont
  activés) et *Vérifier* complètent l'en-tête.
* **Bulles à la taille du message** : un « bonjour » occupe la place d'un
  bonjour ; un long texte s'étend jusqu'à 80 % du fil (l'ancienne largeur fixe),
  puis passe à la ligne. Coins arrondis sauf celui d'où part la bulle ; le filet
  de confiance reste à gauche des messages reçus. Les fichiers, images et
  messages vocaux ont un conteneur à leur taille. Le fond du fil porte un semis
  de losanges très pâles, rappel du sceau.
* **Saisie en pilule** : emoji, texte (qui grandit jusqu'à cinq lignes), micro,
  caméra, et le bouton rond d'envoi.
* **Joindre plusieurs fichiers d'un coup** : le trombone ouvre une petite
  fenêtre — *Document*, *Photos et vidéos*, *Audio*, *Autre fichier*, *Message
  vocal*, *Message vidéo*. Le sélecteur s'ouvre filtré sur le type ; Ctrl ou
  Maj + clic pour en prendre plusieurs. Un récapitulatif montre la liste et la
  taille totale ; on y retire un fichier pris par erreur ou on en ajoute. Le
  glisser-déposer passe par le même récapitulatif. Les fichiers sont proposés
  l'un après l'autre, dans l'ordre.

![Joindre](docs/captures/30-joindre.png)

* **Correcteur d'orthographe visible** : il existait (souligné rouge, clic
  droit), mais trop discret. Dès qu'un mot inconnu est achevé, une bande
  au-dessus du champ propose les corrections — un clic remplace le mot —, ainsi
  que *Ajouter au dictionnaire* et *Ignorer*. Le mot en cours de frappe n'est
  jamais signalé. Si le paquet `pyspellchecker` manque, la bande le dit au lieu
  de se taire. Hors ligne : rien de ce que vous tapez ne quitte la machine.
* **Lecteur vidéo réparé** : lecture, pause, reprise, et à la fin le bouton
  devient *Revoir* ; la barre de position permet de se déplacer ; Espace bascule
  lecture et pause. Avant, une fois la vidéo finie, plus rien ne répondait.

## Correctif 17.15.1 — « personne n'entend personne » (22/11)

Constat : en appel, la jauge du micro bouge, NKUL affiche « le micro ne capte
presque rien », et personne n'entend personne — alors qu'un autre logiciel,
sur le même ordinateur, entend très bien le même micro.

- **Le micro était ouvert en mono.** Un « réseau de microphones » de portable
  (deux à quatre micros) ne livrait alors que son premier canal, souvent vide.
  Il est ouvert désormais sur tous ses canaux, à sa fréquence propre, et NKUL
  garde le canal le plus fort.
- **Un micro muet est remplacé en plein appel.** Quand le micro ne capte rien
  pendant 3 s, NKUL écoute chaque micro du poste (toutes interfaces de
  Windows : MME, DirectSound, WASAPI), bascule sur celui qui capte, le dit, et
  le garde pour les appels suivants. Trois essais au plus par appel.
- **Les seuils de silence jetaient une voix faible.** Pour économiser le
  réseau, NKUL n'envoie pas les silences ; il prenait pour du silence une voix
  sous −43 dBFS (traitement désactivé) ou −55 dBFS (traitement actif). Seuils
  ramenés à −55 et −65 dBFS ; le gain automatique monte jusqu'à +30 dB.
- **Le début de chaque appel prenait le souffle pour de la parole** (1,7 s) :
  l'estimation du bruit partait de zéro. Corrigé ; le souffle n'est plus
  amplifié.
- **La jauge trompait** : elle montre le son APRÈS le gain automatique, qui
  amplifie aussi un micro presque muet. Le niveau brut reste celui qui compte.
- **nkul-appels.log dit où le son s'arrête** : à la fin de chaque appel, le
  micro utilisé (nom, interface, fréquence, canaux), son niveau brut, les
  trames captées, envoyées comme voix ou comme silence, reçues, jouées, et le
  haut-parleur.

## Sans réseau du tout : radio LoRa et Wi-Fi sans routeur (17.15)

Deux nouveaux chemins, quand il n'y a ni Internet, ni box, ni réseau mobile.

| Chemin | Ce qui passe | Portée | Matériel |
|---|---|---|---|
| **Wi-Fi sans routeur** | tout : messages, fichiers, appels | ≈ 100 m à découvert | la carte Wi-Fi de l'ordinateur |
| **Radio LoRa** (Meshtastic) | textes courts, accusés, authentification | plusieurs kilomètres | une radio Meshtastic branchée en USB |
| Bluetooth (17.7) | messages, petits fichiers | une dizaine de mètres | Bluetooth de l'ordinateur |

**Wi-Fi sans routeur** — *Réglages › Réseau › Wi-Fi sans routeur*, ou *Outils ›
Wi-Fi sans routeur…*, ou `/wifi creer`. Un poste ouvre un réseau « NKUL-XXXX »
protégé par une clé de douze caractères faciles à dicter ; les autres le
rejoignent (*Rechercher*, choisir, taper la clé — ou `/wifi rejoindre NKUL-XXXX
clé`, ou les réglages Wi-Fi du système, ou un téléphone). Sur ce réseau, NKUL se
comporte comme sur n'importe quel réseau local : les nœuds se trouvent seuls en
quelques secondes, et appels comme fichiers fonctionnent.

- Windows 10/11 : Wi-Fi Direct en mode point d'accès, piloté par un PowerShell
  caché. Contrairement au « Point d'accès mobile » des réglages, il ne réclame
  **aucune** connexion Internet à partager. Certaines cartes Wi-Fi ne savent pas
  le faire : NKUL le dit, et le point d'accès d'un téléphone (données mobiles
  coupées) fait alors exactement la même chose.
- Linux : NetworkManager (`nmcli`).
- Le réseau se ferme avec NKUL, ou par *Fermer le réseau* / `/wifi fermer`.

**Radio LoRa** — `pip install meshtastic` dans l'environnement de NKUL, radio
branchée en USB (pilote série CP210x ou CH9102 sous Windows), puis *Réglages ›
Réseau › Radio LoRa* ou `/lora oui`. Chaque NKUL diffuse son salut signé au
démarrage puis toutes les dix minutes ; ceux qui l'entendent répondent, et se
découvrent comme sur le réseau local. Les trames NKUL — chiffrées et signées de
bout en bout comme partout — sont découpées en paquets de 233 octets, émis un à
un toutes les 3 secondes environ (la radio transmet ≈ 1 kbit/s) : un texte part
en une dizaine de secondes, une authentification en une demi-minute. Le canal
Meshtastic et ses relais s'ajoutent, ils ne remplacent rien : ils ne voient que
des octets scellés. Le maillage de NKUL (17.7) fonctionne aussi par radio : un
nœud à portée fait suivre sans pouvoir lire.

Ce qui ne passe **pas** par la radio, délibérément : fichiers, images, appels
(refusés au-delà de 3 600 octets par trame), cellules d'oignon et trafic de
couverture. Un correspondant joignable par Bluetooth le reste par Bluetooth ;
la radio sert quand plus rien d'autre ne passe.

Garde-fous : 48 paquets au plus en attente d'émission ; réponse aux saluts une
fois par minute et par radio, six par minute en tout ; vingt inconnus au plus
découverts par heure par la radio, jamais sondés ; sondes de présence vers un
correspondant radio toutes les quinze minutes au plus. Le délai
d'authentification passe de 30 à 120 s, pour qu'une poignée de main tienne par
radio. Le journal `nkul-bluetooth.log` note aussi chaque trame radio.

Limites honnêtes : ni la radio ni le Wi-Fi Direct n'ont pu être essayés ici
avec du vrai matériel. La radio est éprouvée contre une radio simulée (mêmes
paquets, même portée) et contre une imitation de la bibliothèque Meshtastic ; le
Wi-Fi contre les sorties réelles de `netsh` et `nmcli`. Le premier essai sur le
terrain est le vôtre.

## Corrections 17.14 — exécutable, Bluetooth, fluidité (rapport du 13/11)

**L'exécutable Windows** — la commande d'une ligne de PyInstaller oubliait les
DLL des bibliothèques optionnelles (lecture des codes-barres, son, PDF, codecs) :
la carte d'identité ne se chargeait plus. `empaquetage/nkul.spec` les embarque
toutes ; `empaquetage\build_exe.bat` fabrique `dist\NKUL\NKUL.exe` et écrit
`dist\NKUL\composants.txt`, le bilan des fonctions disponibles. À tout moment :
`NKUL.exe --verifier-composants`. Au démarrage, une fonction indisponible est
signalée en clair (quelle fonction, quel composant) au lieu d'échouer en silence.

**« Aucun nœud sur le point d'accès d'un téléphone »** — sans lien avec la DLL.
Deux causes, toutes deux traitées :

* *Le pare-feu* : NKUL.exe est un nouveau programme pour Windows, qui ne
  l'autorise par défaut que sur les réseaux privés ; or le point d'accès d'un
  téléphone est classé « Public », et Windows y enregistre même une règle de
  blocage. NKUL le détecte au démarrage et propose « Autoriser NKUL » : une seule
  règle, tous réseaux, posée après accord de l'administrateur (la commande est
  montrée avant). Un chemin contenant `" % ^` est refusé (pentest V-03).
* *L'identité en double* : copier le dossier de NKUL sur un autre poste copiait
  `identity.key` — deux machines, une seule identité, qui s'ignoraient
  mutuellement. L'exécutable range désormais ses données dans
  `%LOCALAPPDATA%\NKUL` (sauf installation existante à côté du programme), et
  deux nœuds de même identité sur un réseau déclenchent une alerte.

**Bluetooth** — les liaisons RFCOMM passent par des fils dédiés au lieu de la
boucle asynchrone (que la pile Bluetooth de Windows ne supporte pas toujours).
Chaque étape — écoute, connexion, envoi, réception, erreur — est consignée dans
`nkul-bluetooth.log` (dossier des journaux d'erreurs) : joindre ce fichier à un
rapport permet de voir où l'échange s'arrête.

**Découverte plus rapide** — rafale d'annonces au démarrage (0, 2, 5, 10 s),
réponse directe à chaque nouveau venu (une par 20 s et par adresse au plus),
diffusion sur chaque réseau du poste (un PC branché à la fois en Wi-Fi et en
Ethernet n'annonçait que sur l'un). Les écarts entre postes tenaient surtout à
ces 30 s d'intervalle, au pare-feu, et à la charge du poste.

**Fluidité** — un accusé « remis / lu » met à jour la bulle sur place au lieu de
reconstruire la conversation ; les rafraîchissements rapprochés sont regroupés ;
la preuve de travail est 2× plus rapide et calculée hors du fil de l'interface ;
la vérification des composants aussi (2 s gagnées au démarrage).

**Bugs corrigés** (recherche du 13/11) : la relève des messages différés par
IPFS ne relevait rien (message jamais ouvert, et expiré au bout d'une heure pour
un dépôt de 7 jours) ; `/accept` et `/reject` plantaient sur une référence
inconnue ; une traduction anglaise en conflit.

## Maillage 17.13 — un message vers une autre maille

Question de l'auteur (06/11) : « un message envoyé par Bluetooth à un nœud
déconnecté pourra-t-il lui parvenir dans une autre maille ? » En vérifiant,
trois défauts sont apparus ; ils sont corrigés.

* **Trames portées en retard** : chaque nœud garde 30 min les trames en route
  pour les voisins qui arrivent, mais toute trame de plus de 5 minutes était
  rejetée à l'arrivée. Une trame remise par le maillage est désormais acceptée
  jusqu'à sa durée de vie (1 h) ; son identifiant est retenu dans la base pour
  qu'un rejeu — même après redémarrage — soit reconnu. Hors du maillage, la
  fraîcheur ordinaire (5 min) s'applique toujours.
* **« ✓ remis » seulement à l'accusé** : un message confié au maillage, ou
  simplement gardé faute de voisin, s'affichait remis et ne restait pas en file.
  Il reste maintenant dans la file d'attente (7 jours), repart par Internet ou
  par le maillage (au plus toutes les 10 min) et n'est « remis » qu'à l'accusé
  du destinataire, qui emprunte lui aussi le maillage si besoin. Un message
  réémis déjà reçu est ré-accusé, sans être affiché deux fois.
* **Ponts vers Internet** : un nœud qui reçoit par Bluetooth une trame pour un
  correspondant qu'il sait joindre par Internet la lui transmet directement,
  scellée (il ne peut pas la lire). Les réponses reviennent par le même pont.
  Réglage : `proximite.pont` (oui par défaut).
* Un voisin apparu avant de s'être présenté ne recevait jamais les trames
  gardées pour lui : il les reçoit dès qu'il est identifié.

## Correctif 17.12.1 — plantage pendant une collecte (06/11)

Journal de l'auteur : « Windows fatal exception 0xc000001d », dans un fil du
pilote audio, pendant que le ramasse-miettes travaillait. Chaque son de
notification (message reçu, sonnerie courte) était abandonné aussitôt lancé ;
seul un cycle le tenait (flux → rappel → lecture → flux), et le ramasse-miettes
le détruisait — fermant le flux PortAudio pendant que le pilote exécutait encore
son rappel. Les sons terminés sont désormais fermés explicitement depuis le fil
de l'interface, et tout flux audio ou caméra ouvert est retenu jusqu'à sa
fermeture explicite : la collecte ne peut plus en détruire aucun.

## Corrections 17.12 — observations de l'auteur du 06/11

* **Messages vocaux et vidéo dans un groupe** : ils étaient refusés (« Ouvrez
  d'abord la conversation du destinataire »). Ils partent maintenant à chaque
  membre, s'affichent dans le groupe comme des messages à écouter, et y restent
  après un redémarrage (les fichiers de groupe retombaient hors du groupe).
* **Date et heure** sous chaque message — texte, fichier, vocal, vidéo — et
  dans l'historique des appels : « 06/11/2026 14:05 ».
* **Messages éphémères : chacun décide pour SES messages.** Désactiver chez soi
  ne désactive plus chez l'autre ; ses messages à lui continuent de s'effacer
  des deux côtés, les vôtres restent.
* **Cadres vidéo noirs** : le grand cadre montre votre correspondant, le petit
  vous-même, des deux côtés. Les journaux montraient que la caméra de l'appelé
  n'envoyait aucune image : les deux NKUL tournaient sur le même ordinateur, et
  sous Windows une caméra ne sert qu'un programme à la fois. Le cadre le dit
  désormais au lieu de rester noir.
* **Plantage à la fermeture** (« access violation » après la fin de la
  session) : NKUL quitte sans laisser Python démolir les fenêtres Qt une à une
  pendant que les fils du son et de la caméra s'éteignent.

## Correctif 17.11.1 — appels sur un réseau local sans Internet

Journal d'appels de l'auteur (30/10) : « proposition d'appel reçue mais écartée :
Aucune adresse candidate ». Sur un réseau local SANS accès Internet, l'adresse
locale était cherchée par la route vers 8.8.8.8, qui n'existe pas : la
proposition partait sans aucune adresse, l'appelé l'écartait en silence, et
l'appelant concluait « injoignable ». Les deux postes étaient touchés.

* L'adresse locale est cherchée d'abord par la route vers le correspondant,
  puis vers Internet, puis parmi les adresses de la machine (même correctif pour
  l'annonce sur le réseau local).
* Un appelé qui reçoit une proposition sans adresse se rabat sur l'adresse d'où
  vient l'appelant — un poste 17.11 non mis à jour peut donc encore appeler.
* Une proposition illisible n'est plus écartée en silence : l'appelant reçoit un
  refus motivé, et personne n'est sanctionné.
* `nkul-appels.log` note les adresses annoncées et reçues.

## Corrections 17.11 — rapport de bugs 17.10 de l'auteur

**Les appels qui « ne passaient plus ».** Cause trouvée : après la suppression
puis le re-ajout d'un correspondant, ses messages arrivaient indéchiffrables
(cliquet désynchronisé) ; chacun coûtait 5 points de réputation — même là où le
code voulait « aucune sanction », un 0 étant lu comme « barème par défaut ».
Deux messages, et le correspondant était **banni** : toutes ses trames, appels
compris, écartées en silence jusqu'au redémarrage.

* Le cliquet se **resynchronise** de lui-même (`CLIQUET_RAZ`) et les messages
  illisibles sont réémis rechiffrés ; une désynchronisation ne coûte plus rien.
* Une mise à l'écart est désormais **annoncée** ; se reconnecter au
  correspondant la lève.
* **Accusé de sonnerie** : l'appelant voit « proposition remise », « ça sonne
  chez X », ou — sans réponse du poste en 12 s, après une relance —
  « injoignable », et X reçoit un message « J'ai essayé de vous joindre ».
* La signalisation d'appel essaie aussi Tor et le maillage, comme les messages.
* Chaque étape est écrite dans `nkul-appels.log`, **des deux côtés**.
* Deux postes dont les horloges diffèrent de plus de 30 s ne s'authentifiaient
  plus, de plus de 60 s ne s'appelaient plus : tolérés jusqu'à 5 min.
* Bandeau d'appel : **combiné rouge** pour raccrocher, bouton « Laisser un
  message » disponible dès la sonnerie ; sonnerie ramenée à 30 s.

**Plantages** (raccourcis, emojis, thème, barre d'état) : le ramasse-miettes de
Python détruisait des objets Qt depuis les fils audio et vidéo. Il ne tourne plus
que dans le fil de l'interface.

**Restauration de sauvegarde** et **« base de données bloquée »** : la
restauration est préparée et vérifiée, puis appliquée au redémarrage suivant,
avant l'ouverture de tout fichier (Windows refusait de renommer un dossier
ouvert, et la base restait fermée). Un échec ne touche plus à rien.

**Micro à −70 dB** : « Trouver le micro qui capte » écoute chaque entrée sur
chaque interface de Windows (MME, DirectSound, WASAPI) et retient celle qui
entend ; le canal le plus fort remplace la moyenne (un micro « stéréo » à canal
vide ou en opposition de phase s'annulait) ; en appel, un micro muet est signalé.

**Adresse visible / cachée instable** : un renouvellement sans réponse ne fait
plus basculer en « visible » — l'inscription chez le relais vaut 90 s, on
réessaie, et l'on change de relais sans passer par « visible ».

**Messages vocaux et vidéo** : heure, « ✓ remis », « ✓✓ écouté à 14:12 » ; leur
nature survit au redémarrage (ils redevenaient de simples fichiers).

**File hors ligne** : elle ne remettait rien (une enveloppe scellée relue n'a
pas de signature visible). Les messages sont désormais réémis sous une enveloppe
neuve. Les **invitations de groupe** à un invité hors ligne y attendent 7 jours.

**config.json modifié hors de NKUL** : une copie témoin, rangée dans la base
chiffrée (infalsifiable sans la phrase secrète), est comparée au fichier au
démarrage et toutes les 30 s. Les réglages sensibles modifiés (relais, amorçage,
STUN, Tor, sécurité) sont ignorés jusqu'à votre décision : « C'est moi » ou
« Tout remettre ».

**Messages** : tous (information, attention, alerte, erreur) sont consignés dans
`nkul-messages.log` et listés dans Outils › Messages récents ; les journaux
d'erreurs portent les informations système.

**Interface** : tableau de bord en cartes lisibles par un débutant (une question,
une réponse, quoi faire), détails techniques à un clic ; « Chercher » et
« Rejoindre » ne sont plus coupés ; l'enregistrement vocal n'a plus de voyant
clignotant et le spectre n'est plus recouvert.

## Découverte Bluetooth lisible, voix plus vite prioritaire (17.10)

* L'appareil découvert par Bluetooth s'affiche sous le nom que la personne
  s'est donné, transmis dans le salut signé et marqué « (annoncé) » : n'importe
  qui peut se dire « Mbarga », seule la vérification d'identité le prouve. Le
  nom que vous lui donnez prime ensuite.
* Quand la voix manque de processeur en appel vidéo, la résolution baisse
  désormais d'un cran sous la résolution RÉELLEMENT encodée, en deux secondes
  (la 17.9 partait du plafond des réglages et pouvait attendre plusieurs crans
  « à vide »).

## La voix d'abord, aussi en appel vidéo (17.9)

La vérification automatique de l'appel vidéo a révélé, sur une machine à deux
cœurs, un défaut présent depuis la 17.3 : quand le processeur est saturé,
l'encodage de l'image prenait le temps du micro. Le fil du micro passait alors
de 4 à 8 ms par trame de 20 ms et perdait une trame sur six — avec un vrai
micro, des trous dans la voix.

Désormais, chaque trame du micro mesure son temps de traitement. Au-delà de
5 ms en moyenne, la vidéo cède : plus d'amélioration d'image et cadence
divisée par deux, puis, si la pression dure trois secondes, un cran de
résolution en moins. Après dix secondes d'aisance, la résolution remonte —
jamais au-delà du plafond des réglages. Mesuré sur la même machine : 385 à
411 trames audibles au lieu de 343 à 359 (372 exigées), l'image continuant à
12–14 images/s.

## Corrections 17.8 — rapport de bugs de l'auteur

**Son des enregistrements (« de la neige, puis le silence »).** Le traitement
de la voix est sain avec une vraie voix ; le symptôme est celui d'un micro qui
ne livre qu'un souffle : le gain automatique l'amplifiait, puis la réduction de
bruit l'effaçait. Désormais :

* **choix du micro et du haut-parleur** (Réglages › Appels, et dans la fenêtre
  d'enregistrement) ; « Tester » montre ce que le micro capte ;
* **spectre du son brut**, avant tout traitement, et l'alerte « le micro ne
  capte presque rien » au bout de deux secondes, avec la marche à suivre
  (sous Windows : Paramètres › Confidentialité › Microphone) ;
* le micro s'ouvre à 16 kHz ou, à défaut, à la fréquence propre du
  périphérique (rééchantillonnée), en mono ou en stéréo ; le flux est
  redécoupé en trames exactes — plus aucune trame jetée sans un mot ;
* le gain automatique ne monte plus sur un souffle (mesuré : un souffle à
  −60 dB sort à −68 dB, au lieu d'être remonté à −53 dB).

**Retour au français.** La barre de menus restait en anglais : le titre d'un
menu et le texte de son action sont un même texte, suivi deux fois ; et la
mémoire du texte français était rangée sur l'enveloppe Python, que PyQt
renouvelle pour les objets créés par Qt. Elle vit maintenant dans l'objet Qt.

**Langues du correcteur.** En une seule ligne, les sept langues dépassaient
la largeur de la fenêtre : Deutsch, Italiano, Nederlands sortaient de la vue.
Elles sont en grille ; aucune page de réglages ne défile plus de côté.

**Fermetures brutales (réglages, appels vidéo), sans aucune erreur
enregistrée.** Avec PyQt5, une exception Python dans un élément d'interface
appelle `qFatal` : l'application est tuée sur-le-champ, sans trace, si le
programme n'a pas son propre gestionnaire. NKUL en a désormais trois :
exceptions de l'interface (consignées, l'application continue), exceptions
des fils (micro, caméra, décodage), et **plantages natifs** (PyAV, OpenCV, Qt)
dont la pile de chaque fil est écrite dans `nkul-plantages.log`. Une session
interrompue est signalée au démarrage suivant, avec les deux fichiers à
transmettre. Les erreurs nées hors du fil de l'interface s'y affichent enfin
(elles se perdaient). Causes natives probables corrigées : caméra libérée
pendant une lecture en cours (au raccrochage), images de caméra en gris ou
BGRA passées telles quelles aux encodeurs et à l'affichage.

**Lecteur vidéo.** Il décodait toute la bande son avant d'ouvrir la fenêtre.
Ouverture désormais immédiate (mesuré sur 77 Mo / 3 min : 0,19 s au lieu de
1,16 s, et indépendante de la durée), son et image décodés au fil de la
lecture, images réduites dès le décodage, images en retard sautées. Fermé par
Échap, il continuait de jouer, invisible : il s'arrête maintenant quelle que
soit la façon de le fermer.

**Bluetooth : découverte automatique.** NKUL essaie les appareils appairés au
système (registre sous Windows, `bluetoothctl` sous Linux) ; un appareil qui
fait tourner NKUL se présente par un **salut signé** — un salut au nom d'un
autre est refusé — et apparaît dans vos découvertes. Réglages › Réseau ›
« Rechercher maintenant », « Appairer un appareil… » ; `/bluetooth chercher`,
`/bluetooth appairer`. L'appairage reste une action du système, avec son code
de confirmation.

**Bulles d'aide.** Qt dessinait la bulle d'un widget avec le style de ce
widget : texte gris sur fond noir. Elles prennent désormais les couleurs du
thème, partout (vérifié dans chaque thème).

## Adresse cachée, sans Internet, protection (17.7)

**Adresse cachée — « toujours par relais »** (activée d'office). Messages *et*
appels passent par un relais : vos correspondants ne voient que l'adresse du
relais, jamais la vôtre. Le relais est votre serveur (`python relais.py`, voir
[docs/relais-vps.md](docs/relais-vps.md)) ou, à défaut, un correspondant de
confiance qui accepte ce rôle (Réglages › Réseau). Il ne lit rien : chaque
trame est scellée pour son destinataire final, en-tête compris ; chaque paquet
d'appel est chiffré et authentifié (XSalsa20-Poly1305). Il voit qui parle à qui.

* **Appels** : un *passage UDP* sur le relais ; aucune sonde, aucun candidat
  direct — la proposition d'appel ne porte que l'adresse du relais. Si les deux
  correspondants se cachent derrière deux relais différents, le flux traverse
  les deux, et aucun ne connaît l'adresse de l'autre. Vérifié : flux audio dans
  les deux sens, aucun paquet direct (`tests/integration/test_relais.py`).
* **Hotspot, CGNAT** : chacun se connecte au relais *en sortie* — ce que tous
  les réseaux permettent ; c'est la solution aux réseaux d'opérateur mobile.
* Un relais n'est pas un relais ouvert : seuls ses inscrits peuvent émettre par
  lui ; l'inscription suit sa politique (contacts par défaut) et la liste blanche.
* État : barre du bas (« adresse cachée » en vert), `/relais`.

**Sans Internet : Bluetooth et maillage.** Un voisin à portée Bluetooth
(RFCOMM, Windows et Linux) reçoit vos messages directement. Pour quelqu'un hors
de portée, la trame passe de proche en proche (cinq sauts au plus, sans doublon
ni boucle) ; les trames sont gardées une demi-heure pour les voisins qui
arrivent ensuite. Aucun voisin ne peut lire ni falsifier ce qu'il fait suivre.
Clic droit sur un correspondant › Joignable par Bluetooth… ; `/bluetooth`.
*Le Bluetooth réel n'a pas pu être éprouvé ici faute de matériel : le maillage
l'est, sur un lien simulé qui suit le même contrat.*

**Liste blanche** (Réglages › Confidentialité, `/listeblanche`) : *contacts* —
seuls ceux que vous avez adoptés peuvent vous joindre ; *vérifiés* — seuls ceux
dont vous avez vérifié l'empreinte (les autres peuvent juste s'authentifier, le
temps de comparer vos codes). Les autres sont ignorés sans réponse.

**Journal des accès** (Outils, `/journal`) : authentifications, refus,
déverrouillages réussis ou non, inscriptions au relais, trames rejetées. Les
adresses y sont chiffrées ; trente jours sont gardés ; une rafale ne laisse
qu'une ligne par minute.

**Statistiques** (Outils, `/statistiques`) : messages par jour, appels, fichiers,
correspondants les plus actifs, sécurité, état de l'adresse.

**Test d'intrusion** : familles Q (relais : lire, altérer, rejouer, usurper,
détourner un passage d'appel, apprendre l'adresse) et R (maillage : lire,
inonder, étendre la portée, injecter) — toutes tenues.

**Interface (compléments du lot 5)** : raccourcis clavier (Aide, Ctrl+/) ;
petits écrans — fenêtre jusqu'à 720×480, liste qui se resserre puis se replie
(Ctrl+B) ; fondus désactivables ; **langues locales** — `/langue modele ewo
Ewondo` produit le fichier à traduire (l'anglais en regard) ; une fois rempli
et déposé dans `langues/`, la langue apparaît dans les réglages.

## Apparence, accessibilité, lecteur intégré (17.6)

**Thèmes** — Affichage › Thème, ou Réglages › Affichage (aperçu immédiat). Par
défaut *Automatique* : NKUL suit le mode clair ou sombre de Windows, macOS ou
GNOME, et bascule de lui-même si le système change. Sept palettes :

| Thème | Inspiration |
|---|---|
| Clair — pétrole | la palette d'origine |
| Sombre — nuit | la même, pour le soir et les écrans OLED |
| **Kente** | or et noir des pagnes kente ; empreinte dorée sur barre noire |
| **Toghu** | velours noir et broderies orange du toghu des Grassfields |
| **Ndop** | indigo profond et motifs blancs du ndop de l'Ouest camerounais |
| **Bogolan** | terre, ocre et brun des toiles de boue du Mali |
| Contraste élevé | noir, blanc, cyan — vue faible, plein soleil |

Toutes sont **vérifiées par un test** (`tests/unit/test_theme.py`) : texte
principal ≥ 7:1 (WCAG AAA), texte secondaire et couleurs de confiance ≥ 4,5:1
(AA), horodatages ≥ 3:1, bordure des champs ≥ 3:1 ; la couleur d'action reste
à 25° de teinte au moins des couleurs d'état (vert, ambre, rouge), pour qu'un
bouton ne se lise jamais comme un verdict. Le changement est appliqué à chaud,
fenêtres ouvertes comprises.

**Accessibilité** — taille du texte de 90 à 160 % (Ctrl++ / Ctrl+- / Ctrl+0),
sans redémarrer ; bouton ou champ actif encadré au clavier ; boutons à
pictogramme (🎤, 🎥, 😊, ⏳…) nommés pour les lecteurs d'écran.

**Lecteur intégré** — images (zoom, rotation, GIF animés), PDF (pages, zoom),
sons, vidéos et textes s'ouvrent dans NKUL (bouton Voir/Lire/Écouter, ou
Affichage › Ouvrir un fichier…, Ctrl+O). Précautions : type redéduit du contenu
à l'ouverture ; image refusée au-delà de 80 mégapixels (bombe de
décompression) ; PDF rendu en image par PDFium, sans JavaScript, formulaire ni
lien actif ; texte affiché tel quel (2 Mo au plus) ; exécutables jamais ouverts.

**Emojis** — bouton 😊 ou Ctrl+E : onze catégories (dont teintes de peau
variées et drapeaux africains), recherche en français et en anglais (« rire »,
« merci », « Cameroun »), récents en tête.

**Correcteur d'orthographe** — fautes soulignées pendant la frappe, suggestions
au clic droit, « Ajouter au dictionnaire ». Hors ligne (pyspellchecker) : rien
de ce que vous tapez ne quitte la machine. Français *et* anglais par défaut ;
espagnol, portugais, allemand, italien, néerlandais au choix. Noms propres,
sigles, liens, commandes et noms de fichiers ne sont pas soulignés.

**Langue de l'interface** — français ou anglais (Réglages › Affichage).
Menus, boutons, réglages, dialogues et aide sont traduits ; le contenu des
messages, les noms et les noms de fichiers ne le sont jamais. Les réponses de
la console restent en français.

**Performance** — une conversation n'affiche que ses 60 derniers messages ;
« Charger les messages précédents » remonte l'historique par pages, sans
perdre sa place (mesuré : 2 000 messages, ouverture en 0,2 s, chaque page en
0,2 à 0,4 s quelle que soit la longueur déjà affichée). Le filtre d'activité
qui repousse le verrouillage ne coûte plus qu'une comparaison par événement.

## Traverser la box

Au démarrage, NKUL demande à la box d'ouvrir son port (NAT-PMP, puis UPnP), le
renouvelle tant qu'il tourne et le referme à l'arrêt. `/nat` dit ce qu'il en est.
Une adresse Internet n'est annoncée que si elle mène réellement au nœud : derrière
la traduction d'adresses de l'opérateur (CGNAT, fréquente en réseau mobile), NKUL
le détecte et le dit. Sous Tor, rien n'est ouvert.

### Les appels aussi traversent la box

Chaque appel cherche son chemin comme ICE : les deux nœuds s'échangent leurs
adresses candidates (locales, adresse publique vue par STUN **depuis le port de
l'appel lui-même**, port UDP ouvert pour l'occasion sur la box), puis les
sondent toutes en même temps. Ces sondes, chiffrées avec la clé de l'appel,
ouvrent chacune un passage dans la box de l'autre : c'est le perçage.

Un chemin n'est retenu qu'une fois **prouvé dans les deux sens** : la sonde y
est arrivée et sa réponse en est revenue. Recevoir un paquet ne prouve pas qu'on
peut y répondre — beaucoup de box renvoient vers la machine ce qu'on adresse à
leur propre adresse publique, mais perdent les réponses ; la 17.1 suivait ce
chemin et l'appel devenait muet des deux côtés (corrigé en 17.2). Parmi les
chemins prouvés, le meilleur l'emporte : boucle locale, puis réseau local, puis
Internet. Un chemin prouvé est entretenu par une sonde par seconde ; s'il se
tait (box redémarrée, changement de réseau), le flux passe aussitôt par le
relais et la recherche reprend.

Si rien ne passe au bout de quatre secondes (deux box strictes, réseau
d'entreprise), le flux bascule sur la messagerie, toujours chiffré de bout en
bout par la clé de l'appel, et revient au direct dès qu'un paquet direct arrive.
Un chemin coupé dans un seul sens n'est jamais prouvé : les deux nœuds passent
alors d'eux-mêmes au relais. La fenêtre d'appel et `/calls` indiquent le chemin :
direct, relayé, ou en recherche. Chaque appel laisse son **journal de chemin**
(adresses sondées, chemins prouvés, bascules) dans `nkul-appels.log`, à côté de
`nkul-erreurs.log` : c'est le fichier à transmettre si un appel reste muet.

La route ne suit une nouvelle adresse que pour un paquet **plus récent** que tous
ceux déjà reçus, et seulement si la route en place s'est tue : rejouer un paquet
capturé ne détourne pas un appel (attaques O-01 et O-02 du test d'intrusion). Le
port ouvert sur la box est refermé au raccrochage. Sous Tor, aucune candidate
n'est annoncée. Le repli se désactive par `calls.relais: false`.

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

Pour un exécutable Windows (17.14), depuis le dossier du projet, sous Windows :

```bat
empaquetage\build_exe.bat
```

Le script (17.14.1) **réutilise l'environnement Python qui fait déjà tourner
NKUL** — rien n'est téléchargé, sauf PyInstaller s'il manque. Il le cherche dans
cet ordre : chemin donné en argument (`build_exe.bat C:\chemin\python.exe` ou le
dossier d'un venv), environnement activé (venv ou conda), dossier `.venv`, `venv`
ou `env` de NKUL, puis Python du système. Il vérifie que cet environnement sait
importer les bibliothèques de NKUL (sinon il dit lesquelles manquent, sans rien
installer), affiche le bilan des composants — une fonction absente de
l'environnement le sera aussi de l'exécutable —, construit `dist\NKUL\` d'après
`empaquetage/nkul.spec` (qui embarque les DLL et les dictionnaires) et vérifie les
composants embarqués. Pour une autre machine, copier le
dossier `dist\NKUL` entier — sans données : elles sont créées dans
`%LOCALAPPDATA%\NKUL` au premier lancement, avec une nouvelle identité.
Ne pas utiliser la commande d'une ligne `pyinstaller … main.py` : elle oublie
les DLL.

Sur un poste qui a Python mais où l'on ne veut pas fabriquer l'exécutable,
`empaquetage\lancer_nkul.bat` démarre NKUL d'un double-clic avec le même
environnement existant ; il n'installe les bibliothèques (dossier `.venv`) que si
aucun Python du poste ne sait faire tourner NKUL.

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

Quatre-vingt-quatre attaques réparties en vingt-quatre familles — code qui tente activement de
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
| M–S | Réputation, essaim, appels, données, relais, maillage |
| T | 17.11 : resynchronisation du cliquet, accusés de sonnerie et d'écoute, config.json trafiqué |
| U | 17.13 : trames tardives du maillage, rejeu après redémarrage, ponts vers Internet |
| V | 17.14 : fausse alerte d'identité, réflexion d'annonces, commande du pare-feu, dépôt différé |
| W | 17.15 : radio LoRa (salut forgé, fragments piégés, antenne saturée, rejeu, annuaire inondé), commandes du Wi-Fi |
| X | 17.16 : HTML dans une bulle, message géant, pièces jointes piégées (dossier, /dev/zero), fuite de la frappe par le correcteur |
| Y | 17.17 : passerelle LoRa qui lirait ou saurait à qui, fausse passerelle, inscriptions par radio ou en masse, rejeu, commandes du Wi-Fi multi-méthode |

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
confirme, tardivement. Baisse d'un quart, remontée de 8 % — une congestion mal
traitée s'aggrave d'elle-même.

La **dégradation est ordonnée** : 1080p, 720p, 480p, 360p, 240p, vidéo
réduite, audio seul, audio réduit. La voix est sacrifiée en dernier — un appel
sans image reste utile, l'inverse jamais. La résolution suit aussi la puissance
de l'ordinateur : un encodage qui dévore plus de 60 % du temps entre deux images
fait descendre d'un cran. Plafond réglable (Réglages › Appels).

### Codecs (17.3)

| | Codec | Remarque |
|---|---|---|
| Voix | **Opus** 6–40 kbit/s | par PyAV, qui embarque libopus : plus besoin d'`opus.dll` sous Windows |
| Image | **VP9** (défaut), H.264, H.265 | débit TENU par l'encodeur (mesuré à ±10 % de la consigne) |
| Repli | JPEG | et dialogue avec les versions antérieures |

Avant la 17.3, l'image partait en JPEG de qualité fixe, quel que soit le réseau —
souvent dix fois le débit annoncé ; et la voix partait non compressée sous
Windows (256 kbit/s) faute d'`opus.dll`. AV1 n'est pas proposé : son encodeur
logiciel ne tient pas le temps réel sur un ordinateur ordinaire.

Une image VP9 dépend des précédentes : après une perte, le récepteur **réclame
une image clé** au lieu d'afficher des images fausses. Sous perte, chaque paquet
de voix **emporte une copie** des une ou deux trames précédentes : une perte
isolée est réparée sans délai.

### Traitement de la voix (17.3)

Entre le micro et l'encodeur, en numpy seul (rien à compiler) :

- **annulation d'écho** — filtre adaptatif MDF, avec estimation du retard
  haut-parleur → micro par GCC-PHAT (jusqu'à 500 ms) ; mesuré : écho réduit de
  24 dB, voix locale préservée quand les deux parlent ensemble ;
- **réduction de bruit** — Wiener à SNR décidé-dirigé, bruit suivi par
  statistiques minimales ; mesuré : −11 dB dans les pauses, voix à ±1,5 dB ;
- **gain automatique** — voix ramenée vers −20 dBFS, limiteur ;
- **détection de parole** — rien n'est émis pour un ventilateur.

Coût : environ 0,5 ms par trame de 20 ms. Chaque traitement se désactive dans
Réglages › Appels (la réduction de bruit efface aussi la musique continue).

Le flux est marqué temps réel (DSCP EF) pour les réseaux qui gèrent la qualité
de service ; les fragments d'une image sont espacés pour ne pas retarder la voix.

### Ce qui est éprouvé, et ce qui ne l'est pas

Éprouvé : codecs (débit, images clés, décodage), traitement de la voix sur de la
parole synthétique (écho, bruit, gain), redondance, tampon de gigue, régulation,
signalisation, appel complet entre deux fenêtres par l'interface.

**Non éprouvé ici** : capture microphone, restitution, caméra réelle — la machine
de développement n'en a pas. La qualité perçue se juge sur un vrai appel.

```bash
pip install sounddevice av numpy opencv-python-headless   # capture, Opus/VP9, traitement, caméra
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
