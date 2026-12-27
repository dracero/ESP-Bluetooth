import fs from 'node:fs';
import http from 'node:http';
import path from 'node:path';
import { fileURLToPath } from 'node:url';
import mqtt from 'mqtt';

const __filename = fileURLToPath(import.meta.url);
const __dirname = path.dirname(__filename);
const webRoot = path.resolve(__dirname, '..');
const repoRoot = path.resolve(webRoot, '..');

function loadEnvFile(filePath, target) {
  if (!fs.existsSync(filePath)) return;
  const content = fs.readFileSync(filePath, 'utf8');
  for (const rawLine of content.split(/\r?\n/)) {
    const line = rawLine.trim();
    if (!line || line.startsWith('#') || !line.includes('=')) continue;
    const eqIdx = line.indexOf('=');
    const key = line.slice(0, eqIdx).trim();
    let val = line.slice(eqIdx + 1).trim();
    if (
      val.length >= 2 &&
      ((val.startsWith('"') && val.endsWith('"')) || (val.startsWith("'") && val.endsWith("'")))
    ) {
      val = val.slice(1, -1);
    }
    if (!(key in target)) target[key] = val;
  }
}

const env = { ...process.env };
loadEnvFile(path.join(webRoot, '.env'), env);
loadEnvFile(path.join(repoRoot, '.env'), env);
loadEnvFile(path.join(repoRoot, 'esp32', '.env'), env);

const API_HOST = env.API_HOST || '0.0.0.0';
const API_PORT = Number(env.API_PORT || 8000);

const MQTT_BROKER = env.MQTT_BROKER || 'af18b151.ala.eu-central-1.emqxsl.com';
const MQTT_PORT = Number(env.MQTT_PORT || 8883);
const MQTT_USER = env.MQTT_USER || 'fadena';
const MQTT_PASS = env.MQTT_PASS || 'Junin2005*';
const MQTT_TLS = String(env.MQTT_TLS || 'true').toLowerCase() !== 'false';

const TOPIC_RIEGO_STATE = env.MQTT_TOPIC_SENSOR || 'fadena/riego/estado';
const TOPIC_RIEGO_CMD = env.MQTT_TOPIC_COMMAND || 'fadena/riego/cmd';
const TOPIC_BALANZA_STATE = env.MQTT_TOPIC_SCALE_STATE || 'fadena/balanza/estado';
const TOPIC_BALANZA_CMD = env.MQTT_TOPIC_SCALE_COMMAND || 'fadena/balanza/cmd';

const MAX_HISTORY = 30;

function computeVpdKpa(tempC, humidityPct) {
  if (tempC == null || humidityPct == null) return null;
  const t = Number(tempC);
  const rh = Number(humidityPct);
  if (!Number.isFinite(t) || !Number.isFinite(rh)) return null;
  const svp = 0.6108 * Math.exp((17.27 * t) / (t + 237.3));
  const vpd = svp * (1 - rh / 100);
  return Math.round(vpd * 1000) / 1000;
}

const state = {
  mqttConnected: false,
  mqttError: null,
  location: {
    latitude: Number(env.SENSOR_LAT || -33.6795),
    longitude: Number(env.SENSOR_LON || -59.6669),
    name: env.SENSOR_LOCATION_NAME || 'San Pedro, AR',
  },
  sensor: {
    temperature: null,
    humidity: null,
    pressure_hpa: null,
    altitude_m: null,
    sea_level_hpa: null,
    baro_temp: null,
    baro_sensor: null,
    vpd_kpa: null,
    irrigation_active: false,
    client_id: null,
    last_update: null,
    firmware_type: 'riego',
    firmware_version: null,
    relay_pin: null,
  },
  riegoHistory: [],
  scale: {
    weight_g: null,
    weight_kg: null,
    raw: null,
    offset: null,
    scale_factor: null,
    tare_applied: false,
    stable: false,
    overload: false,
    max_capacity_g: 5000,
    client_id: null,
    last_update: null,
    firmware_type: 'balanza',
    firmware_version: null,
  },
  scaleHistory: [],
  lastReasoning: '',
};

const protocol = MQTT_TLS ? 'mqtts' : 'mqtt';
const mqttUrl = `${protocol}://${MQTT_BROKER}:${MQTT_PORT}`;
const clientId = `fadena_web_bridge_${Math.random().toString(16).slice(2, 10)}`;

console.log(`[api-server] Conectando a MQTT ${mqttUrl} (user=${MQTT_USER})...`);

const mqttClient = mqtt.connect(mqttUrl, {
  clientId,
  username: MQTT_USER,
  password: MQTT_PASS,
  rejectUnauthorized: false,
  reconnectPeriod: 5000,
  connectTimeout: 10000,
});

mqttClient.on('connect', () => {
  state.mqttConnected = true;
  state.mqttError = null;
  console.log('[api-server] MQTT conectado. Suscribiendo a topics...');
  mqttClient.subscribe([TOPIC_RIEGO_STATE, TOPIC_BALANZA_STATE], { qos: 0 }, (err) => {
    if (err) {
      console.error('[api-server] Error al suscribir:', err.message);
    } else {
      console.log(`[api-server] Suscripto a ${TOPIC_RIEGO_STATE} y ${TOPIC_BALANZA_STATE}`);
    }
  });
});

mqttClient.on('reconnect', () => {
  state.mqttConnected = false;
});

mqttClient.on('close', () => {
  state.mqttConnected = false;
});

mqttClient.on('error', (err) => {
  state.mqttConnected = false;
  state.mqttError = err.message;
  console.error('[api-server] Error MQTT:', err.message);
});

mqttClient.on('message', (topic, payloadBuffer) => {
  const nowSec = Math.floor(Date.now() / 1000);
  let data;
  try {
    data = JSON.parse(payloadBuffer.toString('utf8'));
  } catch {
    return;
  }

  if (topic === TOPIC_RIEGO_STATE) {
    const temp = data.temp ?? data.temperature ?? state.sensor.temperature;
    const hum = data.humidity ?? state.sensor.humidity;
    const vpd = data.vpd_kpa ?? computeVpdKpa(temp, hum);
    const active =
      typeof data.irrigation_active === 'boolean'
        ? data.irrigation_active
        : state.sensor.irrigation_active;

    state.sensor = {
      temperature: temp != null ? Number(temp) : null,
      humidity: hum != null ? Number(hum) : null,
      pressure_hpa:
        data.pressure_hpa != null ? Number(data.pressure_hpa) : state.sensor.pressure_hpa,
      altitude_m: data.altitude_m != null ? Number(data.altitude_m) : state.sensor.altitude_m,
      sea_level_hpa:
        data.sea_level_hpa != null ? Number(data.sea_level_hpa) : state.sensor.sea_level_hpa,
      baro_temp: data.baro_temp != null ? Number(data.baro_temp) : state.sensor.baro_temp,
      baro_sensor: data.baro_sensor ?? state.sensor.baro_sensor,
      vpd_kpa: vpd,
      irrigation_active: active,
      client_id: data.client_id ?? state.sensor.client_id,
      last_update: nowSec,
      firmware_type: data.firmware_type || 'riego',
      firmware_version: data.firmware_version ?? state.sensor.firmware_version,
      relay_pin: data.relay_pin ?? state.sensor.relay_pin,
    };

    if (state.sensor.temperature != null || state.sensor.pressure_hpa != null) {
      state.riegoHistory.push({ ...state.sensor });
      if (state.riegoHistory.length > MAX_HISTORY) state.riegoHistory.shift();
    }
  } else if (topic === TOPIC_BALANZA_STATE) {
    const weightG = data.weight_g != null ? Number(data.weight_g) : state.scale.weight_g;
    const maxCap = data.max_capacity_g != null ? Number(data.max_capacity_g) : 5000;
    const weightKg =
      data.weight_kg != null
        ? Number(data.weight_kg)
        : weightG != null
          ? Math.round((weightG / 1000) * 1000) / 1000
          : null;

    state.scale = {
      weight_g: weightG,
      weight_kg: weightKg,
      raw: data.raw != null ? Number(data.raw) : state.scale.raw,
      offset: data.offset != null ? Number(data.offset) : state.scale.offset,
      scale_factor:
        data.scale_factor != null ? Number(data.scale_factor) : state.scale.scale_factor,
      tare_applied: Boolean(data.tare_applied ?? state.scale.tare_applied),
      stable: Boolean(data.stable),
      overload: Boolean(data.overload ?? (weightG != null && weightG > maxCap)),
      max_capacity_g: maxCap,
      client_id: data.client_id ?? state.scale.client_id,
      last_update: nowSec,
      firmware_type: data.firmware_type || 'balanza',
      firmware_version: data.firmware_version ?? state.scale.firmware_version,
    };

    if (state.scale.weight_g != null) {
      state.scaleHistory.push({ ...state.scale });
      if (state.scaleHistory.length > MAX_HISTORY) state.scaleHistory.shift();
    }
  }
});

function setCorsHeaders(res) {
  res.setHeader('Access-Control-Allow-Origin', '*');
  res.setHeader('Access-Control-Allow-Methods', 'GET, POST, OPTIONS');
  res.setHeader('Access-Control-Allow-Headers', 'Content-Type, Authorization');
}

function sendJson(res, statusCode, payload) {
  setCorsHeaders(res);
  res.writeHead(statusCode, { 'Content-Type': 'application/json; charset=utf-8' });
  res.end(JSON.stringify(payload));
}

function readJsonBody(req) {
  return new Promise((resolve, reject) => {
    let raw = '';
    req.on('data', (chunk) => {
      raw += chunk;
      if (raw.length > 1024 * 64) {
        reject(new Error('Body too large'));
      }
    });
    req.on('end', () => {
      try {
        resolve(raw ? JSON.parse(raw) : {});
      } catch (err) {
        reject(err);
      }
    });
    req.on('error', reject);
  });
}

function publishMqttCommand(topic, command) {
  return new Promise((resolve) => {
    if (!state.mqttConnected) {
      resolve({ success: false, message: 'MQTT no conectado al broker' });
      return;
    }
    mqttClient.publish(topic, command, { qos: 0 }, (err) => {
      if (err) {
        resolve({ success: false, message: err.message });
      } else {
        resolve({ success: true, topic, command, message: `Comando '${command}' enviado` });
      }
    });
  });
}

const MIME_TYPES = {
  '.html': 'text/html; charset=utf-8',
  '.css': 'text/css; charset=utf-8',
  '.js': 'application/javascript; charset=utf-8',
  '.mjs': 'application/javascript; charset=utf-8',
  '.json': 'application/json; charset=utf-8',
  '.svg': 'image/svg+xml',
  '.py': 'text/plain; charset=utf-8',
  '.apk': 'application/vnd.android.package-archive',
};

function serveFileSafe(res, baseDir, relPath) {
  const safeRel = path.normalize(relPath).replace(/^(\.\.(\/|\\|$))+/, '');
  const fullPath = path.join(baseDir, safeRel);
  if (!fullPath.startsWith(baseDir) || !fs.existsSync(fullPath)) return false;
  const stat = fs.statSync(fullPath);
  const target = stat.isDirectory() ? path.join(fullPath, 'index.html') : fullPath;
  if (!fs.existsSync(target) || fs.statSync(target).isDirectory()) return false;
  const ext = path.extname(target).toLowerCase();
  setCorsHeaders(res);
  res.writeHead(200, { 'Content-Type': MIME_TYPES[ext] || 'application/octet-stream' });
  fs.createReadStream(target).pipe(res);
  return true;
}

const server = http.createServer(async (req, res) => {
  if (req.method === 'OPTIONS') {
    setCorsHeaders(res);
    res.writeHead(204);
    res.end();
    return;
  }

  const reqUrl = new URL(req.url || '/', `http://${req.headers.host || 'localhost'}`);
  const pathname = reqUrl.pathname;

  if (req.method === 'GET' && pathname === '/api/status') {
    sendJson(res, 200, {
      mqtt: {
        connected: state.mqttConnected,
        broker: MQTT_BROKER,
        port: MQTT_PORT,
        sensor_topic: TOPIC_RIEGO_STATE,
        command_topic: TOPIC_RIEGO_CMD,
        scale_topic: TOPIC_BALANZA_STATE,
        scale_command_topic: TOPIC_BALANZA_CMD,
        tls: MQTT_TLS,
        error: state.mqttError,
      },
      location: state.location,
      sensor: state.sensor,
      history: state.riegoHistory,
      scale: state.scale,
      scale_history: state.scaleHistory,
      last_pipeline: {
        orchestrator: {
          reasoning:
            state.lastReasoning ||
            (state.sensor.last_update
              ? 'Telemetría en vivo recibida desde ESP32 vía MQTT TLS.'
              : 'Puente MQTT listo; esperando lecturas del ESP32.'),
        },
      },
    });
    return;
  }

  if (req.method === 'GET' && pathname === '/api/scale/status') {
    sendJson(res, 200, {
      mqtt: {
        connected: state.mqttConnected,
        broker: MQTT_BROKER,
        port: MQTT_PORT,
        sensor_topic: TOPIC_BALANZA_STATE,
        command_topic: TOPIC_BALANZA_CMD,
        tls: MQTT_TLS,
      },
      scale: state.scale,
      history: state.scaleHistory,
    });
    return;
  }

  if (req.method === 'POST' && pathname === '/api/command') {
    try {
      const body = await readJsonBody(req);
      const cmd = String(body.command || '').trim();
      if (!cmd) {
        sendJson(res, 400, { detail: 'Comando vacío' });
        return;
      }
      const result = await publishMqttCommand(TOPIC_RIEGO_CMD, cmd);
      if (!result.success) {
        sendJson(res, 503, { detail: result.message });
        return;
      }
      const lower = cmd.toLowerCase();
      if (lower === 'regar' || lower === 'relay:on') {
        state.sensor.irrigation_active = true;
      } else if (lower === 'no_regar' || lower === 'relay:off') {
        state.sensor.irrigation_active = false;
      }
      sendJson(res, 200, result);
    } catch (err) {
      sendJson(res, 400, { detail: err.message });
    }
    return;
  }

  if (req.method === 'POST' && pathname === '/api/scale/command') {
    try {
      const body = await readJsonBody(req);
      const cmd = String(body.command || '').trim();
      if (!cmd) {
        sendJson(res, 400, { detail: 'Comando vacío' });
        return;
      }
      const result = await publishMqttCommand(TOPIC_BALANZA_CMD, cmd);
      if (!result.success) {
        sendJson(res, 503, { detail: result.message });
        return;
      }
      sendJson(res, 200, result);
    } catch (err) {
      sendJson(res, 400, { detail: err.message });
    }
    return;
  }

  if (req.method === 'GET' && pathname === '/api/mobile/Mobile_FADENA.apk') {
    const apkPath = path.join(repoRoot, 'app', 'build', 'outputs', 'apk', 'debug', 'app-debug.apk');
    if (!fs.existsSync(apkPath)) {
      sendJson(res, 404, { detail: 'APK no encontrado' });
      return;
    }
    setCorsHeaders(res);
    res.writeHead(200, {
      'Content-Type': 'application/vnd.android.package-archive',
      'Content-Disposition': 'attachment; filename="Mobile_FADENA.apk"',
    });
    fs.createReadStream(apkPath).pipe(res);
    return;
  }

  if (req.method === 'GET' && pathname.startsWith('/ota/')) {
    const otaDir = path.join(webRoot, 'public', 'ota');
    if (serveFileSafe(res, otaDir, pathname.slice('/ota/'.length))) return;
  }

  if (req.method === 'GET' && !pathname.startsWith('/api/')) {
    const distDir = path.join(webRoot, 'dist');
    const rel = pathname === '/' ? 'index.html' : pathname.slice(1);
    if (fs.existsSync(distDir) && serveFileSafe(res, distDir, rel)) return;
  }

  sendJson(res, 404, { detail: 'Not Found' });
});

server.on('error', (err) => {
  if (err && err.code === 'EADDRINUSE') {
    console.log(`[api-server] Puerto ${API_PORT} ya en uso; reutilizando instancia existente.`);
    try {
      mqttClient.end(true);
    } catch {}
    process.exit(0);
  }
  console.error('[api-server] Error en servidor HTTP:', err.message);
  try {
    mqttClient.end(true);
  } catch {}
  process.exit(1);
});

server.listen(API_PORT, API_HOST, () => {
  console.log(`[api-server] API Wi-Fi / MQTT escuchando en http://${API_HOST}:${API_PORT}`);
});

function shutdown() {
  try {
    mqttClient.end(true);
  } catch {}
  server.close(() => process.exit(0));
  setTimeout(() => process.exit(0), 500);
}

process.on('SIGINT', shutdown);
process.on('SIGTERM', shutdown);
