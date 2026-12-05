// Streaming text wire v1, page side (reports/final-cycle/F02C/DESIGN.md "Wire").
// Framework-free so it can be tested in Node with a mocked backend; the React
// adapters (../streaming.tsx) bind it to the DOM.
//
// The client reads `ui_internal.text_stream {generation, id, epoch, from}` and
// collects what arrives into one pending frame ({reset, text, finish}); the view
// applies a frame once per animation frame. A `reset` item drops the text of the
// old epoch still pending, so the page never shows text of two epochs; `finish`
// is applied after the text that came before it. Offsets are in code points, like
// Python's str; a reopened stream (retry, reconnect) starts at the last end offset
// with the epoch the page knows, and Python answers a stale epoch with `reset`.
//
// The retry policy mirrors ../terminal/link.ts (no import: Node's type stripping
// needs explicit `.ts` specifiers, which the renderer's tsconfig does not allow).

export type StreamParams = Record<string, string | number>;

/** The part of the SDK PythonBackend the client uses. */
export interface StreamBackend {
  stream(name: string, params: StreamParams, options: { credit?: number; timeoutMs?: number; signal?: AbortSignal }): AsyncIterable<unknown>;
}

export interface FinishInfo {
  status: 'finished' | 'failed';
  message: string;
}

/** What changed since the last frame, applied in this order: reset, text, finish. */
export interface Frame {
  reset: boolean;
  text: string;
  finish: FinishInfo | null;
}

export type StreamState = 'connecting' | 'open' | 'retrying' | 'ended' | 'closed' | 'failed';

export interface TextStreamOptions {
  id: string;
  backend: StreamBackend;
  /** The window's UI session generation (read on every call: it changes on resync). */
  generation: () => number;
  /** Apply one frame to the view. */
  apply: (frame: Frame) => void;
  /** Connection state for the UI (data attributes). */
  onState?: (state: StreamState) => void;
  /** Schedule the next frame (default requestAnimationFrame). */
  requestFrame?: (fn: () => void) => unknown;
  cancelFrame?: (handle: unknown) => void;
  credit?: number;
  streamIdleMs?: number;
  retryMs?: [number, number];
  setTimer?: (fn: () => void, ms: number) => unknown;
  clearTimer?: (t: unknown) => void;
}

/** Errors that a retry cannot fix (the method or the component is not there). */
const PERMANENT = new Set(['METHOD_NOT_FOUND', 'INVALID_PARAMS', 'UNSUPPORTED', 'NOT_FOUND', 'PERMISSION_DENIED']);

const isInt = (v: unknown): v is number => typeof v === 'number' && Number.isSafeInteger(v) && v >= 0;

/** Number of code points in `s` (Python's len). */
export function codePoints(s: string): number {
  let n = 0;
  for (let i = 0; i < s.length; i++) {
    const c = s.charCodeAt(i);
    // a high surrogate followed by a low one is one code point
    if (c >= 0xd800 && c <= 0xdbff && i + 1 < s.length) {
      const d = s.charCodeAt(i + 1);
      if (d >= 0xdc00 && d <= 0xdfff) i++;
    }
    n++;
  }
  return n;
}

/** `s` without its first `n` code points. */
export function dropCodePoints(s: string, n: number): string {
  let i = 0;
  while (n > 0 && i < s.length) {
    const c = s.charCodeAt(i);
    i += c >= 0xd800 && c <= 0xdbff && i + 1 < s.length && (s.charCodeAt(i + 1) & 0xfc00) === 0xdc00 ? 2 : 1;
    n--;
  }
  return s.slice(i);
}

export class TextStreamClient {
  /** Code-point offset after the last character received (resume point). */
  end = 0;
  epoch = 0;
  state: StreamState = 'closed';
  finish: FinishInfo | null = null;
  private o: Required<Omit<TextStreamOptions, 'onState'>> & Pick<TextStreamOptions, 'onState'>;
  private pending: Frame | null = null;
  private frameHandle: unknown = null;
  private abort: AbortController | null = null;
  private running = false;
  private disposed = false;
  private retryTimer: unknown = null;
  private retryDelay: number;

  constructor(opts: TextStreamOptions) {
    this.o = {
      credit: 8,
      // Python sends {"hb": true} every 10 s while idle; a silent stream is lost
      streamIdleMs: 30 * 1000,
      retryMs: [250, 5000],
      requestFrame: (fn) => requestAnimationFrame(fn),
      cancelFrame: (h) => cancelAnimationFrame(h as number),
      setTimer: (fn, ms) => setTimeout(fn, ms),
      clearTimer: (t) => clearTimeout(t as ReturnType<typeof setTimeout>),
      ...opts,
    };
    this.retryDelay = this.o.retryMs[0];
  }

  private setState(s: StreamState) {
    if (this.state === s) return;
    this.state = s;
    this.o.onState?.(s);
  }

  /** Open the stream from the last end offset (0 on a fresh page). */
  start() {
    if (this.disposed || this.running || this.finish) return;
    this.running = true;
    void this.run();
  }

  dispose() {
    this.disposed = true;
    this.abort?.abort();
    if (this.retryTimer !== null) this.o.clearTimer(this.retryTimer);
    if (this.frameHandle !== null) this.o.cancelFrame(this.frameHandle);
    this.retryTimer = this.frameHandle = null;
    this.pending = null;
    this.setState('closed');
  }

  private async run() {
    const abort = new AbortController();
    this.abort = abort;
    this.setState('connecting');
    let error: unknown = null;
    try {
      const stream = this.o.backend.stream(
        'ui_internal.text_stream',
        { generation: this.o.generation(), id: this.o.id, epoch: this.epoch, from: this.end },
        { credit: this.o.credit, timeoutMs: this.o.streamIdleMs, signal: abort.signal },
      );
      for await (const item of stream) {
        if (this.disposed) break;
        this.setState('open');
        this.retryDelay = this.o.retryMs[0];
        this.receive(item);
        if (this.finish) break;
      }
    } catch (e) {
      error = e;
    } finally {
      this.running = false;
      if (this.abort === abort) this.abort = null;
    }
    if (this.disposed) return;
    if (this.finish) {
      this.setState('ended');
      return;
    }
    if (error === null) {
      // Python ended the stream (component removed or window replaced): no retry.
      this.setState('closed');
      return;
    }
    const code = (error as { code?: string }).code;
    if (!code || PERMANENT.has(code)) {
      // no code: a malformed item (a protocol bug); retrying would repeat it
      console.error('[neutralino-ui] text stream refused', code, (error as Error).message);
      this.setState('failed');
      return;
    }
    // Idle timeout or a lost connection: reopen from the last end offset.
    this.setState('retrying');
    const delay = code === 'TIMEOUT' ? 0 : this.retryDelay;
    this.retryDelay = Math.min(this.o.retryMs[1], this.retryDelay * 2);
    this.retryTimer = this.o.setTimer(() => {
      this.retryTimer = null;
      this.start();
    }, delay);
  }

  private frame(): Frame {
    if (!this.pending) {
      this.pending = { reset: false, text: '', finish: null };
      this.frameHandle = this.o.requestFrame(() => this.flush());
    }
    return this.pending;
  }

  /** Apply the pending frame now (the animation frame, or a test). */
  flush() {
    if (this.frameHandle !== null) this.o.cancelFrame(this.frameHandle);
    this.frameHandle = null;
    const f = this.pending;
    this.pending = null;
    if (f && !this.disposed) this.o.apply(f);
  }

  /** Take one stream item. Throws on a malformed item (the stream fails). */
  receive(raw: unknown) {
    if (!raw || typeof raw !== 'object') throw new Error('text stream: malformed item');
    const item = raw as Record<string, unknown>;
    if ('t' in item) {
      if (!isInt(item.o) || !isInt(item.n) || typeof item.t !== 'string') throw new Error('text stream: malformed text item');
      if (item.o > this.end) throw new Error(`text stream: offset ${item.o} after the end ${this.end}`);
      const stop = item.o + item.n;
      if (stop <= this.end) return; // already shown (a resumed stream overlapping)
      const text = item.o < this.end ? dropCodePoints(item.t, this.end - item.o) : item.t;
      this.end = stop;
      this.frame().text += text;
      return;
    }
    if ('hb' in item) return; // heartbeat while idle
    if ('reset' in item) {
      if (!isInt(item.epoch)) throw new Error('text stream: malformed reset item');
      this.epoch = item.epoch;
      this.end = 0;
      this.finish = null;
      const f = this.frame();
      f.reset = true;
      f.text = ''; // text of the old epoch is never shown
      f.finish = null;
      return;
    }
    if ('finish' in item) {
      const x = (item.finish ?? {}) as { status?: unknown; message?: unknown };
      this.finish = {
        status: x.status === 'failed' ? 'failed' : 'finished',
        message: typeof x.message === 'string' ? x.message : '',
      };
      this.frame().finish = this.finish;
      return;
    }
    throw new Error('text stream: unknown item');
  }
}
