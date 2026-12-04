// Curated CodeMirror language packs (ADR-020). Each pack is a separate lazy chunk of
// the packaged renderer (assets/<lang>-<hash>.js); nothing is fetched from a network.
import type { LanguageSupport } from '@codemirror/language';

type Loader = () => Promise<LanguageSupport>;
export const LANGUAGES: Record<string, Loader> = {
  python: () => import('./lang/python').then((m) => m.load()),
  javascript: () => import('./lang/javascript').then((m) => m.load()),
  typescript: () => import('./lang/javascript').then((m) => m.load({ typescript: true })),
  jsx: () => import('./lang/javascript').then((m) => m.load({ jsx: true })),
  tsx: () => import('./lang/javascript').then((m) => m.load({ jsx: true, typescript: true })),
  json: () => import('./lang/json').then((m) => m.load()),
  markdown: () => import('./lang/markdown').then((m) => m.load()),
  html: () => import('./lang/html').then((m) => m.load()),
  css: () => import('./lang/css').then((m) => m.load()),
  sql: () => import('./lang/sql').then((m) => m.load()),
  yaml: () => import('./lang/yaml').then((m) => m.load()),
};

const cache = new Map<string, LanguageSupport>();
const pending = new Map<string, Promise<LanguageSupport | null>>();

/** Loaded support for `name` (null for plain / unknown names). */
export function loadLanguage(name: string | undefined): Promise<LanguageSupport | null> {
  const key = name ?? 'plain';
  const hit = cache.get(key);
  if (hit) return Promise.resolve(hit);
  const loader = LANGUAGES[key];
  if (!loader) return Promise.resolve(null);
  let p = pending.get(key);
  if (!p) {
    p = loader().then(
      (s) => {
        cache.set(key, s);
        return s;
      },
      (e) => {
        pending.delete(key);
        throw e;
      },
    );
    pending.set(key, p);
  }
  return p;
}

export function loadedLanguage(name: string | undefined): LanguageSupport | null {
  return cache.get(name ?? 'plain') ?? null;
}
