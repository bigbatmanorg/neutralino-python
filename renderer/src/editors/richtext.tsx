// RichTextEditor: Tiptap StarterKit + Mantine toolbar. Lazy chunk.
// Content is sanitised on the way in (Python value -> editor), on the way out
// (editor -> Python) and on paste; links accept http(s), mailto and #fragments only.
import { useEffect, useRef, type ComponentType } from 'react';
import { Input } from '@mantine/core';
import { useEditor, type Editor } from '@tiptap/react';
import StarterKit from '@tiptap/starter-kit';
import { RichTextEditor, Link } from '@mantine/tiptap';
import '@mantine/tiptap/styles.css';
import { useSession, type AdapterProps } from '../runtime/node';
import type { JSONValue } from '../runtime/store';
import { SAFE_HREF, onLinkClick, sanitizeDoc, sanitizeHtml } from './sanitize';
import { wrapperProps } from './codemirror';

const R = RichTextEditor;
const CONTROLS: Record<string, ComponentType> = {
  bold: R.Bold, italic: R.Italic, underline: R.Underline, strikethrough: R.Strikethrough,
  clear_formatting: R.ClearFormatting, code: R.Code, h1: R.H1, h2: R.H2, h3: R.H3, h4: R.H4, h5: R.H5, h6: R.H6,
  blockquote: R.Blockquote, hr: R.Hr, bullet_list: R.BulletList, ordered_list: R.OrderedList, code_block: R.CodeBlock,
  link: R.Link as ComponentType, unlink: R.Unlink, undo: R.Undo, redo: R.Redo,
};
const DEFAULT_TOOLBAR = [
  'bold', 'italic', 'underline', 'strikethrough', 'clear_formatting', 'code', '|', 'h1', 'h2', 'h3', 'h4', '|',
  'blockquote', 'hr', 'bullet_list', 'ordered_list', 'code_block', '|', 'link', 'unlink', '|', 'undo', 'redo',
];

const allowed = (url: string) => SAFE_HREF.test(url.trim());
const extensions = [
  StarterKit.configure({ link: false }),
  Link.configure({
    openOnClick: false,
    autolink: true,
    linkOnPaste: true,
    isAllowedUri: allowed,
    shouldAutoLink: allowed,
    HTMLAttributes: { rel: 'noopener noreferrer nofollow', target: '_blank' },
  }),
];

function toContent(v: JSONValue | undefined): string | Record<string, unknown> {
  if (typeof v === 'string') return sanitizeHtml(v);
  if (v && typeof v === 'object' && !Array.isArray(v)) return sanitizeDoc(v) as Record<string, unknown>;
  return '';
}

function output(editor: Editor, format: string): JSONValue {
  return format === 'json' ? (sanitizeDoc(editor.getJSON()) as unknown as JSONValue) : sanitizeHtml(editor.getHTML());
}

export default function RichTextAdapter({ node, contract }: AdapterProps) {
  const s = useSession();
  const id = node.id;
  const p = node.props;
  const readOnly = p.readOnly === true;
  const nodeRef = useRef(node);
  nodeRef.current = node;
  const draft = s.store.drafts.get(id);
  const applied = useRef<JSONValue | undefined>(p.value);
  const rootRef = useRef<HTMLDivElement>(null);
  const editor = useEditor({
    extensions,
    content: toContent(draft ? draft.value : p.value),
    editable: !readOnly,
    shouldRerenderOnTransaction: true,
    editorProps: {
      transformPastedHTML: (html) => sanitizeHtml(html),
      attributes: p.label ? { 'aria-label': String(p.label) } : {},
    },
    onUpdate: ({ editor: e }) => {
      const n = nodeRef.current;
      const deb = typeof n.props.debounce === 'number' ? n.props.debounce : 300;
      s.edit(id, output(e, String(n.props.outputFormat ?? 'html')), 'debounce', deb);
    },
    onFocus: () => {
      if (nodeRef.current.events.has('focus')) s.emit(id, 'focus');
    },
    onBlur: () => {
      s.commitNow(id);
      if (nodeRef.current.events.has('blur')) s.emit(id, 'blur');
    },
  });

  // Python replaced the value: load it (sanitised), keep the selection where possible.
  useEffect(() => {
    if (!editor || s.store.drafts.get(id) || p.value === applied.current) return;
    applied.current = p.value;
    const { from, to } = editor.state.selection;
    editor.commands.setContent(toContent(p.value), { emitUpdate: false });
    const max = editor.state.doc.content.size;
    editor.commands.setTextSelection({ from: Math.min(from, max), to: Math.min(to, max) });
  }, [editor, s, id, node.vrev, p.value]);

  useEffect(() => {
    editor?.setEditable(!readOnly, false);
  }, [editor, readOnly]);

  useEffect(() => {
    if (!editor) return;
    s.store.refs.set(id, {
      focus: () => editor.commands.focus(),
      blur: () => editor.commands.blur(),
      el: rootRef.current,
      command: (name: string) => {
        if (name === 'undo') return editor.commands.undo();
        if (name === 'redo') return editor.commands.redo();
        throw new Error(`RichTextEditor has no command ${name}`);
      },
    } as never);
    return () => {
      s.commitNow(id);
      s.store.refs.delete(id);
    };
  }, [editor, s, id]);

  const toolbar = Array.isArray(p.toolbar) ? (p.toolbar as string[]) : DEFAULT_TOOLBAR;
  const groups: string[][] = [[]];
  for (const name of toolbar) {
    if (name === '|') groups.push([]);
    else if (CONTROLS[name]) groups[groups.length - 1].push(name);
  }
  return (
    <Input.Wrapper {...wrapperProps(node, contract)}>
      <RichTextEditor
        ref={rootRef}
        editor={editor}
        variant={(p.variant as 'default' | 'subtle' | undefined) ?? 'default'}
        onClick={(e) => (readOnly ? onLinkClick(e) : e.target instanceof Element && e.target.closest('a') && e.preventDefault())}
      >
        {!readOnly && (
          <RichTextEditor.Toolbar sticky={p.stickyToolbar === true}>
            {groups
              .filter((g) => g.length)
              .map((g, i) => (
                <RichTextEditor.ControlsGroup key={i}>
                  {g.map((name) => {
                    const C = CONTROLS[name];
                    return <C key={name} />;
                  })}
                </RichTextEditor.ControlsGroup>
              ))}
          </RichTextEditor.Toolbar>
        )}
        <RichTextEditor.Content style={{ minHeight: typeof p.minHeight === 'number' ? `${p.minHeight}px` : (p.minHeight as string | undefined) }} />
      </RichTextEditor>
    </Input.Wrapper>
  );
}
