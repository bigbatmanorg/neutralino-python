// Carousel / CarouselSlide (@mantine/carousel + embla). Lazy chunk.
// 'slide' is a committed value: page navigation (controls, indicators, drag,
// arrow/Home/End keys) commits it; a Python assignment scrolls there without
// an echo back.
import { useEffect, useMemo, useRef, useState } from 'react';
import { Box } from '@mantine/core';
import { Carousel } from '@mantine/carousel';
import type { EmblaCarouselType, EmblaOptionsType } from 'embla-carousel';
import '@mantine/carousel/styles.css';
import { NodeView, Slot, baseProps, useSession, type AdapterProps } from '../runtime/node';

const EMBLA = ['slide', 'loop', 'align', 'dragFree', 'slidesToScroll', 'containScroll', 'skipSnaps', 'duration'];

export function CarouselAdapter({ node, contract }: AdapterProps) {
  const s = useSession();
  const id = node.id;
  const p = node.props;
  const [embla, setEmbla] = useState<EmblaCarouselType | null>(null);
  const rootRef = useRef<HTMLDivElement | null>(null);
  const nodeRef = useRef(node);
  nodeRef.current = node;
  const committed = typeof p.slide === 'number' ? p.slide : 0;
  const initial = useRef(committed);

  const options = useMemo<EmblaOptionsType>(() => {
    const o: EmblaOptionsType = {};
    if (typeof p.loop === 'boolean') o.loop = p.loop;
    if (p.align === 'start' || p.align === 'center' || p.align === 'end') o.align = p.align;
    if (typeof p.dragFree === 'boolean') o.dragFree = p.dragFree;
    if (typeof p.slidesToScroll === 'number') o.slidesToScroll = p.slidesToScroll;
    if (p.containScroll === 'trimSnaps' || p.containScroll === 'keepSnaps') o.containScroll = p.containScroll;
    else if (p.containScroll === 'none') o.containScroll = false;
    if (typeof p.skipSnaps === 'boolean') o.skipSnaps = p.skipSnaps;
    if (typeof p.duration === 'number') o.duration = p.duration;
    return o;
  }, [p.loop, p.align, p.dragFree, p.slidesToScroll, p.containScroll, p.skipSnaps, p.duration]);

  // Python -> page: scroll to the committed slide when it differs.
  useEffect(() => {
    if (embla && embla.selectedScrollSnap() !== committed) embla.scrollTo(committed);
  }, [embla, committed, node.vrev]);

  useEffect(() => {
    s.store.refs.set(id, {
      focus: () => rootRef.current?.focus(),
      blur: () => rootRef.current?.blur(),
      el: rootRef.current,
    });
    return () => {
      s.store.refs.delete(id);
    };
  }, [s, id]);

  const props = baseProps(node, contract, EMBLA);
  const kids = node.slots.children ?? [];
  return (
    <Carousel
      {...props}
      ref={rootRef}
      tabIndex={0}
      initialSlide={initial.current}
      emblaOptions={options}
      getEmblaApi={setEmbla}
      onSlideChange={(index: number) => {
        // Only page-driven changes commit (a Python scroll lands on the committed index).
        if (index === nodeRef.current.props.slide) return;
        s.edit(id, index, 'change', 0);
      }}
    >
      {kids.map((k) => (
        <NodeView key={k} id={k} />
      ))}
    </Carousel>
  );
}

export function CarouselSlideAdapter({ node, contract }: AdapterProps) {
  const s = useSession();
  // Outside a Carousel (e.g. while being moved) the slide renders as a plain box.
  if (!node.parent || s.store.get(node.parent)?.type !== 'Carousel')
    return (
      <Box {...baseProps(node, contract)}>
        <Slot node={node} name="children" />
      </Box>
    );
  return (
    <Carousel.Slide {...baseProps(node, contract)}>
      <Slot node={node} name="children" />
    </Carousel.Slide>
  );
}
