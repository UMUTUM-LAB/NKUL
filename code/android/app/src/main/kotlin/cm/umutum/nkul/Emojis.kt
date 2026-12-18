// NKUL pour Android — Auteur : Metsiem Éric Gabriel
package cm.umutum.nkul

import android.app.Activity
import android.app.AlertDialog
import android.content.Context
import android.text.Editable
import android.text.TextWatcher
import android.util.TypedValue
import android.view.Gravity
import android.view.View
import android.view.ViewGroup
import android.widget.BaseAdapter
import android.widget.EditText
import android.widget.GridView
import android.widget.HorizontalScrollView
import android.widget.LinearLayout
import android.widget.TextView
import org.json.JSONObject
import java.text.Normalizer

/**
 * Sélecteur d'emojis : la même liste que sur PC (catégories, mots-clés en
 * français et en anglais), et les « Récents » en tête. Un emoji est un
 * caractère comme un autre : il voyage dans le texte chiffré, sans image ni
 * service extérieur.
 */
object Emojis {
    private data class Categorie(val id: String, val icone: String, val nom: String, val emojis: List<Pair<String, String>>)

    private var categories: List<Categorie>? = null

    private fun charger(ctx: Context): List<Categorie> {
        categories?.let { return it }
        val json = JSONObject(ctx.assets.open("emojis.json").bufferedReader(Charsets.UTF_8).readText())
        val liste = json.getJSONArray("categories").objets().map { c ->
            val e = c.getJSONArray("emojis")
            Categorie(c.getString("id"), c.getString("icone"), c.getString("nom"),
                (0 until e.length()).map { e.getJSONArray(it).let { p -> p.getString(0) to p.getString(1) } })
        }
        categories = liste
        return liste
    }

    private fun recents(ctx: Context): MutableList<String> =
        (ctx.getSharedPreferences("nkul-emojis", Context.MODE_PRIVATE).getString("recents", "") ?: "")
            .split("\u0001").filter { it.isNotEmpty() }.toMutableList()

    private fun noterRecent(ctx: Context, e: String) {
        val r = recents(ctx)
        r.remove(e); r.add(0, e)
        ctx.getSharedPreferences("nkul-emojis", Context.MODE_PRIVATE).edit()
            .putString("recents", r.take(32).joinToString("\u0001")).apply()
    }

    private fun sansAccents(t: String) =
        Normalizer.normalize(t.lowercase(), Normalizer.Form.NFD).replace(Regex("\\p{Mn}+"), "")

    /** Ouvre le sélecteur ; l'emoji choisi est inséré à la place du curseur. */
    fun ouvrir(act: Activity, champ: EditText) {
        val cats = runCatching { charger(act) }.getOrElse { act.bulle("Liste d'emojis indisponible."); return }
        val racine = act.colonne(8).apply { setPadding(act.dp(12), act.dp(10), act.dp(12), 0) }
        val recherche = act.champ("Chercher : rire, cœur, cameroun…")
        racine.ajouter(recherche)

        var affiches: List<String> = recents(act).ifEmpty { cats.first().emojis.map { it.first } }
        val grille = GridView(act).apply {
            numColumns = GridView.AUTO_FIT
            columnWidth = act.dp(46)
            stretchMode = GridView.STRETCH_COLUMN_WIDTH
            verticalSpacing = act.dp(2)
        }
        val adaptateur = object : BaseAdapter() {
            override fun getCount() = affiches.size
            override fun getItem(p: Int) = affiches[p]
            override fun getItemId(p: Int) = p.toLong()
            override fun getView(p: Int, v: View?, parent: ViewGroup?): View =
                ((v as? TextView) ?: TextView(act).apply {
                    setTextSize(TypedValue.COMPLEX_UNIT_SP, 27f)
                    gravity = Gravity.CENTER
                    setPadding(0, act.dp(6), 0, act.dp(6))
                }).apply { text = affiches[p] }
        }
        grille.adapter = adaptateur

        val onglets = act.ligne(4)
        fun montrer(liste: List<String>) { affiches = liste; adaptateur.notifyDataSetChanged() }
        fun onglet(icone: String, nom: String, liste: () -> List<String>) {
            onglets.addView(TextView(act).apply {
                text = icone
                contentDescription = nom
                if (android.os.Build.VERSION.SDK_INT >= 26) tooltipText = nom
                setTextSize(TypedValue.COMPLEX_UNIT_SP, 22f)
                setPadding(act.dp(10), act.dp(4), act.dp(10), act.dp(4))
                setOnClickListener { recherche.setText(""); montrer(liste()) }
            })
        }
        onglet("🕓", "Récents") { recents(act) }
        cats.forEach { c -> onglet(c.icone, c.nom) { c.emojis.map { it.first } } }
        racine.ajouter(HorizontalScrollView(act).apply { addView(onglets); isHorizontalScrollBarEnabled = false })
        racine.ajouter(grille, MATCH, act.dp(300))

        recherche.addTextChangedListener(object : TextWatcher {
            override fun beforeTextChanged(s: CharSequence?, a: Int, b: Int, c: Int) {}
            override fun onTextChanged(s: CharSequence?, a: Int, b: Int, c: Int) {}
            override fun afterTextChanged(s: Editable?) {
                val q = sansAccents(s?.toString()?.trim() ?: "")
                if (q.isEmpty()) return
                montrer(cats.flatMap { it.emojis }.filter { sansAccents(it.second).contains(q) }.map { it.first }.distinct())
            }
        })

        val dialogue = AlertDialog.Builder(act).setView(racine).setNegativeButton(tr("Fermer"), null).create()
        grille.setOnItemClickListener { _, _, p, _ ->
            val e = affiches[p]
            val debut = maxOf(champ.selectionStart, 0)
            val fin = maxOf(champ.selectionEnd, 0)
            champ.text.replace(minOf(debut, fin), maxOf(debut, fin), e)
            noterRecent(act, e)
        }
        dialogue.show()
    }
}
