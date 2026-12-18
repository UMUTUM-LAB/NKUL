// NKUL pour Android — Auteur : Metsiem Éric Gabriel
package cm.umutum.nkul

import android.annotation.SuppressLint
import android.content.Context
import android.graphics.Bitmap
import android.graphics.BitmapFactory
import android.graphics.ImageFormat
import android.graphics.Rect
import android.graphics.YuvImage
import android.hardware.camera2.CameraCaptureSession
import android.hardware.camera2.CameraCharacteristics
import android.hardware.camera2.CameraDevice
import android.hardware.camera2.CameraManager
import android.hardware.camera2.CaptureRequest
import android.media.Image
import android.media.ImageReader
import android.os.Handler
import android.os.HandlerThread
import android.os.SystemClock
import android.util.Range
import android.util.Size
import java.io.ByteArrayOutputStream

/** Ce qu'il faut savoir d'une caméra du téléphone. */
object Cameras {
    fun choisir(ctx: Context, avant: Boolean): String? {
        val cm = ctx.getSystemService(CameraManager::class.java) ?: return null
        val voulu = if (avant) CameraCharacteristics.LENS_FACING_FRONT else CameraCharacteristics.LENS_FACING_BACK
        return runCatching {
            cm.cameraIdList.firstOrNull { cm.getCameraCharacteristics(it).get(CameraCharacteristics.LENS_FACING) == voulu }
                ?: cm.cameraIdList.firstOrNull()
        }.getOrNull()
    }

    fun orientation(ctx: Context, id: String): Int = runCatching {
        ctx.getSystemService(CameraManager::class.java).getCameraCharacteristics(id)
            .get(CameraCharacteristics.SENSOR_ORIENTATION) ?: 90
    }.getOrDefault(90)

    fun avant(ctx: Context, id: String): Boolean = runCatching {
        ctx.getSystemService(CameraManager::class.java).getCameraCharacteristics(id)
            .get(CameraCharacteristics.LENS_FACING) == CameraCharacteristics.LENS_FACING_FRONT
    }.getOrDefault(false)

    /** La taille disponible la plus proche de `largeur`×`hauteur` (format paysage du capteur). */
    fun taille(ctx: Context, id: String, classe: Class<*>?, format: Int?, largeur: Int, hauteur: Int): Size {
        val carte = ctx.getSystemService(CameraManager::class.java).getCameraCharacteristics(id)
            .get(CameraCharacteristics.SCALER_STREAM_CONFIGURATION_MAP) ?: return Size(largeur, hauteur)
        val tailles = (if (classe != null) carte.getOutputSizes(classe) else carte.getOutputSizes(format ?: ImageFormat.YUV_420_888))
            ?: return Size(largeur, hauteur)
        val ratio = largeur.toFloat() / hauteur
        return tailles.filter { it.width <= largeur * 1.5 && Math.abs(it.width.toFloat() / it.height - ratio) < 0.05 }
            .minByOrNull { Math.abs(it.width - largeur) }
            ?: tailles.minByOrNull { Math.abs(it.width * it.height - largeur * hauteur) } ?: Size(largeur, hauteur)
    }
}

/**
 * La caméra d'un appel vidéo : Camera2 → images YUV → redressées à la
 * verticale → JPEG à la qualité que permet le débit → noyau (fragments, envoi).
 *
 * Le débit est tenu par le noyau : chaque image envoyée revient avec la
 * consigne (images/s et poids par image) ; la qualité JPEG s'y ajuste.
 */
object MoteurVideo {
    private var fil: HandlerThread? = null
    private var gestion: Handler? = null
    private var camera: CameraDevice? = null
    private var session: CameraCaptureSession? = null
    private var lecteur: ImageReader? = null
    @Volatile private var actif = false
    @Volatile var avant = true
        private set
    private var rotation = 270
    private var miroir = true
    private var qualite = 50
    @Volatile private var consigne = intArrayOf(10, 9000, 480)
    private var dernier = 0L
    private var apercu: ((Bitmap) -> Unit)? = null
    private var rang = 0

    val enMarche: Boolean get() = actif

    @SuppressLint("MissingPermission")
    fun demarrer(ctx: Context, avecAvant: Boolean, surApercu: (Bitmap) -> Unit): Boolean {
        arreter()
        val app = ctx.applicationContext
        val id = Cameras.choisir(app, avecAvant) ?: return false
        avant = Cameras.avant(app, id)
        rotation = Cameras.orientation(app, id)
        miroir = avant
        apercu = surApercu
        val t = HandlerThread("nkul-camera").apply { start() }
        fil = t
        val h = Handler(t.looper)
        gestion = h
        val taille = Cameras.taille(app, id, null, ImageFormat.YUV_420_888, 640, 480)
        val l = ImageReader.newInstance(taille.width, taille.height, ImageFormat.YUV_420_888, 2)
        lecteur = l
        l.setOnImageAvailableListener({ r -> runCatching { r.acquireLatestImage() }.getOrNull()?.let { traiter(it) } }, h)
        actif = true
        return try {
            app.getSystemService(CameraManager::class.java).openCamera(id, object : CameraDevice.StateCallback() {
                override fun onOpened(c: CameraDevice) {
                    if (!actif) { c.close(); return }
                    camera = c
                    @Suppress("DEPRECATION")
                    c.createCaptureSession(listOf(l.surface), object : CameraCaptureSession.StateCallback() {
                        override fun onConfigured(s: CameraCaptureSession) {
                            if (!actif) { s.close(); return }
                            session = s
                            runCatching {
                                val req = c.createCaptureRequest(CameraDevice.TEMPLATE_RECORD).apply {
                                    addTarget(l.surface)
                                    set(CaptureRequest.CONTROL_AE_TARGET_FPS_RANGE, Range(15, 30))
                                }
                                s.setRepeatingRequest(req.build(), null, h)
                            }
                        }
                        override fun onConfigureFailed(s: CameraCaptureSession) { android.util.Log.w("NKUL", "caméra : configuration refusée") }
                    }, h)
                }
                override fun onDisconnected(c: CameraDevice) { c.close() }
                override fun onError(c: CameraDevice, e: Int) { android.util.Log.w("NKUL", "caméra : erreur $e"); c.close() }
            }, h)
            true
        } catch (e: Exception) {
            android.util.Log.w("NKUL", "caméra inaccessible", e); arreter(); false
        }
    }

    fun arreter() {
        actif = false
        runCatching { session?.close() }
        runCatching { camera?.close() }
        runCatching { lecteur?.close() }
        session = null; camera = null; lecteur = null
        fil?.quitSafely()
        fil = null; gestion = null
    }

    private fun traiter(image: Image) {
        try {
            if (!actif) return
            val maintenant = SystemClock.elapsedRealtime()
            val ips = consigne[0]
            if (ips <= 0) {
                // Pause (débit trop faible, caméra coupée) : on redemande la consigne de temps en temps.
                if (maintenant - dernier > 500) { dernier = maintenant; consigne = Noyau.videoCamera(null) }
                return
            }
            if (maintenant - dernier < 1000L / ips) return
            dernier = maintenant
            val nv21 = versNv21(image)
            val (donnees, l, h) = tourner(nv21, image.width, image.height, rotation)
            val sortie = ByteArrayOutputStream(consigne[1] + 4096)
            YuvImage(donnees, ImageFormat.NV21, l, h, null).compressToJpeg(Rect(0, 0, l, h), qualite, sortie)
            val jpeg = sortie.toByteArray()
            // La qualité suit le poids permis par image
            val budget = consigne[1]
            if (budget > 0) {
                if (jpeg.size > budget * 11 / 10) qualite = maxOf(18, qualite - 6)
                else if (jpeg.size < budget * 7 / 10) qualite = minOf(72, qualite + 3)
            }
            consigne = Noyau.videoCamera(jpeg)
            rang++
            val rappel = apercu
            if (rappel != null && rang % 2 == 0) {
                val b = BitmapFactory.decodeByteArray(jpeg, 0, jpeg.size, BitmapFactory.Options().apply { inSampleSize = 2 })
                if (b != null) Noyau.ecran { if (actif) rappel(b) }
            }
        } catch (e: Exception) {
            android.util.Log.w("NKUL", "image caméra", e)
        } finally {
            image.close()
        }
    }

    val enMiroir: Boolean get() = miroir

    /** YUV_420_888 (avec ses pas de ligne et de pixel) → NV21. */
    private fun versNv21(image: Image): ByteArray {
        val l = image.width
        val h = image.height
        val sortie = ByteArray(l * h * 3 / 2)
        val py = image.planes[0]
        val by = py.buffer
        var pos = 0
        for (ligne in 0 until h) {
            by.position(ligne * py.rowStride)
            by.get(sortie, pos, l)
            pos += l
        }
        val pu = image.planes[1]
        val pv = image.planes[2]
        val bu = pu.buffer
        val bv = pv.buffer
        val pasLigne = pv.rowStride
        val pasPixel = pv.pixelStride
        for (ligne in 0 until h / 2) {
            for (col in 0 until l / 2) {
                val i = ligne * pasLigne + col * pasPixel
                sortie[pos++] = bv.get(i)
                sortie[pos++] = bu.get(ligne * pu.rowStride + col * pu.pixelStride)
            }
        }
        return sortie
    }

    /** Rotation horaire d'une image NV21 (0, 90, 180, 270°) — sans allocation par pixel. */
    private fun tourner(src: ByteArray, l: Int, h: Int, angle: Int): Triple<ByteArray, Int, Int> {
        if (angle % 360 == 0) return Triple(src, l, h)
        val dst = ByteArray(src.size)
        val quart = angle == 90 || angle == 270
        val nl = if (quart) h else l
        val nh = if (quart) l else h
        var i = 0
        for (y in 0 until h) for (x in 0 until l) {
            val d = when (angle) {
                90 -> x * nl + (h - 1 - y)
                180 -> (h - 1 - y) * nl + (l - 1 - x)
                else -> (l - 1 - x) * nl + y
            }
            dst[d] = src[i++]
        }
        val base = l * h
        val cl = l / 2
        val ch = h / 2
        val ncl = nl / 2
        for (y in 0 until ch) for (x in 0 until cl) {
            val d = base + 2 * when (angle) {
                90 -> x * ncl + (ch - 1 - y)
                180 -> (ch - 1 - y) * ncl + (cl - 1 - x)
                else -> (cl - 1 - x) * ncl + y
            }
            val s0 = base + (y * cl + x) * 2
            dst[d] = src[s0]; dst[d + 1] = src[s0 + 1]
        }
        return Triple(dst, nl, nh)
    }
}

/** Les images du correspondant : relevées toutes les 50 ms, décodées hors de l'écran. */
class AffichageDistant(private val surImage: (Bitmap) -> Unit) {
    @Volatile private var actif = false
    private var fil: Thread? = null

    fun demarrer() {
        if (actif) return
        actif = true
        fil = Thread({
            var rang = 0
            while (actif) {
                val r = Noyau.videoImage(rang)
                if (r != null) {
                    rang = r.first
                    val b = BitmapFactory.decodeByteArray(r.second, 0, r.second.size)
                    if (b != null) Noyau.ecran { if (actif) surImage(b) }
                }
                try { Thread.sleep(50) } catch (e: InterruptedException) { break }
            }
        }, "nkul-video-recue").apply { isDaemon = true; start() }
    }

    fun arreter() { actif = false; fil?.interrupt(); fil = null }
}
