// DragDropList (@dnd-kit core/sortable). Lazy chunk. The page reorders
// locally (pointer or keyboard: Space lifts, arrows move, Space drops, Escape
// cancels) and sends the new key order as 'reorder'; Python validates it and
// keeps it. A Python change of 'items' replaces the local order.
import { useEffect, useMemo, useRef, useState, type CSSProperties, type ReactNode } from 'react';
import { ActionIcon, Group, Paper, Stack, Table, Text } from '@mantine/core';
import { IconGripVertical } from '@tabler/icons-react';
import {
  DndContext,
  KeyboardSensor,
  PointerSensor,
  closestCenter,
  useSensor,
  useSensors,
  type DragEndEvent,
} from '@dnd-kit/core';
import { SortableContext, arrayMove, sortableKeyboardCoordinates, useSortable, verticalListSortingStrategy } from '@dnd-kit/sortable';
import { CSS } from '@dnd-kit/utilities';
import { baseProps, useSession, type AdapterProps } from '../runtime/node';
import { NamedIcon } from '../runtime/icons';

interface Item {
  key: string;
  label: string;
  description?: string;
  icon?: string;
  disabled?: boolean;
  cells?: string[];
}

interface RowProps {
  item: Item;
  table: boolean;
  handle: boolean;
  disabled: boolean;
  border: boolean;
}

function SortableRow({ item, table, handle, disabled, border }: RowProps) {
  const off = disabled || item.disabled === true;
  const { attributes, listeners, setNodeRef, setActivatorNodeRef, transform, transition, isDragging } = useSortable({ id: item.key, disabled: off });
  const style: CSSProperties = {
    transform: CSS.Translate.toString(transform),
    transition,
    opacity: isDragging ? 0.7 : undefined,
    position: 'relative',
    zIndex: isDragging ? 1 : undefined,
  };
  const grip = (
    <ActionIcon
      variant="subtle"
      color="gray"
      ref={setActivatorNodeRef}
      data-dnd-handle={item.key}
      aria-label={`Drag ${item.label}`}
      disabled={off}
      {...(handle ? { ...attributes, ...listeners } : { tabIndex: -1 })}
      style={{ cursor: off ? undefined : 'grab', touchAction: 'none' }}
    >
      <IconGripVertical size={16} />
    </ActionIcon>
  );
  const rowDrag = handle ? {} : { ...attributes, ...listeners, style: { ...style, cursor: off ? undefined : 'grab', touchAction: 'none' } };
  if (table) {
    return (
      <Table.Tr ref={setNodeRef} data-dnd-key={item.key} style={style} {...rowDrag}>
        <Table.Td w={40}>{grip}</Table.Td>
        {(item.cells ?? [item.label]).map((c, i) => (
          <Table.Td key={i}>{c}</Table.Td>
        ))}
      </Table.Tr>
    );
  }
  const body: ReactNode = (
    <Group gap="sm" wrap="nowrap">
      {grip}
      {item.icon ? <NamedIcon name={item.icon} /> : null}
      <div>
        <Text size="sm" fw={500}>
          {item.label}
        </Text>
        {item.description ? (
          <Text size="xs" c="dimmed">
            {item.description}
          </Text>
        ) : null}
      </div>
    </Group>
  );
  return (
    <Paper ref={setNodeRef} data-dnd-key={item.key} withBorder={border} p="xs" radius="sm" style={style} {...rowDrag}>
      {body}
    </Paper>
  );
}

export default function DragDropListAdapter({ node, contract }: AdapterProps) {
  const s = useSession();
  const id = node.id;
  const p = node.props;
  const items = useMemo(() => (Array.isArray(p.items) ? (p.items as unknown as Item[]) : []), [p.items]);
  const [order, setOrder] = useState<string[]>(() => items.map((i) => i.key));
  const orderRef = useRef(order);
  orderRef.current = order;
  // A Python change of the items (or their order) replaces the local order.
  useEffect(() => {
    setOrder(items.map((i) => i.key));
  }, [items]);
  const sensors = useSensors(
    useSensor(PointerSensor, { activationConstraint: { distance: 4 } }),
    useSensor(KeyboardSensor, { coordinateGetter: sortableKeyboardCoordinates }),
  );
  const byKey = useMemo(() => new Map(items.map((i) => [i.key, i])), [items]);
  const shown = order.map((k) => byKey.get(k)).filter((i): i is Item => !!i);
  const onDragEnd = (e: DragEndEvent) => {
    const from = orderRef.current.indexOf(String(e.active.id));
    const to = e.over ? orderRef.current.indexOf(String(e.over.id)) : -1;
    if (from < 0 || to < 0 || from === to) return;
    const next = arrayMove(orderRef.current, from, to);
    setOrder(next);
    s.emit(id, 'reorder', { value: next });
  };
  const table = Array.isArray(p.columns) && p.columns.length > 0;
  const handle = p.withHandle === true;
  const disabled = p.disabled === true;
  const border = p.withBorder !== false;
  const props = baseProps(node, contract, ['items', 'columns', 'withHandle', 'disabled', 'gap', 'withBorder', 'label']);
  const rows = shown.map((item) => <SortableRow key={item.key} item={item} table={table} handle={handle} disabled={disabled} border={border} />);
  const label = typeof p.label === 'string' ? p.label : undefined;
  return (
    <DndContext sensors={sensors} collisionDetection={closestCenter} onDragEnd={onDragEnd}>
      <SortableContext items={shown.map((i) => i.key)} strategy={verticalListSortingStrategy}>
        {table ? (
          <Table {...props} aria-label={label}>
            <Table.Thead>
              <Table.Tr>
                <Table.Th w={40}>
                  <span style={{ position: 'absolute', width: 1, height: 1, overflow: 'hidden', clip: 'rect(0 0 0 0)' }}>Drag handle</span>
                </Table.Th>
                {(p.columns as string[]).map((c, i) => (
                  <Table.Th key={i}>{c}</Table.Th>
                ))}
              </Table.Tr>
            </Table.Thead>
            <Table.Tbody>{rows}</Table.Tbody>
          </Table>
        ) : (
          <Stack {...props} gap={(p.gap as string | number | undefined) ?? 'xs'} role="list" aria-label={label}>
            {rows}
          </Stack>
        )}
      </SortableContext>
    </DndContext>
  );
}
