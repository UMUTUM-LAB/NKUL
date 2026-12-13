// NKUL pour Android — © Metsiem Éric Gabriel
package cm.umutum.nkul

import android.app.Activity
import android.app.AlertDialog
import android.content.Context
import android.content.Intent
import android.graphics.Typeface
import android.graphics.drawable.GradientDrawable
import android.os.Bundle
import android.text.InputType
import android.util.TypedValue
import android.view.Gravity
import android.view.View
import android.view.ViewGroup
import android.widget.Button
import android.widget.EditText
import android.widget.LinearLayout
import android.widget.ScrollView
import android.widget.TextView
import android.widget.Toast
import org.json.JSONObject
import java.text.SimpleDateFormat
import java.util.Date
import java.util.Locale

/*
 * L'interface est construite en code, sans fichiers de mise en page : une
 * poignée d'aides suffit, et l'application reste légère. Les couleurs viennent
 * des ressources, qui suivent le mode clair ou sombre du téléphone.
 */

fun Context.dp(v: Int): Int = (v * resources.displayMetrics.density + 0.5f).toInt()
fun Context.couleur(id: Int): Int = getColor(id)

const val MATCH = ViewGroup.LayoutParams.MATCH_PARENT
const val WRAP = ViewGroup.LayoutParams.WRAP_CONTENT

fun Context.colonne(espacement: Int = 0, marge: Int = 0): LinearLayout = LinearLayout(this).apply {
    orientation = LinearLayout.VERTICAL
    if (marge > 0) setPadding(dp(marge), dp(marge), dp(marge), dp(marge))
    if (espacement > 0) {
        showDividers = LinearLayout.SHOW_DIVIDER_MIDDLE
        dividerDrawable = GradientDrawable().apply { setSize(1, dp(espacement)); setColor(0) }
    }
}

fun Context.ligne(espacement: Int = 0): LinearLayout = LinearLayout(this).apply {
    orientation = LinearLayout.HORIZONTAL
    gravity = Gravity.CENTER_VERTICAL
    if (espacement > 0) {
        showDividers = LinearLayout.SHOW_DIVIDER_MIDDLE
        dividerDrawable = GradientDrawable().apply { setSize(dp(espacement), 1); setColor(0) }
    }
}

fun Context.texte(t: CharSequence, taille: Float = 15f, couleurId: Int = R.color.encre,
                  gras: Boolean = false, mono: Boolean = false): TextView = TextView(this).apply {
    text = t
    setTextSize(TypedValue.COMPLEX_UNIT_SP, taille)
    setTextColor(couleur(couleurId))
    if (gras || mono) typeface = Typeface.create(if (mono) Typeface.MONOSPACE else Typeface.DEFAULT, if (gras) Typeface.BOLD else Typeface.NORMAL)
    setLineSpacing(0f, 1.15f)
}

fun Context.titre(t: CharSequence): TextView = texte(t, 20f, gras = true)
fun Context.sousTitre(t: CharSequence): TextView = texte(t, 13.5f, R.color.ardoise)

fun Context.fond(couleurId: Int, rayon: Int = 12, bordureId: Int? = null): GradientDrawable =
    GradientDrawable().apply {
        setColor(couleur(couleurId))
        cornerRadius = dp(rayon).toFloat()
        if (bordureId != null) setStroke(dp(1), couleur(bordureId))
    }

/** Bouton plein (action principale) ou discret (action secondaire). */
fun Context.bouton(t: String, principal: Boolean = true, danger: Boolean = false, action: () -> Unit): Button =
    Button(this).apply {
        text = t
        isAllCaps = false
        setTextSize(TypedValue.COMPLEX_UNIT_SP, 15f)
        stateListAnimator = null
        minHeight = dp(46)
        setPadding(dp(16), 0, dp(16), 0)
        when {
            danger -> { background = fond(R.color.danger_doux, 10, R.color.danger); setTextColor(couleur(R.color.danger)) }
            principal -> { background = fond(R.color.petrole, 10); setTextColor(couleur(R.color.blanc)) }
            else -> { background = fond(R.color.champ, 10, R.color.ligne); setTextColor(couleur(R.color.accent_texte)) }
        }
        setOnClickListener { action() }
    }

/**
 * Bouton à icône (rond) : l'icône dit l'action, le nom reste pour les lecteurs
 * d'écran et s'affiche à l'appui long.
 */
fun Context.boutonIcone(icone: Int, nom: String, fondId: Int? = R.color.petrole, teinteId: Int = R.color.blanc,
                        taille: Int = 46, action: () -> Unit): android.widget.ImageButton =
    android.widget.ImageButton(this).apply {
        setImageResource(icone)
        imageTintList = android.content.res.ColorStateList.valueOf(couleur(teinteId))
        background = if (fondId != null) fond(fondId, taille / 2) else null
        contentDescription = nom
        if (android.os.Build.VERSION.SDK_INT >= 26) tooltipText = nom
        scaleType = android.widget.ImageView.ScaleType.CENTER
        minimumWidth = dp(taille); minimumHeight = dp(taille)
        setOnClickListener { action() }
    }

fun Context.champ(indice: String, valeur: String = "", secret: Boolean = false,
                  multiligne: Boolean = false, mono: Boolean = false): EditText = EditText(this).apply {
    hint = indice
    setText(valeur)
    setTextColor(couleur(R.color.encre))
    setHintTextColor(couleur(R.color.discret))
    background = fond(R.color.champ, 10, R.color.ligne)
    setPadding(dp(12), dp(10), dp(12), dp(10))
    setTextSize(TypedValue.COMPLEX_UNIT_SP, 15f)
    if (mono) typeface = Typeface.MONOSPACE
    inputType = when {
        secret -> InputType.TYPE_CLASS_TEXT or InputType.TYPE_TEXT_VARIATION_PASSWORD
        multiligne -> InputType.TYPE_CLASS_TEXT or InputType.TYPE_TEXT_FLAG_MULTI_LINE or InputType.TYPE_TEXT_FLAG_NO_SUGGESTIONS
        else -> InputType.TYPE_CLASS_TEXT or InputType.TYPE_TEXT_FLAG_CAP_SENTENCES
    }
    if (multiligne) { minLines = 3; gravity = Gravity.TOP or Gravity.START }
}

/** Carte : un encadré clair qui regroupe une étape ou un réglage. */
fun Context.encadre(vararg vues: View): LinearLayout = colonne(10).apply {
    background = fond(R.color.surface, 14, R.color.ligne)
    setPadding(dp(16), dp(14), dp(16), dp(16))
    vues.forEach { addView(it, LinearLayout.LayoutParams(MATCH, WRAP)) }
}

fun Context.defilant(contenu: View): ScrollView = ScrollView(this).apply {
    isFillViewport = true
    addView(contenu, ViewGroup.LayoutParams(MATCH, WRAP))
}

fun LinearLayout.ajouter(v: View, largeur: Int = MATCH, hauteur: Int = WRAP, poids: Float = 0f): LinearLayout {
    addView(v, LinearLayout.LayoutParams(largeur, hauteur, poids))
    return this
}

fun Context.bulle(message: String) = Toast.makeText(this, message, Toast.LENGTH_LONG).show()

fun Context.confirmer(titre: String, message: String, oui: String = "Confirmer", action: () -> Unit) {
    AlertDialog.Builder(this).setTitle(titre).setMessage(message)
        .setPositiveButton(oui) { _, _ -> action() }
        .setNegativeButton("Annuler", null).show()
}

fun Context.demanderTexte(titre: String, indice: String, valeur: String = "", action: (String) -> Unit) {
    val c = champ(indice, valeur, secret = indice.contains("phrase", ignoreCase = true))
    val cadre = colonne(marge = 20).ajouter(c)
    AlertDialog.Builder(this).setTitle(titre).setView(cadre)
        .setPositiveButton("Valider") { _, _ -> action(c.text.toString()) }
        .setNegativeButton("Annuler", null).show()
}

/** Couleur de confiance d'un correspondant, comme sur PC. */
fun etatCouleur(etat: String): Int = when (etat) {
    "approuvé" -> R.color.verifie
    "authentifié" -> R.color.petrole
    "bloqué" -> R.color.danger
    "hors-ligne" -> R.color.hors_ligne
    else -> R.color.attente
}

fun etatLibelle(c: JSONObject): String = when {
    c.optBoolean("bloque") -> "Bloqué"
    c.optBoolean("approuve") -> if (c.optBoolean("en_ligne")) "Vérifié · en ligne" else "Vérifié · hors ligne"
    c.optBoolean("authentifie") -> if (c.optBoolean("en_ligne")) "En ligne · identité non vérifiée" else "Hors ligne · identité non vérifiée"
    c.optBoolean("en_ligne") -> "Découvert · authentification en cours"
    else -> "Hors ligne"
}

fun heure(t: Double): String {
    if (t <= 0) return ""
    val d = Date((t * 1000).toLong())
    val jour = SimpleDateFormat("yyyyMMdd", Locale.FRANCE)
    val motif = if (jour.format(d) == jour.format(Date())) "HH:mm" else "dd/MM HH:mm"
    return SimpleDateFormat(motif, Locale.FRANCE).format(d)
}

fun dureeLibelle(s: Int): String = when {
    s <= 0 -> "désactivés"
    s < 60 -> "$s s"
    s < 3600 -> "${s / 60} min"
    s < 86400 -> "${s / 3600} h"
    s < 604800 -> "${s / 86400} j"
    else -> "${s / 604800} sem."
}

/**
 * Base des écrans ouverts une fois le nœud démarré : si Android a fermé le
 * processus entre-temps, on repasse par l'accueil (phrase secrète).
 */
abstract class EcranNkul : Activity() {
    private val surEvenement: (JSONObject) -> Unit = { evenement(it) }
    private val minuterie = android.os.Handler(android.os.Looper.getMainLooper())
    private val rafraichissement = Runnable { if (Noyau.ouvert && !isFinishing) rafraichir() }

    /**
     * Les événements arrivent parfois en rafale (accusés, découverte…) :
     * on regroupe, et l'écran n'est redessiné qu'une fois.
     */
    fun bientot() {
        minuterie.removeCallbacks(rafraichissement)
        minuterie.postDelayed(rafraichissement, 350)
    }

    override fun onCreate(etat: Bundle?) {
        super.onCreate(etat)
        android.util.Log.i("NKUL", "${javaClass.simpleName}.onCreate (nœud ${if (Noyau.ouvert) "ouvert" else "FERMÉ"}, " +
            "état restauré : ${etat != null}, pid ${android.os.Process.myPid()})")
        if (!Noyau.ouvert) {
            startActivity(Intent(this, MainActivity::class.java).addFlags(Intent.FLAG_ACTIVITY_CLEAR_TOP))
            finish()
            return
        }
        actionBar?.setDisplayHomeAsUpEnabled(this !is DiscussionsActivity)
        construire()
    }

    abstract fun construire()
    open fun evenement(ev: JSONObject) {}
    open fun rafraichir() {}

    override fun onResume() {
        super.onResume()
        Noyau.ecransVisibles++
        Noyau.abonner(surEvenement)
        if (Noyau.ouvert) rafraichir()
    }

    override fun onPause() {
        Noyau.ecransVisibles--
        Noyau.desabonner(surEvenement)
        minuterie.removeCallbacks(rafraichissement)
        super.onPause()
    }

    override fun onDestroy() {
        android.util.Log.i("NKUL", "${javaClass.simpleName}.onDestroy (fin demandée : $isFinishing)")
        super.onDestroy()
    }

    override fun onNavigateUp(): Boolean { finish(); return true }
}
