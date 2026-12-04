// Test-only page driver for the communication-pattern tests (add_js_module).
// Acts as an application page would: calls Python exposed functions, consumes
// streams at its own pace, registers page functions Python can call, records
// native broadcast events and text changes. Explicit operations, no eval.
const ui = window.NeutralinoUI;
const be = ui.session.backend;
const R = (name, fn) => be.register(`pat.${name}`, fn);
const sleep = (ms) => new Promise((r) => setTimeout(r, ms));
const err = (e) => ({ code: e.code ?? 'ERROR', message: String(e.message), details: e.details ?? null });

// ---- calls (page -> Python) with progress and abort
const jobs = new Map();
R('start', ({ key, method, params = null, timeoutMs }) => {
  const ac = new AbortController();
  const j = { progress: [], done: false, value: null, error: null, ac, t0: performance.now(), ms: null };
  jobs.set(key, j);
  const opts = { signal: ac.signal, onProgress: (v) => j.progress.push(v) };
  if (timeoutMs !== undefined) opts.timeoutMs = timeoutMs;
  be.invoke(method, params, opts).then(
    (v) => { j.value = v; },
    (e) => { j.error = err(e); },
  ).finally(() => { j.done = true; j.ms = performance.now() - j.t0; });
  return true;
});
R('job', ({ key }) => {
  const { progress, done, value, error, ms } = jobs.get(key);
  return { progress, done, value, error, ms };
});
R('abort', ({ key }) => { jobs.get(key).ac.abort(); return true; });

// ---- streams consumed at the page's pace
const streams = new Map();
R('streamStart', ({ key, method, params = null, credit }) => {
  const ac = new AbortController();
  const opts = { signal: ac.signal };
  if (credit !== undefined) opts.credit = credit;
  const it = be.stream(method, params, opts);
  const s = { it: it[Symbol.asyncIterator](), items: [], done: false, error: null, ac, t0: performance.now(), firstMs: null };
  streams.set(key, s);
  return true;
});
R('streamTake', async ({ key, n }) => {
  const s = streams.get(key);
  try {
    for (let i = 0; i < n && !s.done; i++) {
      const r = await s.it.next();
      if (r.done) { s.done = true; break; }
      if (s.firstMs === null) s.firstMs = performance.now() - s.t0;
      s.items.push(r.value);
    }
  } catch (e) { s.error = err(e); s.done = true; }
  return { count: s.items.length, last: s.items[s.items.length - 1] ?? null, done: s.done, error: s.error, firstMs: s.firstMs };
});
R('streamItems', ({ key }) => streams.get(key).items);
R('streamAbort', ({ key }) => { streams.get(key).ac.abort(); return true; });

// ---- native broadcast events and text changes, in arrival order
const seen = [];
R('listen', ({ names }) => {
  for (const n of names) window.Neutralino.events.on(n, (e) => seen.push({ name: n, detail: e.detail }));
  return true;
});
R('events', () => seen.slice());
const observed = new Map();
R('observe', ({ id }) => {
  const e = document.querySelector(`[data-ui-id="${id}"]`);
  const log = [e.textContent];
  new MutationObserver(() => { const t = e.textContent; if (t !== log[log.length - 1]) log.push(t); })
    .observe(e, { childList: true, characterData: true, subtree: true });
  observed.set(id, log);
  return true;
});
R('observed', ({ id }) => observed.get(id).slice());

// ---- visible notifications (Window.notify)
R('notifications', () => [...document.querySelectorAll('.mantine-Notification-root')].map((e) => e.textContent));

// ---- page functions Python awaits through a CustomComponent. The example's own
// module registers 'page-functions'; this one adds slow/hanging functions and
// lets the test choose what window.confirm answers.
window.__confirm = (message) => { pageCalls.push(`confirm:${message}`); return answer.confirm; };
const pageCalls = [];
const answer = { confirm: true };
R('setAnswer', (v) => { Object.assign(answer, v); return true; });
R('pageCalls', () => pageCalls.slice());
ui.registerComponent('slow-page', () => ({
  mount(el) { el.textContent = 'slow page'; },
  update() {},
  command(name, data) {
    pageCalls.push(name);
    if (name === 'slow') return sleep(data.ms).then(() => 'late');
    if (name === 'hang') return new Promise(() => {});
    if (name === 'echo') return data;
    throw new Error(`unknown page function ${name}`);
  },
  dispose() { pageCalls.push('dispose'); },
}));

// ---- small helpers
R('sleep', ({ ms }) => sleep(ms).then(() => 'slept'));
R('checks', () => [...document.querySelectorAll('input[type=checkbox]')].map((e) => e.checked));
R('localKeys', () => Object.keys(window.localStorage));
