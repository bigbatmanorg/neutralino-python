// Build: npx --no-install vite build --config tests/ui/fixtures/adapters/react-probe/vite.config.mjs
// The shared modules are external: the page's import map resolves them to the
// renderer's own React, ReactDOM and Mantine instances.
import { defineConfig } from 'vite';
import react from '@vitejs/plugin-react';
import { fileURLToPath } from 'node:url';

const here = (p) => fileURLToPath(new URL(p, import.meta.url));
const shared = ['react', 'react/jsx-runtime', 'react-dom', 'react-dom/client', '@mantine/core', '@mantine/hooks'];
export default defineConfig({
  plugins: [react()],
  build: {
    outDir: here('./dist'),
    emptyOutDir: true,
    target: 'es2022',
    minify: false,
    lib: { entry: here('./Probe.jsx'), formats: ['es'], fileName: () => 'probe.mjs' },
    rollupOptions: { external: shared },
  },
});
