# F02A — Terminal and process: implementation design

Date: 2026-12-05. Inputs: spec 07 (terminal), 02 (architecture), 11 (security/testing),
F00 `DECISION.md` terminal decisions and `prototypes/terminal/`, issues TERM-CONPTY-001
and WIN-PROC-001. This document freezes the names and the wire format; both workers
and the coordinator build against it.

## Ownership of files

| Area | Owner | Paths |
|---|---|---|
| Process backend | worker A | `src/neutralino/process/**`, `tests/unit/process/**`, `tests/integration/test_process_native.py`, Windows Job ownership in `src/neutralino/development/processes.py` (+ its tests) |
| Renderer, contracts, generated code | worker B | `package.json`, `package-lock.json`, `renderer/src/editors/terminal.tsx`, its registration in `renderer/src/adapters/`, `contracts/ui/components/terminal.json` (new), `contracts/ui/blocks.json`, outputs of `tools/generate_*.py`, renderer tests |
| Terminal runtime and wiring | coordinator | `src/neutralino/ui/components/_terminal.py`, `ui/components/__init__.py`, `ui/_app.py` / `ui/_protocol.py` RPC methods, blocks' Python, `pyproject.toml` extra, packaging, docs, skills, Explorer |

## Process layer: `neutralino.process` (worker A)

Imported lazily: nothing PTY-related is imported by `import neutralino` or `neutralino.ui`.

```python
class ProcessState(enum.Enum): CREATED, STARTING, RUNNING, EXITED, FAILED, CLOSED
@dataclass(frozen=True)
class ExitInfo:
    reason: Literal["exited", "cancelled", "timeout", "failed"]
    returncode: int | None   # POSIX: negative = signal, as subprocess
    message: str = ""        # for failed: what, why, what to do

class _Session:                       # shared lifecycle
    state: ProcessState
    pid: int | None
    exit: ExitInfo | None             # set after the last bytes were delivered
    def start(self) -> None           # raises ProcessError (startup timeout, not found, ...)
    def write(self, data: bytes | str) -> None      # order preserved, UTF-8 for str
    def interrupt(self) -> None       # PTY: b"\x03"; pipes: SIGINT / CTRL_BREAK
    def close(self, grace: float = 2.0) -> ExitInfo # idempotent; kills the whole tree
    def wait(self, timeout: float | None = None) -> ExitInfo | None
    def __enter__/__exit__            # close()

class TerminalSession(_Session):      # PTY (POSIX openpty + os.login_tty helper; Windows
    def __init__(self, argv, *, cwd, env=None, cols=80, rows=24,     #  pywinpty ConPTY + Job)
                 start_timeout=10.0, read_chunk=32 * 1024): ...
    def read(self, timeout: float | None = None) -> bytes | None     # b"" timeout, None = EOF
    def resize(self, cols: int, rows: int) -> None

class ProcessSession(_Session):       # pipes, separate stdout and stderr
    def __init__(self, argv, *, cwd, env=None, stdin=True, start_timeout=10.0,
                 read_chunk=32 * 1024): ...
    def read(self, timeout=None) -> tuple[Literal["stdout", "stderr"], bytes] | None
```

Rules: argv only, never `shell=True`; `cwd` required; `env=None` means the parent
environment, a mapping replaces it entirely. Reads are pulled by the consumer: one
reader thread per stream with a bounded queue (bytes and items); when full the thread
stops reading, the OS buffer fills and the child blocks. Nothing is dropped. Item size is
capped at `read_chunk` (F00: pywinpty items exceeded 32 KiB; the cap is enforced). Close:
POSIX: close master (SIGHUP), SIGTERM, then SIGKILL to every process of the child's
session (`/proc/<pid>/stat` field 6), each step with the grace; Windows: a Job object
with `JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE`, `TerminateJobObject`, the ConPTY host closed
(TERM-CONPTY-001); pipe sessions on Windows use the same Job (WIN-PROC-001). Never
`pkill`, never a pattern match. Errors say what failed, why and what to do.

`[project.optional-dependencies] terminal = ["pywinpty==3.1.2; sys_platform == 'win32'"]`.
On Windows without it `TerminalSession` raises `ProcessError` naming
`pip install "neutralino-python[terminal]"`.

## Terminal component: `ui.Terminal` (contract by worker B, runtime by coordinator)

Props: `height=400`, `font_size=13`, `scrollback=10000` (100-100000), `read_only=False`,
`cursor_blink=True`, `theme` (`"auto" | "dark" | "light"`), `replay_bytes=1 MiB`
(65536 to 16 MiB). Events: `input` (`{"data": str}`, not when read-only; keystrokes are
never logged), `resize` (`{"cols", "rows"}`, coalesced), `exit` (`{"reason",
"returncode"}`). Constructing it never spawns anything.

Python methods (`_terminal.py`): `write(data) -> bool` (nonblocking; False when the
log has no room: overflow is explicit), `await write_async(data)` / `drain()`,
`writeln(text)` (appends `\r\n`), `clear_scrollback()` (page command `clear`; the name
`clear` is taken by every component's container method), `reset()` (terminal state),
`attach_session(session) -> None` (pumps the session into the log, feeds `input` and
`resize` to it, emits `exit`), `detach_session()` (`attach`/`detach` would shadow every
component's tree methods). Search, copy and focus are page-side commands
(`search(text)`, `copy_selection()`, `focus()`).

Added 2026-12-05 while wiring, to meet spec 07 ("pause/resume, status, copy/export",
"dispose on window/app shutdown by default"): `pause()` / `resume()` (stop and
restart reading the attached session; the child blocks, nothing is lost), `status`
(`"detached" | "running" | "paused" | "exited"`), `export() -> bytes` (the raw output
kept since the last reset, at most `replay_bytes`), and
`attach_session(session, *, close_on_dispose=True)`: the session is closed when the
component is disposed (window closed) unless the app takes ownership with `False`.
Without a page reading, the log is a ring and `write` never refuses (a page that
connects later gets a `gap`); with a reader, `write` is bounded by the page's ACKs.
Custom/remote transports need no process: `write()` for output, `on_input` /
`on_resize` for the other direction.

## Wire format (version 1)

The terminal has an ordered byte log with monotonically increasing byte offsets and a
replay ring of `replay_bytes`. Python never pushes terminal bytes through the lossy
`append` op.

| Direction | Method | Params / items |
|---|---|---|
| page → Python, **stream** | `ui_internal.terminal_stream` | `{"generation", "id", "epoch", "from": offset}`; items `{"o": offset, "b": base64}` (at most 32 KiB decoded), `{"gap": {"from", "to"}}` when `from` is older than the ring (the page shows a visible gap marker and continues), `{"reset": true, "epoch": n}` (the page resets xterm and continues with epoch n on the same stream), `{"exit": {"reason", "returncode"}}`. |
| page → Python | `ui_internal.terminal_ack` | `{"generation", "id", "epoch", "offset"}`: bytes up to `offset` were consumed by xterm (sent from the `write` callback). Python's room = `replay_bytes` − (head − acked). |
| page → Python | `ui_internal.terminal_input` | `{"generation", "id", "data": str}` (refused when read-only) |
| page → Python | `ui_internal.terminal_resize` | `{"generation", "id", "cols", "rows"}` (page coalesces; 1-1000 each) |

`generation` is the window's UI session generation, as in every `ui_internal.*` call
(`ui_internal.query` and friends); `id` is the component id; `epoch` is the terminal's
reset counter (starts at 0, +1 on each `reset()`).
| Python → page | component command (`_command`) | `clear`, `reset` (new generation), `search`, `focus`, `copy_selection` |

The RPC stream's own credit gives the transport backpressure; the page requests the next
item only after xterm's write callback, and sends `terminal_ack` per consumed item (or
batched at most every 64 KiB). Reconnect/reload: the page opens a new stream with
`from` = its last acked offset (0 on a fresh page: full replay of the ring, or a gap).

Page safety: OSC 52 (clipboard) blocked, link opening off (links are not activated),
no title/bell side effects outside the component.

## Blocks

`ui.blocks.TerminalPanel` (toolbar: search, copy, clear, reconnect; title; status) and
`ui.blocks.ProcessOutput` (a `ProcessSession`'s stdout and stderr in one read-only view
with stderr marked, status and exit code). Both are Python compositions of `Terminal`
and existing components; no new page code beyond the terminal.

## Out of scope here

Recording/sessions history (spec: opt-in, later), IME verification on Windows (lab
phase), designer use of terminals (F03: design metadata only; a design never runs a
shell).
