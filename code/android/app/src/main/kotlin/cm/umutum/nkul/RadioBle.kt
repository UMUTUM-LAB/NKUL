// NKUL pour Android — Auteur : Metsiem Éric Gabriel
package cm.umutum.nkul

import android.annotation.SuppressLint
import android.bluetooth.BluetoothDevice
import android.bluetooth.BluetoothGatt
import android.bluetooth.BluetoothGattCallback
import android.bluetooth.BluetoothGattCharacteristic
import android.bluetooth.BluetoothGattDescriptor
import android.bluetooth.BluetoothManager
import android.bluetooth.BluetoothProfile
import android.bluetooth.le.ScanCallback
import android.bluetooth.le.ScanResult
import android.bluetooth.le.ScanSettings
import android.content.Context
import android.os.Build
import android.os.Handler
import android.os.Looper
import android.os.ParcelUuid
import java.util.UUID
import java.util.concurrent.CountDownLatch
import java.util.concurrent.Executors
import java.util.concurrent.TimeUnit

/**
 * Liaison Bluetooth basse consommation avec une radio LoRa Meshtastic.
 *
 * Protocole de Meshtastic : on écrit des messages « ToRadio » dans une
 * caractéristique, on lit les « FromRadio » dans une autre jusqu'à ce qu'elle
 * soit vide, à chaque notification de « fromNum ». Le contenu (protobuf) est
 * traduit côté Python (nkul_android/lora.py) ; ce moteur ne fait que porter
 * les octets, une opération GATT à la fois, comme l'exige Android.
 *
 * Appelé depuis Python (Chaquopy) : ouvrir(), ecrire(), fermer().
 */
@SuppressLint("MissingPermission")                // autorisations demandées par les Réglages
object RadioBle {
    val SERVICE: UUID = UUID.fromString("6ba1b218-15a8-461f-9fa8-5dcae273eafd")
    private val TO_RADIO: UUID = UUID.fromString("f75c76d2-129e-4dad-a1dd-7866124401e7")
    private val FROM_RADIO: UUID = UUID.fromString("2c55e69e-4993-11ed-b878-0242ac120002")
    private val FROM_NUM: UUID = UUID.fromString("ed9da18c-a800-4f66-a670-aa7547e34453")
    private val CCCD: UUID = UUID.fromString("00002902-0000-1000-8000-00805f9b34fb")

    private val ouvrier = Executors.newSingleThreadExecutor { Thread(it, "nkul-lora-ble") }
    private var gatt: BluetoothGatt? = null
    private var toRadio: BluetoothGattCharacteristic? = null
    private var fromRadio: BluetoothGattCharacteristic? = null
    @Volatile private var connecte = false
    @Volatile private var lectureEnCours = false

    // Une seule opération GATT à la fois : chaque opération attend son rappel.
    @Volatile private var attente: CountDownLatch? = null
    @Volatile private var dernierStatut = 0
    @Volatile private var derniereValeur: ByteArray? = null
    private var connexion = CountDownLatch(1)
    private var decouverte = CountDownLatch(1)

    val estConnectee: Boolean get() = connecte

    private val rappels = object : BluetoothGattCallback() {
        override fun onConnectionStateChange(g: BluetoothGatt, statut: Int, etat: Int) {
            if (etat == BluetoothProfile.STATE_CONNECTED) {
                connecte = true
                connexion.countDown()
            } else if (etat == BluetoothProfile.STATE_DISCONNECTED) {
                val etaitConnecte = connecte
                connecte = false
                connexion.countDown(); decouverte.countDown(); attente?.countDown()
                if (etaitConnecte) Noyau.fond { Noyau.loraPerdue() }
            }
        }

        override fun onServicesDiscovered(g: BluetoothGatt, statut: Int) { decouverte.countDown() }

        override fun onMtuChanged(g: BluetoothGatt, mtu: Int, statut: Int) { finir(statut, null) }

        @Deprecated("API < 33")
        override fun onCharacteristicRead(g: BluetoothGatt, c: BluetoothGattCharacteristic, statut: Int) {
            @Suppress("DEPRECATION") finir(statut, c.value)
        }

        override fun onCharacteristicRead(g: BluetoothGatt, c: BluetoothGattCharacteristic, valeur: ByteArray, statut: Int) {
            finir(statut, valeur)
        }

        override fun onCharacteristicWrite(g: BluetoothGatt, c: BluetoothGattCharacteristic, statut: Int) { finir(statut, null) }

        override fun onDescriptorWrite(g: BluetoothGatt, d: BluetoothGattDescriptor, statut: Int) { finir(statut, null) }

        @Deprecated("API < 33")
        override fun onCharacteristicChanged(g: BluetoothGatt, c: BluetoothGattCharacteristic) {
            if (c.uuid == FROM_NUM) vider()
        }

        override fun onCharacteristicChanged(g: BluetoothGatt, c: BluetoothGattCharacteristic, valeur: ByteArray) {
            if (c.uuid == FROM_NUM) vider()
        }
    }

    private fun finir(statut: Int, valeur: ByteArray?) {
        dernierStatut = statut
        derniereValeur = valeur
        attente?.countDown()
    }

    /** Lance une opération GATT et attend son rappel. */
    private fun operation(delaiS: Long = 10, lancer: () -> Boolean): Boolean {
        val l = CountDownLatch(1)
        attente = l
        if (!lancer()) return false
        return l.await(delaiS, TimeUnit.SECONDS) && dernierStatut == BluetoothGatt.GATT_SUCCESS
    }

    /** Ouvre la liaison (bloquant, appelé hors du fil de l'écran). Rend "" ou la raison de l'échec. */
    @JvmStatic
    fun ouvrir(adresse: String): String {
        fermer()
        val ctx = Noyau.contexte
        val adaptateur = ctx.getSystemService(BluetoothManager::class.java)?.adapter
            ?: return "Bluetooth absent"
        if (!adaptateur.isEnabled) return "Bluetooth éteint"
        val appareil: BluetoothDevice = try { adaptateur.getRemoteDevice(adresse) } catch (e: Exception) {
            return "adresse invalide"
        }
        connexion = CountDownLatch(1)
        decouverte = CountDownLatch(1)
        val g = if (Build.VERSION.SDK_INT >= 23)
            appareil.connectGatt(ctx, false, rappels, BluetoothDevice.TRANSPORT_LE)
        else appareil.connectGatt(ctx, false, rappels)
        gatt = g ?: return "connexion refusée"
        if (!connexion.await(20, TimeUnit.SECONDS) || !connecte) { fermer(); return "radio hors de portée ou éteinte" }
        g.requestConnectionPriority(BluetoothGatt.CONNECTION_PRIORITY_HIGH)
        if (!g.discoverServices() || !decouverte.await(20, TimeUnit.SECONDS)) { fermer(); return "services introuvables" }
        val service = g.getService(SERVICE) ?: run { fermer(); return "ce n'est pas une radio Meshtastic" }
        toRadio = service.getCharacteristic(TO_RADIO)
        fromRadio = service.getCharacteristic(FROM_RADIO)
        val fromNum = service.getCharacteristic(FROM_NUM)
        if (toRadio == null || fromRadio == null || fromNum == null) { fermer(); return "caractéristiques Meshtastic absentes" }
        operation { g.requestMtu(512) }                       // 512 : un paquet entier par lecture
        g.setCharacteristicNotification(fromNum, true)
        fromNum.getDescriptor(CCCD)?.let { d ->
            operation {
                if (Build.VERSION.SDK_INT >= 33)
                    g.writeDescriptor(d, BluetoothGattDescriptor.ENABLE_NOTIFICATION_VALUE) == BluetoothStatusCodes_SUCCESS
                else @Suppress("DEPRECATION") run {
                    d.value = BluetoothGattDescriptor.ENABLE_NOTIFICATION_VALUE
                    g.writeDescriptor(d)
                }
            }
        }
        return ""
    }

    /** Écrit un message ToRadio, puis lit les réponses. */
    @JvmStatic
    fun ecrire(donnees: ByteArray) {
        val copie = donnees.copyOf()
        ouvrier.execute {
            val g = gatt ?: return@execute
            val c = toRadio ?: return@execute
            // Appairage en cours (code 123456 par défaut) : on réessaie quelques fois.
            for (essai in 0 until 4) {
                val ok = operation {
                    if (Build.VERSION.SDK_INT >= 33)
                        g.writeCharacteristic(c, copie, BluetoothGattCharacteristic.WRITE_TYPE_DEFAULT) == BluetoothStatusCodes_SUCCESS
                    else @Suppress("DEPRECATION") run {
                        c.writeType = BluetoothGattCharacteristic.WRITE_TYPE_DEFAULT
                        c.value = copie
                        g.writeCharacteristic(c)
                    }
                }
                if (ok) break
                Thread.sleep(if (essai == 0) 8000 else 3000)
            }
            lireTout()
        }
    }

    /** Notification « fromNum » : de nouveaux messages attendent. */
    private fun vider() {
        if (lectureEnCours) return
        ouvrier.execute { lireTout() }
    }

    private fun lireTout() {
        val g = gatt ?: return
        val c = fromRadio ?: return
        lectureEnCours = true
        try {
            for (i in 0 until 200) {                         // garde-fou
                if (!operation { g.readCharacteristic(c) }) break
                val v = derniereValeur ?: break
                if (v.isEmpty()) break
                Noyau.loraDepuisRadio(v)
            }
        } finally { lectureEnCours = false }
    }

    @JvmStatic
    fun fermer() {
        connecte = false
        runCatching { gatt?.disconnect() }
        runCatching { gatt?.close() }
        gatt = null
        toRadio = null
        fromRadio = null
        attente?.countDown()
    }

    /** Cherche les radios Meshtastic à portée pendant quelques secondes. */
    fun chercher(ctx: Context, secondes: Long, fini: (List<Pair<String, String>>) -> Unit) {
        val scanner = ctx.getSystemService(BluetoothManager::class.java)?.adapter?.bluetoothLeScanner
        if (scanner == null) { fini(emptyList()); return }
        val trouvees = linkedMapOf<String, String>()
        val rappel = object : ScanCallback() {
            override fun onScanResult(type: Int, r: ScanResult) {
                val uuids = r.scanRecord?.serviceUuids ?: emptyList()
                val nom = r.scanRecord?.deviceName ?: runCatching { r.device.name }.getOrNull() ?: ""
                if (uuids.contains(ParcelUuid(SERVICE)) || nom.contains("mesh", ignoreCase = true)) {
                    trouvees[r.device.address] = nom.ifBlank { r.device.address }
                }
            }
        }
        val reglages = ScanSettings.Builder().setScanMode(ScanSettings.SCAN_MODE_LOW_LATENCY).build()
        runCatching { scanner.startScan(null, reglages, rappel) }.onFailure { fini(emptyList()); return }
        Handler(Looper.getMainLooper()).postDelayed({
            runCatching { scanner.stopScan(rappel) }
            // Les radios déjà appairées comptent aussi
            ctx.getSystemService(BluetoothManager::class.java)?.adapter?.bondedDevices?.forEach { d ->
                val nom = runCatching { d.name }.getOrNull() ?: ""
                if (nom.contains("mesh", ignoreCase = true)) trouvees.putIfAbsent(d.address, nom)
            }
            fini(trouvees.map { it.value to it.key })
        }, secondes * 1000)
    }

    /** BluetoothStatusCodes.SUCCESS (Android 13). */
    private const val BluetoothStatusCodes_SUCCESS = 0
}
