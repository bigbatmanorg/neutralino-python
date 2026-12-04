import { defineConfig } from 'vite';
import react from '@vitejs/plugin-react';

export default defineConfig({
  plugins: [react()],
  // The Python SDK serves dist/ as the document root: keep asset URLs relative.
  base: './',
  build: { outDir: 'dist', emptyOutDir: true },
});
