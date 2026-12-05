// Designer entry: connect to Python once, then load the workbench (renderer
// adapters, Mantine, dnd-kit) as a lazy chunk.
import { connect } from './rpc.ts';

connect();
const host = document.getElementById('root')!;
import('./workbench.tsx')
  .then(({ start }) => {
    host.replaceChildren();
    start(host);
  })
  .catch((e: unknown) => {
    host.textContent = `The Designer could not start: ${String((e as Error)?.message ?? e)}`;
    console.error('[designer] start failed', e);
  });
