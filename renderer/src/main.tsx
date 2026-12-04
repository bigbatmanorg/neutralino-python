import { StrictMode, useEffect, useState, useSyncExternalStore } from 'react';
import { createRoot } from 'react-dom/client';
import { Alert, Center, Loader, MantineProvider, Stack, Text } from '@mantine/core';
import { Notifications } from '@mantine/notifications';
import { NavigationProgress } from '@mantine/nprogress';
import '@mantine/core/styles.css';
import '@mantine/charts/styles.css';
import '@mantine/notifications/styles.css';
import '@mantine/nprogress/styles.css';
import { Store } from './runtime/store';
import { buildTheme } from './runtime/theme';
import { Session } from './runtime/session';
import { NodeView, SessionCtx } from './runtime/node';
import { installCustomRegistry, loadCustomAssets } from './runtime/custom';
import { installBehaviours, notificationsHost, treeCommitted } from './runtime/behaviours';
// Every adapters/*.tsx module registers its adapters on import.
import.meta.glob('./adapters/*.tsx', { eager: true });

function Root({ session }: { session: Session }) {
  const store = session.store;
  const [, force] = useState(0);
  useEffect(() => {
    const off = session.onStatus(() => force((x) => x + 1));
    return () => {
      off();
    };
  }, [session]);
  const rootId = useSyncExternalStore((cb) => store.subscribeRoot(cb), () => store.rootId);
  const themeVersion = useSyncExternalStore((cb) => store.subscribeRoot(cb), () => store.theme);
  const shown = session.status === 'ready' && !!rootId;
  // After the commit that put the ready tree in the DOM (see treeCommitted).
  useEffect(() => {
    if (shown) treeCommitted();
  }, [shown]);
  const scheme = (themeVersion.colorScheme as string) || 'system';
  const notificationsConfig = useSyncExternalStore(notificationsHost.subscribe, notificationsHost.get);
  return (
    <MantineProvider
      theme={buildTheme(themeVersion)}
      defaultColorScheme="auto"
      forceColorScheme={scheme === 'light' || scheme === 'dark' ? scheme : undefined}
    >
      <Notifications {...notificationsConfig} />
      <NavigationProgress data-ui-nprogress="" />
      <SessionCtx.Provider value={session}>
        {session.status === 'connecting' && (
          <Center h="100vh" data-ui-status="connecting"><Loader /></Center>
        )}
        {session.status === 'error' && (
          <Center h="100vh" p="xl" data-ui-status="error">
            <Alert color="red" title="The interface could not start" maw={560}>
              <Stack gap="xs"><Text size="sm">{session.error}</Text>
                <Text size="xs" c="dimmed">Check the application's log. A protocol mismatch means the renderer and the Python package versions differ.</Text></Stack>
            </Alert>
          </Center>
        )}
        {session.status === 'stale' && (
          <Center h="100vh" data-ui-status="stale"><Alert color="yellow">{session.error}</Alert></Center>
        )}
        {session.status === 'ready' && rootId && <div data-ui-status="ready"><NodeView id={rootId} /></div>}
      </SessionCtx.Provider>
    </MantineProvider>
  );
}

Neutralino.init();
const store = new Store();
const session = new Session(store);
const disposeBehaviours = installBehaviours(session);
window.__neutralinoUI = session;
installCustomRegistry(session);
const root = createRoot(document.getElementById('root')!);
root.render(
  <StrictMode>
    <Root session={session} />
  </StrictMode>,
);
session
  .start()
  .then((snap) => loadCustomAssets(snap.custom))
  .catch((e) => console.error('[neutralino-ui] start failed', e));
window.addEventListener('pagehide', () => {
  // Unmount first: custom adapters get dispose() (and React effects their
  // cleanup) when the window closes or reloads, not only on route changes.
  try {
    root.unmount();
  } catch (e) {
    console.error('[neutralino-ui] unmount failed', e);
  }
  disposeBehaviours();
  session.dispose('unload');
});
// A page restored from the back/forward cache was unmounted: start afresh.
window.addEventListener('pageshow', (e) => {
  if (e.persisted) location.reload();
});
