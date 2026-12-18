// NKUL pour Android — Auteur : Metsiem Éric Gabriel
package cm.umutum.nkul

import android.app.Notification
import android.app.NotificationManager
import android.app.PendingIntent
import android.app.RemoteInput
import android.content.BroadcastReceiver
import android.content.Context
import android.content.Intent

/**
 * Actions d'une notification de message : « Répondre » (la réponse part
 * chiffrée, sans ouvrir l'application) et « Marquer comme lu » (l'accusé ✓✓
 * part au correspondant).
 */
class ReponseRecepteur : BroadcastReceiver() {
    override fun onReceive(ctx: Context, intent: Intent) {
        val pair = intent.getStringExtra(EXTRA_PAIR) ?: return
        val repondre = intent.action == ACTION_REPONDRE
        val texte = if (repondre) RemoteInput.getResultsFromIntent(intent)?.getCharSequence(CLE_TEXTE)?.toString()?.trim() else null
        val nm = ctx.getSystemService(NotificationManager::class.java)
        if (!Noyau.ouvert) {
            confirmer(ctx, nm, pair, "NKUL est verrouillé : ouvrez-le pour répondre.")
            return
        }
        val fin = goAsync()
        Noyau.fond {
            try {
                if (repondre && !texte.isNullOrEmpty()) {
                    val r = Noyau.appel("envoyer", pair, texte)
                    if (r.ok()) {
                        Noyau.appel("marquer_lu", pair)
                        nm.cancel(pair.hashCode())
                    } else confirmer(ctx, nm, pair, "Réponse non envoyée : ${r.erreur()}")
                } else {
                    Noyau.appel("marquer_lu", pair)
                    nm.cancel(pair.hashCode())
                }
            } finally { fin.finish() }
        }
    }

    private fun confirmer(ctx: Context, nm: NotificationManager, pair: String, message: String) {
        val n = Notification.Builder(ctx, NkulService.CANAL_MESSAGES)
            .setSmallIcon(R.drawable.ic_notif)
            .setContentTitle(tr("NKUL"))
            .setContentText(message)
            .setContentIntent(NkulService.ouvrirAppli(ctx, pair))
            .setAutoCancel(true)
            .build()
        runCatching { nm.notify(pair.hashCode(), n) }
    }

    companion object {
        const val ACTION_REPONDRE = "cm.umutum.nkul.REPONDRE"
        const val ACTION_LU = "cm.umutum.nkul.LU"
        const val EXTRA_PAIR = "peer_id"
        const val CLE_TEXTE = "reponse"

        fun intention(ctx: Context, pair: String, repondre: Boolean): PendingIntent {
            val i = Intent(ctx, ReponseRecepteur::class.java)
                .setAction(if (repondre) ACTION_REPONDRE else ACTION_LU)
                .putExtra(EXTRA_PAIR, pair)
            // La réponse saisie doit pouvoir être ajoutée à l'intention : MUTABLE
            val drapeaux = PendingIntent.FLAG_UPDATE_CURRENT or
                (if (repondre) PendingIntent.FLAG_MUTABLE else PendingIntent.FLAG_IMMUTABLE)
            return PendingIntent.getBroadcast(ctx, pair.hashCode() + (if (repondre) 1 else 2), i, drapeaux)
        }
    }
}
