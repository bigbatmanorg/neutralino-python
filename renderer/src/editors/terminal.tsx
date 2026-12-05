// Terminal (F02A): xterm.js bound to the terminal byte log in Python over the
// wire format v1 (./terminal/link.ts). Lazy chunk: xterm is not in the base renderer.
//
// Safety: OSC 52 clipboard sequences are claimed and ignored, links are never
// activated, title and bell sequences have no effect outside the component.
import { useEffect, useRef } from 'react';
import { useComputedColorScheme } from '@mantine/core';
import { Terminal, type ITheme } from '@xterm/xterm';
import { FitAddon } from '@xterm/addon-fit';
import { SearchAddon } from '@xterm/addon-search';
import { Unicode11Addon } from '@xterm/addon-unicode11';
import '@xterm/xterm/css/xterm.css';
import { useSession, type AdapterProps } from '../runtime/node';
import type { JSONValue } from '../runtime/store';
import { blockClipboardOsc, TerminalLink } from './terminal/link';
import { runCommand, type CommandTarget } from './terminal/commands';

const DARK: ITheme = {
  background: '#1a1b1e',
  foreground: '#d9dce1',
  cursor: '#d9dce1',
  cursorAccent: '#1a1b1e',
  selectionBackground: '#3b5bdb80',
};
const LIGHT: ITheme = {
  background: '#ffffff',
  foreground: '#1a1b1e',
  cursor: '#1a1b1e',
  cursorAccent: '#ffffff',
  selectionBackground: '#4dabf766',
  black: '#1a1b1e',
  white: '#868e96',
  brightWhite: '#495057',
  yellow: '#b08800',
  brightYellow: '#8f6d00',
};

const num = (v: unknown, d: number, lo: number, hi: number) =>
  typeof v === 'number' && Number.isFinite(v) ? Math.min(hi, Math.max(lo, v)) : d;
const css = (v: unknown, d: string) => (typeof v === 'number' ? `${v}px` : typeof v === 'string' && v ? v : d);

function monoFont() {
  const v = getComputedStyle(document.documentElement).getPropertyValue('--mantine-font-family-monospace').trim();
  return v || 'monospace';
}

export default function TerminalAdapter({ node }: AdapterProps) {
  const s = useSession();
  const id = node.id;
  const p = node.props;
  const host = useRef<HTMLDivElement>(null);
  const termRef = useRef<Terminal | null>(null);
  const linkRef = useRef<TerminalLink | null>(null);
  const refitRef = useRef<() => void>(() => {});
  const scheme = useComputedColorScheme('light');
  const want = p.theme === 'dark' || p.theme === 'light' ? p.theme : scheme;
  const readOnly = p.readOnly === true;

  useEffect(() => {
    const el = host.current!;
    const term = new Terminal({
      allowProposedApi: true,
      scrollback: num(p.scrollback, 10000, 100, 100000),
      fontSize: num(p.fontSize, 13, 6, 72),
      fontFamily: monoFont(),
      cursorBlink: p.cursorBlink !== false,
      disableStdin: readOnly,
      theme: want === 'dark' ? DARK : LIGHT,
      // links are shown as text only: OSC 8 hyperlinks are never activated
      linkHandler: { activate: () => {} },
    });
    const fit = new FitAddon();
    const search = new SearchAddon();
    term.loadAddon(fit);
    term.loadAddon(search);
    term.loadAddon(new Unicode11Addon());
    term.unicode.activeVersion = '11';
    blockClipboardOsc(term.parser);
    term.open(el);
    termRef.current = term;

    // A host without a backend (Designer canvas) shows the terminal unconnected.
    const backend = s.backend;
    if (!backend) {
      el.setAttribute('data-terminal-state', 'offline');
      s.store.refs.set(id, { focus: () => term.focus(), blur: () => term.blur(), el });
      return () => {
        s.store.refs.delete(id);
        termRef.current = null;
        term.dispose();
      };
    }
    const link = new TerminalLink({
      id,
      term,
      backend,
      generation: () => s.generation,
      onState: (st) => el.setAttribute('data-terminal-state', st),
      onExit: (x) => {
        if (x === null) el.removeAttribute('data-terminal-exit');
        else el.setAttribute('data-terminal-exit', x.returncode === null ? x.reason : `${x.reason}:${x.returncode}`);
      },
    });
    link.readOnly = readOnly;
    linkRef.current = link;
    const subs = [term.onData((d) => link.input(d)), term.onResize(({ cols, rows }) => link.resize(cols, rows))];

    const refit = () => {
      if (!el.isConnected || el.clientWidth === 0 || el.clientHeight === 0) return;
      try {
        fit.fit();
      } catch (e) {
        console.error('[neutralino-ui] terminal fit failed', e);
      }
    };
    refitRef.current = refit;
    refit();
    link.resize(term.cols, term.rows);
    const ro = new ResizeObserver(refit);
    ro.observe(el);

    const target: CommandTarget = { term, search, link, clipboard: navigator.clipboard };
    const command = (name: string, data: JSONValue) => runCommand(name, data, target);
    s.store.refs.set(id, { focus: () => term.focus(), blur: () => term.blur(), el, command } as never);
    link.start();
    return () => {
      s.store.refs.delete(id);
      ro.disconnect();
      for (const d of subs) d.dispose();
      link.dispose();
      linkRef.current = null;
      termRef.current = null;
      refitRef.current = () => {};
      term.dispose();
    };
    // one terminal per node; options are applied live by the effect below
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [s, id]);

  useEffect(() => {
    const term = termRef.current;
    if (!term) return;
    term.options.scrollback = num(p.scrollback, 10000, 100, 100000);
    const fontSize = num(p.fontSize, 13, 6, 72);
    if (term.options.fontSize !== fontSize) {
      term.options.fontSize = fontSize;
      refitRef.current(); // cols/rows follow the cell size; onResize sends the new size
    }
    term.options.cursorBlink = p.cursorBlink !== false;
    term.options.disableStdin = readOnly;
    term.options.theme = want === 'dark' ? DARK : LIGHT;
    if (linkRef.current) linkRef.current.readOnly = readOnly;
  }, [p.scrollback, p.fontSize, p.cursorBlink, readOnly, want]);

  return (
    <div
      data-ui-id={id}
      data-terminal-theme={want}
      style={{
        height: css(p.height, '400px'),
        padding: 4,
        borderRadius: 'var(--mantine-radius-sm)',
        border: '1px solid var(--mantine-color-default-border)',
        background: (want === 'dark' ? DARK : LIGHT).background,
        overflow: 'hidden',
        boxSizing: 'border-box',
      }}
    >
      <div ref={host} style={{ width: '100%', height: '100%' }} />
    </div>
  );
}
