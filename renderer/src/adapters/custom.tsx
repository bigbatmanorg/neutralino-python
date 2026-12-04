// Custom (application-owned) components and HTML content.
import { Component, useCallback, useEffect, useRef, useState, type ReactNode } from 'react';
import { onLinkClick, sanitizeHtml } from '../editors/sanitize';
import { Alert, Box, Loader } from '@mantine/core';
import { registerAdapter, baseProps, useSession, type AdapterProps } from '../runtime/node';
import { getCustom, onCustomRegistered, MAX_EVENT_BYTES, type CommandHandler, type Emit, type JsAdapter, type ReactCustom } from '../runtime/custom';
import type { JSONValue } from '../runtime/store';

type Report = (phase: string, error: unknown) => void;

function message(e: unknown) {
  const m = e instanceof Error ? `${e.name}: ${e.message}` : String(e);
  return m.slice(0, 500);
}

class CustomBoundary extends Component<{ name: string; report: Report; children: ReactNode }, { error: Error | null }> {
  state = { error: null as Error | null };
  static getDerivedStateFromError(error: Error) {
    return { error };
  }
  componentDidCatch(e: Error) {
    this.props.report('render', e);
  }
  render() {
    return this.state.error ? <Failed name={this.props.name} error={this.state.error} /> : this.props.children;
  }
}

function Failed({ name, error }: { name: string; error: unknown }) {
  return (
    <Alert color="red" title={`Custom component ${name} failed`} data-ui-error="" data-ui-custom-failed="">
      {message(error).slice(0, 300)}
    </Alert>
  );
}

function useEntry(name: string) {
  const [entry, setEntry] = useState(() => getCustom(name));
  useEffect(() => {
    if (entry) return;
    const off = onCustomRegistered(() => setEntry(getCustom(name)));
    return () => {
      off();
    };
  }, [entry, name]);
  return entry;
}

type HostProps = { props: Record<string, JSONValue>; emit: Emit; id: string; report: Report };

function JsHost({ name, factory, props, emit, id, report }: HostProps & { name: string; factory: () => JsAdapter }) {
  const el = useRef<HTMLDivElement | null>(null);
  const inst = useRef<JsAdapter | null>(null);
  const [failed, setFailed] = useState<unknown>(null);
  const s = useSession();
  useEffect(() => {
    let a: JsAdapter;
    try {
      a = factory();
      if (!a || typeof a.mount !== 'function') throw new TypeError('the factory must return an object with mount()');
      a.mount(el.current!, props, emit);
    } catch (e) {
      report('mount', e);
      setFailed(e);
      return;
    }
    inst.current = a;
    s.store.refs.set(id, {
      el: el.current,
      command: async (n: string, d: JSONValue) => {
        if (!a.command) throw new Error('component has no command()');
        try {
          return await a.command(n, d);
        } catch (e) {
          report('command', e);
          throw e;
        }
      },
    } as never);
    return () => {
      s.store.refs.delete(id);
      inst.current = null;
      try {
        a.dispose?.();
      } catch (e) {
        report('dispose', e);
      }
      el.current?.replaceChildren();
    };
    // mount once per instance; updates go through update()
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [factory]);
  const first = useRef(true);
  useEffect(() => {
    if (first.current) {
      first.current = false;
      return;
    }
    try {
      inst.current?.update?.(props);
    } catch (e) {
      report('update', e);
    }
  }, [props]);
  if (failed) return <Failed name={name} error={failed} />;
  return <div ref={el} data-ui-custom-host="" />;
}

function ReactHost({ component: C, props, emit, id, report }: HostProps & { component: ReactCustom }) {
  const s = useSession();
  const handler = useRef<CommandHandler | null>(null);
  const onCommand = useCallback((h: CommandHandler | null) => {
    handler.current = typeof h === 'function' ? h : null;
  }, []);
  useEffect(() => {
    s.store.refs.set(id, {
      command: async (n: string, d: JSONValue) => {
        if (!handler.current) throw new Error('component has no command handler (onCommand)');
        try {
          return await handler.current(n, d);
        } catch (e) {
          report('command', e);
          throw e;
        }
      },
    } as never);
    return () => {
      s.store.refs.delete(id);
    };
  }, [s, id, report]);
  return <C props={props} emit={emit} onCommand={onCommand} />;
}

const EVENT_NAME = /^[a-z][a-z0-9_]{0,63}$/;
const utf8 = new TextEncoder();

registerAdapter('custom', ({ node, contract }: AdapterProps) => {
  const s = useSession();
  const name = String(node.props.component ?? '');
  const entry = useEntry(name);
  const [late, setLate] = useState(false);
  const report = useCallback<Report>(
    (phase, error) => {
      console.error(`[neutralino-ui] custom component ${name} failed (${phase})`, error);
      s.report(node.id, 'error', { phase, message: message(error) });
    },
    [s, node.id, name],
  );
  useEffect(() => {
    if (entry) return;
    const t = setTimeout(() => {
      setLate(true);
      report('register', new Error(`custom component "${name}" is not registered (did add_js_module load it?)`));
    }, 10000);
    return () => clearTimeout(t);
  }, [entry, name, report]);
  const props = (node.props.props ?? {}) as Record<string, JSONValue>;
  const emit = useCallback<Emit>(
    (ev, data = null) => {
      if (typeof ev !== 'string' || !EVENT_NAME.test(ev)) throw new TypeError('event names are lowercase identifiers');
      const text = JSON.stringify(data);
      if (text === undefined) throw new TypeError('event data must be JSON');
      const size = utf8.encode(text).length;
      if (size > MAX_EVENT_BYTES) throw new RangeError(`event data is ${size} bytes (limit ${MAX_EVENT_BYTES})`);
      s.emit(node.id, 'event', { name: ev, data: JSON.parse(text) as JSONValue });
    },
    [s, node.id],
  );
  const box = baseProps(node, contract, ['component', 'props']);
  if (!entry)
    return late ? (
      <Alert color="orange" data-ui-error="">Custom component "{name}" is not registered (did add_js_module load it?)</Alert>
    ) : (
      <Loader size="xs" />
    );
  return (
    <Box {...box}>
      <CustomBoundary name={name} report={report}>
        {entry.kind === 'react' ? (
          <ReactHost component={entry.component} props={props} emit={emit} id={node.id} report={report} />
        ) : (
          <JsHost name={name} factory={entry.factory} props={props} emit={emit} id={node.id} report={report} />
        )}
      </CustomBoundary>
    </Box>
  );
});

// Trusted HTML is the developer's own markup (inline handlers and scripts
// still cannot run: the page CSP allows only local script files). Untrusted
// HTML gets the Markdown/editor sanitizer (no forms, inputs or styles; links
// limited to http(s)/mailto/#) and its links open in the system browser, so
// a click never navigates the app window away.
registerAdapter('html', ({ node, contract }: AdapterProps) => {
  const raw = String(node.props.html ?? '');
  const box = baseProps(node, contract, ['html', 'trusted']);
  if (node.props.trusted === true) return <Box {...box} dangerouslySetInnerHTML={{ __html: raw }} />;
  return <Box {...box} onClick={onLinkClick} dangerouslySetInnerHTML={{ __html: sanitizeHtml(raw) }} />;
});
