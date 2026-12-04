import { PythonBackend } from './python-bridge.mjs';

Neutralino.init();
const backend = new PythonBackend(NL_PYTHON_EXTENSION_ID);
const $ = (id) => document.getElementById(id);
let controller = null;

$('start').addEventListener('click', async () => {
  controller = new AbortController();
  $('start').disabled = true; $('cancel').disabled = false;
  $('status').textContent = 'running';
  try {
    const r = await backend.invoke('crunch', { seconds: 10 }, {
      signal: controller.signal, timeoutMs: 60000,
      onProgress: (p) => { $('bar').value = p.current; },
    });
    $('status').textContent = `done: ${r.rounds} rounds, ${r.digest}`;
  } catch (e) {
    $('status').textContent = `${e.code}: ${e.message}`;
  } finally {
    $('start').disabled = false; $('cancel').disabled = true;
  }
});
$('cancel').addEventListener('click', () => controller?.abort());

setInterval(async () => {
  const t = performance.now();
  try { await backend.invoke('ping'); $('ping').textContent = `${Math.round(performance.now() - t)} ms`; } catch { /* not ready */ }
}, 1000);
