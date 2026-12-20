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
        premierPlan(false)

        val wifi = applicationContext.getSystemService(Context.WIFI_SERVICE) as WifiManager
        verrouMulticast = wifi.createMulticastLock("nkul-decouverte").apply {
            setReferenceCounted(false)
            runCatching { acquire() }
        }
        Noyau.abonner(surEvenement)
        // Écran éteint : NKUL se verrouille (il continue de recevoir).
        registerReceiver(ecranEteint, android.content.IntentFilter(Intent.ACTION_SCREEN_OFF))
    }

    private val ecranEteint = object : android.content.BroadcastReceiver() {
        override fun onReceive(c: Context, i: Intent) { Noyau.verrouillerEcran(c) }
    }

    /**
     * Notification permanente. Pendant un appel, le service déclare aussi
     * l'usage du micro : sans cela, Android 14 coupe le micro écran éteint.
     */
    private fun premierPlan(appel: Boolean) {
        val n = Notification.Builder(this, CANAL_NOEUD)
            .setSmallIcon(R.drawable.ic_notif)
            .setContentTitle(if (appel) "Appel NKUL en cours" else "NKUL est à l'écoute")
            .setContentText(if (appel) "Touchez pour revenir à l'appel." else "Votre nœud reçoit les messages, sans serveur.")
            .setContentIntent(if (appel) PendingIntent.getActivity(this, 3,
                Intent(this, AppelActivity::class.java).addFlags(Intent.FLAG_ACTIVITY_NEW_TASK or Intent.FLAG_ACTIVITY_REORDER_TO_FRONT),
                PendingIntent.FLAG_UPDATE_CURRENT or PendingIntent.FLAG_IMMUTABLE) else ouvrirAppli(this, null))
            .setOngoing(true)
            .build()
        val micro = appel && checkSelfPermission(android.Manifest.permission.RECORD_AUDIO) ==
            android.content.pm.PackageManager.PERMISSION_GRANTED
        runCatching {
            when {
                Build.VERSION.SDK_INT >= 34 -> startForeground(1, n, TYPE_USAGE_SPECIAL or (if (micro) TYPE_MICRO else 0))
                Build.VERSION.SDK_INT >= 30 && micro -> startForeground(1, n, TYPE_MICRO)
                else -> startForeground(1, n)
            }
        }.onFailure { runCatching { startForeground(1, n) } }
    }

    override fun onStartCommand(intent: Intent?, flags: Int, startId: Int): Int {
        when (intent?.action) {
            ACTION_APPEL_DEBUT -> { if (Noyau.ouvert) premierPlan(true); return START_STICKY }
            ACTION_APPEL_FIN -> { if (Noyau.ouvert) premierPlan(false); return START_STICKY }
        }
        // Relancé par Android après la fermeture du processus : le nœud est
        // fermé (la phrase secrète n'est jamais gardée). On le dit, et l'on
        // ne prétend pas écouter.
        if (!Noyau.ouvert) {
            val n = Notification.Builder(this, CANAL_MESSAGES)
                .setSmallIcon(R.drawable.ic_notif)
                .setContentTitle(tr("NKUL est verrouillé"))
                .setContentText(tr("Android a fermé NKUL. Touchez pour le rouvrir et recevoir vos messages."))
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
        runCatching { unregisterReceiver(ecranEteint) }
        super.onDestroy()
    }

    /** Un appel arrive : l'écran d'appel s'ouvre, ou une notification plein écran le propose. */
    private fun appelEntrant(ev: JSONObject) {
        val session = ev.optJSONObject("session") ?: return
        val pair = ev.optJSONObject("peer")
        val callId = session.optString("call_id")
        val nom = pair?.optString("nom")?.ifBlank { null } ?: session.optString("nom", "Correspondant")
        val video = session.optBoolean("video")
        val vers = { action: String? ->
            Intent(this, AppelActivity::class.java)
                .addFlags(Intent.FLAG_ACTIVITY_NEW_TASK or Intent.FLAG_ACTIVITY_CLEAR_TOP)
                .putExtra("call_id", callId).putExtra("peer_id", session.optString("peer_id"))
                .putExtra("nom", nom).putExtra("entrant", true).putExtra("video", video)
                .apply { if (action != null) putExtra("action", action) }
        }
        if (Noyau.ecransVisibles > 0) { runCatching { startActivity(vers(null)) }; return }
        val ecran = PendingIntent.getActivity(this, 10, vers(null), PendingIntent.FLAG_UPDATE_CURRENT or PendingIntent.FLAG_IMMUTABLE)
        val oui = PendingIntent.getActivity(this, 11, vers("decrocher"), PendingIntent.FLAG_UPDATE_CURRENT or PendingIntent.FLAG_IMMUTABLE)
        val non = PendingIntent.getActivity(this, 12, vers("refuser"), PendingIntent.FLAG_UPDATE_CURRENT or PendingIntent.FLAG_IMMUTABLE)
        val audio = PendingIntent.getActivity(this, 14, vers("decrocher_audio"), PendingIntent.FLAG_UPDATE_CURRENT or PendingIntent.FLAG_IMMUTABLE)
        val b = Notification.Builder(this, CANAL_APPELS)
            .setSmallIcon(R.drawable.ic_notif)
            .setContentTitle(tr(if (video) "Appel vidéo de $nom" else "Appel de $nom"))
            .setContentText(tr(if (video) "Appel vidéo NKUL, chiffré de bout en bout" else "Appel vocal NKUL, chiffré de bout en bout"))
            .setCategory(Notification.CATEGORY_CALL)
            .setFullScreenIntent(ecran, true)
            .setContentIntent(ecran)
            .addAction(Notification.Action.Builder(null, tr("Refuser"), non).build())
        if (video) b.addAction(Notification.Action.Builder(null, tr("Audio seul"), audio).build())
        b.addAction(Notification.Action.Builder(null, tr(if (video) "Vidéo" else "Décrocher"), oui).build())
            .setOngoing(true)
            .setTimeoutAfter(60_000)
        val n = b.build()
        runCatching { getSystemService(NotificationManager::class.java).notify(NOTIF_APPEL, n) }
    }

    /** Un message arrive : on prévient, sauf si sa conversation est à l'écran. */
    private fun traiter(ev: JSONObject) {
        val type = ev.optString("type")
        if (type == "notifications.silence") { Noyau.silence = ev.optBoolean("actif"); return }
        if (type == "call.incoming") { appelEntrant(ev); return }
        if (type == "call.ended" || type == "call.active" || type == "call.rejected") {
            runCatching { getSystemService(NotificationManager::class.java).cancel(NOTIF_APPEL) }
            return
        }
        if (type == "call.historique") { appelManque(ev); return }
        if (type != "message.received" && type != "group.message" && type != "transfer.offered" && type != "group.invited") return
        val pair = ev.optString("peer_id")
        if (Noyau.ecransVisibles > 0 && Noyau.conversationVisible != null && Noyau.conversationVisible == pair) return
        if (Noyau.ecransVisibles > 0 && (type == "group.message" || type == "group.invited")) return
        val (titre, corps) = when (type) {
            "message.received" -> ev.optString("nom", "Nouveau message") to ev.optString("apercu", "")
            "transfer.offered" -> tr("Fichier proposé") to tr("Un correspondant vous propose un fichier.")
            "group.invited" -> tr("Invitation de groupe") to (tr("Invitation au groupe") + " « ${ev.optString("name")} ». " +
                tr("Ouvrez l'onglet Groupes et saisissez le totem."))
            else -> tr("Message de groupe") to tr("Nouveau message dans un groupe.")
        }
        // Ne pas déranger : même notification, sur le canal sans son ni vibration
        val b = Notification.Builder(this, if (Noyau.silence) CANAL_SILENCE else CANAL_MESSAGES)
            .setSmallIcon(R.drawable.ic_notif)
            .setContentTitle(titre)
            .setContentText(corps)
            .setStyle(Notification.BigTextStyle().bigText(corps))
            .setAutoCancel(true)
            .setContentIntent(ouvrirAppli(this, pair.ifEmpty { null }))
        // Répondre sans ouvrir l'application, ou marquer comme lu
        if (type == "message.received" && pair.isNotEmpty()) {
            b.addAction(Notification.Action.Builder(null, tr("Répondre"), ReponseRecepteur.intention(this, pair, true))
                .addRemoteInput(android.app.RemoteInput.Builder(ReponseRecepteur.CLE_TEXTE).setLabel(tr("Votre réponse")).build())
                .setAllowGeneratedReplies(false)
                .build())
            b.addAction(Notification.Action.Builder(null, tr("Marquer comme lu"), ReponseRecepteur.intention(this, pair, false)).build())
        }
        val nm = getSystemService(NotificationManager::class.java)
        runCatching { nm.notify(if (pair.isNotEmpty()) pair.hashCode() else numero++, b.build()) }
    }

    /** Appel manqué : une notification qui reste, avec « Rappeler ». */
    private fun appelManque(ev: JSONObject) {
        if (ev.optString("issue") != "manqué") return
        val session = ev.optJSONObject("session") ?: return
        val pair = session.optString("peer_id")
        val nom = session.optString("nom").ifBlank { "Un correspondant" }
        val rappeler = PendingIntent.getActivity(this, pair.hashCode() + 1,
            Intent(this, AppelActivity::class.java).addFlags(Intent.FLAG_ACTIVITY_NEW_TASK)
                .putExtra("peer_id", pair).putExtra("nom", nom),
            PendingIntent.FLAG_UPDATE_CURRENT or PendingIntent.FLAG_IMMUTABLE)
        val historique = PendingIntent.getActivity(this, 13,
            Intent(this, AppelsActivity::class.java).addFlags(Intent.FLAG_ACTIVITY_NEW_TASK),
            PendingIntent.FLAG_UPDATE_CURRENT or PendingIntent.FLAG_IMMUTABLE)
        val n = Notification.Builder(this, if (Noyau.silence) CANAL_SILENCE else CANAL_MESSAGES)
            .setSmallIcon(R.drawable.ic_notif)
            .setContentTitle(tr("Appel manqué"))
            .setContentText(nom)
            .setCategory(Notification.CATEGORY_MISSED_CALL)
            .setContentIntent(historique)
            .setAutoCancel(true)
            .addAction(Notification.Action.Builder(null, tr("Rappeler"), rappeler).build())
            .build()
        runCatching { getSystemService(NotificationManager::class.java).notify(pair.hashCode() + 7, n) }
    }

    companion object {
        const val CANAL_NOEUD = "noeud"
        const val CANAL_MESSAGES = "messages"
        const val CANAL_APPELS = "appels"
        const val CANAL_SILENCE = "silence"
        const val NOTIF_APPEL = 3
        const val ACTION_APPEL_DEBUT = "cm.umutum.nkul.APPEL_DEBUT"
        const val ACTION_APPEL_FIN = "cm.umutum.nkul.APPEL_FIN"
        /** ServiceInfo.FOREGROUND_SERVICE_TYPE_MICROPHONE (Android 11). */
        const val TYPE_MICRO = 0x80
        /** ServiceInfo.FOREGROUND_SERVICE_TYPE_SPECIAL_USE (Android 14). */
        const val TYPE_USAGE_SPECIAL = 0x40000000

        fun creerCanaux(ctx: Context) {
            val nm = ctx.getSystemService(NotificationManager::class.java)
            nm.createNotificationChannel(NotificationChannel(CANAL_NOEUD, ctx.getString(R.string.canal_noeud),
                NotificationManager.IMPORTANCE_MIN).apply { setShowBadge(false) })
            nm.createNotificationChannel(NotificationChannel(CANAL_MESSAGES, ctx.getString(R.string.canal_messages),
                NotificationManager.IMPORTANCE_HIGH))
            nm.createNotificationChannel(NotificationChannel(CANAL_SILENCE, "Ne pas déranger",
                NotificationManager.IMPORTANCE_LOW).apply { setSound(null, null); enableVibration(false) })
            nm.createNotificationChannel(NotificationChannel(CANAL_APPELS, "Appels",
                NotificationManager.IMPORTANCE_HIGH).apply {
                setSound(null, null)               // l'écran d'appel sonne lui-même
                lockscreenVisibility = Notification.VISIBILITY_PUBLIC
            })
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

        /** Début ou fin d'appel : notification et usage du micro écran éteint. */
        fun modeAppel(ctx: Context, appel: Boolean) {
            runCatching {
                ctx.startService(Intent(ctx, NkulService::class.java)
                    .setAction(if (appel) ACTION_APPEL_DEBUT else ACTION_APPEL_FIN))
            }
        }

        fun arreter(ctx: Context) {
            ctx.stopService(Intent(ctx, NkulService::class.java))
        }
    }
}
