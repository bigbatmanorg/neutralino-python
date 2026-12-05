# Terminal and processes

`ui.Terminal` shows terminal output (colours, cursor movement, full-screen programs)
with xterm.js inside the app's page. `neutralino.process` runs programs on a
pseudo-terminal (`TerminalSession`) or on pipes (`ProcessSession`). The two are
separate: a terminal never starts a program by itself, and a session can run without
any terminal.

## Output only

```python
from neutralino import ui

app = ui.Application(title="Log")


@app.page("/")
def home() -> None:
    term = ui.Terminal(height=300)
    term.writeln("\x1b[1mbuild started\x1b[0m")
    term.write("step 1 ... ")
    term.writeln("\x1b[32mok\x1b[0m")


if __name__ == "__main__":
    app.run()
```

Output written before the page connects is kept (up to `replay_bytes`) and shown when
it does.

`write(data)` takes `str` (sent as UTF-8) or `bytes` and returns `False` when the page
is too far behind; nothing is written in that case. `await term.write_async(data)` waits
for room instead. `writeln(text)` appends `"\r\n"`.

## An interactive shell

```python
from pathlib import Path

from neutralino import ui
from neutralino.process import TerminalSession

app = ui.Application(title="Shell")


@app.page("/")
def home() -> None:
    panel = ui.blocks.TerminalPanel("bash")

    def start() -> None:
        session = TerminalSession(["bash", "--login"], cwd=Path.home())
        session.start()
        panel.attach_session(session)  # page input goes to bash, its output to the page

    ui.Button("Start a shell", on_click=start)


if __name__ == "__main__":
    app.run()
```

Clicking again after the shell ended attaches a new one (the old output is cleared).
While a shell is attached, a second `attach_session` is refused.

On Windows use `["cmd.exe"]` or `["pwsh.exe"]` and install the extra:
`pip install "neutralino-python[terminal]"` (pywinpty 3.1.2, ConPTY). Linux needs nothing
extra.

The session is closed (the program and everything it started) when the window closes.
`attach_session(session, close_on_dispose=False)` leaves that to the app;
`detach_session()` stops showing it without stopping it.

## Program output with stdout and stderr

```python
from neutralino.process import ProcessSession

out = ui.blocks.ProcessOutput("Tests")
session = ProcessSession(["python", "-m", "pytest", "-q"], cwd=project, stdin=False)
session.start()
out.attach_session(session)          # stderr in red, status and exit code shown
```

## Your own transport

Remote shells, SSH libraries or simulated consoles need no process: write their
output with `write()` and handle the page side with `on_input` and `on_resize`.

```python
term = ui.Terminal(on_input=lambda e: channel.send(e.payload["data"]),
                   on_resize=lambda e: channel.resize(e.payload["cols"], e.payload["rows"]))
```

## Methods and events

| Python | Effect |
|---|---|
| `write`, `write_async`, `writeln` | append output, in order |
| `clear_scrollback()` | clear the scrollback in the page; the screen stays |
| `reset()` | forget the output and the terminal state (a new epoch); a running program keeps running |
| `search(text)`, `copy_selection()`, `focus()` | page-side actions |
| `attach_session`, `detach_session`, `session` | connect a `TerminalSession` or `ProcessSession` |
| `pause()`, `resume()`, `status` | stop and restart reading the program's output; `detached`, `running`, `paused` or `exited` |
| `export()` | the raw output kept since the last reset (escape sequences included) |

Events: `input` (`{"data"}`; never sent when `read_only=True`), `resize`
(`{"cols", "rows"}`), `exit` (`{"reason", "returncode"}`). Keystrokes are passed on,
never logged.

## Flow control: nothing is dropped silently

Output is an ordered byte log. The page acknowledges bytes only after xterm has
processed them, and Python keeps at most `replay_bytes` (default 1 MiB) unacknowledged.
When the page is behind, `write()` returns `False`, `write_async()` waits, and an
attached program blocks on its full output buffer. When the page reloads or reconnects
it continues from the last acknowledged byte; output older than the kept
`replay_bytes` shows as a visible "bytes not available" marker, never as a silent gap.

## Security

- A shell in a terminal is trusted execution with the user's rights: nothing is
  sandboxed. Do not attach programs that run input from untrusted sources.
- Arguments are an argv list; no shell string is built or interpreted.
- Output is untrusted: clipboard writes by escape sequence (OSC 52) are blocked, links
  in the output are not opened, and title or bell sequences have no effect outside
  the terminal.
- `read_only=True` disables input and paste; selecting and copying output still work.

## Limits

- The VT features are those of xterm.js 6.0.0 (with the Unicode 11 width tables).
- `close()` stops the program and every process of its session (POSIX) or its Job
  object (Windows). A process that leaves on purpose (a daemon calling `setsid`, or a
  program that breaks away from the job) is out of reach.
- IME input on Windows and macOS terminals is not verified (`docs/platforms.md`).
- Windows: ConPTY redraws the screen itself, so the bytes a program writes are not
  passed through unchanged (escape sequences are rewritten; the text is the same).
  Exact bytes need a `ProcessSession` (pipes).
- Windows: `interrupt()` on a `ProcessSession` raises Ctrl+C on the program's own
  hidden console. It needs a desktop session: over SSH no console event arrives.
