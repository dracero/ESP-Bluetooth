# Mobile_FADENA — App Android, Firmwares ESP32-S3 (Riego + Balanza HX711) y Web Astro OTA

Repositorio unificado dentro de `/run/media/dracero/DiscoMecanico/AIProjects/Mobile_FADENA` con todo lo necesario para monitorear y controlar **Riego (DHT22 + Relé 5V / 80mA)** y **Balanza 5 kg (HX711)** desde Android, desde la web en Astro y por actualización OTA.

---

## Estructura del proyecto

- `app/` — Aplicación nativa Android (**Kotlin + Jetpack Compose**, `minSdk = 23`, `targetSdk = 35`).
  - `app/src/main/java/com/fadena/mobile/MainActivity.kt` — UI oscura con botón principal para alternar entre **Vista de Riego** y **Vista de Peso (Balanza 5 kg)**.
  - `app/src/main/java/com/fadena/mobile/SensorViewModel.kt` — estado reactivo (`AppView.RIEGO` / `AppView.PESO`), polling Wi-Fi y comandos Wi-Fi/BLE.
  - `app/src/main/java/com/fadena/mobile/WifiSensorClient.kt` — cliente HTTP para `/api/status`, `/api/command`, `/api/scale/status` y `/api/scale/command`.
  - `app/src/main/java/com/fadena/mobile/BleSensorClient.kt` — cliente GATT BLE para `ESP32-Riego-IoT` (`0x181A`, con cola explícita `readQueue` y `refreshGattCache()`) y `ESP32-Balanza-IoT` (`0x181D`), compatible con API 33+.
- `esp32/` — Firmwares MicroPython autocontenidos con OTA (HTTP + WebREPL), MQTT TLS y BLE.
  - `esp32/.env.example` — plantilla de variables de entorno (Wi-Fi, MQTT, OTA, pines).
  - `esp32/README.md` — guía detallada de cableado eléctrico y comandos.
  - `esp32/riego/main.py` (`v2.2.3`) y `esp32/riego/diagram.json` (firmware unificado: DHT22 + I2C BMP180/BMP280/BME280 con calibración `alt:`/`qnh:` + Relé 5V + HX711 `DT=4`/`SCK=5` con Auto Zero-Tracking en RAM + Home Assistant MQTT Auto-Discovery).
  - `esp32/balanza/main.py` (`v1.0.3`) y `esp32/balanza/diagram.json` (incluye Home Assistant MQTT Auto-Discovery).
- `HomeAssistant/` — Guía para estudiantes y archivo YAML listo para integrar el ESP32-S3 en **Home Assistant**.
  - `HomeAssistant/README.md` — paso a paso completo (conexión TLS `8883`, límite de 10 suscripciones en EMQX Serverless, YAML y alternativa Mosquitto local).
  - `HomeAssistant/mqtt_fadena.yaml` — definición de las 12 entidades agrupadas bajo `ESP32 FADENA` usando solo 2 suscripciones MQTT.
- `web/` — Aplicación web en **Astro** + puente HTTP/MQTT integrado + **Centro de Actualizaciones OTA**.
  - `web/src/pages/index.astro` y `web/src/styles/app.css` — interfaz web con vistas **Riego**, **Peso** y **Actualizaciones OTA** (Wi-Fi y Web BLE).
  - `web/scripts/api-server.mjs` — servidor Node.js (`:8000`) que conecta por MQTT TLS al broker EMQX Cloud y expone la API REST con CORS abierto.
  - `web/scripts/dev.mjs` — lanzador unificado (`npm run dev`) que inicia en paralelo la web Astro (`:4321`) y el puente API/MQTT (`:8000`).
  - `web/scripts/sync-ota.mjs` — copia los firmwares a `web/public/ota/` y genera `web/public/ota/manifest.json` con versión, tamaño y hash SHA-256.

---

## Tópicos MQTT (Suscripción y Comandos)

### Conexión al broker
- **Host:** `af18b151.ala.eu-central-1.emqxsl.com`
- **Puerto:** `8883` (**TLS / MQTTS**)
- **Usuario:** `fadena` *(la contraseña se configura en `.env`, nunca en el repositorio)*

### Suscripción (telemetría en vivo)

| Datos | Tópico para suscribirse | Frecuencia | Campos principales del JSON |
| --- | --- | --- | --- |
| **Temperatura, humedad, presión, altitud y relé** | `fadena/riego/estado` | ~10 s | `temp`, `humidity`, `pressure_hpa`, `altitude_m`, `sea_level_hpa`, `baro_sensor`, `irrigation_active`, `hx711_ok`, `ip`, `firmware_version` |
| **Peso / balanza (HX711)** | `fadena/balanza/estado` | ~2 s | `weight_g`, `weight_kg`, `raw`, `offset`, `scale_factor`, `stable`, `overload`, `firmware_version` |
| **Ambos a la vez (comodín MQTT)** | `fadena/+/estado` | — | Recibe los dos tópicos de estado juntos (temperatura + peso) |

### Publicación (comandos)

- **`fadena/riego/cmd`**: `regar`, `no_regar`, `relay:*`, `alt:<metros>`, `qnh:<hPa>`, `reset`, `ota:<url>`.
- **`fadena/balanza/cmd`**: `tare` / `tara`, `cal:<gramos>`, `factor:<valor>`, `reset`, `ota:<url>`.

---

## 1. App Android (`app/`)

- **Botón principal de cambio de vista**: alterna de forma directa entre **Vista de Riego** y **Vista de Peso (Balanza 5 kg)**.
- **Vista de Riego**:
  - Muestra tarjetas principales (`MetricCard`) para **Temperatura (`°C`)**, **Humedad (`%`)**, **Presión (`hPa`)** y **Altitud (`m`)**, además del chip barométrico detectado (`BMP280` / `BMP180` / `BME280`).
  - **Wi-Fi**: consulta `GET /api/status` cada `4 s` (temperatura, humedad, presión, altitud, sensor barométrico, VPD, estado del relé, ubicación y razonamiento) y envía `POST /api/command` (`regar`, `no_regar`).
  - **BLE**: escanea `ESP32-Riego-IoT`, lee servicio `0x181A` (`0x2A6E` Temp, `0x2A6F` Hum, `0x2A6D` Presión, `0x2A6C` Altitud) y lee/escribe `a0010002-fada-4e41-8000-00805f9b34fb` para activar o detener el relé. Usa una cola explícita (`readQueue` con `80 ms` entre lecturas), espera `400 ms` antes de `discoverServices()`, usa `CONNECTION_PRIORITY_BALANCED` para mejorar la coexistencia Wi-Fi/BLE en ESP32-S3 y ejecuta `refreshGattCache()` solo cuando falta la característica `0x2A6D`.
- **Vista de Peso (Balanza 5 kg HX711)**:
  - Muestra tarjetas en **gramos (`g`)** y **kilogramos (`kg`)**, barra visual de capacidad (`0–5000 g`), estado (`Estable` / `Midiendo...` / `SOBRECARGA`), factor de calibración y lectura cruda (`raw`).
  - **Wi-Fi**: consulta `GET /api/scale/status` cada `2 s` (con fallback a `scale` dentro de `/api/status`) y envía `POST /api/scale/command` (`tare`, `cal:<gramos>`).
  - **BLE**: escanea tanto `ESP32-Balanza-IoT` como el firmware unificado `ESP32-Riego-IoT` (ambos exponen el servicio `0x181D`), lee `0x2A9D` (`<iB` décimas de gramo + flags de estabilidad/sobrecarga) y escribe comandos UTF-8 en `a0010001-fada-4e41-8000-00805f9b34fb`.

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

## 2. Firmware ESP32 / ESP32-S3 — Riego + Sensor Barométrico I2C + HX711 (`esp32/riego/main.py` · `v2.2.3`)

Soporta **DHT22** (`GPIO 15`), **sensor barométrico I2C** con autodetección automática (`BMP180` `0x55`, `BMP280` `0x58` y `BME280` `0x60`) para **temperatura, presión (`hPa`) y altitud (`m`)**, y **balanza HX711** (`DT=GPIO 4`, `SCK=GPIO 5`) con **Auto Zero-Tracking en RAM**, publicando también por BLE (`0x2A6D` presión, `0x2A6C` altitud y `0x181D`/`0x2A9D` peso).

- Usa hardware `I2C(0)` (con fallback a `SoftI2C`) y un guard anti-bus flotante (`if len(devices) > 16: return False`) para evitar lecturas falsas o demoras cuando aún no hay sensor conectado.
- Pines I2C autoseleccionados: **ESP32 clásico** `SDA=GPIO 21`, `SCL=GPIO 22` | **ESP32-S3** `SDA=GPIO 8`, `SCL=GPIO 9` (sobreescribibles en `.env` con `I2C_SDA_PIN`, `I2C_SCL_PIN` y `SEA_LEVEL_HPA`).

### Cableado verificado del módulo `BMP280` / `BME280` (6 pines)

| Pata del módulo | **ESP32-S3** | **ESP32 clásico** | Nota |
|---|---|---|---|
| `VCC` | `3V3` | `3V3` | **Nunca `5V`** |
| `GND` | `GND` | `GND` | Masa común |
| `SCL` | `GPIO 9` | `GPIO 22` | Reloj I2C |
| `SDA` | `GPIO 8` | `GPIO 21` | Datos I2C |
| `CSB` | Libre o `3V3` | Libre o `3V3` | `3V3` fuerza modo I2C (si se deja libre, muchos módulos traen pull-up interno) |
| `SDO` | Libre o `GND` | Libre o `GND` | `GND` fija dirección `0x76` (evitar cruzar con `CSB` en protoboard) |

- En módulos de 5 patas tipo **BMP180 (GY-68)** (`VIN / 3.3V / GND / SCL / SDA`): usar **un solo positivo** (`3V3 → 3.3V` dejando `VIN` libre, o `3V3 → VIN` dejando `3.3V` libre), `GND → GND`, `SCL` y `SDA`. Ver detalle en [esp32/README.md](esp32/README.md).

### Cargar firmware por USB (`mpremote`)
Con el ESP32-S3 conectado al puerto **`COM`** (`/dev/ttyACM0`, preservando `.env` y `lib/` existentes):
```bash
mpremote connect /dev/ttyACM0 fs cp esp32/riego/main.py :main.py
mpremote connect /dev/ttyACM0 reset
```

> **Protección eléctrica en ESP32-S3**: el límite absoluto de `3V3` y de todos los GPIOs es **`3.6V`** (no son tolerantes a `5V`). Cablear siempre **sin tensión**. Si se alimenta un módulo relé de `5V` sin optoacoplador (`JQC3F-05VDC-C`), usar preferentemente un módulo relé con optoacoplador (lógica `3.3V` / bobina `5V`), un relé de `3.3V`, o un transistor NPN (`BC337`/`2N2222` + `1 kΩ`) entre `GPIO 16` e `IN` para que el GPIO nunca reciba retorno de tensión superior a `3.3V`.

### Calibración de altitud y presión a nivel del mar (QNH)
Un sensor barométrico (`BMP280` / `BMP180` / `BME280`) calcula la altitud a partir de la presión medida y una presión de referencia a nivel del mar (`SEA_LEVEL_HPA`, por defecto **`1013.25 hPa`**):

`h = 44330 · (1 - (P / SEA_LEVEL_HPA)^0.19029495)`

Si la presión atmosférica local supera `1013.25 hPa` (alta presión), la fórmula arroja **altitud negativa** aunque el sensor esté funcionando correctamente (cada `+1 hPa` equivale aprox. a `-8.3 m`).

- **Calibrar por altitud real**: enviar `alt:<metros>` a `fadena/riego/cmd` (ej. `alt:14`) o usar la tarjeta **Calibrar altitud** en la web Astro. El ESP32-S3 calcula el `QNH` inverso y lo persiste en `baro_cfg.json`.
- **Calibrar por presión QNH**: enviar `qnh:<hPa>` (`800..1150 hPa`) a `fadena/riego/cmd` para fijar directamente la referencia.
- Como el clima cambia la presión barométrica día a día, se puede reajustar cuando sea necesario.

### Pines compatibles con ESP32-S3 N16R8
En el **ESP32-S3**, `GPIO 26`–`37` están reservados para Flash/PSRAM interna y `GPIO 19`/`20` se usan para USB nativo. Por eso los pines por defecto son seguros para ESP32-S3 (y también válidos en ESP32 clásico):

| Señal | Pin por defecto | Variable `.env` |
|---|---|---|
| Sensor DHT22 (`SDA`/`DATA`) | `GPIO 15` | `DHT_PIN=15` |
| Señal Relé 5V / 80mA (`IN`) | `GPIO 16` | `RELAY_PIN=16` |
| LED de estado | `GPIO 2` | `STATUS_LED_PIN=2` |
| Barómetro I2C (`SDA` / `SCL`) | `GPIO 8` / `GPIO 9` *(clásico: `21` / `22`)* | `I2C_SDA_PIN` / `I2C_SCL_PIN` |
| Balanza HX711 (`DT` / `SCK`) | `GPIO 4` / `GPIO 5` | `HX711_DT_PIN` / `HX711_SCK_PIN` |

> **Alimentación recomendada con fuente protoboard MB102**: usar el riel de **`3.3V`** para el **ESP32-S3, DHT22, BMP280 y HX711**, y el riel de **`5V`** exclusivamente para el módulo relé `JQC3F-05VDC-C`, manteniendo **`GND` común** entre ambos rieles.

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
- `alt:<metros>` — calibra la altitud real calculando el `QNH` inverso y lo persiste en `baro_cfg.json`.
- `qnh:<hPa>` — fija directamente la presión a nivel del mar (`800..1150 hPa`) y la persiste en `baro_cfg.json`.
- `reset` — reinicia el ESP32-S3.
- `ota:<url>` — descarga `main.py` por HTTP, valida sintaxis con `compile()`, guarda atómicamente (`main.py.new` → `main.py`) y reinicia.

---

## 3. Firmware ESP32-S3 — Balanza 5 kg HX711 (`esp32/balanza/main.py` · `v1.0.3`)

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
- **Home Assistant MQTT Auto-Discovery**: `v2.2.3` (12 entidades) y `v1.0.3` (5 entidades) publican configuraciones retenidas en `homeassistant/<tipo>/<CLIENT_ID>/<id>/config` (`HA_DISCOVERY_ENABLED=true`, `HA_DISCOVERY_PREFIX=homeassistant` en `esp32/.env.example`).
- **Auto Zero-Tracking (AZT) en RAM**: absorbe deriva térmica o mecánica lenta en vacío **sin escribir en flash**, usando promedio de **6 muestras** (`samples=6`), ventana de seguimiento `HX711_ZERO_TRACK_G=6.0` (con salto entre lecturas `≤ 1.0 g`), suavizado EMA adaptativo para variaciones `< 3.0 g` y banda muerta en cero `HX711_DEADBAND_G=2.5`. Los acumuladores internos se reinician limpiamente tras ejecutar `tare`, `cal:` o `factor:`.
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
- `GET /api/status` — estado MQTT, telemetría de riego (incluyendo `pressure_hpa`, `altitude_m`, `sea_level_hpa`, `baro_temp`, `baro_sensor`, cálculo de VPD e historial) y de balanza.
- `GET /api/scale/status` — telemetría e historial específicos de la balanza HX711.
- `POST /api/command` — publica `{"command": "..."}` en `fadena/riego/cmd`.
- `POST /api/scale/command` — publica `{"command": "..."}` en `fadena/balanza/cmd`.
- `GET /ota/*` — sirve `manifest.json`, `riego/main.py` y `balanza/main.py`.
- `GET /api/mobile/Mobile_FADENA.apk` — descarga directa del APK debug compilado.
- Si el puerto `:8000` ya está en uso (`EADDRINUSE`), `api-server.mjs` registra que reutilizará la instancia existente y finaliza limpiamente con código `0`.

En la vista de **Riego** de la web Astro se muestran **Presión atmosférica (`hPa`)**, **Altitud estimada (`m`)** (junto con el `QNH` activo si está disponible) y **Sensor barométrico**, tanto por **Wi-Fi** (`/api/status`) como por **Web BLE** (`0x2A6D` presión y `0x2A6C` altitud), además de la tarjeta **Calibrar altitud** (**📏 Calibrar Altitud**, que envía `alt:<metros>`). En la vista de **Peso**, Web BLE soporta de forma unificada tanto `ESP32-Balanza-IoT` como `ESP32-Riego-IoT` (`0x181D`).

*(Si en algún entorno sin acceso al broker necesitas pasar credenciales propias, definí `MQTT_BROKER`, `MQTT_PORT`, `MQTT_USER` y `MQTT_PASS` en `.env` sin subir contraseñas reales al repositorio.)*

### 3 formas de actualizar el ESP32-S3 por OTA desde la pestaña `📡 Actualizaciones OTA`
1. **Descargar `main.py` / ver código**: descarga directa de `esp32-riego-main.py` o `esp32-balanza-main.py`.
2. **OTA HTTP vía MQTT (`ota:<url>`)**: envía el comando `ota:http://<IP-DE-TU-PC>:8000/ota/riego/main.py` (o `/ota/balanza/main.py`). **Usá siempre la IP LAN de la PC y nunca `localhost`**, ya que el ESP32 no puede alcanzar `localhost`.
3. **WebREPL directo desde el navegador (`ws://<IP-ESP32>:8266`)**: ingresá la IP local del ESP32-S3 y tu `TU_WEBREPL_PASS` (definida en el `.env` de la flash del ESP32). Requiere abrir la web por `http://` en la red local (no `https://`).

---

## 5. Integración con Home Assistant (`HomeAssistant/`)

La guía paso a paso para estudiantes y el archivo YAML listo para pegar están en:
- [HomeAssistant/README.md](HomeAssistant/README.md) — instrucciones completas de configuración y resolución de problemas.
- [HomeAssistant/mqtt_fadena.yaml](HomeAssistant/mqtt_fadena.yaml) — 12 entidades agrupadas bajo **`ESP32 FADENA`**.

### Puntos clave
- **TLS obligatorio en EMQX (`8883`):** en **Home Assistant → MQTT → `Otros ajustes`**, cambiar **Validación del certificado del bróker** de `Apagado` a **`Automático`** *(en Home Assistant 2026.x ya no existe el interruptor "Modo avanzado" del perfil)*.
- **Límite de 10 suscripciones en EMQX Cloud Serverless:** aunque los firmwares `v2.2.3` (`riego`, 12 entidades) y `v1.0.3` (`balanza`, 5 entidades) ya publican **Auto-Discovery** retenido en `homeassistant/.../config`, el broker Serverless bloquea más de 10 suscripciones por cliente (`Quota exceeded`, código MQTT 5 `151`).
  - **Con EMQX Cloud (Opción A):** desactivar **Habilitar descubrimiento** en la integración MQTT de HA, recargar y copiar [HomeAssistant/mqtt_fadena.yaml](HomeAssistant/mqtt_fadena.yaml) en `configuration.yaml` (solo consume **2 suscripciones**).
  - **Con Mosquitto local (Opción B):** apuntar el ESP32 al add-on Mosquitto de Home Assistant y dejar el Auto-Discovery activado para que el dispositivo aparezca solo sin editar YAML.
