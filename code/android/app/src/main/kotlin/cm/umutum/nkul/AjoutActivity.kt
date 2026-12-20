// NKUL pour Android — © Metsiem Éric Gabriel
package cm.umutum.nkul

import android.content.ClipboardManager
import android.content.Intent
import com.google.zxing.integration.android.IntentIntegrator
import org.json.JSONObject

/**
 * Ajouter un correspondant : en scannant le code QR de sa carte (le plus sûr et
 * le plus simple), en collant le texte de sa carte, ou par son identifiant.
 */
class AjoutActivity : EcranNkul() {
    private val nomCarte by lazy { champ("Son nom (facultatif : celui de sa carte sinon)") }
    private val texteCarte by lazy { champ("NKUL1:…", multiligne = true, mono = true) }

    override fun construire() {
        title = "Ajouter un correspondant"
        val racine = colonne(14, 16)

        racine.ajouter(encadre(
            titre("Scanner sa carte"),
            sousTitre("Demandez-lui d'ouvrir « Ma carte » sur son appareil, puis visez le code QR. " +
                "Sa clé et son adresse sont lues d'un coup ; sa signature est vérifiée."),
            bouton("Scanner le code QR") { scanner() }
        ))

        racine.ajouter(encadre(
            titre("Charger une carte reçue"),
            sousTitre("L'image de sa carte (envoyée par message, capture d'écran, photo du QR) ou un " +
                "fichier texte de carte. Les cartes produites par NKUL sur PC se chargent telles quelles."),
            bouton("Choisir l'image ou le fichier", principal = false) { choisirCarte() }
        ))

        val recu = intent.getStringExtra(Intent.EXTRA_TEXT)?.trim()
        if (recu != null && recu.startsWith("NKUL1:")) texteCarte.setText(recu)
        else presseCarte()?.let { texteCarte.setText(it) }
        racine.ajouter(encadre(
            titre("Coller le texte de sa carte"),
            sousTitre("Une carte reçue par un autre moyen commence par « NKUL1: ». Elle est signée : " +
                "une carte modifiée en chemin est refusée."),
            nomCarte, texteCarte,
            bouton("Ajouter par la carte") { importer(texteCarte.text.toString(), nomCarte.text.toString()) }
        ))

        val nom = champ("Son nom")
        val ident = champ("Identifiant (64 caractères)", mono = true)
        val adresse = champ("Adresse hôte:port (facultative)", mono = true)
        racine.ajouter(encadre(
            titre("Par son identifiant"),
            sousTitre("Sans adresse, NKUL le cherche sur le réseau local, puis dans l'annuaire réparti."),
            nom, ident, adresse,
            bouton("Ajouter", principal = false) {
                Noyau.async("ajouter", nom.text.toString(), ident.text.toString(), adresse.text.toString()) { r ->
                    termine(r)
                }
            }
        ))
        setContentView(defilant(racine))
    }

    private fun presseCarte(): String? {
        val cm = getSystemService(ClipboardManager::class.java) ?: return null
        val t = runCatching { cm.primaryClip?.getItemAt(0)?.text?.toString()?.trim() }.getOrNull()
        return t?.takeIf { it.startsWith("NKUL1:") }
    }

    private fun scanner() {
        IntentIntegrator(this)
            .setDesiredBarcodeFormats(IntentIntegrator.QR_CODE)
            .setPrompt("Visez le code QR de la carte NKUL")
            .setBeepEnabled(false)
            .setOrientationLocked(false)
            .initiateScan()
    }

    private fun choisirCarte() {
        val i = Intent(Intent.ACTION_OPEN_DOCUMENT).addCategory(Intent.CATEGORY_OPENABLE).setType("*/*")
            .putExtra(Intent.EXTRA_MIME_TYPES, arrayOf("image/*", "text/*", "application/octet-stream"))
        startActivityForResult(i, CHOIX_CARTE)
    }

    /** Lit le QR d'une image (zxing) ou le texte d'un fichier, puis importe la carte. */
    private fun lireCarte(uri: android.net.Uri) {
        Noyau.fond {
            val texte = runCatching {
                val type = contentResolver.getType(uri) ?: ""
                if (type.startsWith("image/")) lireQr(uri)
                else contentResolver.openInputStream(uri)!!.use { it.readBytes().toString(Charsets.UTF_8) }
                    .let { t -> Regex("NKUL1:[^\\s]+").find(t)?.value }
            }.getOrNull()
            Noyau.ecran {
                if (texte == null || !texte.startsWith("NKUL1:")) bulle("Aucune carte NKUL lisible dans ce fichier. " +
                    "Une capture d'écran nette du QR fonctionne mieux qu'une photo.")
                else importer(texte, nomCarte.text.toString())
            }
        }
    }

    private fun lireQr(uri: android.net.Uri): String? {
        val options = android.graphics.BitmapFactory.Options().apply { inJustDecodeBounds = true }
        contentResolver.openInputStream(uri)!!.use { android.graphics.BitmapFactory.decodeStream(it, null, options) }
        var echelle = 1
        while (maxOf(options.outWidth, options.outHeight) / echelle > 2000) echelle *= 2
        val image = contentResolver.openInputStream(uri)!!.use {
            android.graphics.BitmapFactory.decodeStream(it, null, android.graphics.BitmapFactory.Options().apply { inSampleSize = echelle })
        } ?: return null
        val pixels = IntArray(image.width * image.height)
        image.getPixels(pixels, 0, image.width, 0, 0, image.width, image.height)
        val source = com.google.zxing.RGBLuminanceSource(image.width, image.height, pixels)
        val indices = mapOf(com.google.zxing.DecodeHintType.TRY_HARDER to true,
            com.google.zxing.DecodeHintType.POSSIBLE_FORMATS to listOf(com.google.zxing.BarcodeFormat.QR_CODE))
        val lecteur = com.google.zxing.MultiFormatReader()
        return runCatching { lecteur.decode(com.google.zxing.BinaryBitmap(com.google.zxing.common.HybridBinarizer(source)), indices).text }
            .recoverCatching { lecteur.decode(com.google.zxing.BinaryBitmap(com.google.zxing.common.GlobalHistogramBinarizer(source)), indices).text }
            .getOrNull()
    }

    @Deprecated("API de l'Activity du cadre Android")
    override fun onActivityResult(requestCode: Int, resultCode: Int, data: Intent?) {
        if (requestCode == CHOIX_CARTE) {
            if (resultCode == RESULT_OK) data?.data?.let { lireCarte(it) }
            return
        }
        val r = IntentIntegrator.parseActivityResult(requestCode, resultCode, data)
        if (r == null) { super.onActivityResult(requestCode, resultCode, data); return }
        val contenu = r.contents ?: return
        if (!contenu.startsWith("NKUL1:")) { bulle("Ce code QR n'est pas une carte NKUL."); return }
        importer(contenu, nomCarte.text.toString())
    }

    private fun importer(texte: String, nom: String) {
        if (texte.isBlank()) { bulle("Collez d'abord le texte de la carte."); return }
        Noyau.async("importer_carte", texte.trim(), nom.trim()) { termine(it) }
    }

    /** Ajouté : on propose aussitôt de comparer les six mots, pendant qu'on est ensemble. */
    private fun termine(r: JSONObject) {
        if (!r.ok()) { bulle(r.erreur()); return }
        val pid = r.optString("peer_id")
        r.optString("message").takeIf { it.isNotBlank() }?.let { bulle(it) }
        val suite = {
            startActivity(Intent(this, VerificationActivity::class.java).putExtra("peer_id", pid).putExtra("apres_ajout", true))
            finish()
        }
        if (r.has("joignable") && !r.optBoolean("joignable")) {
            // Enregistré, mais pas joint : on dit pourquoi, et ce qui peut marcher.
            android.app.AlertDialog.Builder(this).setTitle(tr("Ajouté, mais pas encore joint"))
                .setMessage(r.optString("raison") + "\n\n" + tr("Ce qui marche souvent :") + "\n" +
                    tr("• Faites charger VOTRE carte par lui : si son côté bloque l'entrée, sa connexion vers vous passera peut-être.") + "\n" +
                    tr("• Rejoignez le même point d'accès (Réglages › Wi-Fi sans routeur) : un téléphone ouvre le réseau, l'autre le rejoint.") + "\n" +
                    tr("• Sur PC, autorisez NKUL dans le pare-feu de Windows pour tous les réseaux (proposé au démarrage)."))
                .setPositiveButton(tr("Continuer")) { _, _ -> suite() }
                .setNeutralButton(tr("Montrer ma carte")) { _, _ ->
                    startActivity(Intent(this, CarteActivity::class.java)); finish()
                }
                .setCancelable(false).show()
        } else suite()
    }

    companion object { const val CHOIX_CARTE = 71 }
}
