"""
ESP32 + HX711 + Celda de carga hasta 5 kg - Firmware MicroPython autocontenido
con MQTT TLS, BLE GATT (Weight Scale 0x181D) y actualización OTA (HTTP + WebREPL).
"""

import gc
import os
import ssl
import struct
import time
import network
import ujson
from machine import Pin
from umqtt.simple import MQTTClient

FIRMWARE_TYPE = "balanza"
FIRMWARE_VERSION = "1.0.3"

CAL_FILE = "scale_cal.json"
SCALE_CMD_UUID_STR = "a0010001-fada-4e41-8000-00805f9b34fb"


def _load_device_env(path=".env"):
    env = {}
    try:
        with open(path, "r") as f:
            for line in f:
                line = line.strip()
                if not line or line.startswith("#") or "=" not in line:
                    continue
                k, v = line.split("=", 1)
                k, v = k.strip(), v.strip()
                if len(v) >= 2 and v[0] == v[-1] and v[0] in ('"', "'"):
                    v = v[1:-1]
                env[k] = v
    except OSError:
        pass
    return env


_dev_env = _load_device_env()

WIFI_SSID = _dev_env.get("WIFI_SSID", "Wokwi-GUEST")
WIFI_PASSWORD = _dev_env.get("WIFI_PASSWORD", "")

MQTT_BROKER = _dev_env.get("MQTT_BROKER", "af18b151.ala.eu-central-1.emqxsl.com")
MQTT_PORT = int(_dev_env.get("MQTT_PORT", "8883"))
MQTT_USER = _dev_env.get("MQTT_USER", "fadena")
MQTT_PASS = _dev_env.get("MQTT_PASS", "Junin2005*")
CLIENT_ID = _dev_env.get("CLIENT_ID", "fadena_id_balanza")
WEBREPL_PASS = _dev_env.get("WEBREPL_PASS", "")

TOPIC_SUB = _dev_env.get("TOPIC_SUB", "fadena/balanza/cmd").encode("utf-8")
TOPIC_PUB = _dev_env.get("TOPIC_PUB", "fadena/balanza/estado").encode("utf-8")

HX711_DT_PIN = int(_dev_env.get("HX711_DT_PIN", "4"))
HX711_SCK_PIN = int(_dev_env.get("HX711_SCK_PIN", "5"))
HX711_SCALE_FACTOR = float(_dev_env.get("HX711_SCALE_FACTOR", "420.0"))
HX711_MAX_CAPACITY_G = float(_dev_env.get("HX711_MAX_CAPACITY_G", "5000.0"))
HX711_ZERO_TRACK_G = float(_dev_env.get("HX711_ZERO_TRACK_G", "6.0"))
HX711_DEADBAND_G = float(_dev_env.get("HX711_DEADBAND_G", "2.5"))
HA_DISCOVERY_ENABLED = str(_dev_env.get("HA_DISCOVERY_ENABLED", "true")).strip().lower() in ("1", "true", "yes", "si", "on")
HA_DISCOVERY_PREFIX = _dev_env.get("HA_DISCOVERY_PREFIX", "homeassistant").strip("/")
PUBLISH_INTERVAL_SEC = int(_dev_env.get("PUBLISH_INTERVAL_SEC", "2"))
BLE_NAME = _dev_env.get("BLE_NAME", "ESP32-Balanza-IoT")


class HX711:
    """Self-contained 24-bit ADC driver for HX711 load cell amplifier (Channel A, Gain 128)."""

    def __init__(self, dt_pin, sck_pin, scale_factor=420.0):
        self.dt = Pin(dt_pin, Pin.IN)
        self.sck = Pin(sck_pin, Pin.OUT, value=0)
        self.offset = 0
        self.scale_factor = scale_factor if scale_factor != 0 else 420.0
        self.tare_applied = False

    def is_ready(self):
        return self.dt.value() == 0

    def wait_ready(self, timeout_ms=500):
        deadline = time.ticks_add(time.ticks_ms(), timeout_ms)
        while not self.is_ready():
            if time.ticks_diff(deadline, time.ticks_ms()) <= 0:
                return False
            time.sleep_ms(2)
        return True

    def read_raw(self, timeout_ms=500):
        if not self.wait_ready(timeout_ms):
            raise OSError("HX711 timeout waiting for DT low")

        value = 0
        for _ in range(24):
            self.sck.value(1)
            time.sleep_us(1)
            value = (value << 1) | self.dt.value()
            self.sck.value(0)
            time.sleep_us(1)

        # 25th pulse selects Channel A, Gain 128 for next conversion
        self.sck.value(1)
        time.sleep_us(1)
        self.sck.value(0)
        time.sleep_us(1)

        if value & 0x800000:
            value -= 0x1000000
        return value

    def read_average(self, samples=8):
        readings = []
        for _ in range(max(1, samples)):
            readings.append(self.read_raw())
        if len(readings) >= 4:
            readings.sort()
            readings = readings[1:-1]
        return sum(readings) / len(readings)

    def tare(self, samples=12):
        self.offset = int(round(self.read_average(samples)))
        self.tare_applied = True
        return self.offset

    def get_grams(self, samples=6):
        raw = self.read_average(samples)
        net = raw - self.offset
        grams = net / self.scale_factor
        return round(grams, 2), int(round(raw))

    def calibrate(self, known_grams, samples=12):
        if known_grams <= 0:
            raise ValueError("Known calibration weight must be > 0 g")
        raw = self.read_average(samples)
        net = raw - self.offset
        if abs(net) < 10:
            raise ValueError("Net ADC delta too small; place weight on scale")
        self.scale_factor = round(net / float(known_grams), 4)
        return self.scale_factor

    def load_calibration(self, path=CAL_FILE):
        try:
            with open(path, "r") as f:
                data = ujson.loads(f.read())
            if "offset" in data:
                self.offset = int(data["offset"])
                self.tare_applied = True
            if "scale_factor" in data and float(data["scale_factor"]) != 0:
                self.scale_factor = float(data["scale_factor"])
            print(f"Loaded calibration: offset={self.offset}, factor={self.scale_factor}")
            return True
        except Exception:
            return False

    def save_calibration(self, path=CAL_FILE):
        try:
            with open(path, "w") as f:
                f.write(ujson.dumps({
                    "offset": self.offset,
                    "scale_factor": self.scale_factor,
                }))
            return True
        except Exception as e:
            print(f"Calibration save error: {e}")
            return False


_ble = None
_ble_weight_handle = None
_ble_cmd_handle = None
_ble_conn_handle = None
_ble_pending_cmds = []
_mqtt_pending_cmds = []
_ota_started = False


def start_webrepl():
    """Start WebREPL for OTA file uploads on port 8266 when WEBREPL_PASS is set."""
    global _ota_started
    if _ota_started or not WEBREPL_PASS:
        return
    try:
        import webrepl
        webrepl.start(password=WEBREPL_PASS)
        _ota_started = True
        print("OTA (WebREPL) enabled on port 8266")
    except Exception as e:
        print(f"OTA (WebREPL) failed to start: {e}")


def start_ble():
    """Start BLE advertising + Weight Scale GATT service (0x181D)."""
    global _ble, _ble_weight_handle, _ble_cmd_handle, _ble_conn_handle
    try:
        import ubluetooth
        _ble = ubluetooth.BLE()
        _ble.active(True)
        weight_service = (
            ubluetooth.UUID(0x181D),
            (
                (ubluetooth.UUID(0x2A9D), ubluetooth.FLAG_READ | ubluetooth.FLAG_NOTIFY),
                (
                    ubluetooth.UUID(SCALE_CMD_UUID_STR),
                    ubluetooth.FLAG_WRITE | ubluetooth.FLAG_WRITE_NO_RESPONSE,
                ),
            ),
        )
        ((_ble_weight_handle, _ble_cmd_handle),) = _ble.gatts_register_services((weight_service,))
        _ble.gatts_write(_ble_weight_handle, struct.pack("<iB", 0, 0))

        name_bytes = BLE_NAME.encode("utf-8")
        adv_data = bytearray(b"\x02\x01\x06") + bytearray([len(name_bytes) + 1, 0x09]) + name_bytes

        def _ble_irq(event, data):
            global _ble_conn_handle
            # 1 = _IRQ_CENTRAL_CONNECT, 2 = _IRQ_CENTRAL_DISCONNECT, 3 = _IRQ_GATTS_WRITE
            if event == 1:
                _ble_conn_handle = data[0]
            elif event == 2:
                _ble_conn_handle = None
                try:
                    _ble.gap_advertise(500000, adv_data=adv_data)
                except Exception:
                    pass
            elif event == 3:
                _, attr_handle = data
                if attr_handle == _ble_cmd_handle:
                    try:
                        raw_cmd = _ble.gatts_read(_ble_cmd_handle)
                        _ble_pending_cmds.append(raw_cmd.decode("utf-8"))
                    except Exception:
                        pass

        _ble.irq(_ble_irq)
        _ble.gap_advertise(500000, adv_data=adv_data)
        print(f"BLE advertising + GATT (0x181D) active as: {BLE_NAME}")
    except Exception as e:
        print(f"BLE not available: {e}")


def update_ble_weight(weight_g, stable, overload):
    """Update BLE GATT 0x2A9D (<iB: tenths of gram int32 LE + status flags byte)."""
    if _ble is None or _ble_weight_handle is None:
        return
    try:
        flags = (1 if stable else 0) | (2 if overload else 0)
        payload = struct.pack("<iB", int(round(weight_g * 10)), flags)
        _ble.gatts_write(_ble_weight_handle, payload)
        if _ble_conn_handle is not None:
            _ble.gatts_notify(_ble_conn_handle, _ble_weight_handle, payload)
    except Exception:
        pass


def perform_ota(url):
    """Download new main.py over HTTP, validate syntax, write atomically, and reset."""
    print(f"Starting OTA update from: {url}")
    try:
        import machine
        import urequests
        gc.collect()
        resp = urequests.get(url)
        if resp.status_code != 200:
            print(f"OTA HTTP error: {resp.status_code}")
            resp.close()
            return
        code = resp.text
        resp.close()
        compile(code, "main.py", "exec")
        tmp_path = "main.py.new"
        with open(tmp_path, "w") as f:
            f.write(code)
        try:
            os.rename(tmp_path, "main.py")
        except OSError:
            with open("main.py", "w") as f:
                f.write(code)
            try:
                os.remove(tmp_path)
            except OSError:
                pass
        print("OTA update saved! Resetting ESP32...")
        time.sleep(1)
        machine.reset()
    except Exception as e:
        print(f"OTA failed: {e}")


def connect_wifi():
    """Connect to WiFi network."""
    print("Connecting to Wi-Fi...", end="")
    sta_if = network.WLAN(network.STA_IF)
    sta_if.active(True)
    sta_if.connect(WIFI_SSID, WIFI_PASSWORD)

    timeout = 100
    while not sta_if.isconnected() and timeout > 0:
        print(".", end="")
        time.sleep(0.1)
        timeout -= 1

    if sta_if.isconnected():
        print(" Connected!")
        print("Network config:", sta_if.ifconfig())
        return True
    print(" Failed to connect!")
    return False


def sub_cb(topic, msg):
    """Queue MQTT commands to be executed cleanly in the main loop."""
    print(f"Received: topic={topic}, msg={msg}")
    if topic == TOPIC_SUB:
        try:
            _mqtt_pending_cmds.append(msg.decode("utf-8"))
        except Exception:
            pass


def _process_command(cmd_text, scale):
    cmd = cmd_text.strip()
    lower = cmd.lower()
    if not cmd:
        return False

    if lower == "reset":
        print("Resetting ESP32...")
        import machine
        machine.reset()
    elif lower.startswith("ota:"):
        perform_ota(cmd[4:].strip())
    elif lower in ("tare", "tara"):
        try:
            offset = scale.tare(samples=12)
            scale.save_calibration()
            print(f"Tare completed: offset={offset}")
            return True
        except Exception as e:
            print(f"Tare failed: {e}")
    elif lower.startswith("cal:"):
        try:
            known_g = float(cmd.split(":", 1)[1].strip())
            factor = scale.calibrate(known_g, samples=12)
            scale.save_calibration()
            print(f"Calibration completed ({known_g} g): scale_factor={factor}")
            return True
        except Exception as e:
            print(f"Calibration failed: {e}")
    elif lower.startswith("factor:"):
        try:
            factor = float(cmd.split(":", 1)[1].strip())
            if factor != 0:
                scale.scale_factor = factor
                scale.save_calibration()
                print(f"Scale factor set to {factor}")
                return True
        except Exception as e:
            print(f"Factor update failed: {e}")
    else:
        print(f"Unknown command: {cmd}")
    return False


def publish_ha_discovery(client):
    """Publish retained Home Assistant MQTT Auto-Discovery configs for the standalone scale."""
    if not HA_DISCOVERY_ENABLED or not HA_DISCOVERY_PREFIX:
        return
    scale_state = TOPIC_PUB.decode("utf-8")
    scale_cmd = TOPIC_SUB.decode("utf-8")
    device = {
        "identifiers": [CLIENT_ID],
        "name": "ESP32 FADENA Balanza",
        "manufacturer": "FADENA IoT",
        "model": "ESP32-S3 (HX711 5 kg)",
        "sw_version": FIRMWARE_VERSION,
    }
    entities = [
        ("sensor", "weight_g", {
            "name": "Peso (g)",
            "state_topic": scale_state,
            "value_template": "{{ value_json.weight_g }}",
            "unit_of_measurement": "g",
            "device_class": "weight",
            "state_class": "measurement",
        }),
        ("sensor", "weight_kg", {
            "name": "Peso (kg)",
            "state_topic": scale_state,
            "value_template": "{{ value_json.weight_kg }}",
            "unit_of_measurement": "kg",
            "device_class": "weight",
            "state_class": "measurement",
        }),
        ("binary_sensor", "overload", {
            "name": "Sobrecarga balanza",
            "state_topic": scale_state,
            "value_template": "{{ 'ON' if value_json.overload else 'OFF' }}",
            "device_class": "problem",
        }),
        ("button", "tare", {
            "name": "Tarar balanza (0 g)",
            "command_topic": scale_cmd,
            "payload_press": "tare",
            "icon": "mdi:scale-balance",
            "entity_category": "config",
        }),
        ("button", "reset", {
            "name": "Reiniciar Balanza",
            "command_topic": scale_cmd,
            "payload_press": "reset",
            "device_class": "restart",
            "entity_category": "config",
        }),
    ]
    count = 0
    try:
        for component, obj_id, cfg in entities:
            cfg["unique_id"] = f"{CLIENT_ID}_{obj_id}"
            cfg["device"] = device
            topic = f"{HA_DISCOVERY_PREFIX}/{component}/{CLIENT_ID}/{obj_id}/config".encode("utf-8")
            client.publish(topic, ujson.dumps(cfg).encode("utf-8"), retain=True, qos=0)
            count += 1
            time.sleep_ms(30)
        gc.collect()
        print(f"HA MQTT Discovery published ({count} entities)")
    except Exception as e:
        print(f"HA MQTT Discovery error after {count} entities: {e}")


def connect_mqtt():
    """Connect to EMQX Cloud MQTT broker with TLS (SNI)."""
    gc.collect()
    print(f"Connecting to MQTT Broker (Free RAM: {gc.mem_free()} B)...", end="")

    ssl_params = {
        "server_hostname": MQTT_BROKER,
        "cert_reqs": ssl.CERT_NONE,
    }

    client = MQTTClient(
        CLIENT_ID,
        MQTT_BROKER,
        port=MQTT_PORT,
        user=MQTT_USER,
        password=MQTT_PASS,
        keepalive=60,
        ssl=True,
        ssl_params=ssl_params,
    )
    client.set_callback(sub_cb)

    try:
        client.connect()
        client.subscribe(TOPIC_SUB, qos=0)
        print(" Connected!")
        print(f"Subscribed to: {TOPIC_SUB}")
        publish_ha_discovery(client)
        return client
    except Exception as e:
        print(f" Failed: {e}")
        try:
            if client.sock:
                client.sock.close()
        except Exception:
            pass
        del client
        gc.collect()
        return None


def main():
    """Main application loop for HX711 5kg scale."""
    scale = HX711(HX711_DT_PIN, HX711_SCK_PIN, scale_factor=HX711_SCALE_FACTOR)
    if not scale.load_calibration():
        try:
            scale.tare(samples=10)
            scale.save_calibration()
        except Exception as e:
            print(f"Initial HX711 tare skipped: {e}")

    start_ble()

    while not connect_wifi():
        while _ble_pending_cmds:
            _process_command(_ble_pending_cmds.pop(0), scale)
        print("WiFi connection failed. Retrying in 5 seconds...")
        time.sleep(5)

    start_webrepl()

    client = None
    while client is None:
        while _ble_pending_cmds:
            _process_command(_ble_pending_cmds.pop(0), scale)
        client = connect_mqtt()
        if client is None:
            print("MQTT connection failed. Retrying in 5 seconds...")
            time.sleep(5)

    print("\n" + "=" * 50)
    print(f"ESP32 IoT HX711 5kg Scale Ready! v{FIRMWARE_VERSION}")
    print("=" * 50)
    print(f"Broker        : {MQTT_BROKER}:{MQTT_PORT}")
    print(f"Publishing to : {TOPIC_PUB}")
    print(f"Listening on  : {TOPIC_SUB}")
    print(f"HX711 Pins    : DT={HX711_DT_PIN}, SCK={HX711_SCK_PIN}")
    print("Commands: 'tare', 'cal:<grams>', 'factor:<val>', 'reset', 'ota:<url>'")
    print("=" * 50 + "\n")

    last_publish = 0
    recent_weights = []
    prev_raw_g = None
    last_pub_g = None

    while True:
        try:
            if client is None:
                client = connect_mqtt()
                if client is None:
                    print("MQTT reconnect failed. Retrying in 5 seconds...")
                    time.sleep(5)
                    continue

            client.check_msg()

            force_publish = False
            while _mqtt_pending_cmds:
                if _process_command(_mqtt_pending_cmds.pop(0), scale):
                    recent_weights = []
                    prev_raw_g = None
                    last_pub_g = None
                    force_publish = True
            while _ble_pending_cmds:
                if _process_command(_ble_pending_cmds.pop(0), scale):
                    recent_weights = []
                    prev_raw_g = None
                    last_pub_g = None
                    force_publish = True

            current_time = time.time()
            if force_publish or (current_time - last_publish >= PUBLISH_INTERVAL_SEC):
                try:
                    weight_g, raw = scale.get_grams(samples=6)
                except OSError as hx_err:
                    print(f"HX711 read error: {hx_err}")
                    last_publish = current_time
                    time.sleep(0.2)
                    continue

                raw_g = (raw - scale.offset) / scale.scale_factor
                # Auto Zero-Tracking (RAM-only, absorbs slow thermal/mechanical drift)
                if (
                    prev_raw_g is not None
                    and abs(raw_g) <= HX711_ZERO_TRACK_G
                    and abs(raw_g - prev_raw_g) <= 1.0
                ):
                    scale.offset = int(round(scale.offset + (raw - scale.offset) * 0.35))
                    weight_g = round((raw - scale.offset) / scale.scale_factor, 2)
                prev_raw_g = (raw - scale.offset) / scale.scale_factor
                # Adaptive EMA smoothing for small fluctuations
                if last_pub_g is not None and abs(weight_g - last_pub_g) < 3.0:
                    weight_g = round(0.4 * weight_g + 0.6 * last_pub_g, 2)
                # Deadband at zero
                if abs(weight_g) <= HX711_DEADBAND_G:
                    weight_g = 0.0
                last_pub_g = weight_g

                recent_weights.append(weight_g)
                if len(recent_weights) > 3:
                    recent_weights.pop(0)
                stable = (
                    len(recent_weights) == 3
                    and (max(recent_weights) - min(recent_weights)) <= 2.0
                )
                overload = weight_g > HX711_MAX_CAPACITY_G
                weight_kg = round(weight_g / 1000.0, 3)

                update_ble_weight(weight_g, stable, overload)

                msg = ujson.dumps({
                    "weight_g": weight_g,
                    "weight_kg": weight_kg,
                    "raw": raw,
                    "offset": scale.offset,
                    "scale_factor": scale.scale_factor,
                    "tare_applied": scale.tare_applied,
                    "stable": stable,
                    "overload": overload,
                    "max_capacity_g": HX711_MAX_CAPACITY_G,
                    "client_id": CLIENT_ID,
                    "firmware_type": FIRMWARE_TYPE,
                    "firmware_version": FIRMWARE_VERSION,
                })

                status_tag = "OVERLOAD" if overload else ("STABLE" if stable else "READING")
                print(f"Weight: {weight_g:.1f} g ({weight_kg:.3f} kg) | {status_tag} | raw={raw}")
                client.publish(TOPIC_PUB, msg, qos=0)
                last_publish = current_time

            time.sleep(0.1)

        except OSError as e:
            print(f"MQTT Error: {e}")
            print("Attempting to reconnect...")
            try:
                if client and client.sock:
                    client.sock.close()
            except Exception:
                pass
            client = None
            gc.collect()
            time.sleep(5)


if __name__ == "__main__":
    main()
