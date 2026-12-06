// Test-only page probes for StreamingText, StreamingMarkdown and LogViewer native
// tests (tests/ui/test_streaming_native.py). Loaded with add_js_module after
// driver.mjs. Reads the DOM the adapters produce (data-stream-*, data-log-*), taps
// the `ui_internal.text_stream` items the page receives, and observes DOM
// mutations (update rate, forbidden elements). No eval, no adapter internals.
const s = window.NeutralinoUI.session;
const R = (name, fn) => s.backend.register(`uitest.${name}`, fn);
const frame = () => new Promise((r) => requestAnimationFrame(() => r()));

function host(id) {
  const e = document.querySelector(`[data-ui-id="${id}"]`);
  if (!e) throw new Error(`no element for ${id}`);
  return e;
}
const streamBody = (id) => host(id).querySelector('[data-stream-markdown],[data-stream-text]');
const hex = (buf) => [...new Uint8Array(buf)].map((b) => b.toString(16).padStart(2, '0')).join('');

// ------------------------------------------------------------------ stream tap
// Every text_stream item the page receives, per component id (the client
// consumes items as they come; frames are applied per animation frame).
const taps = new Map();
const tapOf = (id) => {
  let t = taps.get(id);
  if (!t) taps.set(id, (t = { streams: [], textItems: 0, chars: 0, resets: 0, finishes: [], hb: 0, first: null, last: null }));
  return t;
};
const origStream = s.backend.stream.bind(s.backend);
s.backend.stream = (name, params, options) => {
  const it = origStream(name, params, options);
  if (name !== 'ui_internal.text_stream') return it;
  const t = tapOf(params.id);
  t.streams.push({ from: params.from, epoch: params.epoch });
  return (async function* tap() {
    for await (const item of it) {
      if (item && typeof item === 'object') {
        if ('t' in item) {
          t.textItems += 1;
          t.chars += item.n;
          const now = performance.now();
          if (t.first === null) t.first = now;
          t.last = now;
        } else if ('reset' in item) t.resets += 1;
        else if ('finish' in item) t.finishes.push(item.finish);
        else if ('hb' in item) t.hb += 1;
      }
      yield item;
    }
  })();
};
R('st_tap', ({ id }) => {
  const t = tapOf(id);
  return { ...t, spanMs: t.first === null ? 0 : t.last - t.first };
});

// --------------------------------------------------------------- stream state
R('st_info', ({ id }) => {
  const h = document.querySelector(`[data-ui-id="${id}"]`);
  if (!h) return null;
  const body = h.querySelector('[data-stream-markdown],[data-stream-text]');
  const sc = h.querySelector('[data-stream-scroll]');
  return {
    state: h.getAttribute('data-stream-state'),
    status: h.getAttribute('data-stream-status'),
    error: h.querySelector('[data-stream-error]')?.textContent ?? null,
    copy: !!h.querySelector('[data-stream-copy]'),
    hasBody: !!body,
    textLength: body ? body.textContent.length : 0,
    scroll: sc ? { top: sc.scrollTop, height: sc.scrollHeight, client: sc.clientHeight } : null,
  };
});
R('st_text', ({ id }) => streamBody(id).textContent);
R('st_html', ({ id }) => streamBody(id).innerHTML);
R('md_html', ({ id }) => host(id).querySelector('[data-markdown]').innerHTML);
// SHA-256 of the UTF-8 of the shown text, and its length in code points.
R('st_digest', async ({ id }) => {
  const text = streamBody(id).textContent;
  const bytes = new TextEncoder().encode(text);
  return { codePoints: [...text].length, bytes: bytes.length, sha256: hex(await crypto.subtle.digest('SHA-256', bytes)) };
});
R('st_scrollTo', ({ id, top }) => {
  const sc = host(id).querySelector('[data-stream-scroll]');
  sc.scrollTop = top;
  return sc.scrollTop;
});

// ---------------------------------------------------------- mutation observers
// One observer per key on a stream body: the time of every callback (one per
// applied frame), and any forbidden node or attribute present at that moment.
const FORBIDDEN = 'script,iframe,object,embed,[onerror],[onload],[onclick],a[href^="javascript:" i]';
const observers = new Map();
R('obs_start', ({ id, key }) => {
  const target = streamBody(id);
  const rec = { times: [], violations: [], checks: 0 };
  const check = () => {
    rec.checks += 1;
    for (const e of target.querySelectorAll(FORBIDDEN)) rec.violations.push(e.outerHTML.slice(0, 200));
  };
  const mo = new MutationObserver(() => {
    rec.times.push(performance.now());
    check();
  });
  mo.observe(target, { childList: true, subtree: true, characterData: true, attributes: true });
  observers.get(key)?.mo.disconnect();
  observers.set(key, { mo, rec });
  return true;
});
R('obs_get', ({ key }) => {
  const o = observers.get(key);
  if (!o) return null;
  const t = o.rec.times;
  const span = t.length > 1 ? t[t.length - 1] - t[0] : 0;
  return { callbacks: t.length, spanMs: span, rateHz: span > 0 ? ((t.length - 1) * 1000) / span : 0, violations: o.rec.violations, checks: o.rec.checks };
});
// Forbidden elements anywhere inside a component (driver.mjs `pwned` reads the side effect).
R('forbidden', ({ id }) => [...host(id).querySelectorAll(FORBIDDEN)].map((e) => e.outerHTML.slice(0, 200)));

// ------------------------------------------------------------------ LogViewer
// Every log_query the page sends: when, the window asked for, and the answer's size.
const queries = [];
const origInvoke = s.backend.invoke.bind(s.backend);
s.backend.invoke = (name, params, ...rest) => {
  const p = origInvoke(name, params, ...rest);
  if (name !== 'ui_internal.log_query') return p;
  const q = { t: Math.round(performance.now()), start: params.start, count: params.count, ms: null, rows: null, total: null };
  queries.push(q);
  return p.then((a) => {
    q.ms = Math.round(performance.now() - q.t);
    q.rows = a?.rows?.length ?? null;
    q.total = a?.total ?? null;
    scrollWhenAnswered();
    return a;
  });
};
R('lv_queries', ({ since = 0 }) => queries.filter((q) => q.t >= since));
// No query in flight and none answered in the last `quietMs` (the re-query throttle is 100 ms).
R('lv_idle', ({ quietMs = 250 }) => {
  const now = performance.now();
  return queries.every((q) => q.ms !== null && now - (q.t + q.ms) > quietMs);
});
// Arm a scroll for the moment the next log_query answer reaches the page, before the
// viewer applies it: as a user's scroll that lands while a query is in flight.
let armed = null;
R('lv_armScroll', ({ id, frac }) => {
  const sc = host(id).querySelector('[data-log-scroll]');
  armed = { sc, frac, done: null };
  return true;
});
R('lv_armed', () => (armed ? armed.done : null));
const scrollWhenAnswered = () => {
  if (!armed || armed.done) return;
  const { sc, frac } = armed;
  const target = Math.round(frac * (sc.scrollHeight - sc.clientHeight));
  sc.scrollTop = target;
  const at = sc.scrollTop;
  armed.done = { target, at, after: null };
  const d = armed.done;
  // read the position after the scroll event and two frames
  requestAnimationFrame(() => requestAnimationFrame(() => { d.after = sc.scrollTop; }));
};
R('now', () => Math.round(performance.now()));
R('lv_info', ({ id }) => {
  const h = host(id);
  const sc = h.querySelector('[data-log-scroll]');
  return {
    total: Number(h.getAttribute('data-log-total')),
    dropped: Number(h.getAttribute('data-log-dropped')),
    droppedText: h.querySelector('[data-log-dropped-text]')?.textContent ?? null,
    following: h.hasAttribute('data-log-following'),
    domRows: h.querySelectorAll('[role="row"]').length,
    loading: h.querySelectorAll('[data-log-loading]').length,
    scroll: { top: sc.scrollTop, height: sc.scrollHeight, client: sc.clientHeight },
  };
});
// The loaded rows that intersect the visible part of the scroller, top to bottom.
function visible(h) {
  const sc = h.querySelector('[data-log-scroll]');
  const top = sc.scrollTop;
  const bottom = top + sc.clientHeight;
  return [...h.querySelectorAll('[role="row"]')]
    .filter((r) => r.offsetTop + r.offsetHeight > top && r.offsetTop < bottom)
    .sort((a, b) => a.offsetTop - b.offsetTop);
}
const rowOf = (r) => ({
  seq: r.hasAttribute('data-log-row') ? Number(r.getAttribute('data-log-row')) : null,
  level: r.querySelector('[data-log-level]')?.getAttribute('data-log-level') ?? null,
  message: r.querySelector('[data-log-message]')?.textContent ?? null,
});
R('lv_visible', ({ id }) => visible(host(id)).map(rowOf));
// Jump the scroller to `frac` of its range (a scroll event follows natively) and
// time until every visible row holds a record (frames polled, deadline 10 s).
R('lv_jump', async ({ id, frac }) => {
  const h = host(id);
  const sc = h.querySelector('[data-log-scroll]');
  const t0 = performance.now();
  const target = Math.round(frac * (sc.scrollHeight - sc.clientHeight));
  const events = [];
  const onScroll = () => events.push([Math.round(performance.now() - t0), sc.scrollTop, sc.scrollHeight]);
  sc.addEventListener('scroll', onScroll);
  setTimeout(() => sc.removeEventListener('scroll', onScroll), 2000);
  sc.scrollTop = target;
  const trace = [sc.scrollTop];
  for (;;) {
    await frame();
    trace.push(sc.scrollTop);
    if (Math.abs(sc.scrollTop - target) > 1) return { ms: performance.now() - t0, top: sc.scrollTop, target, trace, events, moved: true, t0: Math.round(t0) };
    const rows = visible(h);
    if (rows.length > 0 && rows.every((r) => r.hasAttribute('data-log-row'))) break;
    if (performance.now() - t0 > 10000) throw new Error('rows not loaded after a scroll jump');
  }
  return { ms: performance.now() - t0, top: sc.scrollTop, target, trace, events, moved: false };
});
R('sel_rect', ({ selector, index = 0 }) => {
  const e = document.querySelectorAll(selector)[index];
  if (!e) return null;
  const r = e.getBoundingClientRect();
  return { x: r.x, y: r.y, w: r.width, h: r.height };
});
// The clickable label of a LogViewer level chip (the data attribute may sit on the
// hidden checkbox or on the chip's root, depending on Mantine's prop routing).
R('lv_chipRect', ({ id, level }) => {
  const e = host(id).querySelector(`[data-log-level-chip="${level}"]`);
  if (!e) return null;
  const target = e.labels?.[0] ?? e.querySelector('label') ?? e.closest('label') ?? e;
  const r = target.getBoundingClientRect();
  return { x: r.x, y: r.y, w: r.width, h: r.height, checked: e.matches('input') ? e.checked : !!e.querySelector('input')?.checked };
});
// Images inside a component: whether loading ended (error or load) and their attributes.
R('images', ({ id }) => [...host(id).querySelectorAll('img')].map((i) => ({
  complete: i.complete,
  attrs: [...i.attributes].map((a) => a.name),
})));
R('sel_checked',({ selector }) => [...document.querySelectorAll(selector)].map((e) => !!e.checked));
R('st_frames', async ({ n = 2 }) => { for (let i = 0; i < n; i++) await frame(); return true; });
