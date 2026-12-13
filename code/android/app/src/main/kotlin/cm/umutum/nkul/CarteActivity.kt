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
        racine.ajouter(bouton("Partager l'image de ma carte") { image(partager = true) })
        racine.ajouter(bouton("Enregistrer l'image dans la galerie", principal = false) { image(partager = false) })
        racine.ajouter(bouton("Partager le texte de ma carte", principal = false) { partager() })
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
            nomMoi = r.optString("nom")
            empreinteMoi = r.optString("empreinte")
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

    private var nomMoi = ""
    private var empreinteMoi = ""

    /**
     * L'image de la carte, comme sur PC : nom, empreinte et code QR, lisible par
     * un humain autant que par NKUL (PC ou téléphone : « Charger une carte »).
     */
    private fun image(partager: Boolean) {
        if (texteCarte.isEmpty()) return
        Noyau.fond {
            val uri = runCatching {
                val l = 1000; val h = 680
                val b = Bitmap.createBitmap(l, h, Bitmap.Config.ARGB_8888)
                val c = android.graphics.Canvas(b)
                c.drawColor(Color.rgb(228, 233, 229))
                val p = android.graphics.Paint(android.graphics.Paint.ANTI_ALIAS_FLAG)
                p.color = Color.rgb(20, 83, 94); c.drawRect(0f, 0f, l.toFloat(), 90f, p)
                p.color = Color.WHITE; p.textSize = 40f; p.typeface = android.graphics.Typeface.DEFAULT_BOLD
                c.drawText("NKUL — carte d'identité", 40f, 60f, p)
                p.color = Color.rgb(16, 21, 25); p.textSize = 44f
                c.drawText(nomMoi.take(22), 40f, 170f, p)
                p.typeface = android.graphics.Typeface.DEFAULT; p.textSize = 24f; p.color = Color.rgb(90, 102, 114)
                c.drawText("Empreinte", 40f, 230f, p)
                p.typeface = android.graphics.Typeface.MONOSPACE; p.textSize = 30f; p.color = Color.rgb(20, 83, 94)
                empreinteMoi.chunked(24).forEachIndexed { n, morceau -> c.drawText(morceau, 40f, 272f + n * 40f, p) }
                p.typeface = android.graphics.Typeface.DEFAULT; p.textSize = 22f; p.color = Color.rgb(90, 102, 114)
                listOf("Chargez cette image dans NKUL", "(« Ajouter » › « Charger une carte »),",
                    "puis comparez les six mots de vive voix.").forEachIndexed { n, ligne ->
                    c.drawText(ligne, 40f, 560f + n * 32f, p)
                }
                val code = qr(texteCarte, 520)
                c.drawBitmap(code, null, android.graphics.Rect(450, 120, 970, 640), null)
                val valeurs = android.content.ContentValues().apply {
                    put(android.provider.MediaStore.MediaColumns.DISPLAY_NAME, "Carte NKUL — ${nomMoi.ifBlank { "moi" }}.png")
                    put(android.provider.MediaStore.MediaColumns.MIME_TYPE, "image/png")
                    if (android.os.Build.VERSION.SDK_INT >= 29)
                        put(android.provider.MediaStore.MediaColumns.RELATIVE_PATH, "Pictures/NKUL")
                }
                val u = contentResolver.insert(android.provider.MediaStore.Images.Media.EXTERNAL_CONTENT_URI, valeurs)!!
                contentResolver.openOutputStream(u)!!.use { b.compress(Bitmap.CompressFormat.PNG, 100, it) }
                u
            }.getOrNull()
            Noyau.ecran {
                when {
                    uri == null -> bulle("Image impossible à enregistrer.")
                    partager -> startActivity(Intent.createChooser(Intent(Intent.ACTION_SEND).setType("image/png")
                        .putExtra(Intent.EXTRA_STREAM, uri).addFlags(Intent.FLAG_GRANT_READ_URI_PERMISSION),
                        "Partager ma carte NKUL"))
                    else -> bulle("Carte enregistrée dans la galerie (Images › NKUL).")
                }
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
