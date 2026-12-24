# NKUL — le tambour qui parle

Messagerie pair-à-pair, chiffrée de bout en bout, **sans serveur, sans numéro,
sans trace** — et qui continue de fonctionner quand Internet tombe : réseau
local, Bluetooth, Wi-Fi sans routeur, radio LoRa.

Le *nkul* est le tambour à fente des Beti et des Ekang, au Cameroun. Sa résonance
portait les messages d'un village à l'autre, et ces messages n'étaient émis,
décodés et relayés que par les initiés. C'est la description exacte de ce que
fait ce logiciel.

Auteur : **Metsiem Éric Gabriel**, Douala.  ·  Version courante : **17.18.1**

![Conversation](analyse/imgs/captures/01-conversation.png)

---

## Télécharger

**[NKUL pour Windows 10 et 11 — dernière version](https://github.com/UMUTUM-LAB/NKUL/releases/latest)**

Sur la page de la version : télécharger `NKUL_v17.18.1_Windows.zip`, le
décompresser **entier** (clic droit › Extraire tout), lancer `NKUL\NKUL.exe`.
Le mode d'emploi en PDF est dans le dossier et sur la même page.

L'exécutable est fabriqué automatiquement à partir du code de ce dépôt
(`.github/workflows/exe-windows.yml`) dès qu'une nouvelle version de
`code/nkul` arrive sur `main` ; l'étiquette `v<version>` et la page de
téléchargement sont créées en même temps.
Il n'est pas signé : Windows peut afficher « Windows a protégé votre
ordinateur » — « Informations complémentaires » › « Exécuter quand même ».

### Android (8.0 et plus)

**[NKUL pour Android — préversion d'essai](https://github.com/UMUTUM-LAB/NKUL/releases/tag/android-essai)** :
installer `NKUL-<version>.apk` (autoriser l'installation depuis cette source
quand Android le demande). Messagerie complète — identité, ajout par code
QR ou par l'image d'une carte, six mots de vérification, messages avec
accusés (✓ remis, ✓✓ lu), éphémères, emojis, correcteur d'orthographe hors
ligne, groupes, relais, console — plus les appels vocaux (Opus) et vidéo,
le Bluetooth et la radio LoRa (Meshtastic). Les fichiers s'affichent dans la
conversation : photos, vidéos et sons se lisent sur place (visionneuse et
lecteurs intégrés), les autres s'ouvrent avec l'application adaptée. Le
trombone ouvre le panneau « Joindre » : photo prise sur le moment, galerie,
document, message vocal (Ogg/Opus, comme sur PC) ou message vidéo (MP4) ; le
micro de la barre de saisie enregistre aussi un message vocal. On peut
« Partager » vers NKUL depuis les autres applications. Les groupes ont tout :
photos, fichiers, messages vocaux et vidéo, membres, invitation, nouveau nom,
départ. S'y ajoutent la sauvegarde chiffrée (.nkulsave, la même que sur PC,
restaurable dès le premier lancement), la recherche dans les messages, le
répondeur après un appel sans réponse, les archives, la corbeille et les
catégories, « Ne pas déranger », la liste des transferts, le partage par
lien façon BitTorrent, le Wi-Fi sans routeur (point d'accès local ouvert ou
rejoint), le renouvellement des clés, le changement d'identité, le bouton
panique, l'état de l'anonymat, la taille du texte, l'interface en anglais
(catalogue assets/en.json, outils dans code/android/outils-traduction) et,
si on l'active, la vérification des nouvelles versions. Les appels vidéo
entre un téléphone et un PC passent en JPEG (chaque image autonome) ; NKUL
sur PC redresse, depuis cette mise à jour, les vidéos filmées par un
téléphone.

C'est le même noyau Python que sous Windows et Linux, embarqué par Chaquopy,
sous un écran Kotlin (`code/android/`). L'APK est fabriqué par
`.github/workflows/apk-android.yml`, qui l'éprouve aussi sur un émulateur :
deux nœuds réels échangent messages et accusés, puis l'interface est
parcourue, captures à l'appui.

Depuis le code source (Windows, Linux, macOS) :

```bash
cd code/nkul
python -m venv .venv && source .venv/bin/activate     # Windows : .venv\Scripts\activate
pip install -r requirements.txt
python gui.py          # interface graphique
python console.py      # interface console
```

---

## Ce que fait NKUL

| | |
|---|---|
| **Identité** | Ed25519 générée sur votre machine ; aucune inscription, aucun numéro |
| **Chiffrement** | X25519 + XSalsa20-Poly1305 de bout en bout, confidentialité persistante, expéditeur scellé |
| **Anonymat** | Routage en oignon interne, brassage, trafic de couverture, adresse cachée par relais ; Tor en option |
| **Messages** | Remis même hors ligne, accusés de lecture, vocaux, vidéo, éphémères ; plusieurs fichiers à la fois |
| **Appels** | Audio et vidéo directs, qualité qui s'adapte ; voix naturelle, seulement amplifiée |
| **Groupes** | Sans administrateur ; l'appartenance découle d'une clé partagée |
| **Par Internet** | Relais de la maison : un PC laissé allumé relaie vos téléphones en données mobiles, sans serveur loué ([guide](code/nkul/docs/relais-maison.md)) |
| **Sans Internet** | Réseau local, maillage Bluetooth, Wi-Fi sans routeur, **radio LoRa avec passerelle automatique** |
| **Vérification** | Code court de six mots, carte d'identité à code-barres |
| **Interface** | Graphique (7 thèmes, français / anglais, correcteur d'orthographe) et console de 95 commandes |
| **Éprouvé** | 613 tests automatiques, test d'intrusion de 84 attaques en 24 familles |

---

## Contenu du dépôt

| Dossier | Contenu |
|---|---|
| `code/nkul/` | **Code source de la version courante** — sa documentation technique complète est dans [`code/nkul/README.md`](code/nkul/README.md) |
| `code/noyau - interface/` | Archive de chaque version livrée (`NKUL_v…_complet.zip`), de la 16.2 à la 17.17.3 |
| `analyse/docx/mode_emploi/<version>/` | Mode d'emploi (Word et PDF), par version |
| `analyse/docx/rapport/<version>/` | Rapport de tests et rapport de test d'intrusion, par version |
| `analyse/docx/formation/<version>/` | Livre de formation : modules, travaux pratiques, cas réels, exercices corrigés |
| `analyse/docx/guide_relais/<version>/` | Guide des relais LoRa solaires (matériel, montage, passerelle) |
| `analyse/docx/dossier_conception/` | Dossier de conception et documentation technique (UML) |
| `analyse/docx/présantation/` | Présentation du projet (PowerPoint et PDF) |
| `analyse/docx/licence/` | Licence |
| `analyse/imgs/` | Emblème (toutes tailles) et captures d'écran |
| `code/android/` | Application Android : passerelle Python (`nkul_android`), écrans Kotlin, épreuve sur émulateur |
| `.github/workflows/` | Fabrication et publication de l'exécutable Windows et de l'APK Android |

Documents de la version courante :

* [Mode d'emploi 17.17.3](analyse/docx/mode_emploi/17.17.3/NKUL_Mode_Emploi.pdf)
* [Rapport de tests 17.17.3](analyse/docx/rapport/17.17.3/NKUL_Rapport_Tests.pdf) · [Rapport de test d'intrusion 17.17.3](analyse/docx/rapport/17.17.3/NKUL_Rapport_Pentest.pdf)
* [Livre de formation — Maîtriser la messagerie souveraine](analyse/docx/formation/1.0/NKUL_Livre_Formation.pdf)
* [Guide des relais LoRa solaires 2.0](analyse/docx/guide_relais/2.0/NKUL_Guide_Relais_Solaires.pdf)
* [Dossier de conception 17.17.3](analyse/docx/dossier_conception/003/NKUL_Dossier_Conception_UML.pdf)
* [Présentation 17.17.3](analyse/docx/présantation/003/NKUL_Presentation.pdf)

---

## Publier une nouvelle version

1. Remplacer le contenu de `code/nkul/` par la nouvelle version, ajouter son
   archive dans `code/noyau - interface/` et ses documents dans `analyse/docx/`.
2. Pousser sur `main` :

   ```bash
   git add -A && git commit -m "NKUL 17.17.4" && git push origin main
   ```

3. L'étiquette `v17.17.4` (lue dans `code/nkul/nkul/__init__.py`) est créée
   d'elle-même, et l'exécutable apparaît une vingtaine de minutes plus tard dans
   [Releases](https://github.com/UMUTUM-LAB/NKUL/releases), avec le mode d'emploi.

---

## Licence

Voir [`analyse/docx/licence`](analyse/docx/licence/NKUL_LICENCE.txt).
