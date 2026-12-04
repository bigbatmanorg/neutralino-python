# ADR-005 Exit semantics and SDK-owned shutdown

Status: accepted (2026-12-03)

## Evidence
`reports/p00-probe-exit.json` (crash variants recorded once with `NEU_PROBE_ALLOW_CRASH=1`):
- `app.exit` in **window** mode on Linux (requested from an extension or from the page via the official client): no response, no close frame, process dies with SIGSEGV or SIGABRT ("terminate called after throwing an instance of 'websocketpp::exception' / invalid state") after ~2 s; the requested exit code is lost. `window::_close` runs `nativeWindow->terminate()` on the server thread.
- `app.exit` in **cloud** mode: immediate `std::exit(code)`, exit code preserved, no response.
- SIGTERM (window or cloud): upstream's own handler (`__signalHandler`) cleans up the tray and calls `_Exit(143)`.
- These crashes were caught by systemd-coredump on the development machine. Since then every runtime started by probes and tests runs with `RLIMIT_CORE=0`, and window-mode `app.exit` is not exercised by default.

## Decision
- `client.app.exit(code)` remains a faithful wrapper: it sends the request without expecting a response and completes when the connection closes (bounded by the call timeout); the docs carry the window-mode warning.
- SDK-owned shutdown of a backend-owned runtime: on POSIX send SIGTERM to the child handle (upstream's graceful path), wait `shutdown_grace` (5 s), then SIGKILL. On Windows: `app.exit` over the socket, wait, then `TerminateProcess` through the `Popen` handle. Exit status is reported, never inferred from a send.
- Extension-hosted mode never kills the parent runtime; `Extension.run()` returns when the socket closes.

## Consequences
`useSavedState` window geometry is not saved on SDK-initiated shutdown (upstream saves it only in `_close`). Documented.
