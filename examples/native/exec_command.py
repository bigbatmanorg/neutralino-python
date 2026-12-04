"""Run a fixed command through the runtime (``os.execCommand``).

Run: uv run python examples/native/exec_command.py

Pick one of a few fixed commands (``COMMANDS``: there is no free-form input) and
press "Run": after a confirmation that shows the exact command line, the runtime
executes it and the page shows standard output, standard error, the exit code
and the duration. "Slow" sleeps for three seconds under a one second SDK
timeout, which ends the wait with a timeout (the command itself keeps running
until it finishes). The runtime starts commands with ``/bin/sh -c``; never put
untrusted text in one.

``ROUTES`` is the exact native allow list this example needs.
"""

from __future__ import annotations

import asyncio
import time
from pathlib import Path

from neutralino import CallTimeoutError, NativeError, ui

ROUTES = ["os.execCommand"]
COMMANDS: dict[str, tuple[str, float | None]] = {
    "Echo": ("echo hello from exec", None),
    "System name": ("uname -s", None),
    "Missing file": ("ls /nonexistent-neutralino-example", None),
    "Slow": ("sleep 3", 1.0),
}


def build(
    app: ui.AsyncApplication, root: Path | None = None, route: str = "/"
) -> dict[str, ui.Component]:
    with app.page(route), ui.Stack(gap="xs"):
        ui.Title("Run a command", order=3)
        pick = ui.Select(label="Command", data=list(COMMANDS), value="Echo")
        status = ui.Text("ready")
        out = ui.Code("", block=True)

        async def run(ev: ui.Event) -> None:
            label = pick.value if isinstance(pick.value, str) and pick.value in COMMANDS else "Echo"
            command, timeout = COMMANDS[label]
            if not await app.main_window.confirm(
                "Run command", f"Run this command?\n{command}", confirm_label="Run"
            ):
                status.update(text="cancelled")
                return
            started = time.monotonic()
            try:
                result = await app.native.os.exec_command(command, timeout=timeout)
            except CallTimeoutError:
                status.update(text=f"timed out after {time.monotonic() - started:.1f} s")
                return
            except NativeError as err:
                status.update(text=f"failed: {err.code}")
                return
            out.update(
                text=f"stdout: {result['stdOut'].strip()}\nstderr: {result['stdErr'].strip()}"
            )
            status.update(
                text=f"exit code {result['exitCode']} in {time.monotonic() - started:.2f} s"
            )

        run_b = ui.Button("Run", on_click=run)
    return {"pick": pick, "status": status, "out": out, "run": run_b}


def main() -> None:
    app = ui.AsyncApplication(
        title="Run a command", width=520, height=420, profile="custom", native_allow_list=ROUTES
    )
    build(app)
    asyncio.run(app.run())


if __name__ == "__main__":
    main()
