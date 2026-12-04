// EmojiPicker / EmojiPickerInput / EmojiPickerPopover (@mantine/emoji). Lazy chunk.
// Emoji data is bundled from @emoji-mart/data (set 15, native glyphs; no
// sprite sheets, no CDN). Python validates every pick against the same ids.
import { useEffect, useMemo, useRef, useState } from 'react';
import { Box } from '@mantine/core';
import { EmojiPicker, EmojiPickerInput, EmojiPickerPopover, emojiMartAdapter, type EmojiPickerData, type EmojiPickerEmoji } from '@mantine/emoji';
import '@mantine/emoji/styles.css';
import nativeSet from '@emoji-mart/data/sets/15/native.json';
import { Slot, baseProps, useSession, type AdapterProps } from '../runtime/node';
import type { JSONValue } from '../runtime/store';

const BUNDLED: EmojiPickerData = emojiMartAdapter(nativeSet as object);

/** Bundled data limited to `categories`, with a 'Recent' category first. */
function useData(recent: JSONValue | undefined, categories: JSONValue | undefined): EmojiPickerData {
  const rk = JSON.stringify(recent ?? null);
  const ck = JSON.stringify(categories ?? null);
  return useMemo(() => {
    let cats = BUNDLED.categories;
    if (Array.isArray(categories)) cats = cats.filter((c) => (categories as JSONValue[]).includes(c.id));
    if (Array.isArray(recent)) {
      const ids = (recent as JSONValue[]).filter((r): r is string => typeof r === 'string' && r in BUNDLED.emojis);
      if (ids.length) cats = [{ id: 'recent', label: 'Recent', emojis: ids }, ...cats];
    }
    return { categories: cats, emojis: BUNDLED.emojis };
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [rk, ck]);
}

const pick = (e: EmojiPickerEmoji) => ({ value: { id: e.id, emoji: e.emoji, name: e.name } });
const PICKER_ONLY = ['recent', 'categories'];

export function EmojiPickerAdapter({ node, contract }: AdapterProps) {
  const s = useSession();
  const data = useData(node.props.recent, node.props.categories);
  const props = baseProps(node, contract, [...PICKER_ONLY, 'skinTone']);
  return (
    <EmojiPicker
      {...props}
      data={data}
      defaultSkinTone={typeof node.props.skinTone === 'number' ? node.props.skinTone : undefined}
      onEmojiSelect={node.events.has('select') ? (e) => s.emit(node.id, 'select', pick(e)) : undefined}
    />
  );
}

export function EmojiPopoverAdapter({ node, contract }: AdapterProps) {
  const s = useSession();
  const data = useData(node.props.recent, undefined);
  const props = baseProps(node, contract, [...PICKER_ONLY, 'position']);
  const position = node.props.position as 'bottom' | undefined;
  return (
    <EmojiPickerPopover
      {...props}
      data={data}
      popoverProps={position ? { position } : undefined}
      onEmojiSelect={node.events.has('select') ? (e) => s.emit(node.id, 'select', pick(e)) : undefined}
    >
      <Box component="span" display="inline-block" data-ui-id={node.id}>
        <Slot node={node} name="children" />
      </Box>
    </EmojiPickerPopover>
  );
}

export function EmojiInputAdapter({ node, contract }: AdapterProps) {
  const s = useSession();
  const id = node.id;
  const committed = (node.props.value ?? null) as string | null;
  const draft = s.store.drafts.get(id);
  const [local, setLocal] = useState<string | null>(draft ? (draft.value as string | null) : committed);
  const ref = useRef<HTMLButtonElement | null>(null);
  useEffect(() => {
    if (!s.store.drafts.get(id)) setLocal(committed);
  }, [node.vrev, committed, s.store, id]);
  useEffect(() => {
    s.store.refs.set(id, {
      focus: () => ref.current?.focus(),
      blur: () => ref.current?.blur(),
      el: ref.current,
      reset: () => setLocal((s.store.get(id)?.props.value ?? null) as string | null),
    });
    return () => {
      s.store.refs.delete(id);
    };
  }, [s, id]);
  const data = useData(undefined, undefined);
  const props = baseProps(node, contract, ['value']);
  return (
    <EmojiPickerInput
      {...props}
      ref={ref}
      data={data}
      value={local}
      onChange={(v) => {
        setLocal(v);
        s.edit(id, v, 'change', 0);
      }}
    />
  );
}
