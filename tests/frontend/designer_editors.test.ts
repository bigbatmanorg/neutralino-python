// Designer prop editors (designer/src/editors.ts): one editor per prop kind of
// the contracts, text <-> value conversion and the shape check of each kind.
// Fixtures are real props of src/neutralino/_data/ui/contracts.json.
import { test } from 'node:test';
import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';
import {
  EDITOR_NAMES,
  KINDS,
  check,
  editorFor,
  fromGrid,
  fromText,
  optionsFromGrid,
  optionsToGrid,
  scalarFromText,
  toGrid,
  toText,
  type Editor,
} from '../../designer/src/editors.ts';
import type { CatalogueProp, Json } from '../../designer/src/types.ts';

interface Contract {
  name: string;
  family: string;
  props: CatalogueProp[];
}
const CONTRACTS: Contract[] = JSON.parse(
  readFileSync(new URL('../../src/neutralino/_data/ui/contracts.json', import.meta.url), 'utf-8'),
).components;
const byName = new Map(CONTRACTS.map((c) => [c.name, c]));

function prop(type: string, name: string): CatalogueProp {
  const p = byName.get(type)?.props.find((x) => x.name === name);
  assert.ok(p, `${type}.${name} is in the contracts`);
  return p;
}

// kind -> [type, prop, [text, value | Error message part][]]
type Case = [string, Json | undefined | Error];
const FIXTURES: Record<string, [string, string, Case[]]> = {
  boolean: ['Accordion', 'multiple', []],
  string: ['AccordionItem', 'value', [['a b', 'a b'], ['', undefined]]],
  size: ['Accordion', 'chevron_size', [['12', 12], ['md', 'md'], ['2.5rem', '2.5rem'], [' ', undefined]]],
  enum: ['Accordion', 'variant', []],
  integer: ['Accordion', 'transition_duration', [['200', 200], ['-1', new Error('at least 0')], ['1.5', new Error('whole number')], ['x', new Error('whole number')]]],
  number: ['AlphaSlider', 'value', [['0.5', 0.5], ['2', new Error('at most 1')]]],
  color: ['ActionIcon', 'color', [['blue', 'blue'], ['#ff0000', '#ff0000']]],
  json: ['Accordion', 'value', [['"a"', 'a'], ['["a","b"]', ['a', 'b']], ['null', null], ['{', new Error('not JSON')]]],
  date: ['AgendaView', 'range_start', [['2026-12-06', '2026-12-06'], ['2026-13-01', new Error('YYYY-MM-DD')], ['06.12.2026', new Error('YYYY-MM-DD')]]],
  records: ['AreaChart', 'data', [['[{"x":"a","y":1}]', [{ x: 'a', y: 1 }]], ['[1]', new Error('item 1')]]],
  string_list: ['Cascader', 'value', [['a\n b \n\nc', ['a', 'b', 'c']]]],
  time: ['DateTimePicker', 'default_time_value', [['09:30', '09:30'], ['09:30:15', '09:30:15'], ['9.30', new Error('HH:MM')]]],
  dates: ['Calendar', 'selected_dates', [['2026-01-01\n2026-01-02', ['2026-01-01', '2026-01-02']], ['2026-01-01\nnull', ['2026-01-01', null]], ['tomorrow', new Error('item 1')]]],
  number_list: ['Calendar', 'weekend_days', [['0, 6', [0, 6]], ['0 6', [0, 6]], ['0, x', new Error('not a number: x')]]],
  schedule_events: ['AgendaView', 'events', [['[{"id":"e1","title":"T","start":"2026-01-01 09:00","end":"2026-01-01 10:00"}]', [{ id: 'e1', title: 'T', start: '2026-01-01 09:00', end: '2026-01-01 10:00' }]], ['["x"]', new Error('item 1')]]],
  icon: ['AccordionItem', 'icon', [['star', 'star']]],
  any_scalar: ['AreaChart', 'stroke_dasharray', [['5 5', '5 5'], ['3', 3], ['true', true]]],
  options: ['Autocomplete', 'data', [['["a",{"value":"b","label":"B"}]', ['a', { value: 'b', label: 'B' }]], ['[{"value":"a","color":"x"}]', new Error('unknown option keys color')]]],
  datetime: ['DateTimePicker', 'min_date', [['2026-12-06 10:00', '2026-12-06 10:00'], ['2026-12-06T10:00:00', '2026-12-06T10:00:00'], ['2026-12-06', new Error('date and time')]]],
  datetimes: ['DateTimePicker', 'value', [['2026-12-06 10:00\n2026-12-07 11:00', ['2026-12-06 10:00', '2026-12-07 11:00']], ['2026-12-06', new Error('YYYY-MM-DD HH:MM')]]],
  url: ['Anchor', 'href', [['https://example.test', 'https://example.test']]],
};

test('every prop kind of the contracts has an editor, and no editor is for a kind that does not exist', () => {
  const kinds = new Set(CONTRACTS.flatMap((c) => c.props.map((p) => p.kind)));
  assert.deepEqual([...kinds].sort(), [...KINDS].sort());
  assert.deepEqual(Object.keys(FIXTURES).sort(), [...KINDS].sort());
});

for (const [kind, [type, name, cases]] of Object.entries(FIXTURES)) {
  test(`editor ${kind}: ${type}.${name} text conversion and shape`, () => {
    const p = prop(type, name);
    assert.equal(p.kind, kind);
    for (const [text, want] of cases) {
      const got = fromText(p, text);
      if (want instanceof Error) {
        assert.equal(got.ok, false, `${JSON.stringify(text)} is refused`);
        assert.match((got as { error: string }).error, new RegExp(want.message.replace(/[.*+?^${}()|[\]\\]/g, '\\$&')));
      } else {
        assert.deepEqual(got, { ok: true, value: want }, `${kind} ${JSON.stringify(text)}`);
        // round trip through the text the editor shows
        if (want !== undefined && want !== null && !['records', 'schedule_events', 'options', 'json'].includes(kind))
          assert.deepEqual(fromText(p, toText(p, want)), { ok: true, value: want });
      }
    }
    assert.equal(check(p, undefined), null, 'unset is always allowed');
    assert.equal(check(p, null) === null, p.nullable === true, 'None only when nullable');
  });
}

test('boolean and enum check the value itself', () => {
  const b = prop('Accordion', 'multiple');
  assert.equal(check(b, true), null);
  assert.match(check(b, 'yes')!, /true or false/);
  const e = prop('Accordion', 'variant');
  assert.equal(check(e, 'filled'), null);
  assert.match(check(e, 'bogus')!, /expected one of default, contained/);
});

test('max_items: lists and text', () => {
  const cols = prop('DragDropList', 'columns');
  assert.equal(cols.max_items, 20);
  const many = Array.from({ length: 21 }, (_, i) => `c${i}`);
  assert.match(check(cols, many)!, /at most 20 items/);
  assert.equal(check(cols, many.slice(0, 20)), null);
  const sections = prop('Progress', 'sections');
  assert.match(check(sections, Array.from({ length: 101 }, () => ({ value: 1 })))!, /at most 100 items/);
  const code = { ...prop('CodeEditor', 'value'), max_items: 3 };
  assert.match(check(code, 'abcd')!, /at most 3 characters/);
});

test('specialized editors: chart series and data, table columns, events, options', () => {
  const ed = (type: string, name: string): Editor => editorFor(byName.get(type), prop(type, name));
  assert.equal(ed('AreaChart', 'series'), 'series');
  assert.equal(ed('AreaChart', 'data'), 'records');
  assert.equal(ed('BarsList', 'data'), 'records');
  assert.equal(ed('DataTable', 'columns'), 'columns');
  assert.equal(ed('AgendaView', 'events'), 'schedule_events');
  assert.equal(ed('Autocomplete', 'data'), 'options');
  assert.equal(ed('Accordion', 'value'), 'json');
  assert.equal(editorFor(undefined, { name: 'x', kind: 'mystery' }), 'json');
});

test('records grid: columns from the rows, typed cells, empty cells and rows dropped', () => {
  const rows: Json[] = [{ month: 'Jan', sales: 10 }, { month: 'Feb', sales: 12, extra: true }];
  const g = toGrid(rows);
  assert.deepEqual(g.columns, ['month', 'sales', 'extra']);
  assert.deepEqual(g.rows, [['Jan', '10', ''], ['Feb', '12', 'true']]);
  assert.deepEqual(fromGrid(g), rows);
  g.rows.push(['', '', '']);
  g.rows.push(['Mar', '1e3', 'null']);
  assert.deepEqual(fromGrid(g), [...rows, { month: 'Mar', sales: 1000, extra: null }]);
  const s = toGrid([{ name: 'sales', color: 'blue.6' }], ['name', 'label', 'color']);
  assert.deepEqual(s.columns, ['name', 'label', 'color']);
  assert.deepEqual(fromGrid(s), [{ name: 'sales', color: 'blue.6' }]);
  assert.deepEqual(scalarFromText('[1,2]'), [1, 2]);
  assert.equal(scalarFromText('[1,'), '[1,');
  assert.equal(scalarFromText('  '), undefined);
});

test('options grid: plain strings stay strings, labelled options stay objects', () => {
  const g = optionsToGrid(['a', { value: 'b', label: 'Bee', group: 'g' }, { value: 'c', label: 'c' }]);
  assert.deepEqual(g.columns, ['value', 'label', 'group', 'disabled']);
  assert.deepEqual(optionsFromGrid(g), ['a', { value: 'b', label: 'Bee', group: 'g' }, 'c']);
  g.rows.push(['12', '', '', 'true']);
  assert.deepEqual(optionsFromGrid(g).at(-1), { value: '12', disabled: true });
  assert.equal(check(prop('Autocomplete', 'data'), optionsFromGrid(g)), null);
});

test('list kinds show one item per line and keep None', () => {
  const p = prop('Calendar', 'selected_dates');
  assert.equal(toText(p, ['2026-01-01', null]), '2026-01-01\nnull');
  assert.equal(toText(prop('Calendar', 'weekend_days'), [0, 6]), '0, 6');
  assert.equal(toText(prop('Accordion', 'value'), ['a']), '[\n "a"\n]');
});

test('editor names match the Python coverage ledger (designer_meta.KIND_EDITORS)', () => {
  const ledger = JSON.parse(readFileSync(new URL('../../reports/final-cycle/F04/coverage.json', import.meta.url), 'utf-8'));
  const kinds: Record<string, { editor: string }> = ledger.kinds;
  assert.deepEqual(Object.keys(kinds).sort(), [...KINDS].sort());
  for (const k of KINDS) assert.equal(EDITOR_NAMES[k], kinds[k].editor, k);
});
