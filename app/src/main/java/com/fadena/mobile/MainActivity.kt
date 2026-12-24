package com.fadena.mobile

import android.Manifest
import android.os.Build
import android.os.Bundle
import androidx.activity.ComponentActivity
import androidx.activity.compose.rememberLauncherForActivityResult
import androidx.activity.compose.setContent
import androidx.activity.result.contract.ActivityResultContracts
import androidx.compose.foundation.background
import androidx.compose.foundation.layout.*
import androidx.compose.foundation.rememberScrollState
import androidx.compose.foundation.shape.RoundedCornerShape
import androidx.compose.foundation.text.KeyboardOptions
import androidx.compose.foundation.verticalScroll
import androidx.compose.material3.*
import androidx.compose.runtime.*
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.draw.clip
import androidx.compose.ui.graphics.Color
import androidx.compose.ui.text.font.FontWeight
import androidx.compose.ui.text.input.KeyboardType
import androidx.compose.ui.unit.dp
import androidx.compose.ui.unit.sp
import androidx.lifecycle.viewmodel.compose.viewModel

private val BgDark = Color(0xFF070B14)
private val CardDark = Color(0xFF0F172A)
private val CardBorder = Color(0xFF24324D)
private val TextMain = Color(0xFFF1F5F9)
private val TextMuted = Color(0xFF94A3B8)
private val RoseAccent = Color(0xFFFB7185)
private val CyanAccent = Color(0xFF38BDF8)
private val EmeraldAccent = Color(0xFF34D399)
private val AmberAccent = Color(0xFFFBBF24)

class MainActivity : ComponentActivity() {
    override fun onCreate(savedInstanceState: Bundle?) {
        super.onCreate(savedInstanceState)
        setContent {
            MaterialTheme(
                colorScheme = darkColorScheme(
                    background = BgDark,
                    surface = CardDark,
                    primary = CyanAccent,
                    onBackground = TextMain,
                    onSurface = TextMain
                )
            ) {
                MobileFadenaScreen()
            }
        }
    }
}

@Composable
fun MobileFadenaScreen(vm: SensorViewModel = viewModel()) {
    val state by vm.uiState.collectAsState()

    val blePermissions = remember {
        if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.S) {
            arrayOf(
                Manifest.permission.BLUETOOTH_SCAN,
                Manifest.permission.BLUETOOTH_CONNECT
            )
        } else {
            arrayOf(
                Manifest.permission.ACCESS_FINE_LOCATION,
                Manifest.permission.BLUETOOTH,
                Manifest.permission.BLUETOOTH_ADMIN
            )
        }
    }

    val permLauncher = rememberLauncherForActivityResult(
        ActivityResultContracts.RequestMultiplePermissions()
    ) { grants ->
        if (grants.values.all { it }) {
            vm.startBleScan()
        }
    }

    Column(
        modifier = Modifier
            .fillMaxSize()
            .background(BgDark)
            .verticalScroll(rememberScrollState())
            .padding(horizontal = 16.dp, vertical = 20.dp),
        verticalArrangement = Arrangement.spacedBy(14.dp)
    ) {
        // Header
        Row(
            modifier = Modifier.fillMaxWidth(),
            horizontalArrangement = Arrangement.SpaceBetween,
            verticalAlignment = Alignment.CenterVertically
        ) {
            Column {
                Text(
                    text = "Mobile FADENA",
                    fontSize = 22.sp,
                    fontWeight = FontWeight.Bold,
                    color = TextMain
                )
                Text(
                    text = if (state.activeView == AppView.RIEGO) {
                        "Vista actual: Riego + Relé 5V"
                    } else {
                        "Vista actual: Balanza HX711 (5 kg)"
                    },
                    fontSize = 12.sp,
                    color = CyanAccent
                )
            }
            Surface(
                color = CardDark,
                shape = RoundedCornerShape(999.dp),
                border = ButtonDefaults.outlinedButtonBorder(enabled = true)
            ) {
                Text(
                    text = if (state.connected) "● En línea" else "○ Offline",
                    color = if (state.connected) EmeraldAccent else RoseAccent,
                    fontSize = 12.sp,
                    fontWeight = FontWeight.SemiBold,
                    modifier = Modifier.padding(horizontal = 12.dp, vertical = 6.dp)
                )
            }
        }

        // Direct toggle button between Riego and Peso views
        Button(
            onClick = { vm.toggleView() },
            colors = ButtonDefaults.buttonColors(
                containerColor = if (state.activeView == AppView.RIEGO) CyanAccent else EmeraldAccent,
                contentColor = BgDark
            ),
            shape = RoundedCornerShape(14.dp),
            modifier = Modifier.fillMaxWidth()
        ) {
            Text(
                text = if (state.activeView == AppView.RIEGO) {
                    "⚖️ Cambiar a Vista de Peso (Balanza 5 kg)"
                } else {
                    "🌱 Cambiar a Vista de Riego"
                },
                fontWeight = FontWeight.Bold,
                fontSize = 14.sp,
                modifier = Modifier.padding(vertical = 4.dp)
            )
        }

        Text(text = state.statusText, color = TextMuted, fontSize = 13.sp)

        // Mode selector (WiFi / Bluetooth BLE)
        Row(
            modifier = Modifier.fillMaxWidth(),
            horizontalArrangement = Arrangement.spacedBy(10.dp)
        ) {
            ModeButton(
                label = "Wi-Fi (Backend)",
                selected = state.mode == ConnectionMode.WIFI,
                modifier = Modifier.weight(1f),
                onClick = { vm.setMode(ConnectionMode.WIFI) }
            )
            ModeButton(
                label = "Bluetooth (BLE)",
                selected = state.mode == ConnectionMode.BLUETOOTH,
                modifier = Modifier.weight(1f),
                onClick = { vm.setMode(ConnectionMode.BLUETOOTH) }
            )
        }

        // Connection Config Card
        Surface(
            color = CardDark,
            shape = RoundedCornerShape(16.dp),
            modifier = Modifier.fillMaxWidth()
        ) {
            Column(
                modifier = Modifier.padding(14.dp),
                verticalArrangement = Arrangement.spacedBy(10.dp)
            ) {
                if (state.mode == ConnectionMode.WIFI) {
                    OutlinedTextField(
                        value = state.serverUrl,
                        onValueChange = { vm.updateServerUrl(it) },
                        label = { Text("URL Backend (FastAPI)") },
                        singleLine = true,
                        modifier = Modifier.fillMaxWidth()
                    )
                    Button(
                        onClick = { vm.refreshWifiNow() },
                        modifier = Modifier.fillMaxWidth()
                    ) {
                        Text("Conectar / Actualizar Wi-Fi")
                    }
                } else {
                    val bleTargetDesc = if (state.activeView == AppView.RIEGO) {
                        "Dispositivo destino: ESP32-Riego-IoT (Servicio 0x181A)"
                    } else {
                        "Dispositivo destino: ESP32-Balanza-IoT (Servicio 0x181D)"
                    }
                    Text(
                        text = bleTargetDesc,
                        color = TextMuted,
                        fontSize = 13.sp
                    )
                    Row(
                        modifier = Modifier.fillMaxWidth(),
                        horizontalArrangement = Arrangement.spacedBy(10.dp)
                    ) {
                        Button(
                            onClick = { permLauncher.launch(blePermissions) },
                            modifier = Modifier.weight(1f)
                        ) {
                            Text("Conectar BLE")
                        }
                        OutlinedButton(
                            onClick = { vm.stopBle() },
                            modifier = Modifier.weight(1f)
                        ) {
                            Text("Desconectar")
                        }
                    }
                }
            }
        }

        if (state.activeView == AppView.RIEGO) {
            RiegoViewSection(state = state, vm = vm)
        } else {
            PesoViewSection(state = state, vm = vm)
        }

        if (state.actionMessage.isNotBlank()) {
            Text(state.actionMessage, color = CyanAccent, fontSize = 13.sp)
        }
    }
}

@Composable
private fun RiegoViewSection(state: SensorUiState, vm: SensorViewModel) {
    Row(
        modifier = Modifier.fillMaxWidth(),
        horizontalArrangement = Arrangement.spacedBy(12.dp)
    ) {
        MetricCard(
            label = "TEMPERATURA",
            value = state.temperature?.let { String.format("%.1f°C", it) } ?: "--.-°C",
            accent = RoseAccent,
            modifier = Modifier.weight(1f)
        )
        MetricCard(
            label = "HUMEDAD",
            value = state.humidity?.let { String.format("%.1f%%", it) } ?: "--.-%",
            accent = CyanAccent,
            modifier = Modifier.weight(1f)
        )
    }

    Row(
        modifier = Modifier.fillMaxWidth(),
        horizontalArrangement = Arrangement.spacedBy(12.dp)
    ) {
        MetricCard(
            label = "PRESIÓN",
            value = state.pressureHpa?.let { String.format("%.1f hPa", it) } ?: "--.- hPa",
            accent = AmberAccent,
            modifier = Modifier.weight(1f)
        )
        MetricCard(
            label = "ALTITUD",
            value = state.altitudeM?.let { String.format("%.1f m", it) } ?: "--.- m",
            accent = EmeraldAccent,
            modifier = Modifier.weight(1f)
        )
    }

    Surface(
        color = CardDark,
        shape = RoundedCornerShape(16.dp),
        modifier = Modifier.fillMaxWidth()
    ) {
        Column(
            modifier = Modifier.padding(14.dp),
            verticalArrangement = Arrangement.spacedBy(8.dp)
        ) {
            InfoRow("Relé 5V 80mA / Bomba", if (state.irrigationActive) "ACTIVA" else "APAGADA")
            if (!state.baroSensor.isNullOrBlank()) {
                InfoRow("Sensor barométrico", state.baroSensor)
            }
            if (state.mode == ConnectionMode.WIFI) {
                InfoRow("VPD", state.vpdKpa?.let { "$it kPa" } ?: "-- kPa")
                InfoRow("Ubicación", state.locationName)
                if (state.reasoning.isNotBlank()) {
                    HorizontalDivider(color = CardBorder)
                    Text("Última decisión IA:", color = TextMuted, fontSize = 12.sp)
                    Text(state.reasoning, color = TextMain, fontSize = 13.sp)
                }
            }
        }
    }

    Row(
        modifier = Modifier.fillMaxWidth(),
        horizontalArrangement = Arrangement.spacedBy(10.dp)
    ) {
        Button(
            onClick = { vm.sendIrrigationCommand("regar") },
            colors = ButtonDefaults.buttonColors(containerColor = EmeraldAccent, contentColor = BgDark),
            modifier = Modifier.weight(1f)
        ) {
            Text("💧 Regar", fontWeight = FontWeight.Bold)
        }
        OutlinedButton(
            onClick = { vm.sendIrrigationCommand("no_regar") },
            modifier = Modifier.weight(1f)
        ) {
            Text("⏸️ Detener")
        }
    }
}

@Composable
private fun PesoViewSection(state: SensorUiState, vm: SensorViewModel) {
    val weightAccent = if (state.scaleOverload) RoseAccent else EmeraldAccent

    Row(
        modifier = Modifier.fillMaxWidth(),
        horizontalArrangement = Arrangement.spacedBy(12.dp)
    ) {
        MetricCard(
            label = "PESO (GRAMOS)",
            value = state.weightGrams?.let { String.format("%.1f g", it) } ?: "--.- g",
            accent = weightAccent,
            modifier = Modifier.weight(1f)
        )
        MetricCard(
            label = "PESO (KG)",
            value = state.weightKg?.let { String.format("%.3f kg", it) } ?: "-.--- kg",
            accent = CyanAccent,
            modifier = Modifier.weight(1f)
        )
    }

    // Capacity progress bar (0 - 5000 g)
    val maxCap = state.scaleMaxCapacityG.coerceAtLeast(1.0)
    val currentG = (state.weightGrams ?: 0.0).coerceAtLeast(0.0)
    val progress = (currentG / maxCap).toFloat().coerceIn(0f, 1f)
    val barColor = when {
        state.scaleOverload || currentG > maxCap -> RoseAccent
        progress >= 0.8f -> AmberAccent
        else -> EmeraldAccent
    }

    Surface(
        color = CardDark,
        shape = RoundedCornerShape(16.dp),
        modifier = Modifier.fillMaxWidth()
    ) {
        Column(
            modifier = Modifier.padding(14.dp),
            verticalArrangement = Arrangement.spacedBy(8.dp)
        ) {
            Row(
                modifier = Modifier.fillMaxWidth(),
                horizontalArrangement = Arrangement.SpaceBetween
            ) {
                Text("Capacidad balanza", color = TextMuted, fontSize = 12.sp)
                Text(
                    "${String.format("%.0f", currentG)} / ${String.format("%.0f", maxCap)} g",
                    color = barColor,
                    fontSize = 12.sp,
                    fontWeight = FontWeight.Bold
                )
            }
            LinearProgressIndicator(
                progress = { progress },
                color = barColor,
                trackColor = CardBorder,
                modifier = Modifier
                    .fillMaxWidth()
                    .height(10.dp)
                    .clip(RoundedCornerShape(999.dp))
            )
            HorizontalDivider(color = CardBorder)
            val statusLabel = when {
                state.scaleOverload -> "SOBRECARGA (> 5 kg)"
                state.scaleStable -> "Estable"
                state.weightGrams != null -> "Midiendo..."
                else -> "--"
            }
            InfoRow("Estado lectura", statusLabel)
            InfoRow("Módulo", "Celda 5 kg + HX711 24-bit")
            InfoRow(
                "Factor calibración",
                state.scaleFactor?.let { String.format("%.2f", it) } ?: "--"
            )
            InfoRow("ADC crudo (raw)", state.scaleRaw?.toString() ?: "--")
        }
    }

    // Scale controls: Tare & Calibrate
    Surface(
        color = CardDark,
        shape = RoundedCornerShape(16.dp),
        modifier = Modifier.fillMaxWidth()
    ) {
        Column(
            modifier = Modifier.padding(14.dp),
            verticalArrangement = Arrangement.spacedBy(10.dp)
        ) {
            Button(
                onClick = { vm.sendTare() },
                colors = ButtonDefaults.buttonColors(containerColor = EmeraldAccent, contentColor = BgDark),
                modifier = Modifier.fillMaxWidth()
            ) {
                Text("⚖️ Tarar (Poner a 0 g)", fontWeight = FontWeight.Bold)
            }
            Row(
                modifier = Modifier.fillMaxWidth(),
                horizontalArrangement = Arrangement.spacedBy(10.dp),
                verticalAlignment = Alignment.CenterVertically
            ) {
                OutlinedTextField(
                    value = state.calibrationGramsInput,
                    onValueChange = { vm.updateCalibrationGrams(it) },
                    label = { Text("Peso patrón (g)") },
                    singleLine = true,
                    keyboardOptions = KeyboardOptions(keyboardType = KeyboardType.Decimal),
                    modifier = Modifier.weight(1f)
                )
                Button(
                    onClick = { vm.sendCalibrate() },
                    colors = ButtonDefaults.buttonColors(containerColor = CyanAccent, contentColor = BgDark)
                ) {
                    Text("Calibrar", fontWeight = FontWeight.Bold)
                }
            }
        }
    }
}

@Composable
private fun ModeButton(
    label: String,
    selected: Boolean,
    modifier: Modifier = Modifier,
    onClick: () -> Unit
) {
    if (selected) {
        Button(onClick = onClick, modifier = modifier) {
            Text(label, fontWeight = FontWeight.Bold)
        }
    } else {
        OutlinedButton(onClick = onClick, modifier = modifier) {
            Text(label)
        }
    }
}

@Composable
private fun MetricCard(
    label: String,
    value: String,
    accent: Color,
    modifier: Modifier = Modifier
) {
    Surface(
        color = CardDark,
        shape = RoundedCornerShape(18.dp),
        modifier = modifier
    ) {
        Column(
            modifier = Modifier.padding(18.dp),
            verticalArrangement = Arrangement.spacedBy(6.dp)
        ) {
            Text(label, color = TextMuted, fontSize = 12.sp, fontWeight = FontWeight.SemiBold)
            Text(value, color = accent, fontSize = 28.sp, fontWeight = FontWeight.ExtraBold)
        }
    }
}

@Composable
private fun InfoRow(label: String, value: String) {
    Row(
        modifier = Modifier.fillMaxWidth(),
        horizontalArrangement = Arrangement.SpaceBetween
    ) {
        Text(label, color = TextMuted, fontSize = 13.sp)
        Text(value, color = TextMain, fontSize = 13.sp, fontWeight = FontWeight.Bold)
    }
}
