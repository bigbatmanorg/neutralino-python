// Test-only page probe for tests/perf and tests/e2e/test_wayland_flows.py: frame
// timing and, for the private Wayland compositor (no input injection there),
// DOM events dispatched to the page's own handlers. Explicit operations over
// the SDK RPC bridge, no eval. Two pages load it:
// * a test copy of the Designer page, next to tests/ui/designer_driver.mjs: it
//   opens its own bridge peer and calls the test's `perf_hello` with its peer
//   id (retrying until the test registered it);
// * a stock runtime page (add_js_module): the ops go on the renderer session's
//   backend as `uitest.perf_<op>`.
const frame = () => new Promise((r) => requestAnimationFrame(() => r()));
let sampling = null; // { times: number[], on: boolean }

function sample() {
  if (!sampling || !sampling.on) return;
  sampling.times.push(performance.now());
  requestAnimationFrame(sample);
}

function q(selector, index = 0) {
  return document.querySelectorAll(selector)[index] ?? null;
}

const ops = {
  // Frame timestamps: start, then stop returns the intervals between frames (ms).
  framesStart: () => {
    sampling = { times: [], on: true };
    requestAnimationFrame(sample);
    return true;
  },
  framesStop: async () => {
    await frame();
    const s = sampling;
    sampling = null;
    if (!s) return [];
    s.on = false;
    const out = [];
    for (let i = 1; i < s.times.length; i++) out.push(Math.round((s.times[i] - s.times[i - 1]) * 100) / 100);
    return out;
  },
  now: () => performance.now(),
  // Pointer press, move and release on an element, dispatched as the browser
  // would (bubbling, at the element's centre). Returns false if it is missing.
  pointer: ({ selector, index = 0, type = 'pointerdown', ctrl = false }) => {
    const el = q(selector, index);
    if (!el) return false;
    const r = el.getBoundingClientRect();
    const init = { bubbles: true, cancelable: true, composed: true, clientX: r.left + r.width / 2,
      clientY: r.top + r.height / 2, pointerId: 1, pointerType: 'mouse', isPrimary: true, button: 0,
      buttons: type === 'pointerup' ? 0 : 1, ctrlKey: ctrl };
    el.dispatchEvent(new PointerEvent(type, init));
    return true;
  },
  // A key on the focused element (or the document), as keydown then keyup.
  key: ({ key, ctrl = false, shift = false }) => {
    const target = document.activeElement ?? document.body;
    const init = { key, bubbles: true, cancelable: true, composed: true, ctrlKey: ctrl, shiftKey: shift };
    target.dispatchEvent(new KeyboardEvent('keydown', init));
    target.dispatchEvent(new KeyboardEvent('keyup', init));
    return true;
  },
  // HTMLElement.click() on a button or link.
  click: ({ selector, index = 0 }) => {
    const el = q(selector, index);
    if (!el || el.disabled) return false;
    el.click();
    return true;
  },
  // Blur whatever has the focus (keyboard shortcuts are ignored inside fields).
  blur: () => {
    document.activeElement?.blur?.();
    return true;
  },
};

// Text into a ui.Terminal as xterm's own input handler receives typed text
// (an `insertText` input event on its helper textarea): "\r" is Enter, "\x03" Ctrl+C.
ops.termInput = ({ id, data }) => {
  const area = document.querySelector(`[data-ui-id="${CSS.escape(id)}"] textarea.xterm-helper-textarea`);
  if (!area) return false;
  area.focus();
  area.dispatchEvent(new InputEvent('input', { data, inputType: 'insertText', bubbles: true, composed: false }));
  return true;
};

if (window.NeutralinoUI) {
  // A stock runtime page (add_js_module): the ops on the renderer session's
  // backend, reached like tests/ui/driver.mjs (`drive(session, "perf_<op>")`).
  const s = window.NeutralinoUI.session;
  for (const [name, fn] of Object.entries(ops)) s.backend.register(`uitest.perf_${name}`, fn);
} else {
  // The Designer page: its own bridge peer, announced with `perf_hello`.
  const { PythonBackend } = await import('./python-bridge.mjs');
  const backend = new PythonBackend(globalThis.NL_PYTHON_EXTENSION_ID, { timeoutMs: 60000 });
  for (const [name, fn] of Object.entries(ops)) backend.register(`perf.${name}`, fn);
  await backend.ready();
  for (let i = 0; i < 300; i++) {
    try {
      await backend.invoke('perf_hello', { peer: backend.peerId });
      break;
    } catch {
      await new Promise((r) => setTimeout(r, 200));
    }
  }
}
