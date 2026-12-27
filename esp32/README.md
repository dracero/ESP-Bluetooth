# Firmwares ESP32 (`esp32/`) — Riego + Relé 5V 80mA y Balanza 5 kg HX711

Esta carpeta contiene los dos firmwares MicroPython autocontenidos con **actualización OTA** (HTTP `ota:<url>` y WebREPL puerto `8266`), **MQTT TLS** y **Bluetooth Low Energy (BLE)** para los nodos ESP32 del proyecto `Mobile_FADENA`.

---

## 1. Firmware unificado de Riego + Barómetro + Balanza (`esp32/riego/main.py` · `v2.2.0`)

Monitorea temperatura y humedad con **DHT22** (`GPIO 15`), **sensor barométrico I2C (BMP180 / BMP280 / BME280)** para presión (`hPa`) y altitud (`m`), **balanza 5 kg HX711** (`DT=GPIO 4`, `SCK=GPIO 5`), y controla un **relé de 5V y 80mA** (`GPIO 16`). Expone ambos servicios BLE (`0x181A` y `0x181D`) y ambos topics MQTT (`fadena/riego/*` y `fadena/balanza/*`).

### Conexión del sensor barométrico I2C de 5 patas (`BMP180` GY-68 / variantes)

| Pata del sensor (5 pines) | Conexión en ESP32 clásico | Conexión en ESP32-S3 |
|---|---|---|
| `VIN` / `VCC` | `3V3` *(o `5V` solo si tiene regulador `VIN`)* | `3V3` |
| `3.3V` *(si trae 2 positivos)* | **Dejar sin conectar** (usar `3.3V` en lugar de `VIN` solo si se alimenta directo a 3.3V) | **Dejar sin conectar** |
| `GND` | `GND` | `GND` |
| `SCL` | `GPIO 22` (`I2C_SCL_PIN=22`) | `GPIO 9` (`I2C_SCL_PIN=9`) |
| `SDA` | `GPIO 21` (`I2C_SDA_PIN=21`) | `GPIO 8` (`I2C_SDA_PIN=8`) |

*(Si tu módulo de 5/6 patas fuera `BMP280`/`BME280` con `CSB` y `SDO`: conectar `VCC→3V3`, `GND→GND`, `SCL`, `SDA`, y `CSB→3V3` para modo I2C; `SDO` puede quedar libre o a `GND` para `0x76` / `3V3` para `0x77`.)*

> **Nota ESP32-S3**: en ESP32-S3 `GPIO 26`–`37` están reservados para Flash/PSRAM interna y `GPIO 19`/`20` se usan para USB nativo. Los pines por defecto elegidos (`15`, `16`, `4`, `5`) están libres en headers de ESP32-S3 y también en ESP32 clásico.
>
> **Nota de alimentación `5Vin` en ESP32-S3 N16R8**: la pata `5Vin` es solo entrada (lleva un diodo de protección que bloquea la salida de `5V` del USB). Para alimentar el relé de 5V, usar una fuente externa de `5V` (p. ej. cargador USB de `5V`: rojo `+5V` a `5Vin` y a `VCC` del relé, negro `GND` a `GND` del ESP32-S3 y del relé; no conectar el USB de la PC al mismo tiempo).

### Advertencia eléctrica para Relé 5V / 80mA

> **NUNCA conectes directamente la bobina de un relé de 5V / 80mA a un pin GPIO del ESP32.**
> Los GPIO del ESP32 trabajan a **3.3V** y soportan un máximo de **12–20 mA**. Conectar la bobina directo puede dañar el pin o reiniciar el microcontrolador por caída de tensión.

Usa cualquiera de estas dos etapas de potencia:

#### Opción A: Módulo Relé 5V `JQC3F-05VDC-C` (`VCC | GND | IN`, recomendado)
Orden real de pines en el módulo: `VCC` (junto al LED verde) · `GND` (al medio) · `IN` (junto al LED rojo).

| Pin Módulo Relé | Conexión ESP32-S3 / Fuente 5V |
|---|---|
| `VCC` | Fuente **+5V** (junto con `5Vin` si alimentás sin USB) |
| `GND` | `GND` común con ESP32-S3 |
| `IN` | `GPIO 16` (`RELAY_PIN=16`) |

Configuración por defecto en `v2.0.3` (corta la corriente de base del transistor PNP 5V usando alta impedancia `Pin.IN` al apagar, evitando que `5V - 3.3V = 1.7V` lo deje siempre encendido):
```env
RELAY_PIN=16
RELAY_ACTIVE_LOW=true
RELAY_OPEN_DRAIN=true
```

#### Opción B: Relé suelto 5V 80mA con transistor NPN + diodo flyback
Si usas un relé discreto de 5V 80mA:
1. `GPIO 16` → resistencia `1 kΩ` → **Base** de un transistor NPN (`2N2222`, `BC337` o `TIP122`).
2. **Emisor** del transistor → `GND`.
3. **Colector** del transistor → un extremo de la bobina del relé.
4. Otro extremo de la bobina → `+5V`.
5. Diodo **1N4007** en antiparalelo sobre la bobina (cátodo con franja a `+5V`, ánodo al Colector) para absorber picos inductivos.

Configuración en `.env`:
```env
RELAY_PIN=16
RELAY_ACTIVE_LOW=false
```

### Características BLE y MQTT (`riego`)
- **BLE**: `ESP32-Riego-IoT`, Servicio `0x181A` (`0x2A6E` Temp, `0x2A6F` Humedad, `a0010002-fada-4e41-8000-00805f9b34fb` lectura/escritura de relé).
- **MQTT**: publica en `fadena/riego/estado`, escucha comandos en `fadena/riego/cmd`: `regar`, `no_regar`, `relay:on`, `relay:off`, `relay:high`, `relay:low`, `relay:od`, `relay:pp`, `relay:pin:<n>`, `relay:test`, `reset`, `ota:<url>`.
- **Persistencia**: `relay:high`, `relay:low`, `relay:od`, `relay:pp` y `relay:pin:<n>` se guardan en `relay_cfg.json`.
- **Seguridad**: al arrancar inicializa `GPIO 16` en estado apagado seguro (`Pin.IN` alta impedancia cuando `RELAY_ACTIVE_LOW=true` y `RELAY_OPEN_DRAIN=true`) y apaga automáticamente tras `RELAY_MAX_ON_SEC` segundos (1800s por defecto).

---

## 2. Firmware de Balanza 5 kg (`esp32/balanza/main.py`)

Diseñado para el **Kit Balanza hasta 5 kg DIY con celda de carga + módulo ADC HX711 (24 bits)**.

### Cableado Celda de Carga 5 kg → HX711 → ESP32

| Color cable Celda 5 kg | Terminal HX711 |
|---|---|
| Rojo (`E+`) | `E+` |
| Negro (`E-`) | `E-` |
| Blanco (`A-`) | `A-` |
| Verde (`A+`) | `A+` |

| Pin HX711 | Pin ESP32 |
|---|---|
| `VCC` | `3V3` |
| `GND` | `GND` |
| `DT` (DOUT) | `GPIO 4` (`HX711_DT_PIN=4`) |
| `SCK` (PD_SCK) | `GPIO 5` (`HX711_SCK_PIN=5`) |

### Calibración rápida
1. Sin nada sobre la balanza, envía el comando `tare` (desde la app móvil, web Astro o MQTT `fadena/balanza/cmd`).
2. Coloca un peso conocido (por ejemplo `1000` g = 1 kg) y envía `cal:1000`.
3. El offset y el `scale_factor` quedan guardados en `scale_cal.json` dentro de la flash del ESP32.

### Características BLE y MQTT (`balanza`)
- **BLE**: `ESP32-Balanza-IoT`, Servicio `0x181D` (`0x2A9D` peso en décimas de gramo `<iB` + flags `stable`/`overload`, `a0010001-fada-4e41-8000-00805f9b34fb` comandos UTF-8).
- **MQTT**: publica en `fadena/balanza/estado`, escucha comandos en `fadena/balanza/cmd`: `tare`, `cal:<gramos>`, `factor:<valor>`, `reset`, `ota:<url>`.

---

## 3. Actualización OTA (HTTP y WebREPL)

1. Copia `esp32/.env.example` como `.env` dentro de la flash del ESP32 (con `CLIENT_ID` y `WEBREPL_PASS`).
2. **OTA vía Web Astro (WebREPL puerto `8266`)**: abre la pestaña **Actualizaciones OTA** en la web Astro (`web/`), ingresa la IP del ESP32 y tu `WEBREPL_PASS` y envía `riego/main.py` o `balanza/main.py` directo por Wi-Fi.
3. **OTA vía HTTP (`ota:<url>`)**: desde la misma web Astro puedes copiar la URL `/ota/riego/main.py` o `/ota/balanza/main.py` y enviarla como comando `ota:<url>` por MQTT. El ESP32 descarga el archivo, valida sintaxis con `compile()`, lo guarda y se reinicia.
