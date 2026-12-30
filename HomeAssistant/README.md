# Integración de Mobile_FADENA con Home Assistant (Guía para estudiantes)

Esta carpeta contiene la configuración lista para integrar el **ESP32-S3 (`v2.2.3`)** —con sensores **DHT22**, **BMP280/BMP180/BME280**, **balanza HX711 (5 kg)** y **relé 5V / 80mA**— en **Home Assistant** mediante **MQTT**.

- [mqtt_fadena.yaml](mqtt_fadena.yaml) — Bloque YAML con las **12 entidades** agrupadas bajo el dispositivo **`ESP32 FADENA`**.

---

## Arquitectura

El ESP32-S3 se comunica con el broker MQTT TLS **EMQX Cloud** (`8883`):

| Dirección | Tópico | Frecuencia | Contenido |
| --- | --- | --- | --- |
| Publica (ESP32 → HA) | `fadena/riego/estado` | ~10 s | `temp`, `humidity`, `pressure_hpa`, `altitude_m`, `sea_level_hpa`, `baro_sensor`, `irrigation_active`, `hx711_ok`, `ip`, `firmware_version` |
| Publica (ESP32 → HA) | `fadena/balanza/estado` | ~2 s | `weight_g`, `weight_kg`, `raw`, `offset`, `scale_factor`, `stable`, `overload`, `firmware_version` |
| Escucha (HA → ESP32) | `fadena/riego/cmd` | Al instante | `regar`, `no_regar`, `alt:<metros>`, `qnh:<hPa>`, `relay:*`, `reset`, `ota:<url>` |
| Escucha (HA → ESP32) | `fadena/balanza/cmd` | Al instante | `tare`, `cal:<gramos>`, `factor:<valor>`, `reset`, `ota:<url>` |
| Auto-Discovery *(retenido)* | `homeassistant/<tipo>/<CLIENT_ID>/<entidad>/config` | Al conectar | Configuraciones automáticas para brokers sin límite de suscripciones (ej. Mosquitto local) |

---

## Paso 1: Conectar Home Assistant a EMQX Cloud (TLS `8883`)

1. En Home Assistant, ir a **Ajustes → Dispositivos y servicios → Añadir integración → MQTT**.
2. Completar los campos principales:
   - **Bróker:** `af18b151.ala.eu-central-1.emqxsl.com` *(sin `mqtts://`, sin `:8883` y sin espacios)*
   - **Puerto:** `8883`
   - **Protocolo MQTT:** `5` *(o `3.1.1`; ambos están soportados por EMQX Cloud)*
   - **Nombre de usuario:** `fadena`
   - **Contraseña:** consultar el archivo `.env` cargado en el ESP32 o los datos entregados por el docente *(nunca se guarda en el repositorio ni en los README)*.
3. Desplegar la sección **`Otros ajustes`**:
   - **ID de cliente:** dejarlo **vacío** *(nunca usar `fadena_id_riego`, porque desconectaría al ESP32)*.
   - **Utilizar un certificado de cliente:** **apagado**.
   - **Validación del certificado del bróker:** cambiar de `Apagado` a **`Automático`**.
   - **Ruta del archivo de certificado de CA personalizado:** dejarla **vacía**.
   - **Ignorar la validación del certificado del bróker:** **apagado** *(el certificado DigiCert de EMQX es válido; activarlo solo si tu entorno local no confía en la CA)*.
4. Hacer clic en **Enviar**.

> **¿Por qué es obligatorio cambiar `Validación del certificado del bróker` a `Automático`?**  
> Si queda en `Apagado`, Home Assistant intenta abrir una conexión **sin cifrado TLS** contra el puerto `8883` y EMQX la rechaza con el error *"No se pudo conectar"*.
>
> **Nota sobre Home Assistant 2026.x:** el antiguo interruptor *"Modo avanzado"* del perfil de usuario fue eliminado en versiones recientes; todas estas opciones ya aparecen directamente dentro de **`Otros ajustes`**.

### Verificar que llegan datos en vivo
En **Ajustes → Dispositivos y servicios → MQTT → Configurar → Escuchar un tema**, escribir:
```text
fadena/+/estado
```
y tocar **Empezar a escuchar**. En unos segundos vas a ver los JSON en vivo de temperatura/presión y de peso.

---

## Paso 2: Cargar las entidades en Home Assistant (Opción A — EMQX Cloud)

> **Importante — Límite de EMQX Cloud Serverless:**  
> El plan Serverless de EMQX impone un límite duro de **10 suscripciones por cliente** (a partir de la #11 devuelve `Quota exceeded`, código MQTT 5 `151`).  
> El **Auto-Discovery** de Home Assistant abre más de 60 suscripciones (`alarm_control_panel`, `binary_sensor`, `button`, ..., `sensor`, `switch`) y agota el cupo antes de llegar a `sensor` y `switch`, por eso **no aparece ningún dispositivo** aunque el ESP32 publique bien sus mensajes retenidos.
>
> La solución con EMQX Cloud es desactivar el descubrimiento automático y declarar las entidades con [mqtt_fadena.yaml](mqtt_fadena.yaml), que usa **solo 2 suscripciones** (`fadena/riego/estado` y `fadena/balanza/estado`).

### 2.1 Desactivar "Habilitar descubrimiento" en Home Assistant
1. Ir a **Ajustes → Dispositivos y servicios → MQTT**.
2. Tocá el engranaje **⚙️** (o **`Configuración de MQTT`**).
3. **Desactivá "Habilitar descubrimiento"** (*Enable discovery*) y guardá.
4. En los tres puntitos **`⋮`** de `af18b151.ala.eu-central-1.emqxsl.com`, tocá **Recargar** para liberar las 10 suscripciones en EMQX.

### 2.2 Ubicar tu `configuration.yaml`
Según cómo tengas instalado Home Assistant:

- **Home Assistant OS / Supervised:** instalar el complemento (*Add-on*) **File editor** o **Studio Code Server** desde **Ajustes → Complementos → Tienda**, abrir la interfaz web y elegir `configuration.yaml` (`/config/configuration.yaml` o `/homeassistant/configuration.yaml`).
- **Docker:** está en la carpeta del host montada como `/config`. Para encontrar la ruta exacta:
  ```bash
  docker inspect homeassistant --format '{{range .Mounts}}{{.Source}} -> {{.Destination}}{{println}}{{end}}'
  ```
- **Home Assistant Core (Python):** `~/.homeassistant/configuration.yaml`.

### 2.3 Copiar `mqtt_fadena.yaml`
Copiá el contenido de [mqtt_fadena.yaml](mqtt_fadena.yaml) al final de tu `configuration.yaml`.  
*(Si ya tenés una clave `mqtt:` en el archivo, agregá las secciones `sensor:`, `binary_sensor:`, `switch:`, `number:` y `button:` debajo de la existente sin repetir `mqtt:`.)*

### 2.4 Comprobar y recargar
1. Ir a **Herramientas para desarrolladores → YAML**.
2. Tocá **Comprobar configuración** (debe indicar que es válida).
3. Tocá **Entidades MQTT configuradas manualmente** *(o reiniciá Home Assistant)*.

En pocos segundos aparecerá el dispositivo **`ESP32 FADENA`** con las **12 entidades** en **Ajustes → Dispositivos y servicios → MQTT → Dispositivos**.

---

## Alternativa (Opción B — Auto-Discovery automático sin YAML con Mosquitto local)

Los firmwares del repositorio ya incluyen **Home Assistant MQTT Auto-Discovery** habilitado por defecto (`HA_DISCOVERY_ENABLED=true`, `HA_DISCOVERY_PREFIX=homeassistant` en `esp32/.env.example`):

- `esp32/riego/main.py` (`v2.2.3`) publica **12 configuraciones retenidas** en `homeassistant/<component>/<CLIENT_ID>/<obj_id>/config`.
- `esp32/balanza/main.py` (`v1.0.3`) publica **5 configuraciones retenidas** para la placa standalone.

Si preferís que el dispositivo aparezca **automáticamente sin editar `configuration.yaml`**:
1. Instalá el complemento oficial **Mosquitto broker** dentro de Home Assistant (no tiene límite de 10 suscripciones).
2. En el archivo `.env` dentro de la flash del ESP32, cambiá `MQTT_BROKER` a la IP local de tu Home Assistant (puerto `1883` o el configurado en Mosquitto) y sus credenciales.
3. En la integración MQTT de Home Assistant, conectá al broker local y dejá **Habilitar descubrimiento** activado.

Apenas reinicie el ESP32, **`ESP32 FADENA`** aparecerá solo con todas sus entidades.

---

## Entidades creadas (`ESP32 FADENA`)

| Entidad | Tipo | Tópico | Función |
| --- | --- | --- | --- |
| `FADENA Temperatura` | `sensor` | `fadena/riego/estado` | Temperatura en `°C` (DHT22 o barómetro de respaldo) |
| `FADENA Humedad` | `sensor` | `fadena/riego/estado` | Humedad relativa en `%` |
| `FADENA Presión atmosférica` | `sensor` | `fadena/riego/estado` | Presión local en `hPa` (BMP280/BMP180/BME280) |
| `FADENA Altitud` | `sensor` | `fadena/riego/estado` | Altitud barométrica en `m` |
| `FADENA Presión referencia QNH` | `sensor` *(diagnostic)* | `fadena/riego/estado` | Presión de referencia a nivel del mar (`sea_level_hpa`) |
| `FADENA Peso (g)` | `sensor` | `fadena/balanza/estado` | Peso actual en gramos (HX711) |
| `FADENA Peso (kg)` | `sensor` | `fadena/balanza/estado` | Peso actual en kilogramos (HX711) |
| `FADENA Sobrecarga balanza` | `binary_sensor` | `fadena/balanza/estado` | Alerta `ON` si supera los `5000 g` |
| `FADENA Riego` | `switch` | `fadena/riego/estado` / `cmd` | Enciende (`regar`) o apaga (`no_regar`) el relé 5V |
| `FADENA Calibrar altitud real` | `number` *(config)* | `fadena/riego/cmd` | Envía `alt:<metros>` para ajustar el `QNH` real |
| `FADENA Tarar balanza (0 g)` | `button` *(config)* | `fadena/balanza/cmd` | Envía `tare` para poner la balanza a `0 g` |
| `FADENA Reiniciar ESP32` | `button` *(config)* | `fadena/riego/cmd` | Envía `reset` para reiniciar la placa |

---

## Resolución rápida de problemas

| Síntoma | Causa probable | Solución |
| --- | --- | --- |
| *"No se pudo conectar"* al configurar MQTT | `Validación del certificado del bróker` quedó en `Apagado` | Abrir **`Otros ajustes`** y cambiarla a **`Automático`** |
| Conectó, pero **0 dispositivos** en MQTT | EMQX Serverless superó el tope de 10 suscripciones por Auto-Discovery | Desactivar **Habilitar descubrimiento**, recargar MQTT y cargar [mqtt_fadena.yaml](mqtt_fadena.yaml) *(o usar Mosquitto local)* |
| **Altitud negativa** | Presión local mayor a `1013.25 hPa` (alta presión) | Ingresar tu altura real en **`FADENA Calibrar altitud real`** (ej. `14` m) |
| Un sensor muestra `Desconocido` | El ESP32 está reiniciando o esperando su primera lectura | Esperar 10–15 s o comprobar con **Escuchar un tema** en `fadena/+/estado` |
