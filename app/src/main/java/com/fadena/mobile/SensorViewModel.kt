package com.fadena.mobile

import android.app.Application
import androidx.lifecycle.AndroidViewModel
import androidx.lifecycle.viewModelScope
import kotlinx.coroutines.Job
import kotlinx.coroutines.delay
import kotlinx.coroutines.flow.MutableStateFlow
import kotlinx.coroutines.flow.StateFlow
import kotlinx.coroutines.flow.asStateFlow
import kotlinx.coroutines.flow.update
import kotlinx.coroutines.isActive
import kotlinx.coroutines.launch

enum class ConnectionMode { WIFI, BLUETOOTH }
enum class AppView { RIEGO, PESO }

data class SensorUiState(
    val activeView: AppView = AppView.RIEGO,
    val mode: ConnectionMode = ConnectionMode.WIFI,
    val serverUrl: String = "http://192.168.0.86:8000",
    val temperature: Double? = null,
    val humidity: Double? = null,
    val pressureHpa: Double? = null,
    val altitudeM: Double? = null,
    val baroSensor: String? = null,
    val vpdKpa: Double? = null,
    val irrigationActive: Boolean = false,
    val locationName: String = "--",
    val reasoning: String = "",
    val weightGrams: Double? = null,
    val weightKg: Double? = null,
    val scaleStable: Boolean = false,
    val scaleOverload: Boolean = false,
    val scaleRaw: Long? = null,
    val scaleFactor: Double? = null,
    val scaleMaxCapacityG: Double = 5000.0,
    val calibrationGramsInput: String = "1000",
    val connected: Boolean = false,
    val statusText: String = "Iniciando...",
    val actionMessage: String = ""
)

class SensorViewModel(application: Application) : AndroidViewModel(application) {
    private val _uiState = MutableStateFlow(SensorUiState())
    val uiState: StateFlow<SensorUiState> = _uiState.asStateFlow()

    private val bleClient = BleSensorClient(application.applicationContext) { reading ->
        if (_uiState.value.mode == ConnectionMode.BLUETOOTH) {
            _uiState.update {
                it.copy(
                    temperature = reading.temperature ?: it.temperature,
                    humidity = reading.humidity ?: it.humidity,
                    pressureHpa = reading.pressureHpa ?: it.pressureHpa,
                    altitudeM = reading.altitudeM ?: it.altitudeM,
                    irrigationActive = reading.irrigationActive ?: it.irrigationActive,
                    weightGrams = reading.weightGrams ?: it.weightGrams,
                    weightKg = reading.weightKg ?: it.weightKg,
                    scaleStable = reading.scaleStable,
                    scaleOverload = reading.scaleOverload,
                    connected = reading.connected,
                    statusText = reading.statusText
                )
            }
        }
    }

    private var wifiJob: Job? = null

    init {
        startWifiPolling()
    }

    fun toggleView() {
        val next = if (_uiState.value.activeView == AppView.RIEGO) AppView.PESO else AppView.RIEGO
        setView(next)
    }

    fun setView(view: AppView) {
        if (_uiState.value.activeView == view) return
        _uiState.update { it.copy(activeView = view, actionMessage = "") }
        if (_uiState.value.mode == ConnectionMode.BLUETOOTH) {
            bleClient.disconnect()
            val targetName = if (view == AppView.RIEGO) BleSensorClient.TARGET_RIEGO else BleSensorClient.TARGET_BALANZA
            _uiState.update {
                it.copy(
                    connected = false,
                    statusText = "Listo para conectar por BLE a $targetName"
                )
            }
        } else {
            startWifiPolling()
        }
    }

    fun setMode(mode: ConnectionMode) {
        if (_uiState.value.mode == mode) return
        _uiState.update { it.copy(mode = mode, connected = false, actionMessage = "") }
        if (mode == ConnectionMode.WIFI) {
            bleClient.disconnect()
            startWifiPolling()
        } else {
            wifiJob?.cancel()
            val targetName = if (_uiState.value.activeView == AppView.RIEGO) {
                BleSensorClient.TARGET_RIEGO
            } else {
                BleSensorClient.TARGET_BALANZA
            }
            _uiState.update { it.copy(statusText = "Listo para conectar por BLE a $targetName") }
        }
    }

    fun updateServerUrl(url: String) {
        _uiState.update { it.copy(serverUrl = url) }
    }

    fun updateCalibrationGrams(value: String) {
        _uiState.update { it.copy(calibrationGramsInput = value) }
    }

    fun startBleScan() {
        val target = if (_uiState.value.activeView == AppView.RIEGO) BleTarget.RIEGO else BleTarget.BALANZA
        bleClient.start(target)
    }

    fun stopBle() {
        bleClient.disconnect()
        _uiState.update { it.copy(connected = false, statusText = "BLE desconectado") }
    }

    fun refreshWifiNow() {
        if (_uiState.value.mode == ConnectionMode.WIFI) {
            startWifiPolling()
        }
    }

    fun sendIrrigationCommand(command: String) {
        if (_uiState.value.mode == ConnectionMode.BLUETOOTH) {
            val ok = bleClient.writeCommand(command)
            _uiState.update {
                it.copy(
                    irrigationActive = if (ok) command == "regar" else it.irrigationActive,
                    actionMessage = if (ok) "✓ Comando BLE '$command' enviado" else "✗ Conecta al ESP32 de riego por BLE primero"
                )
            }
            return
        }
        viewModelScope.launch {
            val (ok, msg) = WifiSensorClient.sendCommand(_uiState.value.serverUrl, command)
            _uiState.update { it.copy(actionMessage = if (ok) "✓ $msg" else "✗ $msg") }
            if (ok) {
                val res = WifiSensorClient.fetchStatus(_uiState.value.serverUrl)
                if (res.ok) applyWifiResult(res)
            }
        }
    }

    fun sendTare() {
        sendScaleCommand("tare")
    }

    fun sendCalibrate() {
        val grams = _uiState.value.calibrationGramsInput.trim().replace(",", ".").toDoubleOrNull()
        if (grams == null || grams <= 0.0) {
            _uiState.update { it.copy(actionMessage = "✗ Ingresa un peso patrón válido en gramos (> 0)") }
            return
        }
        val formatted = if (grams % 1.0 == 0.0) grams.toInt().toString() else grams.toString()
        sendScaleCommand("cal:$formatted")
    }

    fun sendScaleCommand(command: String) {
        if (_uiState.value.mode == ConnectionMode.BLUETOOTH) {
            val ok = bleClient.writeCommand(command)
            _uiState.update {
                it.copy(
                    actionMessage = if (ok) {
                        "✓ Comando BLE '$command' enviado a balanza"
                    } else {
                        "✗ Conecta a ${BleSensorClient.TARGET_BALANZA} por BLE primero"
                    }
                )
            }
            return
        }
        viewModelScope.launch {
            val (ok, msg) = WifiSensorClient.sendScaleCommand(_uiState.value.serverUrl, command)
            _uiState.update { it.copy(actionMessage = if (ok) "✓ $msg" else "✗ $msg") }
            if (ok) {
                val res = WifiSensorClient.fetchScaleStatus(_uiState.value.serverUrl)
                if (res.ok) applyScaleResult(res)
            }
        }
    }

    private fun startWifiPolling() {
        wifiJob?.cancel()
        wifiJob = viewModelScope.launch {
            while (isActive && _uiState.value.mode == ConnectionMode.WIFI) {
                if (_uiState.value.activeView == AppView.RIEGO) {
                    val res = WifiSensorClient.fetchStatus(_uiState.value.serverUrl)
                    applyWifiResult(res)
                    delay(4000L)
                } else {
                    val res = WifiSensorClient.fetchScaleStatus(_uiState.value.serverUrl)
                    applyScaleResult(res)
                    delay(2000L)
                }
            }
        }
    }

    private fun applyWifiResult(res: WifiStatusResult) {
        _uiState.update {
            it.copy(
                temperature = res.temperature ?: it.temperature,
                humidity = res.humidity ?: it.humidity,
                pressureHpa = res.pressureHpa ?: it.pressureHpa,
                altitudeM = res.altitudeM ?: it.altitudeM,
                baroSensor = res.baroSensor ?: it.baroSensor,
                vpdKpa = res.vpdKpa ?: it.vpdKpa,
                irrigationActive = res.irrigationActive,
                locationName = res.locationName,
                reasoning = res.reasoning.ifBlank { it.reasoning },
                weightGrams = res.scale?.weightGrams ?: it.weightGrams,
                weightKg = res.scale?.weightKg ?: it.weightKg,
                scaleStable = res.scale?.stable ?: it.scaleStable,
                scaleOverload = res.scale?.overload ?: it.scaleOverload,
                scaleRaw = res.scale?.raw ?: it.scaleRaw,
                scaleFactor = res.scale?.scaleFactor ?: it.scaleFactor,
                scaleMaxCapacityG = res.scale?.maxCapacityG ?: it.scaleMaxCapacityG,
                connected = res.ok,
                statusText = res.statusText
            )
        }
    }

    private fun applyScaleResult(res: WifiScaleResult) {
        _uiState.update {
            it.copy(
                weightGrams = res.weightGrams ?: it.weightGrams,
                weightKg = res.weightKg ?: it.weightKg,
                scaleStable = res.stable,
                scaleOverload = res.overload,
                scaleRaw = res.raw ?: it.scaleRaw,
                scaleFactor = res.scaleFactor ?: it.scaleFactor,
                scaleMaxCapacityG = res.maxCapacityG,
                connected = res.ok,
                statusText = res.statusText
            )
        }
    }

    override fun onCleared() {
        super.onCleared()
        wifiJob?.cancel()
        bleClient.disconnect()
    }
}
