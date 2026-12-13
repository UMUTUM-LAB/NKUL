// NKUL pour Android — © Metsiem Éric Gabriel
package cm.umutum.nkul

import android.app.AlertDialog
import android.content.ContentValues
import android.content.Intent
import android.net.Uri
import android.os.Build
import android.provider.MediaStore
import android.provider.OpenableColumns
import android.view.Gravity
import android.view.Menu
import android.view.MenuItem
import android.view.View
import android.view.ViewGroup
import android.widget.AbsListView
import android.widget.BaseAdapter
import android.widget.EditText
import android.widget.ImageButton
import android.widget.LinearLayout
import android.widget.ListView
import org.json.JSONArray
import org.json.JSONObject
import java.io.File

/**
 * Une conversation : avec un correspondant (peer_id) ou dans un groupe
 * (group_id). Les accusés suivent la convention de NKUL : ✓ remis, ✓✓ lu.
 */
class ConversationActivity : EcranNkul() {
    private var pair = ""
    private var groupe = ""
    private var fiche: JSONObject? = null
    private var messages: List<JSONObject> = emptyList()
    private var transferts: List<JSONObject> = emptyList()
    private lateinit var liste: ListView
    private lateinit var saisie: EditText
    private lateinit var bandeau: LinearLayout
    private lateinit var zoneFichiers: LinearLayout
    private val adaptateur = Adaptateur()

    override fun construire() {
        pair = intent.getStringExtra("peer_id") ?: ""
        groupe = intent.getStringExtra("group_id") ?: ""
        title = intent.getStringExtra("nom") ?: "Conversation"

        val racine = colonne()
        racine.setBackgroundColor(couleur(R.color.panneau))
        bandeau = colonne(6).apply { visibility = View.GONE; setPadding(dp(12), dp(8), dp(12), dp(8)) }
        racine.ajouter(bandeau)

        liste = ListView(this).apply {
            adapter = adaptateur
            divider = null
            isStackFromBottom = true
            transcriptMode = AbsListView.TRANSCRIPT_MODE_ALWAYS_SCROLL
            setPadding(dp(10), dp(6), dp(10), dp(6))
            clipToPadding = false
            setOnItemLongClickListener { _, _, pos, _ -> actionsMessage(messages[pos]); true }
        }
        racine.ajouter(liste, MATCH, 0, 1f)

        zoneFichiers = colonne(6).apply { setPadding(dp(10), 0, dp(10), 0) }
        racine.ajouter(zoneFichiers)

        val barre = ligne(8).apply {
            setPadding(dp(8), dp(6), dp(8), dp(8))
            setBackgroundColor(couleur(R.color.surface))
        }
        if (pair.isNotEmpty()) {
            barre.addView(boutonIcone(R.drawable.ic_joindre, "Joindre un fichier", null, R.color.accent_texte) {
                choisirFichier()
            }, LinearLayout.LayoutParams(dp(44), dp(44)))
        }
        saisie = champ("Message").apply {
            maxLines = 5
            inputType = android.text.InputType.TYPE_CLASS_TEXT or android.text.InputType.TYPE_TEXT_FLAG_MULTI_LINE or
                android.text.InputType.TYPE_TEXT_FLAG_CAP_SENTENCES
        }
        barre.addView(boutonIcone(R.drawable.ic_emoji, "Emojis", null, R.color.accent_texte) {
            Emojis.ouvrir(this, saisie)
        }, LinearLayout.LayoutParams(dp(42), dp(44)))
        barre.ajouter(saisie, 0, WRAP, 1f)
        Orthographe.surveiller(this, saisie)
        barre.ajouter(boutonIcone(R.drawable.ic_envoyer, "Envoyer") { envoyer() }, dp(46), dp(46))
        racine.ajouter(barre)
        setContentView(racine)
    }

    override fun onResume() {
        super.onResume()
        Noyau.conversationVisible = pair.ifEmpty { groupe }
    }

    override fun onPause() {
        Noyau.conversationVisible = null
        super.onPause()
    }

    override fun rafraichir() {
        if (pair.isNotEmpty()) {
            Noyau.async("contact", pair) { r ->
                if (!r.ok()) { bulle(r.erreur()); finish(); return@async }
                val c = r.getJSONObject("contact")
                fiche = c
                title = c.optString("nom")
                actionBar?.subtitle = etatLibelle(c) +
                    (if (c.optInt("ephemere_s") > 0) "  ·  ⏱ ${dureeLibelle(c.optInt("ephemere_s"))}" else "")
                majBandeau(c)
                invalidateOptionsMenu()
            }
            Noyau.async("conversation", pair, 80) { r ->
                if (r.ok()) { messages = (r.optJSONArray("messages") ?: JSONArray()).objets(); adaptateur.notifyDataSetChanged() }
            }
            Noyau.async("transferts", pair) { r ->
                if (r.ok()) { transferts = (r.optJSONArray("transferts") ?: JSONArray()).objets(); majFichiers() }
            }
        } else {
            Noyau.async("conversation_groupe", groupe, 80) { r ->
                if (r.ok()) { messages = (r.optJSONArray("messages") ?: JSONArray()).objets(); adaptateur.notifyDataSetChanged() }
            }
        }
    }

    /** Tant que les six mots n'ont pas été comparés, on le dit — sans bloquer l'échange. */
    private fun majBandeau(c: JSONObject) {
        bandeau.removeAllViews()
        when {
            c.optBoolean("bloque") -> {
                bandeau.background = fond(R.color.danger_doux, 0)
                bandeau.ajouter(texte("Ce correspondant est bloqué : ses messages sont refusés.", 14f, R.color.danger))
                bandeau.ajouter(bouton("Débloquer", principal = false) { Noyau.async("bloquer", pair, false) { rafraichir() } })
            }
            !c.optBoolean("approuve") -> {
                bandeau.background = fond(R.color.surface_alt, 0)
                bandeau.ajouter(texte("Identité non vérifiée. Comparez les six mots de vive voix avant de " +
                    "confier quoi que ce soit d'important.", 13.5f, R.color.attente))
                bandeau.ajouter(bouton("Comparer les six mots", principal = false) {
                    startActivity(Intent(this, VerificationActivity::class.java).putExtra("peer_id", pair))
                })
            }
            else -> { bandeau.visibility = View.GONE; return }
        }
        bandeau.visibility = View.VISIBLE
    }

    private fun majFichiers() {
        zoneFichiers.removeAllViews()
        val utiles = transferts.filter {
            val e = it.optString("etat")
            e == "offert" || e == "accepté" || (e == "complet" && it.optString("sens") == "in")
        }.takeLast(3)
        for (t in utiles) {
            val nom = t.optString("nom")
            val taille = t.optLong("taille")
            val etat = t.optString("etat")
            val entrant = t.optString("sens") == "in"
            val l = ligne(8).apply { setPadding(dp(12), dp(8), dp(12), dp(8)); background = fond(R.color.surface, 10, R.color.ligne) }
            val desc = when {
                etat == "offert" && entrant -> "📎 $nom (${tailleLibelle(taille)}) — proposé"
                etat == "offert" -> "📎 $nom — en attente de réponse"
                etat == "accepté" -> "📎 $nom — ${(t.optDouble("progres") * 100).toInt()} %"
                else -> "📎 $nom — reçu"
            }
            l.ajouter(texte(desc, 13.5f).apply { maxLines = 2 }, 0, WRAP, 1f)
            if (etat == "offert" && entrant) {
                l.ajouter(bouton("Accepter") { repondre(t, true) }, WRAP)
                l.ajouter(bouton("Refuser", principal = false) { repondre(t, false) }, WRAP)
            } else if (etat == "complet") {
                l.ajouter(bouton("Enregistrer", principal = false) { enregistrer(t) }, WRAP)
            }
            zoneFichiers.ajouter(l)
        }
        zoneFichiers.setPadding(dp(10), if (utiles.isEmpty()) 0 else dp(6), dp(10), if (utiles.isEmpty()) 0 else dp(6))
    }

    private fun repondre(t: JSONObject, oui: Boolean) =
        Noyau.async("repondre_fichier", t.optString("transfer_id"), oui) { r -> if (!r.ok()) bulle(r.erreur()); rafraichir() }

    /** Copie le fichier reçu dans « Téléchargements », où les autres applications le trouvent. */
    private fun enregistrer(t: JSONObject) {
        val source = File(t.optString("chemin"))
        if (!source.exists()) { bulle("Fichier introuvable."); return }
        if (Build.VERSION.SDK_INT < 29) { bulle("Fichier reçu : ${source.absolutePath}"); return }
        Noyau.fond {
            val ok = runCatching {
                val valeurs = ContentValues().apply {
                    put(MediaStore.MediaColumns.DISPLAY_NAME, source.name)
                    put(MediaStore.MediaColumns.RELATIVE_PATH, "Download/NKUL")
                }
                val uri = contentResolver.insert(MediaStore.Downloads.EXTERNAL_CONTENT_URI, valeurs)!!
                contentResolver.openOutputStream(uri)!!.use { o -> source.inputStream().use { it.copyTo(o) } }
            }.isSuccess
            Noyau.ecran { bulle(if (ok) "Enregistré dans Téléchargements/NKUL." else "Échec de l'enregistrement.") }
        }
    }

    private fun envoyer() {
        val t = saisie.text.toString().trim()
        if (t.isEmpty()) return
        saisie.setText("")
        val (fonction, cible) = if (pair.isNotEmpty()) "envoyer" to pair else "envoyer_groupe" to groupe
        Noyau.async(fonction, cible, t) { r ->
            if (!r.ok()) { bulle(r.erreur()); saisie.setText(t) }
            rafraichir()
        }
    }

    private fun choisirFichier() {
        val i = Intent(Intent.ACTION_OPEN_DOCUMENT).addCategory(Intent.CATEGORY_OPENABLE).setType("*/*")
        startActivityForResult(i, CHOIX_FICHIER)
    }

    @Deprecated("API de l'Activity du cadre Android")
    override fun onActivityResult(requestCode: Int, resultCode: Int, data: Intent?) {
        super.onActivityResult(requestCode, resultCode, data)
        val uri = data?.data
        if (requestCode == CHOIX_FICHIER && resultCode == RESULT_OK && uri != null) proposerFichier(uri)
    }

    /** Le fichier choisi est recopié dans le cache, puis proposé au correspondant. */
    private fun proposerFichier(uri: Uri) {
        Noyau.fond {
            var nom = "fichier"
            contentResolver.query(uri, arrayOf(OpenableColumns.DISPLAY_NAME), null, null, null)?.use {
                if (it.moveToFirst()) nom = it.getString(0) ?: nom
            }
            val dossier = File(cacheDir, "envois").apply { mkdirs() }
            val copie = File(dossier, nom.replace("/", "_"))
            val r = runCatching {
                contentResolver.openInputStream(uri)!!.use { i -> copie.outputStream().use { i.copyTo(it) } }
                Noyau.appel("envoyer_fichier", pair, copie.absolutePath)
            }.getOrElse { Noyau.erreur(it.message ?: "Lecture impossible.") }
            Noyau.ecran {
                bulle(if (r.ok()) "Fichier proposé : $nom" else r.erreur())
                rafraichir()
            }
        }
    }

    override fun evenement(ev: JSONObject) {
        val t = ev.optString("type")
        val concerne = ev.optString("peer_id").let { it.isEmpty() || it == pair } || groupe.isNotEmpty()
        if (concerne && (t.startsWith("message.") || t.startsWith("transfer.") || t.startsWith("peer.") ||
                t.startsWith("group.") || t == "conversation.ephemere" || t == "messages.expires")) bientot()
    }

    override fun onCreateOptionsMenu(menu: Menu): Boolean {
        if (pair.isNotEmpty()) {
            menu.add(0, 6, 0, "Appeler").setIcon(R.drawable.ic_appeler).setShowAsAction(MenuItem.SHOW_AS_ACTION_ALWAYS)
            menu.add(0, 1, 0, "Vérifier l'identité")
            menu.add(0, 2, 1, "Messages éphémères")
            menu.add(0, 3, 2, "Renommer")
            menu.add(0, 4, 3, if (fiche?.optBoolean("bloque") == true) "Débloquer" else "Bloquer")
        } else {
            menu.add(0, 5, 0, "Inviter des correspondants")
        }
        return true
    }

    override fun onOptionsItemSelected(item: MenuItem): Boolean {
        when (item.itemId) {
            1 -> startActivity(Intent(this, VerificationActivity::class.java).putExtra("peer_id", pair))
            2 -> choisirEphemere()
            3 -> demanderTexte("Renommer", "Nom", fiche?.optString("nom") ?: "") { n ->
                Noyau.async("renommer", pair, n) { rafraichir() }
            }
            4 -> Noyau.async("bloquer", pair, fiche?.optBoolean("bloque") != true) { rafraichir() }
            5 -> inviter()
            6 -> {
                val c = fiche
                when {
                    c == null -> {}
                    c.optBoolean("bloque") -> bulle("Ce correspondant est bloqué.")
                    !c.optBoolean("authentifie") -> bulle("${c.optString("nom")} n'est pas encore authentifié : " +
                        "un appel révèle votre adresse réseau, NKUL attend la poignée de main.")
                    else -> AppelActivity.appeler(this, pair, c.optString("nom"))
                }
            }
            else -> return super.onOptionsItemSelected(item)
        }
        return true
    }

    /** Appui long : copier, transférer, supprimer de ce téléphone, état. */
    private fun actionsMessage(m: JSONObject) {
        val texteMsg = m.optString("texte")
        val moi = m.optBoolean("sortant")
        val choix = mutableListOf("Copier", "Transférer…", "Supprimer de ce téléphone")
        if (moi && groupe.isEmpty()) choix.add("État de remise")
        AlertDialog.Builder(this).setItems(choix.toTypedArray()) { _, n ->
            when (choix[n]) {
                "Copier" -> {
                    getSystemService(android.content.ClipboardManager::class.java)
                        ?.setPrimaryClip(android.content.ClipData.newPlainText("Message", texteMsg))
                    bulle("Message copié.")
                }
                "Transférer…" -> transfererMessage(m)
                "Supprimer de ce téléphone" -> confirmer("Supprimer ce message ?",
                    "Il disparaît de ce téléphone ; votre correspondant garde le sien.", "Supprimer") {
                    Noyau.async("supprimer_message", m.optString("id")) { rafraichir() }
                }
                "État de remise" -> AlertDialog.Builder(this).setTitle("État du message")
                    .setMessage(when {
                        m.optBoolean("lu") -> "✓✓ lu — remis et lu par votre correspondant."
                        m.optBoolean("remis") -> "✓ — remis sur l'appareil de votre correspondant, pas encore lu."
                        else -> "En attente — votre correspondant est hors ligne ; le message lui sera " +
                            "remis dès qu'il sera joignable."
                    } + "\n\nUn correspondant peut désactiver l'envoi de ses confirmations de lecture.")
                    .setPositiveButton("OK", null).show()
            }
        }.show()
    }

    private fun transfererMessage(m: JSONObject) {
        Noyau.async("contacts") { r ->
            val gens = (r.optJSONArray("contacts") ?: JSONArray()).objets()
                .filter { it.optString("peer_id") != pair && !it.optBoolean("bloque") }
            if (gens.isEmpty()) { bulle("Aucun autre correspondant."); return@async }
            AlertDialog.Builder(this).setTitle("Transférer à…")
                .setItems(gens.map { it.optString("nom") }.toTypedArray()) { _, n ->
                    Noyau.async("transferer", m.optString("id"), gens[n].optString("peer_id")) { res ->
                        bulle(if (res.ok()) "Transféré à ${gens[n].optString("nom")}." else res.erreur())
                    }
                }.setNegativeButton("Annuler", null).show()
        }
    }

    private fun choisirEphemere() {
        val durees = intArrayOf(0, 30, 300, 3600, 86400, 604800)
        val libelles = durees.map { if (it == 0) "Désactivés" else dureeLibelle(it) }.toTypedArray()
        AlertDialog.Builder(this).setTitle("Les messages s'effacent après…").setItems(libelles) { _, n ->
            Noyau.async("ephemere", pair, durees[n]) { r -> if (!r.ok()) bulle(r.erreur()); rafraichir() }
        }.show()
    }

    private fun inviter() {
        Noyau.async("contacts") { r ->
            val gens = (r.optJSONArray("contacts") ?: JSONArray()).objets().filter { it.optBoolean("authentifie") }
            if (gens.isEmpty()) { bulle("Aucun correspondant authentifié à inviter."); return@async }
            val coches = BooleanArray(gens.size)
            AlertDialog.Builder(this).setTitle("Inviter dans le groupe")
                .setMultiChoiceItems(gens.map { it.optString("nom") }.toTypedArray(), coches) { _, n, oui -> coches[n] = oui }
                .setPositiveButton("Inviter") { _, _ ->
                    val choisis = gens.filterIndexed { n, _ -> coches[n] }.map { it.optString("peer_id") }
                    if (choisis.isNotEmpty()) Noyau.async("inviter", groupe, ArrayList(choisis)) { res ->
                        bulle(if (res.ok()) "Invitation envoyée." else res.erreur())
                    }
                }.setNegativeButton("Annuler", null).show()
        }
    }

    private inner class Adaptateur : BaseAdapter() {
        override fun getCount() = messages.size
        override fun getItem(p: Int) = messages[p]
        override fun getItemId(p: Int) = p.toLong()

        override fun getView(p: Int, recyclee: View?, parent: ViewGroup?): View {
            val m = messages[p]
            val ctx = this@ConversationActivity
            val moi = m.optBoolean("sortant")
            val boite = ctx.colonne(2).apply {
                background = fond(if (moi) R.color.bulle_moi else R.color.bulle_lui, 14, if (moi) null else R.color.ligne)
                setPadding(dp(12), dp(8), dp(12), dp(6))
            }
            if (groupe.isNotEmpty() && !moi) boite.ajouter(ctx.texte(m.optString("auteur"), 12.5f, R.color.accent_texte, gras = true))
            val corps = when (m.optString("type")) {
                "text" -> m.optString("texte")
                else -> "📎 " + m.optString("texte").ifEmpty { m.optString("nature", "fichier") }
            }
            boite.ajouter(ctx.texte(corps, 15.5f).apply { setTextIsSelectable(true) })
            val meta = android.text.SpannableStringBuilder(heure(m.optDouble("heure")))
            if (m.optLong("expire_a") > 0) meta.append("  ⏱")
            if (moi && groupe.isEmpty()) {
                // en attente · ✓ remis · ✓✓ lu — la convention du PC, en couleur
                val (signe, couleurId) = when {
                    m.optBoolean("lu") -> "✓✓ lu" to R.color.accent_texte
                    m.optBoolean("remis") -> "✓" to R.color.ardoise
                    else -> "en attente" to R.color.attente
                }
                val debut = meta.length + 2
                meta.append("  ").append(signe)
                meta.setSpan(android.text.style.ForegroundColorSpan(couleur(couleurId)), debut, meta.length, 0)
                meta.setSpan(android.text.style.StyleSpan(android.graphics.Typeface.BOLD), debut, meta.length, 0)
                meta.setSpan(android.text.style.RelativeSizeSpan(1.25f), debut, meta.length, 0)
            }
            boite.ajouter(ctx.texte(meta, 11.5f, R.color.discret).apply { gravity = Gravity.END })

            return LinearLayout(ctx).apply {
                gravity = if (moi) Gravity.END else Gravity.START
                setPadding(if (moi) dp(48) else 0, dp(3), if (moi) 0 else dp(48), dp(3))
                addView(boite, LinearLayout.LayoutParams(WRAP, WRAP))
            }
        }
    }

    companion object {
        const val CHOIX_FICHIER = 41
        fun tailleLibelle(o: Long): String = when {
            o < 1024 -> "$o o"
            o < 1024 * 1024 -> "${o / 1024} Ko"
            else -> String.format(java.util.Locale.FRANCE, "%.1f Mo", o / 1048576.0)
        }
    }
}
