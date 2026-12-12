// NKUL pour Android — © Metsiem Éric Gabriel
package cm.umutum.nkul

import android.content.Intent
import android.view.Gravity
import android.widget.LinearLayout
import org.json.JSONArray
import org.json.JSONObject

/**
 * Le code de vérification : six mots, calculés des deux clés. Si vos deux
 * écrans affichent les mêmes, personne ne s'est glissé entre vous. On les
 * compare de vive voix ou en se voyant — jamais par un message NKUL.
 */
class VerificationActivity : EcranNkul() {
    private var pair = ""
    private lateinit var racine: LinearLayout

    override fun construire() {
        pair = intent.getStringExtra("peer_id") ?: ""
        racine = colonne(14, 16)
        setContentView(defilant(racine))
    }

    override fun rafraichir() {
        Noyau.async("code_verification", pair) { r ->
            if (!r.ok()) { bulle(r.erreur()); finish(); return@async }
            afficher(r)
        }
    }

    override fun evenement(ev: JSONObject) {
        if (ev.optString("type") == "peer.authenticated") rafraichir()
    }

    private fun afficher(r: JSONObject) {
        racine.removeAllViews()
        val nom = r.optString("nom")
        title = "Vérifier $nom"

        if (!r.optBoolean("authentifie")) {
            racine.ajouter(encadre(
                texte("En attente de la première poignée de main avec $nom…", 14.5f, R.color.attente),
                sousTitre("Les six mots s'affichent déjà : ils dépendent des clés, pas de la connexion. " +
                    "Vous pouvez les comparer dès maintenant.")
            ))
        }

        val mots = r.optJSONArray("mots") ?: JSONArray()
        val grille = colonne(8)
        for (i in 0 until mots.length() step 2) {
            val l = ligne(8)
            for (j in i until minOf(i + 2, mots.length())) {
                l.ajouter(texte("${j + 1}. ${mots.getString(j)}", 21f, R.color.accent_texte, gras = true).apply {
                    gravity = Gravity.CENTER
                    background = fond(R.color.petrole_doux, 10)
                    setPadding(0, dp(12), 0, dp(12))
                }, 0, WRAP, 1f)
            }
            grille.ajouter(l)
        }
        racine.ajouter(encadre(
            titre("Les six mots"),
            sousTitre("Lisez-les à $nom, de vive voix ou par un appel téléphonique ordinaire. " +
                "Son écran doit afficher exactement les mêmes, dans le même ordre."),
            grille,
            sousTitre("En chiffres : ${chiffres(r.opt("chiffres"))}")
        ))

        racine.ajouter(encadre(
            sousTitre("Votre empreinte"),
            texte(r.optString("mon_empreinte"), 14f, mono = true),
            sousTitre("Empreinte de $nom"),
            texte(r.optString("son_empreinte"), 14f, mono = true)
        ))

        if (r.optBoolean("approuve")) {
            racine.ajouter(encadre(
                texte("✓ Identité vérifiée", 17f, R.color.verifie, gras = true),
                sousTitre("Vous avez comparé les six mots avec $nom. Si ses clés changent un jour, NKUL vous le dira."),
                bouton("Retirer la vérification", principal = false) {
                    Noyau.async("retirer_approbation", pair) { rafraichir() }
                }
            ))
        } else {
            racine.ajouter(bouton("Les mots sont identiques — je fais confiance") {
                Noyau.async("approuver", pair) { res ->
                    if (!res.ok()) { bulle(res.erreur()); return@async }
                    bulle("$nom est vérifié.")
                    suite()
                }
            })
            racine.ajouter(bouton("Les mots diffèrent", danger = true) {
                confirmer("Les mots diffèrent", "Quelqu'un se fait peut-être passer pour $nom. " +
                    "Bloquer ce correspondant ? Vous pourrez le rajouter plus tard en vous voyant.", "Bloquer") {
                    Noyau.async("bloquer", pair, true) { finish() }
                }
            })
            if (intent.getBooleanExtra("apres_ajout", false)) {
                racine.ajouter(bouton("Plus tard", principal = false) { suite() })
            }
        }
    }

    private fun chiffres(v: Any?): String = when (v) {
        is JSONArray -> (0 until v.length()).joinToString(" ") { v.get(it).toString() }
        null -> ""
        else -> v.toString()
    }

    private fun suite() {
        if (intent.getBooleanExtra("apres_ajout", false)) {
            startActivity(Intent(this, ConversationActivity::class.java).putExtra("peer_id", pair))
            finish()
        } else rafraichir()
    }
}
