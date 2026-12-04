// Test-only page module for tests/ui/test_security_native.py (loaded with
// add_js_module, after tests/ui/driver.mjs). Each operation plays the part of
// script that already runs in the page (an XSS) and reports what the page,
// the runtime and the CSP let it do. Explicit operations only; no eval.
const s = window.NeutralinoUI.session;
const violations = [];
document.addEventListener('securitypolicyviolation', (e) => {
  violations.push({ directive: e.violatedDirective, blocked: String(e.blockedURI || ''), sample: String(e.sample || '').slice(0, 80) });
});
const R = (name, fn) => s.backend.register(`sectest.${name}`, fn);
const sleep = (ms) => new Promise((r) => setTimeout(r, ms));

// Neutralino.<ns>.<fn>(...args) from page script: result or the runtime's error code.
R('nativeCall', async ({ ns, fn, args = [] }) => {
  try {
    const result = await window.Neutralino[ns][fn](...args);
    return { ok: true, result: result ?? null };
  } catch (e) {
    return { ok: false, code: e?.code ?? null, message: String(e?.message ?? e).slice(0, 300) };
  }
});
R('csp', () => document.querySelector('meta[http-equiv="Content-Security-Policy"]')?.getAttribute('content') ?? null);
R('violations', () => violations.slice());
// Inject an inline <script> and an inline handler; report whether either ran.
R('injectInline', async () => {
  const before = violations.length;
  const sc = document.createElement('script');
  sc.textContent = 'window.__inlineRan = true;';
  document.body.appendChild(sc);
  const img = document.createElement('img');
  img.setAttribute('onerror', 'window.__handlerRan = true;');
  img.src = 'does-not-exist.png';
  document.body.appendChild(img);
  for (let i = 0; i < 100 && violations.length < before + 2; i++) await sleep(20);
  return { inlineRan: window.__inlineRan === true, handlerRan: window.__handlerRan === true, violations: violations.slice(before) };
});
// What the page's own origin serves for a relative or encoded URL.
R('fetch', async ({ url }) => {
  try {
    const r = await fetch(url, { cache: 'no-store' });
    const text = await r.text();
    return { status: r.status, url: r.url, text: text.slice(0, 200) };
  } catch (e) {
    return { status: null, error: String(e?.message ?? e).slice(0, 200) };
  }
});
R('location', () => ({ origin: location.origin, port: location.port, href: location.href.split('?')[0] }));
R('globals', () => ({ hasToken: typeof window.NL_TOKEN === 'string' && window.NL_TOKEN.length > 0, port: window.NL_PORT ?? null }));
R('flag', ({ name }) => window[name] ?? null);
R('innerHTML', ({ id }) => document.querySelector(`[data-ui-id="${id}"]`)?.innerHTML ?? null);
// Raw UI protocol call from this page (spoofing attempts).
R('raw', async ({ method, params }) => {
  try { return { ok: true, result: await s.backend.invoke(method, params) }; }
  catch (e) { return { ok: false, code: e.code ?? null, message: String(e.message ?? e).slice(0, 300) }; }
});
R('generation', () => s.generation);
