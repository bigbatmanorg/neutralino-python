// F00 terminal probe page: xterm.js from this folder's node_modules (build time only).
import { defineConfig } from 'vite';
import { fileURLToPath } from 'node:url';

const at = (p: string) => fileURLToPath(new URL(p, import.meta.url));
const repo = at('../../../../../');
export default defineConfig({
  root: at('./'),
  base: './',
  publicDir: `${repo}examples/react/frontend/public`,
  resolve: { alias: { '@bridge': `${repo}src/neutralino/frontend/python-bridge.mjs` } },
  build: { outDir: `${repo}build/f00-terminal`, emptyOutDir: true, target: ['es2022', 'safari16'] },
});
