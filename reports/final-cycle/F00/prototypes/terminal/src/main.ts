// F00-04 terminal page: real xterm.js on the SDK bridge. ACK = pull the next
// stream item only after xterm's write callback (the parser consumed the bytes);
// the bridge grants RPC credit on pull, so in-flight data is bounded by the
// credit window and the Python reader stops reading the PTY when the page lags.
import { Terminal } from '@xterm/xterm';
import { FitAddon } from '@xterm/addon-fit';
import { SerializeAddon } from '@xterm/addon-serialize';
import { Unicode11Addon } from '@xterm/addon-unicode11';
import { SearchAddon } from '@xterm/addon-search';
import '@xterm/xterm/css/xterm.css';
import { PythonBackend } from '@bridge';

declare const NL_PYTHON_EXTENSION_ID: string;
declare const Neutralino: { init(): void };

Neutralino.init();
const backend = new PythonBackend(NL_PYTHON_EXTENSION_ID, { timeoutMs: 30000 });
const term = new Terminal({ allowProposedApi: true, scrollback: 20000, fontSize: 13, cursorBlink: false });
const fit = new FitAddon();
const ser = new SerializeAddon();
const search = new SearchAddon();
term.loadAddon(fit);
term.loadAddon(ser);
term.loadAddon(search);
term.loadAddon(new Unicode11Addon());
term.unicode.activeVersion = '11';
term.open(document.getElementById('term')!);
fit.fit();
window.addEventListener('resize', () => fit.fit());

const fresh = () => ({ bytes: 0, chunks: 0, hb: 0, exit: null as number | null, seqErrors: 0, lastSeq: -1, done: false, error: null as string | null, t0: 0, t1: 0 });
let st = fresh();
let sid: string | null = null;
let slowMs = 0;
let keep = false;
let chunks: Uint8Array[] = [];
let maxLagMs = 0;
let last = performance.now();
setInterval(() => {
  const now = performance.now();
  maxLagMs = Math.max(maxLagMs, now - last - 10);
  last = now;
}, 10);

const sleep = (ms: number) => new Promise((r) => setTimeout(r, ms));
function b64(s: string): Uint8Array {
  const bin = atob(s);
  const out = new Uint8Array(bin.length);
  for (let i = 0; i < bin.length; i++) out[i] = bin.charCodeAt(i);
  return out;
}

async function run(key: string, args: number[]) {
  st = fresh();
  st.t0 = performance.now();
  chunks = [];
  maxLagMs = 0;
  type Item = { sid?: string; hb?: number; exit?: number; seq?: number; b64?: string };
  const stream = backend.stream('term_open', { key, args, cols: term.cols, rows: term.rows }, { credit: 16, timeoutMs: 60000 });
  try {
    for await (const raw of stream) {
      const item = raw as Item;
      if (item.sid !== undefined) { sid = item.sid; continue; }
      if (item.hb !== undefined) { st.hb++; continue; }
      if (item.exit !== undefined) { st.exit = item.exit; continue; }
      if (item.seq !== st.lastSeq + 1) st.seqErrors++;
      st.lastSeq = item.seq!;
      const bytes = b64(item.b64!);
      if (keep) chunks.push(bytes);
      st.bytes += bytes.length;
      if (slowMs) await sleep(slowMs);
      await new Promise<void>((r) => term.write(bytes, r));
      st.chunks++;
    }
    st.done = true;
  } catch (e) {
    st.error = String(e);
  } finally {
    st.t1 = performance.now();
  }
}

term.onData((d) => { if (sid) void backend.invoke('term_input', { sid, data: d }); });
term.onResize(({ cols, rows }) => { if (sid) void backend.invoke('term_resize', { sid, cols, rows }); });

function lines(n: number) {
  const b = term.buffer.active;
  const out: string[] = [];
  for (let i = Math.max(0, b.length - n); i < b.length; i++) out.push(b.getLine(i)?.translateToString(true) ?? '');
  return out;
}

const R = (name: string, fn: (p: Record<string, unknown>) => unknown) => backend.register(`f00t.${name}`, fn as never);
R('run', ({ key, args, slow, keepChunks }) => {
  slowMs = (slow as number) ?? 0;
  keep = !!keepChunks;
  sid = null;
  void run(key as string, (args as number[]) ?? []);
  return true;
});
R('state', ({ n }) => ({
  st, sid, cols: term.cols, rows: term.rows, buffer: term.buffer.active.type, lines: lines((n as number) ?? 30),
  maxLagMs: Math.round(maxLagMs), focused: document.activeElement?.className ?? null,
}));
R('focus', () => { term.focus(); return document.activeElement?.className ?? null; });
R('hash', async () => {
  const total = chunks.reduce((a, c) => a + c.length, 0);
  const all = new Uint8Array(total);
  let o = 0;
  for (const c of chunks) { all.set(c, o); o += c.length; }
  const d = await crypto.subtle.digest('SHA-256', all);
  return { bytes: total, sha256: [...new Uint8Array(d)].map((x) => x.toString(16).padStart(2, '0')).join('') };
});
R('serialize', () => { const s = ser.serialize(); return { length: s.length, tail: s.slice(-200) }; });
R('search', ({ q }) => search.findNext(q as string));
R('reset', () => { term.reset(); return true; });
backend.invoke('f00_ready', {}).catch((e: unknown) => console.error(e));
