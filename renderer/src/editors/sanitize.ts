// Safe HTML for editors and Markdown (P04.05). A private DOMPurify instance (its
// hooks do not affect the generic Html component) that:
//  - keeps formatting markup only (no script/style/iframe/object/form/inputs/svg/math),
//  - drops every inline event handler and `style` attribute,
//  - limits links to http(s)://, mailto: and #fragments (same rule as the `url`
//    prop kind); unsafe links lose their href and get data-ui-blocked,
//  - keeps images only from the app's own files (relative paths): remote and
//    data: images would bypass the offline/CSP policy.
import DOMPurify from 'dompurify';

export const SAFE_HREF = /^(https?:\/\/|mailto:|#)/i;
const RELATIVE_SRC = /^(?![a-z][a-z0-9+.-]*:)(?!\/\/)[^\s\\]+$/i;

const purify = DOMPurify(window);
// DOMPurify drops some unsafe URIs itself; remember them so the element is marked.
const blocked = new WeakSet<Node>();
purify.addHook('uponSanitizeAttribute', (node, data) => {
  if ((data.attrName === 'href' || data.attrName === 'src') && data.attrValue && !SAFE_HREF.test(data.attrValue.trim()))
    blocked.add(node);
});
purify.addHook('afterSanitizeAttributes', (node) => {
  const el = node as Element;
  if (!el.getAttribute) return;
  if (blocked.has(node) && !el.hasAttribute('href') && el.tagName === 'A') el.setAttribute('data-ui-blocked', '');
  if (el.hasAttribute('href')) {
    const href = (el.getAttribute('href') ?? '').trim();
    if (!SAFE_HREF.test(href)) {
      el.removeAttribute('href');
      el.setAttribute('data-ui-blocked', '');
    } else if (!href.startsWith('#')) {
      el.setAttribute('rel', 'noopener noreferrer nofollow');
      el.setAttribute('target', '_blank');
    }
  }
  if (el.tagName === 'IMG') {
    const src = (el.getAttribute('src') ?? '').trim();
    if (!RELATIVE_SRC.test(src)) {
      el.removeAttribute('src');
      el.setAttribute('data-ui-blocked', '');
    }
  }
});

const CONFIG = {
  USE_PROFILES: { html: true },
  FORBID_TAGS: ['style', 'script', 'iframe', 'frame', 'frameset', 'object', 'embed', 'form', 'input', 'button', 'textarea', 'select', 'option', 'link', 'meta', 'base', 'svg', 'math', 'template', 'audio', 'video', 'source', 'track', 'picture'],
  FORBID_ATTR: ['style', 'srcset', 'action', 'formaction', 'background', 'poster', 'ping', 'xlink:href'],
  ALLOW_DATA_ATTR: false,
  ADD_ATTR: ['target'],
};

export function sanitizeHtml(html: string): string {
  return purify.sanitize(html, CONFIG) as unknown as string;
}

// ProseMirror/Tiptap JSON documents: drop link marks whose href is not allowed
// and image nodes with non-relative sources (the schema drops unknown nodes).
type PMNode = { type?: string; attrs?: Record<string, unknown>; marks?: PMNode[]; content?: PMNode[]; text?: string };
export function sanitizeDoc(doc: unknown): PMNode {
  const walk = (n: PMNode): PMNode | null => {
    if (!n || typeof n !== 'object' || typeof n.type !== 'string') return null;
    if (n.type === 'image' && !RELATIVE_SRC.test(String(n.attrs?.src ?? ''))) return null;
    const out: PMNode = { ...n };
    if (Array.isArray(n.marks))
      out.marks = n.marks.filter((m) => m?.type !== 'link' || SAFE_HREF.test(String(m.attrs?.href ?? '').trim()));
    if (Array.isArray(n.content)) out.content = n.content.map(walk).filter((x): x is PMNode => x !== null);
    return out;
  };
  return walk(doc as PMNode) ?? { type: 'doc', content: [] };
}

/** Never navigate the app window away: external links open in the system browser. */
export function openExternal(url: string) {
  const n = (window as unknown as { Neutralino?: { os?: { open?: (u: string) => Promise<unknown> } } }).Neutralino;
  void n?.os?.open?.(url)?.catch(() => undefined);
}

/** Click handler for containers of sanitised HTML. */
export function onLinkClick(e: { target: EventTarget | null; preventDefault(): void }) {
  const a = (e.target as Element | null)?.closest?.('a');
  if (!a) return;
  const href = (a.getAttribute('href') ?? '').trim();
  if (href.startsWith('#')) return; // in-app route / fragment
  e.preventDefault();
  if (SAFE_HREF.test(href)) openExternal(href);
}
