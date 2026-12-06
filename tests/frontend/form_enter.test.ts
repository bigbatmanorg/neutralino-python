// Enter in a form (renderer/src/adapters/enter.ts): an open Combobox dropdown
// keeps Enter (S2), every other target leaves implicit submission alone.
import { test } from 'node:test';
import assert from 'node:assert/strict';
import { enterBelongsToDropdown } from '../../renderer/src/adapters/enter.ts';

const el = (tagName: string, attrs: Record<string, string> = {}) => ({
  tagName,
  getAttribute: (n: string) => (n in attrs ? attrs[n] : null),
});

test('open Select/MultiSelect/Autocomplete input keeps Enter', () => {
  assert.equal(enterBelongsToDropdown(el('INPUT', { 'data-expanded': 'true' })), true);
  assert.equal(enterBelongsToDropdown(el('INPUT', { 'data-expanded': '' })), true);
});

test('closed combobox input and plain inputs submit as usual', () => {
  assert.equal(enterBelongsToDropdown(el('INPUT', { 'aria-haspopup': 'listbox' })), false);
  assert.equal(enterBelongsToDropdown(el('INPUT')), false);
});

test('non-input targets and junk are never treated as a dropdown', () => {
  assert.equal(enterBelongsToDropdown(el('BUTTON', { 'data-expanded': 'true' })), false);
  assert.equal(enterBelongsToDropdown(el('TEXTAREA', { 'data-expanded': 'true' })), false);
  assert.equal(enterBelongsToDropdown(null), false);
  assert.equal(enterBelongsToDropdown(undefined), false);
  assert.equal(enterBelongsToDropdown({ tagName: 'INPUT' }), false);
});
