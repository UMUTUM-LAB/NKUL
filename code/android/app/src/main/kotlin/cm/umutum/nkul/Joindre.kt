// NKUL pour Android — Auteur : Metsiem Éric Gabriel
package cm.umutum.nkul

import android.app.Activity
import android.app.Dialog
import android.content.Context
import android.graphics.Color
import android.graphics.drawable.ColorDrawable
import android.media.MediaRecorder
import android.os.Build
import android.os.SystemClock
import android.view.Gravity
import android.view.ViewGroup
import android.view.Window
import android.widget.GridLayout
import android.widget.LinearLayout
import java.io.File

/** Une tuile du panneau « Joindre » : une icône dans un rond de couleur, un nom dessous. */
class Tuile(val icone: Int, val nom: String, val couleurId: Int, val action: () -> Unit)

/**
 * Panneau « Joindre » : il monte du bas de l'écran, une grille de tuiles
 * colorées (photo, galerie, document, message vocal, message vidéo).
 */
fun Activity.panneauJoindre(titreTexte: String, tuiles: List<Tuile>) {
    val d = Dialog(this)
    d.requestWindowFeature(Window.FEATURE_NO_TITLE)
    val racine = colonne(14).apply {
        setPadding(dp(18), dp(14), dp(18), dp(22))
        background = android.graphics.drawable.GradientDrawable().apply {
            setColor(couleur(R.color.surface))
            val r = dp(22).toFloat()
            cornerRadii = floatArrayOf(r, r, r, r, 0f, 0f, 0f, 0f)
        }
    }
    // La poignée : on comprend que le panneau se ferme en glissant ou en touchant à côté.
    racine.addView(android.view.View(this).apply { background = fond(R.color.ligne, 3) },
        LinearLayout.LayoutParams(dp(40), dp(5)).apply { gravity = Gravity.CENTER_HORIZONTAL })
    racine.ajouter(texte(titreTexte, 15f, R.color.ardoise, gras = true))
    val grille = GridLayout(this).apply { columnCount = 3; useDefaultMargins = false }
    for (t in tuiles) {
        val case = colonne(6).apply {
            gravity = Gravity.CENTER_HORIZONTAL
            setPadding(0, dp(8), 0, dp(8))
            isClickable = true
            background = android.graphics.drawable.RippleDrawable(
                android.content.res.ColorStateList.valueOf(couleur(R.color.ligne)), null, fond(R.color.blanc, 14))
            contentDescription = t.nom
            setOnClickListener { d.dismiss(); t.action() }
        }
        val rond = android.widget.ImageView(this).apply {
            setImageResource(t.icone)
            imageTintList = android.content.res.ColorStateList.valueOf(couleur(R.color.blanc))
            background = fond(t.couleurId, 29)
            scaleType = android.widget.ImageView.ScaleType.CENTER
            elevation = dp(2).toFloat()
        }
        case.addView(rond, LinearLayout.LayoutParams(dp(58), dp(58)).apply { gravity = Gravity.CENTER_HORIZONTAL })
        case.ajouter(texte(t.nom, 13f, R.color.encre).apply { gravity = Gravity.CENTER; maxLines = 2 })
        grille.addView(case, GridLayout.LayoutParams(GridLayout.spec(GridLayout.UNDEFINED, 1f),
            GridLayout.spec(GridLayout.UNDEFINED, 1f)).apply { width = 0 })
    }
    racine.ajouter(grille)
    d.setContentView(racine)
    d.window?.apply {
        setBackgroundDrawable(ColorDrawable(Color.TRANSPARENT))
        setGravity(Gravity.BOTTOM)
        setLayout(ViewGroup.LayoutParams.MATCH_PARENT, ViewGroup.LayoutParams.WRAP_CONTENT)
        attributes = attributes.apply { windowAnimations = android.R.style.Animation_InputMethod }
    }
    d.setCanceledOnTouchOutside(true)
    d.show()
}

/**
 * Message vocal : enregistré par le téléphone au format du PC (Ogg/Opus,
 * Android 10 et plus ; AAC avant). Cinq minutes au plus.
 */
object EnregistreurVocal {
    private var enregistreur: MediaRecorder? = null
    private var fichier: File? = null
    private var debut = 0L
    const val DUREE_MAX_MS = 5 * 60 * 1000

    val enCours: Boolean get() = enregistreur != null
    val ecoule: Long get() = if (enregistreur != null) SystemClock.elapsedRealtime() - debut else 0L

    /** Niveau du micro, 0 à 1 (pour la jauge). */
    val niveau: Float get() = runCatching { (enregistreur?.maxAmplitude ?: 0) / 20000f }.getOrDefault(0f).coerceIn(0f, 1f)

    fun demarrer(ctx: Context, finAuto: () -> Unit): Boolean {
        annuler()
        val dossier = File(ctx.cacheDir, "vocaux").apply { mkdirs() }
        val ogg = Build.VERSION.SDK_INT >= 29
        val nom = "vocal_" + java.text.SimpleDateFormat("yyyyMMdd_HHmmss", java.util.Locale.FRANCE)
            .format(java.util.Date()) + if (ogg) ".ogg" else ".m4a"
        val f = File(dossier, nom)
        @Suppress("DEPRECATION")
        val r = if (Build.VERSION.SDK_INT >= 31) MediaRecorder(ctx) else MediaRecorder()
        return try {
            r.setAudioSource(MediaRecorder.AudioSource.VOICE_COMMUNICATION)
            if (ogg) {
                r.setOutputFormat(MediaRecorder.OutputFormat.OGG)
                r.setAudioEncoder(MediaRecorder.AudioEncoder.OPUS)
                r.setAudioSamplingRate(48_000)
                r.setAudioEncodingBitRate(32_000)
            } else {
                r.setOutputFormat(MediaRecorder.OutputFormat.MPEG_4)
                r.setAudioEncoder(MediaRecorder.AudioEncoder.AAC)
                r.setAudioSamplingRate(44_100)
                r.setAudioEncodingBitRate(64_000)
            }
            r.setAudioChannels(1)
            r.setMaxDuration(DUREE_MAX_MS)
            r.setOnInfoListener { _, quoi, _ ->
                if (quoi == MediaRecorder.MEDIA_RECORDER_INFO_MAX_DURATION_REACHED) Noyau.ecran { finAuto() }
            }
            r.setOutputFile(f.absolutePath)
            r.prepare()
            r.start()
            enregistreur = r; fichier = f; debut = SystemClock.elapsedRealtime()
            true
        } catch (e: Exception) {
            android.util.Log.w("NKUL", "enregistrement vocal", e)
            runCatching { r.release() }
            f.delete()
            false
        }
    }

    /** Arrête et rend le fichier avec sa durée (en secondes), ou null si trop court. */
    fun terminer(): Pair<File, Double>? {
        val r = enregistreur ?: return null
        val f = fichier
        val duree = (SystemClock.elapsedRealtime() - debut) / 1000.0
        val ok = runCatching { r.stop() }.isSuccess
        runCatching { r.release() }
        enregistreur = null; fichier = null
        if (!ok || f == null || duree < 1.0 || f.length() == 0L) { f?.delete(); return null }
        return f to duree
    }

    fun annuler() {
        val r = enregistreur ?: return
        runCatching { r.stop() }
        runCatching { r.release() }
        fichier?.delete()
        enregistreur = null; fichier = null
    }
}
