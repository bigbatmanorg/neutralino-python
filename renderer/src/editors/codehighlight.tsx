// CodeHighlight, CodeHighlightTabs, DiffViewer and JsonViewer (@mantine/code-highlight). Lazy chunk.
// Highlighting uses the bundled CodeMirror grammars through @lezer/highlight (classHighlighter
// + highlight.css): no highlight.js/shiki, no CDN, no network. The produced markup is escaped
// text inside <span class="tok-..."> elements only.
import { useEffect, useState, type ReactNode } from 'react';
import {
  CodeHighlight, CodeHighlightAdapterProvider, CodeHighlightTabs, Diff, InlineCodeHighlight, JsonViewer,
  type CodeHighlightAdapter,
} from '@mantine/code-highlight';
import '@mantine/code-highlight/styles.css';
import { highlightCode, classHighlighter } from '@lezer/highlight';
import { baseProps, useSession, type AdapterProps } from '../runtime/node';
import { LANGUAGES, loadLanguage, loadedLanguage } from './languages';
import './highlight.css';

const ESC: Record<string, string> = { '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' };
const escape = (t: string) => t.replace(/[&<>"']/g, (c) => ESC[c]);

export function highlightToHtml(code: string, language: string | undefined): string | null {
  const sup = loadedLanguage(language);
  if (!sup) return null;
  let out = '';
  highlightCode(
    code,
    sup.language.parser.parse(code),
    classHighlighter,
    (text, classes) => {
      out += classes ? `<span class="${escape(classes)}">${escape(text)}</span>` : escape(text);
    },
    () => {
      out += '\n';
    },
  );
  return out;
}

const adapter: CodeHighlightAdapter = {
  getHighlighter: () => ({ code, language }) => {
    const html = highlightToHtml(code, language);
    return html === null
      ? { highlightedCode: code, isHighlighted: false }
      : { highlightedCode: html, isHighlighted: true, codeElementProps: { 'data-highlighted': language } };
  },
  loadLanguage: (_ctx, language) =>
    LANGUAGES[language] && !loadedLanguage(language) ? loadLanguage(language).then(() => undefined) : undefined,
};

const Provider = ({ children }: { children: ReactNode }) => (
  <CodeHighlightAdapterProvider adapter={adapter}>{children}</CodeHighlightAdapterProvider>
);
const lang = (v: unknown) => (typeof v === 'string' && v !== 'plain' ? v : undefined);

export function CodeHighlightAdapter({ node, contract }: AdapterProps) {
  const p = node.props;
  const props = baseProps(node, contract, ['code', 'language', 'inline']);
  const code = String(p.code ?? '');
  if (p.inline === true)
    return (
      <Provider>
        <InlineCodeHighlight data-ui-id={node.id} code={code} language={lang(p.language)} className={props.className as string | undefined} />
      </Provider>
    );
  return (
    <Provider>
      <CodeHighlight {...props} code={code} language={lang(p.language)} />
    </Provider>
  );
}

interface File {
  code: string;
  language?: string;
  file_name?: string;
}

export function CodeHighlightTabsAdapter({ node, contract }: AdapterProps) {
  const s = useSession();
  const p = node.props;
  const files = (Array.isArray(p.code) ? (p.code as unknown as File[]) : []).map((f) => ({
    code: String(f.code ?? ''),
    language: lang(f.language),
    fileName: f.file_name,
  }));
  const committed = typeof p.value === 'number' ? p.value : 0;
  const [tab, setTab] = useState(committed);
  useEffect(() => {
    if (!s.store.drafts.get(node.id)) setTab(committed);
  }, [s, node.id, node.vrev, committed]);
  return (
    <Provider>
      <CodeHighlightTabs
        {...baseProps(node, contract, ['code', 'value'])}
        code={files}
        activeTab={Math.min(tab, Math.max(files.length - 1, 0))}
        onTabChange={(t: number) => {
          setTab(t);
          s.edit(node.id, t, 'change', 0);
        }}
      />
    </Provider>
  );
}

export function DiffAdapter({ node, contract }: AdapterProps) {
  const p = node.props;
  return (
    <Diff
      {...baseProps(node, contract, ['previousValue', 'currentValue'])}
      previousValue={String(p.previousValue ?? '')}
      currentValue={String(p.currentValue ?? '')}
    />
  );
}

export function JsonViewerAdapter({ node, contract }: AdapterProps) {
  const s = useSession();
  return (
    <JsonViewer
      {...baseProps(node, contract, ['value'])}
      value={node.props.value ?? null}
      onValueSelect={
        node.events.has('select')
          ? (path: string[]) => s.emit(node.id, 'select', { value: path.slice(0, 64).map(String) })
          : undefined
      }
    />
  );
}
