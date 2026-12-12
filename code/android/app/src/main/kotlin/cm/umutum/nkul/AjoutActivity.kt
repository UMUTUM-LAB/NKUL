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

    @Deprecated("API de l'Activity du cadre Android")
    override fun onActivityResult(requestCode: Int, resultCode: Int, data: Intent?) {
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
        startActivity(Intent(this, VerificationActivity::class.java).putExtra("peer_id", pid).putExtra("apres_ajout", true))
        finish()
    }
}
