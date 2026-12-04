import { useEffect, useRef, useState } from 'react';
import { backend, callLog, calls, type Memory } from './backend';
import { useCallLog, useMutation } from './hooks';

const COUNT = 50;

function formatBytes(bytes: number): string {
  return `${(bytes / 1024 ** 3).toFixed(1)} GiB`;
}

export function App() {
  const [name, setName] = useState('world');
  const [greeting, setGreeting] = useState('');
  const [items, setItems] = useState<number[]>([]);
  const [progress, setProgress] = useState(0);
  const [streaming, setStreaming] = useState(false);
  const [memory, setMemory] = useState<Memory | null>(null);
  const [error, setError] = useState('');
  const log = useCallLog(callLog);
  const cancelRequested = useRef(false);

  async function greet(who: string): Promise<string> {
    const text = await calls.call<string>('greet', { name: who });
    setGreeting(text);
    return text;
  }

  async function count(n: number): Promise<number[]> {
    cancelRequested.current = false;
    setStreaming(true);
    setItems([]);
    setProgress(0);
    const received: number[] = [];
    try {
      for await (const value of calls.stream<number>('count', { n })) {
        // Leaving the loop closes the stream; Python sees ctx.cancelled.
        if (cancelRequested.current) break;
        received.push(value);
        setItems([...received]);
        setProgress(received.length);
      }
    } finally {
      setStreaming(false);
    }
    return received;
  }

  async function loadMemory(): Promise<Memory> {
    const info = await calls.call<Memory>('memory');
    setMemory(info);
    return info;
  }

  const greeting_ = useMutation(greet);

  function report(err: unknown) {
    const e = err as { code?: string; message?: string };
    setError(`${e.code ?? 'Error'}: ${e.message ?? String(err)}`);
  }

  // Load memory once on start. In test mode, also exercise every feature and
  // tell the Python test what happened.
  const started = useRef(false);
  useEffect(() => {
    if (started.current) return; // StrictMode runs effects twice in dev
    started.current = true;
    (async () => {
      await backend.ready();
      const mem = await loadMemory();
      if (typeof NL_REACT_SELFTEST !== 'undefined' && NL_REACT_SELFTEST) {
        const text = await greet('React');
        const values = await count(COUNT);
        await Neutralino.events.broadcast('reactResult', {
          greeting: text,
          count: values.length,
          sum: values.reduce((a, b) => a + b, 0),
          memoryTotal: mem.total,
        });
      }
    })().catch(async (err: unknown) => {
      report(err);
      if (typeof NL_REACT_SELFTEST !== 'undefined' && NL_REACT_SELFTEST) {
        await Neutralino.events.broadcast('reactResult', { error: String(err) });
      }
    });
  }, []);

  return (
    <main>
      <h1>React + Python</h1>

      <section>
        <h2>Greeting</h2>
        <form
          onSubmit={(e) => {
            e.preventDefault();
            greeting_.run(name).catch(report);
          }}
        >
          <label htmlFor="name">Your name</label>
          <input id="name" value={name} onChange={(e) => setName(e.target.value)} />
          <button type="submit" disabled={greeting_.loading}>Greet from Python</button>
        </form>
        <p role="status" aria-live="polite">{greeting}</p>
      </section>

      <section>
        <h2>Stream</h2>
        <div className="row">
          <button type="button" disabled={streaming} onClick={() => count(COUNT).catch(report)}>
            Stream 0..{COUNT - 1}
          </button>
          <button
            type="button"
            disabled={!streaming}
            onClick={() => {
              cancelRequested.current = true;
            }}
          >
            Cancel
          </button>
        </div>
        <progress max={COUNT} value={progress} />
        <p>{items.length ? items.join(' ') : 'Nothing streamed yet.'}</p>
      </section>

      <section>
        <h2>System memory</h2>
        {memory ? (
          <p>
            {formatBytes(memory.available)} available of {formatBytes(memory.total)}
          </p>
        ) : (
          <p>Loading…</p>
        )}
        <button type="button" onClick={() => loadMemory().catch(report)}>
          Refresh
        </button>
      </section>

      <section>
        <h2>Call log</h2>
        <ul>
          {log.slice(-6).map((r) => (
            <li key={r.id}>
              {r.method} {r.status}
              {r.ms !== undefined && ` ${r.ms} ms`}
              {r.code && ` ${r.code}`}
            </li>
          ))}
        </ul>
      </section>

      {error && <p className="error">{error}</p>}
    </main>
  );
}
