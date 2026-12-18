// NKUL pour Android — © Metsiem Éric Gabriel
package cm.umutum.nkul

import android.content.Context
import android.os.Handler
import android.os.Looper
import com.chaquo.python.PyObject
import com.chaquo.python.Python
import com.chaquo.python.android.AndroidPlatform
import org.json.JSONArray
import org.json.JSONObject
import java.io.File
import java.util.concurrent.Executors

/**
 * Accès au noyau Python de NKUL, par la passerelle `nkul_android.pont`.
 *
 * Chaque fonction de la passerelle rend du JSON ; ici, on l'appelle hors du fil
 * de l'écran et l'on rend la réponse au fil principal. Les événements du noyau
 * (message reçu, accusé…) sont relevés toutes les secondes et distribués aux
 * écrans abonnés.
 */
object Noyau {
    private lateinit var appli: Context
    private var pont: PyObject? = null
    // Quatre fils suffisent : les appels attendent la boucle du noyau, en
    // multiplier ne ferait que charger le téléphone.
    private val travailleurs = Executors.newFixedThreadPool(4)
    private val principal = Handler(Looper.getMainLooper())

    /** Écrans abonnés aux événements du noyau. */
    private val ecouteurs = mutableSetOf<(JSONObject) -> Unit>()
    @Volatile private var releveActif = false
    @Volatile private var dernier = 0L

    /** Conversation affichée à l'écran (pas de notification pour elle). */
    @Volatile var conversationVisible: String? = null
    /**
     * Verrouillage de l'écran (pas du nœud) : NKUL continue de recevoir, mais
     * il faut l'empreinte ou la phrase secrète pour revoir ses écrans.
     */
    @Volatile var verrouEcran = false
    @Volatile var quitteA = 0L

    /** Délai avant verrouillage hors de NKUL, en secondes (-1 : jamais). */
    fun delaiVerrou(ctx: android.content.Context): Int =
        ctx.getSharedPreferences("verrou-ecran", android.content.Context.MODE_PRIVATE).getInt("delai_s", 30)

    fun reglerDelaiVerrou(ctx: android.content.Context, s: Int) =
        ctx.getSharedPreferences("verrou-ecran", android.content.Context.MODE_PRIVATE).edit().putInt("delai_s", s).apply()

    /** Verrouiller tout de suite (écran éteint, sortie par Retour), sauf si l'utilisateur l'a désactivé. */
    fun verrouillerEcran(ctx: android.content.Context) {
        if (ouvert && delaiVerrou(ctx) >= 0) verrouEcran = true
    }

    /** Ne pas déranger (notifications.silencieux du nœud), tenu à jour par les écrans et les événements. */
    @Volatile var silence = false
    @Volatile var ecransVisibles = 0

    /** Un partage reçu pendant que le nœud était fermé : repris après le déverrouillage. */
    @Volatile var partageEnAttente: Partage? = null

    @Volatile var ouvert = false
        private set

    @Synchronized
    fun demarrer(ctx: Context) {
        if (::appli.isInitialized && pont != null) return
        appli = ctx.applicationContext
        // libopus (appels) chargée dans le processus : Python la retrouve par son nom
        runCatching { System.loadLibrary("opus") }
        if (!Python.isStarted()) Python.start(AndroidPlatform(appli))
        pont = Python.getInstance().getModule("nkul_android.pont")
    }

    val dossier: String
        get() = File(appli.filesDir, "nkul").absolutePath

    /** Durées des appels au noyau, pour le diagnostic : nombre, cumul et pire cas (ms). */
    val mesures = java.util.concurrent.ConcurrentHashMap<String, LongArray>()
    @Volatile var appelsSurEcran = 0

    /** Appel synchrone — jamais depuis le fil de l'écran. */
    fun appel(fonction: String, vararg args: Any?): JSONObject {
        if (Looper.myLooper() == Looper.getMainLooper()) appelsSurEcran++
        val debut = android.os.SystemClock.elapsedRealtime()
        val r = try {
            val p = pont ?: return erreur("Le noyau n'est pas chargé.")
            JSONObject(p.callAttr(fonction, *args).toString())
        } catch (e: Throwable) {
            erreur(e.message ?: e.javaClass.simpleName)
        }
        val duree = android.os.SystemClock.elapsedRealtime() - debut
        val m = mesures.getOrPut(fonction) { LongArray(3) }
        synchronized(m) { m[0]++; m[1] += duree; if (duree > m[2]) m[2] = duree }
        return r
    }

    // Audio d'un appel : 50 fois par seconde dans chaque sens, sans JSON.
    private val silenceAudio = ByteArray(640)

    /** Contexte de l'application (pour les moteurs appelés depuis Python). */
    val contexte: Context get() = appli

    // Radio LoRa (BLE) : chaque message FromRadio est traduit côté Python.
    fun loraDepuisRadio(donnees: ByteArray) {
        runCatching { pont?.callAttr("lora_depuis_radio", donnees) }
    }

    fun loraPerdue() {
        runCatching { pont?.callAttr("lora_radio_perdue") }
    }

        fun audioMicro(trame: ByteArray) {
        runCatching { pont?.callAttr("audio_micro", trame) }
    }

    /** Image JPEG de la caméra pendant un appel vidéo ; renvoie la consigne (images/s, octets, largeur). */
    fun videoCamera(jpeg: ByteArray?): IntArray {
        val texte = try {
            if (jpeg == null) pont?.callAttr("video_consigne")?.toString()
            else pont?.callAttr("video_camera", jpeg)?.toString()
        } catch (e: Throwable) { null } ?: return intArrayOf(0, 0, 0)
        return texte.split(',').mapNotNull { it.trim().toIntOrNull() }.let {
            if (it.size == 3) it.toIntArray() else intArrayOf(0, 0, 0)
        }
    }

    /** Dernière image reçue du correspondant, si elle est plus récente que `deja`. */
    fun videoImage(deja: Int): Pair<Int, ByteArray>? = try {
        val r = pont?.callAttr("video_image", deja)
        if (r == null) null else {
            val l = r.asList()
            l[0].toInt() to l[1].toJava(ByteArray::class.java)
        }
    } catch (e: Throwable) { null }

    fun audioSon(n: Int): ByteArray = try {
        pont?.callAttr("audio_son", n)?.toJava(ByteArray::class.java) ?: silenceAudio
    } catch (e: Throwable) { silenceAudio }

        /** Appel en arrière-plan ; la réponse revient au fil de l'écran. */
    fun async(fonction: String, vararg args: Any?, rappel: (JSONObject) -> Unit = {}) {
        travailleurs.execute {
            val r = appel(fonction, *args)
            principal.post { rappel(r) }
        }
    }

    /** Travail quelconque hors du fil de l'écran. */
    fun fond(travail: () -> Unit) = travailleurs.execute(travail)
    fun ecran(travail: () -> Unit) = principal.post(travail)

    fun erreur(message: String): JSONObject = JSONObject().put("ok", false).put("erreur", message)

    fun noterOuvert(oui: Boolean) {
        android.util.Log.i("NKUL", "nœud ${if (oui) "ouvert" else "fermé"} (pid ${android.os.Process.myPid()})")
        ouvert = oui
        if (oui) lancerReleve() else releveActif = false
    }

    fun abonner(e: (JSONObject) -> Unit) = synchronized(ecouteurs) { ecouteurs.add(e) }
    fun desabonner(e: (JSONObject) -> Unit) = synchronized(ecouteurs) { ecouteurs.remove(e) }

    private fun lancerReleve() {
        if (releveActif) return
        releveActif = true
        Thread({
            while (releveActif) {
                val r = appel("evenements", dernier)
                if (r.optBoolean("ok")) {
                    dernier = r.optLong("dernier", dernier)
                    val liste = r.optJSONArray("evenements") ?: JSONArray()
                    for (i in 0 until liste.length()) {
                        val ev = liste.getJSONObject(i)
                        val copie = synchronized(ecouteurs) { ecouteurs.toList() }
                        principal.post { copie.forEach { runCatching { it(ev) } } }
                    }
                }
                // Écran allumé : chaque seconde ; en arrière-plan : toutes les 3 s.
                val pause = if (ecransVisibles > 0) 1000L else 3000L
                try { Thread.sleep(pause) } catch (_: InterruptedException) { break }
            }
        }, "nkul-releve").apply { isDaemon = true }.start()
    }
}

/** Petites aides de lecture JSON. */
fun JSONObject.ok(): Boolean = optBoolean("ok")
fun JSONObject.erreur(): String = optString("erreur", "Erreur inconnue.")
fun JSONArray.objets(): List<JSONObject> = (0 until length()).map { getJSONObject(it) }
