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
 * L'écran d'un appel vocal ou vidéo : entrant (décrocher en audio ou en vidéo,
 * refuser), sortant (ça sonne), puis en cours (muet, caméra, haut-parleur,
 * raccrocher). La voix est chiffrée de bout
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
    /** Appel sortant réellement tenté, et non raccroché par nous : on propose alors le répondeur. */
    private var appelTente = false
    private var raccrocheParMoi = false
    private var muet = false
    /** Appel vidéo (proposé ou reçu) ; `cameraCoupee` : on n'envoie pas d'image. */
    private var video = false
    private var cameraCoupee = false
    private var cameraAvant = true
    private var reponseVideo = true

    private lateinit var imageDistante: android.widget.ImageView
    private lateinit var imageLocale: android.widget.ImageView
    private lateinit var habillage: LinearLayout
    private val affichage = AffichageDistant { b ->
        imageDistante.setImageBitmap(b)
        if (imageDistante.visibility != android.view.View.VISIBLE) {
            imageDistante.visibility = android.view.View.VISIBLE
            habillage.setBackgroundColor(android.graphics.Color.TRANSPARENT)
        }
    }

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
        video = intent.getBooleanExtra("video", false)

        val cadre = android.widget.FrameLayout(this).apply { setBackgroundColor(android.graphics.Color.BLACK) }
        imageDistante = android.widget.ImageView(this).apply {
            scaleType = android.widget.ImageView.ScaleType.FIT_CENTER
            visibility = android.view.View.GONE
        }
        cadre.addView(imageDistante, android.widget.FrameLayout.LayoutParams(MATCH, MATCH))
        val racine = colonne(18, 28).apply {
            gravity = Gravity.CENTER_HORIZONTAL
            setBackgroundColor(couleur(R.color.petrole_profond))
        }
        habillage = racine
        cadre.addView(racine, android.widget.FrameLayout.LayoutParams(MATCH, MATCH))
        imageLocale = android.widget.ImageView(this).apply {
            scaleType = android.widget.ImageView.ScaleType.CENTER_CROP
            clipToOutline = true
            background = fond(R.color.petrole, 14)
            visibility = android.view.View.GONE
            elevation = dp(6).toFloat()
        }
        cadre.addView(imageLocale, android.widget.FrameLayout.LayoutParams(dp(108), dp(144), Gravity.TOP or Gravity.END).apply {
            setMargins(0, dp(36), dp(14), 0)
        })
        racine.ajouter(android.widget.Space(this), MATCH, dp(40))
        racine.ajouter(android.widget.ImageView(this).apply {
            setImageResource(R.drawable.logo_barre); adjustViewBounds = true
        }, WRAP, dp(56))
        nom = texte(intent.getStringExtra("nom") ?: "", 28f, R.color.blanc, gras = true).apply { gravity = Gravity.CENTER }
        etat = texte(when {
            entrant && video -> "Appel vidéo entrant…"
            entrant -> "Appel entrant…"
            video -> "Appel vidéo…"
            else -> "Appel en cours…"
        }, 17f, R.color.barre_texte).apply { gravity = Gravity.CENTER }
        racine.ajouter(nom).ajouter(etat)
        racine.ajouter(texte("Chiffré de bout en bout · votre adresse réseau est visible de votre correspondant",
            12.5f, R.color.empreinte).apply { gravity = Gravity.CENTER })
        racine.ajouter(android.widget.Space(this), MATCH, 0, 1f)
        boutons = ligne(14).apply { gravity = Gravity.CENTER }
        racine.ajouter(boutons)
        racine.ajouter(android.widget.Space(this), MATCH, dp(30))
        setContentView(cadre)

        getSystemService(NotificationManager::class.java).cancel(NkulService.NOTIF_APPEL)
        when (intent.getStringExtra("action")) {
            "decrocher" -> decrocher(video)
            "decrocher_audio" -> decrocher(false)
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
            "decrocher" -> decrocher(video)
            "decrocher_audio" -> decrocher(false)
            "refuser" -> repondre(false)
        }
    }

    /** Appel sortant : vérifier le micro (et la caméra), puis proposer l'appel. */
    private fun lancer() {
        if (!microAutorise(video)) return
        etat.text = if (video) "Appel vidéo de ${nom.text}…" else "Appel de ${nom.text}…"
        if (video) cameraLocale(true)
        appelTente = true
        Noyau.async("appeler", pair, video) { r ->
            if (!r.ok()) { fin(r.erreur()); return@async }
            callId = r.optJSONObject("appel")?.optString("call_id") ?: ""
            etat.text = "Ça sonne…"
        }
    }

    private fun autorise(p: String) = checkSelfPermission(p) == PackageManager.PERMISSION_GRANTED

    private fun microAutorise(avecCamera: Boolean = false): Boolean {
        val manque = listOfNotNull(
            Manifest.permission.RECORD_AUDIO.takeIf { !autorise(it) },
            Manifest.permission.CAMERA.takeIf { avecCamera && !autorise(it) })
        if (manque.isEmpty()) return true
        requestPermissions(manque.toTypedArray(), DEMANDE_MICRO)
        return false
    }

    override fun onRequestPermissionsResult(code: Int, permissions: Array<out String>, resultats: IntArray) {
        super.onRequestPermissionsResult(code, permissions, resultats)
        if (code == DEMANDE_CAMERA) {
            if (autorise(Manifest.permission.CAMERA)) {
                cameraCoupee = false
                Noyau.async("appel_camera", false)
                cameraLocale(true)
                afficherBoutons()
            }
            return
        }
        if (code != DEMANDE_MICRO) return
        if (autorise(Manifest.permission.RECORD_AUDIO)) {
            if (video && !autorise(Manifest.permission.CAMERA)) {
                // Sans caméra, l'appel vidéo se fait en audio : on reçoit l'image, on n'en envoie pas.
                cameraCoupee = true
                bulle("Caméra refusée : votre correspondant ne vous verra pas.")
            }
            if (callId.isEmpty()) lancer() else decrocher(reponseVideo && !cameraCoupee)
        } else {
            if (callId.isNotEmpty() && entrant) repondre(false)
            fin("Sans le micro, l'appel est impossible.")
        }
    }

    /** Décrocher ; pour un appel vidéo, `avecImage` = faux répond « en audio » (caméra coupée). */
    private fun decrocher(avecImage: Boolean = video) {
        arreterSonnerie()
        reponseVideo = avecImage
        if (!video) reponseVideo = false
        if (video && !avecImage) cameraCoupee = true
        if (!microAutorise(video && avecImage && !cameraCoupee)) return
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
        raccrocheParMoi = true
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
            if (a.optBoolean("video") && !video) { video = true; afficherBoutons() }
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
        if (video) {
            // Vidéo : haut-parleur d'office, l'écran reste allumé ; l'image du correspondant s'affiche dès qu'elle arrive.
            MoteurAudio.regler(this, true)
            if (cameraCoupee) Noyau.async("appel_camera", true)
            else cameraLocale(true)
            affichage.demarrer()
            nom.textSize = 18f
        }
        majProximite()
        afficherBoutons()
    }

    /** Notre caméra : ouverte (aperçu en vignette), ou fermée. */
    private fun cameraLocale(oui: Boolean) {
        if (oui && !cameraCoupee && autorise(Manifest.permission.CAMERA)) {
            val ok = MoteurVideo.demarrer(this, cameraAvant) { b ->
                imageLocale.setImageBitmap(b)
                imageLocale.scaleX = if (MoteurVideo.enMiroir) -1f else 1f
                imageLocale.visibility = android.view.View.VISIBLE
            }
            if (!ok) { bulle("Caméra indisponible."); cameraCoupee = true }
        } else {
            MoteurVideo.arreter()
            imageLocale.visibility = android.view.View.GONE
        }
    }

    override fun onStart() {
        super.onStart()
        // La caméra ne filme qu'écran ouvert (Android l'exige) ; elle reprend au retour.
        if (video && !termine && (actifDepuis > 0L || (!entrant && callId.isNotEmpty())) && !MoteurVideo.enMarche) cameraLocale(true)
        if (video && !termine && actifDepuis > 0L) affichage.demarrer()
    }

    override fun onStop() {
        if (video) { MoteurVideo.arreter(); affichage.arreter() }
        super.onStop()
    }

    private fun fin(message: String) {
        if (termine) return
        termine = true
        arreterSonnerie()
        MoteurAudio.arreter(this)
        MoteurVideo.arreter()
        affichage.arreter()
        imageDistante.visibility = android.view.View.GONE
        imageLocale.visibility = android.view.View.GONE
        habillage.setBackgroundColor(couleur(R.color.petrole_profond))
        NkulService.modeAppel(this, false)
        relacherProximite()
        etat.text = message
        boutons.removeAllViews()
        if (!entrant && appelTente && actifDepuis == 0L && !raccrocheParMoi && pair.isNotEmpty()) {
            proposerRepondeur(message); return
        }
        minuterie.postDelayed({ finish() }, 1600)
    }

    // ------------------------------------------------------------ répondeur

    /** Personne n'a décroché : laisser un message vocal, comme sur PC. */
    private fun proposerRepondeur(message: String) {
        etat.text = message + "\n" + tr("Laisser un message vocal ?")
        rond(R.drawable.ic_raccrocher, "Fermer", R.color.danger) { finish() }
        rond(R.drawable.ic_micro, "Laisser un message vocal", R.color.tuile_vocal) { enregistrerRepondeur() }
    }

    private val minuterieRepondeur = object : Runnable {
        override fun run() {
            if (!EnregistreurVocal.enCours) return
            etat.text = tr("Parlez : votre message pour") + " ${nom.text}\n● " + LecteurAudio.format(EnregistreurVocal.ecoule.toInt())
            minuterie.postDelayed(this, 250)
        }
    }

    private fun enregistrerRepondeur() {
        boutons.removeAllViews()
        // Le signal, puis l'enregistrement
        runCatching { android.media.ToneGenerator(android.media.AudioManager.STREAM_MUSIC, 80)
            .startTone(android.media.ToneGenerator.TONE_PROP_BEEP, 350) }
        minuterie.postDelayed({
            if (isFinishing) return@postDelayed
            if (!EnregistreurVocal.demarrer(this) { envoyerRepondeur() }) { etat.text = tr("Le micro est indisponible."); return@postDelayed }
            minuterie.post(minuterieRepondeur)
            rond(R.drawable.ic_supprimer, "Annuler", R.color.danger) { EnregistreurVocal.annuler(); finish() }
            rond(R.drawable.ic_envoyer, "Envoyer le message", R.color.tuile_vocal) { envoyerRepondeur() }
        }, 450)
    }

    private fun envoyerRepondeur() {
        minuterie.removeCallbacks(minuterieRepondeur)
        val r = EnregistreurVocal.terminer()
        boutons.removeAllViews()
        if (r == null) { etat.text = tr("Message trop court."); minuterie.postDelayed({ finish() }, 1500); return }
        etat.text = tr("Envoi du message…")
        Noyau.async("envoyer_media", pair, r.first.absolutePath, "repondeur", r.second, "") { x ->
            bulle(if (x.ok()) tr("Message laissé à") + " ${nom.text}." else x.erreur())
            finish()
        }
    }

    private fun afficherBoutons() {
        boutons.removeAllViews()
        if (termine) return
        if (entrant && actifDepuis == 0L) {
            rond(R.drawable.ic_raccrocher, "Refuser", R.color.danger) { repondre(false) }
            if (video) {
                rond(R.drawable.ic_appeler, "Répondre en audio seulement", R.color.petrole) { decrocher(false) }
                rond(R.drawable.ic_video, "Répondre en vidéo", R.color.verifie) { decrocher(true) }
            } else rond(R.drawable.ic_appeler, "Décrocher", R.color.verifie) { decrocher(false) }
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
            if (video) {
                rond(if (cameraCoupee) R.drawable.ic_video_coupee else R.drawable.ic_video,
                    if (cameraCoupee) "Rallumer la caméra" else "Couper la caméra",
                    if (cameraCoupee) R.color.attente else R.color.petrole) {
                    if (cameraCoupee && !autorise(Manifest.permission.CAMERA)) {
                        requestPermissions(arrayOf(Manifest.permission.CAMERA), DEMANDE_CAMERA); return@rond
                    }
                    cameraCoupee = !cameraCoupee
                    Noyau.async("appel_camera", cameraCoupee)
                    cameraLocale(!cameraCoupee)
                    afficherBoutons()
                }
                if (!cameraCoupee) rond(R.drawable.ic_changer_camera, "Changer de caméra", R.color.petrole) {
                    cameraAvant = !cameraAvant
                    cameraLocale(true)
                }
            }
        }
        rond(R.drawable.ic_raccrocher, "Raccrocher", R.color.danger) { raccrocher() }
    }

    /** Un bouton rond à icône ; son nom reste pour les lecteurs d'écran (appui long : infobulle). */
    private fun rond(icone: Int, nom: String, couleurId: Int, action: () -> Unit) {
        val taille = if (video && actifDepuis > 0L) 54 else 68
        val b = boutonIcone(icone, nom, couleurId, R.color.blanc, taille = taille, action = action).apply {
            if (taille == 68) { scaleX = 1.25f; scaleY = 1.25f }
        }
        val cadre = LinearLayout(this).apply { gravity = Gravity.CENTER }
        cadre.addView(b, LinearLayout.LayoutParams(dp(taille), dp(taille)))
        boutons.ajouter(cadre, 0, WRAP, 1f)
    }

    private fun sonner() {
        if (Noyau.silence) return          // Ne pas déranger : l'écran s'affiche sans sonner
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
        if (!video && !MoteurAudio.hautParleur && actifDepuis > 0 && pm.isWakeLockLevelSupported(PowerManager.PROXIMITY_SCREEN_OFF_WAKE_LOCK)) {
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
        affichage.arreter()
        MoteurVideo.arreter()
        EnregistreurVocal.annuler()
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
        const val DEMANDE_CAMERA = 52

        fun appeler(ctx: Context, peerId: String, nom: String, video: Boolean = false) {
            ctx.startActivity(Intent(ctx, AppelActivity::class.java).putExtra("peer_id", peerId)
                .putExtra("nom", nom).putExtra("video", video))
        }
    }
}
