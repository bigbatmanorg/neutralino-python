// Window behaviours (P03.06, ADR-018 Amendment 2): environment and idle
// reports to Python (events on the page root) and the page-level commands
// for notifications, navigation progress, scrolling and the idle timeout.
// Everything is removed again by the returned dispose function.

import { notifications, type NotificationData } from '@mantine/notifications';
import { nprogress } from '@mantine/nprogress';
import type { NotifyArgs, Session } from './session';
import type { JSONValue } from './store';

const RESIZE_DEBOUNCE_MS = 150;
const IDLE_EVENTS = ['keydown', 'mousedown', 'mousemove', 'wheel', 'touchstart', 'pointerdown'];

type Env = Record<string, JSONValue>;

function environment(dark: MediaQueryList, reduced: MediaQueryList): Env {
  const w = Math.max(0, Math.round(window.innerWidth));
  const h = Math.max(0, Math.round(window.innerHeight));
  const type = typeof screen !== 'undefined' ? screen.orientation?.type ?? '' : '';
  const orientation = type ? (type.startsWith('portrait') ? 'portrait' : 'landscape') : h > w ? 'portrait' : 'landscape';
  const langs = (navigator.languages?.length ? [...navigator.languages] : [navigator.language || 'en'])
    .filter((l) => /^[A-Za-z]{1,8}(-[A-Za-z0-9]{1,8}){0,7}$/.test(l))
    .slice(0, 16);
  return {
    color_scheme: document.documentElement.getAttribute('data-mantine-color-scheme') === 'dark' ? 'dark' : 'light',
    system_color_scheme: dark.matches ? 'dark' : 'light',
    reduced_motion: reduced.matches,
    visible: document.visibilityState !== 'hidden',
    online: navigator.onLine,
    languages: langs,
    viewport: [w, h],
    orientation,
  };
}

export function notificationData(a: NotifyArgs): NotificationData {
  const d: NotificationData = { message: String(a.message ?? '') };
  if (typeof a.id === 'string') {
    d.id = a.id;
    d['data-ui-notification'] = a.id;
  }
  if (typeof a.title === 'string') d.title = a.title;
  if (typeof a.color === 'string') d.color = a.color;
  if (typeof a.autoClose === 'number' || typeof a.autoClose === 'boolean') d.autoClose = a.autoClose;
  if (typeof a.loading === 'boolean') d.loading = a.loading;
  if (typeof a.withCloseButton === 'boolean') d.withCloseButton = a.withCloseButton;
  return d;
}

/** Options of the page's single notifications host (position, limit, ...).
 * The ``ui.Notifications`` component sets them while it is mounted; the
 * defaults apply otherwise. One host keeps ``Window.notify`` and the
 * component on the same store (no duplicate toasts). */
export type NotificationsHostConfig = Record<string, unknown>;
const DEFAULT_HOST: NotificationsHostConfig = { position: 'bottom-right' };
let hostConfig: NotificationsHostConfig = DEFAULT_HOST;
const hostListeners = new Set<() => void>();
export const notificationsHost = {
  get: (): NotificationsHostConfig => hostConfig,
  set(config: NotificationsHostConfig | null) {
    hostConfig = config ? { ...DEFAULT_HOST, ...config } : DEFAULT_HOST;
    for (const fn of [...hostListeners]) fn();
  },
  subscribe(fn: () => void) {
    hostListeners.add(fn);
    return () => {
      hostListeners.delete(fn);
    };
  },
};

let shownHook: (() => void) | null = null;

/** Root calls this once React has committed the ready tree. The first
 * environment report (Python's `wait_for_window` waits for it) follows the
 * next painted frame, so the page is on screen when Python sees it. A hidden
 * page paints nothing and pauses animation frames: it reports at once. */
export function treeCommitted(): void {
  if (document.visibilityState === 'hidden') {
    shownHook?.();
    return;
  }
  requestAnimationFrame(() => requestAnimationFrame(() => shownHook?.()));
}

export function installBehaviours(session: Session): () => void {
  const offs: (() => void)[] = [];
  const listen = (t: EventTarget, ev: string, fn: EventListener, opts?: AddEventListenerOptions) => {
    t.addEventListener(ev, fn, opts);
    offs.push(() => t.removeEventListener(ev, fn, opts));
  };

  // ------------------------------------------------------------ environment
  const dark = window.matchMedia('(prefers-color-scheme: dark)');
  const reduced = window.matchMedia('(prefers-reduced-motion: reduce)');
  let last = '';
  let shown = false;
  shownHook = () => {
    shown = true;
    report();
  };
  offs.push(() => {
    shownHook = null;
  });
  const report = () => {
    const root = session.store.rootId;
    if (!shown || session.status !== 'ready' || !root) return;
    const env = environment(dark, reduced);
    const key = JSON.stringify(env);
    if (key === last) return;
    last = key;
    session.report(root, 'environment_change', { value: env });
  };
  let resizeTimer = 0;
  const onResize = () => {
    clearTimeout(resizeTimer);
    resizeTimer = window.setTimeout(report, RESIZE_DEBOUNCE_MS);
  };
  offs.push(() => clearTimeout(resizeTimer));
  listen(dark, 'change', report);
  listen(reduced, 'change', report);
  listen(document, 'visibilitychange', report);
  listen(window, 'online', report);
  listen(window, 'offline', report);
  listen(window, 'languagechange', report);
  listen(window, 'resize', onResize);
  if (typeof screen !== 'undefined' && screen.orientation) listen(screen.orientation, 'change', report);
  const mo = new MutationObserver(report);
  mo.observe(document.documentElement, { attributes: true, attributeFilter: ['data-mantine-color-scheme'] });
  offs.push(() => mo.disconnect());
  offs.push(session.onStatus(() => {
    if (session.status === 'ready') report();
    else if (session.status === 'stale') dispose();
  }) as () => void);
  if (session.status === 'ready') report();

  // ------------------------------------------------------------------ idle
  let idleMs: number | null = null;
  let idle = false;
  let idleTimer = 0;
  const sendIdle = (v: boolean) => {
    const root = session.store.rootId;
    if (root) session.report(root, 'idle_change', { value: v });
  };
  const arm = () => {
    clearTimeout(idleTimer);
    if (idleMs === null) return;
    idleTimer = window.setTimeout(() => {
      idle = true;
      sendIdle(true);
    }, idleMs);
  };
  const activity = () => {
    if (idleMs === null) return;
    if (idle) {
      idle = false;
      sendIdle(false);
    }
    arm();
  };
  for (const ev of IDLE_EVENTS) listen(document, ev, activity, { capture: true, passive: true });
  offs.push(() => clearTimeout(idleTimer));
  session.registerCommand('idle_timeout', (a) => {
    const ms = a.ms;
    idleMs = typeof ms === 'number' && Number.isFinite(ms) && ms > 0 ? ms : null;
    if (idleMs === null && idle) {
      idle = false;
      sendIdle(false);
    }
    arm();
    return null;
  });

  // --------------------------------------------------- notifications, page
  session.notify = (a) => {
    notifications.show(notificationData(a));
  };
  session.registerCommand('update_notification', (a) => {
    const d = notificationData(a as unknown as NotifyArgs);
    if (a.message === undefined) delete (d as Partial<NotificationData>).message;
    notifications.update(d);
    return null;
  });
  session.registerCommand('hide_notification', (a) => {
    notifications.hide(String(a.id ?? ''));
    return null;
  });
  session.registerCommand('clean_notifications', () => {
    notifications.clean();
    notifications.cleanQueue();
    return null;
  });
  session.registerCommand('navigation_progress', (a) => {
    switch (a.action) {
      case 'start':
        nprogress.start();
        break;
      case 'stop':
        nprogress.stop();
        break;
      case 'set':
        if (typeof a.value === 'number' && Number.isFinite(a.value)) nprogress.set(Math.min(100, Math.max(0, a.value)));
        break;
      case 'increment':
        nprogress.increment();
        break;
      case 'decrement':
        nprogress.decrement();
        break;
      case 'complete':
        nprogress.complete();
        break;
      case 'reset':
        nprogress.reset();
        break;
      default:
        throw new Error(`unknown navigation_progress action ${String(a.action)}`);
    }
    return null;
  });
  session.registerCommand('scroll_to', (a) => {
    const x = typeof a.x === 'number' ? a.x : 0;
    const y = typeof a.y === 'number' ? a.y : 0;
    window.scrollTo({ left: x, top: y, behavior: a.smooth === true ? 'smooth' : 'auto' });
    return null;
  });

  let disposed = false;
  function dispose() {
    if (disposed) return;
    disposed = true;
    for (const off of offs.splice(0)) off();
  }
  return dispose;
}
