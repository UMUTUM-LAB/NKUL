// NKUL pour Android — Auteur : Metsiem Éric Gabriel
package cm.umutum.nkul

import android.app.Activity
import android.content.Context
import android.content.Intent
import android.graphics.Bitmap
import android.graphics.BitmapFactory
import android.graphics.Color
import android.graphics.Matrix
import android.media.MediaPlayer
import android.os.Bundle
import android.view.GestureDetector
import android.view.Gravity
import android.view.MotionEvent
import android.view.ScaleGestureDetector

import android.widget.FrameLayout
import android.widget.ImageView
import android.widget.MediaController
import android.widget.VideoView
import java.io.File

/** Photos : décodage réduit (jamais l'image entière en mémoire pour une vignette). */
object Images {
    private val cache = android.util.LruCache<String, Bitmap>(24)

    fun charger(chemin: String, cote: Int): Bitmap? {
        val cle = "$chemin@$cote"
        cache.get(cle)?.let { return it }
        val o = BitmapFactory.Options().apply { inJustDecodeBounds = true }
        BitmapFactory.decodeFile(chemin, o)
        if (o.outWidth <= 0) return null
        var echelle = 1
        while (maxOf(o.outWidth, o.outHeight) / (echelle * 2) >= cote) echelle *= 2
        val b = BitmapFactory.decodeFile(chemin, BitmapFactory.Options().apply { inSampleSize = echelle }) ?: return null
        val tourne = orienter(chemin, b)
        cache.put(cle, tourne)
        return tourne
    }

    /** Les photos d'appareil portent leur orientation dans l'EXIF. */
    private fun orienter(chemin: String, b: Bitmap): Bitmap {
        val angle = runCatching {
            when (android.media.ExifInterface(chemin).getAttributeInt(android.media.ExifInterface.TAG_ORIENTATION, 1)) {
                6 -> 90f; 3 -> 180f; 8 -> 270f; else -> 0f
            }
        }.getOrDefault(0f)
        if (angle == 0f) return b
        return Bitmap.createBitmap(b, 0, 0, b.width, b.height, Matrix().apply { postRotate(angle) }, true)
    }

    fun estImage(nom: String, mime: String) = mime.startsWith("image/") ||
        nom.substringAfterLast('.', "").lowercase() in setOf("jpg", "jpeg", "png", "webp", "gif", "bmp", "heic")

    fun estVideo(nom: String, mime: String, nature: String) = nature == "video" || mime.startsWith("video/") ||
        nom.substringAfterLast('.', "").lowercase() in setOf("mp4", "webm", "mkv", "3gp", "mov")

    fun estAudio(nom: String, mime: String, nature: String) = nature == "vocal" || nature == "repondeur" ||
        mime.startsWith("audio/") || nom.substringAfterLast('.', "").lowercase() in setOf("ogg", "opus", "mp3", "m4a", "wav", "aac", "flac")
}

/** Visionneuse : zoom à deux doigts, double toucher pour agrandir, glisser pour se déplacer. */
class VisionneuseActivity : Activity() {
    override fun onCreate(etat: Bundle?) {
        super.onCreate(etat)
        actionBar?.hide()
        val chemin = intent.getStringExtra("chemin") ?: run { finish(); return }
        val image = Images.charger(chemin, 2400) ?: run { bulle("Image illisible."); finish(); return }
        val vue = ImageView(this).apply {
            setBackgroundColor(Color.BLACK)
            scaleType = ImageView.ScaleType.MATRIX
            setImageBitmap(image)
        }
        val matrice = Matrix()
        var echelleBase = 1f
        var echelle = 1f
        fun ajuster() {
            if (vue.width == 0) return
            echelleBase = minOf(vue.width / image.width.toFloat(), vue.height / image.height.toFloat())
            echelle = 1f
            matrice.reset()
            matrice.postScale(echelleBase, echelleBase)
            matrice.postTranslate((vue.width - image.width * echelleBase) / 2, (vue.height - image.height * echelleBase) / 2)
            vue.imageMatrix = matrice
        }
        vue.addOnLayoutChangeListener { _, _, _, _, _, _, _, _, _ -> if (echelle == 1f) ajuster() }
        val zoom = ScaleGestureDetector(this, object : ScaleGestureDetector.SimpleOnScaleGestureListener() {
            override fun onScale(d: ScaleGestureDetector): Boolean {
                val nouvelle = (echelle * d.scaleFactor).coerceIn(1f, 6f)
                val f = nouvelle / echelle
                echelle = nouvelle
                matrice.postScale(f, f, d.focusX, d.focusY)
                vue.imageMatrix = matrice
                return true
            }
        })
        val gestes = GestureDetector(this, object : GestureDetector.SimpleOnGestureListener() {
            override fun onScroll(e1: MotionEvent?, e2: MotionEvent, dx: Float, dy: Float): Boolean {
                if (echelle > 1f) { matrice.postTranslate(-dx, -dy); vue.imageMatrix = matrice }
                return true
            }
            override fun onDoubleTap(e: MotionEvent): Boolean {
                if (echelle > 1f) ajuster() else {
                    echelle = 2.5f; matrice.postScale(2.5f, 2.5f, e.x, e.y); vue.imageMatrix = matrice
                }
                return true
            }
            override fun onSingleTapConfirmed(e: MotionEvent): Boolean { if (echelle == 1f) finish(); return true }
        })
        vue.setOnTouchListener { _, ev -> zoom.onTouchEvent(ev); gestes.onTouchEvent(ev); true }
        setContentView(vue)
    }
}

/**
 * Lecteur vidéo de NKUL : la vidéo se lit sur place, sans quitter l'application
 * ni la confier à une autre. Formats d'Android : MP4 (H.264), WebM (VP8, VP9).
 */
class LecteurVideoActivity : Activity() {
    private var video: VideoView? = null

    override fun onCreate(etat: Bundle?) {
        super.onCreate(etat)
        actionBar?.hide()
        val chemin = intent.getStringExtra("chemin") ?: run { finish(); return }
        val cadre = FrameLayout(this).apply { setBackgroundColor(Color.BLACK) }
        val v = VideoView(this)
        video = v
        cadre.addView(v, FrameLayout.LayoutParams(MATCH, WRAP, Gravity.CENTER))
        setContentView(cadre)
        val commandes = MediaController(this)
        commandes.setAnchorView(v)
        v.setMediaController(commandes)
        v.setVideoPath(chemin)
        v.setOnPreparedListener { it.isLooping = false; v.start(); commandes.show(2500) }
        v.setOnErrorListener { _, _, _ -> bulle("Vidéo illisible sur ce téléphone."); finish(); true }
        v.setOnCompletionListener { commandes.show(0) }
        intent.getStringExtra("ecoute")?.let { Noyau.async("media_ecoute", it) }
    }

    override fun onPause() { video?.pause(); super.onPause() }

    companion object {
        fun ouvrir(ctx: Context, chemin: String, transferEcoute: String? = null) {
            ctx.startActivity(Intent(ctx, LecteurVideoActivity::class.java).putExtra("chemin", chemin)
                .apply { if (transferEcoute != null) putExtra("ecoute", transferEcoute) })
        }
    }
}

/**
 * Lecteur audio intégré : un seul son à la fois, lu sur place dans la
 * conversation (messages vocaux, fichiers audio), avec sa barre de progression.
 */
object LecteurAudio {
    private var lecteur: MediaPlayer? = null
    var enCours: String? = null
        private set
    private var surFin: (() -> Unit)? = null

    val position: Int get() = runCatching { lecteur?.currentPosition ?: 0 }.getOrDefault(0)
    val duree: Int get() = runCatching { lecteur?.duration ?: 0 }.getOrDefault(0)
    val joue: Boolean get() = runCatching { lecteur?.isPlaying == true }.getOrDefault(false)

    fun basculer(chemin: String, fin: () -> Unit): Boolean {
        if (enCours == chemin && lecteur != null) {
            if (joue) lecteur?.pause() else lecteur?.start()
            return true
        }
        arreter()
        val m = MediaPlayer()
        return try {
            m.setAudioAttributes(android.media.AudioAttributes.Builder()
                .setUsage(android.media.AudioAttributes.USAGE_MEDIA)
                .setContentType(android.media.AudioAttributes.CONTENT_TYPE_SPEECH).build())
            m.setDataSource(chemin)
            m.prepare()
            m.setOnCompletionListener { arreter(); fin() }
            m.start()
            lecteur = m; enCours = chemin; surFin = fin
            true
        } catch (e: Exception) { m.release(); false }
    }

    fun aller(ms: Int) { runCatching { lecteur?.seekTo(ms) } }

    fun arreter() {
        runCatching { lecteur?.stop() }
        runCatching { lecteur?.release() }
        lecteur = null; enCours = null; surFin = null
    }

    fun format(ms: Int): String { val s = ms / 1000; return "%d:%02d".format(s / 60, s % 60) }
}

/** Ouvre un fichier reçu avec l'application adaptée du téléphone (PDF, document…). */
fun Activity.ouvrirAvec(chemin: String, nom: String) {
    val f = File(chemin)
    if (!f.exists()) { bulle("Fichier introuvable."); return }
    val uri = FichiersProvider.uri(this, f)
    val i = Intent(Intent.ACTION_VIEW).setDataAndType(uri, FichiersProvider.typeDe(nom))
        .addFlags(Intent.FLAG_GRANT_READ_URI_PERMISSION)
    runCatching { startActivity(Intent.createChooser(i, "Ouvrir avec…")) }
        .onFailure { bulle("Aucune application de ce téléphone n'ouvre ce type de fichier.") }
}

fun Activity.partagerFichier(chemin: String, nom: String) {
    val f = File(chemin)
    if (!f.exists()) { bulle("Fichier introuvable."); return }
    val uri = FichiersProvider.uri(this, f)
    startActivity(Intent.createChooser(Intent(Intent.ACTION_SEND).setType(FichiersProvider.typeDe(nom))
        .putExtra(Intent.EXTRA_STREAM, uri).addFlags(Intent.FLAG_GRANT_READ_URI_PERMISSION), "Partager"))
}

