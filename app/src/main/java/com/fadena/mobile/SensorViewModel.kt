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

data class SensorUiState(
    val mode: ConnectionMode = ConnectionMode.WIFI,
    val serverUrl: String = "http://192.168.0.86:8000",
    val temperature: Double? = null,
    val humidity: Double? = null,
    val vpdKpa: Double? = null,
    val irrigationActive: Boolean = false,
    val locationName: String = "--",
    val reasoning: String = "",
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

    fun setMode(mode: ConnectionMode) {
        if (_uiState.value.mode == mode) return
        _uiState.update { it.copy(mode = mode, connected = false, actionMessage = "") }
        if (mode == ConnectionMode.WIFI) {
            bleClient.disconnect()
            startWifiPolling()
        } else {
            wifiJob?.cancel()
            _uiState.update { it.copy(statusText = "Listo para conectar por BLE") }
        }
    }

    fun updateServerUrl(url: String) {
        _uiState.update { it.copy(serverUrl = url) }
    }

    fun startBleScan() {
        bleClient.start()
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
        viewModelScope.launch {
            val (ok, msg) = WifiSensorClient.sendCommand(_uiState.value.serverUrl, command)
            _uiState.update { it.copy(actionMessage = if (ok) "✓ $msg" else "✗ $msg") }
            if (ok) {
                val res = WifiSensorClient.fetchStatus(_uiState.value.serverUrl)
                if (res.ok) applyWifiResult(res)
            }
        }
    }

    private fun startWifiPolling() {
        wifiJob?.cancel()
        wifiJob = viewModelScope.launch {
            while (isActive && _uiState.value.mode == ConnectionMode.WIFI) {
                val res = WifiSensorClient.fetchStatus(_uiState.value.serverUrl)
                applyWifiResult(res)
                delay(4000L)
            }
        }
    }

    private fun applyWifiResult(res: WifiStatusResult) {
        _uiState.update {
            it.copy(
                temperature = res.temperature ?: it.temperature,
                humidity = res.humidity ?: it.humidity,
                vpdKpa = res.vpdKpa ?: it.vpdKpa,
                irrigationActive = res.irrigationActive,
                locationName = res.locationName,
                reasoning = res.reasoning.ifBlank { it.reasoning },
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
