// F00-05 part 5: incremental Markdown rendering feasibility (build-time Node probe).
//
// Uses the repository's marked 18.4.0 and DOMPurify 3.5.1 (node_modules at the repo
// root) with the renderer's sanitizer configuration copied from
// renderer/src/editors/sanitize.ts, and jsdom (a DOM for DOMPurify in Node) from a
// throwaway directory given by JSDOM_DIR (never installed into the repo):
//
//   JSDOM_DIR=/path/to/dir-with-node_modules/jsdom node stream_md.mjs
//
// Prints parity, security, cadence/bytes and timing results; exit 1 on a parity or
// security failure.
import { spawnSync } from 'node:child_process';
import { readFileSync } from 'node:fs';
import { createRequire } from 'node:module';
import path from 'node:path';
import { fileURLToPath, pathToFileURL } from 'node:url';

const HERE = path.dirname(fileURLToPath(import.meta.url));
const REPO = path.resolve(HERE, '../../../../../..');
const { Marked } = await import(pathToFileURL(path.join(REPO, 'node_modules/marked/lib/marked.esm.js')).href);
const requireRepo = createRequire(path.join(REPO, 'package.json'));
const createDOMPurify = requireRepo('dompurify');
if (!process.env.JSDOM_DIR) throw new Error('set JSDOM_DIR to a directory whose node_modules has jsdom');
const { JSDOM } = createRequire(path.join(process.env.JSDOM_DIR, 'package.json'))('jsdom');
const versions = {
  marked: JSON.parse(readFileSync(path.join(REPO, 'node_modules/marked/package.json'), 'utf8')).version,
  dompurify: JSON.parse(readFileSync(path.join(REPO, 'node_modules/dompurify/package.json'), 'utf8')).version,
  jsdom: createRequire(path.join(process.env.JSDOM_DIR, 'package.json'))('jsdom/package.json').version,
  node: process.version,
};

// ---------------------------------------------------- sanitizer (copy of sanitize.ts)
const SAFE_HREF = /^(https?:\/\/|mailto:|#)/i;
const RELATIVE_SRC = /^(?![a-z][a-z0-9+.-]*:)(?!\/\/)[^\s\\]+$/i;
function makePurify() {
  const window = new JSDOM('').window;
  const purify = createDOMPurify(window);
  const blocked = new WeakSet();
  purify.addHook('uponSanitizeAttribute', (node, data) => {
    if ((data.attrName === 'href' || data.attrName === 'src') && data.attrValue && !SAFE_HREF.test(data.attrValue.trim()))
      blocked.add(node);
  });
  purify.addHook('afterSanitizeAttributes', (node) => {
    const el = node;
    if (!el.getAttribute) return;
    if (blocked.has(node) && !el.hasAttribute('href') && el.tagName === 'A') el.setAttribute('data-ui-blocked', '');
    if (el.hasAttribute('href')) {
      const href = (el.getAttribute('href') ?? '').trim();
      if (!SAFE_HREF.test(href)) { el.removeAttribute('href'); el.setAttribute('data-ui-blocked', ''); }
      else if (!href.startsWith('#')) { el.setAttribute('rel', 'noopener noreferrer nofollow'); el.setAttribute('target', '_blank'); }
    }
    if (el.tagName === 'IMG') {
      const src = (el.getAttribute('src') ?? '').trim();
      if (!RELATIVE_SRC.test(src)) { el.removeAttribute('src'); el.setAttribute('data-ui-blocked', ''); }
    }
  });
  return { window, purify };
}
const CONFIG = {
  USE_PROFILES: { html: true },
  FORBID_TAGS: ['style', 'script', 'iframe', 'frame', 'frameset', 'object', 'embed', 'form', 'input', 'button', 'textarea', 'select', 'option', 'link', 'meta', 'base', 'svg', 'math', 'template', 'audio', 'video', 'source', 'track', 'picture'],
  FORBID_ATTR: ['style', 'srcset', 'action', 'formaction', 'background', 'poster', 'ping', 'xlink:href'],
  ALLOW_DATA_ATTR: false,
  ADD_ATTR: ['target'],
};
const { purify } = makePurify();
const sanitize = (html) => purify.sanitize(html, CONFIG);
const md = new Marked({ gfm: true, breaks: false }); // same options as markdown.tsx

// ---------------------------------------------------------- incremental renderer
// Settled blocks: every top-level token before the last non-space token of the
// unsettled tail. They are rendered once and never touched again. Each update
// re-lexes only the tail. Link reference definitions seen so far are carried
// into later lexes; a definition that appears AFTER its use can change an
// already settled block, so finish() does one full render when any definition
// was seen (and only then).
class StreamingMarkdown {
  constructor() { this.reset(); }
  reset() {
    this.src = ''; this.settledLen = 0; this.settledRaw = []; this.settledSan = [];
    this.links = Object.create(null); this.sawDef = false; this.tailRaw = ''; this.tailSan = '';
    this.lexedChars = 0; this.fallbacks = 0; this.finalHtml = null;
  }
  append(delta) { this.src += delta; }
  _lex(text) {
    const lexer = new md.Lexer(md.defaults);
    Object.assign(lexer.tokens.links, this.links);
    const tokens = lexer.lex(text);
    for (const [k, v] of Object.entries(tokens.links)) this.links[k] = v;
    return tokens;
  }
  update() {
    const tail = this.src.slice(this.settledLen);
    this.lexedChars += tail.length;
    const tokens = this._lex(tail);
    if (tokens.some((t) => t.type === 'def')) this.sawDef = true;
    let last = tokens.length - 1;
    while (last >= 0 && tokens[last].type === 'space') last--;
    if (tokens.map((t) => t.raw).join('') !== tail) { // raw must tile the tail, else settle nothing
      this.fallbacks++;
      last = 0;
    }
    for (let i = 0; i < last; i++) {
      const html = md.parser([tokens[i]]);
      this.settledRaw.push(html);
      this.settledSan.push(sanitize(html));
      this.settledLen += tokens[i].raw.length;
    }
    this.tailRaw = md.parser(tokens.slice(Math.max(last, 0)));
    this.tailSan = sanitize(this.tailRaw);
  }
  // Per-block sanitizing (used for display while streaming) closes raw HTML that a
  // block leaves open, so it can differ from sanitizing the whole document. finish()
  // therefore sanitizes the joined raw HTML once (no re-parse); only when a link
  // definition was seen does it re-parse the whole source once.
  finish() {
    this.update();
    const t = now();
    if (this.sawDef) this.finalHtml = sanitize(md.parse(this.src));
    else this.finalHtml = sanitize(this.settledRaw.join('') + this.tailRaw);
    this.finishMs = now() - t;
    return this.finalHtml;
  }
}

// --------------------------------------------------------------------- corpus
function rng(seed) { // mulberry32
  let a = seed >>> 0;
  return () => { a = (a + 0x6d2b79f5) >>> 0; let t = a; t = Math.imul(t ^ (t >>> 15), t | 1); t ^= t + Math.imul(t ^ (t >>> 7), t | 61); return ((t ^ (t >>> 14)) >>> 0) / 4294967296; };
}
const SECTIONS = [
  (i) => `# Heading ${i}\n\nSome *emphasis*, **strong**, \`code\`, ~~gone~~ and a [link](https://example.test/${i}) in a paragraph with Unicode: été, 中文, العربية, \u{1F600}\u{1F44D}\u{1F3FD}.\n\n`,
  (i) => `\`\`\`python\ndef f${i}(x):\n    return x * ${i}  # not a heading\n# also not a heading\n| not | a table |\n\`\`\`\n\n`,
  (i) => `~~~\nraw <script>alert(${i})</script> inside a fence\n~~~\n\n`,
  (i) => `| name | value | note |\n| :--- | ---: | :---: |\n| a${i} | ${i} | **b** |\n| ü | ${i * 2} | [x](https://example.test) |\n\n`,
  (i) => `- item one ${i}\n- item two\n  - nested *a*\n  - nested b\n- item three\n\n1. first\n2. second\n3. third\n\n`,
  (i) => `> quote ${i} line one\n> line two with \`code\`\n\n`,
  (i) => `<script>alert('xss ${i}')</script>\n\n<img src=x onerror=alert(${i})>\n\n[click](javascript:alert(${i})) and <a href="javascript:alert(1)">a</a> and <iframe src="https://evil.test"></iframe>\n\n<svg onload=alert(${i})></svg> <b onclick="x()">bold</b>\n\n`,
  (i) => `Setext heading ${i}\n----------------\n\nAnother paragraph\nwith a soft break and trailing text.\n\n`,
  (i) => `    indented code ${i}\n    more indented\n\n---\n\n`,
  (i) => `<div class="note">\n\nunbalanced html block ${i}\n\n`,
  (i) => `</div>\n\nAutolink <https://example.test/a${i}> and www.example.test and mail@example.test.\n\n`,
  (i) => `Text with a ref [see][r${i}] link.\n\n[r${i}]: https://example.test/ref${i}\n\n`, // def after use
];
const DEF_AFTER_USE = [11];
const UNBALANCED_HTML = [9, 10];
function corpus(target, seed, exclude = []) {
  const allowed = SECTIONS.filter((_, k) => !exclude.includes(k));
  const r = rng(seed); let s = ''; let i = 0;
  while (s.length < target) { s += allowed[Math.floor(r() * allowed.length)](i++); }
  return s;
}
const corpusNoDefs = (target, seed) => corpus(target, seed, DEF_AFTER_USE);
const corpusPlain = (target, seed) => corpus(target, seed, [...DEF_AFTER_USE, ...UNBALANCED_HTML]);
function deltas(text, seed, min = 1, max = 8) { // token-size pieces, split anywhere (code points kept whole)
  const r = rng(seed); const cps = Array.from(text); const out = []; let i = 0;
  while (i < cps.length) { const n = min + Math.floor(r() * (max - min + 1)); out.push(cps.slice(i, i + n).join('')); i += n; }
  return out;
}

// ---------------------------------------------------------------- measurements
const results = []; let failed = false;
const pct = (xs, p) => { const s = [...xs].sort((a, b) => a - b); return s[Math.min(s.length - 1, Math.floor(p * s.length))]; };
const now = () => performance.now();

function parityRun(text, seed, everyDelta, withDefs) {
  const ds = deltas(text, seed);
  const sm = new StreamingMarkdown();
  const updateMs = [];
  const perUpdate = everyDelta ? 1 : 7; // ~30 Hz at ~200 deltas/s
  ds.forEach((d, k) => {
    sm.append(d);
    if ((k + 1) % perUpdate === 0) { const t = now(); sm.update(); updateMs.push(now() - t); }
  });
  const html = sm.finish();
  const full = md.parse(text);
  const want = sanitize(full);
  const rawEq = sm.settledRaw.join('') + sm.tailRaw === full;
  const sanJoinEq = sm.settledSan.join('') + sm.tailSan === want;
  const sanOfRawEq = sanitize(sm.settledRaw.join('') + sm.tailRaw) === want;
  const finalEq = html === want;
  if (!finalEq) failed = true;
  return { deltas: ds.length, updates: updateMs.length, blocks: sm.settledRaw.length, rawEq, sanOfRawEq, sanJoinEq, finalEq,
    sawDef: sm.sawDef, fallbacks: sm.fallbacks, lexedChars: sm.lexedChars, finishMs: sm.finishMs,
    p50: pct(updateMs, 0.5), p95: pct(updateMs, 0.95), max: Math.max(...updateMs) };
}

const VARIANTS = [['all sections', corpus], ['no link definitions', corpusNoDefs],
  ['no link definitions, no unbalanced html', corpusPlain]];
function partParity(v, seed, everyDelta) {
  const [label, make] = VARIANTS[v];
  const text = make(100_000, seed);
  const r = parityRun(text, seed * 10 + 1, everyDelta);
  const mem = (process.memoryUsage().rss / 1048576).toFixed(0);
  const line = `${label} seed=${seed} chars=${text.length} render=${everyDelta ? 'every delta' : '30 Hz (every 7th delta)'}: ` +
    `deltas=${r.deltas} updates=${r.updates} settled_blocks=${r.blocks} raw_incremental==marked.parse:${r.rawEq} ` +
    `sanitize(raw)==ref:${r.sanOfRawEq} join(per-block sanitized)==ref:${r.sanJoinEq} final(after finish rule)==ref:${r.finalEq} ` +
    `defs_seen:${r.sawDef} fallbacks:${r.fallbacks} lexed_chars=${r.lexedChars} update_ms p50=${r.p50.toFixed(3)} p95=${r.p95.toFixed(3)} ` +
    `max=${r.max.toFixed(2)} finish_ms=${r.finishMs.toFixed(1)} node_rss_mib=${mem}`;
  console.log((r.finalEq ? 'PASS ' : 'FAIL ') + line);
}

// ----------------------------------------------------------------- security
function partSecurity() {
  const text = corpus(100_000, 1);
  const sm = new StreamingMarkdown();
  for (const d of deltas(text, 5)) { sm.append(d); sm.update(); } // also every intermediate state
  const html = sm.finish();
  const doc = new JSDOM(`<body>${html}</body>`).window.document;
  const bad = {
    script: doc.querySelectorAll('script').length, iframe: doc.querySelectorAll('iframe').length,
    svg: doc.querySelectorAll('svg').length,
    onAttrs: [...doc.querySelectorAll('*')].filter((e) => [...e.attributes].some((a) => a.name.startsWith('on'))).length,
    unsafeHref: [...doc.querySelectorAll('[href]')].filter((e) => !SAFE_HREF.test(e.getAttribute('href').trim())).length,
    remoteImg: [...doc.querySelectorAll('img[src]')].filter((e) => !RELATIVE_SRC.test(e.getAttribute('src'))).length,
  };
  const attempts = (text.match(/<script>|onerror=|javascript:|<iframe|onload=|onclick=/g) || []).length;
  const ok = Object.values(bad).every((v) => v === 0) && attempts > 0;
  if (!ok) failed = true;
  console.log(`${ok ? 'PASS' : 'FAIL'} security: ${attempts} injection attempts in the source; after rendering ${JSON.stringify(bad)}; ` +
    `blocked links marked: ${doc.querySelectorAll('[data-ui-blocked]').length}`);
}

// ----------------------------------------------------- cadence and RPC bytes
// A representative RPC chunk envelope (field names of contracts/rpc, typical id lengths).
const ENVELOPE = JSON.stringify({ v: 1, kind: 'chunk', session: 's-xxxxxxxxxxxxxxxx', generation: 'g-xxxxxxxxxxxxxxxx',
  from: 'org.example.backend', to: 'ui-xxxxxxxx', id: 'r-xxxxxxxxxxxx', seq: 0, value: null }).length - 4;
const utf8 = (s) => Buffer.byteLength(s, 'utf8');
function partCadence() {
  const text = corpus(100_000, 1);
  const ds = deltas(text, 11);
  for (const rate of [50, 200, 2000]) { // deltas per second from the model
    const hz = 30; const windowMs = 1000 / hz;
    let updates = 0; let naive = 0; let delta = 0; let acc = ''; let pending = ''; let seq = 0; let win = -1;
    const flush = () => {
      if (!pending) return;
      updates++; acc += pending;
      naive += utf8(JSON.stringify({ text: acc })) + ENVELOPE;
      delta += utf8(JSON.stringify({ seq: seq++, offset: acc.length - pending.length, text: pending })) + ENVELOPE;
      pending = '';
    };
    ds.forEach((d, k) => {
      const w = Math.floor((k * 1000 / rate) / windowMs);
      if (w !== win) { flush(); win = w; }
      pending += d;
    });
    flush();
    const perToken = ds.reduce((n, d, k) => n + utf8(JSON.stringify({ seq: k, offset: 0, text: d })) + ENVELOPE, 0);
    const secs = ds.length / rate;
    console.log(`cadence ${rate} deltas/s for ${secs.toFixed(0)} s, ${hz} Hz coalescing: ${updates} UI updates (${(updates / secs).toFixed(1)}/s); ` +
      `bytes over RPC: whole-text resend ${(naive / 1048576).toFixed(1)} MiB vs seq+delta ${(delta / 1024).toFixed(0)} KiB ` +
      `(ratio ${(naive / delta).toFixed(0)}x); uncoalesced per-delta messages ${ds.length} = ${(perToken / 1024).toFixed(0)} KiB`);
  }
  console.log(`(envelope estimate ${ENVELOPE} bytes per RPC message, text ${utf8(text)} UTF-8 bytes, ${ds.length} deltas)`);
}

// -------------------------------------------- naive per-update full re-render cost
function partNaive() {
  const text = corpusNoDefs(100_000, 2);
  const ds = deltas(text, 21);
  let acc = ''; const naiveMs = []; let k = 0;
  for (const d of ds) {
    acc += d; k++;
    if (k % 7 === 0 && (k / 7) % 50 === 0) { const t = now(); sanitize(md.parse(acc)); naiveMs.push(now() - t); }
  }
  const updates = Math.floor(ds.length / 7);
  const meanNaive = naiveMs.reduce((a, b) => a + b, 0) / naiveMs.length;
  console.log(`naive full parse+sanitize per update (sampled every 50th of ${updates} updates, n=${naiveMs.length}): ` +
    `p50 ${pct(naiveMs, 0.5).toFixed(2)} ms, p95 ${pct(naiveMs, 0.95).toFixed(2)} ms, last (100k chars) ${naiveMs.at(-1).toFixed(2)} ms; ` +
    `extrapolated total ${(meanNaive * updates / 1000).toFixed(1)} s for one 100k-character response`);
}

// ------------------------------------------------------------------- driver
// jsdom 31.0.1 retains ~7.5 KB per DOMParser.parseFromString (DOMPurify parses with
// it), even across fresh windows, so each part runs in its own child process.
const PART = process.argv[2] === '--part' ? process.argv[3] : null;
if (PART) {
  const [kind, ...args] = PART.split(':');
  if (kind === 'parity') partParity(Number(args[0]), Number(args[1]), args[2] === '1');
  else if (kind === 'security') partSecurity();
  else if (kind === 'cadence') partCadence();
  else if (kind === 'naive') partNaive();
  else throw new Error(`unknown part ${PART}`);
  process.exit(failed ? 1 : 0);
}
console.log(`versions ${JSON.stringify(versions)}`);
const parts = [];
for (let v = 0; v < VARIANTS.length; v++) for (const seed of [1, 2, 3]) for (const e of [0, 1]) parts.push(`parity:${v}:${seed}:${e}`);
parts.push('security', 'cadence', 'naive');
let anyFailed = false;
for (const p of parts) {
  const r = spawnSync(process.execPath, [fileURLToPath(import.meta.url), '--part', p], { encoding: 'utf8', env: process.env, maxBuffer: 1 << 26 });
  process.stdout.write(r.stdout);
  if (r.status !== 0) { anyFailed = true; console.log(`FAIL part ${p} exit ${r.status}: ${(r.stderr || '').slice(-1500)}`); }
}
console.log(anyFailed ? 'SUMMARY FAILED' : 'SUMMARY all parity and security checks passed');
process.exit(anyFailed ? 1 : 0);
