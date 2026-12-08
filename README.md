# Mobile_FADENA — App Nativa Android (Kotlin + Jetpack Compose)

Aplicación nativa Android para monitorear **Temperatura** y **Humedad** del **ESP32-S3** y controlar el sistema de riego mediante dos modos de conexión independientes: **Wi-Fi (Backend FastAPI)** y **Bluetooth Low Energy (BLE)**.

---

## Qué hace este programa

### 1. Interfaz y estado general (`MainActivity.kt`, `SensorViewModel.kt`)
- Interfaz moderna en tema oscuro construida con **Jetpack Compose** y **Material 3** (`minSdk = 23`, `targetSdk = 35`).
- Muestra un indicador de estado en tiempo real (`● En línea` / `○ Offline`) y mensajes descriptivos de conexión.
- Permite alternar en cualquier momento entre **Wi-Fi (Backend)** y **Bluetooth (BLE)**.
- Muestra tarjetas principales para **Temperatura (`°C`)** y **Humedad (`%`)**.

### 2. Modo Wi-Fi — Backend FastAPI (`WifiSensorClient.kt`)
- Se conecta por HTTP al backend configurado en la app (por defecto `http://192.168.0.86:8000`, editable desde la pantalla).
- Consulta `GET /api/status` automáticamente cada **4 segundos** (y de forma manual con el botón **"Conectar / Actualizar Wi-Fi"**).
- Lee y muestra desde el JSON del servidor:
  - **Temperatura**, **Humedad** y **VPD** (`vpd_kpa` en `kPa`).
  - **Estado de la bomba / relay** (`ACTIVA` o `APAGADA` según `irrigation_active`).
  - **Estado de conexión MQTT** (`MQTT OK` / `MQTT offline`).
  - **Ubicación** (`location.name`).
  - **Última decisión IA** (`last_pipeline.orchestrator.reasoning`).
- Permite controlar el riego manualmente enviando `POST /api/command` con JSON `{"command": "..."}`:
  - Botón **Regar** → envía `"regar"`.
  - Botón **Detener** → envía `"no_regar"`.
  - Tras enviar el comando, refresca automáticamente el estado desde `/api/status` y muestra la confirmación en pantalla.

### 3. Modo Bluetooth Low Energy — BLE directo (`BleSensorClient.kt`)
- Funciona sin necesidad de Wi-Fi ni servidor backend, conectándose directamente al ESP32-S3.
- Solicita en tiempo de ejecución los permisos BLE correspondientes según la versión de Android:
  - **Android 12+ (API 31+)**: `BLUETOOTH_SCAN` y `BLUETOOTH_CONNECT`.
  - **Android 11 o inferior**: `ACCESS_FINE_LOCATION`, `BLUETOOTH` y `BLUETOOTH_ADMIN`.
- Escanea durante un máximo de 12 segundos buscando el dispositivo **`ESP32-Riego-IoT`**.
- Se conecta por GATT (`TRANSPORT_LE`) al servicio estándar **Environmental Sensing** (`0x181A`) y lee cada **5 segundos** (encadenando temperatura y humedad):
  - `0x2A6E` (**Temperatura**): entero de 16 bits con signo en little-endian dividido por `100.0` (`°C`).
  - `0x2A6F` (**Humedad**): entero de 16 bits sin signo en little-endian dividido por `100.0` (`%`).

---

## Estructura del proyecto Android

- `app/src/main/java/com/fadena/mobile/MainActivity.kt`: UI en Jetpack Compose, manejo de permisos BLE y controles de usuario.
- `app/src/main/java/com/fadena/mobile/SensorViewModel.kt`: estado reactivo (`StateFlow<SensorUiState>`), ciclo de polling Wi-Fi y coordinación con BLE.
- `app/src/main/java/com/fadena/mobile/WifiSensorClient.kt`: cliente HTTP (`HttpURLConnection`) para `GET /api/status` y `POST /api/command`.
- `app/src/main/java/com/fadena/mobile/BleSensorClient.kt`: escáner y cliente GATT BLE para `ESP32-Riego-IoT`.
- `app/src/main/AndroidManifest.xml`: permisos de red (`INTERNET`, `ACCESS_NETWORK_STATE`), permisos BLE y `usesCleartextTraffic="true"` para HTTP local.

---

## Cómo compilar e instalar la app Android

1. Abre la carpeta `/run/media/dracero/DiscoMecanico1/AIProjects/Mobile_FADENA` en **Android Studio** (Ladybug / Koala o superior).
2. Espera a que Gradle sincronice las dependencias.
3. Conecta tu teléfono Android por USB (con **Depuración USB** activa) y presiona **Run ▶** (o **Build > Build APK(s)**).

---

## Cómo se actualizó el ESP32-S3 usando WebREPL (OTA por Wi-Fi)

El firmware MicroPython del ESP32-S3 y el cliente local de WebREPL están en el proyecto hermano [`../EPS32-First`](../EPS32-First).

Una vez que el ESP32-S3 se conecta a la red Wi-Fi, habilita **MicroPython WebREPL** en el puerto **`8266`** usando la contraseña `WEBREPL_PASS` (de 4 a 9 caracteres) definida en el archivo `.env` guardado en la flash del microcontrolador. La PC y el ESP32-S3 deben estar en la misma red Wi-Fi.

### Opción A: Desde la terminal con `webrepl_cli.py` (recomendada)

Desde la carpeta `EPS32-First`, se envían los archivos directamente por Wi-Fi indicando la IP local del ESP32-S3 (por ejemplo `192.168.0.37`):

```bash
# Subir el código actualizado como /main.py en el ESP32-S3:
python3 webrepl/webrepl_cli.py -p TU_WEBREPL_PASS esp32-temp.py 192.168.0.37:/main.py

# (Opcional) Subir un .env actualizado:
python3 webrepl/webrepl_cli.py -p TU_WEBREPL_PASS .env 192.168.0.37:/.env
```

Después de subir el archivo, hay que reiniciar la placa para que ejecute el nuevo `main.py` (por ejemplo desde el botón **"Reiniciar ESP32"** de la app web en Astro o enviando `reset` al topic MQTT `fadena/riego/cmd`).

### Opción B: Desde el navegador con `webrepl/webrepl.html`

1. Abrí el cliente local `webrepl/webrepl.html` en el navegador (no uses `https://micropython.org/webrepl/` porque los navegadores bloquean conexiones `ws://` dentro de páginas `https://`):
   ```bash
   xdg-open webrepl/webrepl.html
   ```
2. En el cuadro de texto superior izquierdo **dentro de la página** (no en la barra de direcciones del navegador), ingresá la dirección WebSocket del ESP32-S3:
   ```text
   ws://192.168.0.37:8266
   ```
3. Hacé clic en **Connect**, escribí tu `WEBREPL_PASS` cuando pida `Password:` y presioná **Enter**.
4. Usá el panel derecho (**Send a file**) para subir `esp32-temp.py` (o `.env`) y luego ejecutá en la consola interactiva de WebREPL:
   ```python
   import machine; machine.reset()
   ```
