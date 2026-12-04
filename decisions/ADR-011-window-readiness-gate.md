# ADR-011 Window readiness gate for window.* calls

Status: accepted (2026-12-03)

## Evidence
`main.cpp`: `__startServerAsync()` and `__initExtra()` (auth export, extension spawn) run before `__startApp()` creates the window (`window::init` -> `__createWindow`). Every `window.*` controller dereferences `nativeWindow`. Calling `window.setTitle` right after the auth file appeared crashed the runtime with SIGSEGV (exit -11) in `tests/integration/test_transport_native.py` during development; the same call after the page connected succeeds.

## Decision
`AsyncClient` keeps a *window ready* flag. `window.*` wrappers wait (bounded by the call timeout, default startup timeout) until the flag is set; it is set by any event that proves the window exists: `appClientConnect`, `windowShow`, `windowFocus`, `windowBlur`, `windowMaximize`, `windowMinimize`, `windowRestore`, `windowFullScreenEnter/Exit`, or explicitly by the SDK. SDK-launched window-mode applications start with the flag cleared; `AsyncClient.connect`/`from_stdin` decide automatically (ADR-012: spawned extensions connect before the window exists). The raw `invoke_native` escape hatch is not gated.

## Consequences
A window-mode app whose page never connects and whose window never maps (hidden window, no client library) cannot use `window.*` until `mark_window_ready()` is called; the error says so.
