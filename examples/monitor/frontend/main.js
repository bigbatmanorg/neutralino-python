import { PythonBackend } from './python-bridge.mjs';

Neutralino.init();
const backend = new PythonBackend(NL_PYTHON_EXTENSION_ID);
const gib = (n) => (n / 1024 ** 3).toFixed(1) + ' GiB';
let running = false;
let stopRequested = false;

async function showFacts() {
  const s = await backend.invoke('snapshot');
  const facts = { OS: `${s.os.name} ${s.os.version}`, CPU: `${s.cpu.model} (${s.cpu.logicalThreads} threads)`,
    'Physical memory': gib(s.memory.physical.total), Displays: s.displays };
  document.getElementById('facts').replaceChildren(...Object.entries(facts).flatMap(([k, v]) =>
    [Object.assign(document.createElement('dt'), { textContent: k }), Object.assign(document.createElement('dd'), { textContent: v })]));
}

async function watch() {
  running = true; stopRequested = false;
  for await (const r of backend.stream('watch', { interval_ms: 1000 })) {
    document.getElementById('mem').value = r.percent;
    document.getElementById('memtext').textContent = `${r.percent}% (${gib(r.used)} of ${gib(r.total)})`;
    if (stopRequested) break; // leaving the loop cancels the Python generator
  }
  running = false;
}

document.getElementById('toggle').addEventListener('click', (e) => {
  if (running) { stopRequested = true; e.target.textContent = 'Resume'; }
  else { e.target.textContent = 'Pause'; watch(); }
});
backend.ready().then(() => { showFacts(); watch(); });
