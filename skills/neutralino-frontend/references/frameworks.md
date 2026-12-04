# Framework recipes

The bridge calls are identical in every framework. Create one backend per app and keep results in
the framework's state.

## Build settings for any bundler

- relative asset URLs (`base: './'` in Vite) and no CDN imports;
- copy `neutralino.js` into the output and load it with `<script src="neutralino.js"></script>`
  before your bundle;
- a CSP like the examples': `script-src 'self'`, `connect-src` to `ws://127.0.0.1:*`;
- if the page calls native APIs itself, list them in `native_allow_list`.

Point Python at the build output: `neutralino.Application(resources="frontend/dist")` and, for
`neutralino build`, `--frontend frontend/dist` (or `--frontend-cmd` to run your bundler first;
`neutralino build --help`).

## React (Vite, TypeScript)

The packaged `react` example (its `npm run prepare-bridge` script copies the bridge; you can do
the same with `neutralino frontend export`). Its `frontend/index.html` loads `neutralino.js` with a
classic script tag. Create the backend once at module level and call it from effects.
`dispose()` on unmount is safe: React StrictMode mounts and unmounts at once.

## Vue 3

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

For a stream, append inside the `for await` loop; `break` cancels the Python generator.

## Packaging a frontend app

`neutralino build` ships the built frontend folder inside `app/`; the bundle needs no Node at run time.
`--bundle` (a `resources.neu` archive) needs Node at build time (see neutralino-packaging).

## Checks that exist

The framework's source repository (not the wheel) type-checks a framework-style TypeScript consumer of
the declarations and runs a framework-free page against the real runtime. Vue and Svelte snippets above are documented patterns, not separately built examples.
