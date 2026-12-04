# Final pre-release audit (Linux x86_64)

Date: 2026-12-03. Audited commit: `b29e5f7` (branch `main`). Scope: Linux x86_64 only
(Debian 13, KDE Plasma Wayland/XWayland, WebKitGTK 4.1); Windows/macOS/arm64 issues are noted as
`[PORTABILITY]` only. Pinned upstream: core/client v6.11.0 (`.upstream/core`, `.upstream/client`,
binary `~/.cache/neutralino-python/runtime/6.11.0/linux-x86_64/neutralino-linux_x64`).

Method: eight independent area audits (transport/events/sync facade, RPC + JS companion,
supervisor/application/windows/config, native API wire fidelity, tooling/packaging, tests and
evidence, security (spec 08) cross-cut, examples/docs/explorer), each told to treat every report,
ADR, docstring and commit message as unverified and to confirm findings by running code. The
auditors were read-only and did not start the runtime; mutation tests ran in scratch copies.
The coordinator re-ran every critical/high reproduction independently and ran all NEEDS-NATIVE
probes itself under the test harness (private Xvfb, sandbox HOME/XDG, no session D-Bus), one at
a time, with the leak check empty afterwards.

Status values: **CONFIRMED** = reproduced (command given; "scratch" scripts used a fake runtime or a
`/bin/sh` stand-in that writes an auth file, unless marked *native*); **REASONED** = from source,
not reproduced. The "Status" column gives the fixing commit (Phase 2).

## Baseline gate (before any change)

| Command | Result |
|---|---|
| `./tools/check_all.sh -rs` (Python 3.13.5) | ruff, format, pyright strict (0 errors), inventory, generator, explorer, upstream scan, contracts: ok; pytest **635 passed, 1 skipped** (opt-in Wayland smoke) in 95.8 s; exit 0 |
| `uv run --python 3.11 pytest` with a private venv (`UV_PROJECT_ENVIRONMENT=<scratch>/venv311`) | **635 passed, 1 skipped** in 95.2 s; exit 0 |
| Leftovers after both runs | none added by these runs (see EVIDENCE-1 for older leftovers on the machine) |

Note: running `uv run --python 3.11 pytest` against the shared project `.venv` swaps that venv to
3.11; a concurrent `uv run` swaps it back mid-run (first attempt here: 6 spurious failures). Use a
separate `UV_PROJECT_ENVIRONMENT` for the 3.11 run.

Unit + protocol only (`NEUTRALINO_SKIP_NATIVE=1`): 549 passed. Node companion tests: 19 passed.

## Known-context claims checked

| Claim | Verdict | Evidence |
|---|---|---|
| Bundle mode reads `neutralino.config.json` only from inside `resources.neu` (ADR-015) | **Confirmed**, with a nuance: if the bundle cannot be loaded, `resources::init()` falls back to directory mode | `main.cpp:194-195` (resources before settings), `settings.cpp:65`, `resources.cpp:208-230` (`__getFileFromBundle`, no fs fallback) |
| Window-mode `app.exit` crashes the Linux runtime (ADR-005) | **Consistent with source** (`app.cpp:29-41` -> `window::_close` -> `nativeWindow->terminate()` on the server thread); crash recorded in `reports/p00-probe-exit.json`; not re-run (would crash a runtime) | source + earlier probe |
| Early `window.*` calls crash; gated (ADR-011/012) | **Confirmed** from source order (`main.cpp:269-272`: server and extensions before `__startApp`); gate behaviour natively tested (`test_extension_window_gate.py`) | source + native test |
| Permission lists apply to the extension like the page (ADR-006) | **Confirmed** (`router.cpp:207` checks every message); natively tested | source + native test |
| No TCP_NODELAY (ADR-013) | **Confirmed**: no `no_delay` option set anywhere in `server/` | grep |
| Runtime does not check `Origin` | **Confirmed** (`neuserver.cpp:295-318` checks Host, connect token, extension id only) and *native*: a foreign-Origin WebSocket with a valid token made native calls | `native_token_over_http.py` (SECURITY-2) |
| "Runtime rejects non-localhost Host" (docs/security.md, reports/security.md) | **Refuted for HTTP**: the Host check applies only to the WebSocket upgrade; the HTTP resource server accepts any Host | *native* (SECURITY-2) |
| "commandAllowList rejects shell metacharacters" (ADR-006, docs) | **Refuted**: double-quoted `$(...)` and backticks pass and run | *native* (SECURITY-4) |
| 104 native-verified / 34 route-exercised-only entries | Counts **reproduce** from the recorded run; but the verdict machinery over-states (EVIDENCE-3, EVIDENCE-5) | recomputation |
| SIGKILLed Python orphans its runtime | **Confirmed** (LIFECYCLE-8); PR_SET_PDEATHSIG is safe only if `fork()` happens on a thread that lives as long as the runtime (it currently happens on an `asyncio.to_thread` executor worker, whose exit would kill the runtime) | scratch `exp5_sigkill_orphan.py`, `pdeathsig_child.py` |

## Findings

Counts after de-duplication: **1 critical, 9 high, 37 medium, 25 low** (72; plus one portability note). Duplicates found by
more than one auditor are listed under one id with the others in brackets.

### Critical

| Id | File:line | Spec clause | Failure scenario | Evidence | Status |
|---|---|---|---|---|---|
| LIFECYCLE-4 | `src/neutralino/windows.py:76-86, 195-214` | 02 "Parent exit closes owned windows only"; 08 "no orphan owned process" | A managed window's page calls an exposed async handler that does `await app.windows.get(ctx.window).close()`. `close()` marks the window closed and forgets it before stopping its runtime; the endpoint then cancels the handler task (it belongs to that window's session), so the stop never runs. `app.shutdown()` iterates only tracked windows: the window's runtime keeps running after the app is gone. | CONFIRMED: scratch `exp11_window_close_from_its_handler.py` -> `window runtime alive: True` after `app.shutdown()` | fixed e7b04f8 (+ wait_closed 36fa6a1) |

### High

| Id | File:line | Spec clause | Failure scenario | Evidence | Status |
|---|---|---|---|---|---|
| LIFECYCLE-1 | `src/neutralino/supervisor.py:43-75` | 02 "Only terminate child processes owned by this application"; 09 T11 "no unrelated process kill" | A forked child (`multiprocessing` fork pool leaving its `with`, or any `os.fork()` child that exits normally) inherits `_LIVE`, `_ROOTS`, the atexit hook and the SIGTERM handler; inherited Popen objects report "alive", so the child SIGTERMs the **parent's** runtime and deletes its instance root. | CONFIRMED: scratch `exp7c_fork_exit.py` -> `runtime exit_code: -15 root exists: False` | fixed e7b04f8 |
| LIFECYCLE-2 | `src/neutralino/supervisor.py:276-285` | 02 "Close/dispose idempotent"; 12 "Keep loop ownership and thread join logic explicit" | If the program exits without `shutdown()` (exception after `start()`), `_wait_exit` blocks a non-daemon executor thread in `proc.wait()`; `concurrent.futures`' exit hook joins it before atexit runs, so the interpreter hangs until the runtime exits by itself (forever for a hidden window) and the atexit cleanup never runs. | CONFIRMED: scratch `exp2_sync_exit_without_shutdown.py stand-in 8` -> process exits only after the stand-in's 8 s lifetime | fixed e7b04f8 |
| LIFECYCLE-3 | `src/neutralino/application.py:537-599`; `src/neutralino/rpc.py:829-835` | 02 "Close/dispose idempotent and safe"; 12 "Test ... close from callback" | `await app.shutdown()` (or `restart()`) inside an async exposed handler: the endpoint's `close()` cancels the handler's own task mid-teardown; the app stays STOPPING, the runtime alive, `run()` never returns. | CONFIRMED: scratch `exp10_shutdown_from_async_handler.py` -> `state STOPPING, run() returned: False, runtime alive: True` after 8 s | fixed e7b04f8 |
| LIFECYCLE-5 | `src/neutralino/application.py:791, 826-829` | 12 "`restart()`"; 09 T14 | Sync `Application.restart()` keeps `self._client` bound to the old session: `app.window`, `app.computer`, ... raise `NotReadyError ... session is CLOSED` after a successful restart. | CONFIRMED: scratch `exp4_sync_restart_stale_client.py` | fixed e7b04f8 |
| RPC-1 | `src/neutralino/frontend/python-bridge.mjs:253-260, 393-396, 421-431, 462, 471-473` | 05 "still enforce local timeouts"; 06 "dispose all ... pending promises" | Companion awaits `Neutralino.extensions.dispatch` before its own deadline. The official client queues dispatch forever while the extension is disconnected (`client/src/api/extensions.ts:22-27`) and the runtime never answers an unparseable frame (lone surrogate). Then `invoke`/`stream`/`discover`/`emit` ignore `timeoutMs`, `AbortSignal`, `dispose()` and `streamIdleMs`. | CONFIRMED: `node js_findings.mjs` -> "STILL PENDING after 1500 ms" with `timeoutMs:200`, after abort, after dispose | fixed b7be3cf |
| API-1 | `src/neutralino/api/_custom.py:612-621, 704, 772` | 03 "updater ... reproduce pinned semantics"; ADR-009 "never leave a truncated bundle" | Update server advertises `Content-Length: 4096`, closes after 1000 bytes: `resp.read()` returns 1000 bytes, the SDK writes and `filesystem.move`s them over the real bundle and reports success. `BadStatusLine`/`IncompleteRead` escape as raw `http.client` exceptions. | CONFIRMED: scratch `truncated_update.py` -> `install: returned success`, then `filesystem.move` | fixed 4de62c2 |
| TOOLING-1 | `src/neutralino/devtools.py:768-781, 824-850` | 07 "no zombie processes"; 02 "Handle Ctrl-C" | `neutralino run --watch`: the app runs in its own session; the final `stop_app()` runs after the signal handlers are restored and sends one SIGINT with a 10 s wait. A second Ctrl-C (or SIGTERM) in that window exits the watcher without terminating/killing the app: app and runtime keep running. | CONFIRMED: scratch `watch_double_ctrlc.py int` -> `watcher exit 1`, `ORPHAN: app ... still running` (also `term`) | fixed b834c30 |
| SECURITY-4 [DOCS-1] | `docs/security.md:10`; `reports/security.md:15`; `decisions/ADR-006...md`; `src/neutralino/api/os.py:34-35` (generated note); `examples/api_explorer/README.md` | 08 "document real semantics, do not claim guarantees not enforced upstream" | Docs say `commandAllowList` rejects shell metacharacters. Upstream `tokenizeCommand` only rejects them outside quotes; `/bin/sh -c` then runs `echo "$(id -u)"` with `commandAllowList: ["echo"]`. | CONFIRMED *native*: `native_command_allowlist.py` -> stdOut `1000` for `echo "$(id -u)"`; unquoted form refused (`NE_OS_CMDNALW`) | fixed 4832764 (docs, ADR-006) + 4de62c2 (generated docstrings) |
| SECURITY-2 | `docs/security.md:9`; `reports/security.md:10, 43` (SDK claims); upstream `neuserver.cpp:237-257`, `router.cpp:442-463` | 08 "do not claim guarantees not enforced upstream"; "do not expose tokens ... beyond official runtime requirements" | The runtime's HTTP server has no Host check and URL-decodes `..%2f` without normalising: any local process (any user) that finds the port can read any file the app user can read; `/__neutralino_globals.js` serves the token to the first requester (browser mode; always with `tokenSecurity:"none"`), which then allows foreign-Origin native calls. SDK docs claim Host rejection and mention no mitigation. Upstream defect: the SDK can only document it and keep `tokenSecurity: one-time` + window mode. | CONFIRMED *native*: `native_token_over_http.py` -> HTTP 200 with `Host: evil.example`; `traversal_read_file_outside_root: true` in window and browser mode; token served and foreign-Origin `os.getEnv` succeeded for `tokenSecurity:"none"` and browser mode | documented 4832764 (upstream defect, ADR-016; SDK refuses tokenSecurity other than one-time, e7b04f8) |

### Medium

| Id | File:line | Spec clause | Failure scenario | Evidence | Status |
|---|---|---|---|---|---|
| TRANSPORT-1 | `src/neutralino/client.py:154-181` | 02 "READY = ... verified with supported harmless call"; ADR-006 | Default `window_ready=None` (Extension, `from_stdin`, `from_auth_file`) calls `app.getConfig`; with a minimal `nativeAllowList` the extension cannot connect at all (`NE_RT_NATPRME`), and the guide does not list the route. | CONFIRMED: scratch `s10_getconfig_blocked.py` | fixed 6aed688 |
| TRANSPORT-2 | `src/neutralino/transport.py:285-302` | 03 "Close drains or fails ...; shutdown returns diagnostic" | Cancelling `Transport.close()` while the peer ignores the close frame leaves socket and reader alive indefinitely while the state says CLOSED. | CONFIRMED: scratch `s11_cancelled_close_unresponsive_peer.py` | fixed 6aed688 |
| TRANSPORT-3 | `src/neutralino/sync_client.py:69-79, 105-110` | 12 "Keep loop ownership and thread join logic explicit" | A blocking facade call racing `Client.close()`/`LoopThread.stop()`: the closed check and submit are not atomic and the wait has no timeout; a submission landing during loop teardown blocks forever (or raises a raw `RuntimeError('Event loop is closed')`). | CONFIRMED with forced timing: scratch `s06c_submit_during_loop_teardown.py` -> HUNG | fixed 6aed688 |
| TRANSPORT-4 | `src/neutralino/events.py:125-164` | 09 T05 "once/off"; 12 "close from callback" | `off()`/`unsubscribe()` from a plain-function handler raises `RuntimeError: no running event loop` (after detaching from a foreign thread); already-queued events are still delivered after unsubscribe (sync and async). | CONFIRMED: scratch `s01_off_from_sync_handler.py` | fixed 6aed688 |
| TRANSPORT-5 [DOCS-4] | `src/neutralino/events.py:422-433, 482-508`; `docs/guide.md:176, 209-210`; `sync_client.py:10` | 03 "shutdown returns diagnostic on uncooperative work" | `EventBus.aclose()` shuts the executor down with `wait=False` and returns `[]` while sync handlers still run; the guide calls them daemon threads, but a stuck plain handler blocks interpreter exit. | CONFIRMED: scratch `s09_aclose_sync_handler_diag.py`, `event_handler_exit.py` (hangs until killed) | fixed 6aed688 (docs 4832764) |
| TRANSPORT-6 | `src/neutralino/transport.py:170-214, 352, 494-501`; test `tests/protocol/test_transport.py` (`..._ignores_stale`) | 03 "Connection generation protects stale completions" | Close during CONNECTING then a second `open()`: the first open overwrites `self._ws`, generation-2 calls go out on the generation-1 socket and their answers are dropped. The test named for this never produces a stale frame (mutant with the check removed survives). Latent: the SDK never reopens a Transport. | CONFIRMED: scratch `s04_close_during_probe.py`; mutation M1 survived | fixed 6aed688 |
| TRANSPORT-7 | `tests/protocol/test_transport.py:275-317` | 03 "Handle fragmented UTF-8 messages correctly" | The test fragments `str` slices that are each valid UTF-8, so no code point is split; no fragmented oversize case. Behaviour itself is correct (scratch `s07` with 380 split sequences). | CONFIRMED (test gap) | fixed 6aed688 |
| RPC-2 | `src/neutralino/frontend/python-bridge.mjs:187-199, 618-638` | 06 "dispose all subscriptions and pending promises" | `dispose()` right after construction (React StrictMode mount/unmount) leaves 4 Neutralino listeners and the `pagehide` listener registered for the page's lifetime. | CONFIRMED: `node js_findings.mjs` (B) | fixed b7be3cf |
| RPC-3 | `src/neutralino/execution.py:203-217`; `src/neutralino/rpc.py:1206-1214` | 12 "sync generator advancement in executor ... wait/cleanup boundedly"; 05 "Timeout default 30 s" | Cancel/timeout while a sync generator's `next()` runs: `gen.close()` on another worker raises "generator already executing" (swallowed), so its `finally`/`with` never runs; with all workers busy the TIMEOUT error waits for the blocked thread (3.0 s instead of 0.3 s). | CONFIRMED: scratch `py_findings.py` | fixed b7be3cf |
| RPC-4 [EVIDENCE-6 MA] | `tests/unit/test_rpc.py`; `tests/frontend/bridge.test.mjs`; `reports/traceability.json` (T06/T07) | 05 binding, credit cap 64, chunk 256 KiB, gap = protocol error, first terminal wins; 09 T06/T07 | 16 of 19 protocol mutants survive the unit + node suites (Python: generation binding, credit cap, consumer overflow, bye cancelling incoming work, chunk size, late chunk, first-terminal; JS: generation, seq gap, producer credit wait, duplicate id, consumer overflow, welcome-to-hello binding, chunk size, late chunk, dispose aborting served calls). T06/T07 are reported "verified". | CONFIRMED: scratch `rpc/mutate.py` | fixed b7be3cf (+ T07 memory test 1f6b21f) |
| LIFECYCLE-6 | `src/neutralino/supervisor.py:155-158, 307-341`; `src/neutralino/application.py:601-625` | 02 "Close/dispose idempotent and safe after partial startup" | `shutdown()` during the spawn makes `start()` raise a bare `AssertionError`; two concurrent `restart()` calls leave the app STOPPED. | CONFIRMED: scratch `exp3_shutdown_during_spawn.py`, `exp9_concurrent_restart.py` | fixed e7b04f8 |
| LIFECYCLE-7 | `src/neutralino/config.py:358-377`; `src/neutralino/windows.py:141` | 02 "preserve user settings ... configure id usable for external connection" | The runtime reads `extensions`, `globalVariables`, `port` per mode (mode value wins); the SDK injects its extension id only at top level, so a user `modes.window.extensions` makes the runtime reject the backend (HTTP 400). Managed windows inherit a fixed user `port` and cannot start. | CONFIRMED *native*: `needs_native_config_modes.py` -> `ConnectionLostError ... HTTP 400`; fixed port -> `StartupError: runtime exited during startup with code 1` | fixed e7b04f8 |
| LIFECYCLE-8 | `src/neutralino/supervisor.py:189-191, 379-401` | 02 "Handle Ctrl-C and abnormal disconnect"; 08 "no orphan owned process" | SIGKILL of the Python process leaves the runtime running (reparented to the user's systemd) and the private root (with auth export if not yet connected) on disk. Known open issue. | CONFIRMED: scratch `exp5_sigkill_orphan.py` -> runtime alive, ppid 1192, root exists | fixed e7b04f8 |
| LIFECYCLE-9 | `tests/unit/test_process_ownership.py`, `test_application_lifecycle.py`, `tests/integration/test_application_native.py:104, 215` | 09 "Never substitute mock test"; T02/T11 | Mutants that survive all 541 unit/protocol tests: no SIGKILL fallback, no startup credential deadline, `start_new_session` removed, no umask, auth-file symlink/uid/staleness checks removed, `close_all` not waiting for in-flight creation, atexit hook removed. | CONFIRMED: scratch `lifecycle/mutate.py` | fixed e7b04f8 |
| API-2 | `tools/inventory/check_inventory.py:67-185`; `tests/unit/test_api_mapping.py:148-212` | 04 "Fail CI on missing/duplicate/unclassified entries"; "Every typed wrapper has parameter mapping test" | Consistent inventory edits pass every check: swapping `window.maximize`/`minimize` routes, reclassifying native entries, changing defaults, making `app.broadcast.data` required, dropping base64 decoding of `readBinaryFile`. The mapping test derives expectations from the same inventory; the scan's per-export `native_methods` are never compared. (Current wire is correct: 181 calls byte-identical to the official client.) | CONFIRMED: scratch `api/mutate.py` | fixed 4de62c2 |
| API-3 [EVIDENCE-5 part] | `tools/inventory/author_inventory.py:291-292` -> `contracts/api-inventory.json` -> `src/neutralino/api/window.py:223` | 01 R02 "classify actual platform restrictions" | `window.setMainMenu` documented "no effect on Linux GTK" but upstream inserts a GTK menu bar (`window.cpp:1366-1378`); `window.setBadge` is a silent no-op on Linux (`window.cpp:1023`, `(void)count`) and is listed as supported and "native-verified". | CONFIRMED by source | fixed 4de62c2 |
| TOOLING-2 | `src/neutralino/devtools.py:644-706` | 07 "exclude generated/cache/log dirs" | The watcher `rglob`s the whole project and filters afterwards: with a 7k-file `.venv`, one 200 ms poll takes ~600 ms; `venv/` is not excluded, so `pip install` into `./venv` restarts the app. | CONFIRMED: scratch `snap_perf.py` | fixed b834c30 |
| TOOLING-3 | `src/neutralino/devtools.py:660` | 12 "Python 3.11+" | On 3.11, `rglob` raises `FileNotFoundError` when a directory disappears mid-scan (npm install, vite rebuild), killing `run --watch` and the app. | CONFIRMED: scratch `watch_churn_311.py` (3.11: died after 0.2 s; 3.13 survived) | fixed b834c30 |
| TOOLING-4 | `src/neutralino/devtools.py:444-453, 532-552` | 07 "atomic"; "Existing app integration must not overwrite user files" | A failed `build` (e.g. `--bundle` without npx, checked after staging) deletes the previous build and leaves a directory without `manifest.json`; every later build refuses it ("not a previous neutralino build", exit 3). | CONFIRMED: scratch `build --bundle` with empty PATH | fixed b834c30 |
| TOOLING-5 | `pyproject.toml:23`; `src/neutralino/transport.py:184-193` | 01 R01 "reproducible build" | `websockets>=13.0` allowed, but the transport passes `proxy=None`, added in websockets 15; on 13/14 every connect fails with `TypeError`. | REASONED (no older wheel available offline) | fixed b834c30 |
| TOOLING-6 | `tests/unit/test_runtime_install.py:148-170`; `src/neutralino/runtime.py:137-209`; `devtools.py:430-431, 760-766` | 07 "lock concurrent installers"; 09 T10 | Mutants that pass: install file lock removed, download path (https-only, size cap) untested, `build()` accepting a non-pinned runtime, cached-binary regular-file check, archive size bounds, watch temp-dir cleanup. | CONFIRMED: scratch `tooling/mutate.py` | fixed b834c30 |
| EVIDENCE-1 | `tests/support/native.py:130-183, 299-308`; `tests/conftest.py:46-49` | 09 "temporary dirs"; user's machine hygiene | If pytest is killed (timeout, CI cancel), the private Xvfb (no parent-death signal), runtimes (own session) and sandbox dirs survive; nothing sweeps them next time. | CONFIRMED by machine state: harness Xvfb pid 3260344 (started 12:06:59, ppid = user systemd, cwd = repo) and 7 `/tmp/neutralino-py-*` roots + `/tmp/neu-sdk-test-*` sandboxes from 11:51-12:07 runs | fixed 14af2ea |
| EVIDENCE-2 | `tests/support/native.py:354-375`; `tests/conftest.py:75-80` | 09 "no orphans" evidence | Leak detector reports processes of other concurrent sessions (false positive, observed) and misses: Xvfb from earlier sessions, WebKit children, `os.spawnProcess` children (own pgid), the extension-mode example runtime (`--path=<pytest tmp>`), anything whose argv0 ends in `python`. | CONFIRMED (false positive); REASONED (false negatives) | fixed 14af2ea |
| EVIDENCE-3 | `tests/conftest.py:86-118`; `tools/coverage_report.py:69-97`; `tools/build_reports.py:159-195` | 09 "No fabricated passes" | Setup errors are dropped; teardown errors and XPASS are recorded as "passed"; neither tool reads `exit_status`. A probe run "2 passed, 1 xpassed, 2 errors" produced native-verified verdicts for the failing tests. | CONFIRMED: scratch probe in `evidence/repo-copy` | fixed 14af2ea |
| EVIDENCE-4 | `tools/build_reports.py:31-113, 198-229`; `reports/traceability.json` | 09 "Every requirement has test IDs and evidence"; "A capability not exercised is unverified" | `build_reports` never reads `api-coverage.json`: T01/R02/R05 "verified" with a manual-only and 34 route-exercised entries; T15/R01/R14 "verified" with no test touching wheel/sdist install, docs or notices; T07 "verified" without memory or credit-cap evidence; T08 focus never asserted. | CONFIRMED by reading + recomputation | fixed 14af2ea |
| EVIDENCE-5 | `tests/integration/test_api_native_core.py:85-145, 205-257`; `test_api_native_io.py:115-140, 286-305, 509-512` | 09 "A capability not exercised is unverified" | Native-verified entries whose tests assert nothing about behaviour: `window.setIcon`, `window.focus` (called only), `net.head`/`net.options` (status only, method never checked although the server records it), `getHostname`/`getMachineId` (type only), `getGPUs`/`getDisks` (pass on empty lists), `chown`/`access` (failure path only), `getPath("temp")`, `getLocaleInfo`, background `execCommand`, `getPosition`. | CONFIRMED by reading | fixed 14af2ea |
| EVIDENCE-7 | `tools/build_reports.py:278-293`; `tests/conftest.py:121-137`; `reports/platform-matrix.json` | 09 "Record actual commands, exit codes, versions, OS/arch/mode" | The Wayland row says "verified-smoke" as a literal (smoke ran before 8 later src commits); the 3.11 run is labelled "unit+protocol" though it contains native tests and predates 96 tests; result files record no command, commit or interpreter. | CONFIRMED | fixed 14af2ea (+ 0bae997, fe7daa5) |
| SECURITY-1 | `src/neutralino/config.py:51-57, 176-234`; examples without CSP; `examples/file_manager/app.py` docstring | 07 "Default ... config with explicit allowlists needed for bridge"; 08 "least-privilege native permissions" | `Application(resources=...)` with no config gives every page the full native API (no allow lists) and 6 of 8 page examples have no CSP, so an XSS is code execution. The backend shares the page's permissions (ADR-006), so a restrictive default list would also cripple the backend; this trade-off is undocumented and file_manager says "everything is confined to ROOT". | CONFIRMED (config output) | fixed 4832764 (documented deviation, ADR-017; CSP on every example page) |
| SECURITY-3 [LIFECYCLE-11] | `src/neutralino/config.py:51-57, 109-129`; `src/neutralino/application.py:404-409` | 08 "deny ... cloud ... by default"; "do not expose tokens ... beyond official runtime requirements" | Accepted silently: `tokenSecurity:"none"` (token to any local process), `defaultMode:"cloud"` (0.0.0.0), remote `url`, `enableInspector`, `commandAllowList: []` (allow-all upstream); runtime args `--config-file` (bypasses all SDK config rules), `--path`, `--mode=cloud`, `--export-auth-info=false`. | CONFIRMED (SDK side) | fixed e7b04f8 |
| SECURITY-5 [TRANSPORT-11] | `src/neutralino/transport.py:180, 340-347, 380-386` | 03 "redact ... exceptions ... crash diagnostics" | Connect token in the `url` local and access token in `frame` locals are captured by locals-capturing crash reporters (Sentry default, `rich` `show_locals`, `pytest --showlocals`) on every connect failure/timeout/disconnect. str/repr/logs are clean. | CONFIRMED: scratch `redaction.py`, `s08_redaction.py` | fixed 6aed688 |
| SECURITY-6 [DOCS-2] | `examples/api_explorer/app.py:54-132, 224-236, 345-362, 496-506` | 06 "restrict ... commands to benign fixtures; no arbitrary command ... enabled by default" | Default gates only: page writes `ls` into the temp root, chmods it, `os.setEnv("PATH", tempRoot)` (classed `runtime-state`, confirm only), then runs the `ls-temp-root` fixture: arbitrary program execution. | CONFIRMED (dispatcher level): scratch `explorer_bypass.py`, `explorer_setenv.py` | fixed 4832764 |
| SECURITY-7 | `reports/security.md:25` -> `tests/integration/test_transport_native.py:21-25` | 08 "auth file 0600"; 09 T11 | The cited test launches through the harness's own umask, not `RuntimeProcess`; removing the SDK's umask and making `.tmp` 0777 passes all unit/protocol tests. | CONFIRMED: mutation | fixed e7b04f8 |
| SECURITY-8 | `src/neutralino/supervisor.py:300-333`; `reports/security.md:34` | 08 "no orphan owned process" (claim) | Processes started with `os.spawn_process`/background `execCommand` survive `Application.shutdown()` (upstream `setpgid(0,0)` per child; runtime does not kill them). The "no orphans" test inspects only the runtime's own process group. Upstream semantics, but the claim is wrong. | CONFIRMED *native*: `native_spawn_orphan.py` -> `ALIVE` after shutdown | documented 4832764 (upstream semantics) + native test 14af2ea |
| DOCS-3 | `docs/guide.md:234`; `src/neutralino/devtools.py` (`export_frontend`) | 06 "Ship .mjs and matching .d.ts"; 09 T15 | `neutralino frontend export src/bridge` writes `python-bridge.d.ts`; TypeScript needs `.d.mts` for the `.mjs` import (TS7016). The guide says the React example uses the command; it uses its own copy script. | CONFIRMED: example's own `tsc` on a scratch copy | fixed b834c30 |
| DOCS-5 | `src/neutralino/application.py:750, 943-976`; `src/neutralino/windows.py:225-256` | 12 "Type-check public API, no blanket Any" | The blocking `Application` (spec example 1) is `Any` almost everywhere: `**kwargs: Any`, `app.window`/`app.computer` via `__getattr__`, `app.windows`, sync window handles. `titel=` / `set_titel` pass strict pyright. | CONFIRMED: pyright on scratch `typing_probe.py` | fixed e7b04f8 |
| DOCS-6 [EVIDENCE-10 part] | `tests/e2e/test_examples.py:54-107` | 09 T15 "examples run as written"; 12 "must run" | Example tests only record that a request *arrived*: long_task `crunch`/progress/cancel, file_manager read/write/mkdir/delete, monitor results/pause/cancel, hello_world page stream, multi_window `set_theme`, react `main()` and the extension_mode README command are never checked for success. | REASONED (test code) | fixed 14af2ea |
| DOCS-7 | `docs/manual-checklist.md` / `reports/manual-checklist.json` | 09 "Manual GUI test evidence includes steps" | Most desktop items need `EXPLORER_ALLOW_DESKTOP=1` (not mentioned); the trash item uses `~/...` which the explorer refuses; the drag item relies on hello_world being borderless with a drag region (it is neither); the drop item needs a config the explorer cannot take. | CONFIRMED: scratch `checklist_vs_explorer.py` | fixed 4832764 |

### Low

| Id | File:line | Failure scenario | Evidence | Status |
|---|---|---|---|---|
| TRANSPORT-8 | `src/neutralino/client.py:261-268`; `events.py:489-491` | Event streams/`wait_for` raise `ConnectionLostError` on a normal user `close()`; docs and comment say streams simply end. | CONFIRMED scratch `s05` | fixed 6aed688 |
| TRANSPORT-9 | `src/neutralino/client.py:271-273`; `transport.py:241-259` | Window gate opens on a *local* `events.dispatch("windowFocus")` (could let a `window.*` call crash the runtime); `close()` during the readiness probe ends FAILED instead of CLOSED. | CONFIRMED scratch `s12`, `s04` | fixed 6aed688 |
| TRANSPORT-10 | `src/neutralino/transport.py:352-368, 503-507` | Disconnect while calls wait for the send lock logs "Future exception was never retrieved" per call. | CONFIRMED scratch `s03` | fixed 6aed688 |
| TRANSPORT-12 | `src/neutralino/events.py:346-363` | `wait_for("*")` never matches without a predicate; matches everything with one. | CONFIRMED scratch `s09` | fixed 6aed688 |
| RPC-5 | `src/neutralino/frontend/python-bridge.mjs:288-293` | JS consumer drops all progress after one seq gap (Python producer skips a seq when a progress send fails); Python consumer tolerates gaps. | CONFIRMED node (C) | fixed b7be3cf |
| RPC-6 | `src/neutralino/rpc.py:161-227`; `python-bridge.mjs:50-113` | 9 of 76 hostile envelopes get different verdicts: JS accepts integral floats (`v:1.0`, `seq:1.0`, ...) and lone surrogates; Python raises `TypeError` (logged as ERROR) for a list/dict `kind`. All 47 shared fixtures agree. | CONFIRMED scratch `cases.py` | fixed b7be3cf |
| RPC-7 | `src/neutralino/rpc.py:810-843, 935-949` | During `close()` (up to 2 s + grace) new hellos still register peers that stay in `ep.peers`. | CONFIRMED scratch `py_findings.py` | fixed b7be3cf |
| LIFECYCLE-10 | `src/neutralino/supervisor.py:141-171` | A staging failure (unserialisable config value) leaves the root until interpreter exit. | CONFIRMED scratch `exp8` | fixed e7b04f8 |
| API-4 | `src/neutralino/api/_custom.py:601, 789-795` | `updater.install` uses a fixed 3 MiB chunk (~4.2 MB frame) regardless of `Limits.max_message_bytes`; a non-native failure (`CallTimeoutError`) leaves `<bundle>.download` and is not wrapped as `NE_UP_UPDINER`. | CONFIRMED scratch `update_limits.py` | fixed 4de62c2 |
| API-5 | `tools/inventory/author_inventory.py:1-13, 1202-1232` | The "reviewed source" of the inventory has no `--check`; nothing compares its output to `contracts/api-inventory.json` (in sync today). | CONFIRMED | fixed 4de62c2 |
| TOOLING-7 [DOCS-8] | `examples/portable/README.md:8` | Documents `dist/hello_world/run.sh`; the build writes `dist/hello-world/`. | CONFIRMED | fixed b834c30 |
| TOOLING-8 | `examples/portable/build_and_check.py:16` | Each native e2e run leaves a ~4.5 MB `/tmp/portable-*` build (18 found). | CONFIRMED | fixed b834c30 |
| TOOLING-9 | `src/neutralino/cli.py:178-182` | `--frontend-cmd` (REMAINDER) swallows later `--out/--bundle/--offline`. | CONFIRMED | fixed b834c30 |
| TOOLING-10 [DOCS-9, SECURITY-12, LIFECYCLE-12] | `src/neutralino/cli.py:1-7, 159-162`; `devtools.py:198, 551-552` | `doctor --smoke` help says "cloud mode" (it uses a hidden window); missing npx -> exit 3 (docs: environment = 4); `doctor --json` prints no JSON on an unsupported platform; negative `--debounce` -> traceback. | CONFIRMED | fixed b834c30 |
| TOOLING-11 | `pyproject.toml:13-18` | Classifiers claim Windows, macOS, Python 3.12 (none verified/tested). | CONFIRMED | fixed b834c30 |
| EVIDENCE-8 | `tasks.json`; `reports/PROGRESS.md`; `reports/release-readiness.md` | P07/P09 "accepted" while T09 is partial; stale counts (test_cli 9->19, mapping 257->268, ...). | CONFIRMED | fixed (this report update; tasks.json 0778695) |
| EVIDENCE-9 | `tests/unit/test_events.py:74`; `tests/unit/test_rpc.py:565-568`; several protocol/native tests | Sleep-based exact-count assertions with ~10 ms margins can flake on a loaded machine. | REASONED | fixed 6aed688, 14af2ea |
| EVIDENCE-10 | `tests/integration/test_transport_native.py` (`test_runtime_death_fails_pending_and_closes`), tray test, explorer helper guard, examples `sandbox_environ` | The runtime-death test has no call in flight when it kills the runtime; the tray assertion cannot fail; explorer guard omits qarma/matedialog; examples env still passes `XDG_SESSION_DESKTOP`, `SESSION_MANAGER`, `XAUTHORITY`, `SSH_AUTH_SOCK`, `KDE_*`. | CONFIRMED by reading | fixed 14af2ea |
| SECURITY-9 | `src/neutralino/client.py:198-208` | `AsyncClient.from_auth_file` follows symlinks, accepts any owner/mode/age and never deletes the file. | CONFIRMED scratch `auth_file_checks.py` | fixed 6aed688 |
| SECURITY-10 | `src/neutralino/supervisor.py:184, 400` | umask 077 on the runtime makes every file the app creates through native APIs 0600 (dirs 0700); undocumented. | CONFIRMED scratch `supervisor_fake.py` | fixed 4832764 |
| SECURITY-11 | `tools/probe/probe_exit.py:100`; `probe_native.py:484-621` | Probe tools run cloud mode (0.0.0.0) with exec enabled and an unconsumed token. | REASONED | fixed 14af2ea |
| DOCS-10 | `docs/platforms.md:5` | Says "KDE/GNOME Wayland verified"; evidence is one KDE smoke and an unverified checklist. | CONFIRMED | fixed 4832764 |
| DOCS-11 | `docs/performance.md`; ADR-013 | Latency numbers come from an uncommitted script; no memory baseline (spec 09). | CONFIRMED | fixed 4832764 |
| DOCS-12 | `examples/api_explorer/app.py:54, 83-89` | Explorer's "read-only" class includes state-changing routes run without confirmation (`removeWatcher`, `openFile`, `createWatcher`, `updateOpenedFile` close, broadcasts, `extensions.dispatch`, `debug.log`). | CONFIRMED | fixed 4832764 |
| DOCS-13 | `docs/guide.md:185-190`; `README.md:65-71` | `ctx: RpcContext = None` fails pyright; the guide's `lines` stream with a `...` body raises `ValidationError` at registration; README async example drops `print(memory)`. | CONFIRMED pyright + run | fixed 4832764 |
| PORTABILITY | (note only) | Windows: no Job Object / no POSIX SIGTERM-SIGHUP cleanup equivalent; ACL and junction paths unverified; watcher has no SIGUSR1 (restarts instead). Not worked on in this release. | REASONED | not in scope |

## Requirement matrix (before fixes)

Evidence levels: **native** = real runtime under private Xvfb; **unit** = unit/protocol/fake; **mock-only**; **none**.

| Req | Code | Tests | Evidence | Verdict before fixes | Blocking findings |
|---|---|---|---|---|---|
| R01 installable SDK, docs, reproducible build, pinned baseline | `pyproject.toml`, `runtime.py`, `contracts/upstream-lock.json` | `test_runtime_install.py`, CI build job, manual wheel install | unit + manual | partial | TOOLING-5, TOOLING-11, DOCS-3, DOCS-13 |
| R02 inventory mapped/tested, platform restrictions | `contracts/api-inventory.json`, `tools/inventory/*`, `api/*` | `test_inventory_tools.py`, `test_api_mapping.py`, native API tests | unit (guard), native (wire); wire parity 181/181 identical to the official client | partial | API-2, API-3, EVIDENCE-5 |
| R03 direct authenticated IPC, raw call, upstream errors | `transport.py`, `protocol.py`, `client.py` | `tests/protocol/*`, `test_transport_native.py` | native | verified with gaps | TRANSPORT-6, TRANSPORT-7, SECURITY-5 |
| R04 both modes, bootstrap, readiness, ownership-aware shutdown | `supervisor.py`, `application.py`, `extension.py`, `client.py` | `test_application_native.py`, `test_process_ownership.py`, `test_lifecycle_bounds.py` | native + unit | **not met** | LIFECYCLE-1..9, TRANSPORT-1, SECURITY-9 |
| R05 typed wrappers, options, codecs, events, config passthrough | `api/*`, `config.py` | mapping + native API tests | native | partial | API-1, API-4, DOCS-5, LIFECYCLE-7 |
| R06 events, bounded queues | `events.py` | `test_events.py`, `test_events_native.py` | native | partial | TRANSPORT-4, TRANSPORT-5, TRANSPORT-8, TRANSPORT-12 |
| R07 bidirectional RPC | `rpc.py`, `python-bridge.mjs` | `test_rpc.py`, `bridge.test.mjs`, `test_rpc_page.py` | native (basics) | partial | RPC-1, RPC-2, RPC-4, RPC-6, RPC-7 |
| R08 streaming, progress, cancel, backpressure | `rpc.py`, `execution.py`, companion | as R07 + 10k native stream | native (order/count), none (credit cap/memory) | partial | RPC-1, RPC-3, RPC-4, RPC-5 |
| R09 multi-window isolation and shutdown | `windows.py` | `test_windows_native.py` | native | **not met** | LIFECYCLE-4, LIFECYCLE-7 |
| R10 runtime acquisition, doctor, scaffold, build, hot reload | `runtime.py`, `devtools.py`, `cli.py` | `test_cli.py`, `test_runtime_install.py`, `test_tooling_native.py` | native + unit | partial | TOOLING-1..6, TOOLING-9, TOOLING-10 |
| R11 companion ESM + d.ts, plain HTML and React | companion, `examples/react` | node tests, e2e | native | partial | RPC-1, RPC-2, DOCS-3 |
| R12 security | cross-cutting | security tests | native + unit | partial | SECURITY-1..8, SECURITY-4 |
| R13 native verification, fault tests, manual gates, matrix | `tests/**`, `tools/*report*` | conftest, harness | native | partial | EVIDENCE-1..5, EVIDENCE-7, manual checklist unverified |
| R14 examples, explorer, docs, CI drift guard | `examples/*`, `docs/*`, `.github/workflows` | e2e example tests | native (shallow) | partial | DOCS-3..7, SECURITY-6, API-2 |
| R15 lifecycle, resources, dialogs, streams, watchers, updater | `api/*`, `_custom.py` | native API tests | native + manual-unverified | partial | API-1, manual checklist |
| R16 async/sync semantics, conversion, cancellation | `sync_client.py`, `application.py`, `execution.py` | unit + native | native | partial | TRANSPORT-3, LIFECYCLE-3, LIFECYCLE-5, RPC-3, DOCS-5 |

Acceptance tests (before fixes): T01 partial (API-2), T02 partial (LIFECYCLE-7, ready deadline untested), T03 verified (unit 150 concurrent + native), T04 verified natively, T05 partial (TRANSPORT-4), T06 partial (RPC-1/2/4), T07 partial (credit cap and memory not evidenced), T08 partial (LIFECYCLE-4; focus not asserted), T09 partial-manual-unverified, T10 partial (TOOLING-4/6), T11 partial (LIFECYCLE-1, SECURITY-7/8), T12 partial (RPC-3, TRANSPORT-3), T13 partial (API-1), T14 partial (LIFECYCLE-5), T15 partial (DOCS-3/6/13, no install test in suite).

## Verified correct (selection, each checked by an auditor and spot-checked by the coordinator)

- **Wire fidelity**: the pinned client compiled to plain JS with a recording socket and the Python wrappers produced identical wire calls for 181 equivalent calls (names, casing, omission vs null, base64, multi-call helpers `setSize`, `dispatch`, `window.create`, `restartProcess`, net verbs, `custom.call`). Clipboard image conversion matches the client on 240 fuzzed images. Inventory counts re-derived from source: 127 routes, 143 client exports, 144 entries, 138 wrapped.
- **Transport**: JSON encode rules (depth, non-finite, safe integers, absence vs null), envelope decoding, no half-written frames on cancel (websockets 17.4 writes synchronously before `drain()`), send-lock release on cancel, send-wait deadline, bounded pending registry, exactly-once resolution, late/unknown/duplicate responses ignored, pending calls failed on disconnect, no user code on the reader, per-subscription ordering, `Client.close()` from a plain handler, loop-thread join.
- **RPC**: replay cache bounds, 32-per-peer BUSY, Python producer credit wait, terminal-once guards and progress rate limit/flush (both languages), default peer only with exactly one peer, FIFO sends, discovery content (no docstrings/defaults/paths), no eval or dynamic lookup, worker slot held until the thread returns, JS handshake gating; all 47 shared fixtures agree between Python and JS.
- **Supervisor**: root/`.tmp` 0700 and auth file 0600 on the SDK path (fake runtime), umask passed only to the child (no thread race), regular-file/uid/staleness checks, auth file deleted after connect, root removed at stop, no secrets in `/proc/<pid>/cmdline|environ`, only the runtime's own handle is signalled (no `killpg` in the SDK), SIGTERM/SIGHUP cleanup, cancellation during spawn keeps the handle, extension stdin deadline, never kills the host runtime. ADR-003/004/005/008/011/012/015 premises match the sources.
- **Tooling**: archive SHA-256 before extraction, atomic temp + rename, 0755, licence copied, `--offline` stays offline, no download on import, per user/version/OS/arch cache; pinned hashes and shipped licences byte-identical to upstream; `init`/`frontend export` no-clobber with diff and exit 3; `doctor --json` creates nothing and leaks nothing; hello_world build checksums verify with `sha256sum -c`, `vendor/` has no `.so`, `run.sh` works from paths with spaces/quotes/`$` and runs `python -I`; `uv build` reproducible with no stray files; CI references existing tools and runs the native suite under Xvfb.
- **Harness isolation**: every native child through `sandbox.env()` gets the private display, `GDK_BACKEND=x11`, no `WAYLAND_DISPLAY`, sandbox HOME and all XDG dirs incl. `XDG_RUNTIME_DIR`, `DBUS_SESSION_BUS_ADDRESS=disabled:`; the session bus is a path socket (not abstract); stubs cover every helper upstream 6.11.0 runs on Linux (zenity/kdialog/qarma/matedialog via `which`, `xdg-open`; trash is in-process; tray needs D-Bus). Report tools regenerate the five report files byte-identically from the recorded run; recorded counts (635/1, per category, 104/34/1/2) reproduce.
- **Security**: reprs/str/messages/logs (incl. websockets client loggers at DEBUG) carry no token; strict credential parsing; connect URL restricted to localhost/127.0.0.1; explorer path confinement (`..`, absolute, `~`, sibling prefix, outward symlinks); companion/template/examples contain no eval and no token handling; template has a minimal allow list, CSP and inspector off; fixtures redacted; no user/host names in `contracts/` or `reports/`; sdist has no secrets.
- **Examples/docs**: all example copies of the companion and the 10 `neutralino.js` copies match the SDK/pinned hash; spec 12 examples 1 and 3 are byte-identical to the example files, example 2 differs only in a function name, and all three run natively in tests; README CLI commands and flags exist.

## Phase 2: fix round (results)

All 72 findings were handled: 69 fixed in code/tests/docs, SECURITY-2 and SECURITY-8 documented as
upstream behaviour with native evidence (ADR-016, docs), SECURITY-1 documented as a deviation
(ADR-017) with CSP added to every example page. Every fix has a regression test written first; the
tests were run against the pre-fix code (an exported copy of `c44f388`) and failed there, except
where noted (pure documentation, or tests that close a coverage gap for behaviour that was already
correct: TRANSPORT-7, several RPC-4 guards). Mutation re-runs in scratch copies: RPC 19/19 audit
mutants now killed (16 survived before), inventory guard 11/11 (all passed the checks before),
tooling 25/25, hand-written API code 29/29.

Commits: `e7b04f8` lifecycle/process ownership, `b7be3cf` RPC + companion, `4de62c2` updater +
inventory guard, `b834c30` tooling, `6aed688` transport/events/sync facade, `36fa6a1` RPC-8 +
`wait_closed`, `14af2ea` evidence/harness/native tests, `4832764` docs/explorer/ADRs, `1f6b21f`
bounded-memory test, `0bae997` run metadata without user names, `fe7daa5` result-file isolation,
`0778695` long_task Cancel test, evidence name, phase statuses.

### Findings discovered during the fix round

| Id | Severity | File:line | Failure scenario | Evidence | Status |
|---|---|---|---|---|---|
| RPC-8 | high | `src/neutralino/rpc.py` (`RpcContext.progress`) | A plain (thread) handler calling `ctx.progress()` in a tight loop scheduled one loop callback per call; through real socket I/O this starved the event loop for the whole job. In the long_task example no `ping` was answered and all progress and the page's cancel arrived only when the 10 s job ended (specs/09 T12, specs/05 bounded queues). The unit-level fake did not reproduce it (no real I/O). | CONFIRMED *native*: `tests/e2e/test_examples.py::test_long_task_crunch_progress_cancel` (strengthened example test) failed with progress/pings/cancel at t≈10 s; passes with the fix | fixed `36fa6a1` (coalesced, one pending flush) |
| EVIDENCE-11 | low | `tests/conftest.py` (run metadata, new this round) | The recorder stored `sys.argv`, cwd and the interpreter path verbatim, so committed result files carried the home path and user name. | CONFIRMED (`grep` of reports) | fixed `0bae997`; commit `4e3a2c6` still holds those paths in history (not rewritten) |
| EVIDENCE-12 | low | `tests/unit/test_reports.py` (SIGTERM probe, new this round) | The child pytest inherited `NEUTRALINO_RECORD_RESULTS` and overwrote `reports/test-results/pytest-results.json` in the middle of a recorded run (outer run then marked itself dirty). | CONFIRMED | fixed `fe7daa5` |

Observed during verification, not SDK defects (recorded as manual items): under the private Xvfb
(no window manager) `window.setIcon` sets no `_NET_WM_ICON` (2x2 to 32x32 PNGs, correct toplevel) and
GTK takes X input focus only for the first focused window. `window.setIcon`/`window.focus` are
therefore route-exercised (MC-ICON) and the per-window focus test is skipped with that reason; T08
stays partial.

### Gates after the fixes (recorded on commit `91b7b9c`)

| Command | Result |
|---|---|
| `NEUTRALINO_RECORD_RESULTS=reports/test-results/pytest-results.json ./tools/check_all.sh -rs` | ruff, format, pyright strict 0 errors, author_inventory/check_inventory/generate_api/generate_explorer/scan/contracts checks ok; **825 passed, 2 skipped**; exit 0; clean tree |
| Python 3.11.18 (`UV_PROJECT_ENVIRONMENT=<private venv> uv run --locked --python 3.11 pytest`) | **825 passed, 2 skipped**; exit 0 |
| `NEUTRALINO_TEST_WAYLAND=1 uv run pytest tests/e2e/test_wayland_smoke.py` (KDE Plasma Wayland, live) | **1 passed** (1.0 s) |
| `uv build`, fresh Python 3.11 venv, wheel install offline, `neutralino --version`, `runtime install --archive ... --offline`, `doctor --json`, Hello World from the wheel and the `neutralino build` output (system Python, no Node) under the private Xvfb | all passed; wheel sha256 `ebadf04c...2646e61`, sdist `f1daf2ec...1d78be`; `reports/off-suite-evidence.json` |

Test counts (3.13 and 3.11 identical): unit 676, protocol 51, native 92 (+1 skipped: per-window focus
without a window manager), e2e non-native 5, frontend 1 (Node suite: 37 tests), wayland 1 skipped
(opt-in, run separately: passed). No leftover runtime, Xvfb, `neutralino-py-*`, `neu-sdk-test-*` or
`portable-*` from any run of this audit.

### Requirement matrix after the fixes (`reports/traceability.json`, recorded run)

| Req | Verdict | Why not verified (if partial) |
|---|---|---|
| R01 | partial | T15: README commands not all run as written here (plain `runtime install` downloads; Hello World would open a window on the live desktop) |
| R02 | partial | T01: 37 entries only route-exercised (behaviour in the manual GUI checklist), 1 manual-only (`window.print`); wire parity itself verified (181/181) |
| R03 | verified (native) | |
| R04 | verified (native) | |
| R05 | partial | T01 (as R02) |
| R06 | verified (native) | |
| R07 | verified (native) | |
| R08 | verified (native + unit: credit cap, bounded memory) | |
| R09 | partial | T08: per-window focus not observable without a window manager (MC-ICON); isolation, titles, close-one and no orphans verified natively |
| R10 | verified (native) | |
| R11 | verified (native) | |
| R12 | verified (native + unit) | upstream limitations documented (ADR-016/017) |
| R13 | partial | T09: 14 manual GUI checklist items unverified |
| R14 | partial | T15 (as R01) |
| R15 | partial | T09 (as R13) |
| R16 | verified (native + unit) | |

Coverage: 101 native-verified, 37 native-route-exercised, 1 manual-only, 2 js-only, 3 SDK
equivalents (native category: 87 verified / 37 route-exercised / 1 manual-only of 125). Earlier
reports said 104 native-verified; `window.focus`, `window.setIcon` and `window.setBadge` (a Linux
no-op upstream) are now honestly route-exercised.

ADRs: added ADR-016 (upstream HTTP server: no Host check, path traversal, token exposure) and ADR-017
(no default nativeAllowList); amended ADR-006 (commandAllowList semantics), ADR-007 (setBadge),
ADR-009 (download integrity, chunking, cleanup), ADR-012 (blocked getConfig, native-only gate
events), ADR-013 (latency figures not reproducible from the repo), ADR-014 (watch escalation, staged
build).

### Public repository and GitHub Actions (2026-12-03)
Pushed to https://github.com/bigbatmanorg/neutralino-python. The first Actions run found, on the
runners only: a POSIX-only call in the new harness sweep (Windows test collection failed), upstream
`computer.getDisks` throwing `NE_RT_NATRTER` on the ubuntu-24.04 runner's disks, unprivileged
`unshare -rn` not permitted there, and a focus race in the file_manager example after its `prompt()`
(also 2 of 5 failures locally). Fixed in `91b7b9c` (getDisks is then route-only on that host; the
offline built-app test is skipped as BLOCKED where `unshare -rn` is not permitted). A fresh clone of
the public repository passes the full gate locally, and `pip install git+https://github.com/bigbatmanorg/neutralino-python`
installs and runs `neutralino --version` and `doctor` in a fresh Python 3.11 venv.

Later Actions runs fixed, in that order: a Windows-unsafe leak scan and a too-short wait for GTK's
asynchronous resize , a SIGHUP reference at import time, `from_auth_file`
using POSIX-only `O_NOFOLLOW`/`getuid` (a portability regression of the SECURITY-9 fix), and a 5 s
wait for the runtime restarted by `app.restartProcess`. Run 47193134411 (commit pushed at
2026-12-03 20:10): static, build, unit ubuntu 3.11/3.13 and **native-linux (823 passed, 4 skipped:
opt-in Wayland, per-window focus without a window manager, `unshare -rn` not permitted on the runner,
pinned C++ sources not fetched)** pass; `doctor --smoke` passes on windows-2022 and ubuntu-24.04-arm.
Out of scope for this release: unit tests on windows-2022 (48 failures, mostly POSIX path
expectations in `tests/unit/test_api_mapping.py`, plus report/CLI/install tests written for POSIX);
macOS jobs were cancelled before any step (no runner allocated).
