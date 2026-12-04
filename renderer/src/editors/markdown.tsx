// Markdown (sanitised rendering) and MarkdownEditor (CodeMirror + live preview). Lazy chunk.
// marked turns GitHub-flavoured Markdown into HTML; everything it produces (including raw
// HTML written in the source) goes through the editors' DOMPurify instance before it
// reaches the DOM.
import { useDeferredValue, useMemo, useState } from 'react';
import { Box, Input, SimpleGrid, Typography } from '@mantine/core';
import { Marked } from 'marked';
import { baseProps, type AdapterProps } from '../runtime/node';
import { sanitizeHtml, onLinkClick } from './sanitize';
import { CmEditor, cmOptions, wrapperProps } from './codemirror';

const md = new Marked({ gfm: true, breaks: false });

export function renderMarkdown(src: string): string {
  return sanitizeHtml(md.parse(src, { async: false }));
}

function Rendered({ source, ...rest }: { source: string } & Record<string, unknown>) {
  const html = useMemo(() => renderMarkdown(source), [source]);
  return <div {...rest} dangerouslySetInnerHTML={{ __html: html }} onClick={onLinkClick} />;
}

export function MarkdownAdapter({ node, contract }: AdapterProps) {
  const bp = baseProps(node, contract, Object.keys(contract?.props ?? {}));
  const body = <Rendered source={String(node.props.markdown ?? '')} data-markdown="" />;
  return node.props.typography === false ? <Box {...bp}>{body}</Box> : <Typography {...bp}>{body}</Typography>;
}

const css = (v: unknown, d: string) => (typeof v === 'number' ? `${v}px` : typeof v === 'string' ? v : d);

export function MarkdownEditorAdapter({ node, contract }: AdapterProps) {
  const mode = (node.props.mode as string | undefined) ?? 'split';
  const height = css(node.props.height, '320px');
  const [doc, setDoc] = useState<string>(String(node.props.value ?? ''));
  const source = mode === 'preview' ? String(node.props.value ?? '') : doc;
  const shown = useDeferredValue(source);
  return (
    <Input.Wrapper {...wrapperProps(node, contract)}>
      <SimpleGrid cols={mode === 'split' ? 2 : 1} spacing="sm">
        {mode !== 'preview' && (
          <CmEditor
            node={node}
            opts={cmOptions(node, { language: 'markdown', lineNumbers: false, wrap: true })}
            onDoc={setDoc}
            style={{ height }}
          />
        )}
        {mode !== 'edit' && (
          <Typography>
            <Rendered
              source={shown}
              data-markdown-preview=""
              style={{
                height,
                overflow: 'auto',
                padding: 'var(--mantine-spacing-xs) var(--mantine-spacing-sm)',
                border: '1px solid var(--mantine-color-default-border)',
                borderRadius: 'var(--mantine-radius-sm)',
              }}
            />
          </Typography>
        )}
      </SimpleGrid>
    </Input.Wrapper>
  );
}
