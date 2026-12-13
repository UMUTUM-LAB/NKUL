// NKUL pour Android — Auteur : Metsiem Éric Gabriel
package cm.umutum.nkul

import android.content.ContentProvider
import android.content.ContentValues
import android.content.Context
import android.database.Cursor
import android.database.MatrixCursor
import android.net.Uri
import android.os.ParcelFileDescriptor
import android.provider.OpenableColumns
import android.webkit.MimeTypeMap
import java.io.File
import java.io.FileNotFoundException

/**
 * Donne accès à un fichier de NKUL à une autre application, le temps d'une
 * action choisie par l'utilisateur (ouvrir un PDF, partager une photo, laisser
 * l'appareil photo écrire sa prise). Rien n'est exposé sans autorisation
 * ponctuelle (FLAG_GRANT_*), et seulement dans les dossiers de NKUL.
 */
class FichiersProvider : ContentProvider() {
    override fun onCreate() = true

    private fun fichier(uri: Uri): File {
        val ctx = context ?: throw FileNotFoundException()
        val morceaux = uri.pathSegments
        if (morceaux.size < 2) throw FileNotFoundException(uri.toString())
        val racine = when (morceaux[0]) {
            "noyau" -> File(ctx.filesDir, "nkul")
            "cache" -> ctx.cacheDir
            else -> throw FileNotFoundException(uri.toString())
        }.canonicalFile
        val f = File(racine, morceaux.drop(1).joinToString("/")).canonicalFile
        if (!f.path.startsWith(racine.path + File.separator)) throw SecurityException("hors des dossiers de NKUL")
        return f
    }

    override fun openFile(uri: Uri, mode: String): ParcelFileDescriptor {
        val f = fichier(uri)
        val m = if (mode.contains("w")) {
            f.parentFile?.mkdirs()
            ParcelFileDescriptor.MODE_READ_WRITE or ParcelFileDescriptor.MODE_CREATE or ParcelFileDescriptor.MODE_TRUNCATE
        } else ParcelFileDescriptor.MODE_READ_ONLY
        return ParcelFileDescriptor.open(f, m)
    }

    override fun getType(uri: Uri): String = typeDe(fichier(uri).name)

    override fun query(uri: Uri, projection: Array<out String>?, selection: String?,
                       args: Array<out String>?, tri: String?): Cursor {
        val f = fichier(uri)
        val colonnes = projection ?: arrayOf(OpenableColumns.DISPLAY_NAME, OpenableColumns.SIZE)
        val c = MatrixCursor(colonnes)
        c.addRow(colonnes.map { if (it == OpenableColumns.SIZE) f.length() else f.name }.toTypedArray())
        return c
    }

    override fun insert(uri: Uri, values: ContentValues?): Uri? = null
    override fun delete(uri: Uri, selection: String?, args: Array<out String>?) = 0
    override fun update(uri: Uri, values: ContentValues?, selection: String?, args: Array<out String>?) = 0

    companion object {
        fun typeDe(nom: String): String =
            MimeTypeMap.getSingleton().getMimeTypeFromExtension(nom.substringAfterLast('.', "").lowercase())
                ?: when (nom.substringAfterLast('.', "").lowercase()) {
                    "opus", "oga" -> "audio/ogg"
                    "webm" -> "video/webm"
                    else -> "application/octet-stream"
                }

        /** URI partageable d'un fichier situé dans les dossiers de NKUL. */
        fun uri(ctx: Context, f: File): Uri {
            val fc = f.canonicalFile
            val noyau = File(ctx.filesDir, "nkul").canonicalFile
            val (racine, base) = when {
                fc.path.startsWith(noyau.path + File.separator) -> "noyau" to noyau
                fc.path.startsWith(ctx.cacheDir.canonicalPath + File.separator) -> "cache" to ctx.cacheDir.canonicalFile
                else -> throw IllegalArgumentException("hors des dossiers de NKUL")
            }
            val relatif = fc.path.removePrefix(base.path + File.separator)
            return Uri.Builder().scheme("content").authority("${ctx.packageName}.fichiers")
                .appendPath(racine).apply { relatif.split(File.separator).forEach { appendPath(it) } }.build()
        }
    }
}
