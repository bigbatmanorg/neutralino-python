// Test-only page driver for real-runtime UI tests (loaded with add_js_module).
// Exposes explicit operations over the SDK RPC bridge; no eval.
const ui = window.NeutralinoUI;
const s = ui.session;
const sleep = (ms) => new Promise((r) => setTimeout(r, ms));
const errors = [];
// The ResizeObserver spec reports this as an error event when a resize callback
// changes layout within the same frame; the remaining notifications are
// delivered in the next frame, so nothing is lost. It appears under CPU load
// (CI runs 47421663194, 47423327583) and is not a page error.
const RO_LOOP = 'ResizeObserver loop completed with undelivered notifications.';
window.addEventListener('error', (e) => { if (e.message !== RO_LOOP) errors.push(String(e.message)); });
window.addEventListener('unhandledrejection', (e) => errors.push(String(e.reason && (e.reason.message || e.reason))));
document.addEventListener('securitypolicyviolation', (e) => errors.push(`CSP: ${e.violatedDirective} ${e.blockedURI}`));
const origError = console.error.bind(console);
console.error = (...a) => { errors.push(a.map(String).join(' ').slice(0, 500)); origError(...a); };

function el(id) {
  const e = document.querySelector(`[data-ui-id="${id}"]`);
  if (!e) throw new Error(`no element for ${id}`);
  return e;
}
function input(id) {
  const e = el(id);
  return e.matches('input,textarea') ? e : e.querySelector('input,textarea');
}
const setter = Object.getOwnPropertyDescriptor(HTMLInputElement.prototype, 'value').set;
const areaSetter = Object.getOwnPropertyDescriptor(HTMLTextAreaElement.prototype, 'value').set;
function setValue(inp, v) {
  (inp instanceof HTMLTextAreaElement ? areaSetter : setter).call(inp, v);
  inp.dispatchEvent(new Event('input', { bubbles: true }));
}
async function until(fn, timeout = 5000) {
  const t0 = performance.now();
  while (performance.now() - t0 < timeout) {
    const v = fn();
    if (v) return v;
    await sleep(10);
  }
  throw new Error('timeout waiting in page');
}

const R = (name, fn) => s.backend.register(`uitest.${name}`, fn);
R('state', () => ({
  status: s.status, generation: s.generation, revision: s.revision, stats: s.stats,
  listeners: s.store.listenerCount(), nodes: s.store.nodes.size, errors: errors.slice(-20),
  domNodes: document.getElementsByTagName('*').length, route: s.store.route,
}));
R('text', ({ id }) => el(id).textContent);
// Generic contract smoke: which ids rendered into the DOM, which nodes are in the store,
// and error-boundary / unknown-component markers.
R('smoke', ({ ids }) => ({
  inDom: ids.filter((id) => document.querySelector(`[data-ui-id="${id}"]`)),
  inStore: ids.filter((id) => s.store.get(id)),
  uiErrors: [...document.querySelectorAll('[data-ui-error]')].map((e) => e.textContent.slice(0, 300)),
  errors: errors.slice(-20),
}));
R('attr', ({ id, name }) => el(id).getAttribute(name));
R('exists', ({ id }) => !!document.querySelector(`[data-ui-id="${id}"]`));
R('value', ({ id }) => input(id).value);
R('selector', ({ selector }) => [...document.querySelectorAll(selector)].map((e) => e.textContent));
R('click', ({ id }) => { el(id).click(); return true; });
R('clickSelector', ({ selector, index = 0 }) => { document.querySelectorAll(selector)[index].click(); return true; });
R('focus', ({ id }) => { input(id).focus(); return document.activeElement === input(id); });
R('isFocused', ({ id }) => document.activeElement === input(id));
R('blur', ({ id }) => { input(id).blur(); return true; });
R('type', async ({ id, text, delay = 0, caret = null }) => {
  const inp = input(id);
  inp.focus();
  for (const ch of text) {
    const pos = inp.selectionStart ?? inp.value.length;
    setValue(inp, inp.value.slice(0, pos) + ch + inp.value.slice(pos));
    inp.setSelectionRange(pos + 1, pos + 1);
    if (delay) await sleep(delay);
  }
  if (caret !== null) inp.setSelectionRange(caret, caret);
  return { value: inp.value, caret: inp.selectionStart };
});
R('caret', ({ id }) => input(id).selectionStart);
R('setCaret', ({ id, pos }) => { input(id).setSelectionRange(pos, pos); return true; });
R('enter', ({ id }) => {
  const inp = input(id);
  inp.dispatchEvent(new KeyboardEvent('keydown', { key: 'Enter', bubbles: true }));
  inp.form?.requestSubmit();
  return true;
});
R('submit', ({ id }) => { el(id).requestSubmit(); return true; });
R('chooseOption', async ({ id, label }) => {
  const inp = input(id);
  inp.click();
  const opt = await until(() => [...document.querySelectorAll('[role="option"]')].find((o) => o.textContent === label));
  opt.click();
  return true;
});
R('pressEscape', () => { (document.activeElement || document.body).dispatchEvent(new KeyboardEvent('keydown', { key: 'Escape', bubbles: true })); return true; });
R('setDelay', ({ ms }) => { s.delayMs = ms; return true; });
R('flush', async () => { await s.flush(); return true; });
R('reload', () => { setTimeout(() => location.reload(), 30); return true; });
R('tableRows', ({ id }) => [...el(id).querySelectorAll('tbody tr')].map((tr) => tr.getAttribute('data-row-key')));
R('chartPoints', ({ id }) => {
  const n = s.store.get(id);
  return { data: (n?.props.data ?? []).length, paths: el(id).querySelectorAll('path.recharts-curve').length };
});
R('propOf', ({ id, prop }) => s.store.get(id)?.props[prop] ?? null);
R('emitCustom', ({ id, name, data }) => { s.emit(id, 'event', { name, data }); return true; });
R('waitText', async ({ id, text, timeout = 5000 }) => { await until(() => document.querySelector(`[data-ui-id="${id}"]`)?.textContent === text, timeout); return true; });
R('waitExists', async ({ id, present = true, timeout = 5000 }) => { await until(() => !!document.querySelector(`[data-ui-id="${id}"]`) === present, timeout); return true; });
R('timedType', async ({ id, text }) => {
  // Measures per-keystroke handling time in the page (frontend-local typing).
  const inp = input(id);
  inp.focus();
  const times = [];
  for (const ch of text) {
    const t0 = performance.now();
    setValue(inp, inp.value + ch);
    await new Promise((r) => requestAnimationFrame(() => r()));
    times.push(performance.now() - t0);
  }
  return times;
});
R('timedClick', async ({ id, textId, text }) => {
  const t0 = performance.now();
  el(id).click();
  await until(() => document.querySelector(`[data-ui-id="${textId}"]`)?.textContent === text, 10000);
  return performance.now() - t0;
});
window.__uitestReady = true;
R('sendRaw', async ({ method, params }) => {
  try { return { ok: true, result: await s.backend.invoke(method, params) }; }
  catch (e) { return { ok: false, code: e.code ?? null, message: String(e.message ?? e) }; }
});
R('setRevision', ({ revision }) => { s.revision = revision; return true; });
R('generation', () => s.generation);
R('submitForm', async ({ id }) => {
  const f = el(id);
  f.requestSubmit();
  return true;
});
R('fieldError', ({ id }) => {
  const e = el(id).closest('.mantine-InputWrapper-root')?.querySelector('.mantine-InputWrapper-error');
  return e ? e.textContent : null;
});
R('formError', ({ id }) => el(id).querySelector('[data-ui-form-error]')?.textContent ?? null);
R('clickPage', async ({ id, page }) => {
  const btn = [...el(id).querySelectorAll('.mantine-Pagination-control')].find((b) => b.textContent === String(page));
  btn.click();
  return true;
});
R('clickHeader', ({ id, title }) => { [...el(id).querySelectorAll('th')].find((t) => t.textContent.startsWith(title)).click(); return true; });
R('waitRows', async ({ id, first, timeout = 8000 }) => {
  await until(() => document.querySelector(`[data-ui-id="${id}"] tbody tr`)?.getAttribute('data-row-key') === String(first), timeout);
  return true;
});
R('computedColor', ({ id }) => getComputedStyle(el(id)).color);
R('innerHTML', ({ id }) => el(id).innerHTML);
R('selAttr', ({ selector, name }) => document.querySelector(selector)?.getAttribute(name) ?? null);
R('jsCounter', () => window.__jsCounter ?? null);
R('reactCount', () => ({ reactSame: window.NeutralinoUI.React === window.NeutralinoUI.React, roots: document.querySelectorAll('[data-ui-custom-host], .react-widget').length }));

// ---- engine: routing (P02.01)
R('hash', () => location.hash);
R('setHash', ({ hash }) => { location.hash = hash; return true; });
R('historyBack', () => { history.back(); return true; });
R('sendDeep', async ({ id, depth }) => {
  let p = 'x';
  for (let i = 0; i < depth; i++) p = { a: p };
  try {
    return { ok: true, result: await s.backend.invoke('ui_internal.events', { generation: s.generation, events: [{ eid: `deep${depth}`, id, name: 'click', payload: p }] }) };
  } catch (e) { return { ok: false, code: e.code ?? null, message: String(e.message ?? e) }; }
});
R('activeId', () => document.activeElement?.closest('[data-ui-id]')?.getAttribute('data-ui-id') ?? null);
R('focusEl', ({ id }) => { el(id).focus(); return document.activeElement === el(id); });
R('htmlAttr', ({ name }) => document.documentElement.getAttribute(name));
R('cssVar', ({ name }) => getComputedStyle(document.documentElement).getPropertyValue(name).trim());
// ---- navigation family (P03: tabs, menus, overlays, tree, tour) ----
R('pressKey', ({ key, selector = null }) => {
  const t = selector ? document.querySelector(selector) : (document.activeElement || document.body);
  t.dispatchEvent(new KeyboardEvent('keydown', { key, bubbles: true, cancelable: true }));
  return true;
});
R('clickText', ({ selector, text, index = 0 }) => {
  const m = [...document.querySelectorAll(selector)].filter((e) => e.textContent.trim() === text);
  m[index].click();
  return true;
});
R('waitSelector', async ({ selector, text = null, present = true, timeout = 5000 }) => {
  const found = () => [...document.querySelectorAll(selector)].some((e) => text === null || e.textContent.trim() === text);
  await until(() => found() === present, timeout);
  return true;
});
R('hover', ({ id }) => {
  const e = el(id);
  for (const t of ['pointerover', 'pointerenter', 'mouseover', 'mouseenter', 'pointermove', 'mousemove'])
    e.dispatchEvent(new (t.startsWith('pointer') ? PointerEvent : MouseEvent)(t, { bubbles: !t.endsWith('enter'), clientX: 5, clientY: 5 }));
  return true;
});
R('focusId', ({ id }) => { const e = el(id); e.focus(); return document.activeElement === e; });
R('activeIn', ({ id }) => { const e = el(id); return e.contains(document.activeElement); });
R('activeIs', ({ id }) => { const e = el(id); return e === document.activeElement || e.contains(document.activeElement); });
R('activeInfo', () => { const a = document.activeElement; return a ? `${a.tagName}:${a.getAttribute('data-ui-id') || a.textContent.slice(0, 30)}` : null; });
R('count', ({ selector }) => document.querySelectorAll(selector).length);
R('rect', ({ id }) => { const r = el(id).getBoundingClientRect(); return { x: r.x, y: r.y, w: r.width, h: r.height, sx: window.screenX, sy: window.screenY }; });
// ---- display family (layout / typography / data display) -------------------
R('disp_count', ({ selector }) => document.querySelectorAll(selector).length);
R('disp_style', ({ selector, prop, index = 0 }) => {
  const e = document.querySelectorAll(selector)[index];
  return e ? getComputedStyle(e)[prop] : null;
});
R('disp_attr', ({ selector, name, index = 0 }) => document.querySelectorAll(selector)[index]?.getAttribute(name) ?? null);
R('disp_html', ({ selector, index = 0 }) => document.querySelectorAll(selector)[index]?.outerHTML ?? null);
R('scrollLeftOf', ({ id, selector }) => el(id).querySelector(selector).scrollLeft);
R('disp_scroll_into_view', ({ selector, index = 0 }) => { document.querySelectorAll(selector)[index].scrollIntoView({ block: 'start' }); return true; });
R('disp_tag', ({ id }) => document.querySelector(`[data-ui-id="${id}"]`)?.tagName.toLowerCase() ?? null);
R('disp_text', ({ selector, index = 0 }) => document.querySelectorAll(selector)[index]?.textContent ?? null);
R('disp_key', ({ selector, key, index = 0, shift = false }) => {
  const e = document.querySelectorAll(selector)[index];
  e.focus();
  e.dispatchEvent(new KeyboardEvent('keydown', { key, shiftKey: shift, bubbles: true, cancelable: true }));
  return true;
});
R('disp_scroll_bottom', ({ selector }) => {
  const e = document.querySelector(selector);
  e.scrollTop = e.scrollHeight;
  e.dispatchEvent(new Event('scroll', { bubbles: true }));
  return e.scrollTop;
});
// ---- inputs family (P03 inputs agent) -----------------------------------
// Generic probes and input simulation used by tests/ui/test_inputs_native.py.
R('probe', ({ id, selector = null, up = null }) => {
  const root = up ? el(id).closest(up) : el(id);
  const nodes = selector ? [...root.querySelectorAll(selector)] : [root];
  return nodes.map((e) => ({
    text: e.textContent, value: e.value ?? null, checked: e.checked ?? null,
    attrs: Object.fromEntries([...e.attributes].map((a) => [a.name, a.value])),
  }));
});
R('setText', ({ id, text }) => { const i = input(id); i.focus(); setValue(i, text); return i.value; });
R('keyOn', ({ id, selector = null, key, shift = false }) => {
  const root = el(id);
  const t = selector ? root.querySelector(selector) : (root.matches('input,textarea') ? root : (root.querySelector('input,textarea') || root));
  t.focus();
  t.dispatchEvent(new KeyboardEvent('keydown', { key, shiftKey: shift, bubbles: true, cancelable: true }));
  t.dispatchEvent(new KeyboardEvent('keyup', { key, bubbles: true, cancelable: true }));
  return true;
});
R('clickIn', ({ id, selector, index = 0 }) => { el(id).querySelectorAll(selector)[index].click(); return true; });
R('slide', async ({ id, frac, selector = null, release = true }) => {
  // Press on the track at `frac` of its width; release too unless asked to hold (mid-drag).
  const root = selector ? el(id).querySelector(selector) : el(id);
  const r = root.getBoundingClientRect();
  const x = r.left + r.width * frac, y = r.top + r.height / 2;
  const opts = { bubbles: true, cancelable: true, clientX: x, clientY: y, button: 0, buttons: 1 };
  root.dispatchEvent(new MouseEvent('mousedown', opts));
  // The move handler applies on the next animation frame: wait for two frames, not a
  // fixed time (under load 120 ms passed before the frame and the release came first).
  await new Promise((r) => requestAnimationFrame(() => requestAnimationFrame(r)));
  if (release) document.dispatchEvent(new MouseEvent('mouseup', { ...opts, buttons: 0 }));
  return true;
});
R('release', () => { document.dispatchEvent(new MouseEvent('mouseup', { bubbles: true, button: 0, buttons: 0 })); return true; });
R('focusIn', ({ id, selector }) => { const e = el(id).querySelector(selector); e.focus(); return document.activeElement === e; });
R('typePin', ({ id, text }) => {
  const ins = [...el(id).querySelectorAll('input:not([type=hidden])')];
  [...text].forEach((ch, i) => { ins[i].focus(); setValue(ins[i], ch); });
  return ins.map((i) => i.value).join('');
});
R('setFiles', ({ id, files }) => {
  let fin = null;
  for (let n = el(id); n && !fin; n = n.parentElement)
    fin = [n.previousElementSibling, n.nextElementSibling].find((c) => c?.matches('input[type=file]')) || n.querySelector('input[type=file]');
  const dt = new DataTransfer();
  for (const f of files) dt.items.add(new File([f.content ?? 'x'], f.name, { type: f.type ?? 'text/plain' }));
  fin.files = dt.files;
  fin.dispatchEvent(new Event('change', { bubbles: true }));
  return fin.files.length;
});
R('clickOption', async ({ label }) => {
  const opt = await until(() => [...document.querySelectorAll('[role="option"]')].find((o) => o.textContent.trim() === label));
  opt.click();
  return true;
});
R('openAndOption', async ({ id, label }) => {
  const root = el(id);
  (root.matches('input,button') ? root : root.querySelector('input,button')).click();
  const opt = await until(() => [...document.querySelectorAll('[role="option"]')].find((o) => o.textContent.trim().includes(label)));
  opt.click();
  return true;
});
R('selectValue', ({ id, value }) => { const e = el(id); e.value = value; e.dispatchEvent(new Event('change', { bubbles: true })); return e.value; });

// ---- behaviours (P03.06): keyboard, environment overrides, overlays, progress
R('keydown', ({ key, code = null, ctrl = false, meta = false, alt = false, shift = false, id = null }) => {
  const target = id ? (input(id) || el(id)) : document.body;
  if (id) target.focus();
  const e = new KeyboardEvent('keydown', {
    key, code: code ?? '', ctrlKey: ctrl, metaKey: meta, altKey: alt, shiftKey: shift, bubbles: true, cancelable: true,
  });
  target.dispatchEvent(e);
  return { prevented: e.defaultPrevented };
});
R('setOnline', ({ online }) => {
  Object.defineProperty(navigator, 'onLine', { configurable: true, get: () => online });
  window.dispatchEvent(new Event(online ? 'online' : 'offline'));
  return true;
});
R('setVisibility', ({ state }) => {
  Object.defineProperty(document, 'visibilityState', { configurable: true, get: () => state });
  document.dispatchEvent(new Event('visibilitychange'));
  return true;
});
R('activity', () => { document.dispatchEvent(new MouseEvent('mousemove', { bubbles: true, clientX: 5, clientY: 5 })); return true; });
R('viewport', () => [window.innerWidth, window.innerHeight]);
R('scrollPos', () => [window.scrollX, window.scrollY]);
R('docTitle', () => document.title);
R('displayed', ({ id }) => {
  const e = document.querySelector(`[data-ui-id="${id}"]`);
  return !!e && getComputedStyle(e).display !== 'none';
});
R('rectTop', ({ id }) => el(id).getBoundingClientRect().top);
R('notifications', () => [...document.querySelectorAll('[data-ui-notification]')].map((n) => ({
  id: n.getAttribute('data-ui-notification'), text: n.textContent, loading: !!n.querySelector('.mantine-Loader-root'),
})));
R('nprogress', () => {
  const root = document.querySelector('[data-ui-nprogress]');
  const bar = root?.querySelector('[role="progressbar"]');
  return { value: bar ? Number(bar.getAttribute('aria-valuenow')) : null, mounted: !!root?.hasAttribute('data-mounted') };
});
R('modalOpen', ({ id }) => !!document.querySelector(`[data-ui-id="${id}"]`));

// ---- P03 behaviour gaps (tests/ui/test_p03_behaviour_gaps_native.py) --------
R('outsideClick', () => {
  // A pointer press outside every overlay (Mantine listens for mousedown/touchstart on the document).
  const t = document.body;
  for (const type of ['pointerdown', 'mousedown', 'pointerup', 'mouseup', 'click'])
    t.dispatchEvent(new (type.startsWith('pointer') ? PointerEvent : MouseEvent)(type, { bubbles: true, cancelable: true, button: 0, clientX: 2, clientY: 2 }));
  return true;
});
R('unhover', ({ id }) => {
  const e = el(id);
  for (const t of ['pointerout', 'mouseout', 'pointerleave', 'mouseleave'])
    e.dispatchEvent(new (t.startsWith('pointer') ? PointerEvent : MouseEvent)(t, { bubbles: !t.endsWith('leave'), relatedTarget: document.body, clientX: 900, clientY: 900 }));
  return true;
});
R('dragMouse', async ({ selector, dx, dy }) => {
  const e = document.querySelector(selector);
  const r = e.getBoundingClientRect();
  const x = r.left + r.width / 2, y = r.top + r.height / 2;
  const o = (cx, cy, buttons) => ({ bubbles: true, cancelable: true, clientX: cx, clientY: cy, button: 0, buttons });
  // Two frames after mousedown so the component's drag listeners (attached in a
  // React effect after the re-render) exist before the first move, even under load.
  const frames = () => new Promise((r) => requestAnimationFrame(() => requestAnimationFrame(r)));
  e.dispatchEvent(new MouseEvent('mousedown', o(x, y, 1)));
  await frames();
  // A move per rendered frame (not per 30 ms): each one is handled before the next.
  for (let i = 1; i <= 4; i++) { document.dispatchEvent(new MouseEvent('mousemove', o(x + (dx * i) / 4, y + (dy * i) / 4, 1))); await frames(); }
  await frames();
  document.dispatchEvent(new MouseEvent('mouseup', o(x + dx, y + dy, 0)));
  return true;
});
// Two animation frames: the page has handled the input queued before this call
// and rendered (used between the phases of a real-pointer drag).
R('frames', () => new Promise((r) => requestAnimationFrame(() => requestAnimationFrame(() => r(true)))));
R('hasEyeDropper', () => 'EyeDropper' in window);
R('bounds', ({ selector }) => { const r = document.querySelector(selector)?.getBoundingClientRect(); return r ? { w: r.width, h: r.height, x: r.x, y: r.y } : null; });
// Declares the EyeDropper API (WebKitGTK has none); Mantine checks `'EyeDropper' in window` at mount.
R('stubEyeDropper', () => { window.EyeDropper = class { open() { return Promise.reject(new Error('stub')); } }; return true; });
// ---- misc family (P03 gaps: ComboboxPopover, OverflowList, Input, FocusTrap,
// Portal, Transition, ThemeScope) ------------------------------------------
R('misc_cssVar', ({ id, name }) => getComputedStyle(el(id)).getPropertyValue(name).trim());
R('misc_within', ({ id, ancestor }) => !!el(id).parentElement?.closest(`[data-ui-id="${ancestor}"]`));
R('misc_inRoot', ({ id }) => document.getElementById('root').contains(el(id)));
R('misc_typeActive', ({ text }) => {
  const a = document.activeElement;
  if (!(a instanceof HTMLInputElement)) return null;
  setValue(a, text);
  return a.value;
});
R('misc_tab', ({ shift = false }) => {
  const t = document.activeElement || document.body;
  const e = new KeyboardEvent('keydown', { key: 'Tab', code: 'Tab', shiftKey: shift, bubbles: true, cancelable: true });
  t.dispatchEvent(e);
  return { prevented: e.defaultPrevented };
});
// Options of the open dropdowns only (closed comboboxes keep hidden options in the DOM).
R('misc_options', () => [...document.querySelectorAll('[role="option"]')].filter((o) => o.checkVisibility()).map((o) => ({
  text: o.textContent.trim(), checked: o.hasAttribute('data-checked'),
})));
R('misc_labelFor', ({ id }) => {
  const root = el(id);
  const label = root.querySelector('label');
  const inp = root.querySelector('input');
  return { label: label?.textContent ?? null, htmlFor: label?.getAttribute('for') ?? null, inputId: inp?.id ?? null };
});
// ---- charts family (P04.03) ------------------------------------------------
// Class histogram of the SVG inside a chart root: {className: count} for recharts/mantine classes.
R('charts_classes', ({ id }) => {
  const out = {};
  for (const e of el(id).querySelectorAll('*')) {
    for (const c of (e.getAttribute('class') ?? '').split(/\s+/)) {
      if (c.startsWith('recharts-') || c.includes('mantine-')) out[c] = (out[c] ?? 0) + 1;
    }
  }
  return { classes: out, svgs: el(id).querySelectorAll('svg').length, text: el(id).textContent.slice(0, 200) };
});
// Moves the mouse over a fraction of the chart surface and clicks (recharts picks the active point).
R('charts_click_at', async ({ id, fx, fy }) => {
  const surf = el(id).querySelector('.recharts-wrapper') ?? el(id);
  const r = surf.getBoundingClientRect();
  const x = r.left + r.width * fx;
  const y = r.top + r.height * fy;
  const target = document.elementFromPoint(x, y) ?? surf;
  for (const type of ['mousemove', 'mousedown', 'mouseup', 'click']) {
    target.dispatchEvent(new MouseEvent(type, { bubbles: true, cancelable: true, clientX: x, clientY: y, view: window }));
    await sleep(30);
  }
  return true;
});
// Dispatches a click on the index-th match inside a chart root (SVG elements have no .click()).
R('charts_dispatch_click', ({ id, selector, index = 0 }) => {
  const t = el(id).matches(selector) && index === 0 ? el(id) : el(id).querySelectorAll(selector)[index];
  if (!t) throw new Error(`no match for ${selector}`);
  t.dispatchEvent(new MouseEvent('click', { bubbles: true, cancelable: true, view: window }));
  return true;
});
// Class/tag histogram of the descendants of an element-rooted chart (heatmap, matrix, gauge, bars list).
R('charts_tags', ({ id }) => {
  const out = {};
  for (const e of [el(id), ...el(id).querySelectorAll('*')]) {
    const k = e.tagName.toLowerCase();
    out[k] = (out[k] ?? 0) + 1;
  }
  return out;
});
// Emits a (possibly forged) chart event payload to Python.
R('emitChart', ({ id, name, payload }) => { s.emit(id, name, payload); return true; });
// ---- dates and schedule family (tests/ui/test_dates_native.py, test_schedule_native.py)
// Day/month/time controls are found by aria-label or text inside the component,
// or anywhere in the document for dropdown pickers (portaled popovers).
const datesScope = (id, doc) => (doc ? document : el(id));
const visible = (e) => e.checkVisibility ? e.checkVisibility() : true;
function datesFind(id, { label = null, text = null, selector = 'button', doc = false, index = 0 }) {
  const all = [...datesScope(id, doc).querySelectorAll(selector)].filter(visible).filter((b) =>
    (label === null || b.getAttribute('aria-label') === label) && (text === null || b.textContent.trim() === text));
  const e = all.at(index);  // negative index: from the end (portaled dropdowns come last)
  if (!e) throw new Error(`no ${selector} label=${label} text=${text} in ${doc ? 'document' : id}`);
  return e;
}
R('dates_click', (q) => { datesFind(q.id, q).click(); return true; });
R('dates_attrs', (q) => {
  const e = datesFind(q.id, q);
  return Object.fromEntries([...e.attributes].map((a) => [a.name, a.value]));
});
R('dates_focus', (q) => { const e = datesFind(q.id, q); e.focus(); return document.activeElement === e; });
R('dates_active', () => {
  const a = document.activeElement;
  return a ? { label: a.getAttribute('aria-label'), text: a.textContent.trim().slice(0, 60) } : null;
});
// A page edit as the renderer makes it (draft + commit); used to prove Python's re-checks.
R('dates_edit', ({ id, value }) => { s.edit(id, value, 'change', 0); return true; });
R('dates_emit', ({ id, name, payload }) => { s.emit(id, name, payload); return true; });
R('dates_text', ({ id, selector }) => [...el(id).querySelectorAll(selector)].map((e) => e.textContent.trim()));
// Schedule events in the DOM: id, title, inline position (top/height %) and data attributes.
R('dates_events', ({ id }) => [...el(id).querySelectorAll('[data-event-id]')].filter(visible).map((e) => ({
  id: e.getAttribute('data-event-id'), title: e.getAttribute('title') ?? e.textContent.trim(),
  top: e.style.top, height: e.style.height, left: e.style.insetInlineStart || e.style.left, width: e.style.width,
})));
R('dates_storeEvents', ({ id }) => (s.store.get(id)?.props.events ?? []).length);
function center(e, fy = 0.5) {
  const r = e.getBoundingClientRect();
  return { clientX: r.left + r.width / 2, clientY: r.top + r.height * fy };
}
// HTML5 drag and drop of a schedule event onto a target element (at `fy` of its height).
R('dates_drag', async ({ id, eventId, target, targetIndex = 0, fy = 0.5, doc = false }) => {
  const src = el(id).querySelector(`[data-event-id="${eventId}"]`);
  const dst = datesFind(id, { selector: target, index: targetIndex, doc });
  const dt = new DataTransfer();
  const fire = (node, type, pos) => {
    const ev = new DragEvent(type, { bubbles: true, cancelable: true, dataTransfer: dt, ...pos });
    node.dispatchEvent(ev);
  };
  fire(src, 'dragstart', center(src));
  await sleep(50);
  const pos = center(dst, fy);
  fire(dst, 'dragenter', pos);
  fire(dst, 'dragover', pos);
  await sleep(50);
  fire(dst, 'dragover', pos);
  await sleep(30);
  fire(dst, 'drop', pos);
  fire(src, 'dragend', pos);
  return dt.types;
});
// Pointer resize of an event edge to the vertical position of a target element.
R('dates_resize', async ({ id, eventId, edge = 'bottom', target, targetIndex = 0, fy = 0.5 }) => {
  const ev = el(id).querySelector(`[data-event-id="${eventId}"]`);
  const handle = ev.querySelector(`[data-edge="${edge}"]`) || ev.querySelector(`[data-edge]`);
  const dst = datesFind(id, { selector: target, index: targetIndex });
  const o = (pos, buttons) => ({ bubbles: true, cancelable: true, pointerId: 1, button: 0, buttons, isPrimary: true, ...pos });
  handle.dispatchEvent(new PointerEvent('pointerdown', o(center(handle), 1)));
  await sleep(50);
  const to = center(dst, fy);
  for (let i = 0; i < 3; i++) { document.dispatchEvent(new PointerEvent('pointermove', o(to, 1))); await sleep(30); }
  document.dispatchEvent(new PointerEvent('pointerup', o(to, 0)));
  await sleep(30);
  return true;
});
// Pointer drag over slots (drag-to-select).
R('dates_slotDrag', async ({ id, selector, from, to }) => {
  const slots = [...el(id).querySelectorAll(selector)].filter(visible);
  const a = slots[from], b = slots[to];
  const o = (e, buttons) => ({ bubbles: true, cancelable: true, pointerId: 1, button: 0, buttons, isPrimary: true, ...center(e) });
  a.dispatchEvent(new PointerEvent('pointerdown', o(a, 1)));
  await sleep(30);
  for (const e of slots.slice(from, to + 1)) { e.dispatchEvent(new PointerEvent('pointerenter', o(e, 1))); e.dispatchEvent(new PointerEvent('pointermove', o(e, 1))); document.dispatchEvent(new PointerEvent('pointermove', o(e, 1))); await sleep(20); }
  b.dispatchEvent(new PointerEvent('pointerup', o(b, 0)));
  document.dispatchEvent(new PointerEvent('pointerup', o(b, 0)));
  return true;
});
// Type into the n-th text field of a segmented input (TimePicker, MaskedDateInput).
R('dates_typeField', ({ id, index, text }) => {
  const f = [...el(id).querySelectorAll('input:not([type=hidden])')][index];
  f.focus();
  setValue(f, text);
  return f.value;
});
// ---- editors family (P04.05: CodeEditor, MarkdownEditor, RichTextEditor, highlight) ----
// Read-only probes of the CodeMirror state (pinned @codemirror/view keeps the view on the
// content element's tile); edits in tests come from real X key presses or Python commands.
function ed_cmView(id) {
  const content = el(id).querySelector('.cm-content');
  const view = content?.cmTile?.root?.view;
  if (!view) throw new Error(`no CodeMirror view in ${id}`);
  return view;
}
R('ed_view', ({ id }) => {
  const v = ed_cmView(id);
  const m = v.state.selection.main;
  const host = el(id).querySelector('[data-code-editor]');
  return {
    doc: v.state.doc.toString(), anchor: m.anchor, head: m.head, focused: v.hasFocus,
    readOnly: v.contentDOM.getAttribute('aria-readonly'), langReady: host?.getAttribute('data-language-ready') ?? null,
    keywords: el(id).querySelectorAll('.tok-keyword').length, gutters: el(id).querySelectorAll('.cm-lineNumbers').length,
  };
});
R('ed_resources', () => ({
  origin: location.origin,
  urls: performance.getEntriesByType('resource').map((e) => e.name),
}));
R('ed_html', ({ selector, index = 0 }) => document.querySelectorAll(selector)[index]?.innerHTML ?? null);
R('ed_selectAll', ({ selector }) => {
  const e = document.querySelector(selector);
  e.focus();
  const r = document.createRange();
  r.selectNodeContents(e);
  const sel = window.getSelection();
  sel.removeAllRanges();
  sel.addRange(r);
  return sel.toString();
});
R('ed_paste', ({ selector, html, text = '' }) => {
  const e = document.querySelector(selector);
  e.focus();
  const dt = new DataTransfer();
  dt.setData('text/html', html);
  dt.setData('text/plain', text);
  const ev = new ClipboardEvent('paste', { clipboardData: dt, bubbles: true, cancelable: true });
  e.dispatchEvent(ev);
  return { prevented: ev.defaultPrevented, hasData: !!ev.clipboardData };
});
R('ed_insertText', ({ selector, text }) => {
  const e = document.querySelector(selector);
  e.focus();
  return document.execCommand('insertText', false, text);
});
R('ed_flag', ({ name }) => window[name] ?? null);
R('ed_fillEnter', async ({ selector, text }) => {
  const inp = await until(() => document.querySelector(selector));
  inp.focus();
  setValue(inp, text);
  await sleep(50);
  inp.dispatchEvent(new KeyboardEvent('keydown', { key: 'Enter', bubbles: true, cancelable: true }));
  return inp.value;
});
// ---- P04 data family (forms, tables, server-driven schemas) ------------------
R('selAttrs', ({ selector, name }) => [...document.querySelectorAll(selector)].map((e) => e.getAttribute(name)));
R('waitValue', async ({ id, value, timeout = 5000 }) => { await until(() => input(id).value === value, timeout); return true; });
// Table queries as the page sees them on the wire: the request and the size of
// each answer (rows, JSON bytes).
const queryLog = [];
R('watchQueries', () => {
  if (!s.__origQuery) {
    s.__origQuery = s.query.bind(s);
    s.query = async (id, q) => {
      const res = await s.__origQuery(id, q);
      queryLog.push({ id, offset: q.offset, limit: q.limit, sort: q.sort, direction: q.direction, filters: q.filters ?? {}, search: q.search, rows: res.rows.length, bytes: JSON.stringify(res).length, total: res.total, t: performance.now() });
      return res;
    };
  }
  return true;
});
R('queryLog', ({ id = null, clear = false }) => {
  const out = queryLog.filter((q) => id === null || q.id === id);
  if (clear) queryLog.length = 0;
  return out;
});
R('scrollBurst', async ({ id, to, steps = 30, interval = 10 }) => {
  // Many quick scroll positions (like dragging the scrollbar), ending at `to`.
  const box = el(id).querySelector('[data-ui-vscroll]');
  const from = box.scrollTop;
  for (let i = 1; i <= steps; i++) {
    box.scrollTop = from + ((to - from) * i) / steps;
    box.dispatchEvent(new Event('scroll'));
    await sleep(interval);
  }
  return box.scrollTop;
});
R('visibleRowKeys', ({ id }) => [...el(id).querySelectorAll('tbody tr[data-row-key]')].map((tr) => tr.getAttribute('data-row-key')));
R('renderedRows', ({ id }) => el(id).querySelectorAll('tbody tr').length);
R('waitRowKey', async ({ id, key, timeout = 8000 }) => {
  await until(() => !!el(id).querySelector(`tbody tr[data-row-key="${CSS.escape(String(key))}"]`), timeout);
  return true;
});
R('rowKeyDown', ({ id, key, name }) => {
  const tr = el(id).querySelector(`tbody tr[data-row-key="${CSS.escape(String(key))}"]`);
  tr.focus();
  tr.dispatchEvent(new KeyboardEvent('keydown', { key: name, bubbles: true, cancelable: true }));
  return document.activeElement?.getAttribute('data-row-key') ?? null;
});
R('cellText', ({ id, key, col }) => el(id).querySelector(`tbody tr[data-row-key="${CSS.escape(String(key))}"] td[data-col="${col}"]`)?.textContent ?? null);
R('editCell', async ({ id, key, col, text }) => {
  const td = el(id).querySelector(`tbody tr[data-row-key="${CSS.escape(String(key))}"] td[data-col="${col}"]`);
  td.querySelector('[data-ui-editable]').dispatchEvent(new MouseEvent('dblclick', { bubbles: true }));
  const inp = await until(() => td.querySelector('input'));
  setValue(inp, text);
  inp.dispatchEvent(new KeyboardEvent('keydown', { key: 'Enter', bubbles: true }));
  return true;
});
R('clickCell', ({ id, key, col, selector }) => {
  el(id).querySelector(`tbody tr[data-row-key="${CSS.escape(String(key))}"] td[data-col="${col}"] ${selector}`).click();
  return true;
});
R('clickRowAction', ({ id, key, action }) => {
  el(id).querySelector(`tbody tr[data-row-key="${CSS.escape(String(key))}"] [data-action="${action}"]`).click();
  return true;
});
R('rowActions', ({ id, key }) => [...el(id).querySelectorAll(`tbody tr[data-row-key="${CSS.escape(String(key))}"] [data-action]`)].map((b) => b.getAttribute('data-action')));
R('setFilter', ({ id, col, value }) => {
  const f = el(id).querySelector(`[data-filter="${col}"]`);
  const inp = f.matches('input,select') ? f : f.querySelector('input,select');
  if (inp instanceof HTMLSelectElement) { inp.value = value; inp.dispatchEvent(new Event('change', { bubbles: true })); }
  else setValue(inp, value);
  return true;
});
R('pwned', () => window.__pwned ?? null);

// ---- extensions family (P04.06: tests/ui/test_extensions_native.py,
// tests/ui/test_blocks_interactive_native.py) ----------------------------------
const extNode = (id) => document.querySelector(`[data-ui-id="${id}"]`);
// Real File objects in a DataTransfer dropped on the dropzone (or the document
// for DropzoneFullScreen): {name, type, text?, size?, byte?}.
R('ext_drop', async ({ id = null, files }) => {
  const dt = new DataTransfer();
  for (const f of files) {
    const body = f.text !== undefined ? [f.text] : [new Uint8Array(f.size ?? 0).fill(f.byte ?? 65)];
    dt.items.add(new File(body, f.name, { type: f.type ?? '' }));
  }
  let target;
  if (id) target = await until(() => extNode(id));
  else {
    // DropzoneFullScreen: a drag entering the window shows its overlay, which takes the drop.
    document.dispatchEvent(new DragEvent('dragenter', { bubbles: true, cancelable: true, dataTransfer: dt }));
    target = await until(() => document.querySelector('.mantine-DropzoneFullScreen-fullScreen > *'));
  }
  const fire = (type) => target.dispatchEvent(new DragEvent(type, { bubbles: true, cancelable: true, dataTransfer: dt }));
  fire('dragenter');
  await sleep(30);
  fire('dragover');
  await sleep(30);
  fire('drop');
  return [...dt.files].map((f) => f.name);
});
R('ext_dragEnter', async ({ files }) => {
  const dt = new DataTransfer();
  for (const f of files) dt.items.add(new File(['x'], f.name, { type: f.type ?? '' }));
  document.dispatchEvent(new DragEvent('dragenter', { bubbles: true, cancelable: true, dataTransfer: dt }));
  await sleep(50);
  const fs = document.querySelector('.mantine-DropzoneFullScreen-fullScreen');
  return { shown: !!fs && getComputedStyle(fs).display !== 'none', text: fs?.textContent ?? '' };
});
// A page event as a compromised page could send it (raw payload, no renderer checks).
R('ext_emit', ({ id, name, payload }) => { s.emit(id, name, payload); return true; });
R('ext_text', ({ selector }) => [...document.querySelectorAll(selector)].map((e) => e.textContent.trim()));
R('ext_count', ({ selector }) => document.querySelectorAll(selector).length);
R('ext_click', async ({ selector, index = 0, timeout = 5000 }) => {
  const e = await until(() => document.querySelectorAll(selector)[index], timeout);
  e.click();
  return true;
});
R('ext_attr', ({ selector, name }) => document.querySelector(selector)?.getAttribute(name) ?? null);
R('ext_focus', async ({ selector }) => {
  const e = await until(() => document.querySelector(selector));
  e.focus();
  return document.activeElement === e;
});
R('ext_active', () => {
  const a = document.activeElement;
  return a ? { tag: a.tagName, label: a.getAttribute('aria-label'), key: a.closest('[data-dnd-key]')?.getAttribute('data-dnd-key') ?? null } : null;
});
// Element centre in window (client) coordinates, for real X pointer input.
R('ext_center', async ({ selector, index = 0 }) => {
  const e = await until(() => document.querySelectorAll(selector)[index]);
  e.scrollIntoView({ block: 'center' });
  await sleep(30);
  const r = e.getBoundingClientRect();
  return [Math.round(r.left + r.width / 2), Math.round(r.top + r.height / 2)];
});
R('ext_carousel', ({ id }) => {
  const root = extNode(id);
  const ind = [...root.querySelectorAll('.mantine-Carousel-indicator')];
  return { indicators: ind.length, active: ind.findIndex((b) => b.hasAttribute('data-active')), status: root.querySelector('[role="status"]')?.textContent ?? '' };
});
R('ext_lightbox', () => {
  const root = document.querySelector('.mantine-Lightbox-root');
  return root && root.querySelector('.mantine-Lightbox-counter') ? { open: true, counter: root.querySelector('.mantine-Lightbox-counter')?.textContent ?? '', images: [...root.querySelectorAll('img')].map((i) => i.getAttribute('src')) } : { open: false };
});
const spotInput = () => document.querySelector('input.mantine-Spotlight-search, .mantine-Spotlight-search input');
R('ext_spotlight', () => {
  const input = spotInput();
  return { open: !!input, query: input?.value ?? null, actions: [...document.querySelectorAll('[data-action-id]')].map((a) => a.getAttribute('data-action-id')) };
});
R('ext_spotlightType', async ({ text }) => {
  const inp = await until(spotInput);
  inp.focus();
  setValue(inp, text);
  return inp.value;
});
R('ext_dndOrder', ({ id }) => [...(extNode(id)?.querySelectorAll('[data-dnd-key]') ?? [])].map((e) => e.getAttribute('data-dnd-key')));
// Synthetic pointer drag of an item onto another (dnd-kit PointerSensor).
R('ext_dndPointer', async ({ id, from, to, handle = false }) => {
  const root = extNode(id);
  const src = root.querySelector(handle ? `[data-dnd-handle="${from}"]` : `[data-dnd-key="${from}"]`);
  const dst = root.querySelector(`[data-dnd-key="${to}"]`);
  const c = (e, fy = 0.5) => { const r = e.getBoundingClientRect(); return { clientX: r.left + r.width / 2, clientY: r.top + r.height * fy }; };
  const o = (pos, buttons) => ({ bubbles: true, cancelable: true, pointerId: 1, button: 0, buttons, isPrimary: true, pointerType: 'mouse', ...pos });
  const a = c(src);
  src.dispatchEvent(new PointerEvent('pointerdown', o(a, 1)));
  await sleep(30);
  const b = c(dst, 0.75);
  for (let i = 1; i <= 8; i++) {
    const pos = { clientX: a.clientX + ((b.clientX - a.clientX) * i) / 8, clientY: a.clientY + ((b.clientY - a.clientY) * i) / 8 };
    document.dispatchEvent(new PointerEvent('pointermove', o(pos, 1)));
    await sleep(25);
  }
  document.dispatchEvent(new PointerEvent('pointerup', o(b, 0)));
  await sleep(50);
  return true;
});
// Record (and swallow) programmatic clicks on file inputs: opening the OS chooser
// is not driven in tests; this proves the page asked for it.
R('ext_trapFileInput', () => {
  if (!window.__extFileClicks) {
    window.__extFileClicks = 0;
    const orig = HTMLInputElement.prototype.click;
    HTMLInputElement.prototype.click = function () {
      if (this.type === 'file') { window.__extFileClicks++; return; }
      return orig.call(this);
    };
  }
  return window.__extFileClicks;
});
R('ext_fileClicks', () => window.__extFileClicks ?? 0);
R('ext_resources', () => ({
  origin: location.origin,
  urls: performance.getEntriesByType('resource').map((e) => e.name),
}));
