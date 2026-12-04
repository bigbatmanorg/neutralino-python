# Custom frontends (vanilla, React, Vue, Svelte, ...)

Without `neutralino.ui` the SDK serves any static frontend you build
(`neutralino.Application(resources="frontend/dist")`) and connects it to
Python through one ES module, the canonical bridge `python-bridge.mjs` with
types in `python-bridge.d.ts`. No framework is required or excluded: the
bridge only needs the official `neutralino.js` loaded by a script tag.

```sh
neutralino frontend export src/bridge                 # python-bridge.mjs + python-bridge.d.mts
neutralino frontend export src/bridge --with-client   # also the pinned neutralino.js
```

`--with-client` writes `neutralino.js` into the same folder as the bridge.
In a bundler project move it to the static folder (`public/` in Vite),
loaded by a script tag, not imported; Vite's warning that a classic script
"can't be bundled without type=module" is expected for it.

Runnable examples: `neutralino examples export vanilla DEST` (plain HTML/JS)
and `neutralino examples export react DEST` (Vite + React + TypeScript).

## The calls (same in every framework)

```js
import { PythonBackend, RpcError } from './bridge/python-bridge.mjs';
Neutralino.init();
const backend = new PythonBackend(NL_PYTHON_EXTENSION_ID);
const users = await backend.invoke('get_users', { department: 'IT' });
for await (const n of backend.stream('count', { n: 10 })) { /* ... */ }
backend.register('page.add', ({ a, b }) => a + b);   // Python: await app.frontend.invoke("page.add", {...})
```

Errors arrive as `RpcError` with a `code` (`INVALID_PARAMS`, `TIMEOUT`, ...).

## Vue 3

Create one backend for the app (a module singleton or `provide`), keep results
in refs:

```js
// backend.js
export const backend = new PythonBackend(NL_PYTHON_EXTENSION_ID);
// Users.vue <script setup>
import { ref, onMounted } from 'vue';
import { backend } from './backend.js';
const users = ref([]);
onMounted(async () => { users.value = await backend.invoke('get_users', { department: 'IT' }); });
```

Call `Neutralino.init()` once in `main.js` before `createApp(App).mount('#app')`.

## Svelte

```svelte
<script>
  import { onMount } from 'svelte';
  import { backend } from './backend.js';
  let users = [];
  onMount(async () => { users = await backend.invoke('get_users', { department: 'IT' }); });
</script>
{#each users as u}<p>{u.name}</p>{/each}
```

For a stream, append inside the `for await` loop; to stop it early, `break`
out of the loop (the bridge cancels the Python generator).

## Build settings for any bundler

* relative asset URLs (`base: './'` in Vite) and no CDN imports;
* copy `neutralino.js` into the output and load it with
  `<script src="neutralino.js"></script>` before your bundle;
* a CSP like the examples': `script-src 'self'`, `connect-src` to
  `ws://127.0.0.1:*`;
* if the page calls native APIs itself, list them in `native_allow_list`.

The framework's own test suite (in its source repository, not the wheel)
runs a framework-free page shaped like these (reactive store + render, ES
modules, only the canonical bridge) against the unchanged SDK on the real
runtime, and type-checks a framework-style TypeScript consumer of the
declarations.
