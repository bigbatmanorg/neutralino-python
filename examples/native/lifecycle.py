"""Process ids, version and port of the running application, plus restart and exit.

Run: uv run python examples/native/lifecycle.py [--allow-exit]

"Show" lists the runtime's process id (``app.getProcessId``), this Python
process id, the pinned runtime version and the configured port
(``app.getConfig``). "Restart" (``app.restartProcess``) and "Exit" (``app.exit``)
are disabled unless the example is started with ``--allow-exit``; even then each
asks for a confirmation first. Restart starts the runtime's own command line
again and exits the current one: with an application started by this SDK the
new process is not owned by it (see ``AsyncApplication.restart``), so it is meant
for a quick look, not for real use. On Linux ``app.exit`` ends the runtime
abnormally (ADR-005); the SDK's own shutdown is the graceful way.

``ROUTES`` is the exact native allow list this example needs.
"""

from __future__ import annotations

import asyncio
import os
import sys
from pathlib import Path

from neutralino import NativeError, ui

ROUTES = ["app.getProcessId", "app.getConfig", "app.exit", "os.execCommand"]


def build(
    app: ui.AsyncApplication,
    root: Path | None = None,
    route: str = "/",
    allow_exit: bool = False,
) -> dict[str, ui.Component]:
    with app.page(route), ui.Stack(gap="xs"):
        ui.Title("Lifecycle", order=3)
        status = ui.Text("ready")
        info = ui.Code("", block=True)

        async def show(ev: ui.Event) -> None:
            try:
                pid = await app.native.app.get_process_id()
                cfg = await app.native.app.get_config()
            except NativeError as err:
                status.update(text=f"failed: {err.code}")
                return
            version = app.native.runtime_info.version if app.native.runtime_info else "unknown"
            info.update(
                text=f"runtime pid: {pid}\npython pid: {os.getpid()}\n"
                f"runtime version: {version}\nport: {cfg.get('port')}"
            )
            status.update(text="shown")

        async def restart(ev: ui.Event) -> None:
            if not await app.main_window.confirm(
                "Restart", "Start the runtime again and exit this one?", confirm_label="Restart"
            ):
                status.update(text="restart cancelled")
                return
            status.update(text="restarting")
            try:
                await app.native.app.restart_process()
            except NativeError as err:
                status.update(text=f"restart failed: {err.code}")

        async def exit_now(ev: ui.Event) -> None:
            if not await app.main_window.confirm(
                "Exit", "Exit the application now?", confirm_label="Exit", confirm_color="red"
            ):
                status.update(text="exit cancelled")
                return
            status.update(text="exiting")
            try:
                await app.native.app.exit()
            except NativeError as err:
                status.update(text=f"exit failed: {err.code}")

        with ui.Group(gap="xs"):
            show_b = ui.Button("Show", on_click=show)
            restart_b = ui.Button(
                "Restart", on_click=restart, variant="light", disabled=not allow_exit
            )
            exit_b = ui.Button(
                "Exit", on_click=exit_now, color="red", variant="outline", disabled=not allow_exit
            )
    return {"status": status, "info": info, "show": show_b, "restart": restart_b, "exit": exit_b}


def main() -> None:
    app = ui.AsyncApplication(
        title="Lifecycle", width=520, height=360, profile="custom", native_allow_list=ROUTES
    )
    build(app, allow_exit="--allow-exit" in sys.argv[1:])
    asyncio.run(app.run())


if __name__ == "__main__":
    main()
