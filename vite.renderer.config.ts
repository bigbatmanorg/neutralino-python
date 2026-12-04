import { defineConfig, type Plugin } from 'vite';
import react from '@vitejs/plugin-react';
import { fileURLToPath } from 'node:url';
import { relative } from 'node:path';

const at = (p: string) => fileURLToPath(new URL(p, import.meta.url));
const repo = at('./');

// Every npm package whose code or CSS ends up in an emitted chunk, derived
// from the bundler's own module graph (not a hand list). tools/build_assets.py
// turns it into the licence manifest and installs the licence texts.
// Virtual helper modules injected by the toolchain map to the package that
// supplies their code.
const VIRTUAL: [RegExp, string][] = [
  [/^\0?vite\//, 'node_modules/vite'],
  [/^\0?rolldown\//, 'node_modules/rolldown'],
];
// Module ids use forward slashes on every OS; the repository path from
// fileURLToPath has backslashes on Windows, so both are compared as POSIX.
const posix = (p: string) => p.split('\\').join('/');
export function bundledPackages(repoDir: string = repo): Plugin {
  const root = posix(repoDir);
  return {
    name: 'neutralino-bundled-packages',
    apply: 'build',
    generateBundle(_options, bundle) {
      const pkgs = new Map<string, Set<string>>();
      const unknown = new Set<string>();
      const add = (root: string, chunk: string) => {
        if (!pkgs.has(root)) pkgs.set(root, new Set());
        pkgs.get(root)!.add(chunk);
      };
      for (const out of Object.values(bundle)) {
        if (out.type !== 'chunk') continue;
        for (const [id, info] of Object.entries(out.modules)) {
          const clean = posix(id.split('?')[0]);
          const css = /\.css$/.test(clean);
          if (info.renderedLength === 0 && !css) continue;
          const i = clean.lastIndexOf('/node_modules/');
          if (i >= 0) {
            const rest = clean.slice(i + 14).split('/');
            const name = rest[0].startsWith('@') ? `${rest[0]}/${rest[1]}` : rest[0];
            add(posix(relative(root, clean.slice(0, i + 14) + name)), out.fileName);
            continue;
          }
          if (clean.startsWith(root) && !clean.includes('\0')) continue; // our own sources
          const v = VIRTUAL.find(([re]) => re.test(clean));
          if (v) add(v[1], out.fileName);
          else unknown.add(JSON.stringify(clean.replace(/\0/g, '\\0')));
        }
      }
      const packages = [...pkgs.keys()].sort().map((root) => ({ root, chunks: [...pkgs.get(root)!].sort() }));
      this.emitFile({
        type: 'asset',
        fileName: 'bundle-packages.json',
        source: JSON.stringify({ packages, unknown: [...unknown].sort() }, null, 1) + '\n',
      });
    },
  };
}

// The renderer is served by the Neutralino runtime from the app's staged
// resources: relative asset URLs, no CDN, deterministic file names.
export default defineConfig({
  root: at('./renderer'),
  plugins: [react(), bundledPackages()],
  base: './',
  resolve: { alias: { '@bridge': at('./src/neutralino/frontend/python-bridge.mjs') } },
  build: {
    outDir: at('./build/renderer'),
    emptyOutDir: true,
    target: ['es2022', 'safari16'],
    cssTarget: ['safari16'],
    chunkSizeWarningLimit: 4000,
    sourcemap: false,
    manifest: 'vite-manifest.json',
    rollupOptions: { output: { entryFileNames: 'assets/[name]-[hash].js', chunkFileNames: 'assets/[name]-[hash].js', assetFileNames: 'assets/[name]-[hash][extname]' } },
  },
});
