// NKUL pour Android — Auteur : Metsiem Éric Gabriel
package cm.umutum.nkul

import android.Manifest
import android.content.Context
import android.content.Intent
import android.content.pm.PackageManager
import android.net.ConnectivityManager
import android.net.Network
import android.net.NetworkCapabilities
import android.net.NetworkRequest
import android.net.wifi.WifiManager
import android.net.wifi.WifiNetworkSpecifier
import android.os.Build
import android.view.Gravity
import android.widget.ImageView
import android.widget.TextView
import org.json.JSONObject
import java.io.File
import java.net.HttpURLConnection
import java.net.URL

/**
 * Wi-Fi sans routeur : un téléphone ouvre un petit réseau Wi-Fi, les autres
 * (téléphones ou PC) le rejoignent, et les nœuds NKUL se trouvent entre eux —
 * sans box ni Internet. C'est l'équivalent de « /wifi » sur PC.
 */
class WifiLocalActivity : EcranNkul() {
    private lateinit var etat: TextView
    private lateinit var qr: ImageView
    private lateinit var ssid: android.widget.EditText
    private lateinit var cle: android.widget.EditText

    override fun construire() {
        title = "Wi-Fi sans routeur"
        val racine = colonne(14, 16)
        etat = sousTitre("")
        qr = ImageView(this).apply { visibility = android.view.View.GONE; adjustViewBounds = true }
        racine.ajouter(encadre(
            titre("Ouvrir un réseau NKUL"),
            sousTitre("Ce téléphone devient un point d'accès local (sans Internet). Les autres le rejoignent " +
                "en scannant le code avec leur appareil photo, ou avec le nom et la clé ci-dessous — un PC " +
                "avec « /wifi rejoindre <nom> <clé> »."),
            bouton("Ouvrir le réseau") { ouvrir() },
            etat,
            qr,
            bouton("Fermer le réseau", principal = false) { fermer() }
        ))
        ssid = champ("Nom du réseau (ex. NKUL-7KQ2)")
        cle = champ("Clé du réseau", secret = true)
        racine.ajouter(encadre(
            titre("Rejoindre un réseau NKUL"),
            sousTitre("Le réseau ouvert par un autre téléphone ou par un PC NKUL. Tant que ce téléphone y est relié, " +
                "NKUL passe par lui : les nœuds présents apparaissent dans « À proximité »."),
            ssid, cle,
            bouton("Rejoindre", principal = false) { rejoindre() },
            bouton("Quitter ce réseau", principal = false) { quitter() }
        ))
        racine.ajouter(encadre(
            titre("Réseau local"),
            sousTitre("Sur un même Wi-Fi (box, point d'accès d'un téléphone…), les nœuds NKUL s'annoncent et se " +
                "trouvent d'eux-mêmes. Certains réseaux publics isolent les appareils entre eux."),
            bouton("Chercher les nœuds sur ce réseau", principal = false) {
                Noyau.async("chercher_local") { r -> bulle(if (r.ok()) r.optString("sortie").ifBlank { "Annonce envoyée." }.trim().take(300) else r.erreur()) }
            }
        ))
        setContentView(defilant(racine))
        majEtat()
    }

    private fun autorise(): Boolean {
        val p = if (Build.VERSION.SDK_INT >= 33) Manifest.permission.NEARBY_WIFI_DEVICES else Manifest.permission.ACCESS_FINE_LOCATION
        if (checkSelfPermission(p) == PackageManager.PERMISSION_GRANTED) return true
        requestPermissions(arrayOf(p), 91)
        return false
    }

    override fun onRequestPermissionsResult(code: Int, p: Array<out String>, r: IntArray) {
        super.onRequestPermissionsResult(code, p, r)
        if (r.firstOrNull() == PackageManager.PERMISSION_GRANTED) bulle("Autorisé : touchez à nouveau le bouton.")
        else bulle("Sans l'autorisation « Appareils à proximité », Android refuse d'ouvrir le réseau.")
    }

    private fun majEtat() {
        val h = Etat.reseau
        if (h != null) {
            etat.text = tr("Réseau ouvert") + " : « ${h.first} »\n" + tr("Clé") + " : ${h.second}"
            qr.setImageBitmap(CarteActivity.qr("WIFI:T:WPA;S:${h.first};P:${h.second};;", dp(220)))
            qr.visibility = android.view.View.VISIBLE
        } else {
            etat.text = tr("Aucun réseau ouvert par ce téléphone.") + (Etat.rejoint?.let { "\n" + tr("Relié à") + " « $it »." } ?: "")
            qr.visibility = android.view.View.GONE
        }
    }

    @android.annotation.SuppressLint("MissingPermission")
    private fun ouvrir() {
        if (!autorise()) return
        val wm = applicationContext.getSystemService(WifiManager::class.java)
        etat.text = tr("Ouverture du réseau…")
        try {
            wm.startLocalOnlyHotspot(object : WifiManager.LocalOnlyHotspotCallback() {
                override fun onStarted(reservation: WifiManager.LocalOnlyHotspotReservation) {
                    Etat.reservation = reservation
                    val (nom, motDePasse) = if (Build.VERSION.SDK_INT >= 30) {
                        val c = reservation.softApConfiguration
                        (c.wifiSsid?.toString()?.trim('"') ?: @Suppress("DEPRECATION") c.ssid ?: "") to (c.passphrase ?: "")
                    } else {
                        @Suppress("DEPRECATION") val c = reservation.wifiConfiguration
                        (c?.SSID ?: "") to (c?.preSharedKey ?: "")
                    }
                    Etat.reseau = nom to motDePasse
                    majEtat()
                    Noyau.async("rechercher")
                }
                override fun onStopped() { Etat.reseau = null; Etat.reservation = null; majEtat() }
                override fun onFailed(raison: Int) {
                    etat.text = tr("Android refuse d'ouvrir le réseau") + " ($raison). " +
                        tr("Coupez le partage de connexion s'il est actif, activez la localisation, puis réessayez.")
                }
            }, null)
        } catch (e: Exception) {
            etat.text = tr("Impossible d'ouvrir le réseau :") + " ${e.message}"
        }
    }

    private fun fermer() {
        runCatching { Etat.reservation?.close() }
        Etat.reservation = null; Etat.reseau = null
        majEtat()
    }

    private fun rejoindre() {
        val n = ssid.text.toString().trim()
        val k = cle.text.toString()
        if (n.isEmpty() || k.length < 8) { bulle("Le nom du réseau et sa clé (8 caractères au moins) sont nécessaires."); return }
        if (Build.VERSION.SDK_INT < 29) { bulle("Rejoignez ce réseau dans les réglages Wi-Fi d'Android."); return }
        quitter()
        val cm = applicationContext.getSystemService(ConnectivityManager::class.java)
        val demande = NetworkRequest.Builder()
            .addTransportType(NetworkCapabilities.TRANSPORT_WIFI)
            .removeCapability(NetworkCapabilities.NET_CAPABILITY_INTERNET)
            .setNetworkSpecifier(WifiNetworkSpecifier.Builder().setSsid(n).setWpa2Passphrase(k).build())
            .build()
        val rappel = object : ConnectivityManager.NetworkCallback() {
            override fun onAvailable(reseau: Network) {
                // NKUL passe par ce réseau tant qu'il est relié
                cm.bindProcessToNetwork(reseau)
                Etat.rejoint = n
                Noyau.ecran { bulle(tr("Relié à") + " « $n »."); majEtat() }
                Noyau.async("rechercher")
            }
            override fun onUnavailable() { Noyau.ecran { bulle("Réseau introuvable ou clé refusée.") } }
            override fun onLost(reseau: Network) {
                cm.bindProcessToNetwork(null); Etat.rejoint = null
                Noyau.ecran { if (!isFinishing) majEtat() }
            }
        }
        Etat.rappel = rappel
        cm.requestNetwork(demande, rappel)
        bulle("Android va demander de confirmer la connexion.")
    }

    private fun quitter() {
        val cm = applicationContext.getSystemService(ConnectivityManager::class.java)
        Etat.rappel?.let { runCatching { cm.unregisterNetworkCallback(it) } }
        Etat.rappel = null
        cm.bindProcessToNetwork(null)
        Etat.rejoint = null
        majEtat()
    }

    /** L'état survit à la fermeture de l'écran : le réseau reste ouvert tant que NKUL tourne. */
    object Etat {
        var reservation: WifiManager.LocalOnlyHotspotReservation? = null
        var reseau: Pair<String, String>? = null
        var rejoint: String? = null
        var rappel: ConnectivityManager.NetworkCallback? = null
    }
}

/**
 * Mises à jour : NKUL n'interroge Internet que si vous l'avez permis. Il lit
 * la dernière version publiée (page « releases » du dépôt), et propose de la
 * télécharger ; Android vérifie que le nouvel APK porte la même signature.
 */
object MiseAJour {
    const val ADRESSE_DEFAUT = "https://api.github.com/repos/UMUTUM-LAB/NKUL/releases/latest"

    fun active(ctx: Context) = ctx.getSharedPreferences("maj", Context.MODE_PRIVATE).getBoolean("active", false)
    fun adresse(ctx: Context) = ctx.getSharedPreferences("maj", Context.MODE_PRIVATE).getString("adresse", ADRESSE_DEFAUT) ?: ADRESSE_DEFAUT
    fun regler(ctx: Context, active: Boolean? = null, adresse: String? = null) {
        val e = ctx.getSharedPreferences("maj", Context.MODE_PRIVATE).edit()
        active?.let { e.putBoolean("active", it) }
        adresse?.let { e.putString("adresse", it.ifBlank { ADRESSE_DEFAUT }) }
        e.apply()
    }

    /** « 17.17.3-a18 » → [17, 17, 3, 18] ; comparable terme à terme. */
    fun numeros(v: String): List<Int> = Regex("(\\d+)\\.(\\d+)\\.(\\d+)(?:-a(\\d+))?").find(v)
        ?.groupValues?.drop(1)?.map { it.toIntOrNull() ?: 0 } ?: emptyList()

    fun plusRecente(distante: String, locale: String): Boolean {
        val a = numeros(distante); val b = numeros(locale)
        if (a.isEmpty() || b.isEmpty()) return false
        for (i in 0 until minOf(a.size, b.size)) if (a[i] != b[i]) return a[i] > b[i]
        return false
    }

    /** Une fois par jour au plus, et seulement si l'utilisateur l'a demandé. */
    fun verifierSiDu(a: android.app.Activity) {
        if (!active(a)) return
        val p = a.getSharedPreferences("maj", Context.MODE_PRIVATE)
        val maintenant = System.currentTimeMillis()
        if (maintenant - p.getLong("derniere", 0) < 86_400_000L) return
        p.edit().putLong("derniere", maintenant).apply()
        verifier(a, manuel = false)
    }

    fun verifier(a: android.app.Activity, manuel: Boolean) {
        val locale = runCatching { a.packageManager.getPackageInfo(a.packageName, 0).versionName }.getOrNull() ?: ""
        val url = adresse(a)
        Noyau.fond {
            val r = runCatching {
                val c = URL(url).openConnection() as HttpURLConnection
                c.connectTimeout = 15_000; c.readTimeout = 20_000
                c.setRequestProperty("Accept", "application/vnd.github+json")
                c.setRequestProperty("User-Agent", "NKUL-Android")
                if (c.responseCode == 404) error(tr("Aucune version publiée à cette adresse (dépôt privé ?)."))
                if (c.responseCode !in 200..299) error("HTTP ${c.responseCode}")
                JSONObject(c.inputStream.bufferedReader().readText())
            }
            Noyau.ecran {
                val o = r.getOrNull()
                if (o == null) { if (manuel) a.bulle(tr("Vérification impossible :") + " " + (r.exceptionOrNull()?.message ?: "")); return@ecran }
                val assets = o.optJSONArray("assets")?.objets() ?: emptyList()
                val apk = assets.firstOrNull { it.optString("name").endsWith(".apk") }
                val version = listOf(apk?.optString("name") ?: "", o.optString("tag_name"), o.optString("name"))
                    .firstOrNull { numeros(it).isNotEmpty() } ?: ""
                if (apk == null || !plusRecente(version, locale)) {
                    if (manuel) a.bulle(tr("NKUL est à jour") + " ($locale).")
                    return@ecran
                }
                a.confirmer(tr("Nouvelle version") + " : ${numeros(version).let { "${it[0]}.${it[1]}.${it[2]}" + (it.getOrNull(3)?.let { n -> "-a$n" } ?: "") }}",
                    o.optString("body").take(600).ifBlank { tr("Une nouvelle version de NKUL est disponible.") }, "Télécharger") {
                    telecharger(a, apk.optString("browser_download_url"), apk.optString("name"))
                }
            }
        }
    }

    private fun telecharger(a: android.app.Activity, url: String, nom: String) {
        a.bulle("Téléchargement de la mise à jour…")
        Noyau.fond {
            val f = File(File(a.cacheDir, "maj").apply { mkdirs() }, nom.replace("/", "_"))
            val ok = runCatching {
                val c = URL(url).openConnection() as HttpURLConnection
                c.instanceFollowRedirects = true
                c.setRequestProperty("User-Agent", "NKUL-Android")
                c.inputStream.use { i -> f.outputStream().use { i.copyTo(it) } }
            }.isSuccess
            Noyau.ecran {
                if (!ok) { a.bulle("Téléchargement interrompu."); return@ecran }
                if (Build.VERSION.SDK_INT >= 26 && !a.packageManager.canRequestPackageInstalls()) {
                    a.bulle("Autorisez NKUL à installer des applications, puis relancez la mise à jour.")
                    a.startActivity(Intent(android.provider.Settings.ACTION_MANAGE_UNKNOWN_APP_SOURCES,
                        android.net.Uri.parse("package:${a.packageName}")))
                    return@ecran
                }
                a.startActivity(Intent(Intent.ACTION_VIEW).setDataAndType(FichiersProvider.uri(a, f), "application/vnd.android.package-archive")
                    .addFlags(Intent.FLAG_GRANT_READ_URI_PERMISSION or Intent.FLAG_ACTIVITY_NEW_TASK))
            }
        }
    }
}
