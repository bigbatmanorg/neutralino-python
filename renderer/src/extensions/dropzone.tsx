// Dropzone / DropzoneFullScreen (@mantine/dropzone, react-dropzone). Lazy chunk.
// The page sends only metadata (opaque token, name, size, declared type) of
// dropped/chosen files; Python re-validates everything and pulls the content
// of accepted files in bounded chunks with the 'read' command. The page never
// sends or reads local paths. At most MAX_KEPT files stay referenced per
// dropzone; Python 'release's the rest, unmount forgets all.
import { useEffect, useRef } from 'react';
import { RpcError } from '@bridge';
import { Dropzone, DropzoneFullScreen, type FileRejection, type FileWithPath } from '@mantine/dropzone';
import '@mantine/dropzone/styles.css';
import { Slot, baseProps, useSession, type AdapterProps } from '../runtime/node';
import type { JSONValue } from '../runtime/store';

const MAX_KEPT = 64;
const MAX_CHUNK = 1024 * 1024;
const DEFAULT_MAX_SIZE = 10 * 1024 * 1024;
const DEFAULT_MAX_FILES = 10;
const EXT_KEY = 'application/x-neutralino-extension';
let tokenCounter = 0;

/** Python's allowlist -> react-dropzone Accept (MIME keys; extensions under a private key). */
function acceptMap(list: JSONValue | undefined): Record<string, string[]> | undefined {
  if (!Array.isArray(list) || list.length === 0) return undefined;
  const out: Record<string, string[]> = {};
  for (const e of list) {
    if (typeof e !== 'string') continue;
    if (e.startsWith('.')) (out[EXT_KEY] ??= []).push(e);
    else out[e] = [];
  }
  return out;
}

async function base64(blob: Blob): Promise<string> {
  const buf = new Uint8Array(await blob.arrayBuffer());
  let s = '';
  for (let i = 0; i < buf.length; i += 0x8000) s += String.fromCharCode(...buf.subarray(i, i + 0x8000));
  return btoa(s);
}

export default function DropzoneAdapter({ node, contract }: AdapterProps) {
  const s = useSession();
  const id = node.id;
  const p = node.props;
  const files = useRef(new Map<string, File>());
  const openRef = useRef<() => void>(null);
  const rootRef = useRef<HTMLDivElement | null>(null);
  const nodeRef = useRef(node);
  nodeRef.current = node;

  useEffect(() => {
    const kept = files.current;
    s.store.refs.set(id, {
      focus: () => rootRef.current?.focus(),
      el: rootRef.current,
      command: async (name: string, data: JSONValue) => {
        const d = (data ?? {}) as Record<string, JSONValue>;
        if (name === 'open') {
          openRef.current?.();
          return null;
        }
        if (name === 'release') {
          for (const t of Array.isArray(d.tokens) ? d.tokens : []) kept.delete(String(t));
          return null;
        }
        if (name === 'read') {
          const f = kept.get(String(d.token));
          if (!f) throw new RpcError('INVALID_PARAMS', 'file is no longer available in the page');
          const offset = Number(d.offset);
          const length = Number(d.length);
          if (!Number.isSafeInteger(offset) || !Number.isSafeInteger(length) || offset < 0 || length < 1 || length > MAX_CHUNK)
            throw new RpcError('INVALID_PARAMS', 'invalid read range');
          return { size: f.size, data: await base64(f.slice(offset, offset + length)) };
        }
        throw new RpcError('INVALID_PARAMS', `Dropzone has no command ${name}`);
      },
    } as never);
    return () => {
      s.store.refs.delete(id);
      kept.clear();
    };
  }, [s, id]);

  const onDropAny = (accepted: FileWithPath[], rejections: FileRejection[]) => {
    if (!nodeRef.current.events.has('drop')) return; // nobody listens: keep nothing
    const meta: JSONValue[] = [];
    for (const f of accepted) {
      const token = `f${(++tokenCounter).toString(36)}`;
      files.current.set(token, f);
      while (files.current.size > MAX_KEPT) files.current.delete(files.current.keys().next().value as string);
      meta.push({ token, name: f.name, size: f.size, type: f.type || '' });
    }
    const rejected: JSONValue[] = rejections.map((r) => ({
      name: r.file.name,
      size: r.file.size,
      type: r.file.type || '',
      codes: r.errors.map((e) => String(e.code)).slice(0, 8),
    }));
    s.emit(id, 'drop', { value: { files: meta, rejected } });
  };

  const props = baseProps(node, contract, ['accept', 'maxSize', 'maxFiles', 'idle_content', 'accept_content', 'reject_content', 'minHeight']);
  const common = {
    ...props,
    accept: acceptMap(p.accept),
    maxSize: typeof p.maxSize === 'number' ? p.maxSize : DEFAULT_MAX_SIZE,
    maxFiles: typeof p.maxFiles === 'number' ? p.maxFiles : DEFAULT_MAX_FILES,
    openRef,
    onDrop: () => {},
    onDropAny,
  };
  const body = (
    <>
      <Slot node={node} name="children" />
      <Dropzone.Idle>
        <Slot node={node} name="idle_content" />
      </Dropzone.Idle>
      <Dropzone.Accept>
        <Slot node={node} name="accept_content" />
      </Dropzone.Accept>
      <Dropzone.Reject>
        <Slot node={node} name="reject_content" />
      </Dropzone.Reject>
    </>
  );
  if (contract?.renderer.component === 'DropzoneFullScreen') return <DropzoneFullScreen {...common}>{body}</DropzoneFullScreen>;
  const minHeight = p.minHeight as string | number | undefined;
  return (
    <Dropzone {...common} ref={rootRef} mih={minHeight}>
      {body}
    </Dropzone>
  );
}
