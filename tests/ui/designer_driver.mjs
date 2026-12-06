// Test-only page probes for tests/ui/test_designer_native.py. Explicit read-only
// operations over the SDK RPC bridge, no eval; input comes from real X11 events.
//
// Two pages load it:
// * the Designer page (a test copy of _data/designer with this module and the
//   stock python-bridge.mjs next to it): it opens its own bridge peer and calls
//   the test's `dz_hello` with its peer id;
// * a stock runtime page of the generated app (ui.AsyncApplication.add_js_module):
//   it registers on the renderer session's backend.
const errors = [];
const RO_LOOP = 'ResizeObserver loop completed with undelivered notifications.';
window.addEventListener('error', (e) => { if (e.message !== RO_LOOP) errors.push(String(e.message)); });
window.addEventListener('unhandledrejection', (e) => errors.push(String(e.reason && (e.reason.message || e.reason))));
document.addEventListener('securitypolicyviolation', (e) => errors.push(`CSP: ${e.violatedDirective} ${e.blockedURI}`));
const origError = console.error.bind(console);
console.error = (...a) => { errors.push(a.map(String).join(' ').slice(0, 500)); origError(...a); };

const frame = () => new Promise((r) => requestAnimationFrame(() => r()));

function q(selector, index = 0) {
  return document.querySelectorAll(selector)[index] ?? null;
}

function rect(el) {
  if (!el) return null;
  const r = el.getBoundingClientRect();
  return { x: r.left, y: r.top, w: r.width, h: r.height };
}

/** DOM semantics of every [data-ui-id] under scope (outermost element per id);
 * `typeOf(id)` gives the node type. Fields as F00 designer/parity.py. */
function semantics(scope, typeOf) {
  const out = {};
  for (const el of scope.querySelectorAll('[data-ui-id]')) {
    const id = el.getAttribute('data-ui-id');
    if (out[id]) continue;
    const r = el.getBoundingClientRect();
    const value = el.matches('input,textarea') ? el : el.querySelector('input,textarea');
    out[id] = {
      type: typeOf(id),
      tag: el.tagName.toLowerCase(),
      role: el.getAttribute('role'),
      text: (el.innerText || '').replace(/\s+/g, ' ').trim().slice(0, 120),
      value: value ? value.value : null,
      w: Math.round(r.width),
      h: Math.round(r.height),
      shown: r.width > 0 && r.height > 0,
      inPortal: !!el.closest('[data-portal]'),
    };
  }
  return out;
}

function designTypes(doc) {
  const types = new Map();
  const walk = (n) => {
    types.set(n.id, n.type);
    for (const c of n.children ?? []) walk(c);
    for (const items of Object.values(n.slots ?? {})) for (const c of items) walk(c);
  };
  for (const p of doc?.pages ?? []) walk(p.root);
  return types;
}

const common = {
  errors: () => errors.slice(-20),
  frames: async ({ n = 2 } = {}) => { for (let i = 0; i < n; i++) await frame(); return true; },
  rect: ({ selector, index = 0 }) => rect(q(selector, index)),
  count: ({ selector }) => document.querySelectorAll(selector).length,
  attr: ({ selector, name, index = 0 }) => q(selector, index)?.getAttribute(name) ?? null,
  text: ({ selector, index = 0 }) => q(selector, index)?.textContent ?? null,
  value: ({ selector, index = 0 }) => q(selector, index)?.value ?? null,
  style: ({ selector, name, index = 0 }) => {
    const el = q(selector, index);
    return el ? getComputedStyle(el).getPropertyValue(name) : null;
  },
  active: () => {
    const a = document.activeElement;
    return a ? { tag: a.tagName.toLowerCase(), testid: a.getAttribute('data-testid'), outline: a.getAttribute('data-outline') } : null;
  },
  viewport: () => ({ w: window.innerWidth, h: window.innerHeight }),
  // Whether the element is (or wraps) a text field, and whether that field has
  // the focus: typing after a click must wait for the focus to arrive.
  field: ({ selector, index = 0 }) => {
    const el = q(selector, index);
    const editable = 'input,textarea,[contenteditable=""],[contenteditable="true"]';
    const f = el && (el.matches(editable) ? el : el.querySelector(editable));
    return f ? { focused: document.activeElement === f, value: f.value ?? f.textContent } : null;
  },
};

function register(reg, ops) {
  for (const [name, fn] of Object.entries(ops)) reg(`dz.${name}`, fn);
}

if (window.NeutralinoUI) {
  // Stock runtime page of the generated app.
  const s = window.NeutralinoUI.session;
  const wire = (id) => {
    const n = s.store.get(id);
    const slots = {};
    for (const [name, ids] of Object.entries(n.slots)) slots[name] = ids.map(wire);
    return { id: n.id, type: n.type, props: n.props, slots };
  };
  register((name, fn) => s.backend.register(name, fn), {
    ...common,
    capture: () => ({
      root: s.store.rootId ? wire(s.store.rootId) : null,
      semantics: semantics(document, (id) => s.store.get(id)?.type ?? null),
    }),
  });
} else {
  // The Designer page: its own bridge peer (the page's peer stays private to it).
  const { PythonBackend } = await import('./python-bridge.mjs');
  // NL_PYTHON_EXTENSION_ID is a runtime global (prepended to neutralino.js).
  const backend = new PythonBackend(globalThis.NL_PYTHON_EXTENSION_ID, { timeoutMs: 60000 });
  const d = () => window.__designer;
  const canvas = () => document.querySelector('[data-testid="canvas"]');
  register((name, fn) => backend.register(name, fn), {
    ...common,
    ready: () => !!d(),
    state: () => (d() ? d().state() : null),
    log: () => (d() ? d().log() : []),
    canvasIds: () => {
      const c = canvas();
      if (!c) return null;
      return [...new Set([...c.querySelectorAll('.dz-content [data-ui-id]')].map((e) => e.getAttribute('data-ui-id')))];
    },
    capture: () => {
      const c = canvas();
      const types = designTypes(d()?.state()?.doc);
      return { semantics: c ? semantics(c.querySelector('.dz-content'), (id) => types.get(id) ?? null) : {} };
    },
    canvasValue: ({ id }) => {
      const el = canvas()?.querySelector(`[data-ui-id="${CSS.escape(id)}"]`);
      const inp = el && (el.matches('input,textarea') ? el : el.querySelector('input,textarea'));
      return inp ? inp.value : null;
    },
    image: () => {
      const img = document.querySelector('[data-testid="screenshot"]');
      if (!img || !img.complete) return null;
      return { naturalWidth: img.naturalWidth, naturalHeight: img.naturalHeight, srcLength: img.src.length };
    },
    // A dialog by test id: 'none', 'opening' (transition running) or 'open'.
    dialog: ({ testid }) => {
      const el = document.querySelector(`[data-testid="${testid}"]`);
      if (!el) return 'none';
      const content = el.closest('.mantine-Modal-content');
      const cs = content ? getComputedStyle(content) : null;
      const still = cs && cs.opacity === '1' && (cs.transform === 'none' || cs.transform === 'matrix(1, 0, 0, 1, 0, 0)');
      return still ? 'open' : 'opening';
    },
    // Scroll an element into view inside its scroll container (outline rows of a long page).
    reveal: async ({ selector, index = 0 }) => {
      const el = q(selector, index);
      if (!el) return false;
      // only the element's own scroll viewport (scrollIntoView would also
      // scroll overflow:hidden layout boxes of the workbench)
      const vp = el.closest('.mantine-ScrollArea-viewport');
      if (!vp) return false;
      const r = el.getBoundingClientRect();
      const v = vp.getBoundingClientRect();
      vp.scrollTop += r.top + r.height / 2 - (v.top + v.height / 2);
      await frame();
      return true;
    },
    // Test spy: records Neutralino.os.open calls instead of opening a browser.
    spyOpen: () => {
      const os = globalThis.Neutralino?.os;
      if (!os) return false;
      window.__dzOpened = [];
      os.open = async (url) => { window.__dzOpened.push(String(url)); };
      return true;
    },
    opened: () => window.__dzOpened ?? null,
    location: () => location.href,
    // 'none', 'opening' (Mantine's transition runs; a click may miss) or 'open'.
    modal: () => {
      const btn = document.querySelector('[data-testid="btn-run-confirm"]');
      if (!btn) return 'none';
      const content = btn.closest('.mantine-Modal-content');
      const cs = content ? getComputedStyle(content) : null;
      const still = cs && cs.opacity === '1' && (cs.transform === 'none' || cs.transform === 'matrix(1, 0, 0, 1, 0, 0)');
      return still ? 'open' : 'opening';
    },
  });
  await backend.ready();
  await backend.invoke('dz_hello', { peer: backend.peerId });
}
