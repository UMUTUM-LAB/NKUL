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
    private lateinit var etatBt: android.widget.TextView
    private lateinit var etatLora: android.widget.TextView
    private lateinit var accuses: android.widget.Switch
    private lateinit var correcteur: android.widget.Switch
    private lateinit var boutonBt: android.widget.Button
    private lateinit var silence: android.widget.Switch
    private lateinit var etatAnonymat: android.widget.TextView
    private lateinit var majAuto: android.widget.Switch
    private var btSouhaite = false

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

        accuses = interrupteur("Envoyer les confirmations de lecture",
            "Vos correspondants voient ✓✓ lu quand vous avez lu leurs messages. Désactivé, ils ne voient " +
                "que la remise (✓) — et vous ne voyez plus non plus quand ils vous lisent.") { oui ->
            Noyau.async("regler", "messages.accuses_lecture", oui)
        }
        correcteur = interrupteur("Correcteur d'orthographe de NKUL",
            "Souligne les fautes (français et anglais) sans rien envoyer à personne — pas même au " +
                "correcteur du clavier. Prend effet à la prochaine ouverture de NKUL.") { oui ->
            Noyau.async("regler", "ui.orthographe", oui)
        }
        racine.ajouter(encadre(titre("Messages"), accuses, sousTitre(accuses.tag as String),
            correcteur, sousTitre(correcteur.tag as String)))

        racine.ajouter(encadre(
            titre("Sauvegarde"),
            sousTitre("Votre identité, vos correspondants et vos messages, chiffrés dans un fichier à garder hors du " +
                "téléphone. Indispensable : sans elle, un téléphone perdu emporte votre identité NKUL."),
            bouton("Sauvegarder ou restaurer…") { startActivity(Intent(this, SauvegardeActivity::class.java)) }
        ))

        silence = interrupteur("Ne pas déranger",
            "Aucun son ni vibration pour les messages ; les appels s'affichent sans sonner. Les alertes de " +
                "sécurité passent toujours.") { oui ->
            Noyau.async("silence", oui) { r -> Noyau.silence = r.optBoolean("actif") }
        }
        racine.ajouter(encadre(titre("Notifications"), silence, sousTitre(silence.tag as String),
            bouton("Son des messages…", principal = false) { reglerCanal(NkulService.CANAL_MESSAGES) },
            bouton("Notifications des appels…", principal = false) { reglerCanal(NkulService.CANAL_APPELS) }))

        val taille = Affichage.TAILLES.indexOfFirst { Math.abs(it - Affichage.echelle) < 0.01f }.coerceAtLeast(0)
        racine.ajouter(encadre(
            titre("Affichage"),
            bouton("Taille du texte : " + tr(Affichage.NOMS_TAILLES[taille]), principal = false) {
                choisir("Taille du texte", Affichage.NOMS_TAILLES.toList()) { n ->
                    Affichage.regler(this, nouvelleEchelle = Affichage.TAILLES[n])
                    bulle("Appliqué aux écrans que vous ouvrez désormais.")
                    recreate()
                }
            },
            bouton(if (Affichage.langue == "en") "Language: English" else "Langue : français", principal = false) {
                choisir("Langue / Language", listOf("Français", "English")) { n ->
                    Affichage.regler(this, nouvelleLangue = if (n == 1) "en" else "fr")
                    recreate()
                }
            },
            sousTitre("Les messages, les noms et les réponses de la console ne sont jamais traduits.")
        ))

        etatBt = sousTitre("…")
        boutonBt = bouton("Activer le Bluetooth", principal = false) { basculerBluetooth() }
        racine.ajouter(encadre(
            titre("Bluetooth (sans Internet)"),
            sousTitre("Échanger avec les appareils NKUL à portée (une dizaine de mètres), sans Wi-Fi ni " +
                "réseau mobile. Les messages restent chiffrés de bout en bout, et le maillage les fait " +
                "passer de proche en proche. NKUL essaie les appareils appairés au téléphone : appairez " +
                "d'abord vos correspondants dans les réglages Bluetooth d'Android."),
            etatBt,
            boutonBt,
            bouton("Chercher les voisins NKUL", principal = false) { chercherBluetooth() }
        ))

        etatLora = sousTitre("…")
        racine.ajouter(encadre(
            titre("Radio LoRa (Meshtastic)"),
            sousTitre("Une radio Meshtastic (T-Beam, Heltec, RAK…) reliée au téléphone en Bluetooth porte " +
                "les textes courts à plusieurs kilomètres, sans Internet ni réseau mobile. Les appels, les " +
                "fichiers et les images restent au Wi-Fi, au Bluetooth ou à Internet. Au premier contact, " +
                "Android demande le code d'appairage de la radio (123456 par défaut)."),
            etatLora,
            bouton("Choisir la radio", principal = false) { choisirRadio() },
            bouton("Arrêter la radio", principal = false) {
                Noyau.async("lora_activer", "") { majLora() }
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
            titre("Wi-Fi sans routeur"),
            sousTitre("Se retrouver entre téléphones et PC NKUL sans box ni Internet : un appareil ouvre un réseau " +
                "Wi-Fi, les autres le rejoignent."),
            bouton("Ouvrir ou rejoindre un réseau…", principal = false) { startActivity(Intent(this, WifiLocalActivity::class.java)) }
        ))

        racine.ajouter(encadre(
            titre("Écran éteint"),
            sousTitre("NKUL n'a pas de serveur pour réveiller votre téléphone : il reste à l'écoute lui-même. " +
                "Si Android l'endort pour économiser la batterie, les messages n'arrivent qu'à la réouverture."),
            bouton("Ne pas restreindre la batterie de NKUL", principal = false) { batterie() }
        ))

        etatAnonymat = sousTitre("…")
        racine.ajouter(encadre(
            titre("Anonymat"),
            sousTitre("Le routage en oignon fait passer vos messages par plusieurs relais : aucun ne sait à la fois " +
                "qui écrit et à qui."),
            etatAnonymat,
            ligne(8).ajouter(bouton("Activer", principal = false) { Noyau.async("anonymat_regler", true) { majAnonymat() } }, 0, WRAP, 1f)
                .ajouter(bouton("Désactiver", principal = false) { Noyau.async("anonymat_regler", false) { majAnonymat() } }, 0, WRAP, 1f)
        ))

        racine.ajouter(encadre(
            titre("Sécurité"),
            boutonEmpreinte(),
            bouton(libelleVerrou(), principal = false) {
                val choix = listOf(0, 30, 120, 600, -1)
                choisir("Verrouiller NKUL en le quittant", choix.map { nomDelai(it) }) { n ->
                    Noyau.reglerDelaiVerrou(this, choix[n])
                    recreate()
                }
            },
            bouton("Verrouiller maintenant", principal = false) {
                Noyau.async("verrouiller") { r ->
                    if (!r.ok()) { bulle(r.erreur()); return@async }
                    Noyau.verrouEcran = true
                    startActivity(Intent(this, MainActivity::class.java).putExtra("reprise", true))
                }
            },
            bouton("Renouveler les clés de session", principal = false) {
                Noyau.async("renouveler_cles", "") { r ->
                    bulle(if (r.ok()) "${r.optInt("nombre")} " + tr("clé(s) de session renouvelée(s). Les échanges passés restent illisibles même si votre identité était un jour compromise.") else r.erreur())
                }
            },
            bouton("Changer d'identité…", principal = false) { nouvelleIdentite() },
            bouton("Bouton panique", danger = true) { panique() },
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

        majAuto = interrupteur("Vérifier les nouvelles versions",
            "Une fois par jour, NKUL lit la dernière version publiée sur le dépôt du projet. C'est la seule " +
                "connexion qui ne passe pas par vos correspondants : elle est désactivée par défaut.") { oui ->
            MiseAJour.regler(this, active = oui)
        }
        majAuto.isChecked = MiseAJour.active(this)
        racine.ajouter(encadre(titre("Mises à jour"), majAuto, sousTitre(majAuto.tag as String),
            bouton("Vérifier maintenant", principal = false) { MiseAJour.verifier(this, manuel = true) },
            bouton("Adresse de vérification…", principal = false) {
                demanderTexte("Adresse des versions", "URL", MiseAJour.adresse(this)) { MiseAJour.regler(this, adresse = it.trim()) }
            }))

        val version = runCatching { packageManager.getPackageInfo(packageName, 0).versionName }.getOrNull() ?: ""
        racine.ajouter(sousTitre("NKUL $version pour Android — même noyau, même protocole que sous Windows et Linux.\n" +
            "Auteur : Metsiem Éric Gabriel"))
        setContentView(defilant(racine))
    }

    /** Un interrupteur avec son explication ; l'action ne part que sur un geste de l'utilisateur. */
    private fun interrupteur(titre: String, explication: String, action: (Boolean) -> Unit) =
        android.widget.Switch(this).apply {
            text = tr(titre)
            textSize = 15f
            setTextColor(couleur(R.color.encre))
            setPadding(0, dp(6), 0, dp(2))
            tag = explication
            setOnCheckedChangeListener { v, oui -> if (v.isPressed) action(oui) }
        }

    override fun rafraichir() {
        Noyau.async("silence") { r -> if (r.ok()) { silence.isChecked = r.optBoolean("actif"); Noyau.silence = silence.isChecked } }
        majAnonymat()
        Noyau.async("reglage", "messages.accuses_lecture") { r -> accuses.isChecked = r.opt("valeur") != false }
        Noyau.async("reglage", "ui.orthographe") { r -> correcteur.isChecked = r.opt("valeur") != false }
        majBluetooth()
        majLora()
        Noyau.async("commande", "/relais etat") { r -> etatRelais.text = if (r.ok()) r.optString("sortie") else r.erreur() }
        Noyau.async("reglage", "securite.liste_blanche") { r ->
            etatListe.text = when (r.optString("valeur")) {
                "contacts" -> "Actuellement : vos correspondants seulement."
                "approuves" -> "Actuellement : vos correspondants vérifiés seulement."
                else -> "Actuellement : tout le monde (désactivée)."
            }
        }
    }

    private fun nomDelai(s: Int) = when (s) {
        -1 -> tr("Jamais")
        0 -> tr("Dès la sortie")
        else -> if (s < 60) tr("Après {0} s").replace("{0}", "$s") else tr("Après {0} min").replace("{0}", "${s / 60}")
    }

    /** Écran éteint et Retour verrouillent toujours, sauf « Jamais ». */
    private fun libelleVerrou() = tr("Verrouillage en quittant NKUL :") + " " + nomDelai(Noyau.delaiVerrou(this))

    private fun majAnonymat() {
        Noyau.async("anonymat") { r ->
            val a = r.optJSONObject("anonymat") ?: run { etatAnonymat.text = r.erreur(); return@async }
            etatAnonymat.text = if (a.optBoolean("actif"))
                tr("Actif") + " · ${a.optInt("sauts")} " + tr("relais par message") + " · ${a.optInt("relais_disponibles")} " + tr("relais disponible(s)")
            else tr("Désactivé : vos messages vont directement au correspondant (toujours chiffrés).")
        }
    }

    private fun reglerCanal(canal: String) {
        runCatching {
            startActivity(Intent(Settings.ACTION_CHANNEL_NOTIFICATION_SETTINGS)
                .putExtra(Settings.EXTRA_APP_PACKAGE, packageName).putExtra(Settings.EXTRA_CHANNEL_ID, canal))
        }.onFailure { bulle("Réglage indisponible sur ce téléphone.") }
    }

    private fun nouvelleIdentite() {
        confirmer("Changer d'identité ?",
            "Une identité neuve remplace l'actuelle (archivée, pas détruite). Vos correspondants ne vous reconnaîtront " +
                "plus : il faudra leur redonner votre carte et refaire vos groupes. L'historique est conservé.", "Continuer") {
            demanderTexte("Confirmer par la phrase secrète", "Votre phrase secrète") { phrase ->
                Noyau.async("nouvelle_identite", phrase) { r ->
                    if (!r.ok()) { bulle(r.erreur()); return@async }
                    android.app.AlertDialog.Builder(this).setTitle(tr("Identité remplacée"))
                        .setMessage(tr("Nouvelle empreinte :") + "\n" + r.optString("empreinte") + "\n\n" +
                            tr("Montrez votre nouvelle carte à vos correspondants."))
                        .setPositiveButton(tr("Ma carte")) { _, _ -> startActivity(Intent(this, CarteActivity::class.java)) }
                        .show()
                }
            }
        }
    }

    /** Effacement immédiat : messages, groupes, sessions, journal ; NKUL se ferme. */
    private fun panique() {
        confirmer("Bouton panique",
            "Efface immédiatement tous les messages, les groupes, les clés de session et le journal, puis ferme " +
                "NKUL. Votre identité et vos correspondants sont gardés. Irréversible.", "Tout effacer") {
            Noyau.async("panique") {
                Noyau.async("fermer") {
                    Noyau.noterOuvert(false)
                    NkulService.arreter(this)
                    finishAffinity()
                }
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

    private fun majBluetooth() {
        Noyau.async("bluetooth_etat") { r ->
            if (!r.ok()) { etatBt.text = r.erreur(); return@async }
            btSouhaite = r.optBoolean("souhaite")
            val voisins = r.optJSONArray("voisins")?.objets() ?: emptyList()
            etatBt.text = when {
                !r.optBoolean("allume") && btSouhaite -> "Le Bluetooth du téléphone est éteint."
                r.optBoolean("actif") -> "Actif · ${r.optInt("appairés")} appareil(s) appairé(s) · " +
                    (if (voisins.isEmpty()) "aucun voisin NKUL pour l'instant"
                    else "voisins : " + voisins.joinToString { it.optString("nom") })
                btSouhaite -> "Demandé, mais pas encore ouvert."
                else -> "Désactivé."
            }
            boutonBt.text = if (btSouhaite) "Désactiver le Bluetooth" else "Activer le Bluetooth"
        }
    }

    private fun majLora() {
        Noyau.async("lora_etat") { r ->
            if (!r.ok()) { etatLora.text = r.erreur(); return@async }
            val voisins = r.optJSONArray("voisins")?.objets() ?: emptyList()
            etatLora.text = when {
                r.optBoolean("actif") -> "Radio ${r.optString("noeud")} prête · " +
                    (if (voisins.isEmpty()) "aucun voisin LoRa entendu pour l'instant"
                    else "voisins : " + voisins.joinToString { it.optString("nom") })
                r.optBoolean("souhaite") -> "Radio ${r.optString("radio")} demandée, pas encore jointe."
                else -> "Aucune radio."
            }
        }
    }

    private fun choisirRadio() {
        val requises = (if (android.os.Build.VERSION.SDK_INT >= 31) permissionsBluetooth().toList()
            else listOf(android.Manifest.permission.ACCESS_FINE_LOCATION))
            .filter { checkSelfPermission(it) != android.content.pm.PackageManager.PERMISSION_GRANTED }
        if (requises.isNotEmpty()) { requestPermissions(requises.toTypedArray(), DEMANDE_LORA); return }
        val bm = getSystemService(android.bluetooth.BluetoothManager::class.java)
        if (bm?.adapter?.isEnabled != true) { bulle("Allumez d'abord le Bluetooth du téléphone."); return }
        etatLora.text = "Recherche des radios Meshtastic à portée (8 s)…"
        RadioBle.chercher(this, 8) { radios ->
            if (isFinishing) return@chercher
            if (radios.isEmpty()) {
                etatLora.text = "Aucune radio Meshtastic trouvée. Allumez-la, Bluetooth activé, et approchez-la."
                return@chercher
            }
            android.app.AlertDialog.Builder(this).setTitle(tr("Radio Meshtastic"))
                .setItems(radios.map { "${it.first}\n${it.second}" }.toTypedArray()) { _, n ->
                    val adresse = radios[n].second
                    etatLora.text = "Connexion à la radio ${radios[n].first}… (code d'appairage : 123456 par défaut)"
                    Noyau.async("lora_activer", adresse) { r ->
                        val rapport = r.optJSONObject("rapport")?.optString("lora") ?: r.erreur()
                        bulle("LoRa : ${rapport.ifBlank { "demande envoyée" }}")
                        majLora()
                    }
                }.setNegativeButton(tr("Annuler")) { _, _ -> majLora() }.show()
        }
    }

    private fun permissionsBluetooth(): Array<String> =
        if (android.os.Build.VERSION.SDK_INT >= 31)
            arrayOf(android.Manifest.permission.BLUETOOTH_CONNECT, android.Manifest.permission.BLUETOOTH_SCAN)
        else emptyArray()

    private fun basculerBluetooth() {
        if (btSouhaite) {
            Noyau.async("bluetooth_activer", false) { majBluetooth() }
            return
        }
        val manquantes = permissionsBluetooth().filter {
            checkSelfPermission(it) != android.content.pm.PackageManager.PERMISSION_GRANTED
        }
        if (manquantes.isNotEmpty()) { requestPermissions(manquantes.toTypedArray(), DEMANDE_BT); return }
        val bm = getSystemService(android.bluetooth.BluetoothManager::class.java)
        if (bm?.adapter?.isEnabled != true) {
            runCatching { startActivityForResult(Intent(android.bluetooth.BluetoothAdapter.ACTION_REQUEST_ENABLE), DEMANDE_BT) }
                .onFailure { bulle("Allumez le Bluetooth dans les réglages du téléphone.") }
            return
        }
        etatBt.text = "Ouverture du Bluetooth…"
        Noyau.async("bluetooth_activer", true) { r ->
            val rapport = r.optJSONObject("rapport")?.optString("bluetooth") ?: r.erreur()
            bulle("Bluetooth : $rapport")
            majBluetooth()
        }
    }

    private fun chercherBluetooth() {
        etatBt.text = "Recherche des voisins NKUL parmi les appareils appairés…"
        Noyau.async("bluetooth_chercher") { r ->
            val res = r.optJSONObject("resultat")
            when {
                !r.ok() -> bulle(r.erreur())
                res?.has("erreur") == true -> bulle(res.optString("erreur"))
                else -> {
                    val trouves = res?.optJSONArray("nkul")?.objets() ?: emptyList()
                    bulle("${res?.optInt("appareils") ?: 0} appareil(s) essayé(s) · " +
                        (if (trouves.isEmpty()) "aucun NKUL à portée" else "NKUL : " + trouves.joinToString { it.optString("pair") }))
                }
            }
            majBluetooth()
        }
    }

    override fun onRequestPermissionsResult(code: Int, permissions: Array<out String>, resultats: IntArray) {
        super.onRequestPermissionsResult(code, permissions, resultats)
        if (code == DEMANDE_LORA) {
            if (resultats.isNotEmpty() && resultats.all { it == android.content.pm.PackageManager.PERMISSION_GRANTED }) choisirRadio()
            else bulle("Sans l'autorisation « Appareils à proximité », NKUL ne peut pas joindre la radio.")
            return
        }
        if (code == DEMANDE_BT) {
            if (resultats.isNotEmpty() && resultats.all { it == android.content.pm.PackageManager.PERMISSION_GRANTED }) basculerBluetooth()
            else bulle("Sans l'autorisation « Appareils à proximité », NKUL ne peut pas utiliser le Bluetooth.")
        }
    }

    @Deprecated("API de l'Activity du cadre Android")
    override fun onActivityResult(requestCode: Int, resultCode: Int, data: Intent?) {
        super.onActivityResult(requestCode, resultCode, data)
        if (requestCode == DEMANDE_BT && resultCode == RESULT_OK) basculerBluetooth()
    }

    private fun choisirListe() {
        val valeurs = arrayOf("off", "contacts", "approuves")
        val libelles = arrayOf("Tout le monde", "Mes correspondants", "Mes correspondants vérifiés")
        AlertDialog.Builder(this).setTitle(tr("Qui peut vous écrire ?")).setItems(libelles.map { tr(it) }.toTypedArray()) { _, n ->
            console("/listeblanche ${valeurs[n]}")
        }.show()
    }

    companion object { const val DEMANDE_BT = 61; const val DEMANDE_LORA = 62 }

    private fun batterie() {
        val pm = getSystemService(PowerManager::class.java)
        if (pm.isIgnoringBatteryOptimizations(packageName)) { bulle("Déjà fait : NKUL n'est pas restreint."); return }
        runCatching {
            startActivity(Intent(Settings.ACTION_REQUEST_IGNORE_BATTERY_OPTIMIZATIONS, Uri.parse("package:$packageName")))
        }.onFailure { startActivity(Intent(Settings.ACTION_IGNORE_BATTERY_OPTIMIZATION_SETTINGS)) }
    }
}
