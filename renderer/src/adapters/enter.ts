// Enter inside a form: while a Combobox-based input (Select, MultiSelect,
// Autocomplete, TagsInput, Combobox search) has its dropdown open, Enter
// belongs to the dropdown (Mantine picks the highlighted option) and must not
// submit the form. Mantine marks an open target with `data-expanded`; at
// keydown time the attribute still shows the state before the key. Only an
// <input> submits a form implicitly, so other elements are left alone.

interface Target {
  tagName?: string;
  getAttribute?(name: string): string | null;
}

export function enterBelongsToDropdown(target: unknown): boolean {
  const el = target as Target | null;
  if (!el || el.tagName !== 'INPUT' || typeof el.getAttribute !== 'function') return false;
  return el.getAttribute('data-expanded') !== null;
}
