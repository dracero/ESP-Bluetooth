package com.fadena.mobile

import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.withContext
import org.json.JSONObject
import java.io.BufferedReader
import java.io.InputStreamReader
import java.io.OutputStreamWriter
import java.net.HttpURLConnection
import java.net.URL

data class WifiStatusResult(
    val ok: Boolean,
    val temperature: Double? = null,
    val humidity: Double? = null,
    val vpdKpa: Double? = null,
    val irrigationActive: Boolean = false,
    val locationName: String = "--",
    val reasoning: String = "",
    val mqttConnected: Boolean = false,
    val statusText: String = ""
)

object WifiSensorClient {
    suspend fun fetchStatus(baseUrl: String): WifiStatusResult = withContext(Dispatchers.IO) {
        val clean = baseUrl.trim().trimEnd('/')
        try {
            val conn = (URL("$clean/api/status").openConnection() as HttpURLConnection).apply {
                requestMethod = "GET"
                connectTimeout = 4000
                readTimeout = 4000
            }
            val code = conn.responseCode
            if (code !in 200..299) {
                return@withContext WifiStatusResult(ok = false, statusText = "HTTP $code desde $clean")
            }
            val body = BufferedReader(InputStreamReader(conn.inputStream)).use { it.readText() }
            val json = JSONObject(body)
            val sensor = json.optJSONObject("sensor")
            val mqtt = json.optJSONObject("mqtt")
            val loc = json.optJSONObject("location")
            val lastPipe = json.optJSONObject("last_pipeline")
            val orch = lastPipe?.optJSONObject("orchestrator")

            val temp = if (sensor != null && !sensor.isNull("temperature")) sensor.optDouble("temperature") else null
            val hum = if (sensor != null && !sensor.isNull("humidity")) sensor.optDouble("humidity") else null
            val vpd = if (sensor != null && !sensor.isNull("vpd_kpa")) sensor.optDouble("vpd_kpa") else null
            val active = sensor?.optBoolean("irrigation_active", false) ?: false
            val locName = loc?.optString("name", "--") ?: "--"
            val reasoning = orch?.optString("reasoning", "") ?: ""
            val mqttOk = mqtt?.optBoolean("connected", false) ?: false

            WifiStatusResult(
                ok = true,
                temperature = temp,
                humidity = hum,
                vpdKpa = vpd,
                irrigationActive = active,
                locationName = locName,
                reasoning = reasoning,
                mqttConnected = mqttOk,
                statusText = if (mqttOk) "Wi-Fi conectado · MQTT OK" else "Wi-Fi conectado · MQTT offline"
            )
        } catch (e: Exception) {
            WifiStatusResult(ok = false, statusText = "Error Wi-Fi: ${e.message ?: "sin conexión"}")
        }
    }

    suspend fun sendCommand(baseUrl: String, command: String): Pair<Boolean, String> = withContext(Dispatchers.IO) {
        val clean = baseUrl.trim().trimEnd('/')
        try {
            val conn = (URL("$clean/api/command").openConnection() as HttpURLConnection).apply {
                requestMethod = "POST"
                setRequestProperty("Content-Type", "application/json")
                doOutput = true
                connectTimeout = 5000
                readTimeout = 5000
            }
            OutputStreamWriter(conn.outputStream).use {
                it.write(JSONObject().put("command", command).toString())
            }
            val code = conn.responseCode
            val ok = code in 200..299
            ok to if (ok) "Comando '$command' enviado" else "Error HTTP $code"
        } catch (e: Exception) {
            false to "Error al enviar '$command': ${e.message}"
        }
    }
}
