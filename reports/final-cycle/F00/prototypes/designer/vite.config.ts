// F00 design-host prototype build: a second Vite entry over the SAME renderer
// sources (aliases into renderer/src), output outside the package.
import { defineConfig } from 'vite';
import react from '@vitejs/plugin-react';
import { fileURLToPath } from 'node:url';

const at = (p: string) => fileURLToPath(new URL(p, import.meta.url));
const repo = at('../../../../../');

export default defineConfig({
  root: at('./'),
  plugins: [react()],
  base: './',
  publicDir: `${repo}examples/react/frontend/public`,
  resolve: {
    alias: {
      '@bridge': `${repo}src/neutralino/frontend/python-bridge.mjs`,
      '@renderer': `${repo}renderer/src`,
    },
  },
  build: {
    outDir: `${repo}build/f00-designer`,
    emptyOutDir: true,
    target: ['es2022', 'safari16'],
    chunkSizeWarningLimit: 8000,
  },
});
