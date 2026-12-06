# Terminals and processes

Choose by what the user must see and whether anything may be lost.

| Need | Use | Loses output? |
|---|---|---|
| Show colourful or full-screen program output, or a shell | `ui.Terminal` (`ui.blocks.TerminalPanel` adds a toolbar) + `neutralino.process.TerminalSession` (a pseudo-terminal) | never: the program blocks while the page is behind |
| Show stdout and stderr apart, exit code, exact bytes | `ui.blocks.ProcessOutput` + `neutralino.process.ProcessSession` (pipes) | never |
| A long-running log the user filters and searches | `ui.LogViewer` + `log.attach(ProcessSession)` | yes, the oldest records past `max_records`, and it shows the count |
| Text from your own Python code | `ui.Terminal.write()` / `writeln()` | never (`write` returns `False` when the page is behind; `await write_async()` waits) |

```python
from pathlib import Path

from neutralino import ui
from neutralino.process import TerminalSession

app = ui.Application(title="Console")


@app.page("/")
def home() -> None:
    panel = ui.blocks.TerminalPanel("Console")

    def start() -> None:
        session = TerminalSession(["bash", "--login"], cwd=Path.home())
        session.start()
        panel.attach_session(session)

    ui.Button("Start a shell", on_click=start)


if __name__ == "__main__":
    app.run()
```

Rules:

- A terminal never starts a program by itself. Start a session on a user action (the
  `terminal-console` template does exactly this) and pass an argv list: no shell string
  is built.
- A shell is trusted execution with the user's rights; never feed it input from an
  untrusted source. `read_only=True` disables input and paste.
- `close()` (or leaving the app) stops the program and its whole session; a daemon that
  detaches on purpose is out of reach.
- Escape sequences cannot write the clipboard (OSC 52 is blocked) or open links.
- Windows needs `neutralino-python[terminal]` (pywinpty); ConPTY rewrites escape
  sequences, so use `ProcessSession` when exact bytes matter.

Methods, events, flow control and limits: `docs/terminal.md`
(`neutralino://docs/terminal.md` over MCP).
