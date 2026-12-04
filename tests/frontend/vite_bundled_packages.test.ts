// The renderer's bundled-package plugin (vite.renderer.config.ts) on a Windows
// checkout: Vite reports module ids with forward slashes ("D:/a/repo/...")
// while the repository path comes from fileURLToPath with backslashes.
// CI run 47421663194 listed every own source as an "unattributed bundled module".
import { test } from 'node:test';
import assert from 'node:assert/strict';
import { bundledPackages } from '../../vite.renderer.config.ts';

function graph(repo: string, ids: string[]): { packages: { root: string }[]; unknown: string[] } {
  const modules = Object.fromEntries(ids.map((id) => [id, { renderedLength: 1 }]));
  let source = '';
  const plugin = bundledPackages(repo) as unknown as {
    generateBundle(this: unknown, options: unknown, bundle: unknown): void;
  };
  plugin.generateBundle.call(
    { emitFile: (f: { source: string }) => { source = f.source; } },
    {},
    { 'assets/main.js': { type: 'chunk', fileName: 'assets/main.js', modules } },
  );
  return JSON.parse(source);
}

test('own sources of a Windows checkout are not unattributed', () => {
  const g = graph('D:\\a\\repo\\', [
    'D:/a/repo/renderer/src/main.tsx',
    'D:/a/repo/src/neutralino/frontend/python-bridge.mjs',
    'D:/a/repo/node_modules/react/index.js',
  ]);
  assert.deepEqual(g.unknown, []);
  assert.deepEqual(g.packages.map((p) => p.root), ['node_modules/react']);
});

test('a module outside the repository stays unattributed', () => {
  const g = graph('/home/u/repo/', ['/home/u/elsewhere/x.js', '/home/u/repo/renderer/src/main.tsx']);
  assert.deepEqual(g.unknown, ['"/home/u/elsewhere/x.js"']);
});
