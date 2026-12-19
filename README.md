# Mobile_FADENA — App Android, Firmwares ESP32-S3 (Riego + Balanza HX711) y Web Astro OTA

Repositorio unificado dentro de `/run/media/dracero/DiscoMecanico/AIProjects/Mobile_FADENA` con todo lo necesario para monitorear y controlar **Riego (DHT22 + Relé 5V / 80mA)** y **Balanza 5 kg (HX711)** desde Android, desde la web en Astro y por actualización OTA.

---

## Estructura del proyecto

- `app/` — Aplicación nativa Android (**Kotlin + Jetpack Compose**, `minSdk = 23`, `targetSdk = 35`).
  - `app/src/main/java/com/fadena/mobile/MainActivity.kt` — UI oscura con botón principal para alternar entre **Vista de Riego** y **Vista de Peso (Balanza 5 kg)**.
  - `app/src/main/java/com/fadena/mobile/SensorViewModel.kt` — estado reactivo (`AppView.RIEGO` / `AppView.PESO`), polling Wi-Fi y comandos Wi-Fi/BLE.
  - `app/src/main/java/com/fadena/mobile/WifiSensorClient.kt` — cliente HTTP para `/api/status`, `/api/command`, `/api/scale/status` y `/api/scale/command`.
  - `app/src/main/java/com/fadena/mobile/BleSensorClient.kt` — cliente GATT BLE para `ESP32-Riego-IoT` (`0x181A`) y `ESP32-Balanza-IoT` (`0x181D`), compatible con API 33+.
- `esp32/` — Firmwares MicroPython autocontenidos con OTA (HTTP + WebREPL), MQTT TLS y BLE.
  - `esp32/.env.example` — plantilla de variables de entorno (Wi-Fi, MQTT, OTA, pines).
  - `esp32/README.md` — guía detallada de cableado eléctrico y comandos.
  - `esp32/riego/main.py` (`v2.0.3`) y `esp32/riego/diagram.json`.
  - `esp32/balanza/main.py` (`v1.0.1`) y `esp32/balanza/diagram.json`.
- `web/` — Aplicación web en **Astro** + puente HTTP/MQTT integrado + **Centro de Actualizaciones OTA**.
  - `web/src/pages/index.astro` y `web/src/styles/app.css` — interfaz web con vistas **Riego**, **Peso** y **Actualizaciones OTA** (Wi-Fi y Web BLE).
  - `web/scripts/api-server.mjs` — servidor Node.js (`:8000`) que conecta por MQTT TLS al broker EMQX Cloud y expone la API REST con CORS abierto.
  - `web/scripts/dev.mjs` — lanzador unificado (`npm run dev`) que inicia en paralelo la web Astro (`:4321`) y el puente API/MQTT (`:8000`).
  - `web/scripts/sync-ota.mjs` — copia los firmwares a `web/public/ota/` y genera `web/public/ota/manifest.json` con versión, tamaño y hash SHA-256.

---

## 1. App Android (`app/`)

- **Botón principal de cambio de vista**: alterna de forma directa entre **Vista de Riego** y **Vista de Peso (Balanza 5 kg)**.
- **Vista de Riego**:
  - **Wi-Fi**: consulta `GET /api/status` cada `4 s` (temperatura, humedad, VPD, estado del relé, ubicación y razonamiento) y envía `POST /api/command` (`regar`, `no_regar`).
  - **BLE**: escanea `ESP32-Riego-IoT`, lee servicio `0x181A` (`0x2A6E` Temp, `0x2A6F` Hum) y lee/escribe `a0010002-fada-4e41-8000-00805f9b34fb` para activar o detener el relé.
- **Vista de Peso (Balanza 5 kg HX711)**:
  - Muestra tarjetas en **gramos (`g`)** y **kilogramos (`kg`)**, barra visual de capacidad (`0–5000 g`), estado (`Estable` / `Midiendo...` / `SOBRECARGA`), factor de calibración y lectura cruda (`raw`).
  - **Wi-Fi**: consulta `GET /api/scale/status` cada `2 s` (con fallback a `scale` dentro de `/api/status`) y envía `POST /api/scale/command` (`tare`, `cal:<gramos>`).
  - **BLE**: escanea `ESP32-Balanza-IoT`, lee servicio `0x181D` / `0x2A9D` (`<iB` décimas de gramo + flags de estabilidad/sobrecarga) y escribe comandos UTF-8 en `a0010001-fada-4e41-8000-00805f9b34fb`.

### Compilar e instalar por USB
```bash
# Compilar APK debug (genera app/build/outputs/apk/debug/app-debug.apk)
JAVA_HOME=/home/dracero/.local/jdk-17 /home/dracero/.local/gradle/bin/gradle assembleDebug

# Instalar / actualizar en el teléfono conectado (con Depuración USB autorizada)
/home/dracero/Android/Sdk/platform-tools/adb install -r app/build/outputs/apk/debug/app-debug.apk

# Abrir la app en el teléfono
/home/dracero/Android/Sdk/platform-tools/adb shell am start -n com.fadena.mobile/.MainActivity
```

---

## 2. Firmware ESP32-S3 — Riego + Relé 5V / 80mA (`esp32/riego/main.py` · `v2.0.3`)

### Pines compatibles con ESP32-S3 N16R8
En el **ESP32-S3**, `GPIO 26`–`37` están reservados para Flash/PSRAM interna y `GPIO 19`/`20` se usan para USB nativo. Por eso los pines por defecto son seguros para ESP32-S3 (y también válidos en ESP32 clásico):

| Señal | Pin por defecto | Variable `.env` |
|---|---|---|
| Sensor DHT22 (`SDA`/`DATA`) | `GPIO 15` | `DHT_PIN=15` |
| Señal Relé 5V / 80mA (`IN`) | `GPIO 16` | `RELAY_PIN=16` |
| LED de estado | `GPIO 2` | `STATUS_LED_PIN=2` |

### Cableado verificado del módulo relé `JQC3F-05VDC-C` (5V / 80mA)
Orden real de pines en la placa del módulo: **`VCC | GND | IN`**

- **`VCC`** (junto al LED **verde**) → **`+5V`** de fuente externa (p. ej. cargador USB de `5V`).
- **`GND`** (pin del **medio**) → **`GND`** de la fuente externa **unido al `GND` del ESP32-S3** *(masa común)*.
- **`IN`** (junto al LED **rojo**) → **`GPIO 16`** del ESP32-S3.

> **Importante en ESP32-S3 N16R8 (`5Vin`)**: la pata rotulada `5Vin` es **solo entrada** (no saca `5V` cuando la placa se alimenta por USB). Para alimentar todo en paralelo con un cargador USB de `5V` (pelando los cables: **rojo `+5V`**, **negro `GND`**, dejando blanco y verde aislados):
> - `+5V` (rojo) → **`5Vin`** del ESP32-S3 **y** **`VCC`** del relé.
> - `GND` (negro) → **`GND`** del ESP32-S3 **y** **`GND`** del relé.
> - **No conectar el USB de la PC al mismo tiempo** que se alimenta `5Vin` con el cargador.
> - Si el relé fuera suelto (solo bobina sin placa driver), nunca conectarlo directo al GPIO: usar transistor NPN (`2N2222`/`BC337` + `1 kΩ`) y diodo flyback `1N4007`.

### Solución para módulos PNP 5V en ESP32-S3 (`v2.0.3`)
El módulo `JQC3F-05VDC-C` usa un transistor **PNP (`Active-LOW`)** alimentado a `5V`. Si el `GPIO 16` de `3.3V` se configura como salida `HIGH`, queda una diferencia de `5V - 3.3V = 1.7V` que **mantiene el relé encendido todo el tiempo**.

Para resolverlo por software, `v2.0.3` activa por defecto:
```env
RELAY_ACTIVE_LOW=true
RELAY_OPEN_DRAIN=true
```
- **Encendido (`regar`)**: `Pin(16, Pin.OUT, value=0)` (lleva `IN` a `GND` → relé ON).
- **Apagado (`no_regar` y arranque)**: `Pin(16, Pin.IN, None)` (alta impedancia sin resistencias pull → corta la corriente de base del PNP → relé OFF).
- Además incluye apagado automático de seguridad (`RELAY_MAX_ON_SEC=1800`).

### Comandos MQTT (`fadena/riego/cmd`) y persistencia
- `regar` / `relay:on` / `no_regar` / `relay:off` — enciende/apaga el relé.
- `relay:high` / `relay:low` — cambia polaridad y la persiste en `relay_cfg.json`.
- `relay:od` / `relay:pp` — alterna modo alta impedancia (`Pin.IN` en OFF) o push-pull y lo persiste en `relay_cfg.json`.
- `relay:pin:<n>` — cambia el GPIO del relé y lo persiste en `relay_cfg.json`.
- `relay:test` — prueba el relé `ON → OFF → ON` (2 s cada estado).
- `reset` — reinicia el ESP32-S3.
- `ota:<url>` — descarga `main.py` por HTTP, valida sintaxis con `compile()`, guarda atómicamente (`main.py.new` → `main.py`) y reinicia.

---

## 3. Firmware ESP32-S3 — Balanza 5 kg HX711 (`esp32/balanza/main.py` · `v1.0.1`)

Firmware MicroPython **100% autocontenido** (incluye la clase `HX711` dentro del mismo `main.py` para permitir OTA de un solo archivo) para el kit de **celda de carga de 5 kg + ADC HX711 (24 bits)**.

### Cableado
| Celda de carga 5 kg | Terminal HX711 |
|---|---|
| Rojo | `E+` |
| Negro | `E-` |
| Blanco | `A-` |
| Verde | `A+` |

| Pin HX711 | Pin ESP32-S3 | Variable `.env` |
|---|---|---|
| `VCC` | `3V3` | — |
| `GND` | `GND` | — |
| `DT` (DOUT) | `GPIO 4` | `HX711_DT_PIN=4` |
| `SCK` (PD_SCK) | `GPIO 5` | `HX711_SCK_PIN=5` |

### Uso y calibración (se hace una sola vez)
- Ya pesa y publica en **`g`** y **`kg`** usando `HX711_SCALE_FACTOR=420.0` por defecto, pero conviene calibrarla al armar el kit:
  1. Con la balanza vacía, tocar **Tarar (0 g)** (envía `tare`).
  2. Colocar un peso conocido (por ejemplo `1000` g), ingresar `1000` y tocar **Calibrar** (envía `cal:1000`).
  3. El `offset` y el `scale_factor` quedan guardados en `scale_cal.json` dentro de la flash del ESP32-S3.
- **MQTT**: publica en `fadena/balanza/estado`, escucha en `fadena/balanza/cmd`: `tare`, `cal:<gramos>`, `factor:<valor>`, `reset`, `ota:<url>`.
- **BLE**: `ESP32-Balanza-IoT`, servicio `0x181D`, característica `0x2A9D` (`<iB`) y comandos UTF-8 en `a0010001-fada-4e41-8000-00805f9b34fb`.

---

## 4. Web en Astro + Puente HTTP/MQTT + Centro OTA (`web/`)

### Cómo levantar todo junto
```bash
cd web
npm install
npm run dev      # Inicia Web Astro (:4321) + API/Puente MQTT Wi-Fi (:8000)
```
- **Web Astro**: `http://localhost:4321` (o `http://<IP-DE-TU-PC>:4321` desde el celular).
- **API / Puente MQTT**: `http://<IP-DE-TU-PC>:8000` (la web detecta automáticamente el host actual en el puerto `8000`).
- **Build de producción**:
  ```bash
  npm run build  # Sincroniza firmwares y genera web/dist/ con /ota/manifest.json
  ```

### Endpoints expuestos por `web/scripts/api-server.mjs` (`:8000`)
- `GET /api/status` — estado MQTT, telemetría de riego (con cálculo de VPD e historial) y de balanza.
- `GET /api/scale/status` — telemetría e historial específicos de la balanza HX711.
- `POST /api/command` — publica `{"command": "..."}` en `fadena/riego/cmd`.
- `POST /api/scale/command` — publica `{"command": "..."}` en `fadena/balanza/cmd`.
- `GET /ota/*` — sirve `manifest.json`, `riego/main.py` y `balanza/main.py`.
- `GET /api/mobile/Mobile_FADENA.apk` — descarga directa del APK debug compilado.

*(Si en algún entorno sin acceso al broker necesitas pasar credenciales propias, definí `MQTT_BROKER`, `MQTT_PORT`, `MQTT_USER` y `MQTT_PASS` en `.env` sin subir contraseñas reales al repositorio.)*

### 3 formas de actualizar el ESP32-S3 por OTA desde la pestaña `📡 Actualizaciones OTA`
1. **Descargar `main.py` / ver código**: descarga directa de `esp32-riego-main.py` o `esp32-balanza-main.py`.
2. **OTA HTTP vía MQTT (`ota:<url>`)**: envía el comando `ota:http://<IP-DE-TU-PC>:8000/ota/riego/main.py` (o `/ota/balanza/main.py`). **Usá siempre la IP LAN de la PC y nunca `localhost`**, ya que el ESP32 no puede alcanzar `localhost`.
3. **WebREPL directo desde el navegador (`ws://<IP-ESP32>:8266`)**: ingresá la IP local del ESP32-S3 y tu `TU_WEBREPL_PASS` (definida en el `.env` de la flash del ESP32). Requiere abrir la web por `http://` en la red local (no `https://`).
