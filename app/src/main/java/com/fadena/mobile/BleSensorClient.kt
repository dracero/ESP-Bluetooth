package com.fadena.mobile

import android.annotation.SuppressLint
import android.bluetooth.*
import android.bluetooth.le.ScanCallback
import android.bluetooth.le.ScanResult
import android.content.Context
import android.os.Handler
import android.os.Looper
import java.nio.ByteBuffer
import java.nio.ByteOrder
import java.util.UUID

data class BleReading(
    val temperature: Double? = null,
    val humidity: Double? = null,
    val connected: Boolean = false,
    val statusText: String = "BLE desconectado"
)

@SuppressLint("MissingPermission")
class BleSensorClient(
    private val context: Context,
    private val onUpdate: (BleReading) -> Unit
) {
    companion object {
        const val TARGET_NAME = "ESP32-Riego-IoT"
        val ENV_SERVICE_UUID: UUID = UUID.fromString("0000181a-0000-1000-8000-00805f9b34fb")
        val TEMP_CHAR_UUID: UUID = UUID.fromString("00002a6e-0000-1000-8000-00805f9b34fb")
        val HUM_CHAR_UUID: UUID = UUID.fromString("00002a6f-0000-1000-8000-00805f9b34fb")
    }

    private val bluetoothManager =
        context.getSystemService(Context.BLUETOOTH_SERVICE) as BluetoothManager
    private val adapter: BluetoothAdapter? = bluetoothManager.adapter
    private val handler = Handler(Looper.getMainLooper())

    private var gatt: BluetoothGatt? = null
    private var tempChar: BluetoothGattCharacteristic? = null
    private var humChar: BluetoothGattCharacteristic? = null
    private var scanning = false
    private var currentTemp: Double? = null
    private var currentHum: Double? = null

    private val pollRunnable = object : Runnable {
        override fun run() {
            val g = gatt ?: return
            val tc = tempChar
            if (tc != null) {
                g.readCharacteristic(tc)
            }
            handler.postDelayed(this, 5000L)
        }
    }

    private val scanCallback = object : ScanCallback() {
        override fun onScanResult(callbackType: Int, result: ScanResult) {
            val device = result.device
            val name = device.name ?: result.scanRecord?.deviceName
            if (name == TARGET_NAME) {
                stopScan()
                onUpdate(BleReading(currentTemp, currentHum, false, "Conectando a $TARGET_NAME..."))
                gatt = device.connectGatt(context, false, gattCallback, BluetoothDevice.TRANSPORT_LE)
            }
        }

        override fun onScanFailed(errorCode: Int) {
            scanning = false
            onUpdate(BleReading(currentTemp, currentHum, false, "Error escaneo BLE ($errorCode)"))
        }
    }

    private val gattCallback = object : BluetoothGattCallback() {
        override fun onConnectionStateChange(g: BluetoothGatt, status: Int, newState: Int) {
            if (newState == BluetoothProfile.STATE_CONNECTED) {
                onUpdate(BleReading(currentTemp, currentHum, true, "Conectado BLE · descubriendo..."))
                g.discoverServices()
            } else if (newState == BluetoothProfile.STATE_DISCONNECTED) {
                handler.removeCallbacks(pollRunnable)
                tempChar = null
                humChar = null
                try {
                    g.close()
                } catch (_: Exception) {
                }
                if (gatt == g) {
                    gatt = null
                }
                onUpdate(BleReading(currentTemp, currentHum, false, "BLE desconectado"))
            }
        }

        override fun onServicesDiscovered(g: BluetoothGatt, status: Int) {
            if (status != BluetoothGatt.GATT_SUCCESS) {
                onUpdate(BleReading(currentTemp, currentHum, false, "Error servicios GATT ($status)"))
                return
            }
            val service = g.getService(ENV_SERVICE_UUID)
            if (service == null) {
                onUpdate(BleReading(currentTemp, currentHum, true, "Servicio 0x181A no encontrado"))
                return
            }
            tempChar = service.getCharacteristic(TEMP_CHAR_UUID)
            humChar = service.getCharacteristic(HUM_CHAR_UUID)
            onUpdate(BleReading(currentTemp, currentHum, true, "BLE conectado ($TARGET_NAME)"))
            handler.removeCallbacks(pollRunnable)
            handler.post(pollRunnable)
        }

        @Deprecated("Deprecated in API 33")
        override fun onCharacteristicRead(
            g: BluetoothGatt,
            characteristic: BluetoothGattCharacteristic,
            status: Int
        ) {
            if (status == BluetoothGatt.GATT_SUCCESS) {
                handleCharacteristicBytes(g, characteristic.uuid, characteristic.value)
            }
        }

        override fun onCharacteristicRead(
            g: BluetoothGatt,
            characteristic: BluetoothGattCharacteristic,
            value: ByteArray,
            status: Int
        ) {
            if (status == BluetoothGatt.GATT_SUCCESS) {
                handleCharacteristicBytes(g, characteristic.uuid, value)
            }
        }
    }

    private fun handleCharacteristicBytes(g: BluetoothGatt, uuid: UUID, bytes: ByteArray?) {
        if (bytes == null || bytes.size < 2) return
        val bb = ByteBuffer.wrap(bytes).order(ByteOrder.LITTLE_ENDIAN)
        when (uuid) {
            TEMP_CHAR_UUID -> {
                currentTemp = bb.short.toDouble() / 100.0
                onUpdate(BleReading(currentTemp, currentHum, true, "BLE en vivo ($TARGET_NAME)"))
                // Chain-read humidity immediately after temperature
                humChar?.let { g.readCharacteristic(it) }
            }
            HUM_CHAR_UUID -> {
                currentHum = (bb.short.toInt() and 0xFFFF).toDouble() / 100.0
                onUpdate(BleReading(currentTemp, currentHum, true, "BLE en vivo ($TARGET_NAME)"))
            }
        }
    }

    fun start() {
        val a = adapter
        if (a == null || !a.isEnabled) {
            onUpdate(BleReading(statusText = "Activa el Bluetooth del teléfono"))
            return
        }
        val scanner = a.bluetoothLeScanner
        if (scanner == null) {
            onUpdate(BleReading(statusText = "Escáner BLE no disponible"))
            return
        }
        disconnect()
        scanning = true
        onUpdate(BleReading(currentTemp, currentHum, false, "Buscando $TARGET_NAME..."))
        scanner.startScan(scanCallback)
        handler.postDelayed({
            if (scanning) {
                stopScan()
                onUpdate(BleReading(currentTemp, currentHum, false, "No se encontró $TARGET_NAME"))
            }
        }, 12_000L)
    }

    private fun stopScan() {
        if (!scanning) return
        scanning = false
        try {
            adapter?.bluetoothLeScanner?.stopScan(scanCallback)
        } catch (_: Exception) {
        }
    }

    fun disconnect() {
        stopScan()
        handler.removeCallbacks(pollRunnable)
        try {
            gatt?.disconnect()
            gatt?.close()
        } catch (_: Exception) {
        }
        gatt = null
        tempChar = null
        humChar = null
    }
}
