// Copies the SDK's frontend files into this Vite project (run by `npm run
// prepare-bridge`, and automatically before `dev` and `build`):
//   python-bridge.mjs   -> src/bridge/python-bridge.mjs   (bundled by Vite)
//   python-bridge.d.ts  -> src/bridge/python-bridge.d.mts (types for the .mjs import)
//   neutralino.js       -> public/neutralino.js           (served as-is; must stay a
//                          classic script so the runtime can prepend its globals)
// Inside the neutralino-python repository they come from its src/neutralino;
// anywhere else (an exported example) from the installed package, through
// `neutralino frontend export` (the `neutralino` command must be on PATH).
// The copies are generated, so they are git-ignored.
import { execFileSync } from 'node:child_process';
import { copyFileSync, existsSync, mkdirSync, mkdtempSync, rmSync } from 'node:fs';
import { tmpdir } from 'node:os';
import { dirname, join, resolve } from 'node:path';
import { fileURLToPath } from 'node:url';

const here = dirname(fileURLToPath(import.meta.url));
const project = resolve(here, '..');
const repoSdk = resolve(project, '../../../src/neutralino');

let copies;
let cleanup = () => {};
if (existsSync(join(repoSdk, 'frontend', 'python-bridge.mjs'))) {
  copies = [
    [join(repoSdk, 'frontend/python-bridge.mjs'), 'src/bridge/python-bridge.mjs'],
    [join(repoSdk, 'frontend/python-bridge.d.ts'), 'src/bridge/python-bridge.d.mts'],
    [join(repoSdk, 'templates/default/frontend/neutralino.js'), 'public/neutralino.js'],
  ];
} else {
  const out = mkdtempSync(join(tmpdir(), 'neutralino-bridge-'));
  cleanup = () => rmSync(out, { recursive: true, force: true });
  execFileSync('neutralino', ['frontend', 'export', out, '--with-client', '--force'], { stdio: 'inherit' });
  copies = [
    [join(out, 'python-bridge.mjs'), 'src/bridge/python-bridge.mjs'],
    [join(out, 'python-bridge.d.mts'), 'src/bridge/python-bridge.d.mts'],
    [join(out, 'neutralino.js'), 'public/neutralino.js'],
  ];
}

try {
  for (const [from, to] of copies) {
    const target = resolve(project, to);
    mkdirSync(dirname(target), { recursive: true });
    copyFileSync(from, target);
    console.log(`copied ${from} -> ${to}`);
  }
} finally {
  cleanup();
}
