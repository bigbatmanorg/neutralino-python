import { defineConfig } from 'vite';
import react from '@vitejs/plugin-react';

// base './': the SDK serves dist/ from the runtime's document root; no CDN imports.
export default defineConfig({ base: './', plugins: [react()], build: { outDir: 'dist', emptyOutDir: true } });
