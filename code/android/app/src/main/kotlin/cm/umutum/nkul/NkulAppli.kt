// NKUL pour Android — Auteur : Metsiem Éric Gabriel
package cm.umutum.nkul

import android.app.ActivityManager
import android.app.Application
import android.app.ApplicationExitInfo
import android.content.Context
import android.os.Build
import java.io.File
import java.text.SimpleDateFormat
import java.util.Date
import java.util.Locale

/**
 * L'application elle-même : elle consigne tout plantage dans un fichier, et
 * l'accueil sait dire pourquoi Android a fermé NKUL la fois précédente
 * (plantage, manque de mémoire, arrêt forcé…). Ce rapport ne quitte jamais
 * le téléphone, sauf si vous choisissez de le partager.
 */
class NkulAppli : Application() {
    override fun onCreate() {
        super.onCreate()
        android.util.Log.i("NKUL", "processus démarré (pid ${android.os.Process.myPid()})")
        Affichage.charger(this)
        val precedent = Thread.getDefaultUncaughtExceptionHandler()
        Thread.setDefaultUncaughtExceptionHandler { fil, e ->
            runCatching {
                val trace = android.util.Log.getStackTraceString(e)
                fichier(this).writeText("Plantage le ${horodatage()} (fil « ${fil.name} »)\n\n$trace")
            }
            precedent?.uncaughtException(fil, e)
        }
    }

    companion object {
        private fun fichier(ctx: Context) = File(ctx.filesDir, "dernier-incident.txt")
        private fun horodatage() = SimpleDateFormat("dd/MM/yyyy HH:mm:ss", Locale.FRANCE).format(Date())

        /**
         * Rapport sur la fin anormale de la session précédente, ou null si
         * elle s'est terminée normalement. Lu une seule fois.
         */
        fun incident(ctx: Context): String? {
            val morceaux = mutableListOf<String>()
            val f = fichier(ctx)
            if (f.exists()) {
                morceaux += f.readText().take(6000)
                f.delete()
            }
            if (Build.VERSION.SDK_INT >= 30) {
                val prefs = ctx.getSharedPreferences("nkul-incidents", Context.MODE_PRIVATE)
                val vu = prefs.getLong("vu", 0L)
                val am = ctx.getSystemService(ActivityManager::class.java)
                val dernier = runCatching { am.getHistoricalProcessExitReasons(null, 0, 1).firstOrNull() }.getOrNull()
                if (dernier != null && dernier.timestamp > vu) {
                    prefs.edit().putLong("vu", dernier.timestamp).apply()
                    raison(dernier.reason)?.let {
                        val quand = SimpleDateFormat("dd/MM HH:mm", Locale.FRANCE).format(Date(dernier.timestamp))
                        var t = "Dernier arrêt de NKUL ($quand) : $it" + (dernier.description?.let { d -> " — $d" } ?: "")
                        if (dernier.reason == ApplicationExitInfo.REASON_CRASH_NATIVE) {
                            val r = DiagnosticActivity.resumePlantage(dernier)
                            if (r.isNotEmpty()) t += "\n$r"
                        }
                        morceaux.add(0, t)
                    }
                }
            }
            return morceaux.takeIf { it.isNotEmpty() }?.joinToString("\n\n")
        }

        /** Toute fin qui n'est ni normale ni une mise à jour est signalée. */
        private fun raison(r: Int): String? =
            if (r == ApplicationExitInfo.REASON_EXIT_SELF || r == 14) null else DiagnosticActivity.raison(r)
    }
}
