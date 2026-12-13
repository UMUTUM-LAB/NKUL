// NKUL pour Android — Auteur : Metsiem Éric Gabriel
package cm.umutum.nkul

import android.Manifest
import android.app.NotificationManager
import android.content.Context
import android.content.Intent
import android.content.pm.PackageManager
import android.media.AudioAttributes
import android.media.Ringtone
import android.media.RingtoneManager
import android.os.Build
import android.os.Bundle
import android.os.Handler
import android.os.Looper
import android.os.PowerManager
import android.os.SystemClock
import android.os.VibrationEffect
import android.os.Vibrator
import android.view.Gravity
import android.view.WindowManager
import android.widget.LinearLayout
import android.widget.TextView
import org.json.JSONObject

/**
 * L'écran d'un appel vocal : entrant (décrocher, refuser), sortant (ça sonne),
 * puis en cours (muet, haut-parleur, raccrocher). La voix est chiffrée de bout
 * en bout par le noyau, comme les messages.
 *
 * Un appel révèle l'adresse réseau aux deux correspondants (le flux va en
 * direct, pour la latence) : le noyau refuse donc d'appeler un correspondant
 * non authentifié.
 */
class AppelActivity : EcranNkul() {
    private var callId = ""
    private var pair = ""
    private var entrant = false
    private var actifDepuis = 0L
    private var termine = false
    private var muet = false

    private lateinit var nom: TextView
    private lateinit var etat: TextView
    private lateinit var boutons: LinearLayout
    private var sonnerie: Ringtone? = null
    private var proximite: PowerManager.WakeLock? = null
    private val minuterie = Handler(Looper.getMainLooper())
    private val horloge = object : Runnable {
        override fun run() {
            if (actifDepuis > 0 && !termine) {
                val s = (SystemClock.elapsedRealtime() - actifDepuis) / 1000
                etat.text = "%02d:%02d".format(s / 60, s % 60) + (if (muet) "  ·  micro coupé" else "")
            }
            if (!termine) { verifier(); minuterie.postDelayed(this, 1000) }
        }
    }

    override fun construire() {
        if (Build.VERSION.SDK_INT >= 27) { setShowWhenLocked(true); setTurnScreenOn(true) }
        else @Suppress("DEPRECATION") window.addFlags(
            WindowManager.LayoutParams.FLAG_SHOW_WHEN_LOCKED or WindowManager.LayoutParams.FLAG_TURN_SCREEN_ON)
        window.addFlags(WindowManager.LayoutParams.FLAG_KEEP_SCREEN_ON)
        actionBar?.hide()

        callId = intent.getStringExtra("call_id") ?: ""
        pair = intent.getStringExtra("peer_id") ?: ""
        entrant = intent.getBooleanExtra("entrant", false)

        val racine = colonne(18, 28).apply {
            gravity = Gravity.CENTER_HORIZONTAL
            setBackgroundColor(couleur(R.color.petrole_profond))
        }
        racine.ajouter(android.widget.Space(this), MATCH, dp(40))
        racine.ajouter(android.widget.ImageView(this).apply {
            setImageResource(R.drawable.logo_barre); adjustViewBounds = true
        }, WRAP, dp(56))
        nom = texte(intent.getStringExtra("nom") ?: "", 28f, R.color.blanc, gras = true).apply { gravity = Gravity.CENTER }
        etat = texte(if (entrant) "Appel entrant…" else "Appel en cours…", 17f, R.color.barre_texte).apply { gravity = Gravity.CENTER }
        racine.ajouter(nom).ajouter(etat)
        racine.ajouter(texte("Chiffré de bout en bout · votre adresse réseau est visible de votre correspondant",
            12.5f, R.color.empreinte).apply { gravity = Gravity.CENTER })
        racine.ajouter(android.widget.Space(this), MATCH, 0, 1f)
        boutons = ligne(14).apply { gravity = Gravity.CENTER }
        racine.ajouter(boutons)
        racine.ajouter(android.widget.Space(this), MATCH, dp(30))
        setContentView(racine)

        getSystemService(NotificationManager::class.java).cancel(NkulService.NOTIF_APPEL)
        when (intent.getStringExtra("action")) {
            "decrocher" -> decrocher()
            "refuser" -> { repondre(false); return }
        }
        if (entrant && actifDepuis == 0L && intent.getStringExtra("action") == null) sonner()
        afficherBoutons()
        if (callId.isEmpty() && pair.isNotEmpty()) lancer()
        minuterie.post(horloge)
    }

    override fun onNewIntent(i: Intent) {
        super.onNewIntent(i)
        setIntent(i)
        when (i.getStringExtra("action")) {
            "decrocher" -> decrocher()
            "refuser" -> repondre(false)
        }
    }

    /** Appel sortant : vérifier le micro, puis proposer l'appel. */
    private fun lancer() {
        if (!microAutorise()) return
        etat.text = "Appel de ${nom.text}…"
        Noyau.async("appeler", pair) { r ->
            if (!r.ok()) { fin(r.erreur()); return@async }
            callId = r.optJSONObject("appel")?.optString("call_id") ?: ""
            etat.text = "Ça sonne…"
        }
    }

    private fun microAutorise(): Boolean {
        if (checkSelfPermission(Manifest.permission.RECORD_AUDIO) == PackageManager.PERMISSION_GRANTED) return true
        requestPermissions(arrayOf(Manifest.permission.RECORD_AUDIO), DEMANDE_MICRO)
        return false
    }

    override fun onRequestPermissionsResult(code: Int, permissions: Array<out String>, resultats: IntArray) {
        super.onRequestPermissionsResult(code, permissions, resultats)
        if (code != DEMANDE_MICRO) return
        if (resultats.firstOrNull() == PackageManager.PERMISSION_GRANTED) {
            if (callId.isEmpty()) lancer() else decrocher()
        } else {
            if (callId.isNotEmpty() && entrant) repondre(false)
            fin("Sans le micro, l'appel est impossible.")
        }
    }

    private fun decrocher() {
        arreterSonnerie()
        if (!microAutorise()) return
        repondre(true)
    }

    private fun repondre(oui: Boolean) {
        arreterSonnerie()
        if (callId.isEmpty()) { finish(); return }
        etat.text = if (oui) "Connexion…" else "Refusé"
        Noyau.async("repondre_appel", callId, oui) { r ->
            if (!r.ok()) fin(r.erreur())
            else if (!oui) fin("Appel refusé")
        }
    }

    private fun raccrocher() {
        Noyau.async("raccrocher", callId) { fin("Appel terminé") }
    }

    /** L'état réel, demandé au noyau chaque seconde : rien ne se perd entre deux événements. */
    private fun verifier() {
        Noyau.async("appel_en_cours") { r ->
            val a = r.optJSONObject("appel")
            if (a == null || (callId.isNotEmpty() && a.optString("call_id") != callId)) {
                if (callId.isNotEmpty() && !termine) fin("Appel terminé")
                return@async
            }
            if (callId.isEmpty()) callId = a.optString("call_id")
            if (a.optBoolean("actif") && actifDepuis == 0L) devenirActif()
        }
    }

    override fun evenement(ev: JSONObject) {
        val type = ev.optString("type")
        if (!type.startsWith("call.")) return
        val session = ev.optJSONObject("session")
        if (session != null && callId.isNotEmpty() && session.optString("call_id") != callId) return
        when (type) {
            "call.active" -> devenirActif()
            "call.ended" -> fin("Appel terminé")
            "call.rejected" -> fin(if (ev.optString("motif").contains("occup")) "Occupé" else "Appel refusé")
            "call.progress" -> if (actifDepuis == 0L && !entrant) etat.text = when (ev.optString("etape")) {
                "sonne" -> "Ça sonne…"
                "relance" -> "Nouvelle tentative…"
                "sans_accuse" -> "Pas de réponse du téléphone de ${nom.text}…"
                else -> etat.text
            }
            "call.micro_muet" -> if (ev.optBoolean("muet") && !muet)
                etat.text = "Votre micro ne capte presque rien"
        }
    }

    private fun devenirActif() {
        if (actifDepuis != 0L || termine) return
        arreterSonnerie()
        actifDepuis = SystemClock.elapsedRealtime()
        if (!MoteurAudio.demarrer(this)) etat.text = "Micro ou haut-parleur indisponible"
        NkulService.modeAppel(this, true)
        majProximite()
        afficherBoutons()
    }

    private fun fin(message: String) {
        if (termine) return
        termine = true
        arreterSonnerie()
        MoteurAudio.arreter(this)
        NkulService.modeAppel(this, false)
        relacherProximite()
        etat.text = message
        boutons.removeAllViews()
        minuterie.postDelayed({ finish() }, 1600)
    }

    private fun afficherBoutons() {
        boutons.removeAllViews()
        if (termine) return
        if (entrant && actifDepuis == 0L) {
            rond(R.drawable.ic_raccrocher, "Refuser", R.color.danger) { repondre(false) }
            rond(R.drawable.ic_appeler, "Décrocher", R.color.verifie) { decrocher() }
            return
        }
        if (actifDepuis > 0L) {
            rond(if (muet) R.drawable.ic_micro_coupe else R.drawable.ic_micro,
                if (muet) "Rétablir le micro" else "Couper le micro",
                if (muet) R.color.attente else R.color.petrole) {
                muet = !muet
                Noyau.async("appel_muet", muet)
                afficherBoutons()
            }
            val hp = MoteurAudio.hautParleur
            rond(if (hp) R.drawable.ic_haut_parleur else R.drawable.ic_ecouteur,
                if (hp) "Repasser à l'écouteur" else "Haut-parleur",
                if (hp) R.color.attente else R.color.petrole) {
                MoteurAudio.regler(this, !MoteurAudio.hautParleur)
                majProximite()
                afficherBoutons()
            }
        }
        rond(R.drawable.ic_raccrocher, "Raccrocher", R.color.danger) { raccrocher() }
    }

    /** Un bouton rond à icône ; son nom reste pour les lecteurs d'écran (appui long : infobulle). */
    private fun rond(icone: Int, nom: String, couleurId: Int, action: () -> Unit) {
        val b = boutonIcone(icone, nom, couleurId, R.color.blanc, taille = 68, action = action).apply {
            scaleX = 1.25f; scaleY = 1.25f
        }
        val cadre = LinearLayout(this).apply { gravity = Gravity.CENTER }
        cadre.addView(b, LinearLayout.LayoutParams(dp(68), dp(68)))
        boutons.ajouter(cadre, 0, WRAP, 1f)
    }

    private fun sonner() {
        runCatching {
            val uri = RingtoneManager.getActualDefaultRingtoneUri(this, RingtoneManager.TYPE_RINGTONE)
                ?: RingtoneManager.getDefaultUri(RingtoneManager.TYPE_RINGTONE)
            sonnerie = RingtoneManager.getRingtone(this, uri)?.apply {
                audioAttributes = AudioAttributes.Builder().setUsage(AudioAttributes.USAGE_NOTIFICATION_RINGTONE).build()
                if (Build.VERSION.SDK_INT >= 28) isLooping = true
                play()
            }
        }
        runCatching {
            val v = getSystemService(Vibrator::class.java)
            v?.vibrate(VibrationEffect.createWaveform(longArrayOf(0, 800, 600), 0))
        }
    }

    private fun arreterSonnerie() {
        runCatching { sonnerie?.stop() }
        sonnerie = null
        runCatching { getSystemService(Vibrator::class.java)?.cancel() }
    }

    /** Écran éteint contre l'oreille, sauf en haut-parleur. */
    private fun majProximite() {
        val pm = getSystemService(PowerManager::class.java)
        if (!MoteurAudio.hautParleur && actifDepuis > 0 && pm.isWakeLockLevelSupported(PowerManager.PROXIMITY_SCREEN_OFF_WAKE_LOCK)) {
            if (proximite == null) proximite = pm.newWakeLock(PowerManager.PROXIMITY_SCREEN_OFF_WAKE_LOCK, "nkul:appel")
            if (proximite?.isHeld == false) proximite?.acquire(4 * 60 * 60 * 1000L)
        } else relacherProximite()
    }

    private fun relacherProximite() {
        runCatching { if (proximite?.isHeld == true) proximite?.release() }
    }

    override fun onDestroy() {
        minuterie.removeCallbacksAndMessages(null)
        arreterSonnerie()
        relacherProximite()
        if (!termine && actifDepuis > 0L) { MoteurAudio.arreter(this); NkulService.modeAppel(this, false) }
        super.onDestroy()
    }

    @Deprecated("API de l'Activity du cadre Android")
    override fun onBackPressed() {
        // Retour : l'appel continue, l'écran se range (notification « appel en cours »)
        if (actifDepuis > 0L) moveTaskToBack(true) else super.onBackPressed()
    }

    companion object {
        const val DEMANDE_MICRO = 51

        fun appeler(ctx: Context, peerId: String, nom: String) {
            ctx.startActivity(Intent(ctx, AppelActivity::class.java).putExtra("peer_id", peerId).putExtra("nom", nom))
        }
    }
}
