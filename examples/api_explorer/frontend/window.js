// Page of the managed window opened by the window demo.
import { PythonBackend } from './python-bridge.mjs';

Neutralino.init();
const backend = new PythonBackend(NL_PYTHON_EXTENSION_ID);
const out = document.getElementById('out');

backend.ready().then(
  () => { out.textContent = `Connected as ${NL_PYTHON_EXTENSION_ID}.`; },
  (e) => { out.textContent = `Not connected: ${e.code || e}`; },
);
document.getElementById('ping').addEventListener('click', async () => {
  try {
    out.textContent = JSON.stringify(await backend.invoke('rpc_demo', { name: 'managed window' }), null, 2);
  } catch (e) {
    out.textContent = `Error ${e.code}: ${e.message}`;
  }
});
