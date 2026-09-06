# PyP2PChat 2.0

Messagerie pair-à-pair décentralisée, chiffrée de bout en bout, avec interface
console complète.

Aucun serveur. Aucune inscription. Aucun numéro de téléphone. Votre identité est
une paire de clés Ed25519 générée sur votre machine et qui n'en sort jamais.

---

## Ce que fait ce projet

| | |
|---|---|
| **Identité** | Ed25519 générée localement, scellée sur disque par une phrase secrète |
| **Chiffrement** | X25519 + XSalsa20-Poly1305 de bout en bout, avec rotation des clés de session |
| **Authenticité** | Signature Ed25519 de l'enveloppe complète, vérifiée avant tout déchiffrement |
| **Découverte** | Diffusion UDP locale, DHT Kademlia et canal IPFS, en parallèle |
| **Hors-ligne** | Messages scellés, publiés sur IPFS, annoncés dans le DHT |
| **Groupes** | Groupes tribaux : l'appartenance découle d'un totem partagé, pas d'une liste administrée |
| **Anonymat** | Module Tor optionnel : proxy SOCKS5 et service caché `.onion` |
| **Anti-abus** | Preuve de travail, quota par pair, cache anti-rejeu, réputation locale |
| **Interface** | Console de 56 commandes, et interface graphique Qt |

Le nœud fonctionne **sans aucun accès à Internet** : sur un réseau local isolé,
la découverte par diffusion et l'échange direct restent pleinement opérationnels.

---

## Installation

```bash
git clone <dépôt> && cd pyp2pchat
python -m venv .venv && source .venv/bin/activate
pip install -r requirements.txt
```

Cinq dépendances seulement sont obligatoires : `pynacl`, `cbor2`, `aiohttp`,
`cryptography` et `argon2-cffi`. Les autres élargissent le périmètre :

| Absent | Conséquence |
|---|---|
| `kademlia` | Découverte limitée au réseau local |
| démon IPFS | Messagerie différée et transfert de fichiers désactivés |
| démon Tor, `aiohttp-socks`, `stem` | Mode anonyme indisponible |

Dans les trois cas le nœud démarre, signale la restriction, et poursuit.

---

## Démarrage

```bash
# Premier lancement : création de l'identité
python main.py --data ./mon-noeud

# Deux nœuds sur une même machine, pour essayer
python main.py --data ./alice --port 8468
python main.py --data ./bob   --port 8470

# Avec anonymat réseau
python main.py --data ./mon-noeud --tor

# Interface graphique
pip install PyQt5 qasync
python main.py --data ./mon-noeud --gui
```

Options principales : `--config`, `--data`, `--port`, `--transport-port`,
`--bootstrap HÔTE:PORT`, `--tor`, `--no-dht`, `--no-ipfs`, `--pow N`,
`--passphrase-env VARIABLE` (pour les usages scriptés).

---

## Interface graphique

![Conversation](docs/captures/01-conversation.png)

L'interface est bâtie sur le même noyau que la console : elle n'en réimplémente
aucune logique, et l'onglet **Console** y expose les 56 mêmes commandes. Les deux
interfaces ne peuvent donc pas diverger.

### Le sceau d'identité

Le point faible de PyP2PChat n'est pas cryptographique, il est humain : rien ne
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

pyp2pchat> /discover
  3 pairs découverts.

pyp2pchat> /add bob 2ec050db… 192.168.1.42:9468
  Contact « bob » enregistré à 192.168.1.42:9468

pyp2pchat> /connect bob
  Authentification engagée avec bob.
  Empreinte annoncée : CEA8 2AB3 6696 3C15 551F 5E89 51E5 1184
  Vérifiez-la par un canal distinct, puis approuvez avec /trust.

pyp2pchat> /verify bob CEA8 2AB3 6696 3C15 551F 5E89 51E5 1184
  ✓ Empreinte vérifiée. bob est désormais approuvé.

pyp2pchat> /msg bob Bonjour, on se voit demain ?
  Envoyé à bob  (id 453e8bae)

[00:45:09] bob › Oui, 10 h au même endroit.

pyp2pchat> /group create baobab MonTotemPartageDeVoixAVoix
  Groupe « baobab » créé.
  Transmettez le totem hors-bande — jamais par PyP2PChat.

pyp2pchat> /group invite baobab bob
  Invitation envoyée, clé de groupe scellée pour sa clé publique.
```

---

## Commandes

`/help` affiche la liste complète, `/help <commande>` le détail d'une commande.

| Catégorie | Commandes |
|---|---|
| **général** | `/help` `/version` `/status` `/stats` `/clear` `/config` `/quit` |
| **identité** | `/id` `/fingerprint` `/keygen` `/export` `/import` `/rotate` `/sessions` |
| **réseau** | `/connect` `/disconnect` `/peers` `/discover` `/ping` `/bootstrap` `/nat` `/dht` `/onion` |
| **contacts** | `/contacts` `/add` `/del` `/trust` `/untrust` `/block` `/unblock` `/reputation` |
| **messagerie** | `/msg` `/open` `/close` `/reply` `/history` `/unread` `/file` `/get` `/queue` |
| **groupes** | `/group` `/gmsg` `/ghistory` |
| **sécurité** | `/security` `/audit` `/pow` `/ratelimit` `/verify` `/panic` |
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

## Tests

```bash
pytest tests -v                              # 77 tests
pytest tests --cov=pyp2pchat --cov-report=term

python tests/integration/test_two_nodes.py   # scénario complet à deux nœuds
python tests/integration/test_console.py     # interface console

# Interface graphique : rendu hors écran, aucun serveur X requis
QT_QPA_PLATFORM=offscreen python tests/integration/test_gui.py --captures /tmp/ui
```

Les tests de sécurité simulent un adversaire : usurpation d'identité, rejeu,
inondation, trames surdimensionnées, octets aléatoires, force brute sur un totem,
lecture directe de la base, antidatage, sondage de port.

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
| DHT | seuls ceux qui ont votre identifiant peuvent vous résoudre |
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
