# Installer un relais NKUL sur un serveur (VPS)

Un relais cache votre adresse IP à vos correspondants : messages et appels
passent par lui. Un petit serveur loué (1 vCPU, 1 Go de mémoire, Debian ou
Ubuntu) suffit pour une famille, une association ou une petite entreprise.

## Ce que le relais voit, et ce qu'il ne voit pas

| Il ne voit pas | Il voit |
|---|---|
| le contenu des messages (scellés pour leur destinataire) | qui s'adresse à qui, et quand |
| le son et l'image des appels (chiffrés de bout en bout) | les adresses IP de ses inscrits |
| l'expéditeur réel d'un message qu'il fait suivre | les volumes échangés |

C'est pourquoi votre propre serveur fait le meilleur relais : vous seul en
avez les journaux.

## Installation

```bash
sudo apt install python3 python3-pip git
git clone <votre copie de NKUL> nkul && cd nkul
pip install --break-system-packages pynacl cbor2 aiohttp cryptography argon2-cffi kademlia
python3 relais.py --data ~/relais --port 9468 --port-udp 9469 --hote-public <IP du serveur>
```

Au premier lancement, choisissez une phrase secrète (elle protège la clé du
relais). La ligne affichée — `identifiant@IP:9468` — se colle dans
**Réglages › Réseau › Vos relais** de chaque poste, ou en console :

```
/relais serveur <identifiant>@<IP>:9468
```

## Pare-feu

Ouvrez le port TCP 9468 (messagerie) et le port UDP 9469 (appels) :

```bash
sudo ufw allow 9468/tcp
sudo ufw allow 9469/udp
```

## Démarrage automatique (systemd)

`/etc/systemd/system/nkul-relais.service` :

```ini
[Unit]
Description=Relais NKUL
After=network-online.target

[Service]
User=nkul
WorkingDirectory=/home/nkul/nkul
Environment=NKUL_PHRASE=<phrase secrète du relais>
ExecStart=/usr/bin/python3 relais.py --data /home/nkul/relais --hote-public <IP> --passphrase-env NKUL_PHRASE
Restart=always

[Install]
WantedBy=multi-user.target
```

```bash
sudo systemctl daemon-reload && sudo systemctl enable --now nkul-relais
journalctl -u nkul-relais -f      # rapport d'activité toutes les cinq minutes
```

## Qui peut s'inscrire

* `--pour tous` (défaut du script) : tout poste qui connaît la ligne du relais.
* `--pour contacts` : seulement les postes ajoutés au relais (`/add` dans sa console).
* `--liste-blanche contacts` : referme tout le reste, y compris l'annuaire.

Le relais ne fait jamais suivre une trame vers une adresse arbitraire pour un
inconnu : seuls ses inscrits peuvent émettre par lui.

## Point d'accès mobile (hotspot) et réseaux d'opérateur (CGNAT)

Derrière un partage de connexion de téléphone ou la traduction d'adresses
d'un opérateur mobile, deux postes ne peuvent souvent pas se joindre
directement. Le relais, joignable sur Internet, résout ce cas : chacun s'y
connecte en sortie, ce que tous les réseaux permettent.
