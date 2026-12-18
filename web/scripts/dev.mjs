import { spawn } from 'node:child_process';
import path from 'node:path';
import { fileURLToPath } from 'node:url';

const __dirname = path.dirname(fileURLToPath(import.meta.url));
const webRoot = path.resolve(__dirname, '..');
const isWin = process.platform === 'win32';

const api = spawn('node', [path.join(__dirname, 'api-server.mjs')], {
  cwd: webRoot,
  stdio: 'inherit',
  shell: isWin,
});

const astro = spawn(isWin ? 'npm.cmd' : 'npm', ['run', 'dev:astro'], {
  cwd: webRoot,
  stdio: 'inherit',
  shell: isWin,
});

let shuttingDown = false;

function shutdown(code = 0) {
  if (shuttingDown) return;
  shuttingDown = true;
  if (!api.killed) api.kill('SIGTERM');
  if (!astro.killed) astro.kill('SIGTERM');
  setTimeout(() => process.exit(code), 300);
}

process.on('SIGINT', () => shutdown(0));
process.on('SIGTERM', () => shutdown(0));

api.on('exit', (code) => {
  if (!shuttingDown && code && code !== 0) shutdown(code);
});

astro.on('exit', (code) => {
  if (!shuttingDown && code && code !== 0) shutdown(code);
});
