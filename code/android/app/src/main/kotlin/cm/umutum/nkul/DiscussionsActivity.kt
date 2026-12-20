// NKUL pour Android — © Metsiem Éric Gabriel
package cm.umutum.nkul

import android.app.AlertDialog
import android.content.Intent
import android.graphics.drawable.GradientDrawable
import android.view.Gravity
import android.view.Menu
import android.view.MenuItem
import android.view.View
import android.view.ViewGroup
import android.widget.BaseAdapter
import android.widget.LinearLayout
import android.widget.ListView
import android.widget.TextView
import org.json.JSONObject

/**
 * Liste des discussions et des groupes. La pastille de couleur dit, comme sur
 * PC, où en est la confiance : vert vérifié, pétrole authentifié, ambre
 * découvert, gris hors ligne, rouge bloqué.
 */
class DiscussionsActivity : EcranNkul() {
    private var ongletGroupes = false
    private var ongletProche = false
    private lateinit var ongletP: TextView
    private var elements: List<JSONObject> = emptyList()
    private lateinit var liste: ListView
    private lateinit var vide: LinearLayout
    private lateinit var ongletD: TextView
    private lateinit var ongletG: TextView
    private lateinit var identite: TextView
    private val adaptateur = Adaptateur()
    /** Filtre par catégorie (Famille, Travail…) ; vide : tout. */
    private var categorie = ""
    private lateinit var filtres: android.widget.HorizontalScrollView
    private lateinit var rangeeFiltres: LinearLayout
    /** Invitations de groupe reçues, en attente du totem (onglet Groupes). */
    private lateinit var invitations: LinearLayout

    override fun construire() {
        title = "NKUL"   // reste le nom lu par les lecteurs d'écran
        // Dans la barre, le logo (le tambour) remplace le nom de l'application.
        actionBar?.apply {
            setDisplayShowTitleEnabled(false)
            setDisplayShowCustomEnabled(true)
            customView = android.widget.ImageView(this@DiscussionsActivity).apply {
                setImageResource(R.drawable.logo_barre)
                adjustViewBounds = true
                contentDescription = "NKUL"
                layoutParams = android.app.ActionBar.LayoutParams(WRAP, dp(34),
                    Gravity.START or Gravity.CENTER_VERTICAL)
            }
        }
        val racine = colonne()
        racine.setBackgroundColor(couleur(R.color.panneau))

        // Bandeau d'identité : votre nom et votre empreinte, toujours visibles
        identite = texte("", 13f, R.color.barre_texte, mono = true).apply {
            setBackgroundColor(couleur(R.color.petrole_profond))
            setPadding(dp(16), dp(8), dp(16), dp(10))
            setOnClickListener { startActivity(Intent(this@DiscussionsActivity, CarteActivity::class.java)) }
        }
        racine.ajouter(identite)

        val onglets = ligne(8).apply { setPadding(dp(12), dp(10), dp(12), dp(6)) }
        ongletD = onglet("Discussions") { ongletGroupes = false; ongletProche = false; rafraichir() }
        ongletG = onglet("Groupes") { ongletGroupes = true; ongletProche = false; rafraichir() }
        ongletP = onglet("À proximité") { ongletGroupes = false; ongletProche = true; rechercher(); rafraichir() }
        onglets.ajouter(ongletD, 0, WRAP, 1f).ajouter(ongletG, 0, WRAP, 1f).ajouter(ongletP, 0, WRAP, 1.2f)
        racine.ajouter(onglets)
        rangeeFiltres = ligne(8).apply { setPadding(dp(12), 0, dp(12), dp(6)) }
        filtres = android.widget.HorizontalScrollView(this).apply {
            isHorizontalScrollBarEnabled = false; visibility = View.GONE; addView(rangeeFiltres)
        }
        racine.ajouter(filtres)
        invitations = colonne(8).apply { setPadding(dp(12), 0, dp(12), dp(4)); visibility = View.GONE }
        racine.ajouter(invitations)

        liste = ListView(this).apply {
            adapter = adaptateur
            divider = null
            setPadding(dp(8), 0, dp(8), dp(8))
            clipToPadding = false
            setOnItemClickListener { _, _, pos, _ -> ouvrir(elements[pos]) }
            setOnItemLongClickListener { _, _, pos, _ -> menuElement(elements[pos]); true }
        }
        vide = colonne(12, 24).apply { gravity = Gravity.CENTER; visibility = View.GONE }
        racine.ajouter(liste, MATCH, 0, 1f).ajouter(vide, MATCH, 0, 1f)
        setContentView(racine)
        MiseAJour.verifierSiDu(this)
    }

    /** Retour depuis la liste : NKUL passe derrière (il continue de recevoir) et se verrouille. */
    @Deprecated("API de l'Activity du cadre Android")
    override fun onBackPressed() {
        Noyau.verrouillerEcran(this)
        moveTaskToBack(true)
    }

    private fun onglet(t: String, action: () -> Unit) = texte(t, 15f, gras = true).apply {
        gravity = Gravity.CENTER
        setPadding(0, dp(9), 0, dp(9))
        setOnClickListener { action() }
    }

    override fun rafraichir() {
        ongletD.background = if (!ongletGroupes && !ongletProche) fond(R.color.petrole_doux, 20) else null
        ongletG.background = if (ongletGroupes) fond(R.color.petrole_doux, 20) else null
        ongletP.background = if (ongletProche) fond(R.color.petrole_doux, 20) else null
        invalidateOptionsMenu()
        Noyau.async("moi") { r ->
            if (r.ok()) identite.text = "${r.optString("nom")}  ·  ${r.optString("empreinte")}"
        }
        val (fonction, cle) = when {
            ongletProche -> "proximite" to "noeuds"
            ongletGroupes -> "groupes" to "groupes"
            else -> "contacts" to "contacts"
        }
        Noyau.async("silence") { r -> if (r.ok()) Noyau.silence = r.optBoolean("actif") }
        if (ongletGroupes) majInvitations() else invitations.visibility = View.GONE
        Noyau.async(fonction) { r ->
            if (!r.ok()) { bulle(r.erreur()); return@async }
            val tous = (r.optJSONArray(cle) ?: org.json.JSONArray()).objets()
            val discussions = !ongletGroupes && !ongletProche
            val cats = if (discussions) tous.map { it.optString("categorie") }.filter { it.isNotEmpty() }.distinct().sorted() else emptyList()
            if (categorie.isNotEmpty() && categorie !in cats) categorie = ""
            majFiltres(cats)
            elements = if (discussions && categorie.isNotEmpty()) tous.filter { it.optString("categorie") == categorie } else tous
            adaptateur.notifyDataSetChanged()
            montrerVide(elements.isEmpty())
        }
    }

    /** Pastilles de catégories, s'il y en a : Tous · Famille · Travail… */
    private fun majFiltres(cats: List<String>) {
        filtres.visibility = if (cats.isEmpty()) View.GONE else View.VISIBLE
        rangeeFiltres.removeAllViews()
        for (c in listOf("") + cats) {
            val actif = c == categorie
            rangeeFiltres.addView(texte(if (c.isEmpty()) tr("Tous") else c, 13.5f, if (actif) R.color.blanc else R.color.accent_texte, gras = actif, brut = true).apply {
                background = if (actif) fond(R.color.petrole, 14) else fond(R.color.surface, 14, R.color.ligne)
                setPadding(dp(14), dp(6), dp(14), dp(6))
                setOnClickListener { categorie = c; rafraichir() }
            })
        }
    }

    /** Annonce immédiate sur le réseau local (et Bluetooth s'il est actif), puis nouvelle lecture. */
    private fun rechercher() {
        bulle("Recherche des nœuds NKUL…")
        Noyau.async("rechercher") {
            android.os.Handler(mainLooper).postDelayed({ if (!isFinishing) rafraichir() }, 6000)
        }
    }

    private fun montrerVide(oui: Boolean) {
        liste.visibility = if (oui) View.GONE else View.VISIBLE
        vide.visibility = if (oui) View.VISIBLE else View.GONE
        vide.removeAllViews()
        if (!oui) return
        if (ongletProche) {
            vide.ajouter(titre("Aucun nœud NKUL à portée").apply { gravity = Gravity.CENTER })
            vide.ajouter(sousTitre("NKUL écoute le réseau en permanence. Un appareil NKUL apparaît ici " +
                "s'il est sur le même Wi-Fi que vous (ou le même point d'accès), ou à portée Bluetooth " +
                "quand le Bluetooth est activé dans les Réglages. Certains réseaux publics isolent les " +
                "appareils entre eux : l'ajout par la carte marche toujours.").apply { gravity = Gravity.CENTER })
            vide.ajouter(bouton("Ajouter par la carte", principal = false) { startActivity(Intent(this, AjoutActivity::class.java)) })
            return
        }
        if (ongletGroupes) {
            vide.ajouter(titre("Aucun groupe").apply { gravity = Gravity.CENTER })
            vide.ajouter(sousTitre("Un groupe réunit des correspondants autour d'un totem, un mot de passe " +
                "partagé de vive voix.").apply { gravity = Gravity.CENTER })
            vide.ajouter(bouton("Créer un groupe") { creerGroupe() })
            vide.ajouter(bouton("Rejoindre un groupe", principal = false) { rejoindreGroupe() })
        } else {
            vide.ajouter(titre("Aucun correspondant").apply { gravity = Gravity.CENTER })
            vide.ajouter(sousTitre("Ajoutez quelqu'un en scannant le code QR de sa carte NKUL, " +
                "ou montrez-lui la vôtre.").apply { gravity = Gravity.CENTER })
            vide.ajouter(bouton("Ajouter un correspondant") { startActivity(Intent(this, AjoutActivity::class.java)) })
            vide.ajouter(bouton("Montrer ma carte", principal = false) { startActivity(Intent(this, CarteActivity::class.java)) })
        }
    }

    private fun majInvitations() {
        Noyau.async("invitations") { r ->
            val l = (r.optJSONArray("invitations") ?: org.json.JSONArray()).objets()
            invitations.removeAllViews()
            invitations.visibility = if (l.isEmpty() || !ongletGroupes) View.GONE else View.VISIBLE
            for (i in l) {
                val carte = colonne(4).apply {
                    background = fond(R.color.petrole_doux, 12)
                    setPadding(dp(14), dp(10), dp(14), dp(10))
                }
                carte.ajouter(texte(tr("Invitation au groupe") + " « ${i.optString("nom")} »" +
                    (i.optString("fondateur").takeIf { it.isNotEmpty() }?.let { " — " + tr("fondé par") + " $it" } ?: ""),
                    14.5f, gras = true, brut = true))
                carte.ajouter(sousTitre("Il vous faut le totem, transmis de vive voix par un membre."))
                carte.ajouter(bouton("Saisir le totem") { saisirTotem(i.optString("group_id"), i.optString("nom")) })
                invitations.ajouter(carte)
            }
        }
    }

    private fun saisirTotem(gid: String, nom: String) {
        demanderTexte(tr("Rejoindre") + " « $nom »", "Totem") { totem ->
            Noyau.async("rejoindre", gid, totem.trim()) { r ->
                bulle(if (r.ok()) tr("Groupe rejoint :") + " $nom" else r.erreur())
                rafraichir()
            }
        }
    }

    override fun evenement(ev: JSONObject) {
        val t = ev.optString("type")
        if (t == "group.invited") {
            // Comme sur PC : on propose aussitôt de saisir le totem.
            Noyau.async("invitations") { r ->
                val i = (r.optJSONArray("invitations") ?: org.json.JSONArray()).objets().lastOrNull() ?: return@async
                confirmer("Invitation", tr("Invitation au groupe") + " « ${i.optString("nom")} ». " +
                    tr("Pour le rejoindre, il vous faut le totem, transmis de vive voix. Le saisir maintenant ?"), "Saisir le totem") {
                    saisirTotem(i.optString("group_id"), i.optString("nom"))
                }
            }
        }
        if (t.startsWith("message.") || t.startsWith("peer.") || t.startsWith("group.") ||
            t == "conversation.ephemere" || t == "messages.expires") bientot()
    }

    private fun ouvrir(e: JSONObject) {
        val i = Intent(this, ConversationActivity::class.java)
        if (e.has("group_id")) i.putExtra("group_id", e.optString("group_id")).putExtra("nom", e.optString("nom"))
        else i.putExtra("peer_id", e.optString("peer_id"))
        startActivity(i)
    }

    private fun menuElement(e: JSONObject) {
        if (e.has("group_id")) {
            startActivity(Intent(this, GroupeActivity::class.java).putExtra("group_id", e.optString("group_id")))
            return
        }
        if (e.has("source")) return
        val pid = e.optString("peer_id")
        val bloque = e.optBoolean("bloque")
        val lien = e.optString("lien")
        val choix = listOf("Vérifier l'identité", "Renommer", "Ranger dans une catégorie…", "Archiver",
            if (bloque) "Débloquer" else "Bloquer", "Supprimer") +
            (if (lien == "joignable") listOf("Authentifier") else emptyList()) +
            (if (lien == "connecté" || lien == "authentifié") listOf("Fermer la session") else emptyList())
        AlertDialog.Builder(this).setTitle(e.optString("nom")).setItems(choix.map { tr(it) }.toTypedArray()) { _, n ->
            when (choix[n]) {
                "Authentifier" -> { Noyau.async("authentifier", pid) { r ->
                    bulle(if (r.ok()) tr("Authentification engagée avec") + " ${e.optString("nom")} (${r.optString("adresse")})." else r.erreur())
                }; return@setItems }
                "Fermer la session" -> { Noyau.async("fermer_session", pid) { rafraichir() }; return@setItems }
            }
            when (n) {
                0 -> startActivity(Intent(this, VerificationActivity::class.java).putExtra("peer_id", pid))
                1 -> demanderTexte("Renommer", "Nom", e.optString("nom")) { nom ->
                    Noyau.async("renommer", pid, nom) { rafraichir() }
                }
                2 -> rangerDans(pid, e.optString("categorie"))
                3 -> Noyau.async("archiver", pid) { r ->
                    bulle(if (r.ok()) tr("Archivé : retrouvez-le dans Archives et corbeille.") else r.erreur()); rafraichir()
                }
                4 -> Noyau.async("bloquer", pid, !bloque) { rafraichir() }
                5 -> confirmer(tr("Supprimer") + " ${e.optString("nom")} ?",
                    "La conversation part à la corbeille ; le correspondant n'est pas prévenu.", "Supprimer") {
                    Noyau.async("supprimer", pid, "corbeille") { r -> if (!r.ok()) bulle(r.erreur()); rafraichir() }
                }
            }
        }.show()
    }

    /** Catégorie : une existante, une nouvelle, ou aucune. */
    private fun rangerDans(pid: String, actuelle: String) {
        Noyau.async("categories") { r ->
            val cats = (r.optJSONArray("categories") ?: org.json.JSONArray()).let { a -> (0 until a.length()).map { a.getString(it) } }
            val choix = cats + listOf(tr("Nouvelle catégorie…"), tr("Aucune catégorie"))
            AlertDialog.Builder(this).setTitle(tr("Catégorie") + if (actuelle.isNotEmpty()) " ($actuelle)" else "")
                .setItems(choix.toTypedArray()) { _, n ->
                    when {
                        n < cats.size -> Noyau.async("ranger", pid, cats[n]) { rafraichir() }
                        n == cats.size -> demanderTexte("Nouvelle catégorie", "Famille, Travail, Église…") { c ->
                            if (c.isNotBlank()) Noyau.async("ranger", pid, c.trim()) { rafraichir() }
                        }
                        else -> Noyau.async("ranger", pid, "") { rafraichir() }
                    }
                }.show()
        }
    }

    private fun creerGroupe() {
        val nom = champ("Nom du groupe")
        val totem = champ("Totem", mono = true)
        Noyau.async("engendrer_totem") { r -> totem.setText(r.optString("totem")) }
        val cadre = colonne(10, 20).ajouter(nom).ajouter(totem)
            .ajouter(sousTitre("Le totem chiffre le groupe. Transmettez-le de vive voix, jamais par écrit."))
        AlertDialog.Builder(this).setTitle(tr("Nouveau groupe")).setView(cadre)
            .setPositiveButton(tr("Créer")) { _, _ ->
                Noyau.async("creer_groupe", nom.text.toString().trim(), totem.text.toString().trim()) { r ->
                    bulle(if (r.ok()) "Groupe créé." else r.erreur())
                    ongletGroupes = true
                    rafraichir()
                }
            }.setNegativeButton(tr("Annuler"), null).show()
    }

    private fun rejoindreGroupe() {
        val nom = champ("Nom ou identifiant du groupe")
        val totem = champ("Totem", mono = true)
        val cadre = colonne(10, 20).ajouter(nom).ajouter(totem)
        AlertDialog.Builder(this).setTitle(tr("Rejoindre un groupe")).setView(cadre)
            .setPositiveButton(tr("Rejoindre")) { _, _ ->
                Noyau.async("rejoindre", nom.text.toString().trim(), totem.text.toString().trim()) { r ->
                    bulle(if (r.ok()) "Groupe rejoint." else r.erreur())
                    ongletGroupes = true
                    rafraichir()
                }
            }.setNegativeButton(tr("Annuler"), null).show()
    }

    override fun onCreateOptionsMenu(menu: Menu): Boolean {
        if (ongletProche) menu.add(0, 8, 0, "Rechercher les nœuds NKUL").setIcon(R.drawable.ic_rechercher)
            .setShowAsAction(MenuItem.SHOW_AS_ACTION_ALWAYS)
        menu.add(0, 1, 0, "Ajouter un correspondant").setIcon(R.drawable.ic_ajouter)
            .setShowAsAction(MenuItem.SHOW_AS_ACTION_ALWAYS)
        menu.add(0, 10, 1, "Rechercher dans les messages")
        menu.add(0, 9, 1, "Appels")
        menu.add(0, 2, 1, "Ma carte")
        menu.add(0, 3, 2, "Nouveau groupe")
        menu.add(0, 4, 3, "Rejoindre un groupe")
        menu.add(0, 11, 3, "Archives et corbeille")
        menu.add(0, 12, 3, "Transferts")
        menu.add(0, 13, 3, "Partages par lien")
        menu.add(0, 14, 3, "Wi-Fi sans routeur")
        menu.add(0, 15, 3, "Ne pas déranger").setCheckable(true).setChecked(Noyau.silence)
        menu.add(0, 5, 4, "Console")
        menu.add(0, 6, 5, "Réglages")
        menu.add(0, 7, 6, "Diagnostic")
        return true
    }

    override fun onOptionsItemSelected(item: MenuItem): Boolean {
        when (item.itemId) {
            1 -> startActivity(Intent(this, AjoutActivity::class.java))
            8 -> rechercher()
            9 -> startActivity(Intent(this, AppelsActivity::class.java))
            2 -> startActivity(Intent(this, CarteActivity::class.java))
            3 -> creerGroupe()
            4 -> rejoindreGroupe()
            5 -> startActivity(Intent(this, ConsoleActivity::class.java))
            6 -> startActivity(Intent(this, ReglagesActivity::class.java))
            7 -> startActivity(Intent(this, DiagnosticActivity::class.java))
            10 -> startActivity(Intent(this, RechercheActivity::class.java))
            11 -> startActivity(Intent(this, RangementActivity::class.java))
            12 -> startActivity(Intent(this, TransfertsActivity::class.java))
            13 -> startActivity(Intent(this, PartagesActivity::class.java))
            14 -> startActivity(Intent(this, WifiLocalActivity::class.java))
            15 -> Noyau.async("silence", !Noyau.silence) { r ->
                Noyau.silence = r.optBoolean("actif")
                bulle(if (Noyau.silence) "Ne pas déranger : activé." else "Ne pas déranger : désactivé.")
                invalidateOptionsMenu()
            }
            else -> return super.onOptionsItemSelected(item)
        }
        return true
    }

    /** Une ligne de la liste : pastille, nom, dernier message, non-lus. */
    private inner class Adaptateur : BaseAdapter() {
        override fun getCount() = elements.size
        override fun getItem(p: Int) = elements[p]
        override fun getItemId(p: Int) = p.toLong()

        override fun getView(p: Int, recyclee: View?, parent: ViewGroup?): View {
            val e = elements[p]
            val ctx = this@DiscussionsActivity
            val ligneV = ctx.ligne(12).apply {
                setPadding(dp(14), dp(12), dp(14), dp(12))
                background = fond(R.color.surface, 12)
            }
            val groupe = e.has("group_id")
            val pastille = View(ctx).apply {
                background = GradientDrawable().apply {
                    shape = GradientDrawable.OVAL
                    setColor(couleur(if (groupe) R.color.petrole else etatCouleur(e.optString("etat"))))
                }
            }
            ligneV.addView(pastille, LinearLayout.LayoutParams(dp(12), dp(12)))

            val milieu = ctx.colonne(2)
            val dernier = e.optJSONObject("dernier")
            milieu.ajouter(ctx.texte(e.optString("nom"), 16f, gras = true, brut = true).apply { maxLines = 1 })
            val apercu = when {
                dernier != null && !e.has("source") -> (if (dernier.optBoolean("sortant")) tr("Vous") + " : " else "") + dernier.optString("texte")
                groupe -> "${e.optInt("membres")} membre(s)"
                e.has("source") -> "${e.optString("source")} · ${etatLibelle(e)}"
                else -> etatLibelle(e)
            }
            val cat = e.optString("categorie")
            milieu.ajouter(ctx.texte((if (cat.isNotEmpty() && categorie.isEmpty()) "[$cat] " else "") + apercu, 13.5f, R.color.ardoise,
                brut = dernier != null).apply { maxLines = 1 })
            ligneV.ajouter(milieu, 0, WRAP, 1f)

            val droite = ctx.colonne(4).apply { gravity = Gravity.END }
            if (dernier != null) droite.ajouter(ctx.texte(heure(dernier.optDouble("heure")), 12f, R.color.discret), WRAP)
            val nonLus = e.optInt("non_lus")
            if (nonLus > 0) droite.ajouter(ctx.texte(nonLus.toString(), 12f, R.color.blanc, gras = true).apply {
                background = fond(R.color.petrole, 10)
                setPadding(dp(7), dp(1), dp(7), dp(1))
            }, WRAP)
            ligneV.ajouter(droite, WRAP)

            return LinearLayout(ctx).apply {
                setPadding(0, dp(3), 0, dp(3))
                addView(ligneV, LinearLayout.LayoutParams(MATCH, WRAP))
            }
        }
    }
}
