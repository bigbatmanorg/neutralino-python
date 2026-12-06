// Contract-driven adapters for the input and button families: the generic
// draft/commit `field` adapter plus the composites that need their own state
// (file input/button, copy button, pills input, combobox, icon buttons).
import { useEffect, useRef, useState, type ComponentType, type ReactNode } from 'react';
import * as Core from '@mantine/core';
import { NamedIcon } from '../runtime/icons';
import { registerAdapter, baseProps, eventProps, extract, textChild, useSession, Slot, type AdapterProps } from '../runtime/node';
import type { NodeState } from '../runtime/store';
import type { JSONValue } from '../runtime/store';
import type { RenderHost } from '../runtime/host';
import type { ContractEntry } from '../contracts-types';
import { mantine } from './basic';
import { enterBelongsToDropdown } from './enter';

type Obj = Record<string, unknown>;
/** Icon props use the shared offline registry (lazy chunk; unknown names show a placeholder). */
export function renderIcon(name: unknown, size = 16): ReactNode {
  if (typeof name !== 'string' || !name) return undefined;
  return <NamedIcon name={name} size={size} />;
}

// ----------------------------------------------------------------- helpers
const isObj = (v: unknown): v is Obj => typeof v === 'object' && v !== null && !Array.isArray(v);

/** Flat options with `group` -> Mantine grouped data (order preserved). */
export function groupOptions(data: unknown): unknown {
  if (!Array.isArray(data) || !data.some((o) => isObj(o) && typeof o.group === 'string')) return data;
  const out: unknown[] = [];
  const idx = new Map<string, { group: string; items: unknown[] }>();
  for (const o of data) {
    if (!isObj(o) || typeof o.group !== 'string') {
      out.push(o);
      continue;
    }
    let g = idx.get(o.group);
    if (!g) {
      g = { group: o.group, items: [] };
      idx.set(o.group, g);
      out.push(g);
    }
    const { group: _g, ...rest } = o;
    void _g;
    g.items.push(rest);
  }
  return out;
}

function inGroup(s: RenderHost, node: NodeState, groups: string[]): boolean {
  let p = node.parent;
  while (p) {
    const n = s.store.get(p);
    if (!n) return false;
    if (groups.includes(n.type)) return true;
    p = n.parent;
  }
  return false;
}

const finite = (v: unknown): v is number => typeof v === 'number' && Number.isFinite(v);

/** React callback args -> committed wire value; `undefined` = intermediate state, do not commit. */
function pick(kind: string | undefined, args: unknown[], local: unknown): JSONValue | undefined {
  const a0 = args[0];
  switch (kind) {
    case 'number_or_null':
      if (a0 === '' || a0 === null || a0 === undefined) return null;
      return finite(a0) ? a0 : undefined;
    case 'toggle':
      return !local;
    case 'arg1':
      return typeof args[1] === 'string' ? args[1] : '';
    case 'mentions':
      return isObj(a0) && typeof a0.value === 'string' ? a0.value : '';
    default:
      return extract(kind, args);
  }
}

function emptyFor(node: NodeState, contract: ContractEntry | undefined): unknown {
  const e = contract?.renderer.empty;
  const min = finite(node.props.min) ? node.props.min : 0;
  const max = finite(node.props.max) ? node.props.max : 100;
  if (e === 'min') return min;
  if (e === 'range') return [min, max];
  if (e === 'multi') return node.props.multiple === true || (node.props.mode !== undefined && node.props.mode !== 'single') ? [] : null;
  return e;
}

/** Draft/commit state shared by the value adapters. */
function useField(node: NodeState, contract: ContractEntry | undefined) {
  const s = useSession();
  const vp = contract?.value?.prop ?? 'value';
  const empty = emptyFor(node, contract);
  const committed = (node.props[vp] ?? null) as unknown;
  const draft = s.store.drafts.get(node.id);
  const [local, setLocal] = useState<unknown>(draft ? draft.value : committed);
  const ref = useRef<HTMLElement | null>(null);
  useEffect(() => {
    // Python replaced the value (new vrev) or the draft was dropped: show it.
    if (!s.store.drafts.get(node.id)) setLocal(committed);
  }, [node.vrev, committed, s.store, node.id]);
  useEffect(() => {
    // Mirror the display default of an untouched required value so form
    // snapshots carry a typed value (Python keeps its own value until a commit).
    if (contract?.renderer.mirror === true && node.props[vp] === undefined && empty !== undefined && empty !== null)
      s.store.commitLocal(node.id, vp, empty as JSONValue);
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, []);
  useEffect(() => {
    s.store.refs.set(node.id, {
      focus: () => ref.current?.focus(),
      blur: () => ref.current?.blur(),
      select: () => (ref.current as HTMLInputElement | null)?.select?.(),
      el: ref.current,
      reset: () => setLocal(s.store.get(node.id)?.props[vp] ?? null),
    });
    return () => {
      s.store.refs.delete(node.id);
    };
  }, [s.store, node.id, vp]);
  const shown = local === null || local === undefined ? (empty ?? null) : local;
  return { s, vp, local, setLocal, shown, ref, empty };
}

function useDebouncedEmit(s: RenderHost, id: string, name: string, ms: number) {
  const t = useRef<number | undefined>(undefined);
  useEffect(() => () => window.clearTimeout(t.current), []);
  return (payload: Record<string, JSONValue>) => {
    window.clearTimeout(t.current);
    t.current = window.setTimeout(() => s.emit(id, name, payload), ms);
  };
}

const GROUPS = ['CheckboxGroup', 'RadioGroup', 'SwitchGroup', 'ChipGroup'];
const TOOLBARS = ['Toolbar', 'ToolbarGroup', 'ToolbarToggleGroup'];

// ------------------------------------------------------------------- field
registerAdapter('field', ({ node, contract }: AdapterProps) => {
  const { s, vp, local, setLocal, shown, ref } = useField(node, contract);
  const r = contract?.renderer ?? ({} as NonNullable<typeof contract>['renderer']);
  const C = mantine(r.component);
  const grouped = r.group_member === true ? inGroup(s, node, GROUPS) : false;
  const valueKey = (r.react_value as string | undefined) ?? vp;
  const changeKey = (r.react_change as string | undefined) ?? 'onChange';
  const endKey = r.end as string | undefined;
  const sync = contract?.value?.sync ?? 'change';
  const debounce = typeof node.props.debounce === 'number' ? node.props.debounce : 300;
  const extra = r.extra as string | undefined;
  const searchEmit = useDebouncedEmit(s, node.id, 'search', typeof node.props.searchDebounce === 'number' ? node.props.searchDebounce : 250);
  const skip = [vp, 'debounce', 'searchDebounce', 'clientFilter', 'data', 'triggers'];
  if (grouped) skip.push('checked');
  const props = baseProps(node, contract, skip) as Obj;
  Object.assign(props, eventProps(s, node, contract, ['change', 'blur', 'focus', 'enter', 'search', 'change_end']));
  if (node.props.data !== undefined) props.data = r.grouped === true ? groupOptions(node.props.data) : node.props.data;
  if (node.props.clientFilter === false) props.filter = ({ options }: { options: unknown }) => options;
  if (r.static) Object.assign(props, r.static as Obj);
  if (node.events.has('search')) props.onSearchChange = (q: string) => searchEmit({ value: q });

  const edit = (v: JSONValue) => s.edit(node.id, v, endKey ? 'blur' : sync, debounce);
  const onChange = (...args: unknown[]) => {
    const v = pick(r.extract, args, local);
    if (v === undefined) {
      setLocal(args[0]); // intermediate text (e.g. "-" in a number field): show, do not commit
      return;
    }
    setLocal(v);
    edit(v);
  };
  const onEnd = (...args: unknown[]) => {
    const v = pick(r.extract, args, local);
    if (v === undefined) return;
    setLocal(v);
    s.edit(node.id, v, 'blur', 0);
    s.commitNow(node.id);
    if (node.events.has('change_end')) s.emit(node.id, 'change_end', { value: v });
  };

  let kids: ReactNode;
  if (extra === 'mentions') {
    const M = (Core as unknown as Record<string, ComponentType<Obj>>).Mention!;
    const triggers = (node.props.triggers as Obj[] | undefined) ?? [];
    const searching = node.events.has('search');
    kids = triggers.map((t, i) => (
      <M
        key={`${String(t.trigger)}${i}`}
        trigger={t.trigger as string}
        data={
          searching
            ? async (q: string) => {
                searchEmit({ value: { trigger: t.trigger as string, query: q } });
                return (t.data as unknown[]) ?? [];
              }
            : ((t.data as unknown[]) ?? [])
        }
      />
    ));
  } else if (contract?.children) kids = <Slot node={node} name="children" />;
  else kids = textChild(node, contract);

  if (extra === 'search_input') {
    const text = typeof shown === 'string' ? shown : '';
    props.type = 'search';
    props.leftSection = props.leftSection ?? <NamedIcon name="search" size={16} />;
    if (node.props.clearable !== false && text)
      props.rightSection = (
        <Core.CloseButton
          size="sm"
          aria-label="Clear search"
          data-ui-search-clear=""
          onMouseDown={(e: { preventDefault(): void }) => e.preventDefault()}
          onClick={() => {
            setLocal('');
            edit('');
            s.commitNow(node.id);
          }}
        />
      );
    delete props.clearable;
  }

  if (grouped) return <C {...props}>{kids}</C>;

  let value: unknown = shown;
  // Self-managing DOM controls (MaskInput) are uncontrolled: Python updates remount them.
  const remount = r.remount === true;
  if (remount) value = String(node.props[vp] ?? '');
  if (extra === 'tree' && value === null && node.props.mode !== undefined && node.props.mode !== 'single') value = [];
  const handlers: Obj = {
    onBlur: () => {
      s.commitNow(node.id);
      if (node.events.has('blur')) s.emit(node.id, 'blur');
    },
    onFocus: node.events.has('focus') ? () => s.emit(node.id, 'focus') : undefined,
    onKeyDown: (e: KeyboardEvent) => {
      if (e.key === 'Enter') {
        s.commitNow(node.id);
        // Enter in an open dropdown picks an option; it is not the field's `enter`.
        if (node.events.has('enter') && !enterBelongsToDropdown(e.target)) s.emit(node.id, 'enter');
      } else if (e.key === 'Escape' && extra === 'search_input') {
        setLocal('');
        edit('');
        s.commitNow(node.id);
      }
    },
  };
  if (r.wrap === true) delete props['data-ui-id']; // provider-only component: the wrapper carries the id
  const el = (
    <C
      key={remount ? node.vrev : undefined}
      {...props}
      {...(r.wrap === true ? {} : { ...handlers, ref: ref as never })}
      {...{ [valueKey]: value, [changeKey]: onChange, ...(endKey ? { [endKey]: onEnd } : {}) }}
    >
      {kids}
    </C>
  );
  if (r.wrap === true)
    return (
      <div data-ui-id={node.id} ref={ref as never}>
        {el}
      </div>
    );
  if (r.toolbar === true && !inGroup(s, node, TOOLBARS)) {
    const T = mantine('Toolbar');
    return <T aria-label={(node.props['aria-label'] as string | undefined) ?? 'Toolbar'}>{el}</T>;
  }
  return el;
});

// -------------------------------------------------------------- icon button
registerAdapter('icon_button', ({ node, contract }: AdapterProps) => {
  const s = useSession();
  const C = mantine(contract?.renderer.component);
  const props = baseProps(node, contract, ['icon']) as Obj;
  Object.assign(props, eventProps(s, node, contract));
  return (
    <C {...props}>
      {renderIcon(node.props.icon, 18)}
      {contract?.children ? <Slot node={node} name="children" /> : null}
    </C>
  );
});

// --------------------------------------------------------------- copy button
async function writeClipboard(text: string): Promise<boolean> {
  try {
    await navigator.clipboard.writeText(text);
    return true;
  } catch {
    const ta = document.createElement('textarea');
    ta.value = text;
    ta.setAttribute('readonly', '');
    ta.style.position = 'fixed';
    ta.style.opacity = '0';
    document.body.appendChild(ta);
    ta.select();
    try {
      return document.execCommand('copy');
    } catch {
      return false;
    } finally {
      ta.remove();
    }
  }
}

registerAdapter('copy_button', ({ node, contract }: AdapterProps) => {
  const s = useSession();
  const [copied, setCopied] = useState(false);
  const t = useRef<number | undefined>(undefined);
  useEffect(() => () => window.clearTimeout(t.current), []);
  const props = baseProps(node, contract, ['value', 'label', 'copiedLabel', 'timeout']) as Obj;
  const timeout = typeof node.props.timeout === 'number' ? node.props.timeout : 1500;
  const label = (node.props.label as string | undefined) ?? 'Copy';
  const copiedLabel = (node.props.copiedLabel as string | undefined) ?? 'Copied';
  return (
    <Core.Button
      {...props}
      data-copied={copied || undefined}
      color={copied ? 'teal' : (node.props.color as string | undefined)}
      onClick={() => {
        void writeClipboard(String(node.props.value ?? '')).then((ok) => {
          if (!ok) return;
          setCopied(true);
          window.clearTimeout(t.current);
          t.current = window.setTimeout(() => setCopied(false), timeout);
          if (node.events.has('copy')) s.emit(node.id, 'copy');
        });
      }}
    >
      {copied ? copiedLabel : label}
    </Core.Button>
  );
});

// ------------------------------------------------------------- file widgets
const meta = (f: File) => ({ name: f.name, size: f.size, type: f.type });

registerAdapter('file_input', ({ node, contract }: AdapterProps) => {
  const s = useSession();
  const multiple = node.props.multiple === true;
  const [files, setFiles] = useState<File[]>([]);
  const committed = node.props.value;
  useEffect(() => {
    // Python can only clear the selection; real files come from the user.
    if (!s.store.drafts.get(node.id) && (!Array.isArray(committed) || committed.length === 0)) setFiles([]);
  }, [node.vrev, committed, s.store, node.id]);
  useEffect(() => {
    s.store.refs.set(node.id, { reset: () => setFiles([]) });
    return () => {
      s.store.refs.delete(node.id);
    };
  }, [s.store, node.id]);
  useEffect(() => {
    if (node.props.value === undefined) s.store.commitLocal(node.id, 'value', []);
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, []);
  const props = baseProps(node, contract, ['value']) as Obj;
  Object.assign(props, eventProps(s, node, contract, ['change']));
  const C = Core.FileInput as unknown as ComponentType<Obj>;
  return (
    <C
      {...props}
      value={multiple ? files : (files[0] ?? null)}
      onChange={(p: File | File[] | null) => {
        const arr = p === null ? [] : Array.isArray(p) ? p : [p];
        setFiles(arr);
        s.edit(node.id, arr.map(meta), 'change', 0);
      }}
    />
  );
});

registerAdapter('file_button', ({ node, contract }: AdapterProps) => {
  const s = useSession();
  const props = baseProps(node, contract, ['label', 'accept', 'multiple', 'disabled', 'name']) as Obj;
  const B = Core.Button as unknown as ComponentType<Obj>;
  const FB = Core.FileButton as unknown as ComponentType<Obj>;
  const multiple = node.props.multiple === true;
  return (
    <FB
      multiple={multiple}
      accept={node.props.accept as string | undefined}
      disabled={node.props.disabled === true}
      onChange={(p: File | File[] | null) => {
        const arr = p === null ? [] : Array.isArray(p) ? p : [p];
        if (arr.length) s.emit(node.id, 'select', { value: arr.map(meta) });
      }}
    >
      {(fp: Obj) => (
        <B {...props} {...fp} disabled={node.props.disabled === true}>
          {String(node.props.label ?? 'Choose file')}
        </B>
      )}
    </FB>
  );
});

// -------------------------------------------------------------- pills input
registerAdapter('pills_input', ({ node, contract }: AdapterProps) => {
  const { s, local, setLocal, ref } = useField(node, contract);
  const [text, setText] = useState('');
  const values = Array.isArray(local) ? (local as string[]) : [];
  const max = typeof node.props.maxValues === 'number' ? node.props.maxValues : Infinity;
  const commit = (next: string[]) => {
    setLocal(next);
    s.edit(node.id, next, 'change', 0);
  };
  const add = (raw: string) => {
    const v = raw.trim();
    setText('');
    if (!v || values.length >= max) return;
    if (node.props.allowDuplicates !== true && values.includes(v)) return;
    commit([...values, v]);
  };
  const props = baseProps(node, contract, ['value', 'data', 'placeholder', 'maxValues', 'allowDuplicates']) as Obj;
  Object.assign(props, eventProps(s, node, contract, ['change']));
  const P = Core.PillsInput as unknown as ComponentType<Obj> & { Field: ComponentType<Obj> };
  const listId = `${node.id}-suggest`;
  const suggestions = (node.props.data as string[] | undefined) ?? [];
  return (
    <P {...props}>
      <Core.Pill.Group>
        {values.map((v) => (
          <Core.Pill key={v} withRemoveButton disabled={node.props.disabled === true} onRemove={() => commit(values.filter((x) => x !== v))}>
            {v}
          </Core.Pill>
        ))}
        <P.Field
          ref={ref as never}
          value={text}
          list={suggestions.length ? listId : undefined}
          placeholder={values.length ? undefined : (node.props.placeholder as string | undefined)}
          onChange={(e: { currentTarget: { value: string } }) => {
            const v = e.currentTarget.value;
            if (v.endsWith(',')) add(v.slice(0, -1));
            else setText(v);
          }}
          onKeyDown={(e: KeyboardEvent) => {
            if (e.key === 'Enter') {
              e.preventDefault();
              add(text);
              s.commitNow(node.id);
            } else if (e.key === 'Backspace' && !text && values.length) commit(values.slice(0, -1));
          }}
          onBlur={() => {
            if (text) add(text);
            s.commitNow(node.id);
          }}
        />
      </Core.Pill.Group>
      {suggestions.length ? (
        <datalist id={listId}>
          {suggestions.map((o) => (
            <option key={o} value={o} />
          ))}
        </datalist>
      ) : null}
    </P>
  );
});

// ----------------------------------------------------------------- combobox
interface Opt {
  value: string;
  label: string;
  disabled?: boolean;
  group?: string;
}

registerAdapter('combobox', ({ node, contract }: AdapterProps) => {
  const { s, local, setLocal, ref } = useField(node, contract);
  const [q, setQ] = useState('');
  const searchEmit = useDebouncedEmit(s, node.id, 'search', 250);
  const store = Core.useCombobox({
    onDropdownClose: () => {
      store.resetSelectedOption();
      setQ('');
    },
    onDropdownOpen: () => {
      if (node.props.searchable === true) store.focusSearchInput();
    },
  });
  const data = ((node.props.data as unknown as Opt[] | undefined) ?? []) as Opt[];
  const value = typeof local === 'string' ? local : null;
  const selected = data.find((o) => o.value === value);
  const needle = q.trim().toLowerCase();
  const shown = node.props.clientFilter === false || !needle ? data : data.filter((o) => o.label.toLowerCase().includes(needle));
  const creatable = node.props.creatable === true && needle.length > 0 && !data.some((o) => o.label.toLowerCase() === needle);
  const render = (o: Opt) => (
    <Core.Combobox.Option key={o.value} value={o.value} disabled={o.disabled} active={o.value === value}>
      {o.label}
    </Core.Combobox.Option>
  );
  const groups: [string | null, Opt[]][] = [];
  for (const o of shown) {
    const g = o.group ?? null;
    const last = groups[groups.length - 1];
    const slot = g === null ? undefined : groups.find((x) => x[0] === g);
    if (g === null) {
      if (last && last[0] === null) last[1].push(o);
      else groups.push([null, [o]]);
    } else if (slot) slot[1].push(o);
    else groups.push([g, [o]]);
  }
  const maxH = (node.props.maxDropdownHeight as number | undefined) ?? 220;
  const props = baseProps(node, contract, ['value', 'data', 'label', 'description', 'error', 'placeholder', 'searchable', 'creatable', 'clientFilter', 'maxDropdownHeight', 'nothingFoundMessage', 'searchPlaceholder', 'createLabel', 'clearable', 'footer']) as Obj;
  void props;
  const Wrapper = Core.Input.Wrapper as unknown as ComponentType<Obj>;
  const CB = Core.Combobox as unknown as ComponentType<Obj> & Record<string, ComponentType<Obj>>;
  return (
    <Wrapper
      data-ui-id={node.id}
      label={node.props.label as string | undefined}
      description={node.props.description as string | undefined}
      error={node.props.error as string | undefined}
      required={node.props.required === true}
      size={node.props.size as string | undefined}
    >
      <CB
        store={store}
        withinPortal={false}
        onOptionSubmit={(v: string) => {
          if (v === '__create__') {
            s.emit(node.id, 'create', { value: q.trim() });
          } else {
            const next = v === value && node.props.clearable === true ? null : v;
            setLocal(next);
            s.edit(node.id, next, 'change', 0);
          }
          store.closeDropdown();
        }}
      >
        <CB.Target>
          <Core.Button
            ref={ref as never}
            variant={(node.props.variant as string | undefined) ?? 'default'}
            fullWidth
            justify="space-between"
            disabled={node.props.disabled === true}
            rightSection={<CB.Chevron />}
            onClick={() => store.toggleDropdown()}
            data-ui-combobox-target=""
          >
            {selected ? selected.label : <span style={{ opacity: 0.6 }}>{(node.props.placeholder as string | undefined) ?? 'Pick value'}</span>}
          </Core.Button>
        </CB.Target>
        <CB.Dropdown>
          {node.props.searchable === true ? (
            <CB.Search
              value={q}
              placeholder={(node.props.searchPlaceholder as string | undefined) ?? 'Search'}
              onChange={(e: { currentTarget: { value: string } }) => {
                setQ(e.currentTarget.value);
                if (node.events.has('search')) searchEmit({ value: e.currentTarget.value });
              }}
            />
          ) : null}
          <CB.Options style={{ maxHeight: maxH, overflowY: 'auto' }}>
            {groups.map(([g, items]) =>
              g === null ? (
                items.map(render)
              ) : (
                <CB.Group key={g} label={g}>
                  {items.map(render)}
                </CB.Group>
              ),
            )}
            {creatable ? (
              <CB.Option value="__create__">
                {`${(node.props.createLabel as string | undefined) ?? 'Create'} "${q.trim()}"`}
              </CB.Option>
            ) : null}
            {shown.length === 0 && !creatable ? (
              <CB.Empty>{(node.props.nothingFoundMessage as string | undefined) ?? 'Nothing found'}</CB.Empty>
            ) : null}
          </CB.Options>
          {node.slots.footer?.length ? (
            <CB.Footer>
              <Slot node={node} name="footer" />
            </CB.Footer>
          ) : null}
        </CB.Dropdown>
      </CB>
    </Wrapper>
  );
});
