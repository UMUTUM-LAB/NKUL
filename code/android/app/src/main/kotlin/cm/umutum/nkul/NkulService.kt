// NKUL pour Android — © Metsiem Éric Gabriel
package cm.umutum.nkul

import android.app.Notification
import android.app.NotificationChannel
import android.app.NotificationManager
import android.app.PendingIntent
import android.app.Service
import android.content.Context
import android.content.Intent
import android.net.wifi.WifiManager
import android.os.Build
import android.os.IBinder
import org.json.JSONObject

/**
 * Garde le nœud NKUL vivant quand l'écran est éteint.
 *
 * NKUL n'a pas de serveur : personne ne peut « pousser » une notification au
 * téléphone. Le nœud doit donc rester à l'écoute lui-même — c'est le rôle de ce
 * service de premier plan, signalé par une notification permanente, discrète.
 * Il tient aussi le verrou multidiffusion du Wi-Fi, sans lequel Android jette
 * les annonces de découverte du réseau local.
 */
class NkulService : Service() {
    private var verrouMulticast: WifiManager.MulticastLock? = null
    private val surEvenement: (JSONObject) -> Unit = { traiter(it) }
    private var numero = 100

    override fun onBind(intent: Intent?): IBinder? = null

    override fun onCreate() {
        super.onCreate()
        creerCanaux(this)
        val n = Notification.Builder(this, CANAL_NOEUD)
            .setSmallIcon(R.drawable.ic_notif)
            .setContentTitle("NKUL est à l'écoute")
            .setContentText("Votre nœud reçoit les messages, sans serveur.")
            .setContentIntent(ouvrirAppli(this, null))
            .setOngoing(true)
            .build()
        if (Build.VERSION.SDK_INT >= 34) startForeground(1, n, TYPE_USAGE_SPECIAL)
        else startForeground(1, n)

        val wifi = applicationContext.getSystemService(Context.WIFI_SERVICE) as WifiManager
        verrouMulticast = wifi.createMulticastLock("nkul-decouverte").apply {
            setReferenceCounted(false)
            runCatching { acquire() }
        }
        Noyau.abonner(surEvenement)
    }

    override fun onStartCommand(intent: Intent?, flags: Int, startId: Int): Int {
        // Relancé par Android après la fermeture du processus : le nœud est
        // fermé (la phrase secrète n'est jamais gardée). On le dit, et l'on
        // ne prétend pas écouter.
        if (!Noyau.ouvert) {
            val n = Notification.Builder(this, CANAL_MESSAGES)
                .setSmallIcon(R.drawable.ic_notif)
                .setContentTitle("NKUL est verrouillé")
                .setContentText("Android a fermé NKUL. Touchez pour le rouvrir et recevoir vos messages.")
                .setContentIntent(ouvrirAppli(this, null))
                .setAutoCancel(true)
                .build()
            runCatching { getSystemService(NotificationManager::class.java).notify(2, n) }
            stopSelf()
            return START_NOT_STICKY
        }
        return START_STICKY
    }

    override fun onDestroy() {
        Noyau.desabonner(surEvenement)
        runCatching { verrouMulticast?.release() }
        super.onDestroy()
    }

    /** Un message arrive : on prévient, sauf si sa conversation est à l'écran. */
    private fun traiter(ev: JSONObject) {
        val type = ev.optString("type")
        if (type != "message.received" && type != "group.message" && type != "transfer.offered") return
        val pair = ev.optString("peer_id")
        if (Noyau.ecransVisibles > 0 && Noyau.conversationVisible != null && Noyau.conversationVisible == pair) return
        if (Noyau.ecransVisibles > 0 && type == "group.message") return
        val (titre, corps) = when (type) {
            "message.received" -> ev.optString("nom", "Nouveau message") to ev.optString("apercu", "")
            "transfer.offered" -> "Fichier proposé" to "Un correspondant vous propose un fichier."
            else -> "Message de groupe" to "Nouveau message dans un groupe."
        }
        val n = Notification.Builder(this, CANAL_MESSAGES)
            .setSmallIcon(R.drawable.ic_notif)
            .setContentTitle(titre)
            .setContentText(corps)
            .setStyle(Notification.BigTextStyle().bigText(corps))
            .setAutoCancel(true)
            .setContentIntent(ouvrirAppli(this, pair.ifEmpty { null }))
            .build()
        val nm = getSystemService(NotificationManager::class.java)
        runCatching { nm.notify(if (pair.isNotEmpty()) pair.hashCode() else numero++, n) }
    }

    companion object {
        const val CANAL_NOEUD = "noeud"
        const val CANAL_MESSAGES = "messages"
        /** ServiceInfo.FOREGROUND_SERVICE_TYPE_SPECIAL_USE (Android 14). */
        const val TYPE_USAGE_SPECIAL = 0x40000000

        fun creerCanaux(ctx: Context) {
            val nm = ctx.getSystemService(NotificationManager::class.java)
            nm.createNotificationChannel(NotificationChannel(CANAL_NOEUD, ctx.getString(R.string.canal_noeud),
                NotificationManager.IMPORTANCE_MIN).apply { setShowBadge(false) })
            nm.createNotificationChannel(NotificationChannel(CANAL_MESSAGES, ctx.getString(R.string.canal_messages),
                NotificationManager.IMPORTANCE_HIGH))
        }

        fun ouvrirAppli(ctx: Context, pair: String?): PendingIntent {
            val i = Intent(ctx, MainActivity::class.java)
                .addFlags(Intent.FLAG_ACTIVITY_NEW_TASK or Intent.FLAG_ACTIVITY_CLEAR_TOP)
            if (pair != null) i.putExtra("peer_id", pair)
            return PendingIntent.getActivity(ctx, pair?.hashCode() ?: 0, i,
                PendingIntent.FLAG_UPDATE_CURRENT or PendingIntent.FLAG_IMMUTABLE)
        }

        fun demarrer(ctx: Context) {
            ctx.startForegroundService(Intent(ctx, NkulService::class.java))
        }

        fun arreter(ctx: Context) {
            ctx.stopService(Intent(ctx, NkulService::class.java))
        }
    }
}
