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
        # Sélecteur obligatoire : sans lui, la bordure se propage à chaque
        # étiquette de l'en-tête, soulignée d'un trait parasite.
        entete.setObjectName("EnteteDialogue")
        entete.setStyleSheet(f"#EnteteDialogue {{ background: {C['surface']};"
                             f" border-bottom: 1px solid {C['line']}; }}")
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
        self.nom.setStyleSheet(f"color: {C['accentText']};")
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
        pied.setObjectName("PiedDialogue")
        pied.setStyleSheet(f"#PiedDialogue {{ background: {C['surfaceAlt']};"
                           f" border-top: 1px solid {C['line']}; }}")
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

    # Feux : la couleur n'est jamais seule — un pictogramme et un mot l'accompagnent.
    FEUX = {"ok": ("✓", "verified", "Tout va bien"), "attention": ("⚠", "pending", "À regarder"),
            "alerte": ("✖", "danger", "À corriger"), "neutre": ("○", "slate", "Information")}

    def __init__(self, kernel, parent=None) -> None:
        super().__init__(parent)
        self.kernel = kernel
        self.setWindowTitle("Tableau de bord")
        self.setMinimumSize(420, 420)
        self.resize(820, 660)

        layout = QVBoxLayout(self)
        layout.setContentsMargins(22, 18, 22, 16)
        layout.setSpacing(10)

        titre = QLabel("Tableau de bord")
        titre.setFont(ui_font(14, QFont.DemiBold))
        layout.addWidget(titre)
        # Rapport 17.10 : « pas facilement exploitable pour un néophyte ». Chaque
        # carte répond à une question simple, dit si tout va bien, et quoi faire
        # sinon. Les chiffres bruts restent à un clic, pour qui les veut.
        self.resume = QLabel()
        self.resume.setWordWrap(True)
        self.resume.setFont(ui_font(10))
        layout.addWidget(self.resume)

        from PyQt5.QtWidgets import QGridLayout, QScrollArea
        zone = QScrollArea()
        zone.setWidgetResizable(True)
        zone.setFrameShape(QFrame.NoFrame)
        porteur = QWidget()
        self.grille = QGridLayout(porteur)
        self.grille.setSpacing(10)
        self.grille.setContentsMargins(0, 0, 0, 0)
        zone.setWidget(porteur)
        layout.addWidget(zone, 1)

        self.contenu = QTextEdit()                 # détails techniques (experts)
        self.contenu.setReadOnly(True)
        self.contenu.setFont(mono_font(9))
        self.contenu.setStyleSheet(
            f"QTextEdit {{ background: {C['field']}; border: 1px solid "
            f"{C['line']}; border-radius: 4px; padding: 14px; }}")
        self.contenu.setVisible(False)
        layout.addWidget(self.contenu, 1)

        boutons = QHBoxLayout()
        actualiser = QPushButton("Actualiser")
        style_button(actualiser, "default")
        actualiser.clicked.connect(self.rafraichir)
        boutons.addWidget(actualiser)
        self.bouton_details = QPushButton("Détails techniques")
        self.bouton_details.setCheckable(True)
        style_button(self.bouton_details, "quiet")
        self.bouton_details.toggled.connect(self._basculer_details)
        boutons.addWidget(self.bouton_details)
        boutons.addStretch(1)
        fermer = QPushButton("Fermer")
        style_button(fermer, "primary")
        fermer.clicked.connect(self.accept)
        boutons.addWidget(fermer)
        layout.addLayout(boutons)

        self.cartes: list[dict] = []
        self.rafraichir()

    def _basculer_details(self, actif: bool) -> None:
        self.contenu.setVisible(actif)
        self.grille.parentWidget().parentWidget().parentWidget().setVisible(not actif)
        self.bouton_details.setText("Vue simple" if actif else "Détails techniques")

    def _carte(self, rang: int, colonne: int, carte: dict) -> None:
        picto, couleur, mot = self.FEUX[carte["feu"]]
        cadre = QFrame()
        cadre.setObjectName("Carte")
        cadre.setStyleSheet(
            f"#Carte {{ background: {C['surface']}; border: 1px solid {C['line']};"
            f" border-left: 5px solid {C[couleur]}; border-radius: 6px; }}")
        mise = QVBoxLayout(cadre)
        mise.setContentsMargins(14, 10, 12, 10)
        mise.setSpacing(4)
        tete = QLabel(f"{picto}  {carte['question']}")
        tete.setFont(ui_font(10, QFont.DemiBold))
        tete.setStyleSheet(f"color: {C['ink']}; border: none;")
        tete.setWordWrap(True)
        mise.addWidget(tete)
        reponse = QLabel(carte["reponse"])
        reponse.setFont(ui_font(11, QFont.DemiBold))
        reponse.setStyleSheet(f"color: {C[couleur] if carte['feu'] != 'neutre' else C['ink']};"
                              " border: none;")
        reponse.setWordWrap(True)
        mise.addWidget(reponse)
        explication = QLabel(carte["explication"])
        explication.setWordWrap(True)
        explication.setStyleSheet(f"color: {C['slate']}; border: none;")
        mise.addWidget(explication)
        if carte.get("conseil"):
            conseil = QLabel("→ " + carte["conseil"])
            conseil.setWordWrap(True)
            conseil.setStyleSheet(f"color: {C['accentText']}; border: none;")
            mise.addWidget(conseil)
        cadre.setAccessibleName(f"{mot} : {carte['question']} {carte['reponse']}")
        self.grille.addWidget(cadre, rang, colonne)

    def _cartes(self) -> list[dict]:
        """Les questions qu'un débutant se pose, et leur réponse en clair."""
        k = self.kernel
        etat = k.status()
        securite = k.security.snapshot()
        acces = etat.get("accès", {})
        anonymat = etat.get("anonymat", {})
        tor = etat.get("tor", {})
        cartes = []

        en_ligne, total = etat.get("pairs_actifs", 0), etat.get("pairs", 0)
        if not total:
            cartes.append({"feu": "neutre", "question": "Suis-je relié à quelqu'un ?",
                           "reponse": "Pas encore de correspondant",
                           "explication": "NKUL fonctionne sans serveur : il faut d'abord "
                                          "ajouter des correspondants.",
                           "conseil": "« Chercher » trouve ceux de votre réseau local ; "
                                      "« Ajouter » accepte un identifiant ou une carte."})
        elif en_ligne:
            cartes.append({"feu": "ok", "question": "Suis-je relié à quelqu'un ?",
                           "reponse": f"Oui — {en_ligne} correspondant(s) en ligne sur {total}",
                           "explication": "Vos messages partent tout de suite. Pour les "
                                          "autres, ils attendent leur retour (7 jours)."})
        else:
            cartes.append({"feu": "attention", "question": "Suis-je relié à quelqu'un ?",
                           "reponse": f"Aucun de vos {total} correspondants n'est en ligne",
                           "explication": "Vos messages sont gardés et partiront à leur retour.",
                           "conseil": "Vérifiez votre connexion Internet, ou essayez « Chercher »."})

        relais = k.etat_relais() if getattr(k, "client_relais", None) else {}
        if relais.get("cachee"):
            cartes.append({"feu": "ok", "question": "Mon adresse Internet est-elle cachée ?",
                           "reponse": f"Oui, derrière {relais.get('relais') or 'un relais'}",
                           "explication": "Vos correspondants voient l'adresse du relais, "
                                          "jamais la vôtre — même pendant un appel."})
        elif relais.get("demande"):
            cartes.append({"feu": "attention", "question": "Mon adresse Internet est-elle cachée ?",
                           "reponse": "Pas pour l'instant",
                           "explication": "Aucun relais n'a encore accepté : vos correspondants "
                                          "peuvent voir votre adresse.",
                           "conseil": "Un correspondant de confiance en ligne, ou un serveur "
                                      "relais (Réglages › Réseau), règle cela."})
        else:
            cartes.append({"feu": "neutre", "question": "Mon adresse Internet est-elle cachée ?",
                           "reponse": "Non (choix des réglages)",
                           "explication": "Vos correspondants voient votre adresse réseau."})

        cliquet = etat.get("cliquet", {})
        echecs = cliquet.get("échecs", 0)
        cartes.append({"feu": "attention" if echecs else "ok",
                       "question": "Mes messages sont-ils protégés ?",
                       "reponse": "Oui, chiffrés de bout en bout" + (
                           f" — {echecs} message(s) illisible(s) resynchronisé(s)" if echecs else ""),
                       "explication": "Chaque message a sa propre clé, effacée après usage : "
                                      "même une clé volée n'ouvre pas le passé.",
                       **({"conseil": "Si un correspondant a été supprimé puis rajouté, c'est "
                                      "normal : NKUL resynchronise de lui-même."} if echecs else {})})

        bannis = securite.get("banned", 0)
        graves = sum(n for code, n in securite.get("rejections", {}).items()
                     if code in ("BAD_SIGNATURE", "REPLAY", "POW_INVALID", "DECRYPT_FAIL"))
        if bannis:
            cartes.append({"feu": "alerte", "question": "Quelqu'un essaie-t-il de m'embêter ?",
                           "reponse": f"{bannis} correspondant(s) mis à l'écart",
                           "explication": "Leurs messages étaient illisibles ou suspects : NKUL "
                                          "les ignore pendant cette session.",
                           "conseil": "Si c'est un proche, reconnectez-vous à lui : la mise à "
                                      "l'écart est levée."})
        elif graves:
            cartes.append({"feu": "attention", "question": "Quelqu'un essaie-t-il de m'embêter ?",
                           "reponse": f"{graves} trame(s) suspecte(s) écartée(s)",
                           "explication": "Signatures fausses, répétitions ou messages illisibles : "
                                          "NKUL les a refusés sans les ouvrir.",
                           "conseil": "Outils › Journal des accès en dit plus."})
        else:
            cartes.append({"feu": "ok", "question": "Quelqu'un essaie-t-il de m'embêter ?",
                           "reponse": "Rien de suspect",
                           "explication": f"{securite.get('accepted', 0)} trame(s) acceptée(s), "
                                          "toutes signées et vérifiées."})

        ecart = getattr(k, "_ecart_config", None)
        if ecart:
            cartes.append({"feu": "alerte", "question": "Mes réglages ont-ils été trafiqués ?",
                           "reponse": f"config.json modifié hors de NKUL ({len(ecart['changements'])})",
                           "explication": "Les réglages sensibles modifiés sont ignorés tant que "
                                          "vous n'avez pas décidé.",
                           "conseil": "Redémarrez NKUL pour voir la liste et choisir."})
        else:
            cartes.append({"feu": "ok", "question": "Mes réglages ont-ils été trafiqués ?",
                           "reponse": "Non",
                           "explication": "config.json est conforme à la copie témoin rangée "
                                          "dans la base chiffrée."})

        double = acces.get("second_facteur")
        auto = acces.get("verrouillage_auto_s")
        cartes.append({"feu": "ok" if (double and auto) else "attention" if not auto else "neutre",
                       "question": "Quelqu'un peut-il ouvrir NKUL à ma place ?",
                       "reponse": ("Verrouillage auto après "
                                   f"{int(auto) // 60} min" if auto else "Pas de verrouillage auto")
                                  + (" · second facteur actif" if double else ""),
                       "explication": "La phrase secrète protège tout ; le verrouillage referme "
                                      "NKUL quand vous vous absentez.",
                       **({} if (double and auto) else
                          {"conseil": "Réglages › Sécurité : verrouillage automatique et "
                                      "second facteur (application d'authentification)."})})

        anonyme = anonymat.get("actif") or tor.get("actif")
        cartes.append({"feu": "ok" if anonyme else "neutre",
                       "question": "Peut-on savoir avec qui je parle ?",
                       "reponse": ("Non : routage anonyme actif" if anonymat.get("actif")
                                   else "Non : Tor actif" if tor.get("actif")
                                   else "Le contenu est secret, pas les échanges"),
                       "explication": ("Vos messages font plusieurs détours avant d'arriver."
                                       if anonyme else
                                       "Un observateur du réseau voit que deux machines se parlent, "
                                       "sans pouvoir lire."),
                       **({} if anonyme else {"conseil": "Réglages › Anonymat, si vous en avez besoin."})})

        transferts = [t for t in (k.transfers.all() if k.transfers else [])
                      if t.state in ("accepté", "offert")]
        if transferts:
            cartes.append({"feu": "neutre", "question": "Des fichiers sont-ils en route ?",
                           "reponse": f"{len(transferts)} transfert(s) en cours",
                           "explication": ", ".join(t.manifest.name[:24] for t in transferts[:3])})
        return cartes

    def rafraichir(self) -> None:
        while self.grille.count():
            element = self.grille.takeAt(0)
            if element.widget() is not None:
                element.widget().deleteLater()
        try:
            self.cartes = self._cartes()
        except Exception as exc:                   # un état partiel ne doit pas tout masquer
            from ...core import erreurs
            erreurs.signaler("tableau de bord", exc)
            self.cartes = []
        colonnes = 2
        for i, carte in enumerate(self.cartes):
            self._carte(i // colonnes, i % colonnes, carte)
        alertes = sum(1 for c in self.cartes if c["feu"] == "alerte")
        attentions = sum(1 for c in self.cartes if c["feu"] == "attention")
        if alertes:
            self.resume.setText(f"✖  {alertes} point(s) à corriger, {attentions} à regarder.")
            self.resume.setStyleSheet(f"color: {C['danger']};")
        elif attentions:
            self.resume.setText(f"⚠  Tout fonctionne ; {attentions} point(s) méritent un coup d'œil.")
            self.resume.setStyleSheet(f"color: {C['pending']};")
        else:
            self.resume.setText("✓  Tout va bien.")
            self.resume.setStyleSheet(f"color: {C['verified']};")
        self._details_techniques()

    def _details_techniques(self) -> None:
        etat = self.kernel.status()
        securite = self.kernel.security.snapshot()
        anonymat = etat.get("anonymat", {})
        acces = etat.get("accès", {})
        tor = etat.get("tor", {})
        transferts = self.kernel.transfers.all() if self.kernel.transfers else []

        def section(titre: str, lignes: list[str]) -> str:
            corps = "<br>".join(f"&nbsp;&nbsp;{l}" for l in lignes)
            return (f'<p style="color:{C["accentText"]}"><b>{titre}</b></p>'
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
