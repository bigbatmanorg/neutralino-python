// Incremental Markdown for StreamingMarkdown (F02C DESIGN.md "Renderer").
//
// Settled top-level blocks are rendered and sanitized once; each update re-lexes
// only the unsettled tail with marked's Lexer. All tail tokens except the last
// two non-space ones settle (a later delta can still change those: an open fence,
// a table whose rows are arriving, a list that may continue). Top-level link
// reference definitions that settled are carried into later lexes (only settled
// ones: a definition still being typed would win over its complete form, since
// the first definition of a label counts). A definition that comes
// after its use, or raw HTML left open across blocks, can make the streamed view
// differ from `ui.Markdown`; the adapter therefore renders the whole source once
// with `renderMarkdown` at `finish`, which is exactly `ui.Markdown`'s function.
//
// No DOM here (the sanitizer is passed in), so the settling logic runs in Node.
import { Marked, type Token, type TokensList } from 'marked';
import type { Frame } from './client';

/** Same options as ../markdown.tsx (`ui.Markdown`). */
export const MARKED_OPTIONS = { gfm: true, breaks: false } as const;

export interface MarkdownUpdate {
  /** Sanitized HTML of the blocks that settled in this update, in order. */
  settled: string[];
  /** Sanitized HTML of the unsettled tail (replaces the previous tail). */
  tail: string;
}

export class MarkdownStreamer {
  /** The whole source so far. */
  source = '';
  /** Length (UTF-16 units) of the settled prefix of `source`. */
  settledLength = 0;
  /** Raw (unsanitized) HTML of every settled block, for tests and diagnostics. */
  settledRaw: string[] = [];
  /** Raw HTML of the current tail. */
  tailRaw = '';
  /** Updates where the tokens did not tile the tail, so nothing settled. */
  fallbacks = 0;
  private md = new Marked(MARKED_OPTIONS);
  /** Link definitions of the settled blocks. */
  private links: TokensList['links'] = Object.create(null) as TokensList['links'];
  private sanitize: (html: string) => string;

  constructor(sanitize: (html: string) => string) {
    this.sanitize = sanitize;
  }

  reset() {
    this.source = '';
    this.settledLength = 0;
    this.settledRaw = [];
    this.tailRaw = '';
    this.links = Object.create(null) as TokensList['links'];
  }

  append(delta: string) {
    this.source += delta;
  }

  private lex(text: string): TokensList {
    const lexer = new this.md.Lexer(this.md.defaults);
    Object.assign(lexer.tokens.links, this.links);
    return lexer.lex(text);
  }

  private render(tokens: Token[]): string {
    return this.md.parser(tokens);
  }

  /** Re-lex the tail, settle what can no longer change, render the rest. */
  update(): MarkdownUpdate {
    const tail = this.source.slice(this.settledLength);
    const tokens = this.lex(tail);
    let keep = settleCount(tokens);
    let joined = '';
    for (const t of tokens) joined += t.raw;
    if (joined !== tail) {
      // the tokens do not cover the source exactly (marked normalised it): settle nothing
      this.fallbacks++;
      keep = 0;
    }
    const settled: string[] = [];
    for (let i = 0; i < keep; i++) {
      const html = this.render([tokens[i]]);
      this.settledRaw.push(html);
      this.settledLength += tokens[i].raw.length;
      const t = tokens[i];
      if (t.type === 'def' && !this.links[t.tag]) this.links[t.tag] = { href: t.href, title: t.title };
      if (html) settled.push(this.sanitize(html));
    }
    this.tailRaw = this.render(tokens.slice(keep));
    return { settled, tail: this.sanitize(this.tailRaw) };
  }
}

/** How many leading tokens settle: all before the second-to-last non-space token. */
export function settleCount(tokens: { type: string }[]): number {
  let seen = 0;
  for (let i = tokens.length - 1; i >= 0; i--) {
    if (tokens[i].type === 'space') continue;
    if (++seen === 2) return i;
  }
  return 0;
}

/** Where the binding puts HTML (MarkdownDom in the page, a string view in tests). */
export interface MarkdownView {
  clear(): void;
  apply(u: MarkdownUpdate): void;
  final(html: string): void;
}

/**
 * Applies stream frames (./client.ts) to a view: reset clears, text is settled
 * and the tail re-rendered, finish renders the whole source once with
 * `renderFinal` (the adapter passes `renderMarkdown`, `ui.Markdown`'s function).
 */
export class MarkdownBinding {
  readonly streamer: MarkdownStreamer;
  private view: MarkdownView;
  private renderFinal: (source: string) => string;

  constructor(sanitize: (html: string) => string, renderFinal: (source: string) => string, view: MarkdownView) {
    this.streamer = new MarkdownStreamer(sanitize);
    this.renderFinal = renderFinal;
    this.view = view;
  }

  get source() {
    return this.streamer.source;
  }

  apply(f: Frame) {
    if (f.reset) {
      this.streamer.reset();
      this.view.clear();
    }
    this.streamer.append(f.text);
    if (f.finish) this.view.final(this.renderFinal(this.streamer.source));
    else if (f.text) this.view.apply(this.streamer.update());
  }
}

/**
 * Applies updates to a container so its children look like `ui.Markdown`'s (no
 * wrapper per block): settled blocks are inserted once before the tail's nodes,
 * the tail's nodes are replaced on every update, `final` replaces everything.
 */
export class MarkdownDom {
  private tail: ChildNode[] = [];
  private root: HTMLElement;

  constructor(root: HTMLElement) {
    this.root = root;
  }

  private fragment(html: string): DocumentFragment {
    const t = this.root.ownerDocument.createElement('template');
    t.innerHTML = html; // already sanitized; template content is inert
    return t.content;
  }

  clear() {
    this.root.replaceChildren();
    this.tail = [];
  }

  apply(u: MarkdownUpdate) {
    const before = this.tail[0] ?? null;
    for (const html of u.settled) this.root.insertBefore(this.fragment(html), before);
    for (const n of this.tail) n.remove();
    const f = this.fragment(u.tail);
    this.tail = Array.from(f.childNodes);
    this.root.append(f);
  }

  /** The final form: `html` is `renderMarkdown(source)`. */
  final(html: string) {
    this.root.innerHTML = html;
    this.tail = [];
  }
}
