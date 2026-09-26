"""
nkul/ui/qt/commands.py — Accès graphique à l'ensemble des commandes.

L'interface n'exposait que 41 % des soixante-cinq commandes du noyau : tout ce
qui touchait au diagnostic, au stockage, à l'anonymat fin ou à la sécurité
n'était atteignable qu'en console. Un utilisateur qui n'ouvre jamais la console
ne pouvait donc pas savoir que ces capacités existaient.

Deux dispositifs y répondent. Le **catalogue** présente les commandes par
domaine, avec leur aide et un formulaire d'arguments : rien n'est caché, et
chaque entrée dit ce qu'elle fait avant d'être lancée. Les **tableaux de bord**
reprennent les informations les plus consultées — sécurité, transferts,
diagnostic — sous une forme lisible, sans exiger de taper quoi que ce soit.

Ce catalogue ne remplace pas les commandes dédiées de l'interface : il garantit
qu'aucune capacité n'est inaccessible faute d'avoir été portée.
"""

from __future__ import annotations

import shlex

from PyQt5.QtCore import Qt
from PyQt5.QtGui import QFont
from PyQt5.QtWidgets import (
    QDialog, QFrame, QHBoxLayout, QLabel, QLineEdit, QListWidget,
    QListWidgetItem, QPushButton, QTextEdit, QVBoxLayout, QWidget,
)

from ..console.registry import CommandContext, CommandError
from .theme import C, mono_font, style_button, ui_font

# Une phrase par domaine, en langage courant : les intitulés techniques ne
# disent rien à qui n'a pas lu le dossier de conception.
DOMAINES = {
    "général": "État du nœud, compteurs, réglages de base",
    "identité": "Votre clé, votre empreinte, votre carte, les codes de vérification",
    "réseau": "Connexions, recherche de correspondants, annuaire distribué",
    "contacts": "Carnet d'adresses, confiance, blocage, réputation",
    "messagerie": "Envoi, historique, fichiers, messages en attente",
    "groupes": "Groupes tribaux protégés par totem",
    "sécurité": "Protections, journal, verrouillage, effacement",
    "appels": "Appel audio et vidéo, qualité du flux",
    "tor": "Routage par le réseau Tor",
    "stockage": "Base locale et stockage distribué",
    "diagnostic": "Journal technique, traçage d'un message",
}


class CommandCatalog(QDialog):
    """Catalogue complet des commandes, consultable et exécutable."""

    def __init__(self, kernel, console_bridge, registry, parent=None) -> None:
        super().__init__(parent)
        self.kernel = kernel
        self.bridge = console_bridge
        self.registry = registry
        self.commande_courante = None

        self.setWindowTitle("Catalogue des commandes")
        self.setMinimumSize(880, 620)

        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(0)

        entete = QWidget()
        entete.setStyleSheet(f"background: {C['surface']};"
                             f" border-bottom: 1px solid {C['line']};")
        haut = QVBoxLayout(entete)
        haut.setContentsMargins(22, 16, 22, 14)
        haut.setSpacing(8)
        titre = QLabel("Catalogue des commandes")
        titre.setFont(ui_font(14, QFont.DemiBold))
        titre.setStyleSheet("background: transparent;")
        haut.addWidget(titre)
        sous = QLabel(f"Les {len(registry)} capacités du nœud. Choisissez-en une "
                      "pour voir ce qu'elle fait et la lancer.")
        sous.setFont(ui_font(9))
        sous.setStyleSheet(f"color: {C['slate']}; background: transparent;")
        haut.addWidget(sous)

        self.recherche = QLineEdit()
        self.recherche.setPlaceholderText("Rechercher une commande ou un mot-clé…")
        self.recherche.setFont(ui_font(10))
        self.recherche.setClearButtonEnabled(True)
        self.recherche.textChanged.connect(self._filtrer)
        haut.addWidget(self.recherche)
        layout.addWidget(entete)

        corps = QHBoxLayout()
        corps.setContentsMargins(0, 0, 0, 0)
        corps.setSpacing(0)

        self.liste = QListWidget()
        self.liste.setFixedWidth(300)
        self.liste.setStyleSheet(
            f"QListWidget {{ background: {C['surface']}; border: none;"
            f" border-right: 1px solid {C['line']}; }}"
            f"QListWidget::item {{ padding: 7px 12px; }}"
            f"QListWidget::item:selected {{ background: {C['petrolSoft']};"
            f" color: {C['ink']}; }}")
        self.liste.currentItemChanged.connect(self._selection)
        corps.addWidget(self.liste)

        droite = QWidget()
        detail = QVBoxLayout(droite)
        detail.setContentsMargins(22, 18, 22, 18)
        detail.setSpacing(10)

        self.nom = QLabel("Choisissez une commande")
        self.nom.setFont(mono_font(15, QFont.Bold))
        self.nom.setStyleSheet(f"color: {C['petrol']};")
        detail.addWidget(self.nom)

        self.resume = QLabel()
        self.resume.setWordWrap(True)
        self.resume.setFont(ui_font(10))
        detail.addWidget(self.resume)

        self.syntaxe = QLabel()
        self.syntaxe.setWordWrap(True)
        self.syntaxe.setFont(mono_font(9))
        self.syntaxe.setStyleSheet(f"color: {C['slate']};")
        detail.addWidget(self.syntaxe)

        self.garde = QLabel()
        self.garde.setWordWrap(True)
        self.garde.setFont(ui_font(9))
        self.garde.setStyleSheet(f"color: {C['danger']};")
        self.garde.setVisible(False)
        detail.addWidget(self.garde)

        ligne = QHBoxLayout()
        ligne.setSpacing(8)
        self.arguments = QLineEdit()
        self.arguments.setFont(mono_font(10))
        self.arguments.setPlaceholderText("arguments éventuels")
        self.arguments.returnPressed.connect(self._executer)
        ligne.addWidget(self.arguments, 1)
        self.lancer = QPushButton("Exécuter")
        style_button(self.lancer, "primary")
        self.lancer.setEnabled(False)
        self.lancer.clicked.connect(self._executer)
        ligne.addWidget(self.lancer)
        detail.addLayout(ligne)

        self.sortie = QTextEdit()
        self.sortie.setReadOnly(True)
        self.sortie.setFont(mono_font(9))
        self.sortie.setStyleSheet(
            f"QTextEdit {{ background: #0E1A1D; color: #CFDBD8;"
            f" border: 1px solid {C['line']}; border-radius: 4px; padding: 10px; }}")
        detail.addWidget(self.sortie, 1)
        corps.addWidget(droite, 1)

        conteneur = QWidget()
        conteneur.setLayout(corps)
        layout.addWidget(conteneur, 1)

        pied = QWidget()
        pied.setStyleSheet(f"background: {C['surfaceAlt']};"
                           f" border-top: 1px solid {C['line']};")
        bas = QHBoxLayout(pied)
        bas.setContentsMargins(22, 12, 22, 12)
        self.compteur = QLabel()
        self.compteur.setFont(mono_font(8))
        self.compteur.setStyleSheet(f"color: {C['slate']}; background: transparent;")
        bas.addWidget(self.compteur)
        bas.addStretch(1)
        fermer = QPushButton("Fermer")
        style_button(fermer, "default")
        fermer.clicked.connect(self.accept)
        bas.addWidget(fermer)
        layout.addWidget(pied)

        self._peupler()

    # ------------------------------------------------------------- garnissage

    def _peupler(self, motif: str = "") -> None:
        self.liste.clear()
        motif = motif.lower().strip()
        total = 0

        for domaine, description in DOMAINES.items():
            commandes = [c for c in self.registry.by_category().get(domaine, [])
                         if not motif
                         or motif in c.name
                         or motif in c.summary.lower()
                         or motif in domaine
                         or any(motif in a for a in c.aliases)]
            if not commandes:
                continue

            entete = QListWidgetItem(f"  {domaine.upper()}   ·   {description}")
            entete.setFlags(Qt.NoItemFlags)
            entete.setFont(mono_font(7, QFont.Bold))
            entete.setForeground(Qt.gray)
            self.liste.addItem(entete)

            for commande in commandes:
                item = QListWidgetItem(f"     {commande.name}")
                item.setFont(mono_font(10))
                item.setData(Qt.UserRole, commande.name)
                item.setToolTip(commande.summary)
                self.liste.addItem(item)
                total += 1

        self.compteur.setText(
            f"{total} commande(s) affichée(s) sur {len(self.registry)}")

    def _filtrer(self, motif: str) -> None:
        self._peupler(motif)

    def _selection(self, courant, precedent) -> None:
        if courant is None or not courant.data(Qt.UserRole):
            return
        commande = self.registry.resolve(courant.data(Qt.UserRole))
        if commande is None:
            return
        self.commande_courante = commande

        self.nom.setText(commande.name)
        self.resume.setText(commande.summary)
        lignes = [f"Syntaxe : {commande.usage}"]
        if commande.aliases:
            lignes.append(f"Alias   : {', '.join(commande.aliases)}")
        if commande.example:
            lignes.append(f"Exemple : {commande.example}")
        self.syntaxe.setText("\n".join(lignes))

        self.garde.setVisible(commande.destructive)
        if commande.destructive:
            self.garde.setText(
                "Commande destructive : elle exige --confirm dans les arguments, "
                "et son effet est irréversible.")

        self.arguments.clear()
        self.arguments.setEnabled(True)
        self.lancer.setEnabled(True)

    # -------------------------------------------------------------- exécution

    def _executer(self) -> None:
        if self.commande_courante is None:
            return
        import asyncio
        asyncio.ensure_future(self._executer_async())

    async def _executer_async(self) -> None:
        commande = self.commande_courante
        brut = self.arguments.text().strip()
        try:
            arguments = shlex.split(brut) if brut else []
        except ValueError:
            arguments = brut.split()

        self._ecrire(f"› {commande.name} {brut}".rstrip(), C["petrolSoft"])
        contexte = CommandContext(kernel=self.kernel, console=self.bridge,
                                  raw=f"{commande.name} {brut}")
        try:
            commande.check(arguments)
            resultat = await commande.execute(contexte, arguments)
        except CommandError as erreur:
            self._ecrire(str(erreur), C["danger"])
            return
        except Exception as erreur:      # une commande fautive ne doit rien casser
            self._ecrire(f"Erreur interne : {erreur}", C["danger"])
            return
        if resultat:
            self._ecrire(resultat)

    def _ecrire(self, texte: str, couleur: str = "#CFDBD8") -> None:
        from PyQt5.QtGui import QTextCursor

        protege = (texte.replace("&", "&amp;").replace("<", "&lt;")
                   .replace(">", "&gt;").replace("\n", "<br>")
                   .replace("  ", "&nbsp;&nbsp;"))
        self.sortie.append(
            f'<span style="color:{couleur}; white-space:pre">{protege}</span>')
        self.sortie.moveCursor(QTextCursor.End)


class DashboardDialog(QDialog):
    """
    Tableau de bord : sécurité, transferts, réseau et diagnostic.

    Ces informations n'étaient consultables que par commande. Elles sont
    pourtant celles qu'on regarde le plus souvent — et les seules qui
    permettent de comprendre pourquoi quelque chose ne fonctionne pas.
    """

    def __init__(self, kernel, parent=None) -> None:
        super().__init__(parent)
        self.kernel = kernel
        self.setWindowTitle("Tableau de bord")
        self.setMinimumSize(720, 620)

        layout = QVBoxLayout(self)
        layout.setContentsMargins(26, 22, 26, 20)
        layout.setSpacing(14)

        titre = QLabel("Tableau de bord")
        titre.setFont(ui_font(14, QFont.DemiBold))
        layout.addWidget(titre)

        self.contenu = QTextEdit()
        self.contenu.setReadOnly(True)
        self.contenu.setFont(mono_font(9))
        self.contenu.setStyleSheet(
            f"QTextEdit {{ background: {C['white']}; border: 1px solid "
            f"{C['line']}; border-radius: 4px; padding: 14px; }}")
        layout.addWidget(self.contenu, 1)

        boutons = QHBoxLayout()
        actualiser = QPushButton("Actualiser")
        style_button(actualiser, "default")
        actualiser.clicked.connect(self.rafraichir)
        boutons.addWidget(actualiser)
        boutons.addStretch(1)
        fermer = QPushButton("Fermer")
        style_button(fermer, "primary")
        fermer.clicked.connect(self.accept)
        boutons.addWidget(fermer)
        layout.addLayout(boutons)

        self.rafraichir()

    def rafraichir(self) -> None:
        etat = self.kernel.status()
        securite = self.kernel.security.snapshot()
        anonymat = etat.get("anonymat", {})
        acces = etat.get("accès", {})
        tor = etat.get("tor", {})
        transferts = self.kernel.transfers.all() if self.kernel.transfers else []

        def section(titre: str, lignes: list[str]) -> str:
            corps = "<br>".join(f"&nbsp;&nbsp;{l}" for l in lignes)
            return (f'<p style="color:{C["petrol"]}"><b>{titre}</b></p>'
                    f'<p style="color:{C["ink"]}">{corps}</p>')

        html = []
        html.append(section("Réseau", [
            f"Transport ......... {etat['transport']} ({etat['connexions']} connexion(s))",
            f"Annuaire DHT ...... {'amorcé' if etat['dht']['amorcé'] else ('en écoute' if etat['dht']['écoute'] else 'inactif')}",
            f"Stockage IPFS ..... {'disponible' if etat['ipfs'] else 'absent'}",
            f"Adresse publique .. {etat['public_ip'] or 'non déterminée'}",
            f"Correspondants .... {etat['pairs_actifs']} actifs sur {etat['pairs']}",
        ]))
        html.append(section("Sécurité", [
            f"Preuve de travail . difficulté {securite['pow_difficulty']}",
            f"Quota par pair .... {securite['rate_capacity']} jetons "
            f"({securite['peers_tracked']} pairs suivis)",
            f"Cache anti-rejeu .. {securite['replay_entries']} / {securite['replay_max']}",
            f"Bloqués / bannis .. {securite['blocked']} / {securite['banned']}",
            f"Messages acceptés . {securite['accepted']}",
            "Rejets ............ " + (", ".join(
                f"{code} {nombre}" for code, nombre in securite["rejections"].items())
                or "aucun"),
        ]))
        html.append(section("Anonymat", [
            f"Acheminement ...... {'actif' if anonymat.get('actif') else 'inactif'} "
            f"({anonymat.get('sauts', 0)} sauts)",
            f"Relais utilisables. {anonymat.get('relais_disponibles', 0)}",
            f"Politique de relais {anonymat.get('politique_relais', '—')}",
            f"Cellules relayées . {anonymat.get('cellules_relayées', 0)}",
            f"Tor ............... {'actif' if tor.get('actif') else 'inactif'}"
            + (f" — {tor.get('onion')}" if tor.get("onion") else ""),
        ]))
        cliquet = etat.get("cliquet", {})
        if cliquet:
            html.append(section("Confidentialité persistante", [
                f"Sessions à cliquet  {cliquet.get('sessions', 0)}",
                f"Départages          {cliquet.get('adoptées', 0)} "
                f"(initiations simultanées)",
                f"Échecs              {cliquet.get('échecs', 0)}",
                "Chaque message emploie une clé dérivée puis effacée :",
                "une clé d'identité compromise n'ouvre pas le passé.",
            ]))

        memoire = etat.get("mémoire", {})
        if memoire:
            html.append(section("Hygiène mémoire", [
                f"Image mémoire interdite  {'oui' if memoire.get('core') else 'NON'}",
                f"Zone d'échange évitée    {'oui' if memoire.get('verrou_global') else 'non'}",
                "Clés du cliquet effacées dès consommation.",
                "La phrase secrète n'est pas conservée après le démarrage.",
                "Les copies internes des bibliothèques restent hors de portée.",
            ]))

        html.append(section("Accès", [
            f"État .............. {'verrouillé' if acces.get('verrouillé') else 'ouvert'}",
            f"Second facteur .... {'actif' if acces.get('second_facteur') else 'inactif'}",
            f"Verrouillage auto . {acces.get('verrouillage_auto_s') or 'désactivé'}"
            + (" s" if acces.get("verrouillage_auto_s") else ""),
        ]))

        if transferts:
            lignes = []
            for transfert in transferts[:8]:
                sens = "reçu" if transfert.direction == "in" else "envoyé"
                lignes.append(f"{transfert.manifest.name[:28]:<28} {sens} · "
                              f"{transfert.state} {transfert.progress * 100:.0f} %")
            html.append(section("Transferts", lignes))

        self.contenu.setHtml("".join(html))
