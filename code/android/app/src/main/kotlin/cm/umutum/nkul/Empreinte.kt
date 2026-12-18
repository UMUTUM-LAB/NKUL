// NKUL pour Android — Auteur : Metsiem Éric Gabriel
package cm.umutum.nkul

import android.app.Activity
import android.content.Context
import android.hardware.biometrics.BiometricManager
import android.hardware.biometrics.BiometricPrompt
import android.os.Build
import android.os.CancellationSignal
import android.security.keystore.KeyGenParameterSpec
import android.security.keystore.KeyPermanentlyInvalidatedException
import android.security.keystore.KeyProperties
import android.util.Base64
import java.security.KeyStore
import javax.crypto.Cipher
import javax.crypto.KeyGenerator
import javax.crypto.SecretKey
import javax.crypto.spec.GCMParameterSpec

/**
 * Déverrouillage par empreinte (ou visage, si le téléphone le classe « fort »).
 *
 * La phrase secrète est chiffrée par une clé AES du coffre matériel d'Android
 * (Keystore). Cette clé ne sort jamais du coffre et ne sert qu'après une
 * authentification biométrique réussie. Ajouter une nouvelle empreinte au
 * téléphone l'invalide : il faut alors resaisir la phrase une fois.
 *
 * La phrase reste la clé de tout : l'empreinte n'en est qu'un raccourci, et
 * l'on peut la désactiver à tout moment dans les Réglages.
 */
object Empreinte {
    private const val ALIAS = "nkul-empreinte"
    private const val PREFS = "nkul-verrou"
    private const val TRANSFORMATION = "AES/GCM/NoPadding"

    /** Le téléphone sait-il authentifier par biométrie forte, avec une empreinte enregistrée ? */
    fun disponible(ctx: Context): Boolean {
        if (Build.VERSION.SDK_INT < 29) return false
        val bm = ctx.getSystemService(BiometricManager::class.java) ?: return false
        val r = if (Build.VERSION.SDK_INT >= 30)
            bm.canAuthenticate(BiometricManager.Authenticators.BIOMETRIC_STRONG)
        else @Suppress("DEPRECATION") bm.canAuthenticate()
        return r == BiometricManager.BIOMETRIC_SUCCESS
    }

    fun active(ctx: Context): Boolean = prefs(ctx).contains("chiffre")
    fun refusee(ctx: Context): Boolean = prefs(ctx).getBoolean("refusee", false)
    fun noterRefus(ctx: Context) = prefs(ctx).edit().putBoolean("refusee", true).apply()

    fun desactiver(ctx: Context) {
        prefs(ctx).edit().remove("chiffre").remove("iv").apply()
        runCatching { coffre().deleteEntry(ALIAS) }
    }

    /** Chiffre la phrase après une authentification ; rappel(true) si c'est fait. */
    fun activer(act: Activity, phrase: String, rappel: (Boolean, String?) -> Unit) {
        val chiffreur = try {
            Cipher.getInstance(TRANSFORMATION).apply { init(Cipher.ENCRYPT_MODE, nouvelleCle()) }
        } catch (e: Exception) {
            rappel(false, "Empreinte indisponible : ${e.message}"); return
        }
        demander(act, "Activer l'empreinte", "Posez le doigt pour lier votre empreinte à NKUL", chiffreur) { c, err ->
            if (c == null) { rappel(false, err); return@demander }
            val chiffre = c.doFinal(phrase.toByteArray(Charsets.UTF_8))
            prefs(act).edit()
                .putString("chiffre", Base64.encodeToString(chiffre, Base64.NO_WRAP))
                .putString("iv", Base64.encodeToString(c.iv, Base64.NO_WRAP))
                .remove("refusee")
                .apply()
            rappel(true, null)
        }
    }

    /** Rend la phrase après une authentification ; rappel(null, raison) sinon. */
    fun deverrouiller(act: Activity, rappel: (String?, String?) -> Unit) {
        val p = prefs(act)
        val chiffre = Base64.decode(p.getString("chiffre", "") ?: "", Base64.NO_WRAP)
        val iv = Base64.decode(p.getString("iv", "") ?: "", Base64.NO_WRAP)
        val dechiffreur = try {
            val cle = coffre().getKey(ALIAS, null) as? SecretKey ?: throw IllegalStateException("clé absente")
            Cipher.getInstance(TRANSFORMATION).apply { init(Cipher.DECRYPT_MODE, cle, GCMParameterSpec(128, iv)) }
        } catch (e: KeyPermanentlyInvalidatedException) {
            desactiver(act)
            rappel(null, "Les empreintes du téléphone ont changé : saisissez votre phrase secrète une fois, " +
                "puis réactivez l'empreinte."); return
        } catch (e: Exception) {
            desactiver(act)
            rappel(null, "Empreinte indisponible : saisissez votre phrase secrète."); return
        }
        demander(act, "Déverrouiller NKUL", "Posez le doigt pour ouvrir votre nœud", dechiffreur) { c, err ->
            if (c == null) { rappel(null, err); return@demander }
            val phrase = runCatching { String(c.doFinal(chiffre), Charsets.UTF_8) }.getOrNull()
            rappel(phrase, if (phrase == null) "Déchiffrement impossible : saisissez votre phrase secrète." else null)
        }
    }

    private fun demander(act: Activity, titre: String, sousTitre: String, chiffreur: Cipher,
                         rappel: (Cipher?, String?) -> Unit) {
        if (Build.VERSION.SDK_INT < 29) { rappel(null, "Android 10 ou plus est nécessaire."); return }
        val invite = BiometricPrompt.Builder(act)
            .setTitle(tr(titre))
            .setSubtitle(sousTitre)
            .setNegativeButton(tr("Utiliser la phrase secrète"), act.mainExecutor) { _, _ -> rappel(null, null) }
            .build()
        invite.authenticate(BiometricPrompt.CryptoObject(chiffreur), CancellationSignal(), act.mainExecutor,
            object : BiometricPrompt.AuthenticationCallback() {
                override fun onAuthenticationSucceeded(r: BiometricPrompt.AuthenticationResult) {
                    rappel(r.cryptoObject?.cipher, null)
                }
                override fun onAuthenticationError(code: Int, message: CharSequence) {
                    val annule = code == BiometricPrompt.BIOMETRIC_ERROR_USER_CANCELED ||
                        code == BiometricPrompt.BIOMETRIC_ERROR_CANCELED
                    rappel(null, if (annule) null else message.toString())
                }
            })
    }

    private fun nouvelleCle(): SecretKey {
        runCatching { coffre().deleteEntry(ALIAS) }
        val spec = KeyGenParameterSpec.Builder(ALIAS, KeyProperties.PURPOSE_ENCRYPT or KeyProperties.PURPOSE_DECRYPT)
            .setBlockModes(KeyProperties.BLOCK_MODE_GCM)
            .setEncryptionPaddings(KeyProperties.ENCRYPTION_PADDING_NONE)
            .setKeySize(256)
            .setUserAuthenticationRequired(true)
            .setInvalidatedByBiometricEnrollment(true)
        if (Build.VERSION.SDK_INT >= 30) spec.setUserAuthenticationParameters(0, KeyProperties.AUTH_BIOMETRIC_STRONG)
        return KeyGenerator.getInstance(KeyProperties.KEY_ALGORITHM_AES, "AndroidKeyStore")
            .apply { init(spec.build()) }.generateKey()
    }

    private fun coffre(): KeyStore = KeyStore.getInstance("AndroidKeyStore").apply { load(null) }
    private fun prefs(ctx: Context) = ctx.getSharedPreferences(PREFS, Context.MODE_PRIVATE)
}
