// StreamingText and StreamingMarkdown (F02C): text held in Python, read over the
// `ui_internal.text_stream` RPC stream (./streaming/client.ts). New text is put
// into the DOM once per animation frame without re-rendering what is there: a
// text node for StreamingText, settled blocks plus a re-rendered tail for
// StreamingMarkdown (./streaming/markdown.ts). After `finish` StreamingMarkdown
// shows `renderMarkdown(source)`, exactly what `ui.Markdown` shows. Lazy chunk.
import { useEffect, useRef, useState, type ReactNode, type RefObject } from 'react';
import { ActionIcon, Box, Text, Tooltip, Typography } from '@mantine/core';
import { useSession, type AdapterProps } from '../runtime/node';
import { TextStreamClient, type FinishInfo, type Frame, type StreamState } from './streaming/client';
import { MarkdownBinding, MarkdownDom } from './streaming/markdown';
import { nearBottom } from './streaming/scroll';
import { renderMarkdown } from './markdown';
import { onLinkClick, sanitizeHtml } from './sanitize';

const css = (v: unknown) => (typeof v === 'number' ? `${v}px` : typeof v === 'string' && v ? v : undefined);
/** One text node grows up to this many UTF-16 units, then a new one starts. */
const TEXT_NODE_UNITS = 64 * 1024;

interface Binding {
  /** Apply a frame to the DOM; returns nothing. */
  apply: (f: Frame) => void;
  /** The whole source so far (copy button). */
  source: () => string;
}

/** Scroll container, follow logic, copy button and status line shared by both adapters. */
function useStream(
  id: string,
  follow: boolean,
  scroller: RefObject<HTMLDivElement | null>,
  bind: () => Binding,
  /** A change re-reads the stream from 0 into a fresh DOM: the host element was replaced,
   * or Python's reset() announced a new epoch (`textEpoch`, a patch-only prop), which an
   * ended stream would otherwise never see. */
  restartKey: unknown = null,
) {
  const s = useSession();
  const [finish, setFinish] = useState<FinishInfo | null>(null);
  const [state, setState] = useState<StreamState>('closed');
  const following = useRef(true);
  const bindingRef = useRef<Binding | null>(null);
  const followRef = useRef(follow);
  followRef.current = follow;

  useEffect(() => {
    // A host without a backend (Designer canvas): no stream, the view stays empty.
    const backend = s.backend;
    if (!backend) return;
    const binding = bind();
    bindingRef.current = binding;
    const client = new TextStreamClient({
      id,
      backend: backend as never,
      generation: () => s.generation,
      onState: setState,
      apply: (f) => {
        binding.apply(f);
        if (f.reset) setFinish(null);
        if (f.finish) setFinish(f.finish);
        const el = scroller.current;
        if (el && followRef.current && following.current) el.scrollTop = el.scrollHeight;
      },
    });
    client.start();
    return () => {
      client.dispose();
      bindingRef.current = null;
    };
    // one stream per node (and per host element)
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [s, id, restartKey]);

  const onScroll = () => {
    const el = scroller.current;
    if (el) following.current = nearBottom(el.scrollTop, el.clientHeight, el.scrollHeight);
  };
  const status = finish ? finish.status : 'streaming';
  return { finish, state, status, onScroll, source: () => bindingRef.current?.source() ?? '' };
}

function StreamBox({
  id,
  height,
  copyable,
  scroller,
  onScroll,
  state,
  status,
  finish,
  source,
  children,
}: {
  id: string;
  height: string | undefined;
  copyable: boolean;
  scroller: RefObject<HTMLDivElement | null>;
  onScroll: () => void;
  state: StreamState;
  status: string;
  finish: FinishInfo | null;
  source: () => string;
  children: ReactNode;
}) {
  return (
    <Box data-ui-id={id} data-stream-state={state} data-stream-status={status} pos="relative">
      <div
        ref={scroller}
        onScroll={onScroll}
        data-stream-scroll=""
        style={{ height, overflowY: height ? 'auto' : undefined, userSelect: 'text' }}
      >
        {children}
      </div>
      {copyable && (
        <Box pos="absolute" top={4} right={4}>
          <Tooltip label="Copy" withArrow position="left">
            <ActionIcon
              variant="subtle"
              color="gray"
              size="sm"
              aria-label="Copy"
              data-stream-copy=""
              onClick={() => void navigator.clipboard?.writeText(source()).catch(() => undefined)}
            >
              ⧉
            </ActionIcon>
          </Tooltip>
        </Box>
      )}
      {finish?.status === 'failed' && (
        <Text c="red" size="sm" role="alert" data-stream-error="">
          {finish.message || 'The stream failed.'}
        </Text>
      )}
    </Box>
  );
}

export function StreamingTextAdapter({ node }: AdapterProps) {
  const p = node.props;
  const scroller = useRef<HTMLDivElement>(null);
  const pre = useRef<HTMLPreElement>(null);
  const st = useStream(node.id, p.follow !== false, scroller, () => {
    let text = '';
    let last: CharacterData | null = null; // the growing text node
    return {
      source: () => text,
      apply: (f) => {
        const el = pre.current;
        if (!el) return;
        if (f.reset) {
          el.replaceChildren();
          text = '';
          last = null;
        }
        if (!f.text) return;
        text += f.text;
        if (last && last.length < TEXT_NODE_UNITS) last.appendData(f.text);
        else el.append((last = el.ownerDocument.createTextNode(f.text)));
      },
    };
  }, String(p.textEpoch ?? 0));
  const wrap = p.wrap !== false;
  return (
    <StreamBox id={node.id} height={css(p.height)} copyable={p.copyable !== false} scroller={scroller} {...st}>
      <pre
        ref={pre}
        data-stream-text=""
        style={{
          margin: 0,
          whiteSpace: wrap ? 'pre-wrap' : 'pre',
          overflowWrap: wrap ? 'anywhere' : undefined,
          fontFamily: p.monospace === true ? 'var(--mantine-font-family-monospace)' : 'inherit',
          fontSize: 'var(--mantine-font-size-sm)',
        }}
      />
    </StreamBox>
  );
}

export function StreamingMarkdownAdapter({ node }: AdapterProps) {
  const p = node.props;
  const scroller = useRef<HTMLDivElement>(null);
  const host = useRef<HTMLDivElement>(null);
  // Typography on/off replaces the host element: the stream is read again into the new one
  const typography = p.typography !== false;
  const st = useStream(node.id, p.follow !== false, scroller, () => {
    // bind() runs in an effect: the host element exists
    const md = new MarkdownBinding(sanitizeHtml, renderMarkdown, new MarkdownDom(host.current!));
    return { source: () => md.source, apply: (f) => md.apply(f) };
  }, `${typography}:${String(p.textEpoch ?? 0)}`);
  const body = <div ref={host} data-markdown="" data-stream-markdown="" onClick={onLinkClick} />;
  return (
    <StreamBox id={node.id} height={css(p.height)} copyable={p.copyable !== false} scroller={scroller} {...st}>
      {typography ? <Typography>{body}</Typography> : body}
    </StreamBox>
  );
}
