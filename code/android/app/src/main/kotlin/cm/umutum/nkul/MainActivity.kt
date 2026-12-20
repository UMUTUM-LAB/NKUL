// NKUL pour Android — © Metsiem Éric Gabriel
package cm.umutum.nkul

import android.Manifest
import android.app.Activity
import android.app.AlertDialog
import android.content.ClipData
import android.content.ClipboardManager
import android.content.Intent
import android.content.pm.ApplicationInfo
import android.content.pm.PackageManager
import android.os.Build
import android.os.Bundle
import android.view.Gravity
import android.view.inputmethod.EditorInfo
import android.widget.ImageView
import android.widget.LinearLayout
import android.widget.ProgressBar
import android.widget.TextView
import com.chaquo.python.Python
import java.io.File

/**
 * Accueil : création de l'identité au premier lancement, puis déverrouillage
 * par la phrase secrète. Le nœud démarre ici ; le reste de l'application
 * suppose qu'il est ouvert.
 */
class MainActivity : Activity() {
    private lateinit var racine: LinearLayout
    private lateinit var attente: LinearLayout
    private lateinit var message: TextView

    private var existe = false

    override fun onCreate(etat: Bundle?) {
        super.onCreate(etat)
        NkulService.creerCanaux(this)
        if (Noyau.ouvert) {
            if (Noyau.verrouEcran) {
                // Écran verrouillé : le nœud tourne, on vérifie seulement que c'est bien vous.
                existe = true
                construire()
                if (Empreinte.active(this)) parEmpreinte()
            } else entrer()
            return
        }
        // Python démarre hors du fil de l'écran : au premier lancement, il
        // décompresse sa bibliothèque, ce qui prend quelques secondes.
        val accueil = colonne(14, 24).apply { gravity = Gravity.CENTER; setBackgroundColor(couleur(R.color.panneau)) }
        accueil.addView(ImageView(this).apply { setImageResource(R.mipmap.ic_launcher) },
            LinearLayout.LayoutParams(dp(84), dp(84)))
        accueil.ajouter(ProgressBar(this), WRAP)
        accueil.ajouter(sousTitre("Préparation de NKUL…").apply { gravity = Gravity.CENTER })
        setContentView(accueil)
        Noyau.fond {
            Noyau.demarrer(this)
            val e = Noyau.appel("etat", Noyau.dossier)
            Noyau.ecran {
                if (isFinishing) return@ecran
                if (intent.getBooleanExtra("autotest", false) && estVersionEssai()) { lancerEpreuve(); return@ecran }
                if (Noyau.ouvert || e.optBoolean("ouvert")) { Noyau.noterOuvert(true); entrer(); return@ecran }
                existe = e.optBoolean("initialise")
                construire()
                if (existe && Empreinte.active(this)) parEmpreinte() else demanderNotifications()
            }
        }
    }

    private fun demanderNotifications() {
        if (Build.VERSION.SDK_INT >= 33 &&
            checkSelfPermission(Manifest.permission.POST_NOTIFICATIONS) != PackageManager.PERMISSION_GRANTED) {
            requestPermissions(arrayOf(Manifest.permission.POST_NOTIFICATIONS), 7)
        }
    }

    override fun onNewIntent(i: Intent) {
        super.onNewIntent(i)
        intent = i
        if (Noyau.ouvert && !Noyau.verrouEcran) entrer()
    }

    @Deprecated("API de l'Activity du cadre Android")
    override fun onBackPressed() {
        // Verrouillé : Retour ne dévoile pas l'écran d'en dessous.
        if (Noyau.ouvert && Noyau.verrouEcran) { moveTaskToBack(true); return }
        @Suppress("DEPRECATION") super.onBackPressed()
    }

    /** Déverrouillage de l'écran : le nœud est ouvert, la phrase est seulement vérifiée. */
    private fun reprendre(phrase: String) {
        if (phrase.isEmpty()) { montrer("Saisissez votre phrase secrète."); return }
        message.visibility = TextView.GONE
        attente.visibility = LinearLayout.VISIBLE
        Noyau.async("verifier_phrase", phrase) { r ->
            attente.visibility = LinearLayout.GONE
            if (!r.ok()) { montrer(r.erreur()); return@async }
            Noyau.verrouEcran = false
            if (intent.getBooleanExtra("reprise", false)) finish() else entrer()
        }
    }

    private fun estVersionEssai() = (applicationInfo.flags and ApplicationInfo.FLAG_DEBUGGABLE) != 0

    private fun construire() {
        racine = colonne(16, 24)
        racine.setBackgroundColor(couleur(R.color.panneau))

        val entete = colonne(4).apply { gravity = Gravity.CENTER_HORIZONTAL }
        entete.addView(ImageView(this).apply { setImageResource(R.mipmap.ic_launcher) },
            LinearLayout.LayoutParams(dp(84), dp(84)))
        entete.addView(texte("NKUL", 30f, R.color.petrole, gras = true).apply { gravity = Gravity.CENTER })
        entete.addView(sousTitre("Messagerie pair-à-pair, chiffrée de bout en bout.\nAucun serveur, aucun numéro de téléphone.")
            .apply { gravity = Gravity.CENTER })
        racine.ajouter(entete)

        NkulAppli.incident(this)?.let { rapport ->
            racine.ajouter(encadre(
                texte("NKUL a été fermé anormalement la dernière fois", 14.5f, R.color.attente, gras = true),
                texte(rapport.take(1500), 12f, mono = true).apply { setTextIsSelectable(true) },
                bouton("Copier le rapport complet", principal = false) {
                    bulle("Préparation du rapport…")
                    Noyau.fond {
                        val complet = rapport + "\n\n" + DiagnosticActivity.rapport(this)
                        Noyau.ecran {
                            getSystemService(ClipboardManager::class.java)
                                ?.setPrimaryClip(ClipData.newPlainText("Rapport NKUL", complet))
                            bulle("Rapport complet copié : collez-le dans votre message.")
                        }
                    }
                }
            ))
        }

        message = texte("", 14f, R.color.danger)
        message.visibility = TextView.GONE

        if (existe) construireDeverrouillage() else construireCreation()

        racine.ajouter(message)
        attente = ligne(12).apply {
            gravity = Gravity.CENTER
            addView(ProgressBar(this@MainActivity))
            addView(sousTitre("Ouverture du nœud… La phrase secrète est vérifiée, cela peut prendre quelques secondes."),
                LinearLayout.LayoutParams(0, WRAP, 1f))
            visibility = LinearLayout.GONE
        }
        racine.ajouter(attente)
        racine.ajouter(bouton("Diagnostic", principal = false) {
            startActivity(Intent(this, DiagnosticActivity::class.java))
        })
        racine.ajouter(sousTitre("Auteur : Metsiem Éric Gabriel").apply { gravity = Gravity.CENTER })
        setContentView(defilant(racine))
    }

    private fun construireDeverrouillage() {
        val phrase = champ("Phrase secrète", secret = true)
        phrase.imeOptions = EditorInfo.IME_ACTION_DONE
        val valider = { ouvrir(phrase.text.toString(), "") }
        phrase.setOnEditorActionListener { _, _, _ -> valider(); true }
        val cadre = encadre(
            titre("Déverrouiller"),
            sousTitre("Votre clé est chiffrée sur ce téléphone par votre phrase secrète."),
            phrase,
            bouton("Ouvrir NKUL") { valider() }
        )
        if (Empreinte.active(this)) cadre.ajouter(bouton("Utiliser l'empreinte", principal = false) { parEmpreinte() })
        racine.ajouter(cadre)
    }

    private fun construireCreation() {
        val nom = champ("Votre nom, tel que vos correspondants le verront")
        val phrase = champ("Phrase secrète (au moins 12 caractères)", secret = true)
        val confirmation = champ("La même phrase, une seconde fois", secret = true)
        racine.ajouter(encadre(
            titre("Créer votre identité"),
            sousTitre("Une paire de clés est créée sur ce téléphone. Votre identifiant en découle : " +
                "personne ne vous l'attribue, personne ne peut vous le retirer."),
            nom, phrase, confirmation,
            sousTitre("La phrase secrète chiffre votre clé. Elle n'est envoyée nulle part : " +
                "si vous la perdez, personne ne pourra la retrouver. Choisissez quelques mots que vous seul connaissez."),
            bouton("Créer mon identité") {
                val p = phrase.text.toString()
                when {
                    nom.text.isBlank() -> montrer("Indiquez un nom.")
                    p.length < 12 -> montrer("La phrase secrète doit compter au moins 12 caractères.")
                    p != confirmation.text.toString() -> montrer("Les deux phrases ne sont pas identiques.")
                    else -> ouvrir(p, nom.text.toString().trim())
                }
            }
        ))
        racine.ajouter(encadre(
            titre("Vous avez déjà NKUL ?"),
            sousTitre("Retrouvez votre identité, vos correspondants et vos messages depuis une sauvegarde " +
                "(.nkulsave), faite sur un téléphone ou sur un PC."),
            bouton("Restaurer une sauvegarde", principal = false) {
                startActivityForResult(Intent(Intent.ACTION_OPEN_DOCUMENT).addCategory(Intent.CATEGORY_OPENABLE)
                    .setType("*/*"), CHOIX_SAUVEGARDE)
            }
        ))
    }

    @Deprecated("API de l'Activity du cadre Android")
    override fun onActivityResult(requestCode: Int, resultCode: Int, data: Intent?) {
        super.onActivityResult(requestCode, resultCode, data)
        val uri = data?.data
        if (requestCode != CHOIX_SAUVEGARDE || resultCode != RESULT_OK || uri == null) return
        Noyau.fond {
            val f = copierDansCache(uri, "restauration")
            Noyau.ecran {
                if (f == null) { montrer("Fichier illisible."); return@ecran }
                demanderTexte("Phrase de la sauvegarde", "Phrase de la sauvegarde") { phrase ->
                    attente.visibility = LinearLayout.VISIBLE
                    Noyau.async("restaurer_initial", Noyau.dossier, f.absolutePath, phrase) { r ->
                        f.delete()
                        attente.visibility = LinearLayout.GONE
                        if (!r.ok()) { montrer(r.erreur()); return@async }
                        existe = true
                        construire()
                        montrer(tr("Sauvegarde restaurée. Saisissez la phrase secrète de NKUL telle qu'elle était sur l'appareil sauvegardé."))
                        message.setTextColor(couleur(R.color.verifie))
                    }
                }
            }
        }
    }

    private fun montrer(t: String) {
        message.text = t
        message.visibility = TextView.VISIBLE
    }

    private fun parEmpreinte() {
        Empreinte.deverrouiller(this) { phrase, raison ->
            when {
                phrase != null -> ouvrir(phrase, "", parEmpreinte = true)
                raison != null -> montrer(raison)
            }
        }
    }

    private fun ouvrir(phrase: String, nom: String, parEmpreinte: Boolean = false) {
        if (Noyau.ouvert && Noyau.verrouEcran) { reprendre(phrase); return }
        if (phrase.isEmpty()) { montrer("Saisissez votre phrase secrète."); return }
        message.visibility = TextView.GONE
        attente.visibility = LinearLayout.VISIBLE
        Noyau.async("ouvrir", Noyau.dossier, phrase, nom, 8468) { r ->
            attente.visibility = LinearLayout.GONE
            if (r.ok()) {
                Noyau.noterOuvert(true)
                NkulService.demarrer(this)
                if (!parEmpreinte) proposerEmpreinte(phrase) else entrer()
            } else montrer(r.erreur())
        }
    }

    /** Une fois, après une ouverture par la phrase : proposer l'empreinte. */
    private fun proposerEmpreinte(phrase: String) {
        if (Empreinte.active(this) || Empreinte.refusee(this) || !Empreinte.disponible(this)) { entrer(); return }
        AlertDialog.Builder(this)
            .setTitle(tr("Déverrouiller par empreinte ?"))
            .setMessage(tr("Votre phrase secrète sera gardée chiffrée par le coffre matériel du téléphone, " +
                "et ne s'ouvrira qu'avec votre empreinte. Vous pourrez désactiver cela dans les Réglages."))
            .setPositiveButton(tr("Activer")) { _, _ ->
                Empreinte.activer(this, phrase) { ok, raison ->
                    bulle(if (ok) "Empreinte activée." else raison ?: "Empreinte non activée.")
                    entrer()
                }
            }
            .setNegativeButton(tr("Non merci")) { _, _ -> Empreinte.noterRefus(this); entrer() }
            .setOnCancelListener { entrer() }
            .show()
    }

    private fun entrer() {
        val i = Intent(this, DiscussionsActivity::class.java).addFlags(Intent.FLAG_ACTIVITY_CLEAR_TOP)
        startActivity(i)
        intent.getStringExtra("peer_id")?.let {
            startActivity(Intent(this, ConversationActivity::class.java).putExtra("peer_id", it))
        }
        if (Noyau.partageEnAttente != null) startActivity(Intent(this, PartageActivity::class.java).putExtra("reprise", true))
        finish()
    }

    /** Version d'essai : l'émulateur de GitHub lance l'épreuve automatique du noyau. */
    private fun lancerEpreuve() {
        val sortie = texte("Épreuve automatique du noyau NKUL…\n", 13f, mono = true)
        setContentView(defilant(colonne(marge = 16).ajouter(sortie)))
        // Une seule épreuve par processus : l'écran recréé (rotation sur
        // l'émulateur) en lançait une seconde, en parallèle, sur le même nœud
        // Alpha — d'où des mots de vérification « différents » (essai du 20/12).
        if (epreuveLancee) return
        epreuveLancee = true
        Noyau.fond {
            val dossier = File(cacheDir, "autotest").absolutePath
            val r = try {
                Python.getInstance().getModule("nkul_android.autotest").callAttr("lancer", dossier, 18950).toString()
            } catch (e: Throwable) {
                println("AUTOTEST exception = ${e.message}")
                println("AUTOTEST fin = terminé")
                "Erreur : ${e.message}"
            }
            Noyau.ecran { sortie.append(r) }
        }
    }

    companion object {
        const val CHOIX_SAUVEGARDE = 31
        @Volatile private var epreuveLancee = false
    }
}
