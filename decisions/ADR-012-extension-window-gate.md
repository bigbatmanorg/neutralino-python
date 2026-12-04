# ADR-012 Automatic window gate for extensions

Status: accepted (2026-12-03). Refines ADR-011.

## Evidence
A runtime-spawned extension (`AsyncClient.from_stdin()`) connects about 46 ms after launch. Calling `window.getTitle` right after connecting crashed the runtime with SIGSEGV in 8 of 8 trials (the window is created after extensions are spawned, `main.cpp`). Measurement script results recorded in `reports/PROGRESS.md` (P06); regression test `tests/integration/test_extension_window_gate.py`.

## Decision
`AsyncClient.connect(..., window_ready=None)` (the default, also used by `from_stdin`/`from_auth_file`) decides the initial gate state:
1. `app.getConfig().defaultMode` (CLI `--mode` overrides are already applied by the runtime) is not `window` -> open (window routes answer "Discarded" and cannot crash).
2. The `clientConnect` event the runtime sends when our socket opens carries the total connection count; if it exceeds the number of connected extensions (`extensions.getStats`), a page is connected, so the window exists -> open.
3. Otherwise closed until `appClientConnect`, `windowShow`, `windowFocus` or another window event arrives.
If `app.getConfig` is refused by `nativeAllowList`/`nativeBlockList` (`NE_RT_NATPRME`/`NE_RT_APIPRME`), the mode is treated as unknown and handled as window mode (steps 2-3); a warning is logged. Only events from the runtime (`source == "native"`) open the gate; a local `events.dispatch` does not.

`AsyncApplication` and managed windows pass `window_ready=False` (fresh runtime, they wait for the events). With the gate, the 8-trial experiment and the regression test succeed and the runtime stays alive.

## Consequences
An extension whose runtime window never maps and whose page never loads the client keeps `window.*` waiting until the call timeout, then gets `NotReadyError` (explicit) instead of crashing the runtime. `client.mark_window_ready()` overrides.
