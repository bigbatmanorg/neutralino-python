import { useEffect, useRef, useState } from 'react';
import { RpcError } from './bridge/python-bridge.mjs';
import { backend } from './backend.js';

const report = (kind, data) => backend.invoke('report', { kind, data }).catch(() => {});
const codeOf = (e) => (e instanceof RpcError ? e.code : String(e));

function rectOf(el) {
  const r = el.getBoundingClientRect();
  return { x: Math.round(r.left + r.width / 2), y: Math.round(r.top + r.height / 2) };
}

export default function App() {
  const [greeting, setGreeting] = useState('…');
  const [items, setItems] = useState([]);
  const [streamState, setStreamState] = useState('idle');
  const [job, setJob] = useState({ state: 'idle', current: 0, total: 0 });
  const stopStream = useRef(false);
  const jobAbort = useRef(null);
  const buttons = { start: useRef(), stop: useRef(), run: useRef(), cancel: useRef() };

  useEffect(() => {
    let alive = true;
    backend.invoke('greet', { name: 'React' })
      .then((text) => { if (alive) { setGreeting(text); report('greeted', { text }); } })
      .catch((e) => report('greet-error', { code: codeOf(e) }));
    const layout = Object.fromEntries(Object.entries(buttons).map(([k, ref]) => [k, rectOf(ref.current)]));
    report('layout', layout);
    return () => { alive = false; };
  }, []);

  async function startStream() {
    stopStream.current = false;
    setItems([]);
    setStreamState('streaming');
    let received = 0;
    const it = backend.stream('numbers', { n: 1000, delay_ms: 40 });
    try {
      for await (const value of it) {
        received += 1;
        setItems((xs) => [...xs.slice(-11), value]);
        if (stopStream.current) break; // leaving the loop cancels the Python generator
      }
      if (stopStream.current) {
        setStreamState(`stopped after ${received}`);
        let code = 'resolved';
        try { await it.result; } catch (e) { code = codeOf(e); }
        report('stream-ended', { received, stopped: true, result: code });
      } else {
        const result = await it.result;
        setStreamState(`done: ${received}`);
        report('stream-ended', { received, stopped: false, result });
      }
    } catch (e) {
      setStreamState(`error ${codeOf(e)}`);
      report('stream-ended', { received, error: codeOf(e) });
    }
  }

  async function runJob() {
    const ctrl = new AbortController();
    jobAbort.current = ctrl;
    setJob({ state: 'running', current: 0, total: 0 });
    let lastProgress = null;
    try {
      const out = await backend.invoke('crunch', { steps: 400 }, {
        signal: ctrl.signal,
        timeoutMs: 60000,
        onProgress: (p) => { lastProgress = p; setJob({ state: 'running', current: p.current ?? 0, total: p.total ?? 0 }); },
      });
      setJob({ state: `done ${out}`, current: 400, total: 400 });
      report('job-ended', { result: out, progress: lastProgress });
    } catch (e) {
      setJob((j) => ({ ...j, state: `cancelled (${codeOf(e)})` }));
      report('job-ended', { error: codeOf(e), progress: lastProgress });
    }
  }

  return (
    <main>
      <h1>React + Python bridge</h1>
      <section>
        <h2>Call</h2>
        <p data-testid="greeting">{greeting}</p>
      </section>
      <section>
        <h2>Stream</h2>
        <div className="row">
          <button ref={buttons.start} onClick={startStream}>Start stream</button>
          <button ref={buttons.stop} onClick={() => { stopStream.current = true; }}>Stop stream</button>
        </div>
        <p>State: {streamState}</p>
        <p className="items">{items.join(' ')}</p>
      </section>
      <section>
        <h2>Long job with progress</h2>
        <div className="row">
          <button ref={buttons.run} onClick={runJob}>Run job</button>
          <button ref={buttons.cancel} onClick={() => jobAbort.current?.abort()}>Cancel job</button>
        </div>
        <progress max={job.total || 1} value={job.current} />
        <p>Job: {job.state} {job.total ? `${job.current}/${job.total}` : ''}</p>
      </section>
    </main>
  );
}
