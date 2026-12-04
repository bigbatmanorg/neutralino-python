# ADR-015 Bundle mode: the runtime reads its config from inside resources.neu

Status: accepted (2026-12-03)

## Evidence
`settings::init()` loads `neutralino.config.json` through `resources::getFile()`, and in bundle mode (`--res-mode=bundle`) that reads only from inside the archive (`resources.cpp::__getFileFromBundle`, no filesystem fallback). `--config-file` only renames the file looked up inside the bundle. The CLI overrides (`settings.cpp`, table of `--enable-extensions`, `--export-auth-info`, ...) cannot set the `extensions` list or `globalVariables`. So for `Application(resources="x.neu")` the per-instance config the SDK stages (random extension id, forced flags, `PYTHON_EXTENSION_ID`) is ignored; with an arbitrary bundle the runtime rejects the backend's connection (HTTP 400). Reproduced natively with a genuine `neu`-packed bundle (`tests/integration/test_resources_bundle_native.py`).

## Decision
- Bundles are built for the SDK: `neutralino build --bundle` packs `config.bundle_config(project config)`: the user's keys kept, `enableServer/enableNativeAPI/enableExtensions/exportAuthInfo` forced, the fixed backend id `org.neutralinopython.backend` (`config.BUNDLE_EXTENSION_ID`) listed, and `globalVariables.PYTHON_EXTENSION_ID` set to it.
- `AsyncApplication` uses that id by default when its resources are a `*.neu` bundle (an explicit `extension_id=` still wins). Managed windows of a bundled app reuse it: each window is its own runtime, so the id is unambiguous per runtime.
- A bundle whose config is not SDK-compatible fails at startup with an actionable `StartupError` naming the required keys and id, never a bare HTTP 400.
- A built bundle app's launcher sets `NEUTRALINO_RESOURCES` to `app/resources.neu`, which `Application` uses instead of its `resources` argument, so the same `app.py` runs from sources (directory) and from the build (bundle).
- The SDK never reads or writes the archive format itself; packing stays with the official `neu` at build time.

## Consequences
In bundle mode the config is fixed at build time: settings passed to `Application(config=..., title=...)` that the runtime reads from the config do not apply (window title etc. come from the bundle); `--window-*` arguments still do. Parallel instances of one bundled app use the same extension id, each against its own runtime.
