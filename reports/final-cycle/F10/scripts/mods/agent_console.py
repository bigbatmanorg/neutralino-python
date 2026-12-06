"""F10 user change: turn a terminal-console app into a coding-agent console:
a benign fake agent CLI on one pseudo-terminal and a real interactive shell
on another."""

from pathlib import Path

Path("agent_console/fake_agent.py").write_text(
    '''"""A benign stand-in for a coding-agent CLI (F10 demo): it reads a request,
shows progress and a plan, asks before "applying" and changes nothing."""

import sys
import time

BOLD, GREEN, CYAN, YELLOW, RESET = "\\033[1m", "\\033[32m", "\\033[36m", "\\033[33m", "\\033[0m"


def plan_for(request: str) -> list[str]:
    words = request.split()
    target = words[-1] if words else "the project"
    return [f"read {target}", f"edit {target}", "run the tests"]


def main() -> int:
    print(f"{BOLD}fake-agent 0.1{RESET} (a demo; it never changes a file). Type exit to quit.")
    while True:
        try:
            request = input(f"{CYAN}agent>{RESET} ").strip()
        except EOFError:
            return 0
        if request in ("exit", "quit"):
            print("bye")
            return 0
        if not request:
            continue
        for i in range(10):
            sys.stdout.write(f"\\r{YELLOW}thinking {'|/-\\\\'[i % 4]}{RESET}")
            sys.stdout.flush()
            time.sleep(0.05)
        sys.stdout.write("\\r" + " " * 20 + "\\r")
        for n, step in enumerate(plan_for(request), 1):
            print(f"  {n}. {step}")
        answer = input("Apply the edit? [y/N] ").strip().lower()
        print(f"{GREEN}applied (simulated){RESET}" if answer == "y" else "skipped")


if __name__ == "__main__":
    sys.exit(main())
''',
    encoding="utf-8",
)

p = Path("agent_console/app.py")
s = p.read_text(encoding="utf-8")
start = s.index('@app.page("/")')
end = s.index("def main()")
s = (
    s[:start]
    + '''AGENT = Path(__file__).with_name("fake_agent.py")


def agent_argv() -> list[str]:
    """User change (F10): the coding agent the console runs (a benign fake)."""
    return [sys.executable, "-u", str(AGENT)]


@app.page("/")
def home() -> None:
    with ui.Stack(gap="sm", p="md"):
        features.nav()
        ui.Title(META.name, order=3)
        status = ui.Text("Nothing running.")
        panels = {
            "agent": ui.blocks.TerminalPanel("Agent", height=230),
            "shell": ui.blocks.TerminalPanel("Shell", height=230),
        }
        argv = {"agent": agent_argv(), "shell": shell_argv()}

        def show() -> None:
            running = [k for k, p in panels.items() if p.terminal.session is not None]
            status.text = "Running: " + (", ".join(running) or "nothing")

        def start(kind: str) -> None:
            panel = panels[kind]
            if panel.terminal.session is None:
                session = TerminalSession(argv[kind], cwd=start_dir())
                session.start()
                panel.attach_session(session)
            show()

        def stop_all() -> None:
            for panel in panels.values():
                session = panel.terminal.session
                if session is not None:
                    panel.terminal.detach_session()
                    panel.refresh_status()
                    session.close()
            show()

        with ui.Group():
            ui.Button("Start the agent", on_click=lambda: start("agent"))
            ui.Button("Start a shell", variant="light", on_click=lambda: start("shell"))
            ui.Button("Stop both", variant="light", color="red", on_click=stop_all)


'''
    + s[end:]
)
s = s.replace(
    "from neutralino import app_metadata, ui\n",
    "import sys\nfrom pathlib import Path\n\nfrom neutralino import app_metadata, ui\n",
    1,
)
p.write_text(s, encoding="utf-8")

t = Path("tests/test_app.py")
ts = t.read_text(encoding="utf-8")
# the template's page tests are for the single-shell console this app replaced
ts = ts[: ts.index("def test_building_the_page_starts_no_process")]
t.write_text(ts, encoding="utf-8")
Path("tests/test_user_change.py").write_text(
    '''"""Tests of the F10 user change: the fake agent on a real pseudo-terminal."""

import sys
import time

import pytest
from neutralino import ui
from neutralino.process import TerminalSession

from agent_console import app as main_module
from agent_console.fake_agent import plan_for


def test_plan_for() -> None:
    assert plan_for("fix app.py") == ["read app.py", "edit app.py", "run the tests"]


@pytest.mark.skipif(sys.platform == "win32", reason="POSIX PTY in this test")
def test_fake_agent_on_a_pty(tmp_path) -> None:
    s = TerminalSession(main_module.agent_argv(), cwd=tmp_path)
    s.start()
    out = b""
    deadline = time.monotonic() + 20
    def until(text: bytes) -> None:
        nonlocal out
        while text not in out:
            assert time.monotonic() < deadline, out
            chunk = s.read(0.5)
            if chunk:
                out += chunk
    until(b"agent>")
    s.write("fix app.py\\n")
    until(b"Apply the edit?")
    s.write("y\\n")
    until(b"applied (simulated)")
    s.write("exit\\n")
    assert s.wait(10) is not None
    s.close()


def test_page_starts_nothing(monkeypatch: pytest.MonkeyPatch) -> None:
    def refuse(*args: object, **kwargs: object) -> None:
        raise AssertionError("started without a click")

    monkeypatch.setattr(main_module, "TerminalSession", refuse)
    with ui.detached(), ui.Stack():
        main_module.home()
''',
    encoding="utf-8",
)
