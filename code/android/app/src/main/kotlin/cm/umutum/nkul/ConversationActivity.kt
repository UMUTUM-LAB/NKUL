// NKUL pour Android — © Metsiem Éric Gabriel
package cm.umutum.nkul

import android.Manifest
import android.app.AlertDialog
import android.content.pm.PackageManager
import android.graphics.Bitmap
import android.graphics.BitmapFactory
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
import android.widget.ImageView
import android.widget.LinearLayout
import android.widget.ListView
import android.widget.SeekBar
import android.widget.TextView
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
    /** Le fil : messages, appels et fichiers rangés par date (comme sur PC). */
    private var messages: List<JSONObject> = emptyList()
    private lateinit var liste: ListView
    private lateinit var saisie: EditText
    private lateinit var bandeau: LinearLayout
    private val adaptateur = Adaptateur()
    private var photoEnCours: File? = null
    /**
     * Sélection : appui long sur un message ou un fichier, puis toucher les
     * autres. La barre du haut propose alors Supprimer, Copier, Transférer.
     */
    private val selection = LinkedHashSet<String>()
    private lateinit var barre: LinearLayout
    private lateinit var boutonEnvoyer: ImageButton
    /** Pendant l'enregistrement d'un message vocal, il remplace la barre de saisie. */
    private lateinit var panneauVocal: LinearLayout
    private lateinit var tempsVocal: TextView
    private lateinit var jaugeVocal: android.widget.ProgressBar
    private lateinit var pointVocal: View
    private val minuterieVocal = object : Runnable {
        override fun run() {
            if (!EnregistreurVocal.enCours) return
            tempsVocal.text = LecteurAudio.format(EnregistreurVocal.ecoule.toInt())
            jaugeVocal.progress = (EnregistreurVocal.niveau * 100).toInt()
            pointVocal.alpha = if ((EnregistreurVocal.ecoule / 500) % 2 == 0L) 1f else 0.25f
            horloge.postDelayed(this, 120)
        }
    }
    /** Vignettes de vidéo calculées sur le téléphone (quand l'envoyeur n'en a pas fourni). */
    private val imagesVideo = HashMap<String, Bitmap?>()
    // La ligne audio en cours de lecture, mise à jour deux fois par seconde
    private var barreActive: SeekBar? = null
    private var tempsActif: TextView? = null
    private var boutonActif: ImageButton? = null
    private val horloge = android.os.Handler(android.os.Looper.getMainLooper())
    private val tic = object : Runnable {
        override fun run() {
            if (LecteurAudio.enCours != null) {
                barreActive?.let { it.max = maxOf(1, LecteurAudio.duree); it.progress = LecteurAudio.position }
                tempsActif?.text = LecteurAudio.format(LecteurAudio.position) + " / " + LecteurAudio.format(LecteurAudio.duree)
                boutonActif?.setImageResource(if (LecteurAudio.joue) R.drawable.ic_pause else R.drawable.ic_lecture)
            }
            horloge.postDelayed(this, 400)
        }
    }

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
            setOnItemLongClickListener { _, _, pos, _ -> basculer(messages[pos]); true }
            setOnItemClickListener { _, _, pos, _ -> if (selection.isNotEmpty()) basculer(messages[pos]) }
        }
        racine.ajouter(liste, MATCH, 0, 1f)

        barre = ligne(8).apply {
            setPadding(dp(8), dp(6), dp(8), dp(8))
            setBackgroundColor(couleur(R.color.surface))
        }
        run {
            barre.addView(boutonIcone(R.drawable.ic_joindre, "Joindre : photo, fichier, message vocal ou vidéo", null, R.color.accent_texte) {
                choisirPieceJointe()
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
        // Champ vide : le bouton enregistre un message vocal ; texte saisi : il l'envoie.
        boutonEnvoyer = boutonIcone(R.drawable.ic_micro, "Enregistrer un message vocal") {
            if (saisie.text.isBlank()) commencerVocal() else envoyer()
        }
        barre.ajouter(boutonEnvoyer, dp(46), dp(46))
        saisie.addTextChangedListener(object : android.text.TextWatcher {
            override fun beforeTextChanged(t: CharSequence?, a: Int, b: Int, c: Int) {}
            override fun onTextChanged(t: CharSequence?, a: Int, b: Int, c: Int) {}
            override fun afterTextChanged(t: android.text.Editable?) {
                val vide = t.isNullOrBlank()
                boutonEnvoyer.setImageResource(if (vide) R.drawable.ic_micro else R.drawable.ic_envoyer)
                boutonEnvoyer.contentDescription = if (vide) "Enregistrer un message vocal" else "Envoyer"
                if (Build.VERSION.SDK_INT >= 26) boutonEnvoyer.tooltipText = boutonEnvoyer.contentDescription
            }
        })
        racine.ajouter(barre)

        panneauVocal = ligne(10).apply {
            setPadding(dp(8), dp(6), dp(8), dp(8))
            setBackgroundColor(couleur(R.color.surface))
            gravity = Gravity.CENTER_VERTICAL
            visibility = View.GONE
        }
        panneauVocal.addView(boutonIcone(R.drawable.ic_supprimer, "Annuler le message vocal", null, R.color.danger) {
            EnregistreurVocal.annuler(); finVocal()
        }, LinearLayout.LayoutParams(dp(44), dp(44)))
        pointVocal = View(this).apply { background = fond(R.color.enregistrement, 6) }
        panneauVocal.addView(pointVocal, LinearLayout.LayoutParams(dp(12), dp(12)))
        tempsVocal = texte("0:00", 16f, gras = true)
        panneauVocal.ajouter(tempsVocal, WRAP)
        jaugeVocal = android.widget.ProgressBar(this, null, android.R.attr.progressBarStyleHorizontal).apply {
            max = 100
            progressTintList = android.content.res.ColorStateList.valueOf(couleur(R.color.tuile_vocal))
        }
        panneauVocal.ajouter(jaugeVocal, 0, WRAP, 1f)
        panneauVocal.ajouter(boutonIcone(R.drawable.ic_envoyer, "Envoyer le message vocal", R.color.tuile_vocal) {
            envoyerVocal()
        }, dp(46), dp(46))
        racine.ajouter(panneauVocal)
        setContentView(racine)
    }

    override fun onResume() {
        super.onResume()
        Noyau.conversationVisible = pair.ifEmpty { groupe }
        horloge.post(tic)
    }

    override fun onPause() {
        // Quitter l'écran en enregistrant : le message part, comme on l'attend d'un geste interrompu.
        if (EnregistreurVocal.enCours) envoyerVocal()
        Noyau.conversationVisible = null
        horloge.removeCallbacks(tic)
        super.onPause()
    }

    override fun onDestroy() {
        EnregistreurVocal.annuler()
        LecteurAudio.arreter()
        super.onDestroy()
    }

    override fun rafraichir() {
        if (pair.isNotEmpty()) {
            Noyau.async("contact", pair) { r ->
                if (!r.ok()) { bulle(r.erreur()); finish(); return@async }
                val c = r.getJSONObject("contact")
                fiche = c
                if (selection.isEmpty()) {
                    title = c.optString("nom")
                    actionBar?.subtitle = etatLibelle(c) +
                        (if (c.optInt("ephemere_s") > 0) "  ·  ⏱ ${dureeLibelle(c.optInt("ephemere_s"))}" else "")
                }
                majBandeau(c)
                invalidateOptionsMenu()
            }
            Noyau.async("fil", pair, 80) { r ->
                if (r.ok()) { messages = (r.optJSONArray("fil") ?: JSONArray()).objets(); adaptateur.notifyDataSetChanged() }
                if (selection.isNotEmpty()) { selection.retainAll(messages.mapNotNull { cle(it) }.toSet()); if (selection.isEmpty()) majSelection() }
            }
        } else {
            Noyau.async("fil_groupe", groupe, 80) { r ->
                if (r.ok()) { messages = (r.optJSONArray("fil") ?: JSONArray()).objets(); adaptateur.notifyDataSetChanged() }
                else { bulle(r.erreur()); finish() }
            }
            Noyau.async("groupe", groupe) { r ->
                r.optJSONObject("groupe")?.takeIf { selection.isEmpty() }?.let { g ->
                    title = g.optString("nom")
                    actionBar?.subtitle = "${g.optJSONArray("membres")?.length() ?: 0} " + tr("membre(s)")
                }
            }
        }
    }

    /** Tant que les six mots n'ont pas été comparés, on le dit — sans bloquer l'échange. */
    private var authEnCours = false

    /** Le bouton « Authentifier » du PC : preuve de possession de clé, exigée avant un appel. */
    private fun authentifier() {
        if (authEnCours) return
        authEnCours = true
        bulle("Authentification…")
        majBandeau(fiche ?: return)
        Noyau.async("authentifier", pair) { r ->
            if (!r.ok()) { authEnCours = false; bulle(r.erreur()); fiche?.let { majBandeau(it) }; return@async }
            bulle(tr("Authentification engagée avec") + " ${r.optString("nom")} (${r.optString("adresse")}).")
            // Le résultat arrive par l'événement peer.authenticated ; sans réponse, on rend la main.
            bandeau.postDelayed({ authEnCours = false; rafraichir() }, 10_000)
        }
    }

    private fun majBandeau(c: JSONObject) {
        bandeau.removeAllViews()
        val lien = c.optString("lien")
        when {
            c.optBoolean("bloque") -> {
                bandeau.background = fond(R.color.danger_doux, 0)
                bandeau.ajouter(texte("Ce correspondant est bloqué : ses messages sont refusés.", 14f, R.color.danger))
                bandeau.ajouter(bouton("Débloquer", principal = false) { Noyau.async("bloquer", pair, false) { rafraichir() } })
            }
            lien == "joignable" || lien == "sans adresse" -> {
                bandeau.background = fond(R.color.surface_alt, 0)
                bandeau.ajouter(texte(if (lien == "joignable")
                    "Pas encore authentifié dans cette session : les appels l'exigent, car ils révèlent votre adresse réseau."
                else "Adresse inconnue : cherchez-le dans « À proximité » ou chargez sa carte, puis authentifiez-le.",
                    13.5f, R.color.attente))
                if (lien == "joignable") bandeau.ajouter(bouton(if (authEnCours) "Authentification…" else "Authentifier") {
                    authentifier()
                }.apply { isEnabled = !authEnCours })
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

    /** Joindre : panneau de tuiles (photo, galerie, document, message vocal, message vidéo). */
    private fun choisirPieceJointe() {
        panneauJoindre("Envoyer à ${title}", listOf(
            Tuile(R.drawable.ic_camera, "Photo", R.color.tuile_photo) { prendrePhoto() },
            Tuile(R.drawable.ic_galerie, "Galerie", R.color.tuile_galerie) {
                startActivityForResult(Intent(Intent.ACTION_OPEN_DOCUMENT).addCategory(Intent.CATEGORY_OPENABLE)
                    .setType("*/*").putExtra(Intent.EXTRA_MIME_TYPES, arrayOf("image/*", "video/*"))
                    .putExtra(Intent.EXTRA_ALLOW_MULTIPLE, true), CHOIX_FICHIER)
            },
            Tuile(R.drawable.ic_fichier, "Document", R.color.tuile_document) {
                startActivityForResult(Intent(Intent.ACTION_OPEN_DOCUMENT).addCategory(Intent.CATEGORY_OPENABLE)
                    .setType("*/*").putExtra(Intent.EXTRA_ALLOW_MULTIPLE, true), CHOIX_FICHIER)
            },
            Tuile(R.drawable.ic_micro, "Message vocal", R.color.tuile_vocal) { commencerVocal() },
            Tuile(R.drawable.ic_video, "Message vidéo", R.color.tuile_video) {
                startActivity(Intent(this, MessageVideoActivity::class.java)
                    .putExtra("peer_id", pair).putExtra("group_id", groupe).putExtra("nom", title.toString()))
            },
        ))
    }

    private fun commencerVocal() {
        if (checkSelfPermission(Manifest.permission.RECORD_AUDIO) != PackageManager.PERMISSION_GRANTED) {
            requestPermissions(arrayOf(Manifest.permission.RECORD_AUDIO), DROIT_MICRO); return
        }
        LecteurAudio.arreter()
        if (!EnregistreurVocal.demarrer(this) { envoyerVocal() }) { bulle("Le micro est indisponible."); return }
        barre.visibility = View.GONE
        panneauVocal.visibility = View.VISIBLE
        horloge.post(minuterieVocal)
    }

    private fun finVocal() {
        horloge.removeCallbacks(minuterieVocal)
        panneauVocal.visibility = View.GONE
        barre.visibility = View.VISIBLE
    }

    private fun envoyerVocal() {
        val r = EnregistreurVocal.terminer()
        finVocal()
        if (r == null) { bulle("Message trop court : gardez l'enregistrement au moins une seconde."); return }
        val (f, duree) = r
        val (fonction, cible) = if (groupe.isNotEmpty()) "envoyer_media_groupe" to groupe else "envoyer_media" to pair
        Noyau.async(fonction, cible, f.absolutePath, "vocal", duree, "") { res ->
            if (!res.ok()) bulle(res.erreur()) else echecsGroupe(res).takeIf { it.isNotEmpty() }?.let { bulle(it.trim()) }
            rafraichir()
        }
    }

    private fun prendrePhoto() {
        if (checkSelfPermission(Manifest.permission.CAMERA) != PackageManager.PERMISSION_GRANTED) {
            requestPermissions(arrayOf(Manifest.permission.CAMERA), DROIT_CAMERA); return
        }
        val dossier = File(cacheDir, "photos").apply { mkdirs() }
        val nom = "photo_" + java.text.SimpleDateFormat("yyyyMMdd_HHmmss", java.util.Locale.FRANCE).format(java.util.Date()) + ".jpg"
        val f = File(dossier, nom)
        photoEnCours = f
        val i = Intent(MediaStore.ACTION_IMAGE_CAPTURE).putExtra(MediaStore.EXTRA_OUTPUT, FichiersProvider.uri(this, f))
            .addFlags(Intent.FLAG_GRANT_WRITE_URI_PERMISSION or Intent.FLAG_GRANT_READ_URI_PERMISSION)
        runCatching { startActivityForResult(i, PHOTO) }.onFailure { bulle("Aucun appareil photo disponible.") }
    }

    override fun onRequestPermissionsResult(code: Int, droits: Array<out String>, resultats: IntArray) {
        super.onRequestPermissionsResult(code, droits, resultats)
        if (code == DROIT_MICRO) {
            if (resultats.firstOrNull() == PackageManager.PERMISSION_GRANTED) commencerVocal()
            else bulle("Sans le micro, pas de message vocal.")
        }
        if (code == DROIT_CAMERA) {
            if (resultats.firstOrNull() == PackageManager.PERMISSION_GRANTED) prendrePhoto()
            else bulle("Sans l'appareil photo, choisissez une photo dans la galerie.")
        }
    }

    @Deprecated("API de l'Activity du cadre Android")
    override fun onActivityResult(requestCode: Int, resultCode: Int, data: Intent?) {
        super.onActivityResult(requestCode, resultCode, data)
        val uri = data?.data
        if (requestCode == CHOIX_FICHIER && resultCode == RESULT_OK) {
            // Plusieurs fichiers choisis d'un coup : ils arrivent dans clipData.
            val uris = mutableListOf<Uri>()
            data?.clipData?.let { c -> for (i in 0 until c.itemCount) c.getItemAt(i).uri?.let { uris.add(it) } }
            if (uris.isEmpty() && uri != null) uris.add(uri)
            if (uris.size > 1) bulle(tr("Envoi de") + " ${uris.size} " + tr("fichiers…"))
            proposerFichiers(uris.distinct().take(30))
        }
        if (requestCode == PHOTO) {
            val f = photoEnCours
            photoEnCours = null
            if (resultCode == RESULT_OK && f != null && f.length() > 0) proposerChemin(f)
            else f?.delete()
        }
    }

    /** Dans un groupe : les membres injoignables, s'il y en a. */
    private fun echecsGroupe(r: JSONObject): String {
        val e = r.optJSONArray("echecs") ?: return ""
        if (e.length() == 0) return ""
        return "\n" + tr("Non proposé à :") + " " + (0 until e.length()).joinToString(" ; ") { e.getString(it) }
    }

    private fun proposerChemin(f: File) {
        val (fonction, cible) = if (groupe.isNotEmpty()) "envoyer_fichier_groupe" to groupe else "envoyer_fichier" to pair
        Noyau.async(fonction, cible, f.absolutePath) { r ->
            bulle(if (r.ok()) tr("Photo envoyée.") + echecsGroupe(r) else r.erreur())
            rafraichir()
        }
    }

    /** Les fichiers choisis sont proposés l'un après l'autre, dans l'ordre. */
    private fun proposerFichiers(uris: List<Uri>) {
        if (uris.isEmpty()) return
        if (uris.size == 1) { proposerFichier(uris[0]); return }
        Noyau.fond {
            var ok = 0
            val erreurs = mutableListOf<String>()
            for (u in uris) {
                val r = copierEtProposer(u)
                if (r.ok()) ok++ else erreurs.add(r.erreur())
            }
            Noyau.ecran {
                bulle("$ok/${uris.size} " + tr("fichiers proposés.") + (erreurs.firstOrNull()?.let { "\n$it" } ?: ""))
                rafraichir()
            }
        }
    }

    private fun copierEtProposer(uri: Uri): JSONObject {
        var nom = "fichier"
        contentResolver.query(uri, arrayOf(OpenableColumns.DISPLAY_NAME), null, null, null)?.use {
            if (it.moveToFirst()) nom = it.getString(0) ?: nom
        }
        // Un dossier par fichier : deux fichiers du même nom ne s'écrasent pas.
        val dossier = File(cacheDir, "envois/" + System.nanoTime()).apply { mkdirs() }
        val copie = File(dossier, nom.replace("/", "_"))
        return runCatching {
            contentResolver.openInputStream(uri)!!.use { i -> copie.outputStream().use { i.copyTo(it) } }
            if (groupe.isNotEmpty()) Noyau.appel("envoyer_fichier_groupe", groupe, copie.absolutePath)
            else Noyau.appel("envoyer_fichier", pair, copie.absolutePath)
        }.getOrElse { Noyau.erreur(it.message ?: "Lecture impossible.") }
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
                if (groupe.isNotEmpty()) Noyau.appel("envoyer_fichier_groupe", groupe, copie.absolutePath)
                else Noyau.appel("envoyer_fichier", pair, copie.absolutePath)
            }.getOrElse { Noyau.erreur(it.message ?: "Lecture impossible.") }
            Noyau.ecran {
                bulle(if (r.ok()) tr("Fichier proposé :") + " $nom" + echecsGroupe(r) else r.erreur())
                rafraichir()
            }
        }
    }

    override fun evenement(ev: JSONObject) {
        val t = ev.optString("type")
        val concerne = ev.optString("peer_id").let { it.isEmpty() || it == pair } || groupe.isNotEmpty()
        if (t == "peer.authenticated" && ev.optString("peer_id").let { it.isEmpty() || it == pair } && authEnCours) {
            authEnCours = false
            bulle(tr("Authentifié :") + " " + (fiche?.optString("nom") ?: "") + ". " + tr("Vous pouvez l'appeler."))
        }
        if (concerne && (t == "media.lu" || t.startsWith("message.") || t.startsWith("transfer.") || t.startsWith("peer.") ||
                t.startsWith("group.") || t == "conversation.ephemere" || t == "messages.expires")) bientot()
    }

    // ------------------------------------------------------------ sélection

    private fun cle(e: JSONObject): String? = when (e.optString("genre", "message")) {
        "fichier" -> "fichier:" + e.optString("transfer_id")
        "message" -> e.optString("id").ifEmpty { null }
        else -> null                       // appels et avis : pas sélectionnables
    }

    private fun basculer(e: JSONObject) {
        val c = cle(e) ?: return
        if (!selection.remove(c)) selection.add(c)
        majSelection()
    }

    private fun majSelection() {
        if (selection.isEmpty()) {
            title = fiche?.optString("nom") ?: title
            actionBar?.subtitle = null
            rafraichir()
        } else {
            title = "${selection.size} " + tr("sélectionné(s)")
            actionBar?.subtitle = null
        }
        invalidateOptionsMenu()
        adaptateur.notifyDataSetChanged()
    }

    private fun elementsSelectionnes() = messages.filter { cle(it) in selection }

    private fun supprimerSelection() {
        val n = selection.size
        confirmer(tr("Supprimer") + " $n " + tr("élément(s) ?"),
            "Ils disparaissent de ce téléphone ; votre correspondant garde les siens. Les fichiers reçus sont effacés du téléphone.",
            "Supprimer") {
            Noyau.async("supprimer_selection", org.json.JSONArray(selection.toList()).toString()) { r ->
                if (!r.ok()) { bulle(r.erreur()); return@async }
                bulle("${r.optInt("supprimes")} " + tr("élément(s) supprimé(s)."))
                selection.clear()
                majSelection()
            }
        }
    }

    private fun copierSelection() {
        val textes = elementsSelectionnes().filter { it.optString("genre", "message") == "message" }
            .joinToString("\n") { (if (groupe.isNotEmpty()) it.optString("auteur") + " : " else "") + it.optString("texte") }
        getSystemService(android.content.ClipboardManager::class.java)
            ?.setPrimaryClip(android.content.ClipData.newPlainText("NKUL", textes))
        bulle("Copié.")
        selection.clear(); majSelection()
    }

    @Deprecated("API de l'Activity du cadre Android")
    override fun onBackPressed() {
        if (selection.isNotEmpty()) { selection.clear(); majSelection(); return }
        @Suppress("DEPRECATION") super.onBackPressed()
    }

    override fun onCreateOptionsMenu(menu: Menu): Boolean {
        if (selection.isNotEmpty()) {
            menu.add(0, 20, 0, "Supprimer").setIcon(R.drawable.ic_supprimer).setShowAsAction(MenuItem.SHOW_AS_ACTION_ALWAYS)
            val choisis = elementsSelectionnes()
            if (choisis.any { it.optString("genre", "message") == "message" }) menu.add(0, 21, 1, "Copier")
            if (choisis.size == 1) menu.add(0, 22, 2, "Plus d'actions…")
            menu.add(0, 23, 3, "Tout sélectionner")
            menu.add(0, 24, 4, "Annuler la sélection")
            return true
        }
        if (pair.isNotEmpty()) {
            menu.add(0, 7, 0, "Appel vidéo").setIcon(R.drawable.ic_video).setShowAsAction(MenuItem.SHOW_AS_ACTION_ALWAYS)
            menu.add(0, 6, 0, "Appel vocal").setIcon(R.drawable.ic_appeler).setShowAsAction(MenuItem.SHOW_AS_ACTION_ALWAYS)
            val lien = fiche?.optString("lien") ?: ""
            if (lien == "joignable") menu.add(0, 9, 0, "Authentifier")
            if (lien == "connecté" || lien == "authentifié") menu.add(0, 10, 4, "Fermer la session")
            menu.add(0, 1, 0, "Vérifier l'identité")
            menu.add(0, 2, 1, "Messages éphémères")
            menu.add(0, 3, 2, "Renommer")
            menu.add(0, 4, 3, if (fiche?.optBoolean("bloque") == true) "Débloquer" else "Bloquer")
        } else {
            menu.add(0, 8, 0, "Infos du groupe")
            menu.add(0, 5, 0, "Inviter des correspondants")
        }
        return true
    }

    override fun onOptionsItemSelected(item: MenuItem): Boolean {
        if (selection.isNotEmpty()) {
            when (item.itemId) {
                20 -> supprimerSelection()
                21 -> copierSelection()
                22 -> elementsSelectionnes().firstOrNull()?.let { e ->
                    selection.clear(); majSelection()
                    if (e.optString("genre") == "fichier") actionsFichier(e) else actionsMessage(e)
                }
                23 -> { messages.mapNotNullTo(selection) { cle(it) }; majSelection() }
                24, android.R.id.home -> { selection.clear(); majSelection() }
                else -> return super.onOptionsItemSelected(item)
            }
            return true
        }
        when (item.itemId) {
            1 -> startActivity(Intent(this, VerificationActivity::class.java).putExtra("peer_id", pair))
            2 -> choisirEphemere()
            3 -> demanderTexte("Renommer", "Nom", fiche?.optString("nom") ?: "") { n ->
                Noyau.async("renommer", pair, n) { rafraichir() }
            }
            4 -> Noyau.async("bloquer", pair, fiche?.optBoolean("bloque") != true) { rafraichir() }
            5 -> inviter()
            8 -> startActivity(Intent(this, GroupeActivity::class.java).putExtra("group_id", groupe))
            9 -> authentifier()
            10 -> confirmer("Fermer la session ?", "Le correspondant reste dans votre liste. Il faudra l'authentifier " +
                "de nouveau avant un appel.", "Fermer") {
                Noyau.async("fermer_session", pair) { r -> bulle(if (r.ok()) "Session fermée." else r.erreur()); rafraichir() }
            }
            6, 7 -> {
                val c = fiche
                when {
                    c == null -> {}
                    c.optBoolean("bloque") -> bulle("Ce correspondant est bloqué.")
                    !c.optBoolean("authentifie") -> confirmer(tr("Authentifier") + " ${c.optString("nom")} ?",
                        "Un appel révèle votre adresse réseau : il exige d'abord une authentification (échange de " +
                        "preuves de possession de clé). Rappelez une fois « authentifié » affiché.", "Authentifier") { authentifier() }
                    else -> AppelActivity.appeler(this, pair, c.optString("nom"), item.itemId == 7)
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
        AlertDialog.Builder(this).setItems(choix.map { tr(it) }.toTypedArray()) { _, n ->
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
                "État de remise" -> AlertDialog.Builder(this).setTitle(tr("État du message"))
                    .setMessage(tr(when {
                        m.optBoolean("lu") -> "✓✓ lu — remis et lu par votre correspondant."
                        m.optBoolean("remis") -> "✓ — remis sur l'appareil de votre correspondant, pas encore lu."
                        else -> "En attente — votre correspondant est hors ligne ; le message lui sera " +
                            "remis dès qu'il sera joignable."
                    } + "\n\nUn correspondant peut désactiver l'envoi de ses confirmations de lecture."))
                    .setPositiveButton(tr("OK"), null).show()
            }
        }.show()
    }

    /** Appui long sur un fichier : ouvrir avec, enregistrer, partager. */
    private fun actionsFichier(t: JSONObject) {
        val chemin = t.optString("chemin")
        val nom = t.optString("nom")
        val present = chemin.isNotEmpty() && File(chemin).exists() && (t.optBoolean("sortant") || t.optString("etat") == "complet")
        if (!present) { bulle("Le fichier n'est pas (encore) sur ce téléphone."); return }
        val choix = arrayOf("Ouvrir avec…", "Enregistrer dans Téléchargements", "Partager")
        AlertDialog.Builder(this).setTitle(tr(nom)).setItems(choix.map { tr(it) }.toTypedArray()) { _, n ->
            when (n) {
                0 -> { if (!t.optBoolean("sortant") && t.optInt("lu_a") == 0) marquerOuvert(t); ouvrirAvec(chemin, nom) }
                1 -> enregistrer(t)
                else -> partagerFichier(chemin, nom)
            }
        }.show()
    }

    /** Toucher un fichier : photo et vidéo dans NKUL, le reste avec l'application adaptée. */
    private fun ouvrirFichier(t: JSONObject) {
        val chemin = t.optString("chemin")
        val nom = t.optString("nom")
        val mime = t.optString("mime")
        val nature = t.optString("nature")
        val entrant = !t.optBoolean("sortant")
        if (entrant && t.optString("etat") != "complet") return
        if (chemin.isEmpty() || !File(chemin).exists()) { bulle("Fichier introuvable."); return }
        // Ouvert = lu : l'expéditeur voit ✓✓ (vu, écouté ou ouvert), comme pour un texte.
        if (entrant && t.optInt("lu_a") == 0 && !Images.estAudio(nom, mime, nature)) marquerOuvert(t)
        when {
            Images.estVideo(nom, mime, nature) -> LecteurVideoActivity.ouvrir(this, chemin, null)
            Images.estImage(nom, mime) -> startActivity(Intent(this, VisionneuseActivity::class.java).putExtra("chemin", chemin))
            Images.estAudio(nom, mime, nature) -> lireAudio(t)
            else -> ouvrirAvec(chemin, nom)
        }
    }

    private fun marquerOuvert(t: JSONObject) {
        t.put("lu_a", (System.currentTimeMillis() / 1000).toInt())
        Noyau.async("media_ecoute", t.optString("transfer_id"))
    }

    private fun lireAudio(t: JSONObject) {
        val chemin = t.optString("chemin")
        val deja = LecteurAudio.enCours == chemin
        if (!LecteurAudio.basculer(chemin) { adaptateur.notifyDataSetChanged() }) {
            bulle("Ce son ne peut pas être lu sur ce téléphone."); return
        }
        if (!deja && !t.optBoolean("sortant") &&
            t.optInt("lu_a") == 0) marquerOuvert(t)
        adaptateur.notifyDataSetChanged()
    }

    private fun vignetteVideo(t: JSONObject): Bitmap? {
        val b64 = t.optString("vignette")
        val cle = t.optString("transfer_id")
        if (imagesVideo.containsKey(cle)) return imagesVideo[cle]
        if (b64.isNotEmpty()) {
            val o = runCatching { android.util.Base64.decode(b64, 0) }.getOrNull()
            val b = o?.let { BitmapFactory.decodeByteArray(it, 0, it.size) }
            imagesVideo[cle] = b
            return b
        }
        val chemin = t.optString("chemin")
        val pret = t.optBoolean("sortant") || t.optString("etat") == "complet"
        if (!pret || chemin.isEmpty() || !File(chemin).exists()) return null
        imagesVideo[cle] = null
        Noyau.fond {
            val b = runCatching {
                val r = android.media.MediaMetadataRetriever()
                try { r.setDataSource(chemin); r.getFrameAtTime(0) } finally { r.release() }
            }.getOrNull()
            Noyau.ecran { imagesVideo[cle] = b; if (b != null) adaptateur.notifyDataSetChanged() }
        }
        return null
    }

    private fun transfererMessage(m: JSONObject) {
        Noyau.async("contacts") { r ->
            val gens = (r.optJSONArray("contacts") ?: JSONArray()).objets()
                .filter { it.optString("peer_id") != pair && !it.optBoolean("bloque") }
            if (gens.isEmpty()) { bulle("Aucun autre correspondant."); return@async }
            AlertDialog.Builder(this).setTitle(tr("Transférer à…"))
                .setItems(gens.map { it.optString("nom") }.toTypedArray()) { _, n ->
                    Noyau.async("transferer", m.optString("id"), gens[n].optString("peer_id")) { res ->
                        bulle(if (res.ok()) "Transféré à ${gens[n].optString("nom")}." else res.erreur())
                    }
                }.setNegativeButton(tr("Annuler"), null).show()
        }
    }

    private fun choisirEphemere() {
        val durees = intArrayOf(0, 30, 300, 3600, 86400, 604800)
        val libelles = durees.map { if (it == 0) "Désactivés" else dureeLibelle(it) }.toTypedArray()
        AlertDialog.Builder(this).setTitle(tr("Les messages s'effacent après…")).setItems(libelles.map { tr(it) }.toTypedArray()) { _, n ->
            Noyau.async("ephemere", pair, durees[n]) { r -> if (!r.ok()) bulle(r.erreur()); rafraichir() }
        }.show()
    }

    private fun inviter() {
        Noyau.async("contacts") { r ->
            val gens = (r.optJSONArray("contacts") ?: JSONArray()).objets().filter { it.optBoolean("authentifie") }
            if (gens.isEmpty()) { bulle("Aucun correspondant authentifié à inviter."); return@async }
            val coches = BooleanArray(gens.size)
            AlertDialog.Builder(this).setTitle(tr("Inviter dans le groupe"))
                .setMultiChoiceItems(gens.map { it.optString("nom") }.toTypedArray(), coches) { _, n, oui -> coches[n] = oui }
                .setPositiveButton(tr("Inviter")) { _, _ ->
                    val choisis = gens.filterIndexed { n, _ -> coches[n] }.map { it.optString("peer_id") }
                    if (choisis.isNotEmpty()) Noyau.async("inviter", groupe, JSONArray(choisis).toString()) { res ->
                        bulle(if (res.ok()) bilanInvitation(res) else res.erreur())
                    }
                }.setNegativeButton(tr("Annuler"), null).show()
        }
    }

    private inner class Adaptateur : BaseAdapter() {
        override fun getCount() = messages.size
        override fun getItem(p: Int) = messages[p]
        override fun getItemId(p: Int) = p.toLong()

        override fun getView(p: Int, recyclee: View?, parent: ViewGroup?): View {
            val m = messages[p]
            val ctx = this@ConversationActivity
            when (m.optString("genre", "message")) {
                "appel" -> return ligneAppel(m)
                "notice" -> return ctx.texte(m.optString("texte"), 12.5f, R.color.discret).apply {
                    gravity = Gravity.CENTER; setPadding(dp(24), dp(6), dp(24), dp(6))
                }
            }
            val moi = m.optBoolean("sortant")
            val boite = ctx.colonne(4).apply {
                background = fond(if (moi) R.color.bulle_moi else R.color.bulle_lui, 14, if (moi) null else R.color.ligne)
                setPadding(dp(12), dp(8), dp(12), dp(6))
            }
            if (groupe.isNotEmpty() && !moi) boite.ajouter(ctx.texte(m.optString("auteur"), 12.5f, R.color.accent_texte, gras = true, brut = true))
            val meta = android.text.SpannableStringBuilder(heure(m.optDouble("heure")))
            if (m.optString("genre") == "fichier") {
                corpsFichier(m, boite)
                if (moi) {
                    val etat = m.optString("etat")
                    val (signe, couleurId) = when {
                        m.optInt("lu_a") > 0 -> {
                            val (n, mi, na) = Triple(m.optString("nom"), m.optString("mime"), m.optString("nature"))
                            when {
                                Images.estAudio(n, mi, na) -> "✓✓ écouté"
                                Images.estVideo(n, mi, na) || Images.estImage(n, mi) -> "✓✓ vu"
                                else -> "✓✓ ouvert"
                            } to R.color.accent_texte
                        }
                        etat == "complet" -> "✓" to R.color.ardoise
                        etat == "refusé" -> "refusé" to R.color.danger
                        etat == "échoué" -> "échec" to R.color.danger
                        else -> "en attente" to R.color.attente
                    }
                    coche(meta, signe, couleurId)
                }
            } else {
                val corps = when (m.optString("type")) {
                    "text" -> m.optString("texte")
                    else -> "📎 " + m.optString("texte").ifEmpty { m.optString("nature", "fichier") }
                }
                boite.ajouter(ctx.texte(corps, 15.5f, brut = true))
                if (m.optLong("expire_a") > 0) meta.append("  ⏱")
                if (moi && groupe.isEmpty()) {
                    // en attente · ✓ remis · ✓✓ lu — la convention du PC, en couleur
                    val (signe, couleurId) = when {
                        m.optBoolean("lu") -> "✓✓ lu" to R.color.accent_texte
                        m.optBoolean("remis") -> "✓" to R.color.ardoise
                        else -> "en attente" to R.color.attente
                    }
                    coche(meta, signe, couleurId)
                }
            }
            boite.ajouter(ctx.texte(meta, 11.5f, R.color.discret).apply { gravity = Gravity.END })

            val rangee = LinearLayout(ctx).apply {
                gravity = if (moi) Gravity.END else Gravity.START
                setPadding(if (moi) dp(48) else 0, dp(3), if (moi) 0 else dp(48), dp(3))
                addView(boite, LinearLayout.LayoutParams(WRAP, WRAP))
            }
            // L'appui long doit marcher partout dans la bulle — photo, lecteur, texte —
            // sinon ces vues l'avalent et la sélection ne démarre jamais.
            if (cle(m) != null) appuiLong(rangee) { basculer(m) }
            if (selection.isEmpty()) return rangee
            // Mode sélection : un voile capte les touchers (photo, lecteur…) et marque les éléments choisis.
            val choisi = cle(m) in selection
            return android.widget.FrameLayout(ctx).apply {
                addView(rangee)
                addView(View(ctx).apply {
                    if (choisi) setBackgroundColor(android.graphics.Color.argb(70, 30, 140, 130))
                    setOnClickListener { basculer(m) }
                    setOnLongClickListener { basculer(m); true }
                }, android.widget.FrameLayout.LayoutParams(MATCH, MATCH))
            }
        }

        /**
         * Appui long sur les seules vues qui captent déjà le toucher (vignette,
         * bouton de lecture…). Les autres le laissent remonter jusqu'à la liste.
         * En poser un sur une image « non cliquable » la rendait sourde au simple
         * toucher : la vidéo ne s'ouvrait plus.
         */
        private fun appuiLong(v: View, action: () -> Unit) {
            if (v.isClickable) v.setOnLongClickListener { action(); true }
            if (v is ViewGroup) for (i in 0 until v.childCount) appuiLong(v.getChildAt(i), action)
        }

        private fun coche(meta: android.text.SpannableStringBuilder, signe: String, couleurId: Int) {
            val debut = meta.length + 2
            meta.append("  ").append(signe)
            meta.setSpan(android.text.style.ForegroundColorSpan(couleur(couleurId)), debut, meta.length, 0)
            meta.setSpan(android.text.style.StyleSpan(android.graphics.Typeface.BOLD), debut, meta.length, 0)
            meta.setSpan(android.text.style.RelativeSizeSpan(1.25f), debut, meta.length, 0)
        }

        private fun ligneAppel(a: JSONObject): View {
            val ctx = this@ConversationActivity
            val sortant = a.optBoolean("sortant")
            val issue = a.optString("issue")
            val duree = a.optInt("duree_s")
            val genre = if (a.optBoolean("video")) "Appel vidéo" else "Appel"
            val (libelle, couleurId) = when {
                duree > 0 -> "📞 $genre ${if (sortant) "émis" else "reçu"} · ${LecteurAudio.format(duree * 1000)}" to R.color.ardoise
                !sortant && (issue == "manque" || issue == "manqué" || issue.isEmpty()) -> "📞 $genre manqué" to R.color.danger
                issue == "refuse" || issue == "refusé" -> "📞 $genre refusé" to R.color.discret
                else -> "📞 $genre ${if (sortant) "sans réponse" else "reçu"}" to R.color.discret
            }
            return ctx.texte("$libelle  ·  ${heure(a.optDouble("heure"))}", 12.5f, couleurId).apply {
                gravity = Gravity.CENTER; setPadding(dp(24), dp(6), dp(24), dp(6))
            }
        }

        /** Le contenu d'une bulle de fichier : photo, vidéo, son, ou document. */
        private fun corpsFichier(t: JSONObject, boite: LinearLayout) {
            val ctx = this@ConversationActivity
            val nom = t.optString("nom")
            val mime = t.optString("mime")
            val nature = t.optString("nature")
            val etat = t.optString("etat")
            val chemin = t.optString("chemin")
            val entrant = !t.optBoolean("sortant")
            val present = chemin.isNotEmpty() && (!entrant || etat == "complet") && File(chemin).exists()
            val largeur = dp(220)

            when {
                Images.estAudio(nom, mime, nature) && present -> {
                    val l = ctx.ligne(6)
                    val joue = LecteurAudio.enCours == chemin
                    val b = ctx.boutonIcone(if (joue && LecteurAudio.joue) R.drawable.ic_pause else R.drawable.ic_lecture,
                        "Lire", R.color.petrole) { lireAudio(t) }
                    l.addView(b, LinearLayout.LayoutParams(dp(40), dp(40)))
                    val col = ctx.colonne(0)
                    val barre = SeekBar(ctx).apply {
                        max = if (joue) maxOf(1, LecteurAudio.duree) else 1000
                        progress = if (joue) LecteurAudio.position else 0
                        isEnabled = joue
                        setOnSeekBarChangeListener(object : SeekBar.OnSeekBarChangeListener {
                            override fun onProgressChanged(s: SeekBar, v: Int, parUtilisateur: Boolean) {
                                if (parUtilisateur && LecteurAudio.enCours == chemin) LecteurAudio.aller(v)
                            }
                            override fun onStartTrackingTouch(s: SeekBar) {}
                            override fun onStopTrackingTouch(s: SeekBar) {}
                        })
                    }
                    col.ajouter(barre)
                    val dureeS = t.optDouble("duree_s")
                    val titre = when (nature) { "vocal" -> "Message vocal"; "repondeur" -> "Message du répondeur"; else -> nom }
                    val temps = ctx.texte(if (joue) LecteurAudio.format(LecteurAudio.position) + " / " + LecteurAudio.format(LecteurAudio.duree)
                        else titre + (if (dureeS > 0) " · " + LecteurAudio.format((dureeS * 1000).toInt()) else ""), 12f, R.color.ardoise)
                        .apply { maxLines = 1 }
                    col.ajouter(temps)
                    l.ajouter(col, dp(170), WRAP)
                    boite.ajouter(l)
                    if (joue) { barreActive = barre; tempsActif = temps; boutonActif = b }
                }
                Images.estImage(nom, mime) && present -> {
                    val img = Images.charger(chemin, 480)
                    if (img != null) boite.ajouter(imageCliquable(img, largeur, null) { ouvrirFichier(t) })
                    else boite.ajouter(ctx.texte("🖼 $nom", 15f))
                }
                Images.estVideo(nom, mime, nature) && (present || t.optString("vignette").isNotEmpty()) -> {
                    val img = vignetteVideo(t)
                    val dureeS = t.optDouble("duree_s")
                    val legende = "▶" + (if (dureeS > 0) "  " + LecteurAudio.format((dureeS * 1000).toInt()) else "")
                    if (img != null) boite.ajouter(imageCliquable(img, largeur, legende) { ouvrirFichier(t) })
                    else boite.ajouter(ctx.texte("🎬 ${if (nature == "video") "Message vidéo" else nom}  $legende", 15f).apply {
                        setOnClickListener { ouvrirFichier(t) }
                    })
                }
                else -> {
                    val icone = when {
                        Images.estImage(nom, mime) -> "🖼"
                        Images.estVideo(nom, mime, nature) -> "🎬"
                        Images.estAudio(nom, mime, nature) -> "🎤"
                        else -> "📄"
                    }
                    boite.ajouter(ctx.texte("$icone $nom", 15f, gras = true, brut = true).apply {
                        maxLines = 2
                        if (present) setOnClickListener { ouvrirFichier(t) }
                    })
                }
            }
            if (!(Images.estAudio(nom, mime, nature) && present))
                boite.ajouter(ctx.texte(tailleLibelle(t.optLong("taille")) + if (present && !Images.estImage(nom, mime) &&
                    !Images.estVideo(nom, mime, nature)) "  ·  toucher pour ouvrir" else "", 11.5f, R.color.discret))
            if (entrant) when (etat) {
                "offert" -> {
                    boite.ajouter(ctx.texte("Fichier proposé — à vous de l'accepter.", 12.5f, R.color.attente))
                    val l = ctx.ligne(8)
                    l.ajouter(ctx.bouton("Accepter") { repondre(t, true) }, WRAP)
                    l.ajouter(ctx.bouton("Refuser", principal = false) { repondre(t, false) }, WRAP)
                    boite.ajouter(l)
                }
                "accepté" -> boite.ajouter(android.widget.ProgressBar(ctx, null, android.R.attr.progressBarStyleHorizontal).apply {
                    max = 1000; progress = (t.optDouble("progres") * 1000).toInt()
                }, largeur, WRAP)
                "refusé" -> boite.ajouter(ctx.texte("Refusé.", 12.5f, R.color.discret))
                "échoué" -> boite.ajouter(ctx.texte("Réception échouée.", 12.5f, R.color.danger))
            }
        }

        private fun imageCliquable(img: Bitmap, largeur: Int, legende: String?, action: () -> Unit): View {
            val ctx = this@ConversationActivity
            val hauteur = (largeur * img.height / img.width.toFloat()).toInt().coerceIn(dp(90), dp(320))
            val cadre = android.widget.FrameLayout(ctx)
            cadre.addView(ImageView(ctx).apply {
                setImageBitmap(img)
                scaleType = ImageView.ScaleType.CENTER_CROP
                clipToOutline = true
                background = fond(R.color.surface_alt, 10)
            }, android.widget.FrameLayout.LayoutParams(largeur, hauteur))
            if (legende != null) cadre.addView(ctx.texte(legende, 15f, R.color.blanc, gras = true).apply {
                background = fond(R.color.voile, 18)
                setPadding(dp(12), dp(6), dp(12), dp(6))
            }, android.widget.FrameLayout.LayoutParams(WRAP, WRAP, Gravity.CENTER))
            cadre.setOnClickListener { action() }
            return cadre
        }
    }

    companion object {
        const val CHOIX_FICHIER = 41
        const val PHOTO = 42
        const val DROIT_CAMERA = 43
        const val DROIT_MICRO = 44
        fun tailleLibelle(o: Long): String = when {
            o < 1024 -> "$o o"
            o < 1024 * 1024 -> "${o / 1024} Ko"
            else -> String.format(java.util.Locale.FRANCE, "%.1f Mo", o / 1048576.0)
        }
    }
}
