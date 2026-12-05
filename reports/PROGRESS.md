# Consolidation progress

2026-12-04: Replacement baseline assembled from original archives. New phases P00–P11 are pending. Historical SDK evidence follows; it does not certify the new baseline. See `reports/consolidation/BASELINE.md` for current verification.

---

# Development progress

Machine: Debian 13 x86_64, KDE Plasma (Wayland, XWayland), WebKitGTK 4.1. Native tests run under a private Xvfb (`GDK_BACKEND=x11`, `WAYLAND_DISPLAY` unset) unless stated.

| Phase | Status | Commit | Evidence / blocker |
|---|---|---|---|
| P00 | PARTIAL (T01) linux-x86_64 | see log | Upstream pinned and hashed; 127 routes / 143 exports classified in 144 entries; real captures; ADR-001..010 |
| P01 | ACCEPTED (linux-x86_64) | 3ebbd89 | Transport/codec/credentials; 24 fake-protocol + 6 native transport tests |
| P02 | PARTIAL (T01) linux-x86_64 | see log | Generated wrappers for 138 entries; 287 mapping tests; native API tests in test_api_native_core/io; native routes after the final audit: 87/125 native-verified, 37 native-route-exercised (route fires under Xvfb/stubs, behaviour manual-unverified), 1 manual-only (window.print); earlier texts claimed 124/125, then 90/125 |
| P03 | ACCEPTED (linux-x86_64) | see log | EventBus: ordered per-subscription dispatch, explicit overflow, executor for blocking handlers; 11 unit + 6 native tests (T05) |
| P04 | ACCEPTED (linux-x86_64) | see log | RPC v1 both directions, JS companion + .d.ts, shared fixtures; real page e2e |
| P05 | ACCEPTED (linux-x86_64) | see log | Execution engine, credit flow, progress, cancel; 10k ordered stream in real page (30 s, ADR-013) |
| P06 | ACCEPTED (linux-x86_64) | see log | Both launch modes on the real runtime; private root 0700, auth 0600 deleted after connect; parallel + Unicode/space paths; startup failure cleanup; Ctrl-C; runtime death; ADR-012 |
| P07 | PARTIAL (T08 focus, T09 manual) linux-x86_64 | see log | Main + 2 managed windows: independent titles/RPC/sessions, close one keeps others, user close, no orphans; raw window.create and app.restartProcess verified |
| P08 | ACCEPTED (linux-x86_64) | see log | runtime install (pinned, verified, locked, offline), doctor, init, run --watch, build, frontend export; built app runs offline with system Python and no Node; hot restart during active stream |
| P09 | PARTIAL (T01, T09 manual, T15) linux-x86_64 | see log | 9 examples incl. React + API Explorer run on the real runtime; reports generated from the recorded run; manual GUI checklist written (unverified) |
| P10 | PARTIAL (T01, T15) linux-x86_64 | see log | Independent audit (13 findings fixed); second audit; final audit (72 + 3 findings, all fixed or documented, reports/audit-final.md); recorded on 0778695: 825 passed / 2 skipped (3.13 and 3.11), Wayland smoke passed, wheel + sdist, fresh-venv install; reports/release-readiness.md |

## Log

### P00 — upstream contract (2026-12-03)
Commands and results:
- `git clone` + `git checkout v6.11.0`: core HEAD `6bb1ec044ae25fa13bc1018fdc8b4ac7d12d3f4b`, client HEAD `6821907e9a051a748a00510398ac8975db66b991` (match the start prompt).
- `gh release view v6.11.0 --json assets` and `gh release download`; `sha256sum`: archive `6f79cd5a…c39e` (8,030,897 bytes) matches GitHub digest and the start prompt; all client assets match; per-binary hashes in `contracts/upstream-lock.json`. No Windows arm64 binary exists.
- `uv run python tools/inventory/scan_upstream.py` -> `routes=127 client_exports=143 events=27 errors=77 globals=26 cli_flags=51 config_keys=32`.
- `uv run python tools/inventory/author_inventory.py` -> `entries=144 {native:125, client-helper:13, browser-only:6}`; `check_inventory.py` -> 0 problems; statuses: wrapped 138, sdk-equivalent 4, js-only 2.
- `uv run python tools/probe/probe_native.py` (exit 0) and `tools/probe/probe_exit.py` (exit 0) under private Xvfb -> `reports/p00-probe-results.json`, `reports/p00-probe-exit.json`, redacted fixtures in `contracts/fixtures/native/`.

Settled by evidence: wire envelopes (ADR-002); auth file and stdin keys/types (ADR-003, `nlPort` int in file, string on stdin); command-less extension id lets an external process connect, no duplicate spawned (ADR-004); permission lists apply to extension connections (ADR-006). Upstream defect found: `app.exit` in window mode crashes the Linux runtime (ADR-005). Four systemd-coredump entries were created by the first exit probes before `RLIMIT_CORE=0` was added to every probe/test child.

Next: P01 transport.

### P01 — transport (2026-12-03, commit 3ebbd89)
- `uv run pytest -q` -> 99 passed (69 codec unit, 24 fake-protocol, 6 native).
- Found: websockets DEBUG logs contain frame prefixes (token); the SDK routes its connection logger through a filter that drops DEBUG frame records.
- Found: `window.*` before the window exists segfaults the runtime (ADR-011).

### P02 — native bindings (2026-12-03)
- `uv run python tools/generate_api.py --check` -> "generated API matches inventory".
- `NEUTRALINO_RECORD_RESULTS=reports/test-results/pytest-results.json uv run pytest -q` -> 390 passed, 0 skipped.
- `uv run python tools/coverage_report.py` -> 135 native-verified (at the time the tool let a native pass outrank an unverified manual check; see the post-audit log below), 1 manual-only (window.print), 2 untested until P07 (window.create, app.restartProcess), 4 sdk-equivalent (events.on/off/dispatch, init; tests in P03), 2 js-only (draggable regions).
- Native tests isolate everything: private Xvfb, sandbox HOME/XDG dirs, `DBUS_SESSION_BUS_ADDRESS=disabled:`, recording stubs for zenity/kdialog/qarma/matedialog/notify-send/xdg-open on PATH, loopback HTTP server, trash inside the sandbox data dir.
- Observed upstream behaviour recorded in the inventory: setPermissions returns an integer mask; getNormalizedPath converts separators only on Windows; sendKey uses X11 keycodes and refuses under Wayland; updateSpawnedProcess(exit) right after spawn can be lost (process group not yet created); pfd message box YES_NO returns OK when zenity prints no label.

### P03 — events (2026-12-03)
- `uv run pytest tests/unit/test_events.py tests/integration/test_events_native.py -q` -> 16 passed.
- T05: a handler awaiting `computer.get_arch()` and broadcasting 20 round trips completes; overflow stops only the slow subscription and reports `QueueFullError`; blocking handlers run on worker threads and may call the blocking `Client`; the facade refuses calls from its own loop thread and from a thread running another loop.

### P04/P05 — RPC, companion, streaming, execution (2026-12-03)
- `./tools/check_all.sh` -> ruff/format/pyright clean, inventory + generator checks pass, `pytest` 477 passed (incl. 4 real-page e2e, 11 Node companion tests).
- Real page (WebKitGTK under Xvfb, official client, companion) <-> Python: invoke/notify/discover/unknown method/invalid params; Python -> page invoke, progress, stream, discover, timeout -> page AbortSignal; page reload -> new peer, old peer calls fail DISCONNECTED.
- T07: 10,000 items in exact order, credit cap respected; a concurrent `ping` stayed < 100 ms. Throughput limited by the runtime's missing TCP_NODELAY on page sockets (~40 ms per runtime->page hop after a response); batched credit halves the time (59.7 s -> 30.2 s). ADR-013.
- T12: long blocking handler + quick call answered in < 0.3 s; cooperative cancel for async and sync handlers; shutdown reports uncooperative sync work without killing threads.

### P06 — supervisor and launch modes (2026-12-03)
- `./tools/check_all.sh` -> 500 passed.
- Backend-owned: private instance root (0700), config copy with unknown keys preserved, resources linked (symlink) at `/app/`, auth file 0600 via umask 077 and deleted after connect, READY via getStats, RPC page call, SIGTERM shutdown (exit 143), root removed, no process of the runtime's group left.
- 3 parallel apps with spaces/Unicode in resource and cwd paths: distinct ports and ids, each sees only its own extension.
- Failures: blocked allow list -> StartupError before launch (ADR-006); missing binary -> RuntimeIntegrityError; runtime exiting during startup -> StartupError with exit code and log tail, root cleaned.
- Ctrl-C: SIGINT to a sync `Application.run()` process -> exit 0, no traceback, runtime gone.
- Extension-hosted: runtime spawns a Python `Extension.from_stdin()` (spec example 3), page calls `calculate`, extension exits cleanly when the runtime stops.
- Found and fixed: spawned extensions connect ~46 ms after launch, before the window exists; an immediate `window.getTitle` crashed the runtime in 8/8 trials. Automatic window gate (ADR-012) -> 8/8 succeed.

### P07 — multi-window (2026-12-03)
- `./tools/check_all.sh` -> 503 passed.
- Three runtimes (main + 2 managed) each with its own pid, extension id and connection; each page's RPC call reports its own window id via `ctx.window`; Python -> page invoke reaches the right page; getStats per session lists only its own id; closing one window or SIGTERM-ing its runtime leaves the others working; leaving the app stops all; one Python backend.
- Raw `window.create` reproduces the client command line (`--url`, `--window-*`, `--window-use-saved-state=false`) and starts an independent runtime the parent socket cannot control (ADR-008); raw `app.restartProcess` in cloud mode starts a new runtime and the old exits 0.
- Found and fixed: runtimes started by the runtime inherit its stdout/stderr; asyncio's `Process.wait()` then never returned. The supervisor now uses `Popen` with daemon reader threads and waits on its own pid only.

### Live Wayland smoke (2026-12-03, after P07)
- `NEUTRALINO_TEST_WAYLAND=1 uv run pytest tests/e2e/test_wayland_smoke.py` -> 1 passed (0.99 s) on KDE Plasma Wayland (`GDK_BACKEND=wayland`, `WAYLAND_DISPLAY=wayland-0`). Launch, set/get title, page -> Python RPC round trip, managed second window with its own RPC round trip, close second, SIGTERM exit 143, no process left. Result file: `reports/test-results/wayland-smoke.json`. No clipboard/input/tray/notification/dialog calls; HOME/XDG data dirs were the sandbox.

### P08 — tooling, packaging, hot reload (2026-12-03)
- `./tools/check_all.sh` -> 532 passed, 1 skipped (opt-in Wayland smoke).
- Runtime install from the official archive offline: archive and binary SHA-256 verified, 0755, licence and runtime.json written, idempotent, tampered cache rejected, 4 concurrent installers -> one binary, no temp leftovers. Unsafe archives (traversal, absolute, drive, symlink, unexpected member, directory, compression bomb, duplicate) rejected.
- CLI: scaffold never overwrites (diff shown, exit 3) unless --force; doctor JSON contains no secrets; exit codes 0/1/2/3/4 tested.
- Build: staged layout with runtime, app, vendor, launchers, licences, manifest, checksums; the built app ran inside `unshare -rn` (no network) with `/usr/bin/python3` and a PATH without node.
- Hot restart during a page stream and a pending reverse call: both fail DISCONNECTED, new session id, old runtime gone, page re-handshakes, repeated shutdown is a no-op. Watch mode: frontend edit -> page reload (neuDev_reloadApp), backend edit -> new app process.
- Pinned build tool: `@neutralinojs/neu@11.8.0` (integrity recorded in the lock) for optional `--bundle`.

### P09 — examples, explorer, evidence (2026-12-03)
- Examples: hello_world (spec 1), extension_mode (spec 3), multi_window (spec 2), monitor, file_manager, long_task, portable, react (subagent; Vite 8 + React 19, npm build-time only), api_explorer (subagent; generated catalog, narrow dispatcher). Each starts on the real runtime in tests and its page calls Python.
- Docs: README, docs/guide.md, security.md, performance.md, platforms.md, manual-checklist.md. CI workflows authored (not run: no remote).
- Blocked here: Windows 11 / Server 2022, macOS, Linux arm64, real X11 session, manual GUI checklist (reports/platform-matrix.json has the commands).

### P10 — candidate (2026-12-03)
- Independent audit by a reviewer that did not write the code: 13 findings (handshake recovery in the companion, cloud-mode smoke binding 0.0.0.0, RPC inbox overflow, undelivered results, Python/JS validation mismatch, build deleting foreign dirs, non-atomic updater, unbounded notice map/send queue, peer cap, stale bye, reverse stream result, Ctrl-C orphan risk, send deadline). All fixed with regression tests. Native tests now use browser mode instead of cloud (cloud binds 0.0.0.0).
- `NEUTRALINO_RECORD_RESULTS=... ./tools/check_all.sh -rs` -> 552 passed, 1 skipped; live Wayland smoke 1 passed; Python 3.11 run 541 passed, 1 skipped.
- `uv build` -> wheel + sdist; fresh Python 3.11 venv: install, runtime install (offline archive), doctor, Hello World from the wheel.
- Resume point: none open for Linux x86_64. Next: platform runs and the manual checklist.

### Post-release audit fixes (2026-12-03)
- Coverage over-claim fixed: `tools/coverage_report.py` no longer lets a passing native test outrank an unverified manual checklist item. New verdict `native-route-exercised` (route fires under Xvfb/stubs, behaviour manual-unverified). From the recorded run: 104 native-verified, 34 native-route-exercised, 1 manual-only, 2 js-only, 3 SDK equivalents; native category 90/125 verified, 34 route-exercised, 1 manual-only. `tools/build_reports.py`: T09 `partial-manual-unverified`, so R13 and R15 are `partial`.
- Argument-level drift guard: `scan_upstream.py` records controller request fields and client params/payload keys; `check_inventory.py` fails on mismatches (allowlist with reasons: clipboard.readImage format, window.beginDrag screenX/Y, window.setMainMenu array payload). `author_contracts.py --check` guards events/errors/globals/config in check_all and CI.
- Updater (ADR-009 amended): installs into the bundle the Application loaded, refuses directory mode, uses the staged config's applicationId (app.getConfig only when unknown), keeps the native cause in NE_UP_UPDINER and removes the partial download.
- Bundle mode verified natively with a genuine resources.neu packed by `npx --offline @neutralinojs/neu@11.8.0` from the local npm cache. Finding: the runtime reads its config from inside the bundle, so an Application started from a .neu works only when the bundle config is SDK-compatible and `extension_id=` matches (open; needs a supervisor/config change).
- `NEUTRALINO_RECORD_RESULTS=... ./tools/check_all.sh -rs` -> 582 passed, 1 skipped (opt-in Wayland).

### Second audit: fixes (2026-12-03)
- High: owned runtimes stopped and roots removed on SIGTERM/SIGHUP; cancelled start keeps the Popen handle; `build` keeps `frontend/dist`; `run` interrupts once instead of SIGKILL; `run --watch` defers reloads until the app handles SIGUSR1; Windows-safe test support import (e2a1ba3).
- Batch 1: close during connect, FAILED sockets closed, deep frames dropped, send inside the call deadline, disconnect ends streams/waiters, bounded aclose/endpoint close, stream item deadline, daemon handler threads, stdin bootstrap deadline (3c3e010).
- Batch 2: one terminal per call, Python/JS number verdicts aligned, companion timeouts/AbortSignal before the handshake, page progress rate-limited and flushed, stream result settles, reverse stream aclose, stale example companions synced (24dc11b).
- Batch 3: sync Application start/with/Ctrl-C/loop-thread guards, restart while run(), thread-safe request_stop, window-mode start fails fast, managed windows only while running, ADR-005 Windows graceful exit, isolation-breaking config refused (84e26a5).
- Batch 4 (merged 83fb5dc): coverage verdicts honest (104 native-verified, 34 route-exercised), argument-level drift guard, contracts --check, updater target/permissions/errors; bundle mode config (ADR-015).
- `NEUTRALINO_RECORD_RESULTS=... ./tools/check_all.sh -rs` -> 622 passed, 1 skipped (opt-in Wayland); `uv build` rebuilt; fresh Python 3.11 venv install + doctor ok.
- Low-severity findings: CLI exit codes follow the documented meanings (bad/missing --archive and invalid doctor --config -> 3, failing app under `run` -> 1); `init --name` escaped per file type; doctor checks zenity/kdialog/qarma/matedialog (what upstream runs) instead of libnotify; build copies all non-hidden project files, runs the entry with its own folder on sys.path, ships neutralino-python and websockets licences, vendors no compiled extensions; cache temp file removed on failed extraction; watch waits for a quiet period; CI arm64 job installs WebKitGTK/Xvfb; typed `net` verb options; `clipboard.write_image` encodes empty data; `events.broadcast` validates; window getters raise UnsupportedError outside window mode and window waits share the call deadline and end on disconnect; updater null manifest -> CUPDERR (ADR-009 notes); discovery publishes descriptions only when given; ProtocolError keeps a bounded excerpt; failed readiness ends FAILED; Windows ACL by SID with System32 tools.
- `NEUTRALINO_RECORD_RESULTS=... ./tools/check_all.sh -rs` -> 635 passed, 1 skipped (opt-in Wayland); `uv build` rebuilt.

### Final pre-release audit and fix round (2026-12-03)
- Baseline before the audit (commit `b29e5f7`): `./tools/check_all.sh -rs` 635 passed, 1 skipped; Python 3.11 (private venv) 635 passed, 1 skipped.
- Audit (`reports/audit-final.md`, commit `c44f388`): eight independent area audits; 72 findings (1 critical, 9 high, 37 medium, 25 low); critical/high reproductions re-run by the coordinator; native probes under the private-Xvfb harness confirmed the upstream HTTP server's missing Host check and `..%2f` traversal (ADR-016), the commandAllowList quoting bypass, spawned processes outliving shutdown and the per-mode config keys. Known-context claims checked against the pinned sources: ADR-005/011/012/013/015 hold; "runtime rejects non-localhost Host" and "commandAllowList rejects metacharacters" were refuted; SIGKILL orphaning confirmed and fixed with PR_SET_PDEATHSIG from a long-lived spawner thread.
- Fix round: commits `e7b04f8`, `b7be3cf`, `4de62c2`, `b834c30`, `6aed688`, `36fa6a1`, `14af2ea`, `4832764`, `1f6b21f`, `0bae997`, `fe7daa5`, `0778695`; every finding fixed or documented with a regression test written first (failing on the pre-fix code where a test could fail). Found during the round: RPC-8 (thread-handler progress starved the event loop; long_task example), and two evidence-tooling issues.
- Recorded on `0778695`: gate 825 passed, 2 skipped (exit 0, clean tree); Python 3.11.18 825 passed, 2 skipped; live Wayland smoke 1 passed; wheel/sdist built, fresh 3.11 venv install, offline runtime install, doctor, Hello World from the wheel and a built app with system Python and no Node under the private Xvfb (`reports/off-suite-evidence.json`).
- Coverage from the recorded run: 101 native-verified, 37 route-exercised, 1 manual-only (native category 87/37/1 of 125). Requirements verified on linux-x86_64: R03, R04, R06, R07, R08, R10, R11, R12, R16; partial: R01, R14 (T15), R02, R05 (T01), R09 (T08 focus), R13, R15 (T09 manual).
- Resume point: run the manual GUI checklist on a desktop with a window manager, record the README commands as written on a disposable session, decide on ADR-016 (see reports/release-readiness.md).

## Consolidation

### P00 — architecture verification (2026-12-04): passed
- UI protocol v1 (`ui_internal.*`), retained tree, React/Mantine renderer, contract generator, asset build; ADR-018/019.
- `./tools/check_all.sh` → 1124 passed, 3 skipped (exit 0); `tests/unit/ui` 349 passed; UI native 11 passed; wheel consumer check offline/Node-absent passed; perf baseline `reports/consolidation/p00/perf.json`.
- Open: opt-in live Wayland smoke times out (pre-existing SDK test, no core change) and two load-sensitive flakes → P01.05. Details `reports/consolidation/P00.md`.

## Consolidation / P01 and P02 (2026-12-04)

- P01 passed: provenance (`tools/verify_provenance.py`, 2899 files, 0 missing), coverage freeze (449 rows, 938 exports, `tools/freeze_coverage.py --check`), canonical bridge (`tools/sync_bridge.py --check`, 17 copies), extraction ledger (no remote git deps, only inert archived publisher), baseline triage (`reports/consolidation/p01/baseline-triage.md`: Wayland smoke and two flakes were test defects, fixed without weakening, no SDK change).
- P02 passed: routing through events, typed payloads, server-side value constraints, theme keys, hostile-payload native tests, desktop helpers (paths/settings/geometry/dialogs/clipboard).
- Full gate at 40ace1c: `nice ./tools/check_all.sh` exit 0, 2322 passed, 3 skipped (`reports/consolidation/p01/check_all_after_p01_p03inputs.log`).
- P03 merges so far: navigation/overlays/feedback, display/layout/typography/icons, inputs/buttons (d36f969), behaviours (5594164, ADR-018 Amendment 2). UI suites after behaviours merge: 1292 passed.
- Process note: an agent stress script plus parallel native suites saturated the CPU (load ~72/16 cores); killed, and heavy suites now run serially under `nice`.

## Consolidation / P03 (2026-12-04)
- Families merged: navigation/overlays/feedback, display/layout/typography/icons, inputs/buttons, behaviours (ADR-018 Amendment 2), misc (ComboboxPopover, OverflowList, Input, InputWrapper, FocusTrap, Portal, Transition, ThemeScope); 171 generated components.
- `tools/close_coverage.py` closes rows only on resolved API + contract sources + tests (native behaviour test for interactive components); `--check` runs in check_all. 190/191 P02-P03 rows closed; `core.typography.typography` waits for `ui.Markdown` (P04.05).
- Gate at 0b1c3d2: 2773 passed, 3 skipped (`reports/consolidation/p03/check_all_p03_gate.log`).
- Known limitations: Portal target is resolved at mount only; ThemeScope CSS variables do not reach portaled dropdowns; FocusTrap has no data-autofocus; one unreproduced single failure of test_popover_hovercard_menubar_floating (12+3 later runs green); eye dropper click path untestable in WebKitGTK (API absent).

## Consolidation / P07 (2026-12-04)
- Templates/CLI, portable and managed packaging, neutralino.updates (sources, transaction, launcher, release builder) and integration merged. Managed installs run the update launcher; one shared managed-names list for both uninstallers; `neutralino release` and `neutralino updates check` CLI.
- Real-runtime E2E with NumPy in a managed app: install offline, update via trial relaunch, broken release rolls back (ran, not skipped).
- Gate: 2551 passed, 1 skipped (Windows-only). Accepted risks: UPD-001 unsigned manifests (SHA-256 over HTTPS), UPD-003 managed update needs the target CPython with venv/ensurepip. Blocked: UPD-002 Windows/macOS untested. Not run: remote private-GitHub smoke (needs owner credentials/approval).

## Consolidation / P04 (2026-12-04): passed
- Families merged: forms/tables/server-driven schemas (ADR-018 Amendment 3), charts (22), dates and scheduling (31, Amendment 4 typed dates), editors (CodeMirror 6 per ADR-020, Tiptap, marked; sanitised), extensions, `ui.blocks` (layout, data, interactive). All 167 P04 coverage rows implemented; `close_coverage.py --check` 358 closed, 0 errors.
- Gate at c70318f: `nice ./tools/check_all.sh` 3467 passed, 3 skipped, 1 failed (`reports/consolidation/p04/check_all_p04_gate.log`). The failure was a test race (environment handler runs on the engine after `w.environment` updates; a late debounced viewport report can interleave): the test now waits for the report itself. Rerun: file 4 passed, isolated 5/5 green.
- Accepted deviation: Dropzone file content is pulled by Python in bounded base64 chunks. Limitations: `reports/consolidation/p04/open-items.md`.

## Consolidation / P05.04 security profile (2026-12-04)
- `ui.Application(profile="restricted" | "trusted" | "custom")`, `ui.profile_routes()`; UI templates use `"restricted"` (SDK minimum + `window.setTitle`). `profile=None` keeps core rules. Same policy for page and Python (ADR-006 Amendment 2); not a sandbox.
- Real-runtime tests `tests/ui/test_security_native.py` (10): restricted start/render/events/navigation/X11 title with page and Python `NE_RT_NATPRME` refusals, CSP inline script/handler violations, one-time token, sanitised Html/Markdown/RichTextEditor, schema actions, window peer isolation, staging traversal, log redaction, ADR-016 probes (window, browser, bundle mode).
- Fix: rejected-event/RPC debug logs leaked page-supplied payload keys (25 records over 75 components) -> `protocol.redact_reason`.
- ADR-016 re-measured (Amendment 1): directory-mode traversal (`..%2f`, `%2e%2e`, raw `../`) with any Host, also via page `fetch()`; WS Host checked, Origin not; bundle mode not traversable. SEC-001 accepted risk (trusted single-user), SEC-002 accepted risk; upstream #1846 status not checked (offline).
- Gate: unit + security/engine native 3121 passed, 1 skipped (exit 0); ruff/format/pyright clean; template portable builds 3 passed. Evidence `reports/consolidation/p05/security/`.

## Consolidation / P05 patterns, bridge fix, resolver (2026-12-04)
- Merged p05-patterns: eight communication patterns (`examples/patterns/*.py`) with native tests `tests/ui/test_patterns_native.py` (11 passed); `ui.Application` exposes `expose`/`storage`/`events`. Evidence `reports/consolidation/p05/patterns/`.
- Bridge defect (found by the patterns work): a terminal `error` on a stream call left `p.error` unset, so a raising Python stream ended the page's `for await` silently. Fixed in `python-bridge.mjs` (bf2ff91), synced to 17 copies; regression tests in `tests/frontend/bridge.test.mjs` (fails on the old bridge) and the streaming native test.
- `tools/close_coverage.py` resolves `neutralino.<X>` and `RpcContext.<attr>`; `examples/` targets now also need a test that loads the example (all 366 closed rows still pass `--check`). The 8 P05 pattern rows are closed (8f90c98).
- Not removed: branch `worktree-agent-a0cccdc82313083f9` (worktree dir gone, locked) holds 5 pre-consolidation SDK commits (A11-A14, A30) that are not in main; left for the owner to decide.

## Consolidation / P05 (2026-12-04): passed
- Merged: security profile (P05.04), communication patterns, assets/adapters/frontends/licences (P05.01-03, 05), P06 native examples (39 rows). Coverage 405 closed, 0 errors.
- Gate at b5c5859: `nice ./tools/check_all.sh` 3615 passed, 3 skipped, 2 failed (`reports/consolidation/p05/check_all_p05_gate.log`). Both failures were the new asset-root rule meeting code from parallel branches (the sound example served generated files from a temp dir; two tests used tmp_path assets). Fixed in d987d5a; reruns: native examples 19 passed, carousel 1 passed. Earlier merge fallout of the same kind fixed in 77e9c9d (python_calls_page now ships its page module as a file).
- Accepted risks: SEC-001/SEC-002 (ADR-016 directory-mode traversal and Origin), LIC-002 (four MIT packages without an upstream licence file; standard texts supplied, compare before public release).
- Process change: the owner's global rules (2026-12-04) apply from P06: agents in the main checkout on disjoint paths, gates with pytest -n auto under nice, screenshot GUI checks, Windows lab before "untested". No push (AGENTS.md is stricter).

## Consolidation / gate tooling for P06 (2026-12-04)
- Global rules applied: gate = `check_all.sh` with pytest-xdist `-n auto` (dev dep, locked), then `-m serial`; recorder works under xdist and merges the serial pass. Full gate 3618 + 7 passed in 4:15 (serial was 10:38). Logs `reports/consolidation/p06/xdist/`.
- Parallel runs exposed real defects, fixed with failing tests first: transport start-up race (runtime exports auth info before registering extensions: retry HTTP 400 for 2 s, f44ccaf); UI handlers of one event could run out of order (now chained, ADR-018 Amendment 5, 584b717). Test races fixed to wait on events (2c9c9dc), including the watcher example (each step waits for its event; with no inotify instance left the runtime polls).
- Upstream defect recorded: UPS-THREAD-001 (Linux runs window.* off the GTK main thread; a resize can be lost under load). Geometry tests run serially; no fork.
- Environment fact: this user has 15 free inotify instances when idle (desktop + DAD containers hold the rest); 16 parallel runtimes exhaust them. Not changed (system setting).
- Maintenance register: duplicate LIC-001 split into LIC-001 (PMO notices) and LIC-002 (licence supplements); uniqueness test added.

## Consolidation / P06 Explorer, patterns, call helpers (2026-12-04)
- Explorer (P06.01, P06.05 passed): `tools/generate_catalogue.py` builds `src/neutralino/_data/explorer/catalogue.json` and `sources/` from coverage and contracts (`--check` now in `check_all.sh`). The app uses only public `neutralino.ui` with `profile="restricted"`; all 457 routes (home, 7 groups, 449 entries) open on the real runtime without error boundary, console or CSP errors. Installed-wheel test (offline, no Node) passed in the agent run. Wheel 2.53 MB, Explorer data 260 KB compressed. Lead re-run: 257 passed (`-n 4`). Evidence `reports/consolidation/p06/explorer/`.
- GUI check findings fixed with tests: component rows showed no example (now show the preview's Python); related links opened scrolled down (now scroll to top).
- Patterns (P06.03, partial): 16 pattern examples with native tests (16 passed); real OS file drop not testable on Xvfb (event emulated; manual checklist). Evidence `reports/consolidation/p06/patterns/`.
- Call helpers (P06.02 passed): `examples/react/frontend/src/calls.ts`/`hooks.ts`, 11 node regression tests; lead re-run incl. the React e2e test passed (18 pytest, 11 node).
- Lint defect found: ruff `extend-exclude = ["explorer"]` also skipped the packaged Explorer app; anchored to `./explorer`, copied `sources/` excluded from ruff and pyright (e042c63). App passes ruff/format.
- Coverage: `close_coverage --phases P06 --write`, `--check` 421 closed (403 implemented, 18 internal), 18 excluded, 10 open (workspace apps).

## Consolidation / P06 (2026-12-04): passed
- Workspace reference apps (P06.03): ten apps `examples/workspace/<name>/app.py` on `ui.blocks`, rebuilt from the PMO references (read only), each owning its data (sqlite/JSON in temp dirs), each with a real-window test of its main workflow: `tests/ui/test_workspace_{a,b}_native.py` (5 + 5) and unit tests (6 + 12). Lead re-runs passed. Screens read; findings fixed (chart legends, calendar fit; calendar re-shot by the lead after its fix). API gaps (no PasswordStrength, no page-mounted hook, no cross-list drag, no DataTable `page` prop) and scope-cap omissions are listed in `reports/consolidation/p06/workspace-{a,b}/README.md`.
- Renderer defect found by the customers app: after a Python-side filter and `refresh()`, a paged DataTable stayed on a page past the new end (no rows). It now moves to the last page; failing test first (`tests/ui/test_tables_native.py`).
- Resolver: an `examples/<dir>/` target needs `app.py` and a test naming `<parent>/<dir>` (the bare name "calendar" also names a component).
- Coverage (P06.04): 449/449 resolved: 413 implemented, 18 internal, 18 excluded; `close_coverage --check` 431 closed rows, 0 errors.
- Gate at b41ffe2: `nice ./tools/check_all.sh` 3924 passed, 3 skipped + 7 serial passed, exit 0, 5:42 (`reports/consolidation/p06/gate/check_all_p06_gate.log`). Run 1 had 2 failures, both stale expectations from before the catalogue was complete (the wheel CLI test expected "Explorer is not installed"; the source-view test needed a row with a missing example); fixed, the missing-example view is now a unit test.
- Process notes: one agent commit (2560e93) carries a Sonnet trailer instead of the briefed one (history not rewritten). The workspace-a agent wrote apps before tests (not test-first); the tests were reviewed and re-run by the lead.
- Not verified: Windows/macOS for the Explorer and the examples; a real OS file drop and real desktop save dialogs (stubbed; manual checklist).

## Consolidation / P08 tooling (2026-12-04)
- `tools/generate_docs.py` (+ `tests/unit/test_generate_docs.py`, 7 tests incl. negative cases): packages `docs/`, `skills/` and examples listed in `examples/packaged.txt` (`<path> [<name>]`) into `_data/{docs,skills,examples}`; writes `docs/manifests/{components,native,examples,schema}.json`, `docs/reference/{components,native}.md`, `llms.txt` and `llms-full.txt`. Checks: skill frontmatter and links that stay inside the skill; docs links; inline `ui.X`/`neutralino.X` names; Python blocks (neutralino imports exist, calls bind to the real signature); `neutralino ...` shell lines parse with the real CLI parser. `--check` (drift + checks) added to `check_all.sh`.
- First run found one false positive (`neutralino.js`, a file name; file suffixes are skipped). Existing docs otherwise passed.
- Running: two agents, skills + `docs/ui.md` (P08.02) and packaged example apps from an installed wheel (P08.04).

## Consolidation / P08 (2026-12-04): passed
- Skills (P08.02): nine skills under `skills/` (SKILL.md 82-117 lines, 3 references each) and `docs/ui.md`, packaged identical; all API names, imports, call signatures and CLI lines checked by `generate_docs`; 29 of 38 Python snippets executed. Evidence `reports/consolidation/p08/skills/`.
- Examples (P08.04): ten packaged examples (`examples/packaged.txt`) cover the nine spec-19 apps: settings, file-manager (second window), crud (new: 100k rows, virtual, filters, edits), monitor, editor (new), dashboard (AppShell), hybrid (new), react, vanilla, updater (new: managed install with NumPy pinned by hash, loopback release server, public/private source configs, broken 3.0.0 rolls back). From a fresh offline wheel install: 10 example tests + 4 updater tests pass; screens read. Evidence `reports/consolidation/p08/examples/`.
- Discovery (P08.03): list/describe/export with `--json` from the installed wheel; the wheel test now requires the nine skills and their export. Overwrite and path-escape refusals: `tests/unit/test_cli_templates.py`.
- Defects found by P08 work, fixed with failing tests first:
  - `ui.State.set` inside a subscriber (or from another thread during delivery) left later subscribers on a stale value or lost the value (20221e3). An old test that pinned the stale behaviour was updated (no ADR or spec fixed it).
  - `neutralino release` from a wheel install collected the renderer's bundled third-party LICENSE files as the project's licence; the updater refused the archive as a duplicate member (538b4b8: licence files only from `.dist-info`).
  - `generate_docs` packaged git-ignored build output (220006b); the React wheel test used an empty npm cache and matched window titles as regexes ("React + Python") (6fe0e42).
- Gate tooling: packaged example copies excluded from ruff/pyright like the Explorer sources (linted where they are written, under the examples rules); ruff formats Python blocks in Markdown, so docs and skills were formatted (c186223).
- Gate at 58dc1f2: 3949 passed, 3 skipped + 7 serial passed, exit 0, 5:23 (`reports/consolidation/p08/check_all_p08_gate.log`). Runs 1-3 stopped before the tests: lint of packaged copies; Explorer catalogue stale after example changes; React bridge copies (git-ignored) deleted by an agent cleanup, regenerated with `sync_bridge`.
- Not verified: Windows/macOS; JS/Vue/Svelte snippets in skills (not executed). The React wheel test needs the pinned npm packages in the machine's npm cache.
- Process: the examples agent made no framework change; framework fixes by the lead. One evidence-only 2 s wait remains in the screenshot path of the example tests (runs only with `EXAMPLES_SCREENS_DIR`; nothing asserts on it).

## Consolidation / P09 (2026-12-04): passed
- Triage (P09.01, agent, verified by the lead): all 21 register records decided with resolvable evidence; `tests/unit/maintenance/test_register_evidence.py` enforces spec-20 statuses and evidence. New real-runtime test pins SEC-003 (`commandAllowList` checks the first token only; double-quoted `$(...)` runs; upstream #1835 open). No framework defect found. Owner items: LIC-001 (licence statement for PMO-derived workspace apps) and LIC-002 (upstream copyright lines in `tools/licences/`) before a public release. Evidence `reports/consolidation/p09/triage/`.
- Rehearsal (P09.03, agent, verified): `maintenance/REVIEW_PROMPT.md` rewritten as eight exact steps and dry-run once (`maintenance/reviews/2026-12-04-rehearsal.md`): pins are the latest releases, no advisories, #1846 open, no Python lock changes, Mantine 9.9.0 deferred (needs an asset rebuild and the UI gates), next review 2027-01-04.
- Platform matrix (P09.02, lead): Windows Server 2022 lab first run 70 unit failures + 4 errors. Four real defects fixed with failing tests first (e3c2000): locale-encoded text I/O (32 package and 71 tool lines; now a gate guard: `PYTHONWARNDEFAULTENCODING=1` + `error::EncodingWarning` for the package), missing `tzdata` on Windows, zip names with `\` accepted on Windows only, auth-file directory raised `PermissionError`. Tests made portable or skipped on win32 with reasons (8e237bb). Windows now: whole tree 3499 passed, 0 failed, 498 skipped; real-window RPC smoke in the interactive session; Settings, CRUD and a portable `neutralino build` screenshotted and read. Wayland: smoke passed under KDE `kwin_wayland --virtual` on the Debian 13 lab. Python 3.11.18: unit + protocol 3686 passed. Records: PLAT-002 mitigated, PLAT-001/003 and UPD-002 blocked with current wording; `maintenance/compatibility.json`, `docs/platforms.md`. Evidence `reports/consolidation/p09/platforms/`.
- Gate at d70fe31: 3989 passed, 3 skipped + 7 serial passed, exit 0, 5:40 (`reports/consolidation/p09/check_all_p09_gate.log`). Runs 1-2 stopped: the guard's module filter also matched the test-loaded example module `neutralino_example_api_explorer` (anchored to the package; the example's write now names UTF-8), then a line-length lint.
- Lab practice (for re-runs): Windows checkout from a git bundle with `core.autocrlf=false` plus the working-tree diff; GUI runs need the lab's interactive session (one-off `schtasks /IT`), since WebView2 does not render from the SSH service session; task scripts need a UTF-8 BOM for PowerShell 5.1.
- Not verified: Windows `run.bat` (no `py` launcher on the lab), native UI suite, tray/dialogs/notifications/clipboard on Windows; macOS and Linux ARM; the owner's live desktop and the 20-item manual checklist (P11).

## Consolidation / P10 (2026-12-04): passed
- **Clean-room apps** (P10.01–04): two delegated agents built seven apps outside the repository. Agent A (Sonnet) built CRUD, settings, file manager and monitor. Agent B (Opus) built a hybrid chart, a Vite/React bridge page and a NumPy managed-update app.
  - Inputs: only the installed wheel, its exported docs and skills, the CLI and public-API introspection.
  - Tests: on the real runtime, with real X11 input on a private Xvfb.
  - Result: 41 + 6 tests passed. The lead checked for private imports (none), read every screenshot and found no leftover processes.
  - Evidence: `reports/consolidation/p10/`, whose README holds the finding table.
- **Defects found, fixed with failing tests first:**
  - `GitHubSource` with a loopback or other API host asked `gh` for the github.com token. During agent B's probing the user's real token reached its in-process fake; it was not stored or logged anywhere. Also, an explicit `env` without `PATH` still found the system `gh` (3899319, UPD-004).
  - `wait_for_window()` returned at the handshake, while the page still showed the spinner (5f403d7).
  - Schedule `range_change` was sent twice per view switch; the test only missed it by asserting early (c9e9328).
  - The cache root was created 0775 under umask 002, and the runtime then refused it (b7d84c3).
  - `filesystemScopes` accepted permissions upstream ignores, which deny every path (6fb9125).
  - New windows had no way to receive data: added `window(state=)` (0bd73f9).
  - The DataTable footer said "1 rows" (5839feb).
  - `components describe` omitted handler and `sync`/`validator` keywords (ab75748).
- **Docs:** gaps closed in 830649a and 03f00c5. Repository-only paths in skills are now labelled.
- **Findings not fixed:**
  - Rejected with evidence: one (a missing example file was present in the wheel).
  - Not reproduced: one (`Button.focus()`).
  - Blocked on an owner decision: an `app.toml` GitHub API base (UPD-005), a build exclude list (PKG-002), and small ui API gaps (UI-001).
- **Repeat (P10.05):** the final wheel (`rerun/wheel.sha256`), built from 03f00c5 into a fresh venv outside the repository, passed all seven consumer suites: 47 passed, 0 failed.
- **Gate at d47bb49:** 4009 passed, 3 skipped + 7 serial passed, exit 0, 4:04 (`reports/consolidation/p10/check_all_p10_gate.log`). Runs 1–2 failed on these, each now fixed:
  - The wheel CLI test had passed only through the umask bug.
  - Two test races: long_task cancelled before any ping landed in the job window; the workspace tasks test asserted before its second save.
  - The register test refused the non-spec status `deferred` (now `blocked`) and a fixed record without a commit.
- **Delegation limits:** the agents are the coordinator's model family and worked from its briefs. Their claim not to have read the source is reported, not verified.
- **Not verified:** the consumer apps on Wayland, Windows and macOS; native dialogs; `activation = "prompt"`.

## Consolidation / P11 (2026-12-04): passed (UPS-THREAD-001 accepted by the owner)
- **Audit (P11.01, passed):** a delegated Opus agent reviewed 92fe067 read-only and wrote five probes (`reports/consolidation/p11/audit/`). Six findings, all fixed test-first: managed release rewrote `app.toml` after `checksums.txt` (7ce1a8a); `app.batch()` held the tree lock and could freeze the loop (bc89a14); sync providers/validators ran on the loop (32f574a); untrusted `Html` links navigated the app window, CSP lacked `form-action` (6d0cf4a); a full-size `.part` made every resume answer 416 (1610456); overlapping form submissions both ran `on_submit` (da1c5eb).
- **Readiness:** `wait_for_window` now returns after React's commit of the first tree plus two frames (a8242fa). WebKitGTK may still present that frame up to about 0.3 s later: UI-002 accepted-risk, pixel test polls the screen.
- **Gate (P11.02, blocked):** at 2cbe931 lint/types/generators pass; parallel 4021 passed, 3 skipped; serial 6 passed, 1 failed (`test_window_events_icon_menu_snapshot_states`, runtime lost at `setMainMenu([])` or hide/show; 4 of the last 5 gate runs). Passes alone 10/10 and in a serial pass alone 4/4. Cause verified in the pinned source: Linux runs `window.*` on the server thread (UPS-THREAD-001). Moving the `window.focus()` tests to the serial pass made it worse and was reverted (2cbe931). A fix needs a runtime fork: owner decision.
- **Artifacts (P11.03, passed):** wheel `99cddd33…b7d9`, sdist `b5c2db8b…be30`, both installed offline in fresh venvs with no Node and a private HOME; 16/16 steps exit 0 each; template screenshots read (`reports/consolidation/p11/release/`).
- **Owner checklist (P11.04, passed):** `reports/consolidation/p11/OWNER_CHECKLIST.md`.
- **Verdict (P11.05, blocked):** `reports/consolidation/FINAL.md`: not ready until the gate passes; manual checks (PLAT-001) and LIC-001/LIC-002 pending. Nothing pushed, tagged or published.
- **Owner decision (2026-12-04): accept UPS-THREAD-001, no runtime fork.** `test_window_events_icon_menu_snapshot_states` carries a non-strict `xfail` limited to runtime loss (`ConnectionLostError`, `NotReadyError`, `RpcError`); other failures still fail. Gate re-run with the marker: exit 0; parallel 4021 passed, 3 skipped; serial 6 passed, 1 xpassed (`reports/consolidation/p11/check_all_p11_xfail.log`). The xfail path did not trigger in that run. P11.02, P11.05 and P11 now passed; `FINAL.md` verdict: ready for owner testing, not release-ready (manual checklist, LIC-001/LIC-002).

## Remediation R1 (2026-12-04): passed, ready for owner verification
- **Scope:** the final remediation brief (canonical build, forms, patch recovery, stage healing, install safety, `[package].exclude`, UI-001, Explorer, coverage evidence, docs, UPD-005). `reports/external-audit/` did not exist; defects were taken from the brief and reproduced first. R1.01–R1.13 passed in `tasks.json`; report and evidence: `reports/remediation/README.md`.
- **Design changes:** none to the architecture. Additions: `tools/build_dist.py` is the only supported build (Node pinned in `.nvmrc`; `license-files` names the renderer licence manifest so a bare build without the renderer fails); `RpcEndpoint.observer` (opt-in, for the Explorer RPC log); `[updates] github_url`; `[package].exclude`; `RowAction.when`, `Window.close()`, read-only `Settings.path`.
- **Delegation:** Explorer (R1.08), coverage tests (R1.09), forms/session (R1.02–03) and install safety (R1.05–06) by agents with disjoint files; each hand-back reviewed and re-tested by the coordinator. Independent audit by a fresh-context agent: 6 findings, 5 fixed test-first (887a866), 1 not applicable (no installs from the never-released old installer).
- **Gate:** run 1 at 887a866 failed 2 (`gh -R github.com/…` from UPD-005; an on_close log asserted before its worker-thread handler ran, same race fixed in 5 more assertions). Run 2 at 7f6338e: exit 0, 4140 passed, 3 skipped; serial 6 passed, 1 xpassed.
- **Artifacts:** clean-clone build at 7f6338e, wheel `0e8b6b1e…11ff84`, sdist `2d57e08e…012016`; both installed outside the repo offline without Node: 19/19 steps, 370 suite tests passed each, update/rollback suites 9 passed each. The first verification run failed 2 in `test_updates_e2e.py` because its fake commands used a shebang with the venv path, which had spaces; fixed in bf62c16.
- **Not verified:** owner desktop (PLAT-001), Windows/macOS for the R1 changes, the Explorer Run button driven through its UI. Nothing pushed, tagged or published.

## Release preparation (2026-12-04, owner request): passed
- **Owner decisions:** publish on PyPI; licence MIT; the project is no longer about PMO, so PMO references are removed (LIC-001 fixed by that decision). LIC-002 fixed: the supplied licence texts are byte-identical upstream copies.
- **Changes (2a3f64d):** `.github/workflows/release.yml` (trusted publishing: tag -> PyPI environment `pypi`, manual run -> TestPyPI environment `testpypi`, canonical build first); `[project.urls]`; absolute README links; PMO wording removed from the package, docs and examples (behaviour unchanged).
- **Evidence:**
  - gate at 2a3f64d: exit 0, 4141 passed, 3 skipped; serial 6 passed, 1 xpassed;
  - clean-clone build: wheel `eab53177…2dad46`, sdist `4f8702b5…d948fd`;
  - both installed outside the repository: 19/19 steps each, 370 passed and 6 skipped, update suites 9 passed each;
  - `twine check --strict` PASSED.
- **Not verified:** the release workflow itself. It runs only on GitHub, after the PyPI publisher and the environments exist.
- **Out of scope (owner decision 2026-12-04): TestPyPI.** Releases go to production PyPI only, from a pushed `v*` tag; the TestPyPI job and the manual `workflow_dispatch` trigger were removed from `release.yml`, and a test pins their absence. The one TestPyPI run started before this decision (Actions run 47419386163) was cancelled.

## Publication (2026-12-04): neutralino-python 0.1.0rc1 on PyPI
- **Release:** published with the owner's authorization. Tag `v0.1.0rc1` (commit 5cea914) ran `release.yml` (Actions run 47419757759); `build` and `pypi` succeeded through trusted publishing. The GitHub environment `pypi` was created for it.
- **PyPI files:** byte-identical to the locally verified artifacts (same SHA-256).
- **Installs from PyPI:**
  - plain `pip install neutralino-python` on Python 3.13: runtime installed, `doctor --smoke` ok, the python-ui app rendered;
  - sdist with `--no-binary` on Python 3.11 without Node: ok.
- **Not done:** no GitHub release was created. GitHub CI is not green (environment causes, see `reports/remediation/README.md`); fixing it is follow-up work. The `testpypi` environment the owner created is no longer used.

## Final release (2026-12-04): neutralino-python 0.1.0, public
- **Owner decisions:** final public release; repository public; production PyPI only; `testpypi` environment removed; the history squashed into one fresh commit; the archived PMO sources removed.
- **Changes:**
  - removed `explorer/`, `migration/`, `tools/verify_provenance.py` and its test, the explorer Vite/TS config and npm scripts, and the old handoff prompts (`IMPLEMENTATION_*`, `START_PROMPT.md`, `REPLACEMENT_README.md`);
  - the bridge checks live on in `tests/unit/maintenance/test_bridge_copies.py`, plus a test that no dependency comes from git;
  - `AGENTS.md` rewritten for the released project; local paths in report logs replaced with placeholders; version `0.1.0`, README requirements, CHANGELOG.
- **History:** squashed into `b7f5d61`. Register evidence was repointed in `2608283`. The pre-release history exists only in the owner's local backup branch. The remote tag `v0.1.0rc1` and its old workflow runs were deleted; 0.1.0rc1 stays on PyPI.
- **Evidence:**
  - gate before the squash: exit 0, 4137 passed, 3 skipped; serial 6 passed, 1 xpassed;
  - clean-clone build: wheel `8287b0a0…3414b`, sdist `39f3cd82…8fd8b3`; `twine check --strict` passed;
  - both installed offline without Node: 19/19 steps each, 376 suite tests passed each, 0 skipped;
  - GitHub CI on `2608283` (run 47439122757): all 12 jobs succeeded;
  - `release.yml` on tag `v0.1.0` (run 47442271751): build and pypi succeeded; the PyPI files are byte-identical to the local build;
  - GitHub release `v0.1.0` carries the same files and `SHA256SUMS`;
  - fresh `pip install neutralino-python` from PyPI gives 0.1.0, `doctor --smoke` ok, and the python-ui template renders on a private Xvfb; `uvx --from neutralino-python neutralino --version` gives 0.1.0.
- **Not verified:** the owner's desktop checklist (PLAT-001); Windows and macOS beyond CI unit and native jobs. GitHub may keep the force-pushed commits reachable by SHA until its own garbage collection.

## Packaging sweep, M0 (2026-12-05): specs 23 and 24
- **Owner decisions:** specs 23 (uv project setup) and 24 (app icon by default) approved as one sweep ("Approve, start M0"). 24-D3a: apps that declare nothing get the generated icon. 23-D2 and 23-D4: the recommended options.
- **Done:** M0 of both specs. Evidence in `reports/sweep/m0/` (`icon.md`, `uv.md`, probe scripts, JSONL logs); fixtures in `tests/fixtures/uv_export/`. The spec 23 probe was delegated to a worker; its fixtures were checked here (no local paths; the raw export is refused and the per-target compile is accepted by `parse_requirements`).
- **Findings:**
  - on Linux the runtime ignores icon files under 4096 bytes, so `set_icon` silently does nothing for them (Windows has no threshold);
  - in bundle mode `set_icon` cannot work (I7);
  - a per-app symlink as `argv[0]` gives each app its own WM_CLASS and Wayland app id;
  - a managed build from a uv export would install a second copy of `neutralino` and `websockets`;
  - the evaluator needs `platform_python_implementation` too.
  The specs are updated with these.
- **Not verified:** Windows taskbar in an interactive session (nobody was logged on; probed from SSH); Wayland dock icon in a real desktop session; macOS. The I4/I7 defects are not yet in `maintenance/issues.json` (spec 24 M1).
- **Next:** sweep step 2, spec 24 M1 (icon checks, staging with padding, `set_icon` fixes test-first, generator).

## Packaging sweep, spec 24 M1–M3 (2026-12-05)
- **Done:**
  - M1 (commit `1662ce6`): icon checks, padding, `set_icon` fix, generator.
  - M2: `icon=` on both Application classes, `[app].icon`, the startup icon for the main and managed windows (`icons/app.png`, `modes.window.icon`), the generated default cached in the user cache, and the per-app `argv[0]` symlink.
  - M3: `--bundle` packs `<resourcesPath>/app-icon.png`; the managed package carries `icon.png`; the installer writes `<data>/<id>/menu-icon.png`, `Icon=` and `StartupWMClass=`; the uninstaller removes the icon.
- **Finding (I8):** GTK on X11 sets no window icon of 512 px or more. On Xvfb, 511 px is set and 512 px is not. The window icon is therefore 256 px: larger declared icons are decoded and scaled down once by a new stdlib PNG decoder and cached. Probes also showed that xprop prints nothing for large icons and reads only 250,000 bytes; the test helper now reads the raw cardinals.
- **Changed test:** the lifecycle restart test now finds runtimes by executable, because `argv[0]` is the per-app symlink.
- **Evidence:**
  - the native icon tests fail without the config entry (mutation) and pass with it;
  - the bundle test fails without the packing step (mutation);
  - on the working tree: 4219 passed, 3 skipped; serial: 6 passed, 1 xpassed.
- **Not verified:** a real Plasma or GNOME dock and menu (lab, M4); Windows.

## Packaging sweep, spec 24 M4–M5, spec 23 M5, release 0.2.0 (2026-12-05)
- **Done:**
  - spec 24 M4 (commit `0ae67e5`): every template writes its icon (`icon.png` + `[app].icon`, or `frontend/icon.png` + `modes.window.icon` for the original scaffold); a config-named icon is read from the project and staged (the SDK serves resources under `/app/`); `doctor --project`.
  - M5 of both specs: `docs/packaging.md` (icon and uv sections, markers), `docs/cli.md`, `docs/desktop-helpers.md`, `docs/ui.md`, MC-ICON, template READMEs, the packaging skill; generated copies refreshed.
  - version 0.2.0, CHANGELOG.
- **Evidence:** `tests/ui/test_template_icon_native.py` reads the window's centre pixel (the project's own file) from source, from a portable build and through the config; mutations fail it. Lab (Debian 13, kwin_x11 + plasmashell): all five templates started with WM_CLASS = app id. Owner check on KDE Plasma: icon shown with `GDK_BACKEND=x11`, none as a native Wayland client from source (expected, documented).
- **Changed tests:** the bundle test removes the scaffold's config icon so it still covers packing; the small-PNG `set_icon` test waits for the 1x1 icon (the window now starts with a 256 px icon, so the first icon seen raced).
- **Independent review** (fresh-context subagent, diff `788dee3..HEAD`): 4 important, 5 minor findings, all fixed test-first in `10706ba` (`tests/unit/test_sweep_review.py`, 21 tests, each failing before its fix): start must not depend on a valid app.toml; icon in an excluded folder; config icon that cannot be staged; release with the version in both files; argv[0] name without an app id; doctor order and blame; decoder inflate limit; three-valued markers; stray `uv.lock`.
- **Not verified:** Windows window and taskbar; macOS; a Wayland dock with a managed install's menu entry; `--bundle` of the new scaffold with its config-named icon on a real window.
- **Release 0.2.0 (delivered 2026-12-05):**
  - full gate on `d5c310d` and again on `5ab4301` (private package cache for every test process): exit 0, 4304 passed, 3 skipped; serial 6 passed, 1 xpassed. Before `5ab4301`, test subprocesses wrote generated icons into the user's cache (`~/.cache/neutralino-python/icons`); those files were left in place.
  - `tools/build_dist.py`: wheel `a0e9bb2c…2674`, sdist `1fc32f0a…0787`; the wheel installed outside the checkout (`init --uv`, doctor icon line).
  - tag `v0.2.0`: `release.yml` run 47494378533 succeeded; the PyPI files are byte-identical to the local build. GitHub release `v0.2.0` carries the same files and `SHA256SUMS`.
  - fresh install from PyPI with a test HOME: `doctor --smoke` ok; the python-ui template renders on a private Xvfb with WM_CLASS = app id.
  - **CI failed** on `5ab4301` (run 47494376818) and on the tag (run 47494378513). In each, one native-linux UI test failed in a run with otherwise identical code: `test_computer_displays_mouse_system_info` (page showed `NE_RT_NATRTER`) and `test_users_table_and_table_block_variants` (field error timeout). Both passed in the two local gates. These are open races, not yet diagnosed. Every other job (unit on 3 OSes, native-other, static, build) succeeded.

## CI root causes, Windows check, release 0.2.1 (2026-12-05)
- **Owner request:** verify Linux and Windows, fix what is found, commit, push, release.
- **VERIFY-CI-001 (8fae5fc), not a race:** runtime 6.11.0 `computer.getDisks` throws on any
  Linux host with a whole block device without a `device` link (hwinfo calls
  `std::filesystem::canonical(<disk>/device)`). A probe on six ubuntu-24.04 runners: Xeon
  6975P-C hosts have `dm-0` and `zram0` (fails every call), other hosts have none. The
  example degrades per route; the native tests predict the failure from `/sys/class/block`.
- **VERIFY-CI-002 (8aa846c), a test race:** the add form was typed into while the closing
  edit modal's fields were still in the DOM; the edit carried the old value revision and was
  dropped as stale. Reproduced at CI load (1 in 384 runs); side by side under overload the
  add-step failure: old 4, fixed 0 of 192 runs. Under that overload only, on EPYC 7763
  runners, both versions miss the 5 s page-side deadline of the delete confirmation; never at
  CI load.
- **Windows (2beb9aa):** generators wrote CRLF on Windows; all text writes in `tools/` now use
  LF, pinned by a test.
- **Windows 11 Pro evidence (this revision's code, LF checkout, CPython 3.13.18):** ruff,
  pyright (`--pythonplatform Linux`, as on CI; for the Windows platform pyright reports 50
  POSIX-only calls that are guarded at runtime), all generator checks, renderer typecheck;
  pytest parallel pass 3748 passed, 13 failed, 550 skipped; serial pass 8 skipped. The 13
  failures are tests that create symlinks (`WinError 1314`: the account has no symlink
  privilege); the same tests pass on CI's windows-2022. `tools/build_dist.py` builds on
  Windows; the wheel installs in a fresh CPython 3.11.18 venv, `runtime install` verifies the
  pinned binary, `doctor --smoke` passes.
- **Finding, not fixed:** on Windows a runtime with a hidden window ignores `app.exit`; the SDK
  ends it after the shutdown grace (10.0 s, exit code 1). A visible window stops in 0.09 s.
  Affects `doctor --smoke` and apps that never show a window. Pre-existing (also on CI's
  windows-2022 in 0.2.0). Owner decision pending.
- **Not verified:** the lab VMs refused this machine's SSH key, so no lab runs; Linux is
  verified on GitHub CI only. Windows tray, dialogs, notifications, clipboard and the native
  UI suite remain unverified.
- **Release 0.2.1 (delivered 2026-12-05):**
  - CI on `69ff117` (run 47540468140): all 12 jobs succeeded. native-linux ran on a host with
    `dm-0` and `zram0` (the type that failed before): 4313 passed, 4 skipped; serial 6 passed,
    1 xfailed. Windows unit jobs: 3765 passed, 242 skipped on CPython 3.11 and 3.13.
  - tag `v0.2.1`: `release.yml` run 47541669775 succeeded; PyPI files are byte-identical to
    the workflow artifacts (wheel `ad20283e…8845`, sdist `d702920f…2390`). GitHub release
    `v0.2.1` carries the same files and `SHA256SUMS`. A local Windows build of the same commit
    gives the same sdist; its wheel differs only in the `Generator:` line (uv 0.13.12 vs
    0.13.10) and the matching `RECORD` line.
  - fresh install from PyPI on Windows 11 Pro (CPython 3.11.18 and 3.13.18, private cache and
    app data): `--version` 0.2.1, `runtime install` hash matches the lock, `doctor --smoke` ok,
    a `ui.AsyncApplication` window rendered and its renderer connected (about 1 s), clean exit 0.
  - fresh install from PyPI on GitHub ubuntu-24.04 (run 47541954419, CPython 3.11 and 3.13,
    test HOME, Xvfb): the same checks passed, plus `init --template python-ui`.

## Windows supported, release 0.3.0 (2026-12-05)

Owner decision 2026-12-05: Windows x64 is a supported platform when its features are
verified; the managed install on Windows stays out of scope.

- **Hidden-window stop (WIN-STOP-001), fixed in `621ff3b`:** the runtime answered `app.exit`
  but kept running only when it arrived while WebView2 was still being set up (upstream
  `webview.h` setup loop drops thread messages); a 4 s wait or a ready window made it work.
  `stop_session` now waits for the window (bounded by the grace) before `app.exit`. Measured
  on Windows 11: hidden 10.02 s / exit 1 -> 0.32 s / exit 0; visible 0.09 s / exit 0. Tests
  `tests/unit/test_windows_stop.py` (failed before the fix). Independent review found that a
  window which never reports readiness lost `app.exit` (the wait used the whole grace that
  the supervisor also bounds); fixed in `e0f6f3a` (wait at most half the grace), the tests now
  model the supervisor timeout; re-measured hidden stop 0.34 s, exit 0. Other review findings
  fixed: install steps in `docs/updates.md`, stale CI table, wording of README/CHANGELOG/platforms.
- **`run.bat` (WIN-RUNBAT-001), fixed in `621ff3b`:** it needed the `py` launcher, absent with
  uv/winget/Store Python; now `%PYTHON%`, else `py -3`, else `python`, exit status returned.
  Tests `tests/unit/test_run_bat_windows.py` run the real launcher under `cmd.exe` (3 failed
  before the fix).
- **Desktop checks on Windows 11 Pro** (`reports/windows-desktop/`, real runtime, private
  profile): clipboard, message boxes, open/save/folder dialogs, notification, tray icon and
  menu click, window and taskbar icon, desktop helpers, portable build through `run.bat`,
  update flow 11/11. Screenshots were read and are not committed (they show the desktop).
- **Upstream limit (WIN-TRAY-001, accepted):** `os.setTray` attaches to the first
  `Neutralinojs_webview` window in z-order of any process. With another Neutralino app open
  the icon landed on that app's window (the runtime removed it again on exit); the tray check
  passed after that app was closed, with the owner's permission.
- **Declared:** classifier `Operating System :: Microsoft :: Windows` (test pins Linux and
  Windows, no macOS); Windows CI unit jobs no longer `continue-on-error`; README, AGENTS.md,
  docs, skills, register (PLAT-002) and `maintenance/compatibility.json` updated.
- **Not verified:** Windows 10; the native UI suite on Windows (its harness is Linux/Xvfb);
  managed install on Windows (not available).
- **CI run 47546572004 on `3592895`:** 11 of 12 jobs passed; `unit (windows-2022, 3.11)`
  failed 1 test (3778 passed): `test_run_bat_accepts_a_quoted_PYTHON` — a quoted PYTHON
  reached the 3.11 venv launcher as `""path""`, which ran python.exe as the script (the local
  3.13 venv hid it). Fixed in `cfd1182` (run.bat strips quotes from PYTHON); reproduced and
  verified locally on 3.11 and 3.13, and a rebuilt portable app started through a quoted
  PYTHON. Not tagged on the red run.
- **Release 0.3.0 (delivered 2026-12-05):**
  - CI on `5cf8fd2` (run 47547776479): all 12 jobs succeeded, Windows unit jobs now blocking.
  - tag `v0.3.0`: `release.yml` run 47548917223 succeeded; PyPI files are byte-identical to the
    workflow artifacts (wheel `58847bbf…dfeb`, sdist `cb3e852e…d1c9`); PyPI shows the classifiers
    `Operating System :: Microsoft :: Windows` and `Operating System :: POSIX :: Linux`. GitHub
    release `v0.3.0` carries the same files and `SHA256SUMS`.
  - fresh install from PyPI on Windows 11 Pro (CPython 3.11.18 and 3.13.18, private cache and
    app data): `--version` 0.3.0, `runtime install` hash matches the lock, `doctor --json --smoke`
    ok (warnings only: WebView2 note, Node/npm absent); `doctor --smoke` (hidden window) 1.55 s.
  - fresh install from PyPI on GitHub ubuntu-24.04 and windows-2022, CPython 3.11 and 3.13 (run
    47549288441, temporary branch deleted afterwards; test HOME, Xvfb on Linux): `--version`,
    `runtime install`, `doctor --json --smoke`, `init --template python-ui` passed on all four.
    The first attempt (run 47549110985) failed on Linux only in the workflow's own `pip show |
    head` under pipefail, after the install had succeeded.
