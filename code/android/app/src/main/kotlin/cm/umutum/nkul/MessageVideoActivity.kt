// NKUL pour Android — Auteur : Metsiem Éric Gabriel
package cm.umutum.nkul

import android.Manifest
import android.annotation.SuppressLint
import android.app.Activity
import android.content.pm.PackageManager
import android.graphics.Bitmap
import android.graphics.Color
import android.graphics.Matrix
import android.graphics.SurfaceTexture
import android.hardware.camera2.CameraCaptureSession
import android.hardware.camera2.CameraDevice
import android.hardware.camera2.CameraManager
import android.hardware.camera2.CaptureRequest
import android.media.MediaMetadataRetriever
import android.media.MediaRecorder
import android.os.Build
import android.os.Bundle
import android.os.Handler
import android.os.HandlerThread
import android.os.Looper
import android.os.SystemClock
import android.util.Range
import android.util.Size
import android.view.Gravity
import android.view.Surface
import android.view.TextureView
import android.view.View
import android.view.WindowManager
import android.widget.FrameLayout
import android.widget.LinearLayout
import android.widget.TextView
import android.widget.VideoView
import java.io.ByteArrayOutputStream
import java.io.File

/**
 * Message vidéo : on se filme (caméra de face par défaut), on revoit, on
 * envoie. MP4 (H.264 + AAC) — lu par Android et par NKUL sur PC, qui
 * redresse l'image selon l'orientation inscrite dans le fichier.
 */
class MessageVideoActivity : Activity() {
    private var pair = ""
    private var groupe = ""
    private var avant = true
    private var camera: CameraDevice? = null
    private var session: CameraCaptureSession? = null
    private var enregistreur: MediaRecorder? = null
    private var fil: HandlerThread? = null
    private var gestion: Handler? = null
    private var fichier: File? = null
    private var debut = 0L
    private var enregistre = false
    private var taille = Size(640, 480)

    private lateinit var cadre: FrameLayout
    private lateinit var vue: TextureView
    private lateinit var temps: TextView
    private lateinit var bas: LinearLayout
    private val ecran = Handler(Looper.getMainLooper())
    private val minuterie = object : Runnable {
        override fun run() {
            if (!enregistre) return
            val ms = SystemClock.elapsedRealtime() - debut
            temps.text = "● " + LecteurAudio.format(ms.toInt()) + "  /  " + LecteurAudio.format(DUREE_MAX_MS)
            ecran.postDelayed(this, 250)
        }
    }

    override fun onCreate(etat: Bundle?) {
        super.onCreate(etat)
        actionBar?.hide()
        window.addFlags(WindowManager.LayoutParams.FLAG_KEEP_SCREEN_ON)
        pair = intent.getStringExtra("peer_id") ?: ""
        groupe = intent.getStringExtra("group_id") ?: ""
        if (pair.isEmpty() && groupe.isEmpty()) { finish(); return }
        cadre = FrameLayout(this).apply { setBackgroundColor(Color.BLACK) }
        vue = TextureView(this)
        cadre.addView(vue, FrameLayout.LayoutParams(MATCH, MATCH, Gravity.CENTER))
        temps = texte("Message vidéo pour ${intent.getStringExtra("nom") ?: ""}", 15f, R.color.blanc, gras = true).apply {
            gravity = Gravity.CENTER
            setShadowLayer(6f, 0f, 1f, Color.BLACK)
        }
        cadre.addView(temps, FrameLayout.LayoutParams(MATCH, WRAP, Gravity.TOP).apply { topMargin = dp(36) })
        bas = ligne(18).apply { gravity = Gravity.CENTER; setPadding(dp(20), dp(14), dp(20), dp(30)) }
        cadre.addView(bas, FrameLayout.LayoutParams(MATCH, WRAP, Gravity.BOTTOM))
        setContentView(cadre)
        boutonsPrise()
        val manque = listOf(Manifest.permission.CAMERA, Manifest.permission.RECORD_AUDIO)
            .filter { checkSelfPermission(it) != PackageManager.PERMISSION_GRANTED }
        if (manque.isNotEmpty()) requestPermissions(manque.toTypedArray(), 61) else preparerQuandPret()
    }

    override fun onRequestPermissionsResult(code: Int, p: Array<out String>, r: IntArray) {
        super.onRequestPermissionsResult(code, p, r)
        if (r.isNotEmpty() && r.all { it == PackageManager.PERMISSION_GRANTED }) preparerQuandPret()
        else { bulle("Il faut la caméra et le micro pour un message vidéo."); finish() }
    }

    private fun preparerQuandPret() {
        vue.surfaceTextureListener = object : TextureView.SurfaceTextureListener {
            override fun onSurfaceTextureAvailable(s: SurfaceTexture, l: Int, h: Int) { if (camera == null) ouvrirCamera() }
            override fun onSurfaceTextureSizeChanged(s: SurfaceTexture, l: Int, h: Int) {}
            override fun onSurfaceTextureDestroyed(s: SurfaceTexture) = true
            override fun onSurfaceTextureUpdated(s: SurfaceTexture) {}
        }
        if (vue.isAvailable && camera == null) ouvrirCamera()
    }

    private fun boutonsPrise() {
        bas.removeAllViews()
        bas.addView(boutonIcone(R.drawable.ic_supprimer, "Fermer", R.color.voile) { finish() },
            LinearLayout.LayoutParams(dp(52), dp(52)))
        // Le déclencheur : rond rouge, carré pendant l'enregistrement
        val declencheur = android.widget.ImageButton(this).apply {
            background = android.graphics.drawable.LayerDrawable(arrayOf(
                fond(R.color.blanc, 40), fond(R.color.enregistrement, if (enregistre) 8 else 32))).apply {
                val m = dp(if (enregistre) 22 else 6)
                setLayerInset(1, m, m, m, m)
            }
            contentDescription = if (enregistre) "Arrêter" else "Filmer"
            setOnClickListener { if (enregistre) arreter() else commencer() }
        }
        bas.addView(declencheur, LinearLayout.LayoutParams(dp(80), dp(80)).apply { setMargins(dp(26), 0, dp(26), 0) })
        bas.addView(boutonIcone(R.drawable.ic_changer_camera, "Changer de caméra", R.color.voile) {
            if (enregistre) return@boutonIcone
            avant = !avant
            fermerCamera(); ouvrirCamera()
        }.apply { alpha = if (enregistre) 0.3f else 1f }, LinearLayout.LayoutParams(dp(52), dp(52)))
    }

    /** L'aperçu garde les proportions de l'image filmée (portrait 3:4). */
    private fun cadrer() {
        val l = cadre.width
        if (l == 0) return
        val h = l * taille.width / taille.height
        vue.layoutParams = FrameLayout.LayoutParams(l, h, Gravity.CENTER)
    }

    @SuppressLint("MissingPermission")
    private fun ouvrirCamera() {
        if (fil != null) return
        val id = Cameras.choisir(this, avant) ?: run { bulle("Aucune caméra."); finish(); return }
        taille = Cameras.taille(this, id, MediaRecorder::class.java, null, 640, 480)
        cadrer()
        val t = HandlerThread("nkul-message-video").apply { start() }
        fil = t
        gestion = Handler(t.looper)
        try {
            getSystemService(CameraManager::class.java).openCamera(id, object : CameraDevice.StateCallback() {
                override fun onOpened(c: CameraDevice) {
                    if (fil == null) { c.close(); return }
                    camera = c; ecran.post { if (vue.isAvailable) apercu() }
                }
                override fun onDisconnected(c: CameraDevice) { c.close() }
                override fun onError(c: CameraDevice, e: Int) { c.close(); ecran.post { bulle("Caméra indisponible ($e).") } }
            }, gestion)
        } catch (e: Exception) { bulle("Caméra indisponible."); finish() }
    }

    private fun surfaceApercu(): Surface {
        val st = vue.surfaceTexture!!
        st.setDefaultBufferSize(taille.width, taille.height)
        return Surface(st)
    }

    /** Aperçu seul, avant de filmer. */
    private fun apercu() {
        val c = camera ?: return
        val s = surfaceApercu()
        @Suppress("DEPRECATION")
        c.createCaptureSession(listOf(s), object : CameraCaptureSession.StateCallback() {
            override fun onConfigured(cs: CameraCaptureSession) {
                session = cs
                runCatching {
                    cs.setRepeatingRequest(c.createCaptureRequest(CameraDevice.TEMPLATE_PREVIEW).apply { addTarget(s) }.build(), null, gestion)
                }
            }
            override fun onConfigureFailed(cs: CameraCaptureSession) {}
        }, gestion)
    }

    private fun commencer() {
        val c = camera ?: return
        val id = c.id
        runCatching { session?.close() }
        val dossier = File(cacheDir, "videos").apply { mkdirs() }
        val f = File(dossier, "video_" + java.text.SimpleDateFormat("yyyyMMdd_HHmmss", java.util.Locale.FRANCE)
            .format(java.util.Date()) + ".mp4")
        @Suppress("DEPRECATION")
        val r = if (Build.VERSION.SDK_INT >= 31) MediaRecorder(this) else MediaRecorder()
        try {
            r.setAudioSource(MediaRecorder.AudioSource.CAMCORDER)
            r.setVideoSource(MediaRecorder.VideoSource.SURFACE)
            r.setOutputFormat(MediaRecorder.OutputFormat.MPEG_4)
            r.setOutputFile(f.absolutePath)
            r.setVideoEncoder(MediaRecorder.VideoEncoder.H264)
            r.setVideoSize(taille.width, taille.height)
            r.setVideoFrameRate(30)
            r.setVideoEncodingBitRate(1_200_000)
            r.setAudioEncoder(MediaRecorder.AudioEncoder.AAC)
            r.setAudioSamplingRate(44_100)
            r.setAudioEncodingBitRate(64_000)
            r.setAudioChannels(1)
            // Écran en portrait : l'orientation du capteur est inscrite dans le fichier
            r.setOrientationHint(Cameras.orientation(this, id))
            r.setMaxDuration(DUREE_MAX_MS)
            r.setOnInfoListener { _, quoi, _ -> if (quoi == MediaRecorder.MEDIA_RECORDER_INFO_MAX_DURATION_REACHED) ecran.post { arreter() } }
            r.prepare()
        } catch (e: Exception) {
            android.util.Log.w("NKUL", "message vidéo", e)
            runCatching { r.release() }
            bulle("Enregistrement impossible sur ce téléphone."); apercu(); return
        }
        enregistreur = r; fichier = f
        val sApercu = surfaceApercu()
        val sFichier = r.surface
        @Suppress("DEPRECATION")
        c.createCaptureSession(listOf(sApercu, sFichier), object : CameraCaptureSession.StateCallback() {
            override fun onConfigured(cs: CameraCaptureSession) {
                session = cs
                runCatching {
                    cs.setRepeatingRequest(c.createCaptureRequest(CameraDevice.TEMPLATE_RECORD).apply {
                        addTarget(sApercu); addTarget(sFichier)
                        set(CaptureRequest.CONTROL_AE_TARGET_FPS_RANGE, Range(15, 30))
                    }.build(), null, gestion)
                    r.start()
                    ecran.post {
                        enregistre = true
                        debut = SystemClock.elapsedRealtime()
                        boutonsPrise()
                        ecran.post(minuterie)
                    }
                }.onFailure { ecran.post { bulle("Enregistrement impossible."); finish() } }
            }
            override fun onConfigureFailed(cs: CameraCaptureSession) { ecran.post { bulle("Caméra : configuration refusée."); finish() } }
        }, gestion)
    }

    private fun arreter() {
        if (!enregistre) return
        enregistre = false
        ecran.removeCallbacks(minuterie)
        val ok = runCatching { enregistreur?.stop() }.isSuccess
        runCatching { enregistreur?.release() }
        enregistreur = null
        fermerCamera()
        val f = fichier
        if (!ok || f == null || f.length() == 0L) { f?.delete(); bulle("Message trop court."); boutonsPrise(); preparerQuandPret(); return }
        revoir(f)
    }

    /** On revoit son message avant de l'envoyer. */
    private var enRevue = false

    private fun revoir(f: File) {
        enRevue = true
        cadre.removeView(vue)
        val lecteur = VideoView(this)
        cadre.addView(lecteur, 0, FrameLayout.LayoutParams(MATCH, MATCH, Gravity.CENTER))
        lecteur.setVideoPath(f.absolutePath)
        lecteur.setOnPreparedListener { it.isLooping = true; lecteur.start() }
        temps.text = "Revoir avant d'envoyer"
        bas.removeAllViews()
        bas.ajouter(bouton("Recommencer", principal = false) {
            lecteur.stopPlayback(); f.delete(); enRevue = false
            cadre.removeView(lecteur); cadre.addView(vue, 0, FrameLayout.LayoutParams(MATCH, MATCH, Gravity.CENTER))
            temps.text = "Message vidéo"
            boutonsPrise(); preparerQuandPret()
        }, 0, WRAP, 1f)
        bas.ajouter(bouton("Envoyer") { lecteur.stopPlayback(); envoyer(f) }, 0, WRAP, 1f)
    }

    private fun envoyer(f: File) {
        temps.text = "Envoi…"
        bas.removeAllViews()
        Noyau.fond {
            var duree = 0.0
            var vignette = ""
            runCatching {
                val m = MediaMetadataRetriever()
                try {
                    m.setDataSource(f.absolutePath)
                    duree = (m.extractMetadata(MediaMetadataRetriever.METADATA_KEY_DURATION)?.toLongOrNull() ?: 0L) / 1000.0
                    val angle = m.extractMetadata(MediaMetadataRetriever.METADATA_KEY_VIDEO_ROTATION)?.toIntOrNull() ?: 0
                    var image = m.getFrameAtTime(0, MediaMetadataRetriever.OPTION_CLOSEST_SYNC)
                    if (image != null) {
                        // Selon les versions d'Android, l'image rendue est déjà redressée… ou non.
                        if ((angle == 90 || angle == 270) && image.width > image.height)
                            image = Bitmap.createBitmap(image, 0, 0, image.width, image.height, Matrix().apply { postRotate(angle.toFloat()) }, true)
                        val petite = Bitmap.createScaledBitmap(image!!, 320, maxOf(2, image.height * 320 / image.width), true)
                        val o = ByteArrayOutputStream()
                        petite.compress(Bitmap.CompressFormat.JPEG, 75, o)
                        vignette = android.util.Base64.encodeToString(o.toByteArray(), android.util.Base64.NO_WRAP)
                    }
                } finally { m.release() }
            }
            val r = if (groupe.isNotEmpty()) Noyau.appel("envoyer_media_groupe", groupe, f.absolutePath, "video", duree, vignette)
                else Noyau.appel("envoyer_media", pair, f.absolutePath, "video", duree, vignette)
            Noyau.ecran {
                bulle(if (r.ok()) "Message vidéo envoyé." else r.erreur())
                finish()
            }
        }
    }

    private fun fermerCamera() {
        runCatching { session?.close() }
        runCatching { camera?.close() }
        session = null; camera = null
        fil?.quitSafely(); fil = null; gestion = null
    }

    override fun onPause() {
        if (enregistre) arreter()
        else if (!enRevue) fermerCamera()
        super.onPause()
    }

    override fun onResume() {
        super.onResume()
        if (!enRevue && !enregistre && camera == null && fil == null &&
            checkSelfPermission(Manifest.permission.CAMERA) == PackageManager.PERMISSION_GRANTED &&
            checkSelfPermission(Manifest.permission.RECORD_AUDIO) == PackageManager.PERMISSION_GRANTED) preparerQuandPret()
    }

    override fun onDestroy() {
        runCatching { enregistreur?.release() }
        fermerCamera()
        super.onDestroy()
    }

    companion object { const val DUREE_MAX_MS = 2 * 60 * 1000 }
}
