// Test-only page driver for the native-example tests (add_js_module): what the
// shared uitest driver cannot read (image decoding, same-origin fetches).
const be = window.NeutralinoUI.session.backend;
const R = (name, fn) => be.register(`ne.${name}`, fn);

R('imageSize', ({ id }) => {
  const img = document.querySelector(`[data-ui-id="${id}"]`);
  const i = img && (img.tagName === 'IMG' ? img : img.querySelector('img'));
  return i ? { complete: i.complete, w: i.naturalWidth, h: i.naturalHeight, src: i.getAttribute('src') } : null;
});
R('fetchStatus', async ({ url }) => {
  try {
    const r = await fetch(url, { cache: 'no-store' });
    return { status: r.status, type: r.headers.get('content-type') };
  } catch (e) {
    return { status: 0, error: String(e) };
  }
});

// Native events as the page sees them (the runtime's own client library).
const heard = [];
R('listen', ({ name }) => {
  if (!window.Neutralino?.events) return false;
  window.Neutralino.events.on(name, (e) => heard.push({ name: e.type ?? name, data: e.detail ?? null }));
  return true;
});
R('heard', () => heard);
