// Scroll and window arithmetic shared by the streaming components and LogViewer
// (pure functions, tested in Node).

/** Follow slack: the view counts as "at the bottom" within this many pixels. */
export const FOLLOW_SLACK_PX = 24;

/** True when the scroll position is within `slack` px of the bottom. */
export function nearBottom(scrollTop: number, clientHeight: number, scrollHeight: number, slack = FOLLOW_SLACK_PX): boolean {
  return scrollHeight - (scrollTop + clientHeight) <= slack;
}

/** Rows to put in the DOM for a fixed row height: the visible ones plus `overscan` on each side. */
export function visibleRows(scrollTop: number, viewHeight: number, rowHeight: number, total: number, overscan: number) {
  if (total <= 0 || rowHeight <= 0) return { first: 0, last: 0 };
  const top = Math.max(0, Math.floor(scrollTop / rowHeight));
  const bottom = Math.ceil((scrollTop + Math.max(0, viewHeight)) / rowHeight);
  const first = Math.max(0, Math.min(total, top) - overscan);
  const last = Math.min(total, Math.max(first, bottom + overscan));
  return { first, last }; // [first, last)
}

/** The query window for the rows `[first, last)`: start and count, count capped at `max`. */
export function queryWindow(first: number, last: number, max = 500) {
  const count = Math.max(0, Math.min(max, last - first));
  return { start: Math.max(0, first), count };
}

/** True when the rows `[first, last)` are all inside the cached window. */
export function covers(cache: { start: number; count: number } | null, first: number, last: number): boolean {
  if (!cache) return false;
  return first >= cache.start && last <= cache.start + cache.count;
}

/** scrollTop that shows the last row at the bottom of the view. */
export function tailScrollTop(total: number, rowHeight: number, viewHeight: number): number {
  return Math.max(0, total * rowHeight - viewHeight);
}

/**
 * The row range to request. Following the tail: the last `want` rows of the
 * expected total plus as many again for rows that arrived since (the answer's
 * total says whether the tail was reached); else the rows in view.
 */
export function wantedRows(
  following: boolean,
  expectedTotal: number,
  view: { first: number; last: number },
  want: number,
): { first: number; last: number } {
  if (!following) return view;
  const first = Math.max(0, expectedTotal - want);
  return { first, last: first + 2 * want };
}

/**
 * True when an answer of `got` rows from `start` does not end exactly at the
 * tail of `total` rows (more rows came, or `start` was past the end).
 */
export function missesTail(start: number, got: number, total: number): boolean {
  return start + got !== total;
}

/** "10:04:05.123" in local time from a record's ISO 8601 time ('' if unreadable). */
export function formatLogTime(iso: string, utc = false): string {
  const d = new Date(iso);
  if (Number.isNaN(d.getTime())) return '';
  const p = (n: number, w = 2) => String(n).padStart(w, '0');
  return utc
    ? `${p(d.getUTCHours())}:${p(d.getUTCMinutes())}:${p(d.getUTCSeconds())}.${p(d.getUTCMilliseconds(), 3)}`
    : `${p(d.getHours())}:${p(d.getMinutes())}:${p(d.getSeconds())}.${p(d.getMilliseconds(), 3)}`;
}

/**
 * Runs `fn` at most once every `ms`: the first call runs now, calls during the
 * pause run once at its end (trailing), so the last change is never lost.
 */
export class Throttle {
  private last = -Infinity;
  private timer: unknown = null;
  private fn: () => void;
  private ms: number;
  private now: () => number;
  private setTimer: (fn: () => void, ms: number) => unknown;
  private clearTimer: (t: unknown) => void;

  constructor(
    fn: () => void,
    ms: number,
    opts: { now?: () => number; setTimer?: (fn: () => void, ms: number) => unknown; clearTimer?: (t: unknown) => void } = {},
  ) {
    this.fn = fn;
    this.ms = ms;
    this.now = opts.now ?? (() => Date.now());
    this.setTimer = opts.setTimer ?? ((f, t) => setTimeout(f, t));
    this.clearTimer = opts.clearTimer ?? ((t) => clearTimeout(t as ReturnType<typeof setTimeout>));
  }

  call() {
    if (this.timer !== null) return; // a trailing run is already due
    const wait = this.last + this.ms - this.now();
    if (wait <= 0) {
      this.last = this.now();
      this.fn();
      return;
    }
    this.timer = this.setTimer(() => {
      this.timer = null;
      this.last = this.now();
      this.fn();
    }, wait);
  }

  cancel() {
    if (this.timer !== null) this.clearTimer(this.timer);
    this.timer = null;
  }
}
