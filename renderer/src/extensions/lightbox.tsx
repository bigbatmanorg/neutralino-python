// Lightbox (@mantine/lightbox). Lazy chunk. 'opened' and 'index' are owned by
// Python; navigation in the page commits 'index' (index_change), Escape/close
// sends 'close' (the page closes at once, Python commits opened=False).
import { useEffect, useState } from 'react';
import { Lightbox, type LightboxSlideData } from '@mantine/lightbox';
import '@mantine/lightbox/styles.css';
import { baseProps, useSession, type AdapterProps } from '../runtime/node';

type Slide = { type?: string; src: string; alt?: string; caption?: string; thumb_src?: string; poster?: string; label?: string };

function slideData(raw: unknown): LightboxSlideData[] {
  if (!Array.isArray(raw)) return [];
  return (raw as Slide[]).map((sl): LightboxSlideData =>
    sl.type === 'video'
      ? { type: 'video', src: sl.src, poster: sl.poster, label: sl.label, caption: sl.caption, thumbSrc: sl.thumb_src }
      : { src: sl.src, alt: sl.alt, caption: sl.caption, thumbSrc: sl.thumb_src },
  );
}

export default function LightboxAdapter({ node, contract }: AdapterProps) {
  const s = useSession();
  const id = node.id;
  const p = node.props;
  const committed = typeof p.index === 'number' ? p.index : 0;
  const [local, setLocal] = useState(committed);
  useEffect(() => {
    if (!s.store.drafts.get(id)) setLocal(committed);
  }, [node.vrev, committed, s.store, id]);
  const slides = slideData(p.slides);
  const props = baseProps(node, contract, ['opened', 'slides', 'index']);
  if (!slides.length) return null;
  return (
    <Lightbox
      {...props}
      opened={p.opened === true}
      slides={slides}
      currentIndex={Math.min(local, slides.length - 1)}
      onIndexChange={(i: number) => {
        if (i === local) return;
        setLocal(i);
        s.edit(id, i, 'change', 0);
      }}
      onClose={() => {
        s.store.commitLocal(id, 'opened', false, true);
        s.emit(id, 'close');
      }}
    />
  );
}
