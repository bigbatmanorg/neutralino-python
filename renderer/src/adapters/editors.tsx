// Editors and content (P04.05): CodeEditor, MarkdownEditor, Markdown, RichTextEditor,
// CodeHighlight(Tabs), DiffViewer, JsonViewer; Terminal, StreamingText,
// StreamingMarkdown and LogViewer. Each implementation lives in a lazy
// chunk of the packaged renderer (CodeMirror, Tiptap, marked, code-highlight), so the
// base renderer does not grow; language packs are further lazy chunks.
import { lazy, Suspense, type ComponentType } from 'react';
import { Skeleton } from '@mantine/core';
import { registerAdapter, type AdapterProps } from '../runtime/node';

type Impl = ComponentType<AdapterProps>;
function lazyAdapter(kind: string, load: () => Promise<Impl>, height = 60) {
  const C = lazy(() => load().then((c) => ({ default: c })));
  registerAdapter(kind, (p: AdapterProps) => (
    <Suspense fallback={<Skeleton h={height} data-ui-loading={p.node.id} />}>
      <C {...p} />
    </Suspense>
  ));
}

lazyAdapter('code_editor', () => import('../editors/codemirror').then((m) => m.default), 120);
lazyAdapter('markdown_editor', () => import('../editors/markdown').then((m) => m.MarkdownEditorAdapter), 200);
lazyAdapter('markdown', () => import('../editors/markdown').then((m) => m.MarkdownAdapter), 40);
lazyAdapter('rich_text', () => import('../editors/richtext').then((m) => m.default), 160);
lazyAdapter('code_highlight', () => import('../editors/codehighlight').then((m) => m.CodeHighlightAdapter));
lazyAdapter('code_highlight_tabs', () => import('../editors/codehighlight').then((m) => m.CodeHighlightTabsAdapter));
lazyAdapter('diff', () => import('../editors/codehighlight').then((m) => m.DiffAdapter));
lazyAdapter('json_viewer', () => import('../editors/codehighlight').then((m) => m.JsonViewerAdapter));
lazyAdapter('terminal', () => import('../editors/terminal').then((m) => m.default), 400);
lazyAdapter('streaming_text', () => import('../editors/streaming').then((m) => m.StreamingTextAdapter), 40);
lazyAdapter('streaming_markdown', () => import('../editors/streaming').then((m) => m.StreamingMarkdownAdapter), 40);
lazyAdapter('log_viewer', () => import('../editors/logviewer').then((m) => m.default), 400);
