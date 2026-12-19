"""
ESP32 + DHT22 + Relé 5V (80mA) - Sistema de riego IoT con OTA (HTTP + WebREPL) y BLE.

Nota eléctrica: Un GPIO del ESP32 entrega 3.3V y ~12-20 mA máx.
Conectar un módulo relé 5V con optoacoplador (RELAY_ACTIVE_LOW=true) o
un relé 5V 80mA con transistor NPN (2N2222/BC337 + R 1k + 1N4007, RELAY_ACTIVE_LOW=false).
"""

import gc
import os
import ssl
import time
import dht
import network
import ujson
from machine import Pin
from umqtt.simple import MQTTClient

FIRMWARE_TYPE = "riego"
FIRMWARE_VERSION = "2.0.3"
RELAY_CFG_FILE = "relay_cfg.json"

RELAY_CMD_UUID_STR = "a0010002-fada-4e41-8000-00805f9b34fb"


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


def _parse_bool(val, default=True):
    if val is None:
        return default
    return str(val).strip().lower() in ("1", "true", "yes", "si", "on")


_dev_env = _load_device_env()

WIFI_SSID = _dev_env.get("WIFI_SSID", "Wokwi-GUEST")
WIFI_PASSWORD = _dev_env.get("WIFI_PASSWORD", "")

MQTT_BROKER = _dev_env.get("MQTT_BROKER", "af18b151.ala.eu-central-1.emqxsl.com")
MQTT_PORT = int(_dev_env.get("MQTT_PORT", "8883"))
MQTT_USER = _dev_env.get("MQTT_USER", "fadena")
MQTT_PASS = _dev_env.get("MQTT_PASS", "Junin2005*")
CLIENT_ID = _dev_env.get("CLIENT_ID", "fadena_id_riego")
WEBREPL_PASS = _dev_env.get("WEBREPL_PASS", "")

TOPIC_SUB = _dev_env.get("TOPIC_SUB", "fadena/riego/cmd").encode("utf-8")
TOPIC_PUB = _dev_env.get("TOPIC_PUB", "fadena/riego/estado").encode("utf-8")

DHT_PIN = int(_dev_env.get("DHT_PIN", "15"))
RELAY_PIN = int(_dev_env.get("RELAY_PIN", "16"))
STATUS_LED_PIN = int(_dev_env.get("STATUS_LED_PIN", "2"))
RELAY_ACTIVE_LOW = _parse_bool(_dev_env.get("RELAY_ACTIVE_LOW", "true"), True)
RELAY_OPEN_DRAIN = _parse_bool(_dev_env.get("RELAY_OPEN_DRAIN", "true"), True)
RELAY_MAX_ON_SEC = int(_dev_env.get("RELAY_MAX_ON_SEC", "1800"))
PUBLISH_INTERVAL_SEC = int(_dev_env.get("PUBLISH_INTERVAL_SEC", "10"))
BLE_NAME = _dev_env.get("BLE_NAME", "ESP32-Riego-IoT")

# ============================================================================
# SAFE RELAY & LED SETUP (Initialize OFF immediately to prevent boot glitch)
# ============================================================================
def _load_relay_cfg():
    global RELAY_PIN, RELAY_ACTIVE_LOW, RELAY_OPEN_DRAIN
    try:
        with open(RELAY_CFG_FILE, "r") as f:
            cfg = ujson.loads(f.read())
        if "relay_pin" in cfg:
            RELAY_PIN = int(cfg["relay_pin"])
        if "relay_active_low" in cfg:
            RELAY_ACTIVE_LOW = bool(cfg["relay_active_low"])
        if "relay_open_drain" in cfg:
            RELAY_OPEN_DRAIN = bool(cfg["relay_open_drain"])
        print(
            f"Loaded relay cfg: pin={RELAY_PIN}, "
            f"active_low={RELAY_ACTIVE_LOW}, open_drain={RELAY_OPEN_DRAIN}"
        )
    except Exception:
        pass


def _save_relay_cfg():
    try:
        with open(RELAY_CFG_FILE, "w") as f:
            f.write(ujson.dumps({
                "relay_pin": RELAY_PIN,
                "relay_active_low": RELAY_ACTIVE_LOW,
                "relay_open_drain": RELAY_OPEN_DRAIN,
            }))
    except Exception as e:
        print(f"Relay cfg save error: {e}")


_load_relay_cfg()

_relay_on_level = 0 if RELAY_ACTIVE_LOW else 1
_relay_off_level = 1 if RELAY_ACTIVE_LOW else 0

relay = None


def _drive_relay_hw(active):
    """Drive relay pin safely.

    For 5V PNP/Active-LOW relay modules controlled by a 3.3V ESP32-S3, driving
    HIGH (3.3V) can still leave the PNP turned ON (5V - 3.3V = 1.7V > Vbe).
    Using high-impedance Pin.IN (no pull) cuts base current completely when OFF.
    """
    global relay
    if RELAY_ACTIVE_LOW and RELAY_OPEN_DRAIN:
        if active:
            relay = Pin(RELAY_PIN, Pin.OUT, value=0)
        else:
            relay = Pin(RELAY_PIN, Pin.IN, None)
    else:
        relay = Pin(RELAY_PIN, Pin.OUT, value=_relay_on_level if active else _relay_off_level)


_drive_relay_hw(False)
status_led = Pin(STATUS_LED_PIN, Pin.OUT, value=0)

irrigation_active = False
relay_started_at = 0

_ble = None
_ble_temp_handle = None
_ble_hum_handle = None
_ble_relay_handle = None
_ble_conn_handle = None
_ble_pending_cmds = []
_ota_started = False
_pending_ota_url = None
_pending_reset = False
_pending_relay_test = False
_force_publish_flag = False


def update_ble_relay_state(active):
    """Update BLE GATT relay characteristic (1 byte: 1=ON, 0=OFF)."""
    if _ble is None or _ble_relay_handle is None:
        return
    try:
        payload = b"\x01" if active else b"\x00"
        _ble.gatts_write(_ble_relay_handle, payload)
        if _ble_conn_handle is not None:
            _ble.gatts_notify(_ble_conn_handle, _ble_relay_handle, payload)
    except Exception:
        pass


def set_relay(active):
    """Safely switch the 5V/80mA relay driver output and sync LED + BLE state."""
    global irrigation_active, relay_started_at
    active = bool(active)
    _drive_relay_hw(active)
    if STATUS_LED_PIN != RELAY_PIN:
        status_led.value(1 if active else 0)
    irrigation_active = active
    relay_started_at = time.time() if active else 0
    update_ble_relay_state(active)
    state_label = "ACTIVE (ON)" if active else "OFF"
    mode_label = "OD/Hi-Z" if (RELAY_ACTIVE_LOW and RELAY_OPEN_DRAIN) else "PP"
    print(f"RELAY GPIO {RELAY_PIN} [{mode_label}] -> {state_label}")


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
    """Start BLE advertising + Environmental Sensing GATT service (0x181A + Relay)."""
    global _ble, _ble_temp_handle, _ble_hum_handle, _ble_relay_handle, _ble_conn_handle
    try:
        import ubluetooth
        _ble = ubluetooth.BLE()
        _ble.active(True)
        env_service = (
            ubluetooth.UUID(0x181A),
            (
                (ubluetooth.UUID(0x2A6E), ubluetooth.FLAG_READ | ubluetooth.FLAG_NOTIFY),
                (ubluetooth.UUID(0x2A6F), ubluetooth.FLAG_READ | ubluetooth.FLAG_NOTIFY),
                (
                    ubluetooth.UUID(RELAY_CMD_UUID_STR),
                    ubluetooth.FLAG_READ | ubluetooth.FLAG_WRITE | ubluetooth.FLAG_NOTIFY,
                ),
            ),
        )
        ((_ble_temp_handle, _ble_hum_handle, _ble_relay_handle),) = _ble.gatts_register_services((env_service,))
        _ble.gatts_write(_ble_relay_handle, b"\x00")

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
                if attr_handle == _ble_relay_handle:
                    try:
                        raw_cmd = _ble.gatts_read(_ble_relay_handle)
                        _ble_pending_cmds.append(raw_cmd)
                    except Exception:
                        pass

        _ble.irq(_ble_irq)
        _ble.gap_advertise(500000, adv_data=adv_data)
        print(f"BLE advertising + GATT (0x181A) active as: {BLE_NAME}")
    except Exception as e:
        print(f"BLE not available: {e}")


def update_ble_readings(temp, hum):
    """Update BLE GATT Environmental Sensing characteristics (0.01 units)."""
    if _ble is None or _ble_temp_handle is None or _ble_hum_handle is None:
        return
    try:
        import struct
        _ble.gatts_write(_ble_temp_handle, struct.pack("<h", int(round(temp * 100))))
        _ble.gatts_write(_ble_hum_handle, struct.pack("<H", int(round(hum * 100))))
    except Exception:
        pass


def perform_ota(url):
    """Download new main.py over HTTP, validate syntax, write atomically, and reset."""
    print(f"Starting OTA update from: {url}")
    set_relay(False)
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


def _apply_relay_polarity(active_low):
    global RELAY_ACTIVE_LOW, _relay_on_level, _relay_off_level
    RELAY_ACTIVE_LOW = bool(active_low)
    _relay_on_level = 0 if RELAY_ACTIVE_LOW else 1
    _relay_off_level = 1 if RELAY_ACTIVE_LOW else 0
    _save_relay_cfg()
    set_relay(irrigation_active)
    print(f"Relay polarity updated: active_low={RELAY_ACTIVE_LOW}")


def _apply_relay_open_drain(enabled):
    global RELAY_OPEN_DRAIN
    RELAY_OPEN_DRAIN = bool(enabled)
    _save_relay_cfg()
    set_relay(irrigation_active)
    print(f"Relay open_drain/Hi-Z updated: {RELAY_OPEN_DRAIN}")


def _apply_relay_pin(new_pin):
    global RELAY_PIN
    new_pin = int(new_pin)
    if new_pin < 0 or new_pin > 48:
        print(f"Invalid relay pin: {new_pin}")
        return
    try:
        _drive_relay_hw(False)
    except Exception:
        pass
    RELAY_PIN = new_pin
    _drive_relay_hw(irrigation_active)
    _save_relay_cfg()
    print(f"Relay pin updated: GPIO {RELAY_PIN}")


def _run_relay_test():
    """Toggle the relay ON -> OFF -> ON (2s each) using configured drive mode."""
    prev_active = irrigation_active
    print(f"RELAY TEST START on GPIO {RELAY_PIN} (ON -> OFF -> ON, 2s each)")
    for state in (True, False, True):
        _drive_relay_hw(state)
        if STATUS_LED_PIN != RELAY_PIN:
            status_led.value(1 if state else 0)
        print(f"RELAY TEST GPIO {RELAY_PIN} active={state}")
        time.sleep(2)
    set_relay(prev_active)
    print("RELAY TEST DONE")


def _handle_command_text(cmd_text):
    global _pending_ota_url, _pending_reset, _pending_relay_test, _force_publish_flag
    cmd = cmd_text.strip()
    lower = cmd.lower()

    if lower == "reset":
        _pending_reset = True
    elif lower.startswith("ota:"):
        _pending_ota_url = cmd[4:].strip()
    elif lower in ("regar", "relay:on", "on", "1"):
        print("IRRIGATION STARTED!")
        set_relay(True)
        _force_publish_flag = True
        return True
    elif lower in ("no_regar", "relay:off", "off", "0"):
        print("IRRIGATION STOPPED")
        set_relay(False)
        _force_publish_flag = True
        return True
    elif lower == "relay:high":
        _apply_relay_polarity(False)
        _force_publish_flag = True
        return True
    elif lower == "relay:low":
        _apply_relay_polarity(True)
        _force_publish_flag = True
        return True
    elif lower == "relay:od":
        _apply_relay_open_drain(True)
        _force_publish_flag = True
        return True
    elif lower == "relay:pp":
        _apply_relay_open_drain(False)
        _force_publish_flag = True
        return True
    elif lower.startswith("relay:pin:"):
        try:
            _apply_relay_pin(int(cmd.split(":", 2)[2].strip()))
            _force_publish_flag = True
            return True
        except Exception as e:
            print(f"Invalid relay:pin command: {e}")
    elif lower == "relay:test":
        _pending_relay_test = True
        return False
    else:
        print(f"Unknown command: {cmd_text}")
    return False


def sub_cb(topic, msg):
    """Callback for received MQTT messages ('regar', 'no_regar', 'reset', 'ota:<url>')."""
    print(f"Received: topic={topic}, msg={msg}")
    if topic == TOPIC_SUB:
        try:
            text = msg.decode("utf-8")
        except Exception:
            text = str(msg)
        _handle_command_text(text)


def _process_ble_commands():
    changed = False
    while _ble_pending_cmds:
        raw = _ble_pending_cmds.pop(0)
        if raw in (b"\x01", b"1"):
            changed = _handle_command_text("regar") or changed
        elif raw in (b"\x00", b"0"):
            changed = _handle_command_text("no_regar") or changed
        else:
            try:
                text = raw.decode("utf-8")
                changed = _handle_command_text(text) or changed
            except Exception:
                pass
    return changed


def connect_mqtt():
    """Connect to EMQX Cloud MQTT broker with TLS (SNI) and clean up on failure."""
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
    """Main application loop."""
    global _pending_ota_url, _pending_reset, _pending_relay_test, _force_publish_flag

    set_relay(False)
    start_ble()

    while not connect_wifi():
        _process_ble_commands()
        print("WiFi connection failed. Retrying in 5 seconds...")
        time.sleep(5)

    start_webrepl()

    client = None
    while client is None:
        _process_ble_commands()
        client = connect_mqtt()
        if client is None:
            print("MQTT connection failed. Retrying in 5 seconds...")
            time.sleep(5)

    sensor = dht.DHT22(Pin(DHT_PIN))

    print("\n" + "=" * 50)
    print(f"ESP32 IoT Irrigation System Ready! v{FIRMWARE_VERSION}")
    print("=" * 50)
    print(f"Broker        : {MQTT_BROKER}:{MQTT_PORT}")
    print(f"Publishing to : {TOPIC_PUB}")
    print(f"Listening on  : {TOPIC_SUB}")
    print(f"Relay GPIO    : {RELAY_PIN} (active_low={RELAY_ACTIVE_LOW}, open_drain={RELAY_OPEN_DRAIN})")
    print("Commands: 'regar', 'no_regar', 'relay:high', 'relay:low', 'relay:od', 'relay:pp', 'relay:pin:<n>', 'relay:test', 'reset', 'ota:<url>'")
    print("=" * 50 + "\n")

    last_publish = 0
    last_temp = None
    last_hum = None

    while True:
        try:
            if client is None:
                client = connect_mqtt()
                if client is None:
                    print("MQTT reconnect failed. Retrying in 5 seconds...")
                    time.sleep(5)
                    continue

            client.check_msg()

            if _pending_reset:
                _pending_reset = False
                set_relay(False)
                print("Resetting ESP32...")
                import machine
                machine.reset()

            if _pending_ota_url:
                ota_url = _pending_ota_url
                _pending_ota_url = None
                perform_ota(ota_url)

            if _pending_relay_test:
                _pending_relay_test = False
                _run_relay_test()

            force_publish = _process_ble_commands()
            if _force_publish_flag:
                _force_publish_flag = False
                force_publish = True

            current_time = time.time()

            # Safety auto-shutoff if relay has been active too long
            if irrigation_active and RELAY_MAX_ON_SEC > 0 and relay_started_at > 0:
                if current_time - relay_started_at >= RELAY_MAX_ON_SEC:
                    print(f"SAFETY SHUTOFF: Relay exceeded {RELAY_MAX_ON_SEC}s")
                    set_relay(False)
                    force_publish = True

            if force_publish or (current_time - last_publish >= PUBLISH_INTERVAL_SEC):
                try:
                    sensor.measure()
                    last_temp = sensor.temperature()
                    last_hum = sensor.humidity()
                except OSError as dht_err:
                    print(f"DHT22 read error: {dht_err}")
                    if not force_publish:
                        last_publish = current_time
                        time.sleep(0.1)
                        continue

                if last_temp is not None and last_hum is not None:
                    msg = ujson.dumps({
                        "temp": last_temp,
                        "humidity": last_hum,
                        "client_id": CLIENT_ID,
                        "irrigation_active": irrigation_active,
                        "relay_pin": RELAY_PIN,
                        "relay_active_low": RELAY_ACTIVE_LOW,
                        "relay_open_drain": RELAY_OPEN_DRAIN,
                        "firmware_type": FIRMWARE_TYPE,
                        "firmware_version": FIRMWARE_VERSION,
                    })
                    irrigation_status = "ACTIVE" if irrigation_active else "OFF"
                    print(f"Temp: {last_temp}C | Humidity: {last_hum}% | Relay: {irrigation_status}")
                    update_ble_readings(last_temp, last_hum)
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
