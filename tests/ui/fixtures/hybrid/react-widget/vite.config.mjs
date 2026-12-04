// Build: npx vite build --config tests/ui/fixtures/hybrid/react-widget/vite.config.mjs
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
    lib: { entry: here('./Widget.jsx'), formats: ['es'], fileName: () => 'widget.mjs' },
    rollupOptions: { external: shared },
  },
});
