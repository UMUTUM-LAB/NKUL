// NKUL pour Android — © Metsiem Éric Gabriel
package cm.umutum.nkul

import android.app.AlertDialog
import android.content.Intent
import android.net.Uri
import android.os.PowerManager
import android.provider.Settings
import android.widget.LinearLayout

/**
 * Réglages : votre nom, l'adresse cachée par relais, la liste blanche, le
 * verrouillage, et l'arrêt du nœud. Tout passe par les commandes de la console,
 * exactement comme sur PC — la configuration reste la même des deux côtés.
 */
class ReglagesActivity : EcranNkul() {
    private lateinit var racine: LinearLayout
    private lateinit var etatRelais: android.widget.TextView
    private lateinit var etatListe: android.widget.TextView

    override fun construire() {
        title = "Réglages"
        racine = colonne(14, 16)

        val nom = champ("Votre nom")
        Noyau.async("moi") { r -> if (r.ok()) nom.setText(r.optString("nom")) }
        racine.ajouter(encadre(
            titre("Votre nom"),
            sousTitre("C'est celui de votre carte. Vos correspondants peuvent vous renommer chez eux."),
            nom,
            bouton("Enregistrer", principal = false) {
                Noyau.async("renommer_moi", nom.text.toString()) { r -> bulle(if (r.ok()) "Nom enregistré." else r.erreur()) }
            }
        ))

        etatRelais = sousTitre("…")
        val serveur = champ("id@hôte:port du relais", mono = true)
        racine.ajouter(encadre(
            titre("Adresse cachée (relais)"),
            sousTitre("Par un relais, votre adresse IP n'est plus donnée à vos correspondants. " +
                "Le relais ne lit rien : les messages restent chiffrés de bout en bout."),
            etatRelais,
            ligne(8).ajouter(bouton("Activer", principal = false) { console("/relais oui") }, 0, WRAP, 1f)
                .ajouter(bouton("Désactiver", principal = false) { console("/relais non") }, 0, WRAP, 1f),
            serveur,
            bouton("Ajouter ce relais", principal = false) {
                val s = serveur.text.toString().trim()
                if (s.isNotEmpty()) console("/relais serveur $s")
            }
        ))

        etatListe = sousTitre("…")
        racine.ajouter(encadre(
            titre("Qui peut vous écrire"),
            sousTitre("La liste blanche écarte, avant toute lecture, les messages des inconnus."),
            etatListe,
            bouton("Choisir…", principal = false) { choisirListe() }
        ))

        racine.ajouter(encadre(
            titre("Écran éteint"),
            sousTitre("NKUL n'a pas de serveur pour réveiller votre téléphone : il reste à l'écoute lui-même. " +
                "Si Android l'endort pour économiser la batterie, les messages n'arrivent qu'à la réouverture."),
            bouton("Ne pas restreindre la batterie de NKUL", principal = false) { batterie() }
        ))

        racine.ajouter(encadre(
            titre("Sécurité"),
            boutonEmpreinte(),
            bouton("Verrouiller maintenant", principal = false) {
                Noyau.async("verrouiller") { r -> bulle(if (r.ok()) "Clé verrouillée en mémoire." else r.erreur()) }
            },
            bouton("Arrêter NKUL", danger = true) {
                confirmer("Arrêter NKUL ?", "Le nœud s'arrête : plus aucun message ne sera reçu jusqu'à la réouverture.", "Arrêter") {
                    Noyau.async("fermer") {
                        Noyau.noterOuvert(false)
                        NkulService.arreter(this)
                        finishAffinity()
                    }
                }
            }
        ))

        val version = runCatching { packageManager.getPackageInfo(packageName, 0).versionName }.getOrNull() ?: ""
        racine.ajouter(sousTitre("NKUL $version pour Android — même noyau, même protocole que sous Windows et Linux.\n" +
            "Auteur : Metsiem Éric Gabriel"))
        setContentView(defilant(racine))
    }

    override fun rafraichir() {
        Noyau.async("commande", "/relais etat") { r -> etatRelais.text = if (r.ok()) r.optString("sortie") else r.erreur() }
        Noyau.async("reglage", "securite.liste_blanche") { r ->
            etatListe.text = when (r.optString("valeur")) {
                "contacts" -> "Actuellement : vos correspondants seulement."
                "approuves" -> "Actuellement : vos correspondants vérifiés seulement."
                else -> "Actuellement : tout le monde (désactivée)."
            }
        }
    }

    private fun console(ligne: String) {
        Noyau.async("commande", ligne) { r ->
            bulle(if (r.ok()) r.optString("sortie").ifBlank { "Fait." }.take(300) else r.erreur())
            rafraichir()
        }
    }

    private fun boutonEmpreinte(): android.view.View {
        if (!Empreinte.disponible(this) && !Empreinte.active(this))
            return sousTitre("Empreinte : aucune empreinte enregistrée sur ce téléphone (ou Android antérieur à 10).")
        val actif = Empreinte.active(this)
        return bouton(if (actif) "Désactiver le déverrouillage par empreinte" else "Activer le déverrouillage par empreinte",
            principal = false) {
            if (actif) {
                Empreinte.desactiver(this)
                bulle("Empreinte désactivée : la phrase secrète sera demandée.")
                recreate()
            } else {
                demanderTexte("Activer l'empreinte", "Votre phrase secrète") { phrase ->
                    Noyau.async("verifier_phrase", phrase) { r ->
                        if (!r.ok()) { bulle(r.erreur()); return@async }
                        Empreinte.activer(this, phrase) { ok, raison ->
                            bulle(if (ok) "Empreinte activée." else raison ?: "Empreinte non activée.")
                            recreate()
                        }
                    }
                }
            }
        }
    }

    private fun choisirListe() {
        val valeurs = arrayOf("off", "contacts", "approuves")
        val libelles = arrayOf("Tout le monde", "Mes correspondants", "Mes correspondants vérifiés")
        AlertDialog.Builder(this).setTitle("Qui peut vous écrire ?").setItems(libelles) { _, n ->
            console("/listeblanche ${valeurs[n]}")
        }.show()
    }

    private fun batterie() {
        val pm = getSystemService(PowerManager::class.java)
        if (pm.isIgnoringBatteryOptimizations(packageName)) { bulle("Déjà fait : NKUL n'est pas restreint."); return }
        runCatching {
            startActivity(Intent(Settings.ACTION_REQUEST_IGNORE_BATTERY_OPTIMIZATIONS, Uri.parse("package:$packageName")))
        }.onFailure { startActivity(Intent(Settings.ACTION_IGNORE_BATTERY_OPTIMIZATION_SETTINGS)) }
    }
}
