// Non-visual behaviour components (P03.06).
import { useHotkeys, type HotkeyItem } from '@mantine/hooks';
import { registerAdapter, useSession, type AdapterProps } from '../runtime/node';

// ui.Hotkeys: document-level keyboard shortcuts (bindings validated in Python).
registerAdapter('hotkeys', ({ node }: AdapterProps) => {
  const s = useSession();
  const raw = node.props.bindings;
  const bindings = Array.isArray(raw) ? raw.filter((b): b is string => typeof b === 'string') : [];
  const active = node.events.has('hotkey');
  const preventDefault = node.props.preventDefault !== false;
  const ignoreInputs = node.props.ignoreInputs !== false;
  const items: HotkeyItem[] = active
    ? bindings.map((b) => [b, () => s.emit(node.id, 'hotkey', { value: b }), { preventDefault }])
    : [];
  useHotkeys(items, ignoreInputs ? ['INPUT', 'TEXTAREA', 'SELECT'] : [], !ignoreInputs);
  return null;
});
