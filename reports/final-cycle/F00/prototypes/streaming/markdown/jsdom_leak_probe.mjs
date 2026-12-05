// Diagnostic for the jsdom heap growth seen in stream_md.mjs. Usage:
//   JSDOM_DIR=<dir with node_modules/jsdom> node --expose-gc jsdom_leak_probe.mjs <repo root> <lexer|purify|purifyhook|rotate|domparser|template>
import path from 'node:path'; import { createRequire } from 'node:module'; import { pathToFileURL } from 'node:url';
const REPO = process.argv[2];
const { Marked } = await import(pathToFileURL(path.join(REPO, 'node_modules/marked/lib/marked.esm.js')).href);
const createDOMPurify = createRequire(path.join(REPO, 'package.json'))('dompurify');
const { JSDOM } = createRequire(path.join(process.env.JSDOM_DIR, 'package.json'))('jsdom');
const md = new Marked({ gfm: true });
const mode = process.argv[3];
let w = new JSDOM('').window; let p = createDOMPurify(w);
const mb = () => (process.memoryUsage().heapUsed / 1048576).toFixed(0);
for (let round = 0; round < 6; round++) {
  for (let i = 0; i < 20000; i++) {
    const src = `para ${i} *x* [l](https://e.test)\n\n`;
    if (mode === 'lexer') { const lx = new md.Lexer(md.defaults); md.parser(lx.lex(src)); }
    if (mode === 'rotate') { if (i % 2000 === 0) { w.close(); w = new JSDOM('').window; p = createDOMPurify(w); } p.sanitize(`<p>x ${i}</p>`); }
    if (mode === 'domparser') new w.DOMParser().parseFromString(`<p>x ${i}</p>`, 'text/html');
    if (mode === 'template') { const t = w.document.createElement('template'); t.innerHTML = `<p>x ${i}</p>`; }
    if (mode === 'purify') p.sanitize(`<p>para ${i} <a href="https://e.test">l</a></p>`, { USE_PROFILES: { html: true } });
    if (mode === 'purifyhook') { if (i === 0 && round === 0) p.addHook('afterSanitizeAttributes', () => {}); p.sanitize(`<p>para ${i}</p>`); }
  }
  globalThis.gc?.();
  console.log(mode, 'round', round, 'heapUsed MiB', mb());
}
