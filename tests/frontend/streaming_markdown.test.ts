// Settled-block streaming of Markdown (renderer/src/editors/streaming/markdown.ts).
// No DOM here: the sanitizer is injected. Real DOMPurify on a DOM is checked by
// streaming_dom.test.ts (needs jsdom, see its header).
import { test } from 'node:test';
import assert from 'node:assert/strict';
import { Marked } from 'marked';
import {
  MARKED_OPTIONS,
  MarkdownBinding,
  MarkdownStreamer,
  settleCount,
  type MarkdownUpdate,
  type MarkdownView,
} from '../../renderer/src/editors/streaming/markdown.ts';

// the options of renderer/src/editors/markdown.tsx (ui.Markdown)
const md = new Marked({ gfm: true, breaks: false });
const parse = (src: string) => md.parse(src, { async: false });

/** Documents without a link definition after its use and without raw HTML left open. */
const DOCS: Record<string, string> = {
  headings: '# One\n\n## Two ##\n\nSetext\n======\n\nOther\n-----\n\n###### six\n\ntext after\n',
  fences:
    '```python\ndef f(x):\n    return x  # not a heading\n# also not\n| not | a table |\n```\n\n~~~\nraw <b>tilde</b> fence ``` inside\n~~~\n\n````md\n```\nnested\n```\n````\n\n    indented code\n    more\n\nend\n',
  open_fence: 'before\n\n```js\nconst a = 1;\nconst b = 2;\n',
  links: 'A [link](https://example.test/a "title") and <https://example.test/auto>, www.example.test and mail@example.test.\n\n![img](pic.png)\n',
  reference_links_defined_first: '[r1]: https://example.test/one\n[r2]: <https://example.test/two> "Two"\n\nSee [one][r1], [two][r2] and [r1].\n\nMore [one][r1].\n',
  tables: '| name | value | note |\n| :--- | ---: | :---: |\n| a | 1 | **b** |\n| ü | 2 | [x](https://example.test) |\n\nAfter the table.\n\n| x |\n|---|\n| 1 |\n',
  lists:
    '- one\n- two\n  - nested *a*\n  - nested b\n- three\n\n1. first\n2. second\n\n   continued second\n3. third\n\n- [ ] task\n- [x] done\n\n* loose\n\n* list\n\nparagraph\n',
  quotes: '> quote line one\n> line two with `code`\n>\n> > nested\n\nafter\n',
  unicode: 'Été, 中文, العربية, עברית, \u{1F600}\u{1F44D}\u{1F3FD} \u{1F468}‍\u{1F469}‍\u{1F467}.\n\n# Überschrift \u{1F680}\n\n- 項目 \u{1F34E}\n',
  inline: 'Some *em*, **strong**, ***both***, `code`, ~~gone~~, a\\*escaped\\*, and a hard  \nbreak.\n\n---\n\n***\n\nlast',
  html_balanced: '<details>\n<summary>more</summary>\n\nInside.\n\n</details>\n\n<b>inline html</b> text\n',
};

/** Documents where only the final render matches ui.Markdown. */
const FINAL_ONLY: Record<string, string> = {
  reference_after_use: 'Text with a ref [see][later] link and [later].\n\nMiddle paragraph.\n\n[later]: https://example.test/later\n',
  unbalanced_html: '<div class="note">\n\nunbalanced block\n\n</div>\n\nafter\n',
  crlf: 'line one\r\nline two\r\n\r\n# head\r\n',
};

/** Seeded generator (mulberry32) for delta sizes. */
function rng(seed: number) {
  let a = seed >>> 0;
  return () => {
    a = (a + 0x6d2b79f5) >>> 0;
    let t = a;
    t = Math.imul(t ^ (t >>> 15), t | 1);
    t ^= t + Math.imul(t ^ (t >>> 7), t | 61);
    return ((t ^ (t >>> 14)) >>> 0) / 4294967296;
  };
}

/** Split into deltas of `size` code points, or 1..7 at random when size is 0. */
function deltas(text: string, size: number, seed = 1): string[] {
  const r = rng(seed);
  const cps = Array.from(text);
  const out: string[] = [];
  for (let i = 0; i < cps.length; ) {
    const n = size || 1 + Math.floor(r() * 7);
    out.push(cps.slice(i, i + n).join(''));
    i += n;
  }
  return out;
}

const SIZES = [1, 2, 3, 4, 5, 6, 7, 0];

/** A view that keeps HTML as strings, like MarkdownDom keeps nodes. */
class StringView implements MarkdownView {
  settled: string[] = [];
  tail = '';
  finalHtml: string | null = null;
  received: string[] = [];
  clear() {
    this.settled = [];
    this.tail = '';
    this.finalHtml = null;
  }
  apply(u: MarkdownUpdate) {
    this.settled.push(...u.settled);
    this.tail = u.tail;
    this.received.push(...u.settled, u.tail);
  }
  final(html: string) {
    this.finalHtml = html;
    this.received.push(html);
  }
  html() {
    return this.finalHtml ?? this.settled.join('') + this.tail;
  }
}

test('settleCount keeps the last two non-space tokens open', () => {
  const t = (...types: string[]) => types.map((type) => ({ type }));
  assert.equal(settleCount(t()), 0);
  assert.equal(settleCount(t('paragraph')), 0);
  assert.equal(settleCount(t('paragraph', 'space', 'code')), 0);
  assert.equal(settleCount(t('heading', 'space', 'paragraph', 'space', 'code', 'space')), 2);
  assert.equal(settleCount(t('a', 'b', 'c', 'd')), 2);
  assert.equal(settleCount(t('space', 'space', 'a')), 0);
});

test('the MARKED_OPTIONS are those of ui.Markdown', () => {
  assert.deepEqual(MARKED_OPTIONS, { gfm: true, breaks: false });
});

test('streamed blocks plus tail equal marked.parse of the whole text, for deltas of 1..7 characters', () => {
  let settledTotal = 0;
  for (const [name, doc] of Object.entries(DOCS)) {
    const want = parse(doc);
    for (const size of SIZES) {
      for (const every of [1, 3]) {
        const s = new MarkdownStreamer((h) => h);
        deltas(doc, size, size + 7).forEach((d, i) => {
          s.append(d);
          if (i % every === 0) s.update();
        });
        s.update();
        assert.equal(s.source, doc, `${name}: source`);
        assert.equal(s.settledRaw.join('') + s.tailRaw, want, `${name}, delta size ${size || '1..7'}, update every ${every}`);
        settledTotal += s.settledRaw.length;
      }
    }
  }
  assert.ok(settledTotal > 500, `blocks settle while streaming (${settledTotal})`);
});

test('an open fence stays in the tail and is never settled half-way', () => {
  const s = new MarkdownStreamer((h) => h);
  for (const d of deltas('para one\n\npara two\n\n```js\nconst a = 1;\n\n\nconst b = 2;\n', 3)) {
    s.append(d);
    s.update();
    for (const block of s.settledRaw) assert.ok(!block.includes('<pre>'), 'a code block settled before its fence closed');
  }
  assert.match(s.tailRaw, /<pre><code class="language-js">const a = 1;\n\n\nconst b = 2;\n<\/code><\/pre>/);
});

test('settled blocks are sanitized once; every HTML string reaching the view went through the sanitizer', () => {
  const sanitized = new Set<string>();
  let calls = 0;
  const sanitize = (h: string) => {
    calls++;
    const out = `${h}<!--s-->`;
    sanitized.add(out);
    return out;
  };
  const renderFinal = (src: string) => sanitize(parse(src));
  const view = new StringView();
  const b = new MarkdownBinding(sanitize, renderFinal, view);
  const doc = Object.values(DOCS).join('\n') + Object.values(FINAL_ONLY).join('\n');
  let frames = 0;
  for (const d of deltas(doc, 0, 99)) {
    b.apply({ reset: false, text: d, finish: null });
    frames++;
  }
  const settledBlocks = b.streamer.settledRaw.filter((h) => h).length;
  assert.equal(calls, settledBlocks + frames, 'one sanitize per settled block and one per tail render');
  b.apply({ reset: false, text: '', finish: { status: 'finished', message: '' } });
  for (const h of view.received) assert.ok(sanitized.has(h), `unsanitized HTML reached the view: ${h.slice(0, 80)}`);
});

test('after finish the view shows renderFinal(whole source), also where streaming differs', () => {
  for (const [name, doc] of Object.entries({ ...DOCS, ...FINAL_ONLY })) {
    for (const size of SIZES) {
      const view = new StringView();
      const b = new MarkdownBinding((h) => h, parse, view);
      const ds = deltas(doc, size, 3);
      // the last frame carries the rest of the text together with finish
      ds.slice(0, -1).forEach((d) => b.apply({ reset: false, text: d, finish: null }));
      b.apply({ reset: false, text: ds[ds.length - 1], finish: { status: 'finished', message: '' } });
      assert.equal(view.html(), parse(doc), `${name}, delta size ${size || '1..7'}`);
    }
  }
  // the reason for the final render: a definition after its use changes a settled block
  const s = new MarkdownStreamer((h) => h);
  for (const d of deltas(FINAL_ONLY.reference_after_use, 2)) {
    s.append(d);
    s.update();
  }
  assert.notEqual(s.settledRaw.join('') + s.tailRaw, parse(FINAL_ONLY.reference_after_use));
});

test('reset clears the view and the source; the new text renders alone', () => {
  const view = new StringView();
  const b = new MarkdownBinding((h) => h, parse, view);
  for (const d of deltas(DOCS.lists, 4)) b.apply({ reset: false, text: d, finish: null });
  b.apply({ reset: true, text: '# new\n\ntext', finish: null });
  assert.equal(b.source, '# new\n\ntext');
  assert.equal(view.html(), parse('# new\n\ntext'));
  b.apply({ reset: true, text: '', finish: null });
  assert.equal(view.html(), '');
});

test('injection payloads split across deltas reach marked and the sanitizer, never the view directly', () => {
  const payload =
    'Hi <script>alert(1)</script>\n\n<img src=x onerror=alert(2)>\n\n[click](javascript:alert(3)) <a href="javascript:alert(4)">a</a>\n\n<iframe src="https://evil.test"></iframe>\n\nend\n';
  const seen: string[] = [];
  // a stand-in sanitizer that removes the dangerous parts by brute force
  const strip = (h: string) =>
    h
      .replace(/<script[\s\S]*?<\/script>/gi, '')
      .replace(/<script[\s\S]*$/gi, '')
      .replace(/<iframe[\s\S]*?(<\/iframe>|$)/gi, '')
      .replace(/\son\w+=("[^"]*"|'[^']*'|[^\s>]*)/gi, '')
      .replace(/href="javascript:[^"]*"/gi, '');
  for (const size of SIZES) {
    const view = new StringView();
    const b = new MarkdownBinding((h) => (seen.push(h), strip(h)), (src) => strip(parse(src)), view);
    for (const d of deltas(payload, size, 5)) {
      b.apply({ reset: false, text: d, finish: null });
      assert.doesNotMatch(view.html(), /<script|<iframe|onerror=|href="javascript:/i, `size ${size}: unsafe HTML in the view`);
    }
    b.apply({ reset: false, text: '', finish: { status: 'finished', message: '' } });
    assert.doesNotMatch(view.html(), /<script|<iframe|onerror=|href="javascript:/i);
  }
  assert.ok(seen.some((h) => /<script>/.test(h)), 'marked passes raw HTML on, so the sanitizer is what removes it');
});
