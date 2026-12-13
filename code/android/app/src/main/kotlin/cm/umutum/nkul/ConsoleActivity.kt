// NKUL pour Android — © Metsiem Éric Gabriel
package cm.umutum.nkul

import android.view.inputmethod.EditorInfo
import android.widget.EditText
import android.widget.ScrollView
import android.widget.TextView

/**
 * La console de NKUL : les mêmes commandes que sur PC (/help pour la liste).
 * Utile pour tout ce que l'écran ne propose pas encore.
 */
class ConsoleActivity : EcranNkul() {
    private lateinit var journal: TextView
    private lateinit var defile: ScrollView
    private lateinit var saisie: EditText
    private val historique = mutableListOf<String>()

    override fun construire() {
        title = "Console"
        val racine = colonne()
        racine.setBackgroundColor(couleur(R.color.panneau))
        journal = texte("NKUL — console. Tapez /help pour la liste des commandes.\n", 13f, mono = true).apply {
            setPadding(dp(12), dp(10), dp(12), dp(10))
            setTextIsSelectable(true)
        }
        defile = defilant(journal)
        racine.ajouter(defile, MATCH, 0, 1f)
        saisie = champ("/commande", mono = true).apply {
            imeOptions = EditorInfo.IME_ACTION_SEND
            setSingleLine(true)
            setOnEditorActionListener { _, _, _ -> executer(); true }
        }
        val barre = ligne(8).apply { setPadding(dp(8), dp(6), dp(8), dp(8)); setBackgroundColor(couleur(R.color.surface)) }
        barre.ajouter(saisie, 0, WRAP, 1f).ajouter(boutonIcone(R.drawable.ic_executer, "Exécuter") { executer() }, dp(46), dp(46))
        racine.ajouter(barre)
        setContentView(racine)
    }

    private fun executer() {
        var l = saisie.text.toString().trim()
        if (l.isEmpty()) return
        if (!l.startsWith("/")) l = "/$l"
        saisie.setText("")
        historique.add(l)
        journal.append("\nnkul> $l\n")
        Noyau.async("commande", l) { r ->
            journal.append((if (r.ok()) r.optString("sortie") else "✗ " + r.erreur()) + "\n")
            defile.post { defile.fullScroll(ScrollView.FOCUS_DOWN) }
        }
    }
}
