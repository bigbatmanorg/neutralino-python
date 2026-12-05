// Second compiled entry: the Designer page (designer/), over the same renderer
// adapter sources (`@renderer` alias into renderer/src). Same output settings
// and licence plugin as the renderer, so the build is reproducible and its
// bundled packages are known. Output stays outside the package: the asset
// staging copies it to src/neutralino/_data/designer with neutralino.js.
import { defineConfig } from 'vite';
import react from '@vitejs/plugin-react';
import { fileURLToPath } from 'node:url';
import { bundledPackages } from './vite.renderer.config';

const at = (p: string) => fileURLToPath(new URL(p, import.meta.url));

export default defineConfig({
  root: at('./designer'),
  plugins: [react(), bundledPackages()],
  base: './',
  resolve: {
    alias: {
      '@bridge': at('./src/neutralino/frontend/python-bridge.mjs'),
      '@renderer': at('./renderer/src'),
    },
  },
  build: {
    outDir: at('./build/designer'),
    emptyOutDir: true,
    target: ['es2022', 'safari16'],
    cssTarget: ['safari16'],
    chunkSizeWarningLimit: 4000,
    sourcemap: false,
    manifest: 'vite-manifest.json',
    rollupOptions: { output: { entryFileNames: 'assets/[name]-[hash].js', chunkFileNames: 'assets/[name]-[hash].js', assetFileNames: 'assets/[name]-[hash][extname]' } },
  },
});
