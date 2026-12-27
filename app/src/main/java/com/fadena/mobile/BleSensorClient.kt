package com.fadena.mobile

import android.annotation.SuppressLint
import android.bluetooth.*
import android.bluetooth.le.ScanCallback
import android.bluetooth.le.ScanResult
import android.content.Context
import android.os.Build
import android.os.Handler
import android.os.Looper
import java.nio.ByteBuffer
import java.nio.ByteOrder
import java.util.UUID

enum class BleTarget { RIEGO, BALANZA }

data class BleReading(
    val temperature: Double? = null,
    val humidity: Double? = null,
    val pressureHpa: Double? = null,
    val altitudeM: Double? = null,
    val irrigationActive: Boolean? = null,
    val weightGrams: Double? = null,
    val weightKg: Double? = null,
    val scaleStable: Boolean = false,
    val scaleOverload: Boolean = false,
    val connected: Boolean = false,
    val statusText: String = "BLE desconectado"
)

@SuppressLint("MissingPermission")
class BleSensorClient(
    private val context: Context,
    private val onUpdate: (BleReading) -> Unit
) {
    companion object {
        const val TARGET_RIEGO = "ESP32-Riego-IoT"
        const val TARGET_BALANZA = "ESP32-Balanza-IoT"

        val ENV_SERVICE_UUID: UUID = UUID.fromString("0000181a-0000-1000-8000-00805f9b34fb")
        val TEMP_CHAR_UUID: UUID = UUID.fromString("00002a6e-0000-1000-8000-00805f9b34fb")
        val HUM_CHAR_UUID: UUID = UUID.fromString("00002a6f-0000-1000-8000-00805f9b34fb")
        val PRESSURE_CHAR_UUID: UUID = UUID.fromString("00002a6d-0000-1000-8000-00805f9b34fb")
        val ELEVATION_CHAR_UUID: UUID = UUID.fromString("00002a6c-0000-1000-8000-00805f9b34fb")
        val RELAY_CMD_CHAR_UUID: UUID = UUID.fromString("a0010002-fada-4e41-8000-00805f9b34fb")

        val WEIGHT_SERVICE_UUID: UUID = UUID.fromString("0000181d-0000-1000-8000-00805f9b34fb")
        val WEIGHT_CHAR_UUID: UUID = UUID.fromString("00002a9d-0000-1000-8000-00805f9b34fb")
        val SCALE_CMD_CHAR_UUID: UUID = UUID.fromString("a0010001-fada-4e41-8000-00805f9b34fb")
    }

    private val bluetoothManager =
        context.getSystemService(Context.BLUETOOTH_SERVICE) as BluetoothManager
    private val adapter: BluetoothAdapter? = bluetoothManager.adapter
    private val handler = Handler(Looper.getMainLooper())

    private var activeTarget: BleTarget = BleTarget.RIEGO
    private var gatt: BluetoothGatt? = null
    private var tempChar: BluetoothGattCharacteristic? = null
    private var humChar: BluetoothGattCharacteristic? = null
    private var pressChar: BluetoothGattCharacteristic? = null
    private var elevChar: BluetoothGattCharacteristic? = null
    private var relayCmdChar: BluetoothGattCharacteristic? = null
    private var weightChar: BluetoothGattCharacteristic? = null
    private var scaleCmdChar: BluetoothGattCharacteristic? = null

    private val readQueue = ArrayDeque<BluetoothGattCharacteristic>()
    private var refreshedOnce = false

    private var scanning = false
    private var isConnected = false
    private var currentTemp: Double? = null
    private var currentHum: Double? = null
    private var currentPressure: Double? = null
    private var currentAltitude: Double? = null
    private var currentIrrigationActive: Boolean? = null
    private var currentWeightG: Double? = null
    private var currentWeightKg: Double? = null
    private var currentStable: Boolean = false
    private var currentOverload: Boolean = false

    private fun targetDeviceName(): String =
        if (activeTarget == BleTarget.RIEGO) TARGET_RIEGO else TARGET_BALANZA

    private fun pollIntervalMs(): Long =
        if (activeTarget == BleTarget.RIEGO) 5000L else 2000L

    private fun snapshot(connected: Boolean, statusText: String): BleReading = BleReading(
        temperature = currentTemp,
        humidity = currentHum,
        pressureHpa = currentPressure,
        altitudeM = currentAltitude,
        irrigationActive = currentIrrigationActive,
        weightGrams = currentWeightG,
        weightKg = currentWeightKg,
        scaleStable = currentStable,
        scaleOverload = currentOverload,
        connected = connected,
        statusText = statusText
    )

    private fun refreshGattCache(g: BluetoothGatt): Boolean {
        return try {
            val method = g.javaClass.getMethod("refresh")
            (method.invoke(g) as? Boolean) ?: false
        } catch (_: Exception) {
            false
        }
    }

    private fun readNextQueuedCharacteristic(g: BluetoothGatt) {
        handler.postDelayed({
            if (gatt != g || !isConnected) return@postDelayed
            while (readQueue.isNotEmpty()) {
                val next = readQueue.removeFirst()
                val started = try {
                    g.readCharacteristic(next)
                } catch (_: Exception) {
                    false
                }
                if (started) return@postDelayed
            }
        }, 80L)
    }

    private val pollRunnable = object : Runnable {
        override fun run() {
            val g = gatt ?: return
            readQueue.clear()
            if (activeTarget == BleTarget.RIEGO) {
                readQueue.addAll(listOfNotNull(tempChar, humChar, pressChar, elevChar, relayCmdChar))
            } else {
                weightChar?.let { readQueue.add(it) }
            }
            readNextQueuedCharacteristic(g)
            handler.postDelayed(this, pollIntervalMs())
        }
    }

    private val scanCallback = object : ScanCallback() {
        override fun onScanResult(callbackType: Int, result: ScanResult) {
            if (!scanning) return
            val device = result.device
            val name = device.name ?: result.scanRecord?.deviceName
            val matches = if (activeTarget == BleTarget.BALANZA) {
                name == TARGET_BALANZA || name == TARGET_RIEGO
            } else {
                name == TARGET_RIEGO
            }
            if (matches) {
                val matchedName = name ?: targetDeviceName()
                stopScan()
                onUpdate(snapshot(false, "Conectando a $matchedName..."))
                gatt = device.connectGatt(context, false, gattCallback, BluetoothDevice.TRANSPORT_LE)
            }
        }

        override fun onScanFailed(errorCode: Int) {
            scanning = false
            onUpdate(snapshot(false, "Error escaneo BLE ($errorCode)"))
        }
    }

    private val gattCallback = object : BluetoothGattCallback() {
        override fun onConnectionStateChange(g: BluetoothGatt, status: Int, newState: Int) {
            if (newState == BluetoothProfile.STATE_CONNECTED) {
                isConnected = true
                refreshedOnce = false
                onUpdate(snapshot(true, "Conectado BLE · descubriendo..."))
                handler.postDelayed({
                    if (gatt == g && isConnected) {
                        g.discoverServices()
                    }
                }, 400L)
            } else if (newState == BluetoothProfile.STATE_DISCONNECTED) {
                isConnected = false
                handler.removeCallbacks(pollRunnable)
                readQueue.clear()
                clearChars()
                try {
                    g.close()
                } catch (_: Exception) {
                }
                if (gatt == g) {
                    gatt = null
                }
                val msg = if (status != 0) "BLE desconectado (código $status)" else "BLE desconectado"
                onUpdate(snapshot(false, msg))
            }
        }

        override fun onServicesDiscovered(g: BluetoothGatt, status: Int) {
            if (status != BluetoothGatt.GATT_SUCCESS) {
                onUpdate(snapshot(false, "Error servicios GATT ($status)"))
                return
            }
            val expected = targetDeviceName()
            if (activeTarget == BleTarget.RIEGO) {
                val service = g.getService(ENV_SERVICE_UUID)
                if (service == null) {
                    onUpdate(snapshot(true, "Servicio 0x181A no encontrado"))
                    return
                }
                tempChar = service.getCharacteristic(TEMP_CHAR_UUID)
                humChar = service.getCharacteristic(HUM_CHAR_UUID)
                pressChar = service.getCharacteristic(PRESSURE_CHAR_UUID)
                elevChar = service.getCharacteristic(ELEVATION_CHAR_UUID)
                relayCmdChar = service.getCharacteristic(RELAY_CMD_CHAR_UUID)

                // Avoid stale Android GATT cache missing newly added 0x2A6D/0x2A6C chars
                if (pressChar == null && !refreshedOnce) {
                    refreshedOnce = true
                    if (refreshGattCache(g)) {
                        handler.postDelayed({ g.discoverServices() }, 400L)
                        return
                    }
                }
                onUpdate(snapshot(true, "BLE conectado ($expected)"))
            } else {
                val service = g.getService(WEIGHT_SERVICE_UUID)
                if (service == null) {
                    onUpdate(snapshot(true, "Servicio 0x181D no encontrado"))
                    return
                }
                weightChar = service.getCharacteristic(WEIGHT_CHAR_UUID)
                scaleCmdChar = service.getCharacteristic(SCALE_CMD_CHAR_UUID)
                onUpdate(snapshot(true, "BLE conectado ($expected)"))
            }
            try {
                g.requestConnectionPriority(BluetoothGatt.CONNECTION_PRIORITY_BALANCED)
            } catch (_: Exception) {
            }
            handler.removeCallbacks(pollRunnable)
            handler.postDelayed(pollRunnable, 300L)
        }

        @Deprecated("Deprecated in API 33")
        override fun onCharacteristicRead(
            g: BluetoothGatt,
            characteristic: BluetoothGattCharacteristic,
            status: Int
        ) {
            if (status == BluetoothGatt.GATT_SUCCESS) {
                @Suppress("DEPRECATION")
                handleCharacteristicBytes(characteristic.uuid, characteristic.value)
            }
            readNextQueuedCharacteristic(g)
        }

        override fun onCharacteristicRead(
            g: BluetoothGatt,
            characteristic: BluetoothGattCharacteristic,
            value: ByteArray,
            status: Int
        ) {
            if (status == BluetoothGatt.GATT_SUCCESS) {
                handleCharacteristicBytes(characteristic.uuid, value)
            }
            readNextQueuedCharacteristic(g)
        }
    }

    private fun handleCharacteristicBytes(uuid: UUID, bytes: ByteArray?) {
        if (bytes == null || bytes.isEmpty()) return
        val expected = targetDeviceName()
        when (uuid) {
            TEMP_CHAR_UUID -> {
                if (bytes.size >= 2) {
                    val bb = ByteBuffer.wrap(bytes).order(ByteOrder.LITTLE_ENDIAN)
                    currentTemp = bb.short.toDouble() / 100.0
                    onUpdate(snapshot(true, "BLE en vivo ($expected)"))
                }
            }
            HUM_CHAR_UUID -> {
                if (bytes.size >= 2) {
                    val bb = ByteBuffer.wrap(bytes).order(ByteOrder.LITTLE_ENDIAN)
                    currentHum = (bb.short.toInt() and 0xFFFF).toDouble() / 100.0
                    onUpdate(snapshot(true, "BLE en vivo ($expected)"))
                }
            }
            PRESSURE_CHAR_UUID -> {
                if (bytes.size >= 4) {
                    val bb = ByteBuffer.wrap(bytes).order(ByteOrder.LITTLE_ENDIAN)
                    val tenthsPa = bb.int.toLong() and 0xFFFFFFFFL
                    currentPressure = tenthsPa.toDouble() / 1000.0
                    onUpdate(snapshot(true, "BLE en vivo ($expected)"))
                }
            }
            ELEVATION_CHAR_UUID -> {
                if (bytes.size >= 3) {
                    var raw = (bytes[0].toInt() and 0xFF) or
                        ((bytes[1].toInt() and 0xFF) shl 8) or
                        ((bytes[2].toInt() and 0xFF) shl 16)
                    if ((raw and 0x800000) != 0) raw -= 0x1000000
                    currentAltitude = raw.toDouble() / 100.0
                    onUpdate(snapshot(true, "BLE en vivo ($expected)"))
                }
            }
            RELAY_CMD_CHAR_UUID -> {
                currentIrrigationActive = bytes[0] != 0.toByte()
                onUpdate(snapshot(true, "BLE en vivo ($expected)"))
            }
            WEIGHT_CHAR_UUID -> {
                if (bytes.size >= 5) {
                    val bb = ByteBuffer.wrap(bytes).order(ByteOrder.LITTLE_ENDIAN)
                    val tenthsG = bb.int
                    val flags = bb.get().toInt() and 0xFF
                    currentWeightG = tenthsG.toDouble() / 10.0
                    currentWeightKg = currentWeightG?.div(1000.0)
                    currentStable = (flags and 0x01) != 0
                    currentOverload = (flags and 0x02) != 0
                    onUpdate(snapshot(true, "BLE en vivo ($expected)"))
                }
            }
        }
    }

    fun start(target: BleTarget = BleTarget.RIEGO) {
        activeTarget = target
        val expected = targetDeviceName()
        val a = adapter
        if (a == null || !a.isEnabled) {
            onUpdate(snapshot(false, "Activa el Bluetooth del teléfono"))
            return
        }
        val scanner = a.bluetoothLeScanner
        if (scanner == null) {
            onUpdate(snapshot(false, "Escáner BLE no disponible"))
            return
        }
        disconnect()
        scanning = true
        onUpdate(snapshot(false, "Buscando $expected..."))
        scanner.startScan(scanCallback)
        handler.postDelayed({
            if (scanning) {
                stopScan()
                onUpdate(snapshot(false, "No se encontró $expected"))
            }
        }, 12_000L)
    }

    fun writeCommand(command: String): Boolean {
        val g = gatt ?: return false
        if (!isConnected) return false
        val targetChar = if (activeTarget == BleTarget.RIEGO) relayCmdChar else scaleCmdChar
        if (targetChar == null) return false
        val payload = command.toByteArray(Charsets.UTF_8)
        return try {
            if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.TIRAMISU) {
                val writeType = if ((targetChar.properties and BluetoothGattCharacteristic.PROPERTY_WRITE_NO_RESPONSE) != 0) {
                    BluetoothGattCharacteristic.WRITE_TYPE_NO_RESPONSE
                } else {
                    BluetoothGattCharacteristic.WRITE_TYPE_DEFAULT
                }
                g.writeCharacteristic(targetChar, payload, writeType) == BluetoothStatusCodes.SUCCESS
            } else {
                @Suppress("DEPRECATION")
                targetChar.value = payload
                @Suppress("DEPRECATION")
                g.writeCharacteristic(targetChar)
            }
        } catch (_: Exception) {
            false
        }
    }

    private fun stopScan() {
        if (!scanning) return
        scanning = false
        try {
            adapter?.bluetoothLeScanner?.stopScan(scanCallback)
        } catch (_: Exception) {
        }
    }

    private fun clearChars() {
        tempChar = null
        humChar = null
        pressChar = null
        elevChar = null
        relayCmdChar = null
        weightChar = null
        scaleCmdChar = null
    }

    fun disconnect() {
        stopScan()
        isConnected = false
        handler.removeCallbacks(pollRunnable)
        readQueue.clear()
        try {
            gatt?.disconnect()
            gatt?.close()
        } catch (_: Exception) {
        }
        gatt = null
        clearChars()
    }
}
