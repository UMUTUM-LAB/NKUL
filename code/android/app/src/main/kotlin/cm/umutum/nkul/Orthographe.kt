// NKUL pour Android — Auteur : Metsiem Éric Gabriel
package cm.umutum.nkul

import android.content.Context
import android.os.Handler
import android.os.Looper
import android.text.Editable
import android.text.Spanned
import android.text.TextWatcher
import android.text.style.SuggestionSpan
import android.widget.EditText

/**
 * Souligne les fautes dans un champ, avec le correcteur hors ligne de NKUL
 * (le même que sur PC, français et anglais). Toucher un mot souligné propose
 * les corrections. Rien ne quitte le téléphone.
 */
object Orthographe {
    private class Marque(ctx: Context, suggestions: Array<String>) :
        SuggestionSpan(ctx, suggestions, FLAG_MISSPELLED or FLAG_EASY_CORRECT)

    fun surveiller(ctx: Context, champ: EditText) {
        val minuterie = Handler(Looper.getMainLooper())
        var version = 0
        val verifier = Runnable {
            val texte = champ.text.toString()
            val numero = ++version
            if (texte.isBlank()) return@Runnable
            Noyau.async("orthographe", texte) { r ->
                if (numero != version || champ.text.toString() != texte) return@async   // déjà modifié
                val e = champ.text
                e.getSpans(0, e.length, Marque::class.java).forEach { e.removeSpan(it) }
                val fautes = r.optJSONArray("fautes")?.objets() ?: return@async
                for (f in fautes) {
                    val debut = f.optInt("debut")
                    val fin = debut + f.optInt("longueur")
                    if (fin > e.length) continue
                    val sugg = f.optJSONArray("suggestions")?.let { a -> Array(a.length()) { a.getString(it) } } ?: emptyArray()
                    e.setSpan(Marque(ctx, sugg), debut, fin, Spanned.SPAN_EXCLUSIVE_EXCLUSIVE)
                }
            }
        }
        champ.addTextChangedListener(object : TextWatcher {
            override fun beforeTextChanged(s: CharSequence?, a: Int, b: Int, c: Int) {}
            override fun onTextChanged(s: CharSequence?, a: Int, b: Int, c: Int) {}
            override fun afterTextChanged(s: Editable?) {
                minuterie.removeCallbacks(verifier)
                minuterie.postDelayed(verifier, 700)
            }
        })
    }
}
