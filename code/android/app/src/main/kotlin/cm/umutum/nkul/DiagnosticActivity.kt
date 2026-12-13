// NKUL pour Android — Auteur : Metsiem Éric Gabriel
package cm.umutum.nkul

import android.app.Activity
import android.app.ActivityManager
import android.app.ApplicationExitInfo
import android.content.ClipData
import android.content.ClipboardManager
import android.content.Context
import android.content.Intent
import android.os.Build
import android.os.Bundle
import android.os.Debug
import android.os.Process
import android.os.SystemClock
import android.widget.TextView
import org.json.JSONObject
import java.text.SimpleDateFormat
import java.util.Date
import java.util.Locale

/**
 * Diagnostic : tout ce qu'il faut pour comprendre une lenteur ou une
 * fermeture, sur le téléphone même. Rien n'est envoyé : on copie ou l'on
 * partage le texte si on le souhaite. Accessible même nœud fermé.
 */
class DiagnosticActivity : Activity() {
    private lateinit var sortie: TextView
    private var texteComplet = ""

    override fun onCreate(etat: Bundle?) {
        super.onCreate(etat)
        title = "Diagnostic"
        actionBar?.setDisplayHomeAsUpEnabled(true)
        val racine = colonne(10, 12)
        racine.setBackgroundColor(couleur(R.color.panneau))
        val boutons = ligne(8)
        boutons.ajouter(bouton("Copier") { copier() }, 0, WRAP, 1f)
            .ajouter(bouton("Partager", principal = false) { partager() }, 0, WRAP, 1f)
            .ajouter(bouton("Actualiser", principal = false) { remplir() }, 0, WRAP, 1f)
        racine.ajouter(boutons)
        sortie = texte("Mesure en cours…", 11.5f, mono = true).apply { setTextIsSelectable(true) }
        racine.ajouter(sortie)
        setContentView(defilant(racine))
        remplir()
    }

    override fun onNavigateUp(): Boolean { finish(); return true }

    private fun remplir() {
        sortie.text = "Mesure en cours…"
        Noyau.fond {
            val t = rapport(this)
            Noyau.ecran { texteComplet = t; sortie.text = t }
        }
    }

    private fun copier() {
        getSystemService(ClipboardManager::class.java)?.setPrimaryClip(ClipData.newPlainText("Diagnostic NKUL", texteComplet))
        bulle("Diagnostic copié.")
    }

    private fun partager() {
        startActivity(Intent.createChooser(
            Intent(Intent.ACTION_SEND).setType("text/plain").putExtra(Intent.EXTRA_TEXT, texteComplet), "Partager le diagnostic"))
    }

    companion object {
        private fun quand(t: Long) = SimpleDateFormat("dd/MM HH:mm:ss", Locale.FRANCE).format(Date(t))

        fun rapport(ctx: Context): String {
            val b = StringBuilder()
            val version = runCatching { ctx.packageManager.getPackageInfo(ctx.packageName, 0).versionName }.getOrNull()
            b.append("NKUL $version — ${quand(System.currentTimeMillis())}\n")
            b.append("Téléphone : ${Build.MANUFACTURER} ${Build.MODEL} · Android ${Build.VERSION.RELEASE} (API ${Build.VERSION.SDK_INT})\n")
            val page = runCatching { android.system.Os.sysconf(android.system.OsConstants._SC_PAGESIZE) }.getOrDefault(-1L)
            b.append("Taille de page mémoire : ${page / 1024} Ko · ABI ${Build.SUPPORTED_ABIS.joinToString()}\n\n")

            // Processus : depuis quand, combien de processeur, combien de mémoire
            val vie = SystemClock.elapsedRealtime() - Process.getStartElapsedRealtime()
            val cpu = Process.getElapsedCpuTime()
            b.append("== Processus ==\n")
            b.append("pid ${Process.myPid()} · démarré il y a ${vie / 1000} s\n")
            b.append("Processeur consommé : ${cpu / 1000} s, soit ${if (vie > 0) 100 * cpu / vie else 0} % d'un cœur en moyenne\n")
            val mem = Debug.MemoryInfo().also { Debug.getMemoryInfo(it) }
            b.append("Mémoire (PSS) : ${mem.totalPss / 1024} Mo · Java ${mem.getMemoryStat("summary.java-heap")} Ko · " +
                "natif ${mem.getMemoryStat("summary.native-heap")} Ko\n")
            val am = ctx.getSystemService(ActivityManager::class.java)
            val mi = ActivityManager.MemoryInfo().also { am.getMemoryInfo(it) }
            b.append("Téléphone : ${mi.availMem / 1048576} Mo libres sur ${mi.totalMem / 1048576} Mo" +
                (if (mi.lowMemory) " — MÉMOIRE BASSE" else "") + "\n")
            if (MoteurAudio.enMarche || MoteurAudio.trames > 0)
                b.append("Appel : ${MoteurAudio.trames} trames du micro remises au noyau, ${MoteurAudio.perdues} abandonnées\n")
            b.append("Fils Java : ${Thread.getAllStackTraces().size} · écrans visibles : ${Noyau.ecransVisibles} · " +
                "nœud ouvert : ${Noyau.ouvert}\n\n")

            // Appels au noyau : lesquels sont lents ?
            b.append("== Appels au noyau (nombre · moyenne · pire) ==\n")
            if (Noyau.appelsSurEcran > 0) b.append("ATTENTION : ${Noyau.appelsSurEcran} appel(s) faits depuis le fil de l'écran\n")
            Noyau.mesures.entries.sortedByDescending { it.value[2] }.forEach { (f, m) ->
                synchronized(m) { b.append("%-20s %6d · %6d ms · %6d ms\n".format(f, m[0], if (m[0] > 0) m[1] / m[0] else 0, m[2])) }
            }
            b.append("\n== Noyau Python ==\n")
            val d = Noyau.appel("diagnostic")
            b.append((d.optJSONObject("diagnostic") ?: JSONObject().put("erreur", d.erreur())).toString(2)).append("\n\n")

            // Arrêts précédents, tels qu'Android les a enregistrés
            if (Build.VERSION.SDK_INT >= 30) {
                b.append("== Derniers arrêts (Android) ==\n")
                val arrets = runCatching { am.getHistoricalProcessExitReasons(null, 0, 8) }.getOrNull() ?: emptyList()
                arrets.forEach { e ->
                    b.append("${quand(e.timestamp)} · ${raison(e.reason)} · importance ${e.importance} · " +
                        "PSS ${e.pss / 1024} Mo${e.description?.let { " · $it" } ?: ""}\n")
                }
                b.append("\n")
                // Trace du dernier plantage natif (« tombstone ») : on en garde
                // les chaînes lisibles — fil, signal, bibliothèques, fonctions.
                arrets.firstOrNull { it.reason == ApplicationExitInfo.REASON_CRASH_NATIVE }?.let { e ->
                    b.append("== Trace du plantage natif du ${quand(e.timestamp)} ==\n")
                    b.append(runCatching { chainesLisibles(e.traceInputStream?.use { it.readBytes() }) }
                        .getOrElse { "trace illisible : ${it.message}" })
                    b.append("\n\n")
                }
            }

            // Journal de l'application (Android ne donne que nos propres lignes)
            b.append("== Journal ==\n")
            b.append(runCatching {
                val p = Runtime.getRuntime().exec(arrayOf("logcat", "-d", "-t", "400", "-v", "time"))
                p.inputStream.bufferedReader().readText().lines()
                    .filter { l -> listOf("NKUL", "python", "AndroidRuntime", "FATAL", "Fatal signal", "libc", "DEBUG", "Abort", "ActivityManager", "chaquopy", "Choreographer")
                        .any { l.contains(it) } }
                    .takeLast(200).joinToString("\n")
            }.getOrElse { "journal illisible : ${it.message}" })
            return b.toString()
        }

        /** Lignes « Fatal signal » de notre journal : signal, adresse, fil fautif. */
        fun lignesSignal(): List<String> = runCatching {
            val p = Runtime.getRuntime().exec(arrayOf("logcat", "-d", "-v", "time"))
            p.inputStream.bufferedReader().readText().lines()
                .filter { it.contains("Fatal signal") || it.contains("Abort message") }.takeLast(3)
        }.getOrDefault(emptyList())

        /** Résumé lisible d'un plantage natif : signal, fil, bibliothèques et fonctions en cause. */
        fun resumePlantage(e: ApplicationExitInfo): String {
            val b = StringBuilder()
            lignesSignal().forEach { b.append(it.substringAfter(": ", it).trim()).append("\n") }
            val octets = runCatching { e.traceInputStream?.use { it.readBytes() } }.getOrNull()
            if (octets != null) {
                val chaines = chaines(octets)
                chaines.filter { it.startsWith("SIG") || it.contains("SEGV") || it.contains("BUS_") || it.contains("Abort") }
                    .distinct().take(4).forEach { b.append(it).append("\n") }
                val pile = chaines.filter { it.contains(".so") || it.startsWith("_Z") || it.startsWith("Py") || it.contains("::") }
                    .map { it.substringAfterLast("/") }.distinct().take(14)
                if (pile.isNotEmpty()) b.append("Pile : ").append(pile.joinToString(" › ")).append("\n")
            }
            return b.toString().trim()
        }

        private fun chaines(octets: ByteArray): List<String> {
            val chaines = mutableListOf<String>()
            val courant = StringBuilder()
            for (o in octets) {
                val c = o.toInt() and 0xff
                if (c in 32..126) courant.append(c.toChar()) else {
                    if (courant.length >= 4) chaines.add(courant.toString())
                    courant.setLength(0)
                }
            }
            if (courant.length >= 4) chaines.add(courant.toString())
            return chaines
        }

        /** Extrait d'un fichier binaire les suites de caractères lisibles utiles. */
        private fun chainesLisibles(octets: ByteArray?): String {
            if (octets == null) return "aucune trace conservée par Android"
            val chaines = mutableListOf<String>()
            val courant = StringBuilder()
            for (o in octets) {
                val c = o.toInt() and 0xff
                if (c in 32..126) courant.append(c.toChar()) else {
                    if (courant.length >= 4) chaines.add(courant.toString())
                    courant.setLength(0)
                }
            }
            if (courant.length >= 4) chaines.add(courant.toString())
            val utiles = chaines.filter { ch ->
                ch.contains(".so") || ch.contains("SIG") || ch.contains("signal") || ch.contains("Abort") ||
                    ch.contains("python") || ch.contains("nkul") || ch.contains("thread") ||
                    ch.startsWith("_Z") || ch.contains("::") || ch.contains("Py") || ch.contains("fault")
            }.distinct()
            return "${octets.size} octets ; ${utiles.size} chaînes utiles :\n" + utiles.take(160).joinToString("\n")
        }

        fun raison(r: Int): String = when (r) {
            ApplicationExitInfo.REASON_EXIT_SELF -> "fin normale"
            ApplicationExitInfo.REASON_SIGNALED -> "tué par signal"
            ApplicationExitInfo.REASON_LOW_MEMORY -> "manque de mémoire"
            ApplicationExitInfo.REASON_CRASH -> "plantage Java/Kotlin"
            ApplicationExitInfo.REASON_CRASH_NATIVE -> "plantage natif"
            ApplicationExitInfo.REASON_ANR -> "ne répondait plus (ANR)"
            ApplicationExitInfo.REASON_INITIALIZATION_FAILURE -> "échec du démarrage"
            ApplicationExitInfo.REASON_PERMISSION_CHANGE -> "permission modifiée"
            ApplicationExitInfo.REASON_EXCESSIVE_RESOURCE_USAGE -> "ressources excessives"
            ApplicationExitInfo.REASON_USER_REQUESTED -> "arrêt demandé (forcé ou balayé)"
            ApplicationExitInfo.REASON_USER_STOPPED -> "utilisateur arrêté"
            ApplicationExitInfo.REASON_DEPENDENCY_DIED -> "dépendance arrêtée"
            ApplicationExitInfo.REASON_OTHER -> "autre (système)"
            12 -> "processus gelé (freezer)"
            14 -> "mise à jour du paquet"
            else -> "raison $r"
        }
    }
}
