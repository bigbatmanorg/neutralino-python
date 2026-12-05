// Test-only page probes for ui.Terminal native tests (tests/ui/test_terminal_native.py).
// Loaded with add_js_module after driver.mjs; reads xterm's DOM renderer output and
// records side effects (window.open, navigation, title). No eval, no xterm internals.
const s = window.NeutralinoUI.session;
const R = (name, fn) => s.backend.register(`uitest.${name}`, fn);
const frame = () => new Promise((r) => requestAnimationFrame(() => r()));

function host(id) {
  const e = document.querySelector(`[data-ui-id="${id}"]`);
  if (!e) throw new Error(`no terminal element for ${id}`);
  return e;
}
const rowText = (r) => r.textContent.replace(/ /g, ' ').replace(/\s+$/, '');

// Side effects untrusted output must not cause.
const opened = [];
window.open = (...a) => { opened.push(String(a[0])); return null; };
let unloads = 0;
window.addEventListener('beforeunload', () => { unloads += 1; });

// Tap on the terminal streams: every item the page receives, per component id, in
// order. The link pulls the next item only after xterm's write callback, so the
// received bytes are the bytes handed to xterm (wire v1, link.ts).
const taps = new Map();
const tapOf = (id) => {
  let t = taps.get(id);
  if (!t) taps.set(id, (t = { streams: [], chunks: [], bytes: 0, gaps: [], resets: 0, exits: [], next: null, misordered: 0 }));
  return t;
};
const origStream = s.backend.stream.bind(s.backend);
s.backend.stream = (name, params, options) => {
  const it = origStream(name, params, options);
  if (name !== 'ui_internal.terminal_stream') return it;
  const t = tapOf(params.id);
  t.streams.push({ from: params.from, epoch: params.epoch });
  return (async function* tap() {
    for await (const item of it) {
      if (item && typeof item === 'object') {
        if ('b' in item) {
          const bin = atob(item.b);
          const u = new Uint8Array(bin.length);
          for (let i = 0; i < bin.length; i++) u[i] = bin.charCodeAt(i);
          if (t.next !== null && item.o !== t.next) t.misordered += 1;
          t.next = item.o + u.length;
          t.chunks.push(u);
          t.bytes += u.length;
        } else if ('gap' in item) {
          t.gaps.push(item.gap);
          t.next = item.gap.to;
        } else if ('reset' in item) {
          t.resets += 1;
        } else if ('exit' in item) {
          t.exits.push(item.exit);
        }
      }
      yield item;
    }
  })();
};
R('term_tap', ({ id }) => {
  const t = tapOf(id);
  return { streams: t.streams, bytes: t.bytes, gaps: t.gaps, resets: t.resets, exits: t.exits, next: t.next, misordered: t.misordered };
});
R('term_tapDigest', async ({ id }) => {
  const t = tapOf(id);
  const all = new Uint8Array(t.bytes);
  let at = 0;
  for (const c of t.chunks) { all.set(c, at); at += c.length; }
  const d = new Uint8Array(await crypto.subtle.digest('SHA-256', all));
  return { bytes: t.bytes, sha256: [...d].map((b) => b.toString(16).padStart(2, '0')).join('') };
});

R('term_rows', ({ id }) => [...host(id).querySelectorAll('.xterm-rows > div')].map(rowText));
R('term_info', ({ id }) => {
  const h = host(id);
  const ta = h.querySelector('.xterm-helper-textarea');
  return {
    exit: h.querySelector('[data-terminal-exit]')?.getAttribute('data-terminal-exit') ?? null,
    state: h.querySelector('[data-terminal-state]')?.getAttribute('data-terminal-state') ?? null,
    title: document.title,
    opened: [...opened],
    unloads,
    focused: document.activeElement === ta,
    rows: h.querySelectorAll('.xterm-rows > div').length,
    hasXterm: !!h.querySelector('.xterm'),
  };
});
// Classes and inline styles of the spans holding `text` in the visible rows.
R('term_spans', ({ id, text }) => [...host(id).querySelectorAll('.xterm-rows span')]
  .filter((sp) => sp.textContent.includes(text))
  .map((sp) => ({ text: sp.textContent, cls: sp.className, style: sp.getAttribute('style') ?? '', w: sp.getBoundingClientRect().width })));
// Rect of the first visible span containing `text` (page coordinates).
R('term_textRect', ({ id, text }) => {
  const sp = [...host(id).querySelectorAll('.xterm-rows span')].find((e) => e.textContent.includes(text));
  if (!sp) return null;
  const r = sp.getBoundingClientRect();
  return { x: r.x, y: r.y, w: r.width, h: r.height };
});
R('term_cell', ({ id }) => {
  const r = host(id).querySelector('.xterm-rows > div')?.getBoundingClientRect();
  return r ? { w: r.width, h: r.height } : null;
});
R('term_html', ({ id, n = 4000 }) => host(id).innerHTML.slice(0, n));
R('term_frames', async ({ n = 2 }) => { for (let i = 0; i < n; i++) await frame(); return true; });
