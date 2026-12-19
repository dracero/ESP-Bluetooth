# Mobile_FADENA — App Android, Firmwares ESP32 (Riego + Balanza HX711) y Web Astro OTA

Repositorio unificado dentro de `/run/media/dracero/DiscoMecanico/AIProjects/Mobile_FADENA` con:

1. **App Nativa Android (`app/`)**: Kotlin + Jetpack Compose con botón directo para alternar entre **Vista de Riego (Relé 5V 80mA)** y **Vista de Peso (Balanza 5 kg HX711)**, tanto por **Wi-Fi (Backend)** como por **Bluetooth Low Energy (BLE)**.
2. **Firmwares MicroPython ESP32 con OTA (`esp32/`)**:
   - `esp32/riego/main.py`: DHT22 + control seguro de **relé 5V / 80mA** (vía optoacoplador o NPN + flyback), MQTT TLS, BLE (`0x181A`) y OTA (HTTP + WebREPL).
   - `esp32/balanza/main.py`: driver **HX711** autocontenido para kit **balanza hasta 5 kg**, tara y calibración persistente en flash (`scale_cal.json`), MQTT TLS, BLE (`0x181D`) y OTA (HTTP + WebREPL).
3. **Web en Astro (`web/`)**: réplica visual de la app Android (Riego ↔ Peso por Wi-Fi o Web BLE) + **Centro de Actualizaciones OTA** para descargar los firmwares `main.py`, copiar/enviar URLs `ota:<url>` y subir archivos directo por WebREPL (`ws://<IP>:8266`).

---

## Estructura del proyecto

- `app/` — Aplicación Android (Kotlin + Jetpack Compose + BLE + HTTP).
  - `app/src/main/java/com/fadena/mobile/MainActivity.kt`
  - `app/src/main/java/com/fadena/mobile/SensorViewModel.kt`
  - `app/src/main/java/com/fadena/mobile/WifiSensorClient.kt`
  - `app/src/main/java/com/fadena/mobile/BleSensorClient.kt`
- `esp32/` — Firmwares MicroPython con OTA y diagramas Wokwi.
  - `esp32/.env.example`
  - `esp32/README.md` (guía de cableado eléctrico para Relé 5V 80mA y Balanza 5 kg HX711)
  - `esp32/riego/main.py` y `esp32/riego/diagram.json`
  - `esp32/balanza/main.py` y `esp32/balanza/diagram.json`
- `web/` — Aplicación web Astro.
  - `web/scripts/sync-ota.mjs` (copia firmwares a `public/ota/` y genera `public/ota/manifest.json`)
  - `web/src/pages/index.astro`
  - `web/src/styles/app.css`

---

## App Android (`app/`)

- **Botón principal de cambio de vista**: alterna entre **Vista de Riego** y **Vista de Peso (Balanza 5 kg)**.
- **Vista de Riego**:
  - **Wi-Fi**: consulta `GET /api/status` cada 4 s y envía `POST /api/command` (`regar`, `no_regar`).
  - **BLE**: escanea `ESP32-Riego-IoT`, lee `0x181A` (`0x2A6E` Temp, `0x2A6F` Hum) y lee/escribe `a0010002-fada-4e41-8000-00805f9b34fb` para activar/detener el relé.
- **Vista de Peso (Balanza 5 kg HX711)**:
  - **Wi-Fi**: consulta `GET /api/scale/status` cada 2 s (con fallback a `scale` en `/api/status`) y envía `POST /api/scale/command` (`tare`, `cal:<gramos>`).
  - **BLE**: escanea `ESP32-Balanza-IoT`, lee `0x181D` / `0x2A9D` (`<iB` décimas de gramo + flags de estabilidad/sobrecarga) y escribe comandos UTF-8 en `a0010001-fada-4e41-8000-00805f9b34fb`.

### Compilar APK Debug
```bash
JAVA_HOME=/home/dracero/.local/jdk-17 /home/dracero/.local/gradle/bin/gradle assembleDebug
```
El APK queda en `app/build/outputs/apk/debug/app-debug.apk`.

---

## Web Astro + Centro OTA (`web/`)

```bash
cd web
npm install
npm run dev      # Inicia Web Astro (:4321) + API/Puente MQTT Wi-Fi (:8000)
npm run build    # Genera web/dist/ listo para producción con /ota/manifest.json
```

Desde la pestaña **📡 Actualizaciones OTA** de la web Astro puedes:
1. **Descargar** `esp32-riego-main.py` o `esp32-balanza-main.py` o inspeccionar el código fuente.
2. **Copiar la URL OTA HTTP** (`/ota/riego/main.py` o `/ota/balanza/main.py`) o enviarla como comando `ota:<url>` al backend.
3. **Subir directo por WebREPL** (`ws://<IP-ESP32>:8266`) ingresando la IP local del ESP32 y tu `WEBREPL_PASS`.

---

## Cableado rápido ESP32 (`esp32/README.md`)

- **Relé 5V / 80mA (Riego)**: usar módulo relé 5V optoacoplado (`IN -> GPIO 16` en **ESP32-S3**, `VCC -> 5V`, `GND -> GND`, `RELAY_ACTIVE_LOW=true`) o transistor NPN (`2N2222`/`BC337` + `1 kΩ` + diodo `1N4007`, `RELAY_ACTIVE_LOW=false`). **Nunca conectar la bobina directo al GPIO.**
- **Kit Balanza 5 kg + HX711**: celda (`Rojo->E+`, `Negro->E-`, `Blanco->A-`, `Verde->A+`), HX711 (`VCC->3V3`, `GND->GND`, `DT->GPIO 4`, `SCK->GPIO 5`).
