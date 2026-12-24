import crypto from 'node:crypto';
import fs from 'node:fs';
import path from 'node:path';
import { fileURLToPath } from 'node:url';

const __filename = fileURLToPath(import.meta.url);
const __dirname = path.dirname(__filename);
const webRoot = path.resolve(__dirname, '..');
const repoRoot = path.resolve(webRoot, '..');
const esp32Root = path.join(repoRoot, 'esp32');
const otaOutRoot = path.join(webRoot, 'public', 'ota');

const targets = [
  {
    id: 'riego',
    name: 'ESP32 Riego + Relé 5V (80mA)',
    sourcePath: path.join(esp32Root, 'riego', 'main.py'),
    destRelPath: 'riego/main.py',
    urlPath: '/ota/riego/main.py',
    downloadName: 'esp32-riego-main.py',
    hardware: 'ESP32 / ESP32-S3 + DHT22 + BMP180/BMP280/BME280 (Presión/Altitud) + Relé 5V (GPIO 16)',
    description:
      'Monitorea temperatura, humedad, presión (hPa) y altitud (m) con autodetección I2C (BMP180/BMP280/BME280) + DHT22, controla un relé 5V/80mA y soporta BLE (0x181A), MQTT TLS y OTA.',
    mqttTopicCmd: 'fadena/riego/cmd',
    mqttTopicState: 'fadena/riego/estado',
    bleName: 'ESP32-Riego-IoT',
  },
  {
    id: 'balanza',
    name: 'ESP32 Balanza 5 kg (HX711)',
    sourcePath: path.join(esp32Root, 'balanza', 'main.py'),
    destRelPath: 'balanza/main.py',
    urlPath: '/ota/balanza/main.py',
    downloadName: 'esp32-balanza-main.py',
    hardware: 'ESP32-S3 / ESP32 + Kit Balanza 5 kg + ADC HX711 24-bit (DT=GPIO 4, SCK=GPIO 5)',
    description:
      'Firmware MicroPython autocontenido con driver HX711, tara/calibración persistente en flash, detección de estabilidad y sobrecarga, BLE (0x181D), MQTT TLS y OTA.',
    mqttTopicCmd: 'fadena/balanza/cmd',
    mqttTopicState: 'fadena/balanza/estado',
    bleName: 'ESP32-Balanza-IoT',
  },
];

fs.mkdirSync(otaOutRoot, { recursive: true });

const firmwares = [];

for (const item of targets) {
  if (!fs.existsSync(item.sourcePath)) {
    throw new Error(`No se encontró el firmware fuente: ${item.sourcePath}`);
  }
  const content = fs.readFileSync(item.sourcePath, 'utf8');
  const destPath = path.join(otaOutRoot, item.destRelPath);
  fs.mkdirSync(path.dirname(destPath), { recursive: true });
  fs.writeFileSync(destPath, content, 'utf8');

  const versionMatch = content.match(/FIRMWARE_VERSION\s*=\s*["']([^"']+)["']/);
  const version = versionMatch ? versionMatch[1] : '1.0.0';
  const sha256 = crypto.createHash('sha256').update(content, 'utf8').digest('hex');
  const bytes = Buffer.byteLength(content, 'utf8');
  const stat = fs.statSync(item.sourcePath);

  firmwares.push({
    id: item.id,
    name: item.name,
    version,
    description: item.description,
    hardware: item.hardware,
    urlPath: item.urlPath,
    downloadName: item.downloadName,
    bytes,
    sha256,
    updatedAt: stat.mtime.toISOString(),
    mqttTopicCmd: item.mqttTopicCmd,
    mqttTopicState: item.mqttTopicState,
    bleName: item.bleName,
  });
}

const manifest = {
  generatedAt: new Date().toISOString(),
  firmwares,
};

fs.writeFileSync(
  path.join(otaOutRoot, 'manifest.json'),
  JSON.stringify(manifest, null, 2) + '\n',
  'utf8',
);

console.log(
  `[sync-ota] Sincronizados ${firmwares.length} firmwares OTA -> public/ota/manifest.json`,
);
