// NKUL pour Android — Auteur : Metsiem Éric Gabriel
package cm.umutum.nkul

import android.annotation.SuppressLint
import android.content.Context
import android.media.AudioAttributes
import android.media.AudioDeviceInfo
import android.media.AudioFormat
import android.media.AudioManager
import android.media.AudioRecord
import android.media.AudioTrack
import android.media.MediaRecorder
import android.media.audiofx.AcousticEchoCanceler
import android.media.audiofx.AutomaticGainControl
import android.media.audiofx.NoiseSuppressor
import android.os.Build
import android.os.Process

/**
 * Le moteur audio d'un appel : le micro et le haut-parleur du téléphone,
 * branchés au noyau NKUL par trames de 20 ms (16 kHz, 16 bits, mono).
 *
 * Source « communication vocale » : le téléphone applique lui-même
 * l'annulation d'écho, la réduction de bruit et le gain — mieux et à moindre
 * coût qu'en Python. Le reste (chiffrement, gigue, pertes) est l'affaire du
 * noyau, le même que sur PC.
 */
object MoteurAudio {
    private const val FREQUENCE = 16_000
    private const val OCTETS_TRAME = 640           // 20 ms

    @Volatile private var actif = false
    private var micro: AudioRecord? = null
    private var sortie: AudioTrack? = null
    private var filMicro: Thread? = null
    private var filMicroNoyau: Thread? = null
    /** Trames du micro en attente du noyau : la lecture du micro n'attend jamais Python. */
    private val fileMicro = java.util.concurrent.ArrayBlockingQueue<ByteArray>(25)
    private var filSon: Thread? = null
    private val effets = mutableListOf<android.media.audiofx.AudioEffect>()
    @Volatile var hautParleur = false
        private set
    @Volatile var trames = 0L
        private set
    /** Trames du micro abandonnées parce que le noyau ne suivait pas (diagnostic). */
    @Volatile var perdues = 0L
        private set

    val enMarche: Boolean get() = actif

    @SuppressLint("MissingPermission")             // demandée avant tout appel
    @Synchronized
    fun demarrer(ctx: Context): Boolean {
        if (actif) return true
        val am = ctx.getSystemService(AudioManager::class.java)
        am.mode = AudioManager.MODE_IN_COMMUNICATION

        val tailleMicro = maxOf(AudioRecord.getMinBufferSize(FREQUENCE, AudioFormat.CHANNEL_IN_MONO,
            AudioFormat.ENCODING_PCM_16BIT) * 2, OCTETS_TRAME * 10)
        val m = try {
            AudioRecord(MediaRecorder.AudioSource.VOICE_COMMUNICATION, FREQUENCE, AudioFormat.CHANNEL_IN_MONO,
                AudioFormat.ENCODING_PCM_16BIT, tailleMicro)
        } catch (e: Exception) { return false }
        if (m.state != AudioRecord.STATE_INITIALIZED) { m.release(); return false }
        val session = m.audioSessionId
        if (AcousticEchoCanceler.isAvailable()) AcousticEchoCanceler.create(session)?.let { it.enabled = true; effets += it }
        if (NoiseSuppressor.isAvailable()) NoiseSuppressor.create(session)?.let { it.enabled = true; effets += it }
        if (AutomaticGainControl.isAvailable()) AutomaticGainControl.create(session)?.let { it.enabled = true; effets += it }

        val tailleSon = maxOf(AudioTrack.getMinBufferSize(FREQUENCE, AudioFormat.CHANNEL_OUT_MONO,
            AudioFormat.ENCODING_PCM_16BIT) * 2, OCTETS_TRAME * 6)
        val s = AudioTrack.Builder()
            .setAudioAttributes(AudioAttributes.Builder()
                .setUsage(AudioAttributes.USAGE_VOICE_COMMUNICATION)
                .setContentType(AudioAttributes.CONTENT_TYPE_SPEECH).build())
            .setAudioFormat(AudioFormat.Builder().setSampleRate(FREQUENCE)
                .setChannelMask(AudioFormat.CHANNEL_OUT_MONO)
                .setEncoding(AudioFormat.ENCODING_PCM_16BIT).build())
            .setBufferSizeInBytes(tailleSon)
            .setTransferMode(AudioTrack.MODE_STREAM)
            .setSessionId(session)
            .build()

        micro = m
        sortie = s
        actif = true
        trames = 0
        perdues = 0
        m.startRecording()
        s.play()

        fileMicro.clear()
        filMicro = Thread({
            Process.setThreadPriority(Process.THREAD_PRIORITY_URGENT_AUDIO)
            while (actif) {
                val tampon = ByteArray(OCTETS_TRAME)
                var lus = 0
                while (lus < OCTETS_TRAME && actif) {
                    val n = m.read(tampon, lus, OCTETS_TRAME - lus)
                    if (n <= 0) break
                    lus += n
                }
                if (lus == OCTETS_TRAME) {
                    // File pleine (noyau en retard) : la plus ancienne trame cède sa place
                    if (!fileMicro.offer(tampon)) { fileMicro.poll(); fileMicro.offer(tampon); perdues++ }
                }
            }
        }, "nkul-micro").apply { start() }
        filMicroNoyau = Thread({
            Process.setThreadPriority(Process.THREAD_PRIORITY_AUDIO)
            while (actif) {
                val t = fileMicro.poll(100, java.util.concurrent.TimeUnit.MILLISECONDS) ?: continue
                Noyau.audioMicro(t)
                trames++
            }
        }, "nkul-micro-noyau").apply { start() }

        filSon = Thread({
            Process.setThreadPriority(Process.THREAD_PRIORITY_URGENT_AUDIO)
            while (actif) {
                val pcm = Noyau.audioSon(OCTETS_TRAME)
                s.write(pcm, 0, pcm.size)            // bloquant : cadence la lecture
            }
        }, "nkul-son").apply { start() }

        regler(ctx, hautParleur)
        return true
    }

    @Synchronized
    fun arreter(ctx: Context) {
        if (!actif) return
        actif = false
        runCatching { filMicro?.join(300) }
        runCatching { filMicroNoyau?.join(300) }
        fileMicro.clear()
        runCatching { filSon?.join(300) }
        runCatching { micro?.stop() }; runCatching { micro?.release() }
        runCatching { sortie?.stop() }; runCatching { sortie?.release() }
        effets.forEach { runCatching { it.release() } }
        effets.clear()
        micro = null; sortie = null
        val am = ctx.getSystemService(AudioManager::class.java)
        if (Build.VERSION.SDK_INT >= 31) runCatching { am.clearCommunicationDevice() }
        else @Suppress("DEPRECATION") runCatching { am.isSpeakerphoneOn = false }
        am.mode = AudioManager.MODE_NORMAL
        hautParleur = false
    }

    /** Haut-parleur (mains libres) ou écouteur. */
    fun regler(ctx: Context, hp: Boolean) {
        hautParleur = hp
        val am = ctx.getSystemService(AudioManager::class.java)
        if (Build.VERSION.SDK_INT >= 31) {
            val type = if (hp) AudioDeviceInfo.TYPE_BUILTIN_SPEAKER else AudioDeviceInfo.TYPE_BUILTIN_EARPIECE
            val appareil = am.availableCommunicationDevices.firstOrNull { it.type == type }
            // Un casque branché garde la priorité quand on quitte le haut-parleur
            val casque = am.availableCommunicationDevices.firstOrNull {
                it.type == AudioDeviceInfo.TYPE_WIRED_HEADSET || it.type == AudioDeviceInfo.TYPE_BLUETOOTH_SCO ||
                    it.type == AudioDeviceInfo.TYPE_USB_HEADSET || it.type == AudioDeviceInfo.TYPE_BLE_HEADSET
            }
            val cible = if (!hp && casque != null) casque else appareil
            if (cible != null) runCatching { am.setCommunicationDevice(cible) }
        } else {
            @Suppress("DEPRECATION")
            am.isSpeakerphoneOn = hp
        }
    }
}
