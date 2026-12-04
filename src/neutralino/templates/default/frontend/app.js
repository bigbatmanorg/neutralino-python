// Frontend logic. The official client (neutralino.js) talks to the runtime;
// python-bridge.mjs talks to the Python backend through it.
import { PythonBackend } from './python-bridge.mjs';

Neutralino.init();
const backend = new PythonBackend(NL_PYTHON_EXTENSION_ID);
const output = document.getElementById('output');

document.getElementById('greet').addEventListener('submit', async (event) => {
  event.preventDefault();
  const name = document.getElementById('name').value;
  try {
    output.textContent = await backend.invoke('greet', { name });
  } catch (err) {
    output.textContent = `Error ${err.code}: ${err.message}`;
  }
});

document.getElementById('count').addEventListener('click', async () => {
  const items = document.getElementById('items');
  const progress = document.getElementById('progress');
  items.replaceChildren();
  for await (const n of backend.stream('count', { n: 20 }, { onProgress: (p) => { progress.value = p.current; } })) {
    const li = document.createElement('li');
    li.textContent = String(n);
    items.append(li);
  }
});
