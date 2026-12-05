# F00 decision report: baseline and feasibility gate

Date: 2026-12-05. Baseline: neutralino-python 0.3.0, commit `c6ae4bd` (tag `v0.3.0` is
`5cf8fd2`; `c6ae4bd` only adds release evidence). Nothing under `src/`, `tests/`, `tools/`,
`renderer/`, `skills/`, `docs/`, `examples/` or the dependency files was changed. Everything
in this phase lives in `reports/final-cycle/F00/` (prototypes, logs, evidence) and is not
committed yet.

**Recommendation: GO for F01**, with the decisions in section 3 and the owner questions in
section 5. Every mandatory gate has passed on Linux and Windows. The one item that is not
available, the beta MCP Skills extension in a released SDK, is allowed by the roadmap
because the fallback is proven. **Owner approval: 2026-12-05.** The owner approved F00, every decision in section 3 and the
recommended answers to Q1 to Q5 (httpx2 is the single HTTP stack).

Platforms used:
- Linux: Debian 13, x86_64, WebKitGTK through the pinned runtime `neutralino-linux_x64`
  6.11.0, private Xvfb display. Mostly CPython 3.13.5; installed-wheel checks used CPython 3.11.
- Windows: the Windows Server 2022 lab VM (build 20348), x64, WebView2, the pinned
  `neutralino-win_x64.exe` 6.11.0 (sha256 `878d5a7c…30fa6`, matching
  `contracts/upstream-lock.json`), CPython 3.11.18, 3.12.16 and 3.13.18 from uv.
  GUI runs used the interactive desktop session.

## 1. Gates

| Gate | Verdict | Short evidence |
|---|---|---|
| F00-01 Baseline | **GO** | Linux full gate passes. Windows unit suite passes in the CI configuration. Windows desktop smoke passes. The SDK wheel rebuilds byte-identical to the release. Inventory written. |
| F00-02 Renderer | **GO**: one scoped same-document RenderHost, no iframe, no second renderer | 33 of 33 nodes match the stock runtime on WebKitGTK and WebView2. Design mode blocks app actions. Portals, notifications and theme stay per canvas. Real keyboard move and pointer resize work on both. |
| F00-03 Generator and packaging | **GO**: flat uv package, package-local metadata | The generated wheel installs and runs outside the checkout on Linux and Windows. Portable runs on both OS. Linux managed installs and runs. Per-ABI compiled payload works in a Windows portable build. |
| F00-04 Terminal | **GO**: stdlib PTY (Linux), pywinpty ConPTY (Windows), xterm.js, existing RPC credits | Interactive app, resize, Ctrl+C, split UTF-8, 10 MiB flood, slow consumer, teardown with a grandchild and 40 s idle all pass on both OS. |
| F00-05 HTTP and streaming | **GO**, with a change: our own bounded WHATWG decoder instead of httpx-sse | Decoder, cancellation, POST never retried and explicit reconnect pass on both OS. RPC relay and Markdown final parity pass (Linux, in-memory peer and Node). |
| F00-06 Transactions and MCP | **GO** on the fallback; the beta extension in a released SDK is **Blocked** (allowed) | 140 kills with recovery, a 2-writer race and stale or replayed tokens pass on Linux and Windows. 184 MCP checks pass on both OS. One service gives the same answers through CLI, MCP and RPC. |
| F00-07 Decision | **GO**, approved by the owner on 2026-12-05 | This report. |

## 2. Evidence by gate

Each path is under `reports/final-cycle/F00/`. "Verified" means the check ran and its
output was read.

### F00-01 Baseline

- **Provenance (Verified).**
  - The supplied archive `neutralino-python-main (1).zip` (sha256 `c4099b83…`) is
    byte-identical to the tree of `c6ae4bd` (1402 files).
  - The local `main` was 12 commits behind `origin` and was fast-forwarded to `c6ae4bd`.
  - Recovery point: the local branch `recovery/0.3.0-baseline` at `c6ae4bd`. It has not been pushed.
- **Generated files (Verified).** `build_dist.py --prepare-only` passes (`logs/prepare.log`).
  The renderer build hash `61b728a0b5f2` reproduces.
- **SDK release artifacts (Verified).** Rebuilt locally, byte-identical to the published 0.3.0
  files: wheel `58847bbf…dfeb`, sdist `cb3e852e…d1c9` (`logs/pkg-sdk-build.log`).
- **Linux full gate (Verified).**
  - Run in a clean detached worktree of `c6ae4bd` with the pinned runtime:
    `nice -n 10 sh tools/check_all.sh`.
  - Result: EXIT 0, 4322 passed, 9 skipped (6 cmd.exe-only, NTFS junctions, Xvfb focus
    MC-ICON, opt-in Wayland). Serial pass: 6 passed, 1 xpassed. About 6 min
    (`logs/linux-full-gate.log`).
  - The same gate in the main checkout fails at lint only, because of the untracked handoff
    tool `final-cycle/tools/check_handoff.py` (`logs/linux-gate-in-checkout-with-overlay.log`).
    See owner question Q3.
- **Windows unit baseline (Verified).**
  - Command: `pytest -p no:cacheprovider -q -n 4 -rs tests` with
    `PYTHONWARNDEFAULTENCODING=1`, in an LF clone of `c6ae4bd` without `.upstream`
    (the CI configuration).
  - Result: 3774 passed, 548 skipped, 0 failed, 33 s (`logs/windows-baseline-unit.log`).
  - Skip reasons: 302 "native: Xvfb not installed"; the rest are POSIX-only behaviour.
  - **Finding (test side, pre-existing):** with `.upstream` copied in, 47 tests fail.
    `tests/support/native.py:60` and `tests/conftest.py:90` hard-code
    `neutralino-linux_x64`, so on Windows they pick the Linux binary
    (`logs/windows-baseline-unit-with-runtime.log`). CI is not affected, because its
    Windows job never fetches `.upstream`.
- **Windows desktop smoke (Verified).** `neutralino doctor --json --smoke` in the interactive
  session: "runtime answered (x64) in 2.66s" (`logs/windows-doctor-smoke.log`).
- **Windows desktop scripts (Not run).** The scripts in `reports/windows-desktop/` use the
  clipboard, dialogs, tray and notifications of the session they run in, and the only Windows
  lab session is your own. See owner question Q4.
- **Inventory (Verified).** `inventory.json` (generator: `prototypes/inventory.py`) lists:
  - 245 component contracts, 21 prop kinds, 36 components with slots;
  - 9 skills, 13 CLI commands, 144 native API entries;
  - which new dependencies are absent today: httpx, httpx-sse, mcp, pywinpty, @xterm/xterm;
  - that no terminal or log component exists today (only Dialog, Markdown and MarkdownEditor
    match those names).

### F00-02 Renderer

Prototype: `prototypes/designer/`. It uses the existing renderer adapters through Vite
aliases; the runtime renderer is not changed.
- **Design host.** A DesignSession implements the Session interface. Each canvas has its
  own React root, a MantineProvider scoped with `cssVariablesSelector`, a portal layer inside
  its frame and its own notification store.
- **Real input.** Linux uses XTEST (xdotool). Windows uses SendInput, guarded so that it can
  only reach the probe window.
- **Fixture.** `fixture.json` has 34 nodes: AppShell with header and navbar, Tabs (Form with
  TextInput, Select and submit Button; DataTable), SimpleGrid with a LineChart card and a
  card holding an open Popover, and an open Modal with scroll lock.
- **Parity with the stock runtime renderer (Verified on both).**
  - Fields compared per node: type, tag, role, text, shown, in-portal, size.
  - WebKitGTK: 33/33 nodes, 0 differences, both with and without the design overlay policy
    (`evidence/renderer-linux/parity-*.json`).
  - WebView2: 33/33 nodes, 0 differences in type, tag, role, text, shown or portal. There are
    13 width-only differences, all of the same cause: the runtime page reserves the 15 px
    classic scrollbar while the modal locks scrolling (741 vs 756 px; 337 vs 345 px for
    half-width cards). WebKitGTK uses overlay scrollbars, so the difference does not appear
    there (`evidence/renderer-windows/parity-*.json`, `runtime.png`).
- **Design mode cannot run app actions (Verified on both).** Real clicks on Save and on a
  tab, plus typing, log 0 events and only change the selection. In simulate mode the same
  clicks are logged locally and nothing is dispatched.
- **Overlays (Verified on both).**
  - Without the design policy, the open Modal sets `data-scroll-locked` on the document body
    and its focus trap pulls focus into canvas B.
  - With the design policy (no scroll lock, no focus trap, no focus return), neither happens.
- **Scoping (Verified on both).**
  - A notification for canvas B renders only in B.
  - The dark theme in canvas B leaves the document light.
  - Portals render inside their own canvas frame.
- **Editing (Verified on both).**
  - Keyboard move in the outline (Space, Down, Space, as real key events): order
    `n11,n12,n13` becomes `n12,n11,n13` with exactly 1 commit.
  - Pointer resize of a card: width 370 to 250 px with 1 commit on release.
  - Screenshots: `design-after-edits.png`.
- **Scale (Verified).**

  | Engine | Nodes | Mount | Commit-to-paint p95 | Hit-test p95 |
  |---|---|---|---|---|
  | WebKitGTK | 1002 | 494 ms | 22 ms | 1 ms or less |
  | WebKitGTK | 2002 | 491 ms | 28 ms | 1 ms or less |
  | WebView2 | 1002 | 120 ms | 33 ms | 0.1 ms |
  | WebView2 | 2002 | 180 ms | 33 ms | 0.1 ms |

- **Findings to carry into F03:**
  1. Ids are duplicated across canvases (33 duplicate `data-ui-id` in the document).
     `renderer/src/components/misc.tsx:224` looks nodes up through `document`; such lookups
     must be scoped to the canvas root.
  2. Mantine's global body typography must be applied to each canvas frame. Without it,
     widths differ.
  3. In design mode, Mantine's document-level outside-click handler logs a `close` event in
     canvas B when canvas A is clicked. It is only logged, never dispatched; the real host
     must drop it.
  4. WebView2 receives keys only after a real click in the web content. Activating the
     window alone is not enough. Windows `SendInput` key events must carry scan codes,
     because dnd-kit reads `KeyboardEvent.code`.
  5. At 150 % scaling the runtime sizes windows in physical pixels: a 1000x720 window gives
     a 652x443 CSS viewport. This is upstream behaviour. Designer previews must state the
     size in CSS pixels.

### F00-03 Generator and packaging

Prototype: `prototypes/generator/gen.py`. The chain is AppSpec, then design, then a file plan
(path, owner, sha256), then emitted Python, which is validated against the SDK contracts and
compiled but never executed during generation. Output: a flat uv package with
`demo_app/_app_metadata.json` and `demo_app/assets/icon.png`, read through
`importlib.resources`.

- **Determinism (Verified).** Two runs give byte-identical plans and trees
  (`evidence/generator-linux/plan.json`).
- **Installed wheel outside any checkout (Verified on both).**
  - Setup: a clean venv with only the app wheel and the 0.3.0 SDK wheel, started from an
    empty working directory. On Linux, PATH had no Node, uv or checkout.
  - The console script opens a window titled "Demo App" with an icon (Linux: `_NET_WM_ICON`;
    Windows: `WM_GETICON` big and small).
  - The generated page, driven by real clicks, calls the user's function through the
    generated binding: "Report: all records", then "Report: all records (details included)"
    (`evidence/generator-{linux,windows}/installed.json` and screenshots).
- **Portable (Verified).**
  - Linux: a portable build of the generated app runs (597 files).
  - Windows: a real `neutralino build` portable (591 files) runs with the per-ABI payload;
    see F00-04.
  - The current builder refuses compiled imports with a clear message, on both OS
    (`logs/pkg-portable-compiled.log`, Windows: "imports modules the portable build does not
    provide: winpty").
- **Linux managed (Verified).** Build (604 files), offline install into a private HOME
  ("installed Demo App 0.1.0"), and the launcher opens the window
  (`evidence/generator-linux/builds.json`, `managed.png`).
- **Managed update path (Not run) for the new layout.** The existing updater is covered by
  the baseline suite. F07 must run update and rollback with the generated layout.
- **Pre-existing 0.3.0 defect (Verified, reproduced).**
  - An app made with `neutralino init --template python-ui --uv` builds a wheel without
    `app.toml` and without the icon.
  - Installed from that wheel, it fails at start: `ValidationError: no app.toml in
    …/site-packages/demo_app` (`logs/pkg-init-uv-installed-wheel.log`).
  - The package-local metadata decision fixes it. F01 needs a regression test first.
- **Other findings:**
  1. A managed build fails when `uv.lock` points to a local find-links SDK wheel (no hashes).
     The prototype was relocked against PyPI (`logs/pkg-managed-build.log`).
  2. The managed manifest takes its name from the folder name (`gen1`), not from the app
     metadata.
  3. uv picked CPython 3.14.10 for the generated project, because `requires-python` has no
     upper bound and 3.14 is not in the tested matrix.
  4. On Windows, `Popen.terminate()` on a console-script `.exe` (or on a venv's
     `python.exe`) stops only the launcher; the app keeps running. Run and stop in Designer
     must own the whole process tree (Job object).

### F00-04 Terminal

Prototypes: `prototypes/terminal/`.
- Linux: `pty_session.py`. A helper interpreter calls `os.login_tty`, then `execvp`.
  Teardown kills by session id. The PTY is read only when the consumer pulls.
- Windows: `winpty_session.py` (pywinpty, ConPTY backend, Job object with kill-on-close).
- Both platforms use one xterm page (`src/main.ts`). The page asks for the next stream item
  only after `term.write` has called back, so the existing RPC credit window (16 items)
  provides backpressure without any protocol change.

| Check | Linux (WebKitGTK) | Windows (WebView2, ConPTY) |
|---|---|---|
| Interactive app, real typing | curses TUI; key `x` arrives | console app; key `x` arrives |
| Resize from a real window resize | 109x36 to 147x50, SIGWINCH, `KEY_RESIZE` | 122x36 to 164x49, child sees the new size |
| Ctrl+C from the keyboard | SIGINT, exit 130, grandchild gone | KeyboardInterrupt, exit 130, grandchild gone |
| Teardown of a running session | session members killed, none left | job members [child, grandchild] killed, none left |
| Split UTF-8 and escape sequences | "A漢B RED 😀 END", byte hash equal | same line shown, transport hash equal |
| 10 MiB flood | 4.89 s, hashes equal, 0 sequence errors, page lag max 27 ms, Python RSS 34.6 to 34.6 MiB | 1.91 s, hashes equal, `DONE` line shown, lag max 4 ms, working set 45.5 to 63.0 MiB |
| Slow consumer (20 ms per chunk, 2 MiB) | unacknowledged bytes at most 394,110, below the 524,288 window | at most 554,991 (see finding 3), all 2.12 MB delivered |
| 40 s silence (above the 30 s idle timeouts) | 3 heartbeats, end seen | 3 heartbeats, end seen |
| Search and serialize addons, file descriptors | work; fds 14 to 14 | not measured |

Evidence: `evidence/terminal-{linux,windows}/terminal.json`, screenshots and logs.

- **Compiled Windows dependency in a portable app (Verified).**
  - pywinpty 3.1.2 was installed per ABI from Linux with
    `uv pip install --target vendor-abi/cp3XX-win_amd64 --python-platform
    x86_64-pc-windows-msvc --python-version 3.X --only-binary :all:`.
  - A boot step selects `vendor-abi/<interpreter tag>`. The Windows run used CPython 3.13
    from the portable build; ConPTY loaded from `vendor-abi\cp313-win_amd64`.
  - CPython 3.11 loads its own `cp311` payload and drives ConPTY.
  - CPython 3.12 (no payload) is refused: "this build has compiled parts for
    cp311-win_amd64, cp313-win_amd64, not for this Python (cp312-win_amd64)".
  - The interpreter has no pywinpty of its own.
  - Size: 6.7 to 6.8 MiB per ABI. Only the `.pyd` (about 560 KB) differs between ABIs.
  - Prototype: `make_portable_abi.py`.
- **Findings:**
  1. ConPTY is not byte-transparent. It renders the console screen as VT sequences. On
     Windows only transport integrity (Python to page) can be hashed, not child-to-page
     bytes. Tests and docs must say so.
  2. With pywinpty 3.1.2 on Server 2022, `cancel_io()` leaves the pipe returning empty reads
     forever. The design is therefore: one outstanding blocking read, reused by the next
     pull; `cancel_io()` only at close. `cancel_io()` with no read pending raises "Element not
     found", which is suppressed.
  3. pywinpty returns whatever is available, so an item can exceed 32 KiB. The production
     reader must cap item size for the credit window to bound bytes.
  4. `OpenConsole.exe` (the ConPTY host) is not in the session's Job object. When its owner
     was killed, it survived; a killed debug script left one running. The production design
     must put the host in a kill-on-close job, or run the app itself in one.
  5. A child started by the session program in the first microseconds, before the Job
     assignment, could escape (pywinpty cannot start the child suspended). Documented
     residual risk.
  6. On Windows the child's stdout is a console. Python's console writer cannot take part of
     a UTF-8 sequence; raw byte writers need `WriteFile` under code page 65001.
- **Not run (moves to F02A):** 3 concurrent sessions, IME, read-only attach, replay
  fidelity, Windows on ARM.

### F00-05 HTTP and streaming

Report: `streaming.md`, from a helper agent. I checked its logs and reran its scripts on
Windows.
- **httpx-sse 0.4.3 is not usable as the parser.**
  - It has no limits: a 64 MiB line without a newline peaks at 192 MiB.
  - It breaks WHATWG in 11 of 34 written cases and in 133 of 3000 fuzzed streams: BOM,
    `retry` parsing, empty dispatch, response charset, content-type matching.
  - Evidence: `logs/streaming-httpx-sse-probe.log`; Windows:
    `logs/windows-streaming-httpx_sse_probe.log`.
- **Our bounded decoder (SSE, NDJSON, UTF-8 text; stdlib only)**, results on Linux and
  Windows:
  - 9/9 tests pass and 6/6 deliberate spec mutations are caught.
  - 3000 fuzzed streams match the oracle whole, fragmented and byte by byte.
  - A 64 MiB line is refused at 1 MiB with a 1.06 MiB peak.
- **httpx client**, 16/16 on Linux and Windows (`logs/streaming-client-tests-linux-fin-fixture.log`,
  `logs/windows-streaming-run_client_tests.log`):
  - `task.cancel()` closes the socket in about 1 ms;
  - a POST is never retried;
  - an explicit GET reconnect resends `Last-Event-ID`, honours a capped `retry`, gives up
    after the attempt limit, and can be cancelled during backoff;
  - status and content type are checked before parsing;
  - error bodies are cut to 64 KiB.
  - My fix to the fixture: the first Windows run failed 4 tests because the fixture ended
    streams with a TCP RST, and Windows drops unread data on RST. It now ends with FIN inside
    an unfinished chunk, which is just as abrupt for HTTP. Linux and Windows both pass after
    the change.
- **Existing RPC (Verified, in-memory peer from `tests/unit/test_rpc.py`).**
  - 47.6k events/s with 64 events per chunk.
  - With no credit, only 17 events are pulled from HTTP.
  - Cancelling on the RPC side closes the HTTP socket in a median 0.65 ms.
  - Not run through a native runtime window.
- **Streaming Markdown (Verified in Node with jsdom).** The final HTML equals
  `sanitize(marked.parse(full))` in 18 of 18 variants, with 0 injections. Two required design
  rules come from this:
  1. sanitize the joined HTML once at the end;
  2. re-parse once more if link definitions appeared.
  - Sending deltas with sequence numbers costs 100 to 250 times fewer RPC bytes than resending
    the whole text.
  - Not run: webview rendering cost.
- **Not run:** compressed responses (a deflate bomb could expand about 1000x per chunk before
  our limits apply; use `Accept-Encoding: identity` or bounded decompression, plus a test),
  proxy, TLS, redirect auth stripping.

### F00-06 Transactions and MCP

Report: `mcp-transactions.md`, from a helper agent. I checked its logs and reran its scripts
on Windows.
- **Transactions.**
  - Linux: 1150 checks passed, 0 failed (`logs/tx-linux.log`).
  - Windows: 1130 passed and 20 "failed" (`logs/windows-tx.log`). All 20 are the probe's
    owner-PID assertion. A venv's `python.exe` on Windows is a launcher, so `Popen.pid`
    (4208) is not the interpreter's PID (3348), which I confirmed directly.
  - On Windows, `msvcrt.locking` blocked the second process and was released by the kernel
    when the holder was killed, 10 of 10 times.
  - Kill matrix on each OS: 7 points x 2 variants x 10 = 140 kills. After recovery there was
    no half-old, half-new state. A file changed outside was never overwritten (70 of 70). A
    retry with the same token commits exactly once.
  - Race of 2 writers: exactly one commit in 50 of 50 rounds. Stale revision and token reuse
    are handled correctly.
  - The O_EXCL lock-file variant stayed stale after every kill, so it is rejected.
- **MCP**, `mcp==2.3.0` over STDIO with the SDK's own client:
  - 184 checks passed, 0 failed, on Linux and on Windows (`logs/mcp-client-linux.log`,
    `logs/windows-mcp-client.log`).
  - Both protocol versions (2025-11-25, 2026-07-28) work.
  - The skill files are byte-identical in `skills/`, in `neutralino skills export` and in the
    MCP resources (36 of 36).
  - No stray stdout line in 9 sessions. A deliberate print before start is caught.
  - Without `--allow-write`, writes are refused; 11 path-escape forms are refused.
  - The fallback (resources plus `list_skills` and `get_skill`) works on both protocol versions.
- **One service, three adapters (Verified on both).** CLI, MCP tool and `Application.expose`
  give identical result dicts in all 9 scenarios (`logs/*mcp-adapters*.log`). The RPC leg
  used the in-process FakeHost; a real window was not used.
- **Blocked (allowed by the roadmap):** the Skills extension is not in any released `mcp`.
  It was merged to python-sdk `main` on 2026-10-11, after 2.3.0. The prototype implements it
  as a small custom `Extension` on 2026-07-28 only.
- **Not run:** a real extension-aware host or agent, power loss, a full disk, more than 2
  writers, network filesystems.

## 3. Decisions proposed (spec 13)

| Question | Decision | Evidence |
|---|---|---|
| uv layout | Flat package layout (as preferred) | F00-03 on both OS; src layout brings nothing measured |
| Installed app metadata | Package-local `_app_metadata.json` and `assets/` read with `importlib.resources`; root `app.toml` stays canonical, and the package copy is generated from it | F00-03; fixes the 0.3.0 `--uv` wheel defect |
| Desktop payload | Keep the existing source-collecting portable and managed builders. Add a wheel-aware per-ABI compiled payload (`vendor-abi/<tag>`, chosen at boot, clear refusal) for Windows portable. Linux managed keeps its hashed wheelhouse. Using the app's own wheel as the payload input was not tested and is not proposed. | F00-03, F00-04 |
| Renderer context | One shared renderer. Scoped same-document RenderHost per canvas plus a design overlay policy. No iframe. | F00-02 on both engines |
| Reliable delivery | Existing RPC credits plus pull-after-write acknowledgement and heartbeats. No protocol change. Item size capped. | F00-04 |
| Linux PTY | stdlib `os.openpty`, helper interpreter with `os.login_tty`, kill by session id | F00-04 |
| Windows PTY | pywinpty 3.1.2 (ConPTY), Job object, one outstanding read | F00-04 |
| HTTP SSE | HTTPX plus **our** bounded WHATWG decoder (the spec's alternative). httpx-sse is not used. | F00-05 |
| MCP SDK | `mcp` 2.3.0 as extra `[mcp]`, `>=2.3,<3`, lazy import (0.5 s import cost); fallback always on; beta extension opt-in on 2026-07-28 only | F00-06 |
| Project files | One tracked design document, a single commit-point file written last, a journal per transaction, an OS advisory lock (`flock` / `msvcrt.locking`) with a bounded timeout | F00-06 |
| Optional deps | Extras plus lazy imports: `[mcp]`, `[streaming]`; pywinpty under `sys_platform == 'win32'` in the terminal extra | F00-05, F00-06 |
| Release version | Owner decides; nothing tagged or published | n/a |

## 4. Exact pins validated in F00

| Dependency | Version | Licence | Where it ran |
|---|---|---|---|
| @xterm/xterm | 6.0.0 | MIT | WebKitGTK, WebView2 |
| @xterm/addon-fit | 0.11.0 | MIT | both |
| @xterm/addon-search | 0.16.0 | MIT | Linux |
| @xterm/addon-serialize | 0.14.0 | MIT | Linux |
| @xterm/addon-unicode11 | 0.9.0 | MIT | both |
| pywinpty | 3.1.2 (cp310 to cp315 wheels, win_amd64 and arm64, no abi3) | MIT; bundles conpty.dll, OpenConsole.exe, winpty | Windows Server 2022: cp311, cp313 |
| mcp, with mcp-types | 2.3.0 | MIT; 28 distributions, 29.5 MiB installed, nothing copyleft | Linux, Windows |
| httpx | 0.29.0 (certifi is MPL-2.0) | BSD-3-Clause | Linux, Windows |
| httpx2 | 2.18.0 (required by `mcp` 2.3.0) | BSD-3-Clause | Linux only: 16/16 with the import aliased |
| @dnd-kit/core, sortable, utilities | 6.3.1, 10.0.0, 3.2.2 (already dependencies) | MIT | both |
| httpx-sse | 0.4.3, **rejected** | MIT | n/a |

## 5. Questions for the owner

- **Q1: HTTP stack.** `mcp` 2.3.0 depends on **httpx2**, not httpx. Shipping both doubles the
  HTTP stack. **Recommended:** httpx2 2.18.0 as the single stack for `[mcp]` and
  `[streaming]`, together with our own decoder. The prototype client already passes on it,
  and the SDK already requires Python >=3.11, which httpx2 also needs.
- **Q2: `state.json`.** Split what belongs in Git (revision, file digests) from local state
  (token history), keeping one commit-point file. **Recommended:** yes.
- **Q3: handoff overlay lint.** `final-cycle/tools/check_handoff.py` and
  `final-cycle/fixtures/example-user-function.py` fail the repo's ruff check, so
  `check_all.sh` fails while `final-cycle/` is in the checkout. **Recommended:** reformat
  both files when the overlay is committed in F01. The F00 prototypes already pass, through
  `prototypes/ruff.toml`.
- **Q4: Windows desktop scripts.** They need a Windows session nobody is using (clipboard,
  dialogs, tray). **Recommended:** run them on a dedicated Windows 11 VM, which needs an
  interactive logon that you set up, before the release gate. Otherwise they stay Not run.
- **Q5: approve F01.** With the decisions above, or with your changes.

## 6. Risks carried forward

- **ConPTY**: the host survives a killed owner, the Job assignment can race, output is not
  byte-transparent, and the `cancel_io` behaviour is version-specific. All four need tests in
  F02A.
- **Windows process trees**: venv and console-script launchers mean that `Popen.pid` and
  `terminate()` do not reach the app. Ownership needs Job objects (F02A, F03, F06).
- **Compressed SSE bodies**, proxy and TLS behaviour: not tested.
- **The beta Skills extension** depends on an unreleased `mcp`; the fallback must remain the
  supported path.
- **WebView2** at non-100 % scaling: windows are sized in physical pixels (upstream).
- **Test harness**: the Linux-only runtime pick in `tests/support/native.py` breaks Windows
  runs that have `.upstream` present.
- **Not covered**: macOS and ARM (no access, unchanged from 0.3.0); Windows 11 in this phase
  (the lab VM is Server 2022; earlier 0.3.0 Windows 11 evidence came from another machine).

## 7. Process notes

- **Your RDP session on the Windows lab was used for GUI runs**, as in earlier phases.
  - In one early WebView2 run, the probe window was behind an open Edge window, and a few
    test inputs may have gone to Edge: clicks, the text "xyz", Space/Down/Space and one
    drag. No Enter was sent.
  - Since then every input is guarded: the probe window is made topmost, and each click or
    key first checks that only the probe window can receive it. The guard stopped a later
    run correctly.
  - Please check that Edge window.
- **Lab state.** All test processes were stopped by PID and the one-off scheduled tasks were
  deleted. Lab files remain in `C:\f00` (checkout, portable build, venvs) and can be deleted;
  nothing outside `C:\f00` was changed.
- **`node_modules` incident.** While I prepared the baseline worktree, its `npm ci` emptied
  the main checkout's `node_modules` through a symlink I had created. I restored it with
  `npm ci` (126 packages, `npm ls` clean).
- **Delegated work.** The streaming and MCP/transaction probes were delegated to two helper
  agents. I reviewed their logs and reran their scripts on Windows. Their reports are
  `streaming.md` and `mcp-transactions.md`.
- **Not reviewed independently.** This report is a self-review; no independent reviewer has
  read the evidence yet.
