// Terminal wire protocol v1, page side (F02A DESIGN.md "Wire format"). Framework-free
// so it can be tested in Node with a fake terminal and a mocked backend; the React
// adapter (../terminal.tsx) binds it to xterm.
//
// Flow control: the next stream item is pulled only after xterm's write callback
// (the parser consumed the bytes); acks are sent from that callback, batched to at
// most every ACK_BYTES or when the stream goes idle. The RPC stream's credit bounds
// the items in flight.

/** The part of xterm's Terminal the link drives. */
export interface TermLike {
  write(data: Uint8Array | string, callback?: () => void): void;
  reset(): void;
}

export type WireParams = Record<string, string | number>;

/** The part of the SDK PythonBackend the link uses. */
export interface LinkBackend {
  stream(name: string, params: WireParams, options: { credit?: number; timeoutMs?: number; signal?: AbortSignal }): AsyncIterable<unknown>;
  invoke(name: string, params: WireParams): Promise<unknown>;
}

export interface ExitInfo {
  reason: string;
  returncode: number | null;
}

export interface LinkOptions {
  id: string;
  term: TermLike;
  backend: LinkBackend;
  /** The window's UI session generation (read on every call: it changes on resync). */
  generation: () => number;
  /** Called once per `{exit}` item, and with null when a reset clears the exit. */
  onExit?: (exit: ExitInfo | null) => void;
  /** Connection state for the UI (data attributes / status). */
  onState?: (state: LinkState) => void;
  ackBytes?: number;
  ackIdleMs?: number;
  resizeMs?: number;
  credit?: number;
  streamIdleMs?: number;
  retryMs?: [number, number];
  setTimer?: (fn: () => void, ms: number) => unknown;
  clearTimer?: (t: unknown) => void;
}

export type LinkState = 'connecting' | 'open' | 'retrying' | 'exited' | 'closed' | 'failed';

/** Errors that a retry cannot fix (the method or the component is not there). */
const PERMANENT = new Set(['METHOD_NOT_FOUND', 'INVALID_PARAMS', 'UNSUPPORTED', 'NOT_FOUND', 'PERMISSION_DENIED']);
const MAX_INPUT_CHARS = 64 * 1024;

export function decodeBase64(s: string): Uint8Array {
  const bin = atob(s);
  const out = new Uint8Array(bin.length);
  for (let i = 0; i < bin.length; i++) out[i] = bin.charCodeAt(i);
  return out;
}

/** The visible line written for bytes the replay ring no longer holds. */
export function gapMarker(from: number, to: number): string {
  const n = Math.max(0, to - from);
  return `\r\n\x1b[2m[… ${n} bytes not available …]\x1b[0m\r\n`;
}

const isInt = (v: unknown): v is number => typeof v === 'number' && Number.isSafeInteger(v) && v >= 0;

export class TerminalLink {
  /** Offset after the last byte xterm consumed (resume point). */
  consumed = 0;
  /** Last offset sent in terminal_ack. */
  acked = 0;
  epoch = 0;
  state: LinkState = 'closed';
  exit: ExitInfo | null = null;
  readOnly = false;
  /** Epoch announced by the reset command while a stream runs: items are dropped until the stream's reset item. */
  pendingEpoch: number | null = null;
  /** True from a reset until the first byte of the new epoch (a gap there writes no marker). */
  private freshEpoch = false;
  private o: Required<Omit<LinkOptions, 'onExit' | 'onState'>> & Pick<LinkOptions, 'onExit' | 'onState'>;
  private abort: AbortController | null = null;
  private running = false;
  private disposed = false;
  private ackTimer: unknown = null;
  private retryTimer: unknown = null;
  private retryDelay: number;
  private inputQueue = '';
  private inputSending = false;
  private resizeTimer: unknown = null;
  private wantSize: { cols: number; rows: number } | null = null;
  private sentSize: { cols: number; rows: number } | null = null;

  constructor(opts: LinkOptions) {
    this.o = {
      ackBytes: 64 * 1024,
      ackIdleMs: 25,
      resizeMs: 50,
      credit: 8,
      // Python sends {"hb": true} every 10 s while idle; a silent stream is lost
      streamIdleMs: 30 * 1000,
      retryMs: [250, 5000],
      setTimer: (fn, ms) => setTimeout(fn, ms),
      clearTimer: (t) => clearTimeout(t as ReturnType<typeof setTimeout>),
      ...opts,
    };
    this.retryDelay = this.o.retryMs[0];
  }

  private setState(s: LinkState) {
    if (this.state === s) return;
    this.state = s;
    this.o.onState?.(s);
  }

  /** Open the stream from the last consumed offset (0 on a fresh page). */
  start() {
    if (this.disposed || this.running || this.exit) return;
    this.running = true;
    void this.run();
  }

  dispose() {
    this.disposed = true;
    this.abort?.abort();
    this.flushAck();
    for (const t of [this.ackTimer, this.retryTimer, this.resizeTimer]) if (t !== null) this.o.clearTimer(t);
    this.ackTimer = this.retryTimer = this.resizeTimer = null;
    this.setState('closed');
  }

  private async run() {
    const abort = new AbortController();
    this.abort = abort;
    this.setState('connecting');
    let error: unknown = null;
    try {
      const stream = this.o.backend.stream(
        'ui_internal.terminal_stream',
        { generation: this.o.generation(), id: this.o.id, epoch: this.epoch, from: this.consumed },
        { credit: this.o.credit, timeoutMs: this.o.streamIdleMs, signal: abort.signal },
      );
      for await (const item of stream) {
        if (this.disposed) break;
        this.setState('open');
        this.retryDelay = this.o.retryMs[0];
        await this.apply(item);
        if (this.exit) break;
      }
    } catch (e) {
      error = e;
    } finally {
      this.running = false;
      if (this.abort === abort) this.abort = null;
    }
    this.flushAck();
    if (this.disposed) return;
    if (this.exit) {
      this.setState('exited');
      return;
    }
    if (error === null) {
      // Python ended the stream (component removed or window replaced): no retry.
      // A reset announced by the command but never streamed is applied locally.
      if (this.pendingEpoch !== null) {
        this.epoch = Math.max(this.epoch, this.pendingEpoch);
        this.pendingEpoch = null;
        this.resetTerm();
      }
      this.setState('closed');
      return;
    }
    const code = (error as { code?: string }).code;
    if (!code || PERMANENT.has(code)) {
      // no code: a malformed item (a protocol bug); retrying would repeat it
      console.error('[neutralino-ui] terminal stream refused', code, (error as Error).message);
      this.setState('failed');
      return;
    }
    // Idle timeout or a lost connection: reopen from the last acked offset
    // (flushAck above made acked == consumed).
    this.setState('retrying');
    const delay = code === 'TIMEOUT' ? 0 : this.retryDelay;
    this.retryDelay = Math.min(this.o.retryMs[1], this.retryDelay * 2);
    this.retryTimer = this.o.setTimer(() => {
      this.retryTimer = null;
      this.start();
    }, delay);
  }

  /** Apply one stream item; resolves after xterm consumed it. */
  async apply(raw: unknown): Promise<void> {
    if (!raw || typeof raw !== 'object') throw new Error('terminal stream: malformed item');
    const item = raw as Record<string, unknown>;
    // Pre-reset items still queued after the reset command: consumed (and acked) unseen.
    const stale = this.pendingEpoch !== null;
    if ('b' in item) {
      if (!isInt(item.o) || typeof item.b !== 'string') throw new Error('terminal stream: malformed data item');
      const bytes = decodeBase64(item.b);
      const end = item.o + bytes.length;
      if (!stale) {
        await this.write(bytes);
        if (bytes.length) this.freshEpoch = false;
      }
      this.consumedTo(end);
      return;
    }
    if ('hb' in item) return; // heartbeat while idle: keeps the stream alive, nothing to write or ack
    if ('gap' in item) {
      const g = item.gap as { from?: unknown; to?: unknown } | null;
      if (!g || !isInt(g.from) || !isInt(g.to)) throw new Error('terminal stream: malformed gap item');
      // Before any byte of a reset epoch the lost bytes belong to the old screen: no marker.
      if (!stale && !this.freshEpoch) await this.write(gapMarker(g.from, g.to));
      this.consumedTo(g.to);
      return;
    }
    if ('reset' in item) {
      const n = isInt(item.epoch) ? item.epoch : this.epoch + 1;
      if (n <= this.epoch) return;
      this.epoch = n;
      if (this.pendingEpoch !== null && n >= this.pendingEpoch) this.pendingEpoch = null;
      if (this.pendingEpoch === null) this.resetTerm();
      return;
    }
    if (stale && 'exit' in item) return; // the exit of the session before the reset
    if ('exit' in item) {
      const x = (item.exit ?? {}) as { reason?: unknown; returncode?: unknown };
      this.exit = {
        reason: typeof x.reason === 'string' ? x.reason : 'exited',
        returncode: typeof x.returncode === 'number' ? x.returncode : null,
      };
      this.o.onExit?.(this.exit);
      return;
    }
    throw new Error('terminal stream: unknown item');
  }

  /**
   * The reset command for terminal epoch `n` (Python's `reset()`). While a stream
   * runs, up to `credit` pre-reset items can be queued ahead of the stream's own
   * `{reset, epoch}` item: only record the epoch and let that item reset xterm.
   * With no stream (after an exit, or between retries) reset now and reopen.
   * An older or equal epoch is ignored: the epoch never goes backwards.
   */
  resetTo(n: number) {
    if (this.disposed || n <= this.epoch || (this.pendingEpoch !== null && n <= this.pendingEpoch)) return;
    if (this.running) {
      this.pendingEpoch = n;
      return;
    }
    this.epoch = n;
    this.pendingEpoch = null;
    this.resetTerm();
    if (this.retryTimer !== null) {
      this.o.clearTimer(this.retryTimer);
      this.retryTimer = null;
    }
    this.start();
  }

  private resetTerm() {
    this.o.term.reset();
    this.freshEpoch = true;
    if (this.exit) {
      this.exit = null;
      this.o.onExit?.(null);
    }
  }

  private write(data: Uint8Array | string) {
    return new Promise<void>((resolve) => this.o.term.write(data, resolve));
  }

  private consumedTo(end: number) {
    this.consumed = Math.max(this.consumed, end);
    if (this.consumed - this.acked >= this.o.ackBytes) {
      this.flushAck();
      return;
    }
    if (this.ackTimer !== null) this.o.clearTimer(this.ackTimer);
    this.ackTimer = this.o.setTimer(() => {
      this.ackTimer = null;
      this.flushAck();
    }, this.o.ackIdleMs);
  }

  /** Send the pending ack now (idle, batch full, close). */
  flushAck() {
    if (this.ackTimer !== null) {
      this.o.clearTimer(this.ackTimer);
      this.ackTimer = null;
    }
    if (this.consumed <= this.acked) return;
    this.acked = this.consumed;
    this.o.backend
      .invoke('ui_internal.terminal_ack', { generation: this.o.generation(), id: this.o.id, epoch: this.epoch, offset: this.acked })
      .catch((e: unknown) => console.error('[neutralino-ui] terminal ack failed', (e as Error).message));
  }

  /** Keyboard/paste input from xterm's onData; sent in order, one call at a time. */
  input(data: string) {
    if (this.readOnly || this.disposed || !data) return;
    if (this.inputQueue.length + data.length > MAX_INPUT_CHARS) {
      console.error('[neutralino-ui] terminal input dropped: more than 64 KiB pending');
      return;
    }
    this.inputQueue += data;
    void this.pumpInput();
  }

  private async pumpInput() {
    if (this.inputSending) return;
    this.inputSending = true;
    try {
      while (this.inputQueue && !this.disposed) {
        const data = this.inputQueue;
        this.inputQueue = '';
        try {
          await this.o.backend.invoke('ui_internal.terminal_input', { generation: this.o.generation(), id: this.o.id, data });
        } catch (e) {
          // never log the keystrokes themselves
          console.error('[neutralino-ui] terminal input failed', (e as { code?: string }).code ?? (e as Error).message);
        }
      }
    } finally {
      this.inputSending = false;
    }
  }

  /** Size after a fit; sent trailing-coalesced and only when cols/rows changed. */
  resize(cols: number, rows: number) {
    if (this.disposed) return;
    const clamp = (v: number) => Math.min(1000, Math.max(1, Math.floor(v)));
    this.wantSize = { cols: clamp(cols), rows: clamp(rows) };
    if (this.resizeTimer !== null) this.o.clearTimer(this.resizeTimer);
    this.resizeTimer = this.o.setTimer(() => {
      this.resizeTimer = null;
      const w = this.wantSize;
      if (!w || (this.sentSize && this.sentSize.cols === w.cols && this.sentSize.rows === w.rows)) return;
      this.o.backend
        .invoke('ui_internal.terminal_resize', { generation: this.o.generation(), id: this.o.id, cols: w.cols, rows: w.rows })
        // recorded only once delivered: a failed size is sent again on the next resize
        .then(() => (this.sentSize = w))
        .catch((e: unknown) => console.error('[neutralino-ui] terminal resize failed', (e as Error).message));
    }, this.o.resizeMs);
  }
}

/** Minimal parser surface for the OSC 52 guard (xterm's `term.parser`). */
export interface OscParser {
  registerOscHandler(ident: number, callback: (data: string) => boolean | Promise<boolean>): { dispose(): void };
}

/** Block OSC 52 (clipboard read/write): the handler claims the sequence and does nothing. */
export function blockClipboardOsc(parser: OscParser) {
  return parser.registerOscHandler(52, () => true);
}
