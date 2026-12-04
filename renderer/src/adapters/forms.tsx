// Form structure adapters: Field (named scope / fieldset) and FieldList
// (repeated items; add/remove/move are requests applied by Python, which
// keeps the item keys stable and sends the structural patch back).
import { ActionIcon, Box, Button, Fieldset, Group, Stack, Text } from '@mantine/core';
import { registerAdapter, useSession, NodeView, Slot, type AdapterProps } from '../runtime/node';

registerAdapter('fieldscope', ({ node }: AdapterProps) => {
  const p = node.props;
  const error = typeof p.error === 'string' && p.error ? p.error : null;
  const inner = (
    <Stack gap={(p.gap as string | number | undefined) ?? 'sm'}>
      {typeof p.description === 'string' ? <Text size="sm" c="dimmed">{p.description}</Text> : null}
      <Slot node={node} name="children" />
      {error ? <Text size="sm" c="red" role="alert" data-ui-group-error="">{error}</Text> : null}
    </Stack>
  );
  const common = {
    'data-ui-id': node.id,
    'data-ui-field': typeof p.name === 'string' ? p.name : '',
    'aria-invalid': error ? true : undefined,
    className: (p.className as string | undefined) ?? undefined,
    style: p.style as Record<string, string | number> | undefined,
    'aria-label': (p['aria-label'] as string | undefined) ?? undefined,
  };
  if (typeof p.legend === 'string' && p.legend)
    return (
      <Fieldset {...common} legend={p.legend} variant={p.variant as 'default' | 'filled' | 'unstyled' | undefined}>
        {inner}
      </Fieldset>
    );
  return (
    <Box {...common} role="group">
      {inner}
    </Box>
  );
});

registerAdapter('fieldlist', ({ node }: AdapterProps) => {
  const s = useSession();
  const p = node.props;
  const ids = node.slots.children ?? [];
  const max = typeof p.maxItems === 'number' ? p.maxItems : Infinity;
  const min = typeof p.minItems === 'number' ? p.minItems : 0;
  const canAdd = p.addable !== false && ids.length < max;
  const canRemove = p.removable !== false && ids.length > min;
  const canMove = p.reorderable !== false;
  const error = typeof p.error === 'string' && p.error ? p.error : null;
  const label = typeof p.label === 'string' ? p.label : '';
  return (
    <Stack gap="xs" data-ui-id={node.id} role="group" aria-label={(p['aria-label'] as string | undefined) ?? (label || undefined)}
      className={(p.className as string | undefined) ?? undefined} style={p.style as Record<string, string | number> | undefined}>
      {label ? <Text fw={500} size="sm">{label}</Text> : null}
      {typeof p.description === 'string' ? <Text size="xs" c="dimmed">{p.description}</Text> : null}
      {ids.length === 0 ? <Text size="sm" c="dimmed" data-fl-empty="">{(p.emptyText as string | undefined) ?? 'No items'}</Text> : null}
      {ids.map((id, i) => (
        <Group key={id} data-fl-item={id} gap="xs" align="flex-end" wrap="nowrap"
          onKeyDown={(e) => {
            // Alt+ArrowUp / Alt+ArrowDown move the focused item.
            if (!canMove || !e.altKey) return;
            if (e.key === 'ArrowUp' && i > 0) { e.preventDefault(); s.emit(node.id, 'move', { key: id, index: i - 1 }); }
            if (e.key === 'ArrowDown' && i < ids.length - 1) { e.preventDefault(); s.emit(node.id, 'move', { key: id, index: i + 1 }); }
          }}>
          <Box style={{ flex: 1 }}><NodeView id={id} /></Box>
          {canMove ? (
            <>
              <ActionIcon variant="subtle" size="sm" aria-label={`Move item ${i + 1} up`} data-fl-up="" disabled={i === 0}
                onClick={() => s.emit(node.id, 'move', { key: id, index: i - 1 })}>↑</ActionIcon>
              <ActionIcon variant="subtle" size="sm" aria-label={`Move item ${i + 1} down`} data-fl-down="" disabled={i === ids.length - 1}
                onClick={() => s.emit(node.id, 'move', { key: id, index: i + 1 })}>↓</ActionIcon>
            </>
          ) : null}
          {p.removable !== false ? (
            <ActionIcon variant="subtle" color="red" size="sm" aria-label={`Remove item ${i + 1}`} data-fl-remove="" disabled={!canRemove}
              onClick={() => s.emit(node.id, 'remove', { key: id })}>✕</ActionIcon>
          ) : null}
        </Group>
      ))}
      {error ? <Text size="sm" c="red" role="alert" data-ui-group-error="">{error}</Text> : null}
      {p.addable !== false ? (
        <Group>
          <Button size="xs" variant="light" data-fl-add="" disabled={!canAdd} onClick={() => s.emit(node.id, 'add')}>
            {(p.addLabel as string | undefined) ?? 'Add'}
          </Button>
        </Group>
      ) : null}
    </Stack>
  );
});
