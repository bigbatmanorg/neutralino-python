// Development only: compiles src/Widget.jsx to ../components/widget.mjs.
// The shared modules stay external; the renderer's import map provides them.
import { defineConfig } from 'vite';
import react from '@vitejs/plugin-react';
import { fileURLToPath } from 'node:url';

const here = (p) => fileURLToPath(new URL(p, import.meta.url));
const shared = ['react', 'react/jsx-runtime', 'react-dom', 'react-dom/client', '@mantine/core', '@mantine/hooks'];

export default defineConfig({
  plugins: [react()],
  build: {
    outDir: here('../components'),
    emptyOutDir: false,
    target: 'es2022',
    lib: { entry: here('./src/Widget.jsx'), formats: ['es'], fileName: () => 'widget.mjs' },
    rollupOptions: { external: shared },
  },
});
