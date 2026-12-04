# Portable build

`neutralino build` stages a directory you can copy to another machine of the same OS/architecture. It contains the pinned runtime (hash-checked), your app and frontend, the pure-Python `neutralino` and `websockets` packages, launchers, licences, a manifest and checksums. The target needs Python >= 3.11 and the system webview (WebKitGTK 4.1 on Linux, WebView2 on Windows); no Node and no network.

```bash
uv run neutralino runtime install
uv run neutralino build --project examples/hello_world
examples/hello_world/dist/hello-world/run.sh
```

`build_and_check.py` builds the Hello World example and verifies every file against `checksums.txt`:

```bash
uv run python examples/portable/build_and_check.py
```

Bundled resources: `neutralino build --bundle` packs the frontend into `resources.neu` with the pinned official `@neutralinojs/neu@11.8.0` (Node is needed at build time only).
