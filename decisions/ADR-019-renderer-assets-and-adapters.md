# ADR-019 Renderer build, packaged assets and custom adapters

Status: accepted (2026-12-04, P00 gate).

## Decision
1. **One npm workspace** (root `package.json`/lock, PMO pins). `renderer/` is built by
   Vite (`vite.renderer.config.ts`, target es2022/safari16 for WebKitGTK) into
   `build/renderer`, then `tools/build_assets.py` stages it as package data in
   `src/neutralino/_data/renderer/` with `manifest.json` (per-file SHA-256, source
   digest, build id). `--check` fails on missing, modified, unexpected or stale files.
   Staged assets are build output (git-ignored); the sdist and wheel carry them, so
   installing from either needs no Node.
2. **Bridge identity.** The renderer bundles the canonical
   `src/neutralino/frontend/python-bridge.mjs` (alias `@bridge`); the official client
   `neutralino.js` is copied from the SDK template.
3. **Staging.** At start an app composes renderer + its own trusted CSS/JS/files into a
   content-addressed read-only directory under the user cache (`ui-stage/<digest>`),
   never writing into the installed package. Same content → same directory.
4. **CSP.** `default-src 'self'; script-src 'self' 'sha256-<importmap>'; style-src 'self'
   'unsafe-inline'` (Mantine CSS variables and style props), `connect-src` loopback
   WebSocket, `object-src 'none'`, `frame-src 'none'`. No `unsafe-eval`.
5. **Shared modules for compiled adapters.** The page import map resolves
   `react`, `react/jsx-runtime`, `react-dom`, `react-dom/client`, `@mantine/core`,
   `@mantine/hooks` to generated shims re-exporting the renderer's instances
   (`window.NeutralinoUI`). A React component compiled with those externals shares
   React (hooks work) and the Mantine provider/theme. Verified in WebKitGTK 2.54.
6. **Plain JS adapters**: `NeutralinoUI.registerComponent(name, () => ({mount(el, props,
   emit), update(props), command(name, data), dispose()}))`; React:
   `registerReactComponent(name, Component)`. Python side: `ui.CustomComponent(name,
   props=..., on_event=...)`, `.send()/.request()`.
7. **Charts** lazy-load `@mantine/charts` (separate chunk).

## Consequences
Initial renderer ≈ 2.1 MB uncompressed (largest chunk 1.05 MB). Applications' compiled
React modules must externalize the shared specifiers above (template provided in P05).
