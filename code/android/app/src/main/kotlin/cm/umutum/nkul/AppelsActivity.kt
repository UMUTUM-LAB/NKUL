// NKUL pour Android — Auteur : Metsiem Éric Gabriel
package cm.umutum.nkul

import android.view.Gravity
import android.view.View
import android.view.ViewGroup
import android.widget.BaseAdapter
import android.widget.LinearLayout
import android.widget.ListView
import org.json.JSONArray
import org.json.JSONObject

/**
 * Historique des appels : entrants, sortants, manqués, avec leur durée.
 * Toucher une ligne rappelle le correspondant.
 */
class AppelsActivity : EcranNkul() {
    private var appels: List<JSONObject> = emptyList()
    private lateinit var liste: ListView
    private lateinit var vide: View
    private val adaptateur = Adaptateur()

    override fun construire() {
        title = "Appels"
        val racine = colonne()
        racine.setBackgroundColor(couleur(R.color.panneau))
        liste = ListView(this).apply {
            adapter = adaptateur
            divider = null
            setPadding(dp(8), dp(8), dp(8), dp(8))
            clipToPadding = false
            setOnItemClickListener { _, _, pos, _ ->
                val a = appels[pos]
                AppelActivity.appeler(this@AppelsActivity, a.optString("peer_id"), a.optString("nom"), a.optBoolean("video"))
            }
        }
        vide = colonne(10, 24).apply {
            gravity = Gravity.CENTER
            ajouter(titre("Aucun appel").apply { gravity = Gravity.CENTER })
            ajouter(sousTitre("Appelez un correspondant authentifié depuis sa conversation (icône du combiné).")
                .apply { gravity = Gravity.CENTER })
            visibility = View.GONE
        }
        racine.ajouter(liste, MATCH, 0, 1f).ajouter(vide, MATCH, 0, 1f)
        setContentView(racine)
    }

    override fun rafraichir() {
        Noyau.async("historique_appels", "", 100) { r ->
            appels = (r.optJSONArray("appels") ?: JSONArray()).objets()
            adaptateur.notifyDataSetChanged()
            liste.visibility = if (appels.isEmpty()) View.GONE else View.VISIBLE
            vide.visibility = if (appels.isEmpty()) View.VISIBLE else View.GONE
        }
    }

    override fun evenement(ev: JSONObject) {
        if (ev.optString("type") == "call.historique") bientot()
    }

    private inner class Adaptateur : BaseAdapter() {
        override fun getCount() = appels.size
        override fun getItem(p: Int) = appels[p]
        override fun getItemId(p: Int) = p.toLong()

        override fun getView(p: Int, recyclee: View?, parent: ViewGroup?): View {
            val a = appels[p]
            val ctx = this@AppelsActivity
            val issue = a.optString("issue")
            val manque = issue == "manqué"
            val l = ctx.ligne(12).apply {
                setPadding(dp(14), dp(12), dp(14), dp(12))
                background = fond(R.color.surface, 12)
            }
            l.addView(android.widget.ImageView(ctx).apply {
                setImageResource(if (issue == "terminé") R.drawable.ic_appeler else R.drawable.ic_raccrocher)
                imageTintList = android.content.res.ColorStateList.valueOf(couleur(when {
                    manque -> R.color.danger
                    issue == "terminé" -> R.color.verifie
                    else -> R.color.discret
                }))
            }, LinearLayout.LayoutParams(dp(24), dp(24)))
            val milieu = ctx.colonne(2)
            milieu.ajouter(ctx.texte(a.optString("nom"), 16f, if (manque) R.color.danger else R.color.encre, gras = true))
            val sens = if (a.optBoolean("sortant")) "Sortant" else "Entrant"
            val d = a.optInt("duree_s")
            val detail = when (issue) {
                "terminé" -> "$sens · " + (if (d >= 60) "${d / 60} min ${d % 60} s" else "$d s")
                "manqué" -> "Appel manqué"
                else -> "$sens · $issue"
            }
            milieu.ajouter(ctx.sousTitre(detail))
            l.ajouter(milieu, 0, WRAP, 1f)
            l.ajouter(ctx.texte(heure(a.optDouble("debut")), 12f, R.color.discret), WRAP)
            return LinearLayout(ctx).apply {
                setPadding(0, dp(3), 0, dp(3))
                addView(l, LinearLayout.LayoutParams(MATCH, WRAP))
            }
        }
    }
}
