// F00 probe: element rects for real X11 clicks and text reads. No eval.
const s = window.NeutralinoUI.session;
const R = (n, f) => s.backend.register(`f00.${n}`, f);
const all = () => [...document.querySelectorAll('[data-ui-id]')];
// Mantine puts data-ui-id on the <input> of a Checkbox: its text is the <label>.
const byText = (t) =>
  all().find((e) => (e.innerText || '').trim() === t) ??
  [...document.querySelectorAll('label')].find((e) => (e.innerText || '').trim() === t);
R('rect', ({ label }) => {
  const e = byText(label);
  if (!e) throw new Error(`no element ${label}`);
  const r = e.getBoundingClientRect();
  return { x: Math.round(r.left + 12), y: Math.round(r.top + r.height / 2) };
});
R('text', ({ match }) => byText(match)?.innerText ?? null);
R('waitText', async ({ prefix }) => {
  const t0 = performance.now();
  while (performance.now() - t0 < 6000) {
    const e = [...document.querySelectorAll('[data-ui-id]')].find((x) => (x.innerText || '').startsWith(prefix));
    if (e) return e.innerText;
    await new Promise((r) => setTimeout(r, 20));
  }
  return null;
});
