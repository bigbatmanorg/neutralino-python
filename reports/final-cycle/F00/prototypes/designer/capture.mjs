// F00 probe driver for the stock runtime renderer: reads the retained tree back
// as wire JSON and records the DOM semantics of every rendered node.
// Loaded with add_js_module; registers explicit operations, no eval.
const s = window.NeutralinoUI.session;
const errors = [];
window.addEventListener('error', (e) => errors.push(String(e.message)));
const origError = console.error.bind(console);
console.error = (...a) => { errors.push(a.map(String).join(' ').slice(0, 300)); origError(...a); };

function wire(id) {
  const n = s.store.get(id);
  const slots = {};
  for (const [name, ids] of Object.entries(n.slots)) slots[name] = ids.map(wire);
  return { id: n.id, type: n.type, props: n.props, slots, events: [...n.events] };
}

export function semantics(scope, store) {
  const out = {};
  for (const el of scope.querySelectorAll('[data-ui-id]')) {
    const id = el.getAttribute('data-ui-id');
    if (out[id]) continue; // first (outermost) element of a node
    const r = el.getBoundingClientRect();
    out[id] = {
      type: store.get(id)?.type ?? null,
      tag: el.tagName.toLowerCase(),
      role: el.getAttribute('role'),
      text: (el.innerText || '').replace(/\s+/g, ' ').trim().slice(0, 120),
      w: Math.round(r.width),
      h: Math.round(r.height),
      shown: r.width > 0 && r.height > 0,
      inPortal: !!el.closest('[data-portal]'),
    };
  }
  return out;
}

s.backend.register('f00.capture', () => ({
  wire: wire(s.store.rootId),
  semantics: semantics(document, s.store),
  viewport: { w: window.innerWidth, h: window.innerHeight },
  scheme: document.documentElement.getAttribute('data-mantine-color-scheme'),
  bodyPortals: document.querySelectorAll('body > [data-portal]').length,
  errors,
}));
