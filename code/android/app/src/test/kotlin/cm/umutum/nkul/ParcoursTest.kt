// NKUL pour Android — Auteur : Metsiem Éric Gabriel
package cm.umutum.nkul

import android.content.Intent
import org.junit.Assert.assertNotEquals
import org.junit.Before
import org.junit.Test
import org.junit.runner.RunWith
import org.robolectric.Robolectric
import org.robolectric.RobolectricTestRunner
import org.robolectric.Shadows.shadowOf
import org.robolectric.annotation.Config
import org.robolectric.shadows.ShadowLooper

/**
 * Parcours des écrans sur la JVM : on ouvre chaque page depuis la liste des
 * discussions, on revient, et l'on vérifie que rien ne plante et que
 * l'accueil (déverrouillage) n'est jamais relancé.
 */
@RunWith(RobolectricTestRunner::class)
@Config(sdk = [34])
class ParcoursTest {
    @Before fun ouvrir() = Noyau.noterOuvert(true)

    private fun allerRetour(cible: Class<*>, extras: Intent.() -> Unit = {}) {
        val principal = Robolectric.buildActivity(DiscussionsActivity::class.java).setup()
        ShadowLooper.idleMainLooper()
        val intention = Intent(principal.get(), cible).apply(extras)
        principal.pause().stop()
        val page = Robolectric.buildActivity(cible as Class<android.app.Activity>, intention).setup()
        ShadowLooper.idleMainLooper()
        page.get().finish()
        page.pause().stop().destroy()
        principal.restart().start().resume()
        ShadowLooper.idleMainLooper()
        val relance = shadowOf(principal.get()).nextStartedActivity
        assertNotEquals("l'accueil a été relancé après ${cible.simpleName}",
            MainActivity::class.java.name, relance?.component?.className)
    }

    @Test fun carte() = allerRetour(CarteActivity::class.java)
    @Test fun ajout() = allerRetour(AjoutActivity::class.java)
    @Test fun reglages() = allerRetour(ReglagesActivity::class.java)
    @Test fun console() = allerRetour(ConsoleActivity::class.java)
    @Test fun verification() = allerRetour(VerificationActivity::class.java) { putExtra("peer_id", "ab") }
    @Test fun conversation() = allerRetour(ConversationActivity::class.java) { putExtra("peer_id", "ab") }
}
