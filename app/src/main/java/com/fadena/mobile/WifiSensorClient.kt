package com.fadena.mobile

import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.withContext
import org.json.JSONObject
import java.io.BufferedReader
import java.io.InputStreamReader
import java.io.OutputStreamWriter
import java.net.HttpURLConnection
import java.net.URL

data class WifiScaleResult(
    val ok: Boolean,
    val weightGrams: Double? = null,
    val weightKg: Double? = null,
    val stable: Boolean = false,
    val overload: Boolean = false,
    val raw: Long? = null,
    val scaleFactor: Double? = null,
    val maxCapacityG: Double = 5000.0,
    val mqttConnected: Boolean = false,
    val statusText: String = ""
)

data class WifiStatusResult(
    val ok: Boolean,
    val temperature: Double? = null,
    val humidity: Double? = null,
    val pressureHpa: Double? = null,
    val altitudeM: Double? = null,
    val baroSensor: String? = null,
    val vpdKpa: Double? = null,
    val irrigationActive: Boolean = false,
    val locationName: String = "--",
    val reasoning: String = "",
    val mqttConnected: Boolean = false,
    val statusText: String = "",
    val scale: WifiScaleResult? = null
)

object WifiSensorClient {
    private fun parseScaleJson(scaleObj: JSONObject?, mqttOk: Boolean, statusText: String): WifiScaleResult? {
        if (scaleObj == null) return null
        val weightG = if (!scaleObj.isNull("weight_g")) scaleObj.optDouble("weight_g") else null
        val weightKg = if (!scaleObj.isNull("weight_kg")) {
            scaleObj.optDouble("weight_kg")
        } else {
            weightG?.let { it / 1000.0 }
        }
        val raw = if (!scaleObj.isNull("raw")) scaleObj.optLong("raw") else null
        val factor = if (!scaleObj.isNull("scale_factor")) scaleObj.optDouble("scale_factor") else null
        val maxCap = if (!scaleObj.isNull("max_capacity_g")) scaleObj.optDouble("max_capacity_g", 5000.0) else 5000.0
        val stable = scaleObj.optBoolean("stable", false)
        val overload = scaleObj.optBoolean("overload", weightG != null && weightG > maxCap)

        return WifiScaleResult(
            ok = true,
            weightGrams = weightG,
            weightKg = weightKg,
            stable = stable,
            overload = overload,
            raw = raw,
            scaleFactor = factor,
            maxCapacityG = maxCap,
            mqttConnected = mqttOk,
            statusText = statusText
        )
    }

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
            val pressure = if (sensor != null && !sensor.isNull("pressure_hpa")) sensor.optDouble("pressure_hpa") else null
            val altitude = if (sensor != null && !sensor.isNull("altitude_m")) sensor.optDouble("altitude_m") else null
            val baroSensor = if (sensor != null && !sensor.isNull("baro_sensor")) {
                sensor.optString("baro_sensor", "").ifBlank { null }
            } else {
                null
            }
            val vpd = if (sensor != null && !sensor.isNull("vpd_kpa")) sensor.optDouble("vpd_kpa") else null
            val active = sensor?.optBoolean("irrigation_active", false) ?: false
            val locName = loc?.optString("name", "--") ?: "--"
            val reasoning = orch?.optString("reasoning", "") ?: ""
            val mqttOk = mqtt?.optBoolean("connected", false) ?: false
            val statusStr = if (mqttOk) "Wi-Fi conectado · MQTT OK" else "Wi-Fi conectado · MQTT offline"

            val scaleObj = json.optJSONObject("scale")
            val scaleParsed = parseScaleJson(scaleObj, mqttOk, statusStr)

            WifiStatusResult(
                ok = true,
                temperature = temp,
                humidity = hum,
                pressureHpa = pressure,
                altitudeM = altitude,
                baroSensor = baroSensor,
                vpdKpa = vpd,
                irrigationActive = active,
                locationName = locName,
                reasoning = reasoning,
                mqttConnected = mqttOk,
                statusText = statusStr,
                scale = scaleParsed
            )
        } catch (e: Exception) {
            WifiStatusResult(ok = false, statusText = "Error Wi-Fi: ${e.message ?: "sin conexión"}")
        }
    }

    suspend fun fetchScaleStatus(baseUrl: String): WifiScaleResult = withContext(Dispatchers.IO) {
        val clean = baseUrl.trim().trimEnd('/')
        try {
            val conn = (URL("$clean/api/scale/status").openConnection() as HttpURLConnection).apply {
                requestMethod = "GET"
                connectTimeout = 4000
                readTimeout = 4000
            }
            val code = conn.responseCode
            if (code == 404) {
                val fallback = fetchStatus(clean)
                if (fallback.scale != null) {
                    return@withContext fallback.scale
                }
                return@withContext WifiScaleResult(
                    ok = fallback.ok,
                    mqttConnected = fallback.mqttConnected,
                    statusText = if (fallback.ok) {
                        "Backend conectado (sin endpoint /api/scale/status; usa BLE para lectura directa)"
                    } else {
                        fallback.statusText
                    }
                )
            }
            if (code !in 200..299) {
                return@withContext WifiScaleResult(ok = false, statusText = "HTTP $code desde $clean/api/scale/status")
            }
            val body = BufferedReader(InputStreamReader(conn.inputStream)).use { it.readText() }
            val json = JSONObject(body)
            val scaleObj = json.optJSONObject("scale") ?: json
            val mqttOk = json.optJSONObject("mqtt")?.optBoolean("connected", true) ?: true
            val statusStr = if (mqttOk) "Balanza Wi-Fi conectada · MQTT OK" else "Balanza Wi-Fi · MQTT offline"
            parseScaleJson(scaleObj, mqttOk, statusStr)
                ?: WifiScaleResult(ok = true, mqttConnected = mqttOk, statusText = statusStr)
        } catch (e: Exception) {
            WifiScaleResult(ok = false, statusText = "Error Wi-Fi balanza: ${e.message ?: "sin conexión"}")
        }
    }

    suspend fun sendCommand(baseUrl: String, command: String): Pair<Boolean, String> =
        postCommand(baseUrl, "/api/command", command)

    suspend fun sendScaleCommand(baseUrl: String, command: String): Pair<Boolean, String> =
        postCommand(baseUrl, "/api/scale/command", command)

    private suspend fun postCommand(baseUrl: String, path: String, command: String): Pair<Boolean, String> =
        withContext(Dispatchers.IO) {
            val clean = baseUrl.trim().trimEnd('/')
            try {
                val conn = (URL("$clean$path").openConnection() as HttpURLConnection).apply {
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
                ok to if (ok) "Comando '$command' enviado" else "Error HTTP $code en $path"
            } catch (e: Exception) {
                false to "Error al enviar '$command': ${e.message}"
            }
        }
}
