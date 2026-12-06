# F10 — consumer acceptance (Linux, 2026-12-06)

Scope: F10-01 (GUI and CLI consumers) and F10-04 (acceptance application matrix) on
Linux x86_64. Windows and macOS were deferred by the owner on 2026-12-06 and are not
covered here.

## Setup (every app)

- The SDK came from a wheel **file**. The apps never used the checkout: no PYTHONPATH,
  no path source to the checkout.
- The CLI ran from a venv with the wheel installed.
- Each app was a uv project with `[tool.uv.sources] neutralino-python = { path = "<wheel>" }`
  and `UV_OFFLINE=1`.
- Provenance: `direct_url.json` in each app venv names the wheel file. The wheel's
  template and `features.py` files were compared by sha256 with the commit they were
  built from.
- Runtime: the pinned binary via `NEUTRALINO_RUNTIME`; `neutralino doctor` reported
  "sha256 matches the lock". There were no downloads; the only network use was
  loopback fakes.
- GUI ran on a private `Xvfb :N -nolisten tcp` with these settings:
  - WAYLAND_DISPLAY and XAUTHORITY unset;
  - `DBUS_SESSION_BUS_ADDRESS=disabled:`;
  - a private HOME and XDG dirs under a neutral `/tmp/f10demo`.
- Input came from real X11 events (xdotool) on that display only. Screenshots were taken
  with `import`, and every screenshot was read.
- Built apps ran from a copy under `/tmp/f10demo/<app>`, from an unrelated working
  directory. They used the **system** Python (`PATH=/usr/bin:/bin`, `PYTHON=/usr/bin/python3`),
  so the build had to carry everything it needs.
- Artifact digest ("tree-sha256"): sha256 over the sorted `sha256sum` list of every
  file in `dist/<app>/` except `*.pyc`. `SOURCE_DATE_EPOCH` was set for every build
  except the first two (see Findings).

SDK wheels (all version 0.3.0; built with `tools/build_dist.py --no-prepare` from a
`git archive` of the commit):

| Label | Commit | Wheel sha256 |
|---|---|---|
| dist | b244483 (prepared input) | `31131625657b6f31bd111a44ed0e4926dd27493f6f405ae0e41e5616f34019ad` |
| dist2 | c5c0314 | `180728d203af7c8503b0fe6b7e200f8507490de4cd015fe1d18f8ab389019a6f` |
| dist3 | 8eb7fa0 | `265f3f975f0c68e6e0dc98ccd1190d2bae076c49c7bc8201379a1a0092128d24` |
| dist4 | 646632b | `a0bf88b88eba43dfa3a7bee4e7fd14b5c8d8b1af9e5adf584376684ae1ef74bb` |

Scripts are in `scripts/`. They use environment variables (`WHL`, `DEMO`, `DISPLAY`)
and contain no local paths.

| Script | Purpose |
|---|---|
| `create.sh` | init → wheel source → `uv sync` → provenance check → pytest → validate |
| `winshot.sh`, `shot.sh`, `stop.sh` | start a window and screenshot it once stable; stop by PID including descendants |
| `build_and_shot.sh` | build, digest, then run with the system Python |
| `mods/*.py` | the user changes, as scripts run in the project directory |
| `fakes/fake_sse.py`, `fakes/fake_release.py` | the loopback fakes |
| `quick/` | the Quick GUI source, the user's later change to it, and its test |

The sys-manager and file-tool changes were made by hand with an editor (described
below), not by script.

## F10-01

**CLI, from the installed SDK only.** These commands were used:
- `neutralino templates list`
- `init --template <id> [--feature ...]`, for 13 projects
- `generate`
- `validate`, on every app, all valid
- `run`: dev runs of chat-app and quick-detached
- `build`, on every app
- `release`, for update-app 1.0.0 and 1.1.0
- `discover` and `quickgui --copy`
- `doctor`, all checks `[ok]`
- `designer`

**Quick GUI.** `neutralino discover quick/textkit.py` listed `word_count(text: str) -> int`
and `to_fahrenheit(celsius: float = 20.0) -> float`.
`neutralino quickgui textkit.py --out quick-app --copy` produced:
- a designer project: `design/`, `.neutralino/`;
- generated pages `quick_app/ui/main.py` and `to_fahrenheit.py`;
- the user's copy `quick_app/functions/textkit.py`.

**Designer GUI** (`neutralino designer quick-app`), screenshots `designer-1` to `designer-9`:
1. Opened the project.
2. Selected the "about" Text, edited its text to "Counts words. Edited in the Designer
   (F10).", and turned "dimmed" off.
3. Dragged a Badge from the palette onto the canvas and set its text to "Designer-made".
4. Saved. `ui/main.py` was regenerated; `functions/textkit.py` kept its sha256.

**User logic across regeneration.**
- The user then changed `word_count` to `len(re.findall(r"[\w']+", text))`, so punctuation
  is no longer a word (`quick/textkit_modified.py`), and added `tests/test_user_logic.py`
  (4 passed).
- Next, the page title was edited in the Designer to "Word count (F10)" and saved, and
  `neutralino generate` was run from the CLI ("keep functions/textkit.py").
- Both user files kept their sha256 (`sha256sum -c`: OK).
- `validate` reported valid, with a drift warning: the code of `word_count` changed and
  the descriptor's `source_digest` is out of date. This is the intended notice.
- In the Designer, "Run app" (designer-7/8) showed the regenerated page. "Hello , world -
  again!" gave **3**, which is the user's logic (`split()` gives 5). Stop gave
  "Stopped (exit code 0)".

**Build of the Designer project** (`quick-app`):
- 399 files, tree-sha256 `1b981e1820b0c56c3bb2d4a7175ad7802e1a2b958b3dd6a193cb727f5587687e`.
- Run with the system Python (quick-app-built-1/2): "it's a built app , really" gave **5**.

**Designer metadata removed** (`quick-detached`, a copy with `design/`, `.neutralino/`,
`dist/` and `.venv/` deleted, then re-synced from the wheel):
- pytest 4 passed; `validate` valid; `generate` refreshes only `_app_metadata.json`.
- `neutralino run` in a window (quick-detached-1/2): "no design folder , still works"
  gave **5**.
- `build`: 399 files, tree-sha256 `ec1a86aa0482d6e1b6fb043555bf316ed49d2e04ddec53e8ae0109f9695ef873`.

Result: **Verified** on Linux.

## F10-04

Every app follows the same pattern:
1. Created with `neutralino init` (via `create.sh`) from the wheel.
2. A user change was made, with a test for it (usually `tests/test_user_change.py`).
3. `uv run pytest` and `neutralino validate` were run. The test counts below are from a
   rerun at the end; every app was valid.
4. The dev app was driven in a window with real input. Then `neutralino build`, and the
   build was launched with the system Python (`*-syspy.png`, or the per-app shots).

All screenshots are in `evidence/linux/`.

| App | Created how (wheel) | Modified how | Tests | Window (screenshots) | Built: tree-sha256 | Result |
|---|---|---|---|---|---|---|
| sys-manager | `--template sysadmin` (dist) | host name hidden behind a checkbox; process-name filter | 7 passed | sys-manager-syspy | `2a4f1d2e113693e7554edc82c31bd3a84394d238fd52a8983697daab3916e3ce` (no SOURCE_DATE_EPOCH) | Verified |
| file-tool | `--template file-processor` (dist) | "reverse-lines" transformation | 7 passed | file-tool-1/2 (samples processed), file-tool-syspy | `14a3abaffc40d4bcb8202fd79fe2391bf1fdd278433c9e0f6013300c91db8881` (no SOURCE_DATE_EPOCH) | Verified (native file picker not used) |
| crud-app | `--template crud-sqlite` (dist2) | `count_by_role` line under the form (`mods/crud.py`) | 6 passed | crud-app-1/2 (added a contact, row checked in SQLite), crud-app-syspy | `7117bf4ca8d1d5bf935d3db17b2dd21bc0d9353e4ac379b4cbedbf76be675834` | Verified; on dist, Add raised an AttributeError (D1) |
| monitor-app | `--template monitoring` (dist2) | peak CPU and memory in the status line (`mods/monitor.py`) | 7 passed | monitor-app-1/2 (live chart, alerts), monitor-app-syspy | `b8106a219418d4338522c1dcfbb93339540f3fe443c85616f1f5592a047be8ec` | Verified |
| doc-editor | `--template document-editor --feature multi_window` (dist2) | outline window sharing Python state with the editor (`mods/doc_editor.py`) | 6 passed | doc-editor-1/2 (typed heading shown in the outline window), doc-editor-syspy | `1106a067582df1512567281e0b406809aeae5d73820211e0b013ff1c23fa6b47` | Verified (Open/Save dialogs not used) |
| api-app | `--template api-client` (dist2) | request history (`mods/api.py`) | 6 passed | api-app-1, api-app-2-empty-url (error text), api-app-3 (mock 200), api-app-syspy | `a5ce143ee83372e05eabb18c617cb4ffa88de186a725ed7092cc39512dc708ad` | Verified |
| chat-app (SSE) | `--template ai-chat` (dist2) | SDK `SSEClient` with the `[streaming]` extra, a Stop button and `delta_of` (`mods/chat.py`); test against a loopback SSE server | 9 passed | chat-app-dev-1..4 (streaming, stopped, complete), chat-app-built-1, chat-app-built-2-syspython | `68996b42889051082af9651efda65b408a07cb8b9637ebd91a992e2e670e0bde` | Dev run Verified: the fake logged "client closed the stream after 33 of 133 chunks" on Stop, then a full 133-chunk answer. Built app **Failed** on Send with the system Python (F1) |
| terminal-app | `--template terminal-console` (dist3) | `TERMINAL_APP_DIR` start folder (`mods/terminal.py`) | 7 passed | terminal-app-1/2/3-stopped (`/bin/sh`: typed commands, colours, Stop) | `f2413e2333b7a395a30795fc17b6d30515beb0de30e326cd38c768aee8fc11e5` | Verified; found D2 and D3 |
| agent-console | `--template terminal-console` (dist3) | fake agent CLI on one PTY plus a real shell panel; Stop both (`mods/agent_console.py`) | 7 passed | agent-console-1/2/3-stopped (agent dialogue, `echo $((6*7))`, both stopped, no children left) | `047bdfa7afc53f93c9afd07cc7d2bfc307fdb2d3e665d76194c6815b70555aad` | Verified |
| hybrid-app | `--template hybrid` (dist3) | JS `step` prop; Python Reset via `counter.send("reset", 0)`; milestone text (`mods/hybrid.py`) | 3 passed | hybrid-app-1/2/3-reset (10 → milestone, reset → 5) | `d0960e57ee8ad38fe3554a2aaece5c30525b18472b2cfe21851098ad5cb1f4c9` | Verified |
| react-app | `--template react` (dist3) | Python side only: label, start value 40, parity text (`mods/react.py`) | 3 passed | react-app-1/2 (41, odd) | `392751d73b168f53b23d30165c6fb3059427082477a8eb78a87d665efd6939d1` | Verified for Python changes; the React widget was not rebuilt (F5) |
| update-app | `--template blank --feature tests --feature updates` (dist4) | `url` provider on a loopback manifest, version text, "Check for updates" button (`mods/update.py`, `mods/update_test.py`) | 5 passed | update-app-1..6 | `neutralino release`: 1.0.0 archive `36b6081b280370b7dcd3e7c8993ce67ce60b757855610b64114246c3b9d76252`; 1.1.0 archive `c8f44abb09af36dd33124410870a1d364f77b5a7ee9e9681cac9c53b6c2a91a9` | Verified on dist4; on dist3 every update was rolled back (D4) |
| quick-app / quick-detached | `quickgui --copy` + Designer (dist4) | see F10-01 | 4 passed | designer-1..9, quick-app-built-1/2, quick-detached-1/2 | `1b981e18…87e` / `ec1a86aa…f873` (full values above) | Verified |

**Update flow (update-app).** The loopback `fake_release.py` served the
`neutralino release` output:
1. `install.sh` (with `NEUTRALINO_RELEASE_BASE` pointing at the fake) installed 1.0.0
   under the private HOME.
2. The app was launched through the installed wrapper with the system PATH.
3. "Check for updates" showed "version 1.1.0 is available (running 1.0.0)".
4. 1.1.0 was staged and then activated as a trial on relaunch. It confirmed a healthy
   start once the page rendered.
5. The third launch stayed on 1.1.0 and showed the new greeting.

**Terminal flows.** These were terminal-app and agent-console. TerminalSession runs on
a real PTY: typed input, ANSI colour, `tty` and `tput cols` answering as on a
terminal, and Stop ending the process tree.

**SSE flow.** This was chat-app against `fake_sse.py` on 127.0.0.1. Cancellation was
seen from the server side.

**User logic across regeneration.** This was quick-app (F10-01 above), the only
designer project. Template apps have no generated UI to regenerate.

### Defects found and fixed (test first)

Each fix came with a test that failed without it.

| # | Defect | Fix commit | Test |
|---|---|---|---|
| D1 | A `ui.TextInput` without `value=` in the crud-sqlite, multi-window and api-client templates handed `Unset` to the handler. Add/Send raised AttributeError when the field was never typed in. | `c5c0314` Start the template text inputs with an empty string value | `tests/unit/test_apptemplates.py::test_text_inputs_start_with_a_string_value` |
| D2 | terminal-console's Start used a `TerminalPanel` attribute that does not exist (AttributeError, no shell). | `8eb7fa0` Use the TerminalPanel's terminal for the terminal-console session | the template's `test_start_and_stop_buttons` (runs in `test_apptemplates.py`) |
| D3 | After Stop, the terminal-console status badge still said "running". | `0a31d2e` Show the terminal-console badge as detached after Stop | same test, badge assertions |
| D4 | Apps made with `--feature updates` never called `confirm_healthy()`. The launcher logged "never confirmed a healthy start; rolling back" and quarantined every update. | `646632b` Confirm a healthy start in apps made with the updates feature | `tests/unit/test_features.py::test_updates_feature_confirms_a_healthy_start_once_the_page_renders` |

Each fix was rebuilt into a new wheel (dist2 to dist4), reinstalled into the consumer
apps, and checked again in the GUI. The exception is D3, which was checked through the
agent-console user code and the template test, not by a new GUI run of a fresh
terminal-console app.

### Findings not fixed (for the coordinator)

| # | Finding |
|---|---|
| F1 | A portable build cannot carry `httpx2`. `neutralino build --vendor httpx2` is refused by the import check, because httpx2's optional modules import click, rich, wsproto and anyio. A built app that uses `neutralino.streaming` therefore fails on a clean Python with "neutralino.streaming clients need httpx2". The stock ai-chat template (urllib) is not affected. **Fixed** `76c273f` (F11): an app importing `neutralino.streaming` gets httpx2 and its required dependencies; `--vendor` follows only imported modules and ships required dependencies and `METADATA`. Built app verified on a clean `-I -S` Python against a loopback SSE server (unit test). |
| F2 | `neutralino run` forwards SIGTERM to the app as SIGINT. If its parent ignores SIGINT (any background job of a non-interactive shell), the app inherits SIG_IGN and does not stop on one SIGTERM. The scripts restore SIG_DFL before exec. **Fixed** `436ec97` (F11): the app is spawned with SIGINT not ignored. |
| F3 | Pyright reports type errors in generated templates, for example `str \| Unset` values, the nav lambda's event type, `float(Unset)` in monitoring, and a possibly unbound name in `boot.py`. Apps pass their tests; only strict type checking of user projects is affected. **Fixed** `7418495` (F11): all 13 templates, plain and with every code feature, pass ruff check, ruff format --check and pyright (test). |
| F4 | `init --feature logging` produces an import order that ruff flags (I001). **Fixed** `7418495` (F11). |
| F5 | Changing a React widget needs Node and npm (`neutralino frontend`). This was not done. |
| F6 | Builds are byte-reproducible only with `SOURCE_DATE_EPOCH`, because `built_at` changes otherwise. sys-manager and file-tool were built without it. **Fixed** `a6b3815` (F11): `built_at` defaults to the newest source mtime (UTC). |

### Not verified

- Windows and macOS: deferred by the owner.
- Native dialogs (file picker, Open/Save) and the tray.
- Rebuilding a React widget.
- `build --mode managed` as its own command; the managed install was exercised only
  through `release` and `install.sh`.
- A GUI run of the crud-sqlite template as later rewritten by another worker
  (`d2de807`); crud-app used the dist2 template.
- A fresh terminal-console app on dist4 in the GUI (D3 above).
- The full gate (`tools/check_all.sh`) was not run by this worker. The touched-area
  tests, ruff, pyright and the docs generator check were run (see the commits).

## F10-02 and F10-03

Both trials ran a fresh agent against the installed wheel from `b244483`, with no access
to the checkout; details and findings in `consumer-trials.md`.

- F10-02 (skills-only): **Verified.** An "Expense Tracker" (form, provider-backed table,
  chart, confirmed delete, SQLite), 20 tests, real X11 input, portable release archive
  with verified sums. Findings S1–S6.
- F10-03 (MCP-only): **Verified, driven by the official Python MCP client from scripts**
  (no native MCP host was available). A two-page "Server Monitor" created, modified,
  validated, generated, tested (8 passed) and built through the server's tools; every
  out-of-scope action refused. Workarounds: `uv` on the server's PATH; a uv cache already
  holding the test dependencies (network off). Findings M1–M11.

Fixed after the trials: M1–M9, M11, S3–S6 (`66e8273`, `d2de807`, `7255799`); S1 and S2
and the open findings F1–F4 above go to F11.
S1 **fixed** in F11 `e70168f`: an untouched text input reads and submits `""`.
