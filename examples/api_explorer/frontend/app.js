// API Explorer frontend (plain JS, no framework).
//
// Everything native goes through Python: the page calls the exposed
// functions of examples/api_explorer/app.py with python-bridge.mjs. The
// catalog comes from explorer_catalog() (generated from the inventory), and
// every native call goes through explorer_call(), which enforces the
// explorer's safety rules. The page only uses the official client directly
// for Neutralino.init() and to listen to a few native events.
import { PythonBackend } from './python-bridge.mjs';

Neutralino.init();
const backend = new PythonBackend(NL_PYTHON_EXTENSION_ID, { timeoutMs: 30000 });
const SELFTEST = typeof NL_EXPLORER_SELFTEST === 'string' ? NL_EXPLORER_SELFTEST : '';
const report = (name, data) => Neutralino.events.broadcast(name, data);
window.addEventListener('error', (e) => report('explorerPageError', String(e.message)));
window.addEventListener('unhandledrejection', (e) =>
  report('explorerPageError', String(e.reason && (e.reason.code || e.reason.message || e.reason))));

const $ = (id) => document.getElementById(id);
const el = (tag, props = {}, ...children) => {
  const node = Object.assign(document.createElement(tag), props);
  for (const c of children) node.append(c);
  return node;
};
const state = { catalog: null, info: null, byId: new Map(), current: null, paused: false };

// ------------------------------------------------------------------ menu
function badgeClass(gate) {
  return { 'read-only': 'ok', confirm: 'warn', fixture: 'warn', desktop: 'danger' }[gate] || 'muted';
}

function renderMenu() {
  const q = $('filter').value.trim().toLowerCase();
  const onlyCallable = $('only-callable').checked;
  const menu = $('menu');
  menu.replaceChildren();
  for (const ns of state.catalog.namespaces) {
    const items = state.catalog.entries.filter((e) => (e.python.namespace || e.namespace) === ns)
      .filter((e) => !onlyCallable || e.policy.callable)
      .filter((e) => !q || [e.id, e.python.name || '', e.safety, e.policy.gate]
        .some((s) => s.toLowerCase().includes(q)));
    if (!items.length) continue;
    const list = el('ul');
    for (const e of items) {
      const btn = el('button', { type: 'button', className: 'entry-btn' },
        el('span', { className: 'name', textContent: e.python.name || e.upstream_name }),
        el('span', { className: `badge ${badgeClass(e.policy.gate)}`, textContent: e.policy.gate }));
      btn.dataset.id = e.id;
      btn.setAttribute('aria-label', `${e.id}, ${e.policy.gate}, safety ${e.safety}`);
      if (state.current && state.current.id === e.id) btn.setAttribute('aria-current', 'true');
      btn.addEventListener('click', () => { selectEntry(e.id); $('entry').focus(); });
      list.append(el('li', {}, btn));
    }
    menu.append(el('section', {}, el('h3', { textContent: ns }), list));
  }
  if (!menu.children.length) menu.append(el('p', { className: 'hint', textContent: 'No entries match.' }));
}

$('menu').addEventListener('keydown', (ev) => {
  if (ev.key !== 'ArrowDown' && ev.key !== 'ArrowUp' && ev.key !== 'Home' && ev.key !== 'End') return;
  const buttons = [...$('menu').querySelectorAll('button.entry-btn')];
  if (!buttons.length) return;
  const i = buttons.indexOf(document.activeElement);
  let next = i;
  if (ev.key === 'ArrowDown') next = Math.min(buttons.length - 1, i + 1);
  if (ev.key === 'ArrowUp') next = Math.max(0, i - 1);
  if (ev.key === 'Home') next = 0;
  if (ev.key === 'End') next = buttons.length - 1;
  buttons[next].focus();
  ev.preventDefault();
});
$('filter').addEventListener('input', renderMenu);
$('only-callable').addEventListener('change', renderMenu);

// ------------------------------------------------------------- entry view
function defaultFor(entry, arg) {
  const root = state.info.tempRoot;
  if (arg.type === 'path') {
    if (arg.python_name === 'destination') return `${root}/copy.txt`;
    if (arg.python_name === 'cwd' || arg.python_name === 'target') return root;
    if (entry.id === 'filesystem.createDirectory') return `${root}/new-dir`;
    if (entry.id === 'filesystem.readDirectory' || entry.id === 'filesystem.createWatcher') return root;
    if (entry.id === 'window.snapshot') return `${root}/snapshot.png`;
    return `${root}/hello.txt`;
  }
  const byName = {
    key: 'HOME', data: 'Hello from the API Explorer.\n', message: 'hello from the API Explorer',
    event: 'explorerDemo', title: 'API Explorer', url: 'https://example.com/',
  };
  if (entry.id === 'os.getPath' && arg.python_name === 'name') return 'documents';
  if (arg.required && arg.python_name in byName && ['str', 'bytes'].includes(arg.type)) {
    return byName[arg.python_name];
  }
  return '';
}

function signature(entry) {
  if (!entry.python.name) return `(${entry.status}) no Python wrapper`;
  const parts = [];
  let kwOnly = false;
  for (const a of entry.args) {
    if (!a.positional && !kwOnly) { parts.push('*'); kwOnly = true; }
    parts.push(a.required ? a.python_name : `${a.python_name}=…`);
  }
  return `await app.client.${entry.python.namespace}.${entry.python.name}(${parts.join(', ')}) -> ${entry.returns}`;
}

function argControl(entry, arg) {
  const id = `arg-${arg.python_name}`;
  const wrap = el('div', { className: 'arg' });
  const req = arg.required ? 'required' : 'optional, leave empty to omit';
  wrap.append(el('label', { htmlFor: id },
    el('code', { textContent: arg.python_name }), ` (${arg.type}; ${req})`));
  let control;
  if (entry.safety === 'process-spawn' && arg.python_name === 'command') {
    control = el('select', { id });
    for (const [name, desc] of Object.entries(state.info.fixtures)) {
      control.append(el('option', { value: name, textContent: `${name}: ${desc}` }));
    }
  } else if (arg.type === 'bool') {
    control = el('select', { id });
    if (!arg.required) control.append(el('option', { value: '', textContent: '(omit)' }));
    control.append(el('option', { value: 'true', textContent: 'true' }),
      el('option', { value: 'false', textContent: 'false' }));
  } else if (arg.type === 'int' || arg.type === 'float') {
    control = el('input', { id, type: 'number', step: arg.type === 'int' ? '1' : 'any' });
  } else if (['str', 'path', 'bytes', 'str | None'].includes(arg.type)) {
    control = el('input', { id, type: 'text', autocomplete: 'off', value: defaultFor(entry, arg) });
  } else {
    control = el('textarea', { id, rows: 3, placeholder: 'JSON value' });
  }
  control.dataset.arg = arg.python_name;
  control.dataset.type = arg.type;
  const hintText = [arg.doc, arg.type === 'path' ? 'Must resolve inside the temp root.' : '',
    arg.type === 'bytes' ? 'Sent as UTF-8 text.' : ''].filter(Boolean).join(' ');
  if (hintText) {
    const hid = `${id}-hint`;
    control.setAttribute('aria-describedby', hid);
    wrap.append(control, el('p', { id: hid, className: 'hint', textContent: hintText }));
  } else {
    wrap.append(control);
  }
  return wrap;
}

function fact(dl, name, value) {
  if (value === undefined || value === null || value === '' ||
      (Array.isArray(value) && !value.length)) return;
  dl.append(el('dt', { textContent: name }),
    el('dd', { textContent: Array.isArray(value) ? value.join(', ') : String(value) }));
}

function selectEntry(id) {
  const entry = state.byId.get(id);
  if (!entry) throw new Error(`unknown entry ${id}`);
  state.current = entry;
  for (const b of document.querySelectorAll('button.entry-btn')) {
    if (b.dataset.id === id) b.setAttribute('aria-current', 'true'); else b.removeAttribute('aria-current');
  }
  $('entry-title').textContent = entry.id;
  $('entry-body').hidden = false;
  $('entry-intro').hidden = true;
  $('entry-signature').textContent = signature(entry);
  const dl = $('entry-facts');
  dl.replaceChildren();
  fact(dl, 'Status', entry.status);
  fact(dl, 'Safety class', entry.safety);
  fact(dl, 'Explorer gate', `${entry.policy.gate}: ${entry.policy.reason}`);
  fact(dl, 'Returns', entry.returns);
  fact(dl, 'Platforms', entry.os);
  fact(dl, 'Modes', entry.modes);
  fact(dl, 'Native errors', entry.errors);
  fact(dl, 'Events', entry.events);
  fact(dl, 'Notes', entry.notes);
  $('args').replaceChildren(...entry.args.map((a) => argControl(entry, a)));
  if (!entry.args.length) $('args').append(el('p', { className: 'hint', textContent: 'No arguments.' }));
  $('confirm').checked = false;
  $('confirm-row').hidden = !entry.policy.confirm;
  $('confirm-label').textContent = `I confirm this ${entry.safety} call may change state`;
  $('run').disabled = entry.status !== 'wrapped';
  $('result-summary').textContent = entry.policy.callable ? 'Nothing run yet.' :
    `Not callable here: ${entry.policy.reason}`;
  $('result-text').textContent = '';
  $('result').className = '';
}

function collectArgs() {
  const args = {};
  for (const c of $('args').querySelectorAll('[data-arg]')) {
    const raw = c.value;
    const type = c.dataset.type;
    if (raw === '') continue;
    if (type === 'bool') args[c.dataset.arg] = raw === 'true';
    else if (type === 'int' || type === 'float') args[c.dataset.arg] = Number(raw);
    else if (['str', 'path', 'bytes', 'str | None'].includes(type)) args[c.dataset.arg] = raw;
    else {
      try { args[c.dataset.arg] = JSON.parse(raw); } catch (e) {
        throw Object.assign(new Error(`${c.dataset.arg}: invalid JSON (${e.message})`), { code: 'PAGE_BAD_JSON' });
      }
    }
  }
  return args;
}

function describeValue(value) {
  if (value && typeof value === 'object' && typeof value.$bytes === 'string') {
    let preview = '';
    try { preview = new TextDecoder('utf-8', { fatal: false }).decode(Uint8Array.from(atob(value.$bytes), (ch) => ch.charCodeAt(0))); } catch { preview = ''; }
    return `${value.length} bytes (base64 ${value.$bytes.slice(0, 80)}${value.$bytes.length > 80 ? '…' : ''})\nAs UTF-8: ${preview}`;
  }
  return value === undefined ? 'undefined' : JSON.stringify(value, null, 2);
}

async function runCurrent() {
  const entry = state.current;
  const out = $('result');
  out.className = 'busy';
  $('result-summary').textContent = `Running ${entry.id}…`;
  $('result-text').textContent = '';
  const t0 = performance.now();
  let res;
  try {
    res = await backend.invoke('explorer_call',
      { entry_id: entry.id, args: collectArgs(), confirm: $('confirm').checked });
  } catch (e) {
    res = { ok: false, code: e.code || 'PAGE_ERROR', message: e.message || String(e) };
  }
  const ms = Math.round(performance.now() - t0);
  if (res.ok) {
    out.className = 'ok';
    $('result-summary').textContent = `OK: ${entry.id} returned in ${ms} ms.`;
    $('result-text').textContent = describeValue(res.value);
  } else {
    out.className = 'error';
    const kind = res.refused ? 'Refused by the explorer' : (res.native ? 'Native error' : 'Error');
    $('result-summary').textContent = `${kind}: ${res.code}`;
    $('result-text').textContent = res.message;
  }
  return res;
}

$('entry-form').addEventListener('submit', (ev) => { ev.preventDefault(); runCurrent(); });

// --------------------------------------------------------------- RPC demo
async function rpcDemo(fail) {
  const out = $('rpc-out');
  try {
    const v = await backend.invoke('rpc_demo', { name: $('rpc-name').value, fail });
    out.textContent = JSON.stringify(v, null, 2);
  } catch (e) {
    out.textContent = `RpcError ${e.code}: ${e.message}`;
  }
}
$('rpc-form').addEventListener('submit', (ev) => { ev.preventDefault(); rpcDemo(false); });
$('rpc-fail').addEventListener('click', () => rpcDemo(true));

// ------------------------------------------------------- stream and cancel
let streamAbort = null;
async function runStream(n, delayMs, stopAfter = Infinity) {
  const ctrl = new AbortController();
  streamAbort = ctrl;
  $('stream-start').disabled = true;
  $('stream-cancel').disabled = false;
  $('stream-progress').max = n;
  $('stream-progress').value = 0;
  const got = [];
  let outcome = 'done';
  try {
    const s = backend.stream('stream_demo', { n, delay_ms: delayMs }, {
      signal: ctrl.signal,
      onProgress: (p) => { $('stream-progress').value = p.current; },
    });
    for await (const v of s) {
      got.push(v);
      $('stream-out').textContent = `Received ${got.length} item(s), last ${v}.`;
      if (got.length >= stopAfter) { ctrl.abort(); break; }
    }
  } catch (e) {
    outcome = e.code === 'CANCELLED' ? 'cancelled' : `error ${e.code || e}`;
  }
  if (ctrl.signal.aborted) outcome = 'cancelled';
  $('stream-out').textContent = `Stream ${outcome} after ${got.length} item(s).`;
  $('stream-start').disabled = false;
  $('stream-cancel').disabled = true;
  streamAbort = null;
  return { outcome, count: got.length, inOrder: got.every((v, i) => v === i) };
}
$('stream-form').addEventListener('submit', (ev) => {
  ev.preventDefault();
  runStream(Number($('stream-n').value) || 1, Number($('stream-delay').value) || 0);
});
$('stream-cancel').addEventListener('click', () => { if (streamAbort) streamAbort.abort(); });

// ------------------------------------------------------------ window demo
$('window-open').addEventListener('click', async () => {
  $('window-out').textContent = 'Opening…';
  try {
    const r = await backend.invoke('window_open', {});
    $('window-out').textContent = r.already ? `Window ${r.id} is already open.` : `Opened ${r.id}.`;
  } catch (e) { $('window-out').textContent = `Error ${e.code}: ${e.message}`; }
});
$('window-close').addEventListener('click', async () => {
  try {
    const r = await backend.invoke('window_close', {});
    $('window-out').textContent = r.closed ? `Closed ${r.id}.` : 'No managed window was open.';
  } catch (e) { $('window-out').textContent = `Error ${e.code}: ${e.message}`; }
});

// ---------------------------------------------------------- event monitor
const MAX_ROWS = 300;
let eventCount = 0;
function addEvent(ev) {
  eventCount += 1;
  $('events-count').textContent = `${eventCount} events`;
  if (state.paused) return;
  const time = new Date((ev.t || Date.now() / 1000) * 1000).toLocaleTimeString();
  const data = ev.data === undefined || ev.data === null ? '' :
    (typeof ev.data === 'string' ? ev.data : JSON.stringify(ev.data));
  const row = el('tr', { className: `src-${ev.source}` },
    el('td', { textContent: time }),
    el('td', {}, el('span', { className: 'badge muted', textContent: ev.source })),
    el('td', { textContent: ev.name }),
    el('td', { className: 'data', textContent: data.length > 300 ? `${data.slice(0, 300)}…` : data }));
  const body = $('events');
  body.prepend(row);
  while (body.children.length > MAX_ROWS) body.lastElementChild.remove();
}
backend.register('explorer.event', (ev) => { addEvent(ev); return null; });
for (const name of ['windowFocus', 'windowBlur', 'spawnedProcess', 'watchFile']) {
  Neutralino.events.on(name, (e) => addEvent({ t: Date.now() / 1000, source: 'page', name, data: e.detail }));
}
$('events-pause').addEventListener('click', () => {
  state.paused = !state.paused;
  $('events-pause').setAttribute('aria-pressed', String(state.paused));
  $('events-pause').textContent = state.paused ? 'Resume' : 'Pause';
});
$('events-clear').addEventListener('click', () => {
  $('events').replaceChildren();
  eventCount = 0;
  $('events-count').textContent = '0 events';
});

// ------------------------------------------------------------- self test
// Used by tests/e2e/test_example_explorer.py: drive the real UI once and
// broadcast what it showed.
async function selftest(id) {
  const out = { id };
  selectEntry(id);
  out.result = await runCurrent();
  out.summary = $('result-summary').textContent;
  out.rendered = $('result-text').textContent;
  selectEntry('filesystem.writeFile');
  out.unconfirmed = await runCurrent();
  out.unconfirmedSummary = $('result-summary').textContent;
  out.rpc = await backend.invoke('rpc_demo', { name: 'selftest' });
  try { await backend.invoke('rpc_demo', { name: 'x', fail: true }); } catch (e) { out.rpcError = e.code; }
  out.stream = await runStream(1000, 5, 5);
  out.menuButtons = document.querySelectorAll('button.entry-btn').length;
  await report('explorerSelftest', out);
}

// ------------------------------------------------------------------ start
async function start() {
  await backend.ready();
  const [info, catalog, recent] = await Promise.all([
    backend.invoke('explorer_info', {}),
    backend.invoke('explorer_catalog', {}),
    backend.invoke('explorer_events', {}),
  ]);
  state.info = info;
  state.catalog = catalog;
  for (const e of catalog.entries) state.byId.set(e.id, e);
  $('temp-root').textContent = info.tempRoot;
  $('opt-in').textContent = info.allowDesktop ? `enabled (${info.optInEnv}=1)` :
    `off (set ${info.optInEnv}=1 to allow desktop entries)`;
  const wrapped = catalog.entries.filter((e) => e.status === 'wrapped').length;
  $('inventory').textContent = `${catalog.entries.length} entries, ${wrapped} wrapped (Neutralinojs ${catalog.upstream.core})`;
  renderMenu();
  for (const ev of recent) addEvent(ev);
  $('status').textContent = 'Connected to Python.';
  await report('explorerReady', { entries: catalog.entries.length });
  if (SELFTEST) await selftest(SELFTEST);
}
start().catch((e) => {
  $('status').textContent = `Failed to start: ${e.code || ''} ${e.message || e}`;
  report('explorerPageError', `start failed: ${e.code || e.message || e}`);
});
