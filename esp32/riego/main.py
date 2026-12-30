"""
ESP32 + DHT22 + Relé 5V (80mA) - Sistema de riego IoT con OTA (HTTP + WebREPL) y BLE.

Nota eléctrica: Un GPIO del ESP32 entrega 3.3V y ~12-20 mA máx.
Conectar un módulo relé 5V con optoacoplador (RELAY_ACTIVE_LOW=true) o
un relé 5V 80mA con transistor NPN (2N2222/BC337 + R 1k + 1N4007, RELAY_ACTIVE_LOW=false).
"""

import gc
import os
import ssl
import struct
import time
import dht
import network
import ujson
from machine import I2C, Pin, SoftI2C
from umqtt.simple import MQTTClient

FIRMWARE_TYPE = "riego"
FIRMWARE_VERSION = "2.2.3"
RELAY_CFG_FILE = "relay_cfg.json"
SCALE_CAL_FILE = "scale_cal.json"
BARO_CFG_FILE = "baro_cfg.json"

RELAY_CMD_UUID_STR = "a0010002-fada-4e41-8000-00805f9b34fb"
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

# I2C pins auto-selected per chip (ESP32-S3: SDA=8, SCL=9 | Classic ESP32: SDA=21, SCL=22)
_is_s3 = "S3" in os.uname().machine.upper()
I2C_SDA_PIN = int(_dev_env.get("I2C_SDA_PIN", "8" if _is_s3 else "21"))
I2C_SCL_PIN = int(_dev_env.get("I2C_SCL_PIN", "9" if _is_s3 else "22"))
SEA_LEVEL_HPA = float(_dev_env.get("SEA_LEVEL_HPA", "1013.25"))

# HX711 5 kg load cell (free GPIOs on both ESP32-S3 and classic ESP32)
SCALE_TOPIC_SUB = _dev_env.get("SCALE_TOPIC_SUB", "fadena/balanza/cmd").encode("utf-8")
SCALE_TOPIC_PUB = _dev_env.get("SCALE_TOPIC_PUB", "fadena/balanza/estado").encode("utf-8")
HX711_DT_PIN = int(_dev_env.get("HX711_DT_PIN", "4"))
HX711_SCK_PIN = int(_dev_env.get("HX711_SCK_PIN", "5"))
HX711_SCALE_FACTOR = float(_dev_env.get("HX711_SCALE_FACTOR", "420.0"))
HX711_MAX_CAPACITY_G = float(_dev_env.get("HX711_MAX_CAPACITY_G", "5000.0"))
HX711_ZERO_TRACK_G = float(_dev_env.get("HX711_ZERO_TRACK_G", "6.0"))
HX711_DEADBAND_G = float(_dev_env.get("HX711_DEADBAND_G", "2.5"))

# Home Assistant MQTT Auto-Discovery (retained configs under <prefix>/<component>/<node>/<object>/config)
HA_DISCOVERY_ENABLED = _parse_bool(_dev_env.get("HA_DISCOVERY_ENABLED", "true"), True)
HA_DISCOVERY_PREFIX = _dev_env.get("HA_DISCOVERY_PREFIX", "homeassistant").strip("/")


# ============================================================================
# SELF-CONTAINED HX711 24-BIT LOAD CELL DRIVER (Channel A, Gain 128)
# ============================================================================
class HX711:
    """Non-blocking-timeout HX711 driver embedded for single-file OTA updates."""

    def __init__(self, dt_pin, sck_pin, scale_factor=420.0):
        self.dt = Pin(dt_pin, Pin.IN)
        self.sck = Pin(sck_pin, Pin.OUT, value=0)
        self.offset = 0
        self.scale_factor = scale_factor if scale_factor != 0 else 420.0
        self.tare_applied = False

    def is_ready(self):
        return self.dt.value() == 0

    def wait_ready(self, timeout_ms=250):
        deadline = time.ticks_add(time.ticks_ms(), timeout_ms)
        while not self.is_ready():
            if time.ticks_diff(deadline, time.ticks_ms()) <= 0:
                return False
            time.sleep_ms(2)
        return True

    def read_raw(self, timeout_ms=250):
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

    def read_average(self, samples=5, timeout_ms=250):
        readings = []
        for _ in range(max(1, samples)):
            readings.append(self.read_raw(timeout_ms=timeout_ms))
        if len(readings) >= 4:
            readings.sort()
            readings = readings[1:-1]
        return sum(readings) / len(readings)

    def tare(self, samples=10):
        self.offset = int(round(self.read_average(samples=samples, timeout_ms=400)))
        self.tare_applied = True
        return self.offset

    def get_grams(self, samples=5):
        raw = self.read_average(samples=samples, timeout_ms=250)
        grams = (raw - self.offset) / self.scale_factor
        return round(grams, 2), int(round(raw))

    def calibrate(self, known_grams, samples=10):
        if known_grams <= 0:
            raise ValueError("Known calibration weight must be > 0 g")
        raw = self.read_average(samples=samples, timeout_ms=400)
        net = raw - self.offset
        if abs(net) < 10:
            raise ValueError("Net ADC delta too small; place weight on scale")
        self.scale_factor = round(net / float(known_grams), 4)
        return self.scale_factor

    def load_calibration(self, path=SCALE_CAL_FILE):
        try:
            with open(path, "r") as f:
                data = ujson.loads(f.read())
            if "offset" in data:
                self.offset = int(data["offset"])
                self.tare_applied = True
            if "scale_factor" in data and float(data["scale_factor"]) != 0:
                self.scale_factor = float(data["scale_factor"])
            print(f"Loaded scale cal: offset={self.offset}, factor={self.scale_factor}")
            return True
        except Exception:
            return False

    def save_calibration(self, path=SCALE_CAL_FILE):
        try:
            with open(path, "w") as f:
                f.write(ujson.dumps({
                    "offset": self.offset,
                    "scale_factor": self.scale_factor,
                }))
            return True
        except Exception as e:
            print(f"Scale cal save error: {e}")
            return False


# ============================================================================
# SELF-CONTAINED I2C BAROMETRIC SENSOR DRIVER (BMP180 / BMP280 / BME280)
# ============================================================================
class BaroSensor:
    """Auto-detects BMP180 (0x55), BMP280 (0x58), or BME280 (0x60) on 0x76/0x77."""

    def __init__(self, sda_pin, scl_pin, sea_level_hpa=1013.25):
        self.sda_pin = sda_pin
        self.scl_pin = scl_pin
        self.sea_level_hpa = sea_level_hpa
        try:
            self.i2c = I2C(0, scl=Pin(scl_pin), sda=Pin(sda_pin), freq=100000)
        except Exception:
            self.i2c = SoftI2C(scl=Pin(scl_pin), sda=Pin(sda_pin), freq=100000)
        self.addr = None
        self.chip = None
        self._t_fine = 0
        self._cal = None
        self.init_sensor()

    def _u8(self, reg):
        return self.i2c.readfrom_mem(self.addr, reg, 1)[0]

    def _u16_le(self, reg):
        return struct.unpack("<H", self.i2c.readfrom_mem(self.addr, reg, 2))[0]

    def _s16_le(self, reg):
        return struct.unpack("<h", self.i2c.readfrom_mem(self.addr, reg, 2))[0]

    def _u16_be(self, reg):
        return struct.unpack(">H", self.i2c.readfrom_mem(self.addr, reg, 2))[0]

    def _s16_be(self, reg):
        return struct.unpack(">h", self.i2c.readfrom_mem(self.addr, reg, 2))[0]

    def init_sensor(self):
        self.addr = None
        self.chip = None
        self._cal = None
        try:
            devices = self.i2c.scan()
        except Exception as e:
            print(f"I2C scan error: {e}")
            return False

        if len(devices) > 16:
            return False

        for addr in (0x76, 0x77):
            if addr not in devices:
                continue
            try:
                chip_id = self.i2c.readfrom_mem(addr, 0xD0, 1)[0]
            except OSError:
                continue
            self.addr = addr
            if chip_id == 0x55:
                self.chip = "BMP180"
                self._load_bmp180_cal()
                print(f"BaroSensor detected: BMP180 at 0x{addr:02X} (SDA={self.sda_pin}, SCL={self.scl_pin})")
                return True
            if chip_id in (0x58, 0x60):
                self.chip = "BME280" if chip_id == 0x60 else "BMP280"
                self._load_bmx280_cal(is_bme=(chip_id == 0x60))
                if chip_id == 0x60:
                    # ctrl_hum oversampling x1 (must be written before ctrl_meas)
                    self.i2c.writeto_mem(addr, 0xF2, b"\x01")
                # ctrl_meas: osrs_t=x1, osrs_p=x1, normal mode (0x27)
                self.i2c.writeto_mem(addr, 0xF4, b"\x27")
                # config: t_sb=1000ms (0xA0)
                self.i2c.writeto_mem(addr, 0xF5, b"\xA0")
                print(f"BaroSensor detected: {self.chip} at 0x{addr:02X} (SDA={self.sda_pin}, SCL={self.scl_pin})")
                return True
            self.addr = None
        return False

    def _load_bmp180_cal(self):
        self._cal = {
            "AC1": self._s16_be(0xAA),
            "AC2": self._s16_be(0xAC),
            "AC3": self._s16_be(0xAE),
            "AC4": self._u16_be(0xB0),
            "AC5": self._u16_be(0xB2),
            "AC6": self._u16_be(0xB4),
            "B1": self._s16_be(0xB6),
            "B2": self._s16_be(0xB8),
            "MB": self._s16_be(0xBA),
            "MC": self._s16_be(0xBC),
            "MD": self._s16_be(0xBE),
        }

    def _load_bmx280_cal(self, is_bme=False):
        c = {
            "T1": self._u16_le(0x88),
            "T2": self._s16_le(0x8A),
            "T3": self._s16_le(0x8C),
            "P1": self._u16_le(0x8E),
            "P2": self._s16_le(0x90),
            "P3": self._s16_le(0x92),
            "P4": self._s16_le(0x94),
            "P5": self._s16_le(0x96),
            "P6": self._s16_le(0x98),
            "P7": self._s16_le(0x9A),
            "P8": self._s16_le(0x9C),
            "P9": self._s16_le(0x9E),
        }
        if is_bme:
            c["H1"] = self._u8(0xA1)
            c["H2"] = self._s16_le(0xE1)
            c["H3"] = self._u8(0xE3)
            e4 = self._u8(0xE4)
            e5 = self._u8(0xE5)
            e6 = self._u8(0xE6)
            h4 = (e4 << 4) | (e5 & 0x0F)
            if h4 & 0x800:
                h4 -= 0x1000
            h5 = (e6 << 4) | ((e5 >> 4) & 0x0F)
            if h5 & 0x800:
                h5 -= 0x1000
            c["H4"] = h4
            c["H5"] = h5
            h6 = self._u8(0xE7)
            c["H6"] = h6 - 256 if h6 > 127 else h6
        self._cal = c

    def _read_bmp180(self):
        c = self._cal
        oss = 3
        self.i2c.writeto_mem(self.addr, 0xF4, b"\x2E")
        time.sleep_ms(5)
        ut = self._u16_be(0xF6)

        self.i2c.writeto_mem(self.addr, 0xF4, bytes([0x34 + (oss << 6)]))
        time.sleep_ms(26)
        raw_p = self.i2c.readfrom_mem(self.addr, 0xF6, 3)
        up = ((raw_p[0] << 16) | (raw_p[1] << 8) | raw_p[2]) >> (8 - oss)

        x1 = ((ut - c["AC6"]) * c["AC5"]) >> 15
        x2 = (c["MC"] << 11) // (x1 + c["MD"])
        b5 = x1 + x2
        temp_c = ((b5 + 8) >> 4) / 10.0

        b6 = b5 - 4000
        x1 = (c["B2"] * ((b6 * b6) >> 12)) >> 11
        x2 = (c["AC2"] * b6) >> 11
        x3 = x1 + x2
        b3 = (((c["AC1"] * 4 + x3) << oss) + 2) >> 2
        x1 = (c["AC3"] * b6) >> 13
        x2 = (c["B1"] * ((b6 * b6) >> 12)) >> 16
        x3 = ((x1 + x2) + 2) >> 2
        b4 = (c["AC4"] * (x3 + 32768)) >> 15
        b7 = (up - b3) * (50000 >> oss)
        if b7 < 0x80000000:
            p = (b7 * 2) // b4
        else:
            p = (b7 // b4) * 2
        x1 = (p >> 8) * (p >> 8)
        x1 = (x1 * 3038) >> 16
        x2 = (-7357 * p) >> 16
        p = p + ((x1 + x2 + 3791) >> 4)
        pressure_hpa = p / 100.0
        return round(temp_c, 2), round(pressure_hpa, 2), None

    def _read_bmx280(self):
        c = self._cal
        is_bme = self.chip == "BME280"
        data = self.i2c.readfrom_mem(self.addr, 0xF7, 8 if is_bme else 6)
        adc_p = (data[0] << 12) | (data[1] << 4) | (data[2] >> 4)
        adc_t = (data[3] << 12) | (data[4] << 4) | (data[5] >> 4)

        var1 = (((adc_t >> 3) - (c["T1"] << 1)) * c["T2"]) >> 11
        var2 = (((((adc_t >> 4) - c["T1"]) * ((adc_t >> 4) - c["T1"])) >> 12) * c["T3"]) >> 14
        t_fine = var1 + var2
        temp_c = ((t_fine * 5 + 128) >> 8) / 100.0

        var1 = t_fine - 128000
        var2 = var1 * var1 * c["P6"]
        var2 = var2 + ((var1 * c["P5"]) << 17)
        var2 = var2 + (c["P4"] << 35)
        var1 = ((var1 * var1 * c["P3"]) >> 8) + ((var1 * c["P2"]) << 12)
        var1 = (((1 << 47) + var1) * c["P1"]) >> 33
        if var1 == 0:
            pressure_hpa = 0.0
        else:
            p = 1048576 - adc_p
            p = (((p << 31) - var2) * 3125) // var1
            var1 = (c["P9"] * (p >> 13) * (p >> 13)) >> 25
            var2 = (c["P8"] * p) >> 19
            p = ((p + var1 + var2) >> 8) + (c["P7"] << 4)
            pressure_hpa = (p / 256.0) / 100.0

        hum = None
        if is_bme:
            adc_h = (data[6] << 8) | data[7]
            h = t_fine - 76800
            h = (((((adc_h << 14) - (c["H4"] << 20) - (c["H5"] * h)) + 16384) >> 15) * (
                ((((((h * c["H6"]) >> 10) * (((h * c["H3"]) >> 11) + 32768)) >> 10) + 2097152) * c["H2"] + 8192) >> 14
            ))
            h = h - (((((h >> 15) * (h >> 15)) >> 7) * c["H1"]) >> 4)
            if h < 0:
                h = 0
            elif h > 419430400:
                h = 419430400
            hum = round((h >> 12) / 1024.0, 2)

        return round(temp_c, 2), round(pressure_hpa, 2), hum

    def read(self):
        if self.chip is None and not self.init_sensor():
            return None, None, None, None
        try:
            if self.chip == "BMP180":
                temp_c, pressure_hpa, hum = self._read_bmp180()
            else:
                temp_c, pressure_hpa, hum = self._read_bmx280()
            alt_m = None
            if pressure_hpa and pressure_hpa > 0:
                alt_m = round(
                    44330.0 * (1.0 - ((pressure_hpa / self.sea_level_hpa) ** 0.19029495)),
                    2,
                )
            return temp_c, pressure_hpa, alt_m, hum
        except Exception as e:
            print(f"BaroSensor read error ({self.chip}): {e}")
            self.chip = None
            return None, None, None, None

    def load_calibration(self, path=BARO_CFG_FILE):
        try:
            with open(path, "r") as f:
                data = ujson.loads(f.read())
            if "sea_level_hpa" in data:
                val = float(data["sea_level_hpa"])
                if 800.0 <= val <= 1150.0:
                    self.sea_level_hpa = round(val, 2)
                    print(f"Loaded baro calibration: sea_level_hpa={self.sea_level_hpa} hPa")
                    return True
        except Exception:
            pass
        return False

    def save_calibration(self, path=BARO_CFG_FILE):
        try:
            with open(path, "w") as f:
                f.write(ujson.dumps({"sea_level_hpa": round(self.sea_level_hpa, 2)}))
            return True
        except Exception as e:
            print(f"Baro cfg save error: {e}")
            return False

    def set_sea_level_hpa(self, qnh_hpa):
        qnh = float(qnh_hpa)
        if not (800.0 <= qnh <= 1150.0):
            raise ValueError("QNH out of valid range (800..1150 hPa)")
        self.sea_level_hpa = round(qnh, 2)
        self.save_calibration()
        print(f"Baro QNH updated: sea_level_hpa={self.sea_level_hpa} hPa")
        return self.sea_level_hpa

    def calibrate_altitude(self, known_alt_m):
        alt = float(known_alt_m)
        if not (-500.0 <= alt <= 9000.0):
            raise ValueError("Altitude out of valid range (-500..9000 m)")
        _, pressure_hpa, _, _ = self.read()
        if not pressure_hpa or pressure_hpa <= 0:
            raise OSError("BaroSensor pressure unavailable for calibration")
        qnh = pressure_hpa / ((1.0 - (alt / 44330.0)) ** (1.0 / 0.19029495))
        return self.set_sea_level_hpa(qnh)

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
_ble_press_handle = None
_ble_elev_handle = None
_ble_relay_handle = None
_ble_weight_handle = None
_ble_scale_cmd_handle = None
_ble_conn_handle = None
_ble_pending_cmds = []
_scale_pending_cmds = []
_baro_pending_cmds = []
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
    """Start BLE advertising + GATT services 0x181A (Env/Relay) and 0x181D (HX711 Scale)."""
    global _ble, _ble_temp_handle, _ble_hum_handle, _ble_press_handle, _ble_elev_handle
    global _ble_relay_handle, _ble_weight_handle, _ble_scale_cmd_handle, _ble_conn_handle
    try:
        import ubluetooth
        _ble = ubluetooth.BLE()
        _ble.active(True)
        env_service = (
            ubluetooth.UUID(0x181A),
            (
                (ubluetooth.UUID(0x2A6E), ubluetooth.FLAG_READ | ubluetooth.FLAG_NOTIFY),
                (ubluetooth.UUID(0x2A6F), ubluetooth.FLAG_READ | ubluetooth.FLAG_NOTIFY),
                (ubluetooth.UUID(0x2A6D), ubluetooth.FLAG_READ | ubluetooth.FLAG_NOTIFY),
                (ubluetooth.UUID(0x2A6C), ubluetooth.FLAG_READ | ubluetooth.FLAG_NOTIFY),
                (
                    ubluetooth.UUID(RELAY_CMD_UUID_STR),
                    ubluetooth.FLAG_READ | ubluetooth.FLAG_WRITE | ubluetooth.FLAG_NOTIFY,
                ),
            ),
        )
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
        (
            (
                _ble_temp_handle,
                _ble_hum_handle,
                _ble_press_handle,
                _ble_elev_handle,
                _ble_relay_handle,
            ),
            (
                _ble_weight_handle,
                _ble_scale_cmd_handle,
            ),
        ) = _ble.gatts_register_services((env_service, weight_service))
        _ble.gatts_write(_ble_temp_handle, b"\x00\x00")
        _ble.gatts_write(_ble_hum_handle, b"\x00\x00")
        _ble.gatts_write(_ble_press_handle, b"\x00\x00\x00\x00")
        _ble.gatts_write(_ble_elev_handle, b"\x00\x00\x00")
        _ble.gatts_write(_ble_relay_handle, b"\x00")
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
                if attr_handle == _ble_relay_handle:
                    try:
                        raw_cmd = _ble.gatts_read(_ble_relay_handle)
                        _ble_pending_cmds.append(raw_cmd)
                    except Exception:
                        pass
                elif attr_handle == _ble_scale_cmd_handle:
                    try:
                        raw_cmd = _ble.gatts_read(_ble_scale_cmd_handle)
                        _scale_pending_cmds.append(raw_cmd.decode("utf-8"))
                    except Exception:
                        pass

        _ble.irq(_ble_irq)
        _ble.gap_advertise(500000, adv_data=adv_data)
        print(f"BLE advertising + GATT (0x181A + 0x181D) active as: {BLE_NAME}")
    except Exception as e:
        print(f"BLE not available: {e}")


def update_ble_weight(weight_g, stable, overload):
    """Update BLE GATT 0x2A9D (<iB: tenths of gram int32 LE + status flags byte)."""
    if _ble is None or _ble_weight_handle is None or weight_g is None:
        return
    try:
        flags = (1 if stable else 0) | (2 if overload else 0)
        payload = struct.pack("<iB", int(round(weight_g * 10)), flags)
        _ble.gatts_write(_ble_weight_handle, payload)
    except Exception:
        pass


def update_ble_readings(temp, hum, pressure_hpa=None, altitude_m=None):
    """Update BLE GATT Environmental Sensing characteristics (SIG units)."""
    if _ble is None or _ble_temp_handle is None or _ble_hum_handle is None:
        return
    try:
        if temp is not None:
            _ble.gatts_write(_ble_temp_handle, struct.pack("<h", int(round(temp * 100))))
        if hum is not None:
            _ble.gatts_write(_ble_hum_handle, struct.pack("<H", int(round(hum * 100))))
        if _ble_press_handle is not None and pressure_hpa is not None:
            # 0x2A6D: Pressure uint32 LE in 0.1 Pa (= hPa * 1000)
            _ble.gatts_write(_ble_press_handle, struct.pack("<I", int(round(pressure_hpa * 1000))))
        if _ble_elev_handle is not None and altitude_m is not None:
            # 0x2A6C: Elevation sint24 LE in 0.01 m (cm)
            cm = int(round(altitude_m * 100))
            if cm < 0:
                cm += 1 << 24
            _ble.gatts_write(_ble_elev_handle, bytes([cm & 0xFF, (cm >> 8) & 0xFF, (cm >> 16) & 0xFF]))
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
    elif lower.startswith("alt:") or lower.startswith("qnh:"):
        _baro_pending_cmds.append(cmd)
        return False
    else:
        print(f"Unknown command: {cmd_text}")
    return False


def _process_baro_command(cmd_text, baro):
    cmd = cmd_text.strip()
    lower = cmd.lower()
    try:
        if lower.startswith("alt:"):
            val = float(cmd.split(":", 1)[1].strip().replace(",", "."))
            baro.calibrate_altitude(val)
            return True
        if lower.startswith("qnh:"):
            val = float(cmd.split(":", 1)[1].strip().replace(",", "."))
            baro.set_sea_level_hpa(val)
            return True
    except Exception as e:
        print(f"Baro command failed ({cmd}): {e}")
    return False


def _process_scale_command(cmd_text, scale):
    global _pending_ota_url, _pending_reset
    cmd = cmd_text.strip()
    lower = cmd.lower()
    if not cmd:
        return False
    if lower == "reset":
        _pending_reset = True
    elif lower.startswith("ota:"):
        _pending_ota_url = cmd[4:].strip()
    elif lower in ("tare", "tara"):
        try:
            offset = scale.tare(samples=10)
            scale.save_calibration()
            print(f"Scale tare completed: offset={offset}")
            return True
        except Exception as e:
            print(f"Scale tare failed: {e}")
    elif lower.startswith("cal:"):
        try:
            known_g = float(cmd.split(":", 1)[1].strip())
            factor = scale.calibrate(known_g, samples=10)
            scale.save_calibration()
            print(f"Scale calibrated ({known_g} g): factor={factor}")
            return True
        except Exception as e:
            print(f"Scale calibration failed: {e}")
    elif lower.startswith("factor:"):
        try:
            factor = float(cmd.split(":", 1)[1].strip())
            if factor != 0:
                scale.scale_factor = factor
                scale.save_calibration()
                print(f"Scale factor set to {factor}")
                return True
        except Exception as e:
            print(f"Scale factor update failed: {e}")
    else:
        print(f"Unknown scale command: {cmd}")
    return False


def sub_cb(topic, msg):
    """Callback for received MQTT messages on riego and balanza topics."""
    print(f"Received: topic={topic}, msg={msg}")
    try:
        text = msg.decode("utf-8")
    except Exception:
        text = str(msg)
    if topic == TOPIC_SUB:
        _handle_command_text(text)
    elif topic == SCALE_TOPIC_SUB:
        _scale_pending_cmds.append(text)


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


def publish_ha_discovery(client):
    """Publish retained Home Assistant MQTT Auto-Discovery configs for all entities."""
    if not HA_DISCOVERY_ENABLED or not HA_DISCOVERY_PREFIX:
        return
    riego_state = TOPIC_PUB.decode("utf-8")
    riego_cmd = TOPIC_SUB.decode("utf-8")
    scale_state = SCALE_TOPIC_PUB.decode("utf-8")
    scale_cmd = SCALE_TOPIC_SUB.decode("utf-8")
    device = {
        "identifiers": [CLIENT_ID],
        "name": "ESP32 FADENA",
        "manufacturer": "FADENA IoT",
        "model": "ESP32-S3 (DHT22 + BMP280 + HX711 + Relé)",
        "sw_version": FIRMWARE_VERSION,
    }
    entities = [
        ("sensor", "temp", {
            "name": "Temperatura",
            "state_topic": riego_state,
            "value_template": "{{ value_json.temp }}",
            "unit_of_measurement": "°C",
            "device_class": "temperature",
            "state_class": "measurement",
        }),
        ("sensor", "humidity", {
            "name": "Humedad",
            "state_topic": riego_state,
            "value_template": "{{ value_json.humidity }}",
            "unit_of_measurement": "%",
            "device_class": "humidity",
            "state_class": "measurement",
        }),
        ("sensor", "pressure", {
            "name": "Presión atmosférica",
            "state_topic": riego_state,
            "value_template": "{{ value_json.pressure_hpa }}",
            "unit_of_measurement": "hPa",
            "device_class": "atmospheric_pressure",
            "state_class": "measurement",
        }),
        ("sensor", "altitude", {
            "name": "Altitud",
            "state_topic": riego_state,
            "value_template": "{{ value_json.altitude_m }}",
            "unit_of_measurement": "m",
            "icon": "mdi:altimeter",
            "state_class": "measurement",
        }),
        ("sensor", "qnh", {
            "name": "Presión referencia QNH",
            "state_topic": riego_state,
            "value_template": "{{ value_json.sea_level_hpa }}",
            "unit_of_measurement": "hPa",
            "device_class": "atmospheric_pressure",
            "entity_category": "diagnostic",
        }),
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
        ("switch", "irrigation", {
            "name": "Riego",
            "state_topic": riego_state,
            "command_topic": riego_cmd,
            "value_template": "{{ 'regar' if value_json.irrigation_active else 'no_regar' }}",
            "payload_on": "regar",
            "payload_off": "no_regar",
            "icon": "mdi:water-pump",
        }),
        ("button", "tare", {
            "name": "Tarar balanza (0 g)",
            "command_topic": scale_cmd,
            "payload_press": "tare",
            "icon": "mdi:scale-balance",
            "entity_category": "config",
        }),
        ("number", "cal_altitude", {
            "name": "Calibrar altitud real",
            "command_topic": riego_cmd,
            "command_template": "alt:{{ value }}",
            "min": -500,
            "max": 9000,
            "step": 1,
            "mode": "box",
            "unit_of_measurement": "m",
            "icon": "mdi:altimeter",
            "optimistic": True,
            "entity_category": "config",
        }),
        ("button", "reset", {
            "name": "Reiniciar ESP32",
            "command_topic": riego_cmd,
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
        client.subscribe(SCALE_TOPIC_SUB, qos=0)
        print(" Connected!")
        print(f"Subscribed to: {TOPIC_SUB}, {SCALE_TOPIC_SUB}")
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


def _get_wifi_ip():
    try:
        sta_if = network.WLAN(network.STA_IF)
        if sta_if.isconnected():
            return sta_if.ifconfig()[0]
    except Exception:
        pass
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
    baro = BaroSensor(I2C_SDA_PIN, I2C_SCL_PIN, SEA_LEVEL_HPA)
    baro.load_calibration()
    scale = HX711(HX711_DT_PIN, HX711_SCK_PIN, scale_factor=HX711_SCALE_FACTOR)
    if not scale.load_calibration():
        try:
            scale.tare(samples=8)
            scale.save_calibration()
        except Exception as e:
            print(f"Initial HX711 tare skipped: {e}")

    print("\n" + "=" * 50)
    print(f"ESP32 IoT Irrigation + Scale Ready! v{FIRMWARE_VERSION}")
    print("=" * 50)
    print(f"Broker        : {MQTT_BROKER}:{MQTT_PORT}")
    print(f"Publishing to : {TOPIC_PUB}, {SCALE_TOPIC_PUB}")
    print(f"Listening on  : {TOPIC_SUB}, {SCALE_TOPIC_SUB}")
    print(f"I2C Pins      : SDA={I2C_SDA_PIN}, SCL={I2C_SCL_PIN} (baro={baro.chip or 'not found'})")
    print(f"HX711 Pins    : DT={HX711_DT_PIN}, SCK={HX711_SCK_PIN}")
    print(f"Relay GPIO    : {RELAY_PIN} (active_low={RELAY_ACTIVE_LOW}, open_drain={RELAY_OPEN_DRAIN})")
    print("Commands: 'regar', 'no_regar', 'relay:*', 'alt:<m>', 'qnh:<hPa>', 'tare', 'cal:<g>', 'factor:<v>', 'reset', 'ota:<url>'")
    print("=" * 50 + "\n")

    last_publish = 0
    last_scale_publish = 0
    last_temp = None
    last_hum = None
    last_pressure = None
    last_altitude = None
    last_baro_temp = None
    recent_weights = []
    prev_raw_g = None
    last_pub_g = None
    hx711_ok = False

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

            while _baro_pending_cmds:
                if _process_baro_command(_baro_pending_cmds.pop(0), baro):
                    force_publish = True

            force_scale_publish = False
            while _scale_pending_cmds:
                if _process_scale_command(_scale_pending_cmds.pop(0), scale):
                    recent_weights = []
                    prev_raw_g = None
                    last_pub_g = None
                    force_scale_publish = True

            current_time = time.time()

            # Read HX711 scale every ~2 s (non-blocking timeout if absent)
            if force_scale_publish or (current_time - last_scale_publish >= 2):
                try:
                    weight_g, raw = scale.get_grams(samples=6)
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
                    hx711_ok = True
                    update_ble_weight(weight_g, stable, overload)
                    scale_msg = ujson.dumps({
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
                    client.publish(SCALE_TOPIC_PUB, scale_msg, qos=0)
                    print(f"Scale: {weight_g:.1f} g ({weight_kg:.3f} kg) | raw={raw}")
                except OSError:
                    hx711_ok = False
                last_scale_publish = current_time

            # Safety auto-shutoff if relay has been active too long
            if irrigation_active and RELAY_MAX_ON_SEC > 0 and relay_started_at > 0:
                if current_time - relay_started_at >= RELAY_MAX_ON_SEC:
                    print(f"SAFETY SHUTOFF: Relay exceeded {RELAY_MAX_ON_SEC}s")
                    set_relay(False)
                    force_publish = True

            if force_publish or (current_time - last_publish >= PUBLISH_INTERVAL_SEC):
                dht_temp = None
                dht_hum = None
                try:
                    sensor.measure()
                    dht_temp = sensor.temperature()
                    dht_hum = sensor.humidity()
                except OSError as dht_err:
                    print(f"DHT22 read error: {dht_err}")

                baro_temp, pressure_hpa, altitude_m, bme_hum = baro.read()
                if baro_temp is not None:
                    last_baro_temp = baro_temp
                if pressure_hpa is not None:
                    last_pressure = pressure_hpa
                if altitude_m is not None:
                    last_altitude = altitude_m

                if dht_temp is not None:
                    last_temp = dht_temp
                elif baro_temp is not None:
                    last_temp = baro_temp

                if dht_hum is not None:
                    last_hum = dht_hum
                elif bme_hum is not None:
                    last_hum = bme_hum

                msg = ujson.dumps({
                    "temp": last_temp,
                    "humidity": last_hum,
                    "pressure_hpa": last_pressure,
                    "altitude_m": last_altitude,
                    "sea_level_hpa": baro.sea_level_hpa,
                    "baro_temp": last_baro_temp,
                    "baro_sensor": baro.chip,
                    "dht_ok": dht_temp is not None,
                    "hx711_ok": hx711_ok,
                    "hx711_dt": HX711_DT_PIN,
                    "hx711_sck": HX711_SCK_PIN,
                    "ble_name": BLE_NAME,
                    "ip": _get_wifi_ip(),
                    "i2c_sda": I2C_SDA_PIN,
                    "i2c_scl": I2C_SCL_PIN,
                    "client_id": CLIENT_ID,
                    "irrigation_active": irrigation_active,
                    "relay_pin": RELAY_PIN,
                    "relay_active_low": RELAY_ACTIVE_LOW,
                    "relay_open_drain": RELAY_OPEN_DRAIN,
                    "firmware_type": FIRMWARE_TYPE,
                    "firmware_version": FIRMWARE_VERSION,
                })
                irrigation_status = "ACTIVE" if irrigation_active else "OFF"
                print(
                    f"Temp: {last_temp}C | Hum: {last_hum}% | "
                    f"Press: {last_pressure} hPa | Alt: {last_altitude} m | "
                    f"Baro: {baro.chip} | DHT: {dht_temp is not None} | Relay: {irrigation_status}"
                )
                update_ble_readings(last_temp, last_hum, last_pressure, last_altitude)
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
