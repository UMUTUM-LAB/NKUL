// NKUL pour Android — Auteur : Metsiem Éric Gabriel
package cm.umutum.nkul

import android.content.ClipData
import android.content.ClipboardManager
import android.content.Intent
import android.net.Uri
import android.provider.OpenableColumns
import android.view.Gravity
import android.view.View
import android.view.ViewGroup
import android.widget.BaseAdapter
import android.widget.LinearLayout
import android.widget.ListView
import android.widget.TextView
import org.json.JSONArray
import org.json.JSONObject
import java.io.File

/* Écrans d'outils : sauvegarde, recherche, rangement, transferts, partages, groupe. */

/** Copie un document choisi par l'utilisateur dans le cache, sous son nom. */
fun android.app.Activity.copierDansCache(uri: Uri, dossier: String): File? = runCatching {
    var nom = "fichier"
    contentResolver.query(uri, arrayOf(OpenableColumns.DISPLAY_NAME), null, null, null)?.use {
        if (it.moveToFirst()) nom = it.getString(0) ?: nom
    }
    val d = File(cacheDir, "$dossier/" + System.nanoTime()).apply { mkdirs() }
    val f = File(d, nom.replace("/", "_"))
    contentResolver.openInputStream(uri)!!.use { i -> f.outputStream().use { i.copyTo(it) } }
    f
}.getOrNull()

/** « Invitation remise à X » ou « en attente : Y (partira à son retour) ». */
fun bilanInvitation(r: JSONObject): String {
    val remises = r.optJSONArray("remises")?.let { a -> (0 until a.length()).map { a.getString(it) } } ?: emptyList()
    val attente = r.optJSONArray("en_attente")?.let { a -> (0 until a.length()).map { a.getString(it) } } ?: emptyList()
    return listOfNotNull(
        remises.takeIf { it.isNotEmpty() }?.let { tr("Invitation remise à") + " " + it.joinToString(", ") + ". " + tr("Donnez-lui le totem de vive voix.") },
        attente.takeIf { it.isNotEmpty() }?.let { tr("Hors ligne :") + " " + it.joinToString(", ") + " — " + tr("l'invitation partira à son retour.") }
    ).joinToString("\n").ifEmpty { tr("Personne à inviter.") }
}

fun tailleLibelle(o: Long): String = when {
    o < 1024 -> "$o o"
    o < 1024 * 1024 -> "${o / 1024} Ko"
    o < 1024L * 1024 * 1024 -> String.format(java.util.Locale.FRANCE, "%.1f Mo", o / 1048576.0)
    else -> String.format(java.util.Locale.FRANCE, "%.2f Go", o / 1073741824.0)
}

/** Une liste simple : chaque élément devient une vue. */
class ListeSimple(private val vue: (JSONObject) -> View) : BaseAdapter() {
    var elements: List<JSONObject> = emptyList()
        set(v) { field = v; notifyDataSetChanged() }
    override fun getCount() = elements.size
    override fun getItem(p: Int) = elements[p]
    override fun getItemId(p: Int) = p.toLong()
    override fun getView(p: Int, recyclee: View?, parent: ViewGroup?): View = vue(elements[p])
}

fun android.content.Context.carteLigne(titreTexte: String, detail: String, brut: Boolean = true): LinearLayout =
    colonne(2).apply {
        background = fond(R.color.surface, 12, R.color.ligne)
        setPadding(dp(14), dp(10), dp(14), dp(10))
        ajouter(texte(titreTexte, 15.5f, gras = true, brut = brut).apply { maxLines = 2 })
        if (detail.isNotEmpty()) ajouter(texte(detail, 13f, R.color.ardoise, brut = brut).apply { maxLines = 4 })
    }

private fun espace(v: View): View = LinearLayout(v.context).apply {
    setPadding(0, v.context.dp(4), 0, v.context.dp(4)); addView(v, LinearLayout.LayoutParams(MATCH, WRAP))
}

// ============================================================ sauvegarde

/**
 * Sauvegarde et restauration : la même sauvegarde chiffrée que sur PC
 * (.nkulsave). Une sauvegarde faite ici se restaure sur un PC, et inversement.
 */
class SauvegardeActivity : EcranNkul() {
    private lateinit var liste: LinearLayout
    private lateinit var auto: android.widget.Switch
    private var aExporter: File? = null

    override fun construire() {
        title = "Sauvegarde"
        val racine = colonne(14, 16)
        val phrase = champ("Phrase de la sauvegarde (vide : votre phrase secrète)", secret = true)
        val confirmation = champ("La même phrase, une seconde fois", secret = true)
        val fichiers = android.widget.CheckBox(this).apply {
            text = tr("Inclure les fichiers reçus (photos, vocaux, documents)"); isChecked = true
            setTextColor(couleur(R.color.encre))
        }
        racine.ajouter(encadre(
            titre("Créer une sauvegarde"),
            sousTitre("Identité, correspondants, groupes, messages et réglages, chiffrés par une phrase. " +
                "Gardez-la hors du téléphone (carte SD, ordinateur, clé USB) : si le téléphone est perdu, " +
                "elle seule permet de retrouver votre identité NKUL."),
            phrase, confirmation, fichiers,
            bouton("Créer et enregistrer…") {
                val p = phrase.text.toString()
                when {
                    p.isNotEmpty() && p.length < 12 -> bulle("La phrase doit compter au moins 12 caractères.")
                    p != confirmation.text.toString() -> bulle("Les deux phrases ne sont pas identiques.")
                    else -> creer(p, fichiers.isChecked)
                }
            }
        ))
        racine.ajouter(encadre(
            titre("Restaurer une sauvegarde"),
            sousTitre("Remplace tout ce qui est sur ce téléphone par le contenu de la sauvegarde. NKUL " +
                "redémarre, puis demande la phrase secrète du nœud sauvegardé. L'état actuel est gardé à " +
                "côté, il n'est pas effacé."),
            bouton("Choisir une sauvegarde…", principal = false) {
                startActivityForResult(Intent(Intent.ACTION_OPEN_DOCUMENT).addCategory(Intent.CATEGORY_OPENABLE)
                    .setType("*/*"), CHOIX_RESTAURATION)
            }
        ))
        auto = android.widget.Switch(this).apply {
            text = tr("Une sauvegarde automatique chaque semaine")
            setTextColor(couleur(R.color.encre))
            setOnCheckedChangeListener { v, oui ->
                if (v.isPressed) Noyau.async("regler", "donnees.sauvegarde_auto_jours", if (oui) 7 else 0) { rafraichir() }
            }
        }
        liste = colonne(8)
        racine.ajouter(encadre(
            titre("Sauvegardes automatiques"),
            sousTitre("Chiffrées par votre phrase secrète, gardées dans NKUL (les trois dernières). " +
                "Exportez-en une hors du téléphone de temps en temps."),
            auto, liste,
            bouton("En faire une maintenant", principal = false) {
                bulle("Sauvegarde en cours…")
                Noyau.async("sauvegarde_auto_maintenant") { r -> bulle(if (r.ok()) "Sauvegarde faite." else r.erreur()); rafraichir() }
            }
        ))
        setContentView(defilant(racine))
    }

    override fun rafraichir() {
        Noyau.async("sauvegardes") { r ->
            if (!r.ok()) return@async
            auto.isChecked = r.optInt("auto_jours") > 0
            liste.removeAllViews()
            val l = r.optJSONArray("sauvegardes")?.objets() ?: emptyList()
            if (l.isEmpty()) liste.ajouter(sousTitre("Aucune pour l'instant."))
            for (s in l) {
                val ligne = ligne(8)
                ligne.ajouter(texte(java.text.SimpleDateFormat("dd/MM/yyyy HH:mm", java.util.Locale.FRANCE)
                    .format(java.util.Date(s.optLong("date") * 1000)) + "  ·  " + tailleLibelle(s.optLong("taille")), 14f, brut = true), 0, WRAP, 1f)
                ligne.ajouter(bouton("Exporter", principal = false) { exporter(File(s.optString("chemin"))) }, WRAP)
                liste.ajouter(ligne)
            }
        }
    }

    private fun creer(phrase: String, avecFichiers: Boolean) {
        val nom = "nkul-" + java.text.SimpleDateFormat("yyyyMMdd-HHmm", java.util.Locale.FRANCE).format(java.util.Date()) + ".nkulsave"
        val f = File(File(cacheDir, "sauvegardes").apply { mkdirs() }, nom)
        bulle("Sauvegarde en cours… (quelques secondes à quelques minutes)")
        Noyau.async("sauvegarder", f.absolutePath, phrase, avecFichiers) { r ->
            if (!r.ok()) { bulle(r.erreur()); f.delete(); return@async }
            exporter(f, supprimerApres = true)
        }
    }

    private var supprimer = false

    private fun exporter(f: File, supprimerApres: Boolean = false) {
        aExporter = f
        supprimer = supprimerApres
        startActivityForResult(Intent(Intent.ACTION_CREATE_DOCUMENT).addCategory(Intent.CATEGORY_OPENABLE)
            .setType("application/octet-stream").putExtra(Intent.EXTRA_TITLE, f.name), EXPORT)
    }

    @Deprecated("API de l'Activity du cadre Android")
    override fun onActivityResult(requestCode: Int, resultCode: Int, data: Intent?) {
        super.onActivityResult(requestCode, resultCode, data)
        val uri = data?.data
        if (requestCode == EXPORT) {
            val f = aExporter ?: return
            if (resultCode == RESULT_OK && uri != null) {
                Noyau.fond {
                    val ok = runCatching { contentResolver.openOutputStream(uri)!!.use { o -> f.inputStream().use { it.copyTo(o) } } }.isSuccess
                    if (supprimer) f.delete()
                    Noyau.ecran { bulle(if (ok) "Sauvegarde enregistrée (${tailleLibelle(f.length())})." else "Écriture impossible à cet endroit.") }
                }
            } else if (supprimer) f.delete()
        }
        if (requestCode == CHOIX_RESTAURATION && resultCode == RESULT_OK && uri != null) {
            Noyau.fond {
                val f = copierDansCache(uri, "restauration")
                Noyau.ecran {
                    if (f == null) { bulle("Fichier illisible."); return@ecran }
                    demanderTexte("Phrase de la sauvegarde", "Phrase de la sauvegarde") { phrase ->
                        bulle("Vérification de la sauvegarde…")
                        Noyau.async("restaurer", f.absolutePath, phrase) { r ->
                            f.delete()
                            if (!r.ok()) { bulle(r.erreur()); return@async }
                            confirmer("Sauvegarde prête",
                                "Elle sera appliquée au redémarrage de NKUL. Redémarrer maintenant ?", "Redémarrer") {
                                redemarrer(this)
                            }
                        }
                    }
                }
            }
        }
    }

    companion object {
        const val EXPORT = 71
        const val CHOIX_RESTAURATION = 72

        /** Ferme le nœud et revient à l'accueil : la phrase secrète est redemandée. */
        fun redemarrer(a: android.app.Activity) {
            Noyau.async("fermer") {
                Noyau.noterOuvert(false)
                NkulService.arreter(a)
                a.startActivity(Intent(a, MainActivity::class.java)
                    .addFlags(Intent.FLAG_ACTIVITY_NEW_TASK or Intent.FLAG_ACTIVITY_CLEAR_TASK))
                a.finishAffinity()
            }
        }
    }
}

// ============================================================== recherche

/** Recherche dans tous les messages (correspondants et groupes). */
class RechercheActivity : EcranNkul() {
    private val adaptateur = ListeSimple { m ->
        val ou = m.optString("nom").ifBlank { if (m.optString("group_id").isNotEmpty()) tr("Groupe") else "" }
        espace(carteLigne((if (m.optBoolean("sortant")) tr("Vous") + " → " else "") + ou + "  ·  " + heure(m.optDouble("heure")),
            m.optString("texte")))
    }

    override fun construire() {
        title = "Rechercher"
        val racine = colonne(10, 12)
        val champ = champ("Mot ou phrase à chercher")
        champ.imeOptions = android.view.inputmethod.EditorInfo.IME_ACTION_SEARCH
        champ.setSingleLine()
        val compte = sousTitre("")
        val lancer = {
            val t = champ.text.toString().trim()
            if (t.length >= 2) Noyau.async("chercher", t) { r ->
                val l = r.optJSONArray("resultats")?.objets() ?: emptyList()
                adaptateur.elements = l
                compte.text = if (l.isEmpty()) tr("Aucun message ne contient ce texte.") else "${l.size} " + tr("résultat(s)")
            }
        }
        champ.setOnEditorActionListener { _, _, _ -> lancer(); true }
        racine.ajouter(ligne(8).ajouter(champ, 0, WRAP, 1f)
            .ajouter(boutonIcone(R.drawable.ic_rechercher, "Rechercher") { lancer() }, dp(46), dp(46)))
        racine.ajouter(compte)
        racine.ajouter(ListView(this).apply {
            adapter = adaptateur; divider = null
            setOnItemClickListener { _, _, p, _ ->
                val m = adaptateur.elements[p]
                val i = Intent(this@RechercheActivity, ConversationActivity::class.java)
                if (m.optString("group_id").isNotEmpty()) i.putExtra("group_id", m.optString("group_id"))
                else i.putExtra("peer_id", m.optString("peer_id"))
                startActivity(i)
            }
        }, MATCH, 0, 1f)
        setContentView(racine)
        champ.requestFocus()
    }
}

// ============================================================== rangement

/** Archives (masqués, rien d'effacé) et corbeille (effacés après un délai). */
class RangementActivity : EcranNkul() {
    private var corbeilleVue = false
    private lateinit var ongletA: TextView
    private lateinit var ongletC: TextView
    private lateinit var explication: TextView
    private lateinit var vider: android.widget.Button
    private val adaptateur = ListeSimple { e ->
        val nom = e.optString("alias").ifBlank { e.optString("peer_id").take(16) }
        val detail = if (corbeilleVue) {
            val s = e.optLong("reste_s"); tr("Effacé définitivement dans") + " ${s / 86400} j ${(s % 86400) / 3600} h"
        } else tr("Archivé le") + " " + java.text.SimpleDateFormat("dd/MM/yyyy", java.util.Locale.FRANCE).format(java.util.Date(e.optLong("depuis") * 1000))
        espace(carteLigne(nom, detail))
    }

    override fun construire() {
        title = "Archives et corbeille"
        val racine = colonne(10, 12)
        val onglets = ligne(8)
        ongletA = texte("Archives", 15f, gras = true).apply { gravity = Gravity.CENTER; setPadding(0, dp(9), 0, dp(9)); setOnClickListener { corbeilleVue = false; rafraichir() } }
        ongletC = texte("Corbeille", 15f, gras = true).apply { gravity = Gravity.CENTER; setPadding(0, dp(9), 0, dp(9)); setOnClickListener { corbeilleVue = true; rafraichir() } }
        onglets.ajouter(ongletA, 0, WRAP, 1f).ajouter(ongletC, 0, WRAP, 1f)
        racine.ajouter(onglets)
        explication = sousTitre("")
        racine.ajouter(explication)
        racine.ajouter(ListView(this).apply {
            adapter = adaptateur; divider = null
            setOnItemClickListener { _, _, p, _ -> actions(adaptateur.elements[p]) }
        }, MATCH, 0, 1f)
        vider = bouton("Vider la corbeille", danger = true) {
            confirmer("Vider la corbeille ?", "Les correspondants et leur historique seront effacés définitivement.", "Vider") {
                Noyau.async("corbeille_vider") { r -> bulle(if (r.ok()) "Corbeille vidée." else r.erreur()); rafraichir() }
            }
        }
        racine.ajouter(vider)
        setContentView(racine)
    }

    override fun rafraichir() {
        ongletA.background = if (!corbeilleVue) fond(R.color.petrole_doux, 20) else null
        ongletC.background = if (corbeilleVue) fond(R.color.petrole_doux, 20) else null
        vider.visibility = if (corbeilleVue) View.VISIBLE else View.GONE
        explication.text = tr(if (corbeilleVue) "Correspondants supprimés : touchez pour les restaurer avec tout leur historique, ou les effacer tout de suite."
            else "Correspondants archivés : masqués de la liste, rien n'est effacé. Ils reviennent d'eux-mêmes s'ils vous écrivent.")
        Noyau.async(if (corbeilleVue) "corbeille" else "archives") { r ->
            adaptateur.elements = (r.optJSONArray(if (corbeilleVue) "corbeille" else "archives") ?: JSONArray()).objets()
            if (adaptateur.elements.isEmpty()) explication.text = tr(if (corbeilleVue) "La corbeille est vide." else "Aucun correspondant archivé.")
        }
    }

    private fun actions(e: JSONObject) {
        val pid = e.optString("peer_id")
        if (!corbeilleVue) {
            choisir(e.optString("alias").ifBlank { pid.take(16) }, listOf("Remettre dans la liste")) {
                Noyau.async("desarchiver", pid) { rafraichir() }
            }
        } else {
            choisir(e.optString("alias").ifBlank { pid.take(16) }, listOf("Restaurer", "Effacer définitivement")) { n ->
                if (n == 0) Noyau.async("corbeille_restaurer", pid) { r -> bulle(if (r.ok()) "Restauré." else r.erreur()); rafraichir() }
                else confirmer("Effacer définitivement ?", "Ce correspondant et tout son historique disparaîtront.", "Effacer") {
                    Noyau.async("corbeille_effacer", pid) { rafraichir() }
                }
            }
        }
    }
}

// ============================================================== transferts

/** Tous les fichiers échangés : en cours, proposés, reçus, envoyés. */
class TransfertsActivity : EcranNkul() {
    private var noms: Map<String, String> = emptyMap()
    private val adaptateur = ListeSimple { t ->
        val sortant = t.optString("sens") == "out"
        val etat = t.optString("etat")
        val qui = noms[t.optString("peer_id")] ?: t.optString("peer_id").take(10)
        val libelle = when (etat) {
            "offert" -> if (sortant) tr("en attente d'acceptation") else tr("proposé — touchez pour répondre")
            "accepté" -> "${(t.optDouble("progres") * 100).toInt()} %"
            "complet" -> tr(if (sortant) "envoyé" else "reçu")
            "refusé" -> tr("refusé")
            "échoué" -> tr("échec")
            else -> etat
        }
        val c = carteLigne(t.optString("nom"), (if (sortant) "↑ " else "↓ ") + qui + "  ·  " +
            tailleLibelle(t.optLong("taille")) + "  ·  " + libelle)
        if (etat == "accepté") c.ajouter(android.widget.ProgressBar(this, null, android.R.attr.progressBarStyleHorizontal).apply {
            max = 1000; progress = (t.optDouble("progres") * 1000).toInt()
        })
        espace(c)
    }

    override fun construire() {
        title = "Transferts"
        val racine = colonne(10, 12)
        racine.ajouter(sousTitre("Chaque fichier voyage chiffré, de pair à pair. Un transfert interrompu reprend " +
            "de lui-même quand le correspondant revient."))
        racine.ajouter(ListView(this).apply {
            adapter = adaptateur; divider = null
            setOnItemClickListener { _, _, p, _ -> actions(adaptateur.elements[p]) }
        }, MATCH, 0, 1f)
        setContentView(racine)
    }

    override fun evenement(ev: JSONObject) { if (ev.optString("type").startsWith("transfer.")) bientot() }

    override fun rafraichir() {
        Noyau.async("contacts") { r ->
            noms = (r.optJSONArray("contacts") ?: JSONArray()).objets().associate { it.optString("peer_id") to it.optString("nom") }
            Noyau.async("transferts") { t ->
                adaptateur.elements = (t.optJSONArray("transferts") ?: JSONArray()).objets().reversed()
            }
        }
    }

    private fun actions(t: JSONObject) {
        val chemin = t.optString("chemin")
        val sortant = t.optString("sens") == "out"
        when {
            !sortant && t.optString("etat") == "offert" -> choisir(t.optString("nom"), listOf("Accepter", "Refuser")) { n ->
                Noyau.async("repondre_fichier", t.optString("transfer_id"), n == 0) { r -> if (!r.ok()) bulle(r.erreur()); rafraichir() }
            }
            chemin.isNotEmpty() && File(chemin).exists() && (sortant || t.optString("etat") == "complet") ->
                choisir(t.optString("nom"), listOf("Ouvrir avec…", "Partager")) { n ->
                    if (n == 0) ouvrirAvec(chemin, t.optString("nom")) else partagerFichier(chemin, t.optString("nom"))
                }
        }
    }
}

// ============================================================== partages

/**
 * Partage par lien, façon BitTorrent : le fichier est découpé, chaque morceau
 * vérifié, et il se télécharge depuis toutes les sources qui l'ont déjà.
 */
class PartagesActivity : EcranNkul() {
    private val adaptateur = ListeSimple { p ->
        val complet = p.optDouble("avancement") >= 1.0
        val c = carteLigne(p.optString("nom").ifBlank { tr("(description en attente)") },
            (if (p.optLong("taille") > 0) tailleLibelle(p.optLong("taille")) + "  ·  " else "") +
                "${(p.optDouble("avancement") * 100).toInt()} %  ·  " + p.optString("etat") +
                (if (p.optBoolean("source")) "  ·  " + tr("vous en êtes source") else "") +
                (if (!complet) "  ·  ${p.optInt("sources_actives")} " + tr("source(s)") else "") +
                (if (p.optString("erreur").isNotEmpty() && p.optString("erreur") != "null") "\n" + p.optString("erreur") else ""))
        if (!complet) c.ajouter(android.widget.ProgressBar(this, null, android.R.attr.progressBarStyleHorizontal).apply {
            max = 1000; progress = (p.optDouble("avancement") * 1000).toInt()
        })
        espace(c)
    }

    override fun construire() {
        title = "Partages par lien"
        val racine = colonne(10, 12)
        racine.ajouter(sousTitre("Partagez un fichier par un lien : quiconque a le lien le télécharge, par morceaux " +
            "vérifiés, depuis toutes les sources qui l'ont déjà — comme BitTorrent, sans serveur."))
        val lien = champ("Coller un lien de partage NKUL", mono = true)
        racine.ajouter(ligne(8)
            .ajouter(bouton("Partager un fichier…") {
                startActivityForResult(Intent(Intent.ACTION_OPEN_DOCUMENT).addCategory(Intent.CATEGORY_OPENABLE).setType("*/*"), CHOIX)
            }, 0, WRAP, 1f))
        racine.ajouter(ligne(8).ajouter(lien, 0, WRAP, 1f).ajouter(bouton("Télécharger", principal = false) {
            val t = lien.text.toString().trim()
            if (t.isEmpty()) {
                val presse = getSystemService(ClipboardManager::class.java)?.primaryClip?.getItemAt(0)?.text?.toString()
                if (presse.isNullOrBlank()) { bulle("Collez d'abord un lien."); return@bouton }
                lien.setText(presse.trim()); return@bouton
            }
            Noyau.async("partage_ouvrir", t, true) { r ->
                bulle(if (r.ok()) tr("Téléchargement lancé :") + " " + r.optString("nom") else r.erreur())
                lien.setText(""); rafraichir()
            }
        }, WRAP))
        racine.ajouter(ListView(this).apply {
            adapter = adaptateur; divider = null
            setOnItemClickListener { _, _, p, _ -> actions(adaptateur.elements[p]) }
        }, MATCH, 0, 1f)
        setContentView(racine)
    }

    override fun evenement(ev: JSONObject) { if (ev.optString("type").startsWith("partage.")) bientot() }

    override fun rafraichir() {
        Noyau.async("partages") { r -> adaptateur.elements = (r.optJSONArray("partages") ?: JSONArray()).objets() }
    }

    private fun actions(p: JSONObject) {
        val chemin = p.optString("chemin")
        val choix = mutableListOf("Copier le lien", "Partager le lien")
        val present = chemin.isNotEmpty() && chemin != "null" && File(chemin).exists() && p.optDouble("avancement") >= 1.0
        if (present) choix.add("Ouvrir le fichier")
        choix.add("Arrêter de le servir")
        choix.add("Retirer de la liste")
        choisir(p.optString("nom"), choix) { n ->
            when (choix[n]) {
                "Copier le lien" -> {
                    getSystemService(ClipboardManager::class.java)?.setPrimaryClip(ClipData.newPlainText("NKUL", p.optString("lien")))
                    bulle("Lien copié.")
                }
                "Partager le lien" -> startActivity(Intent.createChooser(Intent(Intent.ACTION_SEND).setType("text/plain")
                    .putExtra(Intent.EXTRA_TEXT, p.optString("lien")), tr("Partager le lien")))
                "Ouvrir le fichier" -> ouvrirAvec(chemin, p.optString("nom"))
                "Arrêter de le servir" -> Noyau.async("partage_arreter", p.optString("empreinte"), false) { rafraichir() }
                else -> Noyau.async("partage_arreter", p.optString("empreinte"), true) { rafraichir() }
            }
        }
    }

    @Deprecated("API de l'Activity du cadre Android")
    override fun onActivityResult(requestCode: Int, resultCode: Int, data: Intent?) {
        super.onActivityResult(requestCode, resultCode, data)
        val uri = data?.data ?: return
        if (requestCode != CHOIX || resultCode != RESULT_OK) return
        bulle("Préparation du partage (découpage et empreintes)…")
        Noyau.fond {
            // Le partage doit rester lisible tant qu'on le sert : copie dans le dossier de NKUL.
            val f = copierDansCache(uri, "partages")
            val dest = f?.let { File(File(filesDir, "nkul/partages-envoyes").apply { mkdirs() }, it.name) }
            if (f != null && dest != null) { f.copyTo(dest, overwrite = true); f.delete() }
            Noyau.ecran {
                if (dest == null) { bulle("Fichier illisible."); return@ecran }
                Noyau.async("partage_creer", dest.absolutePath) { r ->
                    if (!r.ok()) { bulle(r.erreur()); return@async }
                    rafraichir()
                    val l = r.optString("lien")
                    android.app.AlertDialog.Builder(this).setTitle(tr("Lien de partage"))
                        .setMessage(tr("Quiconque a ce lien peut télécharger le fichier. Ce téléphone en reste la source tant que NKUL tourne.") + "\n\n" + l)
                        .setPositiveButton(tr("Partager le lien")) { _, _ ->
                            startActivity(Intent.createChooser(Intent(Intent.ACTION_SEND).setType("text/plain")
                                .putExtra(Intent.EXTRA_TEXT, l), tr("Partager le lien")))
                        }
                        .setNeutralButton(tr("Copier")) { _, _ ->
                            getSystemService(ClipboardManager::class.java)?.setPrimaryClip(ClipData.newPlainText("NKUL", l))
                            bulle("Lien copié.")
                        }.show()
                }
            }
        }
    }

    companion object { const val CHOIX = 81 }
}

// ================================================================= groupe

/** Fiche d'un groupe : nom, membres, inviter, quitter. */
class GroupeActivity : EcranNkul() {
    private var gid = ""
    private lateinit var nom: TextView
    private lateinit var membres: LinearLayout
    private var fiche: JSONObject? = null

    override fun construire() {
        gid = intent.getStringExtra("group_id") ?: run { finish(); return }
        title = "Groupe"
        val racine = colonne(14, 16)
        nom = titre("")
        membres = colonne(6)
        racine.ajouter(encadre(nom,
            sousTitre("Le totem, partagé de vive voix, protège le groupe. Le nom n'est qu'une étiquette sur ce téléphone."),
            bouton("Renommer", principal = false) {
                demanderTexte("Renommer le groupe", "Nom du groupe", fiche?.optString("nom") ?: "") { n ->
                    Noyau.async("renommer_groupe", gid, n) { r -> if (!r.ok()) bulle(r.erreur()); rafraichir() }
                }
            }))
        racine.ajouter(encadre(titre("Membres"), membres,
            bouton("Inviter un correspondant", principal = false) { inviter() }))
        racine.ajouter(bouton("Quitter le groupe", danger = true) {
            confirmer("Quitter le groupe ?", "Sa clé est effacée de ce téléphone : pour revenir, il faudra le totem et une nouvelle invitation.", "Quitter") {
                Noyau.async("quitter_groupe", gid) { r ->
                    if (!r.ok()) { bulle(r.erreur()); return@async }
                    bulle("Groupe quitté.")
                    startActivity(Intent(this, DiscussionsActivity::class.java).addFlags(Intent.FLAG_ACTIVITY_CLEAR_TOP))
                    finish()
                }
            }
        })
        setContentView(defilant(racine))
    }

    override fun rafraichir() {
        Noyau.async("groupe", gid) { r ->
            val g = r.optJSONObject("groupe") ?: return@async
            fiche = g
            nom.text = g.optString("nom")
            membres.removeAllViews()
            for (m in g.optJSONArray("membres")?.objets() ?: emptyList()) {
                val detail = listOfNotNull(
                    tr("fondateur").takeIf { m.optBoolean("fondateur") },
                    tr(if (m.optBoolean("en_ligne")) "en ligne" else "hors ligne").takeIf { !m.optBoolean("moi") && m.optBoolean("connu") },
                    tr("pas dans vos correspondants").takeIf { !m.optBoolean("connu") && !m.optBoolean("moi") }
                ).joinToString("  ·  ")
                membres.ajouter(carteLigne(if (m.optBoolean("moi")) tr("Moi") else m.optString("nom"), detail))
            }
        }
    }

    private fun inviter() {
        val dedans = (fiche?.optJSONArray("membres")?.objets() ?: emptyList()).map { it.optString("peer_id") }.toSet()
        Noyau.async("contacts") { r ->
            val gens = (r.optJSONArray("contacts") ?: JSONArray()).objets().filter { it.optString("peer_id") !in dedans && !it.optBoolean("bloque") }
            if (gens.isEmpty()) { bulle("Tous vos correspondants sont déjà membres."); return@async }
            android.app.AlertDialog.Builder(this).setTitle(tr("Inviter"))
                .setItems(gens.map { it.optString("nom") }.toTypedArray()) { _, n ->
                    Noyau.async("inviter", gid, JSONArray(listOf(gens[n].optString("peer_id"))).toString()) { x ->
                        bulle(if (x.ok()) bilanInvitation(x) else x.erreur())
                        rafraichir()
                    }
                }.setNegativeButton(tr("Annuler"), null).show()
        }
    }
}
