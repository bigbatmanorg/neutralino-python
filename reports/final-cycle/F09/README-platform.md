# F09 platform and performance qualification (F09-02 Linux, F09-03)

Date: 2026-12-06. Revision: the Xvfb runs used `15c2b61`; the tests and the Wayland
gate added here are in `71b115f`, `b80e947` and `09dce1c`, and their results come
from those commits. Linux only: by the owner's decision of 2026-12-06, Windows and
macOS are deferred (see "Deferred").

Machine (every number below): Intel i7-10875H, 8 cores and 16 threads, 31 GiB RAM,
Debian 13 (trixie), kernel 6.12, Python 3.13.5, WebKitGTK 2.54.3 (libwebkit2gtk-4.1),
GTK 3.24.49, Xvfb 21.1.16, KWin 6.3.6, libwayland 1.23.1, and the Neutralinojs runtime
pinned at v6.11.0. The machine was otherwise idle apart from the desktop session.

Evidence: `evidence/platform/` (logs with local paths removed; `canvas.json` and
`wayland-flows.json` are written by the tests).

## F09-02 Native platform gates (Linux)

### Xvfb (the default native gate)

Command (from the gate's two phases, run on the touched files only):

```sh
PYTHONWARNDEFAULTENCODING=1 uv run pytest -q -n 4 -m "not serial" tests/ui/test_designer_native.py \
  tests/ui/test_terminal_native.py tests/ui/test_streaming_native.py tests/e2e/test_wayland_smoke.py \
  tests/ui/test_perf_native.py
PYTHONWARNDEFAULTENCODING=1 uv run pytest -q -m serial <same files>
```

| Phase | Result | Log |
|---|---|---|
| parallel (`-n 4`) | 37 passed, **1 failed**, 1 skipped (live Wayland smoke, opt-in), 64 s | `xvfb-parallel.log` |
| serial | 1 passed (Markdown 100k click latency), 8 s | `xvfb-serial.log` |

These cover the Designer (15 tests: open, edit, save, parity, simulate, run and stop,
clipboard, drafts, bindings, Quick GUI, build), the Terminal (10 tests) and
streaming/LogViewer (10 tests), all with real XTEST input and screenshots.

**Failure, pre-existing (Failed, not fixed: outside this worker's scope):**
`tests/ui/test_terminal_native.py::test_process_output_shows_stderr_and_exit_code`
asserts `["out-line", "out-two", "err-line"]` as the first rows, and got
`['err-line', 'out-line', 'out-two', …]`. Run on its own it failed 1 time in 6, so
it is not only a load problem. `ProcessSession` reads stdout and stderr through two
pipes. Its docstring says the two streams are "kept apart, each in order", so their
relative order is not guaranteed. The test asserts an order between the two streams.
That is a test defect (a race), and it can make the full gate red at random.
Proposed fix, for the coordinator: compare the stdout rows and the stderr row
separately, or have the child wait for its stdout to be shown before it writes
stderr.

### Private headless KDE Wayland (opt-in)

`tools/wayland_gate.sh` starts `kwin_wayland --virtual` inside `dbus-run-session`,
with its own socket (`neutralino-wl`) in a new private `XDG_RUNTIME_DIR` (mode 0700,
marked with `.neutralino-wayland-gate`) and a temporary HOME/XDG configuration.
It removes `DISPLAY`, `WAYLAND_DISPLAY`, `XAUTHORITY` and the session bus first.
Inside that compositor it runs `tests/e2e/test_wayland_smoke.py` and
`tests/e2e/test_wayland_flows.py`. The flows module only runs with
`NEUTRALINO_TEST_WAYLAND_PRIVATE=1`, which the script sets. It refuses a runtime
directory without the marker. Its `sandbox` fixture gives every window
`GDK_BACKEND=wayland`, the absolute socket path and no `DISPLAY`. The default gate
does not depend on any of this: there the module is skipped (9 skipped).

| Run | Result |
|---|---|
| `sh tools/wayland_gate.sh` ×3 | 11 passed each time, about 30 s per run (`wayland-gate-run{1,2,3}.log`) |

What ran on Wayland:

- **Smoke** (existing): launch, title, RPC round trip, a second window, clean exit.
- **Designer** (new): open a project, select a canvas node, Ctrl+D, Ctrl+Z and Ctrl+D
  again (three confirmed Python edits), save with the button, check the file on disk.
  It also checks that the runtime process has `GDK_BACKEND=wayland`, the private
  socket and no `DISPLAY`, and that the harness's Xvfb has no window with that
  title. Open to canvas took 2.15 s; the viewport was 1260×900.
- **Terminal** (new): interactive bash with typing, `$((6*7))`, a taller element so
  that `stty size` follows the PTY resize, Ctrl+C on `sleep 30`, and 2 MiB to a
  second terminal whose page-side SHA-256 equals Python's (0.49 s).
- **Reused unchanged from `tests/ui`** (the same functions, imported): 1 MB
  multibyte text hash; three concurrent Markdown streams; hostile model text
  sanitized; reload mid-stream; LogViewer scroll while an answer streams; Terminal
  reload mid-output replay without loss.

Limits of the Wayland run (**Not run** on Wayland):

- **Real input.** A headless compositor has no input device. The only injection tool
  installed here is `ydotool`, which uses uinput and would reach the real desktop
  session, so it is not used. Input is dispatched in the page to the page's own
  handlers (`tests/perf/perf_probe.mjs`): a pointer press, keydown, a button click,
  and xterm's `insertText` input event. The real-input versions of these flows run
  on Xvfb.
- **Screenshots, clipboard, native dialogs, drag and drop with real pointer motion.**
  There is no capture client for the virtual output in this setup.
- **The 25 X11-input tests** of the three files (xdotool, XTEST, X11 screenshots)
  are not ported. They need real input.

## F09-03 Resource and performance gates

New tests: `tests/perf/test_budgets.py` (no window) and
`tests/perf/test_canvas_native.py` (real Designer window on Xvfb with XTEST input).
Every timing test is `serial`, so the gate runs it in its serial phase without
parallel load. It takes the best of N runs (no-window tests) or a p95 over 12-158
samples (canvas). A budget is the measured baseline with headroom, or the spec
target where spec 11 names one. With `NEUTRALINO_RECORD_PERF=1` the canvas numbers go
to `evidence/platform/canvas.json`.

Results on the new tests: gate parallel phase 7 passed, 9 skipped (the Wayland flows);
serial phase 9 passed, about 50 s (`perf-parallel.log`, `perf-serial.log`).

### Budgets

| Area | Measured baseline (method) | Budget | Spec 11 target |
|---|---|---|---|
| Canvas 1,000 nodes: frame interval p95 during real pointer moves | 23-27 ms (p50 16), 147-158 frames, 45 moves | ≤ 33 ms | ≤ 33 ms. **Met** |
| Canvas 1,000: RPC calls during hover | 0 | 0 | no RPC per pointer. **Met** |
| Canvas 1,000: click to selected (outline row) p95 | 119-139 ms | ≤ 250 ms | none |
| Canvas 1,000: Ctrl+D/Ctrl+Z until the call returned in Python, p95 | 175-197 ms (key to Python p95 103-129 ms) | ≤ 250 ms | ≤ 250 ms. **Met** |
| Canvas 1,000: runtime start until all nodes are on the canvas | 3.0-3.3 s | < 15 s | none |
| Canvas 2,000 (upper bound): frame p95 | 30-33 ms | ≤ 50 ms | not set |
| Canvas 2,000: select p95 | 189-242 ms | ≤ 400 ms | none |
| Canvas 2,000: commit p95 | 312-334 ms | ≤ 500 ms | **misses 250 ms** (finding 1) |
| Canvas 2,000: open | 3.7-4.4 s | < 20 s | none |
| `import neutralino` (wall time, best of 5, minus the empty interpreter) | 87-98 ms | < 350 ms | none |
| `import neutralino.ui` | 146-148 ms | < 500 ms | none |
| Import set of `neutralino` | no ui, process, streaming, designer, development, mcp, cli, devtools, pty, httpx(2), mcp, winpty | exactly that | no eager dev/MCP/HTTP/PTY. **Met** |
| Import set of `neutralino.ui` | no process, streaming, designer, development, mcp, pty, httpx(2), winpty | exactly that | **Met** |
| Peak RSS (VmHWM) after `import neutralino` | 30,140-30,304 KiB (interpreter alone 10,176) | < 45,000 KiB | none |
| Peak RSS after `neutralino.ui` plus a 1,000-node page (no window) | 39,056-39,064 KiB | < 60,000 KiB | none |
| SSE: 10,000 events (576 KB) in 11,895 random 1-97 byte fragments, decoded and checked | 57-62 ms | < 500 ms | final event list equals expected. **Met** |
| PTY: 10 MiB through a real pseudo-terminal into `TerminalSession.read`, SHA-256 checked | 114-142 ms (71-92 MiB/s) | < 2 s | no corruption or drops. **Met** |
| TermLog (Terminal buffer): 10 MiB appended | 0.4-0.6 ms | < 100 ms | none |
| TextLog (StreamingText/Markdown): 101,400 characters in 20,280 deltas | 10.5-13 ms | < 250 ms | none |
| LogStore (LogViewer): 150,000 records, 100,000 kept, drop counted | 410-606 ms | < 2.5 s | bounded, explicit drop count. **Met** |
| Renderer initial load (index JS + CSS that `index.html` loads) | 1,540,501 B | < 1,900,000 B | none |
| Renderer total (manifest) | 5,554,384 B (202 files) | < 7,000,000 B | none |
| Runtime payload of a desktop build (vendored `neutralino`, development payload excluded) | 9,307,980 B | < 11,500,000 B | measured apart from the SDK. **Met** |
| Wheel / sdist (`build_dist.py --no-prepare`) | 5,191,227-5,193,693 / 4,667,792-4,670,216 B | < 6,500,000 / 6,000,000 B | none |

Native numbers from the tests that already existed (Xvfb, run on their own, 2026-12-06),
which already had their own bounds:

| Test | Measured |
|---|---|
| `test_ten_mib_flow_control_hash_and_responsiveness` | 10 MiB in 3.05 s (3.28 MiB/s end to end, page hash equal), max unacked 1 MiB, click latency 138-172 ms during the flood |
| `test_markdown_100k_token_deltas…` (serial) | 22,203 deltas; paced DOM update rate 18.5 Hz (bound ≤ 60 Hz), stream items 23.1 Hz; click 113-188 ms while streaming against 154-168 ms idle; final HTML equals Markdown |
| `test_logviewer_100k_records…` | extend 0.51 s, shown 0.62 s, DOM rows 29-40, scroll jump 91-105 ms, search 0.41 s |
| `test_perf_baseline_and_delay` | see the regression table |

### Regression against the earlier baseline

The only earlier performance record on this machine is
`reports/consolidation/p00/perf.json` (2026-12-04), from the same test,
`test_perf_baseline_and_delay`. There is no 0.3.0 release build offline: `dist/` and
the uv cache hold later development builds, and their hashes differ from the
release. Release-to-candidate artifact sizes are therefore **Not run**.

| Metric | 2026-12-04 | 2026-12-06 (3 runs) | Change | Investigation |
|---|---|---|---|---|
| click to render p50/p95 | 51/62 ms | 51/53-61 ms | none | |
| keystroke frame p95 | 17 ms | 17-18 ms | none | |
| 1,000 prop updates | 0.059 s | 0.057-0.063 s | within ±7% | |
| chart: 10,000 appends | 0.745 s | 0.816-0.832 s | **+10-12%** | The append path (`_bases.py` `append`, `_charts`, `_component.convert`, `_protocol`) has not changed since 2026-12-04 (`git log`). Profile: every append copies the kept history (up to `max_points`) and validates the rows, which is O(max_points) per call. That is pre-existing; see finding 4. |
| test-process RSS | 51,040 KB | 62,140-66,508 KB | **+22-30%** | This is the RSS of the pytest process, including the test harness and every collected module, so it does not measure the SDK. The SDK alone is now measured and budgeted by peak RSS (table above). |
| runtime process tree RSS | 588,780 KB | 606,592-614,264 KB | +3-4% | |
| renderer bytes | 2,082,133 (11 files) | 5,554,384 (202 files) | **+167%** | New lazy chunks (terminal 398 KB, richtext 444 KB, emoji 488 KB, esm 729 KB, markdown) and licence files. The eager `index` JS grew from 1,052,970 to 1,271,332 B (+21%). Owner acceptance needed (finding 3). |

### Findings

1. **Canvas commit at 2,000 nodes misses the 250 ms target** (p95 312-334 ms, Xvfb).
   One `DesignerService.edit` (an `update_props` of one prop, measured directly) takes
   49 ms p50 at 1,000 nodes and 87 ms at 2,000, so it grows with document size. At
   1,000 nodes every spec target is met. Proposal: document 1,000 nodes as the
   supported size at the spec targets and 2,000 as working but slower, or make the
   edit cost independent of document size (owner decision). The 2,000-node bounds
   are regression guards only.
2. **The Designer outline has no search and no virtualization**: 2,000 rows are all
   in the DOM. Spec 11 asks for "responsive tree search". There is no search to
   measure (**Not applicable** today; a backlog item).
3. **Renderer payload growth** (+167% total, +21% eager JS) since 2026-12-04, caused
   by the F02 components. The new budgets cap it from here on. It needs the owner's
   acceptance under spec 11's ">10% … investigated, owner approves if unavoidable".
4. **`Chart.append` copies the whole kept history on each call**, so 10,000 single
   appends cost 0.26 s of Python CPU without a window. This is pre-existing. A
   batched `extend` avoids it. Backlog; not changed here.
5. **Flaky native test**: `test_process_output_shows_stderr_and_exit_code` (see F09-02).

### Owner decisions (2026-12-06, in chat)

- **Finding 1 (canvas size)**: 1,000 nodes per page is the documented supported size at
  the spec targets (`docs/designer.md`, "Limits: page size"). 2,000-node pages work but
  an edit takes 312-334 ms p95 (over the 250 ms target). Optimising larger pages
  (edit cost independent of document size, outline search and virtualisation) goes to
  the backlog. Register: `PERF-002` (accepted-risk).
- **Finding 3 (renderer size)**: the budgets are accepted: initial load < 1.9 MB
  (measured 1,540,501 B), total < 7 MB (measured 5,554,384 B; 2,082,133 B on
  2026-12-04, the growth is the lazy terminal, rich text, emoji and CodeMirror chunks).
  Register: `PERF-003` (accepted-risk).

### Proposed gate changes (not made: `tools/check_all.sh` is outside this worker's scope)

- None are needed for the budgets. `testpaths = ["tests"]` collects `tests/perf`, and
  the existing `-m serial` pass runs the timing tests. The serial phase grows by about
  50 s (the canvas test, 2 window sessions). The payload test builds the wheel and
  sdist with `--no-prepare` (about 2 s) in the parallel phase.
- Optional: run `sh tools/wayland_gate.sh` (about 30 s) as a separate, opt-in Linux
  step before a release, never inside the default gate.
- Fix or rewrite the flaky stdout/stderr ordering assertion before relying on a green
  gate.

## Deferred and Blocked

- **Windows WebView2** Designer, terminal and stream desktop tests: **deferred** by the
  owner's decision of 2026-12-06 (Windows and macOS out of this phase). Nothing was run
  on Windows.
- **macOS**: deferred (PLAT-002), not run.
- **Wayland real input, screenshots, clipboard and dialogs**: Not run (see above).

## Not verified

- The full gate (`tools/check_all.sh`) was not run by this worker. Only the touched
  areas were run.
- The numbers come from one machine. CI runners (4 cores, mixed hardware) were not
  measured. The bounds have headroom, but the canvas bounds at 2,000 nodes and the
  1,000-node frame p95 (target 33 ms, measured up to 27 ms) leave the least margin.
- Release-to-candidate comparison of import time, RSS and artifact sizes (no offline
  0.3.0 release artifact).
- The Wayland input path is DOM-dispatched, not real compositor input.
