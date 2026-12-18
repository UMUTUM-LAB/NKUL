// NKUL pour Android — Auteur : Metsiem Éric Gabriel
package cm.umutum.nkul

import android.app.Activity
import android.app.AlertDialog
import android.content.Intent
import android.net.Uri
import android.os.Bundle
import android.provider.OpenableColumns
import org.json.JSONArray
import java.io.File

/** Ce qu'une autre application a confié à NKUL : un texte et/ou des fichiers recopiés. */
class Partage(val texte: String?, val fichiers: List<File>)

/**
 * « Partager » vers NKUL depuis la galerie, le gestionnaire de fichiers ou un
 * navigateur : on choisit le correspondant, NKUL envoie. Une carte NKUL
 * (texte « NKUL1: … ») ouvre l'ajout de correspondant.
 */
class PartageActivity : Activity() {
    override fun onCreate(etat: Bundle?) {
        super.onCreate(etat)
        setContentView(colonne(marge = 24).ajouter(texte("Préparation du partage…", 15f, R.color.ardoise)))
        val enAttente = Noyau.partageEnAttente
        if (intent.getBooleanExtra("reprise", false) && enAttente != null) {
            Noyau.partageEnAttente = null
            poursuivre(enAttente); return
        }
        val texte = intent.getStringExtra(Intent.EXTRA_TEXT)?.trim()?.takeIf { it.isNotEmpty() }
        val flux = flux(intent)
        if (texte == null && flux.isEmpty()) { finish(); return }
        // Les droits de lecture accordés par l'autre application ne survivent pas
        // à cet écran : les fichiers sont recopiés tout de suite.
        Noyau.fond {
            val copies = flux.mapNotNull { copier(it) }
            Noyau.ecran {
                if (flux.isNotEmpty() && copies.isEmpty() && texte == null) {
                    bulle("Impossible de lire le fichier partagé."); finish(); return@ecran
                }
                val p = Partage(texte, copies)
                if (Noyau.ouvert) poursuivre(p) else {
                    // Le nœud est fermé : on le déverrouille d'abord, puis on revient ici.
                    Noyau.partageEnAttente = p
                    startActivity(Intent(this, MainActivity::class.java).addFlags(Intent.FLAG_ACTIVITY_NEW_TASK))
                    finish()
                }
            }
        }
    }

    private fun flux(i: Intent): List<Uri> {
        val liste = mutableListOf<Uri>()
        @Suppress("DEPRECATION")
        when (i.action) {
            Intent.ACTION_SEND -> (i.getParcelableExtra<Uri>(Intent.EXTRA_STREAM))?.let { liste.add(it) }
            Intent.ACTION_SEND_MULTIPLE -> i.getParcelableArrayListExtra<Uri>(Intent.EXTRA_STREAM)?.let { liste.addAll(it) }
        }
        if (liste.isEmpty()) i.clipData?.let { c -> for (n in 0 until c.itemCount) c.getItemAt(n).uri?.let { liste.add(it) } }
        return liste.distinct().take(20)
    }

    private fun copier(uri: Uri): File? = runCatching {
        var nom = "fichier"
        contentResolver.query(uri, arrayOf(OpenableColumns.DISPLAY_NAME), null, null, null)?.use {
            if (it.moveToFirst()) nom = it.getString(0) ?: nom
        }
        if (!nom.contains('.')) {
            val ext = android.webkit.MimeTypeMap.getSingleton().getExtensionFromMimeType(contentResolver.getType(uri))
            if (ext != null) nom = "$nom.$ext"
        }
        val dossier = File(cacheDir, "envois/" + System.nanoTime()).apply { mkdirs() }
        val f = File(dossier, nom.replace("/", "_"))
        contentResolver.openInputStream(uri)!!.use { i -> f.outputStream().use { i.copyTo(it) } }
        f
    }.getOrNull()

    private fun poursuivre(p: Partage) {
        val t = p.texte
        if (p.fichiers.isEmpty() && t != null && t.startsWith("NKUL1:")) {
            startActivity(Intent(this, AjoutActivity::class.java).putExtra(Intent.EXTRA_TEXT, t))
            finish(); return
        }
        Noyau.async("contacts") { r ->
            val gens = (r.optJSONArray("contacts") ?: JSONArray()).objets().filter { !it.optBoolean("bloque") }
            if (gens.isEmpty()) { bulle("Aucun correspondant à qui l'envoyer."); finish(); return@async }
            val quoi = when {
                p.fichiers.size > 1 -> "${p.fichiers.size} fichiers"
                p.fichiers.size == 1 -> p.fichiers[0].name
                else -> "ce texte"
            }
            AlertDialog.Builder(this).setTitle(tr("Envoyer $quoi à…"))
                .setItems(gens.map { it.optString("nom") }.toTypedArray()) { _, n -> envoyer(p, gens[n].optString("peer_id"), gens[n].optString("nom")) }
                .setNegativeButton(tr("Annuler")) { _, _ -> finish() }
                .setOnCancelListener { finish() }
                .show()
        }
    }

    private fun envoyer(p: Partage, pair: String, nom: String) {
        Noyau.fond {
            val erreurs = mutableListOf<String>()
            p.texte?.let { val r = Noyau.appel("envoyer", pair, it); if (!r.ok()) erreurs.add(r.erreur()) }
            for (f in p.fichiers) { val r = Noyau.appel("envoyer_fichier", pair, f.absolutePath); if (!r.ok()) erreurs.add(r.erreur()) }
            Noyau.ecran {
                bulle(if (erreurs.isEmpty()) "Envoyé à $nom." else erreurs.first())
                startActivity(Intent(this, ConversationActivity::class.java).putExtra("peer_id", pair).putExtra("nom", nom))
                finish()
            }
        }
    }
}
