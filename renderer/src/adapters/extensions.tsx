// Extensions (P04.06): Carousel, Dropzone, emoji pickers, Lightbox, Spotlight,
// DragDropList and the Notifications host options. Each implementation lives
// in a lazy chunk (embla, react-dropzone, emoji data, lightbox, spotlight,
// dnd-kit), so the base renderer does not grow.
import { lazy, Suspense, useEffect, type ComponentType } from 'react';
import { Skeleton } from '@mantine/core';
import { registerAdapter, type AdapterProps } from '../runtime/node';
import { notificationsHost } from '../runtime/behaviours';

type Impl = ComponentType<AdapterProps>;
function lazyAdapter(kind: string, load: () => Promise<Impl>, height: number | null = 40) {
  const C = lazy(() => load().then((c) => ({ default: c })));
  registerAdapter(kind, (p: AdapterProps) => (
    <Suspense fallback={height === null ? null : <Skeleton h={height} data-ui-loading={p.node.id} />}>
      <C {...p} />
    </Suspense>
  ));
}

lazyAdapter('carousel', () => import('../extensions/carousel').then((m) => m.CarouselAdapter), 120);
lazyAdapter('carousel_slide', () => import('../extensions/carousel').then((m) => m.CarouselSlideAdapter), null);
lazyAdapter('dropzone', () => import('../extensions/dropzone').then((m) => m.default), 80);
lazyAdapter('emoji_picker', () => import('../extensions/emoji').then((m) => m.EmojiPickerAdapter), 200);
lazyAdapter('emoji_input', () => import('../extensions/emoji').then((m) => m.EmojiInputAdapter), 36);
lazyAdapter('emoji_popover', () => import('../extensions/emoji').then((m) => m.EmojiPopoverAdapter), 36);
lazyAdapter('lightbox', () => import('../extensions/lightbox').then((m) => m.default), null);
lazyAdapter('spotlight', () => import('../extensions/spotlight').then((m) => m.default), null);
lazyAdapter('dnd_list', () => import('../extensions/dnd').then((m) => m.default), 80);

// Notifications: options of the page's single host while mounted (no DOM).
const HOST_KEYS = ['position', 'limit', 'transitionDuration', 'containerWidth', 'zIndex', 'layout', 'withAutoCloseProgress', 'allowDragDismiss', 'pauseResetOnHover'];
registerAdapter('notifications', ({ node }: AdapterProps) => {
  const p = node.props;
  useEffect(() => {
    const cfg: Record<string, unknown> = {};
    for (const k of HOST_KEYS) if (p[k] !== undefined && p[k] !== null) cfg[k] = p[k];
    if (typeof p.autoClose === 'number') cfg.autoClose = p.autoClose === 0 ? false : p.autoClose;
    notificationsHost.set(cfg);
  }, [p]);
  useEffect(() => () => notificationsHost.set(null), []);
  return null;
});
