# F02A — Terminal and process: evidence

Date: 2026-12-05. Design and frozen API/wire format: `DESIGN.md`.
Linux: Debian 13 x86_64, CPython 3.13, WebKitGTK on a private Xvfb (X11).
Windows: lab VM (Windows Server 2022, build 20348, 4 cores, 8 GiB), CPython 3.13.18
(uv), WebView2 158, pywinpty 3.1.2; every Windows run happened in the desktop session
of a local non-admin test user (autologon on that clone only, commands started as an
interactive scheduled task). Over SSH, Windows delivers no console events at all, so
Ctrl+C tests cannot run there (`WIN-CTRLC-001`).

## Commits

| Commit | Content |
|---|---|
| `96ba61d` | Frozen terminal API and wire format (`DESIGN.md`) |
| `6fe150f` | `TermLog`: ordered offsets, ACK-bounded room, gaps |
| `a00dcfa` | Terminal RPCs addressed by UI generation, component id and epoch |
| `869a1ba` | `neutralino.process`: `TerminalSession` (POSIX PTY, Windows ConPTY), `ProcessSession` (pipes), Job objects for `development.processes` |
| `0403cae` | `--abi-payload` / `--abi-tag`: per-ABI compiled payloads in `vendor-abi/<tag>/` |
| `d8282af` | `ui.Terminal` (xterm 6.0.0, ACK after the xterm write callback), `[terminal]` extra |
| `b2293a3` | `ui.blocks.TerminalPanel`, `ProcessOutput`, Explorer "additions" group, `docs/terminal.md`, skills, doctor check |
| `85cc72b` | Windows Ctrl+C: inherited ignore flag cleared around the ConPTY spawn; pipe programs on their own hidden console |
| `8dd9c84` | Late-attached session gets the page size; CR LF for pipe output; native terminal tests |
| `85c9f84` | A Terminal in a design generates no process code |
| `5940aca` | Register: `WIN-PROC-001`, `TERM-CONPTY-001` fixed, `WIN-CTRLC-001` added; ConPTY limits documented |
| `b8fd221` | Windows: the ensurepip-bootstrapped pip is `Scripts\python.exe` (found by the lab build) |

## Acceptance

| ID | Evidence |
|---|---|
| A-F02A-01 | `tests/unit/process/` (67; `test_lifecycle.py`: argv without a shell, refusals, start timeout, exit reasons, child and grandchild killed on close, SIGKILL escalation, a background process holding the stream, concurrent close, close from another thread, sessions closed at interpreter exit; `test_pipes.py`, `test_queue.py`); `tests/unit/test_process_ownership.py`; `tests/integration/test_process_native.py` (flood to a slow consumer complete and bounded; concurrent sessions leave no descriptor, thread or process). Windows: `evidence/windows/process-terminal-tests.log` (54 passed, 42 skipped as POSIX-only, 0 failed) |
| A-F02A-02 | `tests/unit/process/test_pty.py` (tty on all three streams, size and SIGWINCH, `stty size`, Ctrl+C to sleep and to a Python loop, interactive shell, raw mode with UTF-8, a curses program); leak check in `test_process_native.py`; native: `tests/ui/test_terminal_native.py::test_interactive_bash_typing_resize_and_ctrl_c` (real X key events) |
| A-F02A-03 | Pin `pywinpty==3.1.2` in the `[terminal]` extra (`pyproject.toml`, `uv.lock`). `tests/unit/process/test_windows.py` in the Windows desktop session (ConPTY echo, interactive input, resize, Ctrl+C also when the parent ignores Ctrl+C, close kills child, grandchild and ConPTY host, pipe Job kills the grandchild, pipe Ctrl+C gives KeyboardInterrupt, `stop_group` kills the app tree): `evidence/windows/process-terminal-tests.log`. WebView2 and portable build: `reports/windows-desktop/terminal_check.py` → `evidence/windows/terminal-gui/terminal-check.log`, 11/11, repeated 11/11: `neutralino init` consumer project, `neutralino runtime install`, `neutralino build --abi-payload pywinpty==3.1.2 --abi-tag cp313-win_amd64` (manifest records the wheel and its SHA-256), the folder copied elsewhere and started by `run.bat` with a CPython 3.13 that has no pywinpty, cmd.exe on ConPTY, typed with SendInput, Ctrl+C, window resize (115 → 135 columns), window closed: `run.bat` exit 0 and cmd.exe gone. Screenshots `terminal-gui/01-echo.png`, `02-ctrl-c.png`, `03-resized.png` |
| A-F02A-04 | `tests/unit/test_termlog.py` (9), terminal RPC tests in `tests/unit/ui/test_ui_terminal.py`; native `test_ten_mib_flow_control_hash_and_responsiveness`: 10 MiB in 2.668 s, page SHA-256 equal to the source, highest unacknowledged 1048576 bytes (the bound), clicks answered in 0.114–0.167 s during the flood (`evidence/linux/measurements.json`); `test_reload_mid_output_replays_without_loss_or_duplicates`, `test_reload_beyond_the_ring_shows_a_gap_marker`; `test_flood_to_a_slow_consumer_is_complete_and_bounded` |
| A-F02A-05 | `tests/unit/ui/test_ui_terminal.py` (18), `tests/unit/ui/test_blocks_terminal.py` (3), `tests/frontend/terminal_link.test.ts` (19: OSC 8 and link safety); native `tests/ui/test_terminal_native.py` (10: colours, wide characters, split UTF-8, typing, resize, Ctrl+C, read-only, OSC 52/8/0/2 with no effect outside the terminal, flow control, replay, gap, ProcessOutput stderr and exit code, reset after exit); screenshots `evidence/linux/01..08`; contract coverage: `contracts/ui/components/terminal.json`, `contracts/ui/blocks-added.json`, catalogue tests |
| A-F02A-06 | Generated contracts (`_generated.py`, `contracts.ts`, `_data/ui/contracts.json`, all `--check` clean in the gate); Explorer "additions" group (catalogue 458 entries; `test_catalogue.py`, `test_explorer_app.py`, `tests/ui/test_explorer_native.py`); `docs/terminal.md`, `skills/neutralino-app-patterns/SKILL.md`; doctor warning `_terminal_check`; no shell in a design: `tests/unit/test_emitter.py::test_a_terminal_in_a_design_starts_no_process`, `tests/unit/ui/test_ui_terminal.py::test_importing_the_ui_loads_no_process_code`; installed sample terminal app: the Windows consumer build above (portable, installed by copying, run with `run.bat`); packaging of the payload: `tests/unit/test_vendor_abi.py` (36) |

## Defects found by real runs (all fixed, with tests)

- Late attach: a session attached after the page mounted kept 80×24 (`8dd9c84`).
- Pipe output staircase: bare LF from pipes is shown as CR LF (`8dd9c84`).
- Windows Ctrl+C lost for programs started by `neutralino run` or over SSH, and CTRL_BREAK
  to a group on a shared console unreliable (`85cc72b`, `WIN-CTRLC-001`).
- Windows `--abi-payload` build failed with "pip is needed" when the build's Python had
  no pip: the bootstrapped venv was looked for in `bin/` (`b8fd221`).

## Found, not fixed (owner decision)

- `WIN-TLS-001`: on a fresh Windows Server 2022, `neutralino runtime install` failed with
  `CERTIFICATE_VERIFY_FAILED` until Windows itself had fetched the root certificate
  (one `Invoke-WebRequest https://github.com` changed the machine's root store from 19
  to 20 certificates; Python then succeeded). Options are in the register entry.

## Lab environment notes

- Windows Server 2022 has no WebView2 runtime: the first GUI run showed "Please install
  Microsoft Edge WebView2 runtime". The signed Evergreen installer from Microsoft was
  installed on the lab clone. `docs/platforms.md` already lists WebView2 as required.
- One run lost the first typed character because the keys were sent before the window
  was in the foreground; the check now waits for the foreground window, and two runs
  after that passed.

## Not verified

- Windows 11 and Windows 10 (only Server 2022 was run); ARM; macOS.
- IME input on Windows (documented in `docs/terminal.md`).
- A managed (installer) build on Windows: out of scope (owner decision, 0.3.0).
