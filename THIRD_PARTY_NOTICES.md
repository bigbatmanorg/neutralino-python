# Third-party notices

| Component | Use | Licence | Where |
|---|---|---|---|
| websockets (>= 13) | runtime dependency of the SDK; vendored into `neutralino build` output | BSD-3-Clause | https://github.com/python-websockets/websockets |
| Neutralinojs core v6.11.0 | the runtime binary; downloaded by `neutralino runtime install` and copied into builds, never vendored in this repository | MIT, with bundled third-party notices (websocketpp, asio, nlohmann/json, base64, infoware, hwinfo, efsw, tinyprocess, clip, portable-file-dialogs, httplib, mbedtls, easylogging, webview, tray, trashcan, platform_folders, postject) | `src/neutralino/_data/LICENSE.neutralinojs` (full text, installed next to every cached or built binary) |
| Neutralinojs client (neutralino.js) v6.11.0 | unmodified copy in the scaffold template and examples | MIT | `src/neutralino/_data/LICENSE.neutralino-js-client` |
| @neutralinojs/neu 11.8.0 | optional build-time tool for `--bundle` (not shipped) | MIT | https://github.com/neutralinojs/neutralinojs-cli |
| UI renderer bundle (React, ReactDOM, Mantine, Tabler icons, DOMPurify, dayjs, recharts/d3/victory-vendor, CodeMirror/Lezer, Tiptap/ProseMirror, dnd-kit, embla-carousel, marked, rrule, Vite/rolldown runtime helpers, ...: 139 npm packages plus neutralino.js) | compiled into `neutralino/_data/renderer` (shipped in the wheel and sdist) | MIT (125), ISC (9), BSD-3-Clause (3), 0BSD (1), `MIT AND ISC AND BSD-3-Clause` (victory-vendor), `MPL-2.0 OR Apache-2.0` (DOMPurify, used under Apache-2.0) | `neutralino/_data/renderer/LICENSES/packages.json` (licence manifest generated from the bundler's module graph by `tools/build_assets.py`) and one directory of licence texts per package next to it. Four MIT packages ship no licence file; their texts are reviewed supplements (`tools/licences/`, maintenance issue LIC-002). |
| React, Vite, TypeScript and the rest of the root `package.json` dev dependencies | build-time only (renderer, `examples/react`) | MIT / Apache-2.0 | `package-lock.json`, `examples/react/frontend/package-lock.json` |

Bundled renderer licences are checked on every build: `tools/build_assets.py`
fails when a package in the bundle has a licence outside the allow list (MIT,
ISC, BSD-2-Clause, BSD-3-Clause, Apache-2.0, 0BSD; SPDX `OR`/`AND` evaluated)
or no licence text, and `tools/build_assets.py --check` re-validates the
packaged licence manifest.
