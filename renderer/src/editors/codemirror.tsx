// CodeEditor (ADR-020): CodeMirror 6 driven by typed wire props. Lazy chunk.
//
// Value model (same as the text inputs): the page owns the draft while the user
// edits and commits it to Python after `debounce` ms of quiet or on blur
// (`session.edit`); a value assigned in Python (new vrev) replaces the document
// as one minimal change that is not added to the undo history, so the caret and
// selection map through it. Python updates never echo back as change events.
import { useEffect, useMemo, useRef } from 'react';
import { Input } from '@mantine/core';
import { Annotation, Compartment, EditorSelection, EditorState, Transaction, type Extension } from '@codemirror/state';
import {
  EditorView, keymap, lineNumbers, highlightActiveLine, highlightActiveLineGutter, drawSelection, dropCursor,
  highlightSpecialChars, rectangularSelection, placeholder as cmPlaceholder,
} from '@codemirror/view';
import { defaultKeymap, history, historyKeymap, indentWithTab, redo, undo } from '@codemirror/commands';
import { bracketMatching, foldGutter, foldKeymap, indentOnInput, indentUnit, syntaxHighlighting } from '@codemirror/language';
import { highlightSelectionMatches, searchKeymap } from '@codemirror/search';
import { autocompletion, closeBrackets, closeBracketsKeymap, completionKeymap } from '@codemirror/autocomplete';
import { classHighlighter } from '@lezer/highlight';
import { baseProps, useSession, type AdapterProps } from '../runtime/node';
import type { JSONValue, NodeState } from '../runtime/store';
import { loadLanguage } from './languages';
import './highlight.css';

const fromPython = Annotation.define<boolean>();

// Python string indices are code points; CodeMirror positions are UTF-16 units.
const SURROGATE = /[\ud800-\udfff]/;
export function toCodePoints(doc: string, pos: number): number {
  if (!SURROGATE.test(doc)) return pos;
  let n = 0;
  for (let i = 0; i < pos; i++) {
    const c = doc.charCodeAt(i);
    if (c >= 0xd800 && c <= 0xdbff && i + 1 < pos) i++;
    n++;
  }
  return n;
}
export function fromCodePoints(doc: string, cp: number): number {
  if (!SURROGATE.test(doc)) return Math.min(cp, doc.length);
  let i = 0;
  for (let n = 0; i < doc.length && n < cp; n++) {
    const c = doc.charCodeAt(i);
    i += c >= 0xd800 && c <= 0xdbff ? 2 : 1;
  }
  return Math.min(i, doc.length);
}

/** Smallest single replacement turning `a` into `b` (keeps the caret outside it). */
export function minimalChange(a: string, b: string) {
  const m = Math.min(a.length, b.length);
  let s = 0;
  while (s < m && a.charCodeAt(s) === b.charCodeAt(s)) s++;
  let e = 0;
  while (e < m - s && a.charCodeAt(a.length - 1 - e) === b.charCodeAt(b.length - 1 - e)) e++;
  return { from: s, to: a.length - e, insert: b.slice(s, b.length - e) };
}

const css = (v: unknown) => (typeof v === 'number' ? `${v}px` : typeof v === 'string' ? v : undefined);

const theme = EditorView.theme({
  '&': {
    flex: '1 1 auto',
    minHeight: '0',
    backgroundColor: 'var(--mantine-color-body)',
    color: 'var(--mantine-color-text)',
    border: '1px solid var(--mantine-color-default-border)',
    borderRadius: 'var(--mantine-radius-sm)',
    fontSize: 'var(--mantine-font-size-sm)',
  },
  '&.cm-focused': { outline: '2px solid var(--mantine-primary-color-filled)', outlineOffset: '-1px' },
  '.cm-scroller': { fontFamily: 'var(--mantine-font-family-monospace)', overflow: 'auto' },
  '.cm-content': { caretColor: 'var(--mantine-color-text)' },
  '.cm-cursor, .cm-dropCursor': { borderLeftColor: 'var(--mantine-color-text)' },
  '.cm-gutters': {
    backgroundColor: 'var(--mantine-color-default-hover)',
    color: 'var(--mantine-color-dimmed)',
    borderRight: '1px solid var(--mantine-color-default-border)',
  },
  '.cm-activeLine': { backgroundColor: 'color-mix(in srgb, var(--mantine-primary-color-filled) 6%, transparent)' },
  '.cm-activeLineGutter': { backgroundColor: 'color-mix(in srgb, var(--mantine-primary-color-filled) 12%, transparent)' },
  '.cm-placeholder': { color: 'var(--mantine-color-placeholder)' },
});

export interface CmOptions {
  language: string;
  readOnly: boolean;
  lineNumbers: boolean;
  tabSize: number;
  wrap: boolean;
  placeholder?: string;
  label?: string;
}

/** CodeMirror bound to a value node (`props.value`). `onDoc` sees every document change. */
export function CmEditor({ node, opts, onDoc, style }: { node: NodeState; opts: CmOptions; onDoc?: (doc: string) => void; style?: React.CSSProperties }) {
  const s = useSession();
  const id = node.id;
  const host = useRef<HTMLDivElement>(null);
  const viewRef = useRef<EditorView | null>(null);
  const onDocRef = useRef(onDoc);
  onDocRef.current = onDoc;
  const c = useMemo(
    () => ({ lang: new Compartment(), ro: new Compartment(), ln: new Compartment(), tab: new Compartment(), wrap: new Compartment(), ph: new Compartment(), aria: new Compartment() }),
    [],
  );
  const lineExt = (on: boolean): Extension => (on ? [lineNumbers(), highlightActiveLineGutter(), foldGutter()] : []);
  const tabExt = (n: number): Extension => [EditorState.tabSize.of(n), indentUnit.of(' '.repeat(n))];

  useEffect(() => {
    const debounceOf = () => {
      const d = s.store.get(id)?.props.debounce;
      return typeof d === 'number' ? d : 300;
    };
    let selTimer = 0;
    const reportSelection = () => {
      const v = viewRef.current;
      if (!v || !s.store.get(id)?.events.has('selection_change')) return;
      s.commitNow(id); // the value Python sees matches the reported offsets
      const doc = v.state.doc.toString();
      const m = v.state.selection.main;
      s.report(id, 'selection_change', { value: { anchor: toCodePoints(doc, m.anchor), head: toCodePoints(doc, m.head) } });
    };
    const listener = EditorView.updateListener.of((u) => {
      const remote = u.transactions.some((t) => t.annotation(fromPython));
      if (u.docChanged) {
        const doc = u.state.doc.toString();
        onDocRef.current?.(doc);
        if (!remote) s.edit(id, doc, 'debounce', debounceOf());
      }
      if (u.selectionSet && !remote && s.store.get(id)?.events.has('selection_change')) {
        clearTimeout(selTimer);
        selTimer = window.setTimeout(reportSelection, debounceOf());
      }
    });
    const saveKeys = keymap.of([
      {
        key: 'Mod-s',
        preventDefault: true,
        run: (v) => {
          if (!s.store.get(id)?.events.has('save')) return false;
          s.commitNow(id);
          s.emit(id, 'save', { value: v.state.doc.toString() });
          return true;
        },
      },
    ]);
    const dom = EditorView.domEventHandlers({
      focus: () => {
        if (s.store.get(id)?.events.has('focus')) s.emit(id, 'focus');
      },
      blur: () => {
        s.commitNow(id);
        if (s.store.get(id)?.events.has('blur')) s.emit(id, 'blur');
      },
    });
    const n = s.store.get(id);
    const draft = s.store.drafts.get(id);
    const initial = String((draft ? draft.value : n?.props.value) ?? '');
    const state = EditorState.create({
      doc: initial,
      extensions: [
        c.ln.of(lineExt(opts.lineNumbers)),
        highlightSpecialChars(),
        history(),
        drawSelection(),
        dropCursor(),
        EditorState.allowMultipleSelections.of(true),
        indentOnInput(),
        syntaxHighlighting(classHighlighter),
        bracketMatching(),
        closeBrackets(),
        autocompletion(),
        rectangularSelection(),
        highlightActiveLine(),
        highlightSelectionMatches(),
        saveKeys,
        keymap.of([...closeBracketsKeymap, ...defaultKeymap, ...searchKeymap, ...historyKeymap, ...foldKeymap, ...completionKeymap, indentWithTab]),
        c.lang.of([]),
        c.ro.of(EditorState.readOnly.of(opts.readOnly)),
        c.tab.of(tabExt(opts.tabSize)),
        c.wrap.of(opts.wrap ? EditorView.lineWrapping : []),
        c.ph.of(opts.placeholder ? cmPlaceholder(opts.placeholder) : []),
        c.aria.of(EditorView.contentAttributes.of(opts.label ? { 'aria-label': opts.label } : {})),
        listener,
        dom,
        theme,
      ],
    });
    const view = new EditorView({ state, parent: host.current! });
    viewRef.current = view;
    onDocRef.current?.(initial);
    const command = (name: string, data: JSONValue): JSONValue => {
      const v = viewRef.current;
      if (!v) return null;
      switch (name) {
        case 'undo':
          return undo(v);
        case 'redo':
          return redo(v);
        case 'set_selection': {
          const d = (data ?? {}) as { anchor?: number; head?: number };
          const doc = v.state.doc.toString();
          const a = fromCodePoints(doc, Number(d.anchor ?? 0));
          const h = fromCodePoints(doc, Number(d.head ?? d.anchor ?? 0));
          v.dispatch({ selection: EditorSelection.single(a, h), scrollIntoView: true });
          return true;
        }
        default:
          throw new Error(`CodeEditor has no command ${name}`);
      }
    };
    s.store.refs.set(id, {
      focus: () => view.focus(),
      blur: () => view.contentDOM.blur(),
      el: host.current,
      command,
    } as never);
    return () => {
      clearTimeout(selTimer);
      s.commitNow(id);
      s.store.refs.delete(id);
      view.destroy();
      viewRef.current = null;
    };
    // the view is created once per node; props are applied by the effects below
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [s, id]);

  // Python replaced the value (new vrev) or a snapshot reloaded it: show it.
  const committed = node.props.value;
  useEffect(() => {
    const v = viewRef.current;
    if (!v || s.store.drafts.get(id)) return; // the user's newer draft wins until Python sets a value
    const want = String(committed ?? '');
    const cur = v.state.doc.toString();
    if (want === cur) return;
    v.dispatch({ changes: minimalChange(cur, want), annotations: [fromPython.of(true), Transaction.addToHistory.of(false)] });
  }, [s, id, node.vrev, committed]);

  useEffect(() => {
    let live = true;
    const v = viewRef.current;
    if (!v) return;
    host.current?.removeAttribute('data-language-ready');
    loadLanguage(opts.language).then(
      (sup) => {
        if (!live || viewRef.current !== v) return;
        v.dispatch({ effects: c.lang.reconfigure(sup ?? []) });
        host.current?.setAttribute('data-language-ready', opts.language);
      },
      (e) => console.error('[neutralino-ui] language pack failed to load', e),
    );
    return () => {
      live = false;
    };
  }, [c, opts.language]);
  useEffect(() => {
    viewRef.current?.dispatch({
      effects: [
        c.ro.reconfigure(EditorState.readOnly.of(opts.readOnly)),
        c.ln.reconfigure(lineExt(opts.lineNumbers)),
        c.tab.reconfigure(tabExt(opts.tabSize)),
        c.wrap.reconfigure(opts.wrap ? EditorView.lineWrapping : []),
        c.ph.reconfigure(opts.placeholder ? cmPlaceholder(opts.placeholder) : []),
        c.aria.reconfigure(EditorView.contentAttributes.of(opts.label ? { 'aria-label': opts.label } : {})),
      ],
    });
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [c, opts.readOnly, opts.lineNumbers, opts.tabSize, opts.wrap, opts.placeholder, opts.label]);

  return (
    <div
      ref={host}
      data-code-editor=""
      data-language={opts.language}
      style={{ display: 'flex', flexDirection: 'column', ...style }}
    />
  );
}

export function cmOptions(node: NodeState, defaults: Partial<CmOptions> = {}): CmOptions {
  const p = node.props;
  return {
    language: typeof p.language === 'string' ? p.language : (defaults.language ?? 'plain'),
    readOnly: p.readOnly === true,
    lineNumbers: typeof p.lineNumbers === 'boolean' ? p.lineNumbers : (defaults.lineNumbers ?? true),
    tabSize: typeof p.tabSize === 'number' ? p.tabSize : 4,
    wrap: typeof p.wrap === 'boolean' ? p.wrap : (defaults.wrap ?? false),
    placeholder: typeof p.placeholder === 'string' ? p.placeholder : undefined,
    label: typeof p.label === 'string' ? p.label : (typeof p['aria-label'] === 'string' ? p['aria-label'] : undefined),
  };
}

/** Input.Wrapper props (label/description/error) plus the common props of the node. */
export function wrapperProps(node: NodeState, contract: AdapterProps['contract']) {
  const p = node.props;
  return {
    ...baseProps(node, contract, Object.keys(contract?.props ?? {})),
    label: p.label as string | undefined,
    description: p.description as string | undefined,
    error: p.error as string | undefined,
    required: p.required === true,
  };
}

export default function CodeEditorAdapter({ node, contract }: AdapterProps) {
  return (
    <Input.Wrapper {...wrapperProps(node, contract)}>
      <CmEditor node={node} opts={cmOptions(node)} style={{ height: css(node.props.height), maxHeight: css(node.props.maxHeight) }} />
    </Input.Wrapper>
  );
}
