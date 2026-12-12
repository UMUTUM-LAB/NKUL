// NKUL pour Android — © Metsiem Éric Gabriel
package cm.umutum.nkul

import android.content.ClipData
import android.content.ClipboardManager
import android.content.Intent
import android.graphics.Bitmap
import android.graphics.Color
import android.view.Gravity
import android.widget.ImageView
import android.widget.LinearLayout
import com.google.zxing.BarcodeFormat
import com.google.zxing.EncodeHintType
import com.google.zxing.qrcode.QRCodeWriter
import com.google.zxing.qrcode.decoder.ErrorCorrectionLevel

/**
 * Ma carte : le code QR que l'on fait scanner, et son texte à partager. La
 * carte est signée par votre clé ; elle porte votre nom, votre identifiant et
 * l'adresse où vous joindre.
 */
class CarteActivity : EcranNkul() {
    private var texteCarte = ""
    private lateinit var image: ImageView
    private lateinit var infos: LinearLayout

    override fun construire() {
        title = "Ma carte"
        val racine = colonne(14, 16)
        image = ImageView(this).apply {
            adjustViewBounds = true
            setBackgroundColor(Color.WHITE)
            setPadding(dp(14), dp(14), dp(14), dp(14))
        }
        val cadre = LinearLayout(this).apply { gravity = Gravity.CENTER }
        cadre.addView(image, LinearLayout.LayoutParams(dp(290), dp(290)))
        racine.ajouter(cadre)
        infos = colonne(6)
        racine.ajouter(encadre(infos))
        racine.ajouter(bouton("Partager le texte de ma carte") { partager() })
        racine.ajouter(bouton("Copier", principal = false) {
            getSystemService(ClipboardManager::class.java)?.setPrimaryClip(ClipData.newPlainText("Carte NKUL", texteCarte))
            bulle("Carte copiée.")
        })
        racine.ajouter(sousTitre("La carte ne contient aucun secret : la montrer ou la publier ne met rien en danger. " +
            "Vos correspondants compareront ensuite les six mots avec vous."))
        setContentView(defilant(racine))
    }

    override fun rafraichir() {
        Noyau.async("carte", "") { r ->
            if (!r.ok()) { bulle(r.erreur()); return@async }
            texteCarte = r.optString("texte")
            Noyau.fond {
                val b = runCatching { qr(texteCarte, 900) }.getOrNull()
                Noyau.ecran { if (b != null) image.setImageBitmap(b) }
            }
        }
        Noyau.async("moi") { r ->
            if (!r.ok()) return@async
            infos.removeAllViews()
            infos.ajouter(titre(r.optString("nom")))
            infos.ajouter(sousTitre("Empreinte"))
            infos.ajouter(texte(r.optString("empreinte"), 15f, R.color.accent_texte, mono = true))
            infos.ajouter(sousTitre("Identifiant"))
            infos.ajouter(texte(r.optString("peer_id"), 12.5f, mono = true).apply { setTextIsSelectable(true) })
            val adresse = r.optString("adresse")
            if (adresse.isNotBlank() && adresse != "null") {
                infos.ajouter(sousTitre("Adresse"))
                infos.ajouter(texte(adresse, 13f, mono = true))
            }
        }
    }

    private fun partager() {
        if (texteCarte.isEmpty()) return
        val i = Intent(Intent.ACTION_SEND).setType("text/plain").putExtra(Intent.EXTRA_TEXT, texteCarte)
        startActivity(Intent.createChooser(i, "Partager ma carte NKUL"))
    }

    companion object {
        fun qr(texte: String, taille: Int): Bitmap {
            val indices = mapOf(EncodeHintType.ERROR_CORRECTION to ErrorCorrectionLevel.M, EncodeHintType.MARGIN to 1)
            val m = QRCodeWriter().encode(texte, BarcodeFormat.QR_CODE, taille, taille, indices)
            val pixels = IntArray(m.width * m.height)
            for (y in 0 until m.height) for (x in 0 until m.width)
                pixels[y * m.width + x] = if (m.get(x, y)) Color.BLACK else Color.WHITE
            return Bitmap.createBitmap(pixels, m.width, m.height, Bitmap.Config.ARGB_8888)
        }
    }
}
