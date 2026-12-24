# Un relais NKUL à la maison (17.18)

Avec un relais à la maison, vos téléphones et vos proches se joignent par
Internet sans serveur loué. Il suffit d'un PC, ou d'un vieux portable, laissé
allumé chez vous.

## Pourquoi il faut un relais

Sur le même Wi-Fi, deux nœuds se voient directement. Sur Internet, chaque
appareil est derrière une traduction d'adresses, ou « NAT » : celle de la box,
ou celle de l'opérateur mobile. Le NAT laisse **sortir** les connexions et
refuse celles qui **entrent**. Deux nœuds dans ce cas ne peuvent pas se joindre
l'un l'autre, quelle que soit la taille du réseau.

Le relais est un nœud joignable depuis Internet. Chacun s'y connecte en sortie,
ce que tous les réseaux permettent, et le relais fait suivre les messages entre
eux. Il ne lit rien : tout reste chiffré de bout en bout. Il voit seulement qui
parle à qui, et quand. Les appels essaient d'abord de passer en direct à
travers les box (le « perçage »). Ils ne passent par le relais que si le direct
échoue.

## 1. Sur le PC de la maison

1. Ouvrez **Réglages › Réseau › Relais de la maison**.
2. Cochez **Ce PC sert de relais Internet**.
3. Touchez **Vérifier que ce PC est joignable depuis Internet**.

NKUL ouvre alors le port de la box (UPnP) et donne son verdict :

| Verdict | Ce que cela veut dire | Que faire |
|---|---|---|
| **Prêt** | Le PC est joignable depuis Internet. | Passez à l'étape 2. |
| **CGNAT** | L'opérateur partage une même adresse publique entre plusieurs abonnés : rien ne peut entrer. | Demandez au fournisseur une adresse IP publique (ou « fixe »), ou installez le relais chez un proche qui en a une. |
| **Double NAT** | Un second équipement (un routeur derrière la box, par exemple) traduit encore les adresses. | Ouvrez le port sur chaque équipement, ou passez la box en mode « bridge ». |
| **Port fermé** | La box refuse l'UPnP, ou ne le propose pas. | Activez l'UPnP dans l'interface de la box. Sinon, créez à la main une redirection du port affiché (TCP et UDP) vers ce PC, puis indiquez l'adresse publique ou un nom fixe dans **Nom ou adresse fixe**. |

Quand le verdict est « Prêt », la **carte relais** s'affiche sous forme de code
QR et de texte : `nkul-relais:<identifiant>@<adresse>:<port>`.

**Nom fixe (facultatif).** L'adresse de la box change souvent après une coupure
de courant. Un nom DynDNS gratuit (par exemple `maison.duckdns.org`, mis à jour
par la box ou par un petit programme) la suit. Indiquez-le dans **Nom ou
adresse fixe** : la carte relais portera ce nom. Sans nom fixe, NKUL signale
lui-même la nouvelle adresse à vos contacts, mais un téléphone hors de la
maison au moment du changement ne la recevra qu'à son retour sur le Wi-Fi.

## 2. Sur chaque téléphone

1. Le téléphone doit être un **contact authentifié** du PC. Par défaut, le
   relais ne sert que vos contacts.
2. Ouvrez **Réglages › Relais Internet › Ajouter mon relais**, puis scannez la
   carte affichée sur le PC.
3. **Coupez le Wi-Fi** et touchez **Tester depuis ce réseau**.

Le test essaie une connexion au relais, puis une inscription, et dit
précisément ce qui ne va pas :

* « *… ne répond pas* » : le port est fermé sur la box, le PC est éteint, ou
  la box est en CGNAT.
* « *… n'a pas accepté l'inscription* » : sur le PC, ce téléphone n'est pas
  encore un contact authentifié.

Quand tout va bien, l'état affiché devient « ✓ Joignable par Internet, via… ».

## 3. Les limites, et comment les contourner

* **Le PC doit rester allumé.** Un vieux portable branché fait un excellent
  relais : il consomme peu et sa batterie tient pendant les coupures. Un
  Raspberry Pi qui fait tourner `python relais.py` convient aussi (voir
  [relais-vps.md](relais-vps.md)).
* **Plusieurs relais se secourent.** Chaque proche dont le PC est joignable
  peut servir de relais. Si le vôtre se tait, NKUL passe au suivant sans rien
  vous demander.
* **Ce que le relais voit.** Il ne voit ni le contenu des messages, ni le son et
  l'image des appels. Il voit les adresses IP de ses inscrits, qui parle à qui,
  et quand : c'est pourquoi on le met chez soi, ou chez quelqu'un de confiance.
* **Consommation.** Un appel vidéo relayé utilise jusqu'à 3 Mbit/s de la
  connexion de la maison.

## En console

```
/relais                 état de l'adresse cachée et du relais
/relais serveur <carte> ajouter un relais (carte relais ou identifiant@adresse:port)
/nat                    adresse publique et état de la box
```
