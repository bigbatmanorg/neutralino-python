// Page commands of the Terminal component (Python `_command("custom", {name, data})`).
// Framework-free so the dispatch can be tested in Node without a DOM.

type Data = null | boolean | number | string | Data[] | { [k: string]: Data };

export interface CommandTarget {
  term: { clear(): void; reset(): void; focus(): void; getSelection(): string };
  search: {
    findNext(text: string, opts: { caseSensitive: boolean; regex: boolean; wholeWord: boolean }): boolean;
    clearDecorations(): void;
  };
  link: { resetTo(epoch: number): void };
  clipboard: { writeText(text: string): Promise<void> };
}

export async function runCommand(name: string, data: Data, t: CommandTarget): Promise<Data> {
  const d = (data !== null && typeof data === 'object' && !Array.isArray(data) ? data : {}) as Record<string, Data>;
  switch (name) {
    case 'clear':
      t.term.clear();
      return true;
    case 'reset':
      // with the new epoch: reset once, in step with the stream (see TerminalLink.resetTo)
      if (typeof d.epoch === 'number') t.link.resetTo(d.epoch);
      else t.term.reset();
      return true;
    case 'search': {
      const text = typeof data === 'string' ? data : typeof d.text === 'string' ? d.text : '';
      if (!text) {
        t.search.clearDecorations();
        return false;
      }
      return t.search.findNext(text, {
        caseSensitive: d.case_sensitive === true,
        regex: d.regex === true,
        wholeWord: d.whole_word === true,
      });
    }
    case 'focus':
      t.term.focus();
      return true;
    case 'copy_selection': {
      const text = t.term.getSelection();
      if (text) {
        try {
          await t.clipboard.writeText(text);
        } catch (e) {
          console.error('[neutralino-ui] terminal copy failed', (e as Error).message);
        }
      }
      return text;
    }
    default:
      throw new Error(`Terminal has no command ${name}`);
  }
}
