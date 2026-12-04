"""Start a background process and stream its output (``os.spawnProcess``).

Run: uv run python examples/native/spawn_process.py

Two fixed commands (``COMMANDS``, no free-form input): "ticker" prints five
lines one fifth of a second apart, "cat" echoes what it is sent. "Start"
asks for a confirmation that shows the command line, spawns the process
(``os.spawnProcess``) and the page logs every ``spawnedProcess`` event
(standard output, standard error, exit) as it arrives. "Send line" writes a
line to the process (``os.updateSpawnedProcess`` with ``stdIn``), "Stop" ends
it (the same route with ``exit``) and "List" shows the running processes
(``os.getSpawnedProcesses``).

``ROUTES`` is the exact native allow list this example needs.
"""

from __future__ import annotations

import asyncio
from pathlib import Path

from neutralino import NativeError, ui
from neutralino.events import Event

ROUTES = ["os.spawnProcess", "os.updateSpawnedProcess", "os.getSpawnedProcesses"]
COMMANDS = {
    "ticker": "i=0; while [ $i -lt 5 ]; do echo tick $i; i=$((i+1)); sleep 0.2; done",
    "cat": "cat",
}


def build(
    app: ui.AsyncApplication, root: Path | None = None, route: str = "/"
) -> dict[str, ui.Component]:
    lines: list[str] = []
    current: list[int] = []  # id of the process the buttons act on

    with app.page(route), ui.Stack(gap="xs"):
        ui.Title("Spawned process", order=3)
        pick = ui.Select(label="Command", data=list(COMMANDS), value="ticker")
        line = ui.TextInput(label="Line to send", value="hello")
        status = ui.Text("ready")
        log = ui.Code("", block=True)

        def on_output(event: Event) -> None:
            d = event.data
            if isinstance(d, dict) and d["id"] in current:
                lines.append(f"{d['action']}: {d['data']!s}".rstrip())
                log.update(text="\n".join(lines[-30:]))

        subscribed: list[bool] = []

        async def start(ev: ui.Event) -> None:
            name = (
                pick.value if isinstance(pick.value, str) and pick.value in COMMANDS else "ticker"
            )
            command = COMMANDS[name]
            if not await app.main_window.confirm(
                "Start process", f"Run this command in the background?\n{command}",
                confirm_label="Start",
            ):  # fmt: skip
                status.update(text="cancelled")
                return
            if not subscribed:
                app.native.events.on("spawnedProcess", on_output)
                subscribed.append(True)
            try:
                proc = await app.native.os.spawn_process(f"sh -c '{command}'")
            except NativeError as err:
                status.update(text=f"start failed: {err.code}")
                return
            current[:] = [proc["id"]]
            lines.clear()
            log.update(text="")
            status.update(text=f"started {name} (id {proc['id']})")

        async def send(ev: ui.Event) -> None:
            if not current:
                status.update(text="no process")
                return
            data = line.value if isinstance(line.value, str) else ""
            try:
                await app.native.os.update_spawned_process(current[0], "stdIn", data + "\n")
            except NativeError as err:
                status.update(text=f"send failed: {err.code}")
                return
            status.update(text="line sent")

        async def stop(ev: ui.Event) -> None:
            if not current:
                status.update(text="no process")
                return
            try:
                await app.native.os.update_spawned_process(current[0], "exit")
            except NativeError as err:
                status.update(text=f"stop failed: {err.code}")
                return
            status.update(text="stop requested")

        async def listing(ev: ui.Event) -> None:
            try:
                running = await app.native.os.get_spawned_processes()
            except NativeError as err:
                status.update(text=f"list failed: {err.code}")
                return
            status.update(text=f"running: {[p['id'] for p in running]}")

        with ui.Group(gap="xs"):
            start_b = ui.Button("Start", on_click=start)
            send_b = ui.Button("Send line", on_click=send, variant="light")
            stop_b = ui.Button("Stop", on_click=stop, color="red", variant="outline")
            list_b = ui.Button("List", on_click=listing, variant="light")
    return {
        "pick": pick, "line": line, "status": status, "log": log, "start": start_b,
        "send": send_b, "stop": stop_b, "list": list_b,
    }  # fmt: skip


def main() -> None:
    app = ui.AsyncApplication(
        title="Spawned process", width=520, height=520, profile="custom", native_allow_list=ROUTES
    )
    build(app)
    asyncio.run(app.run())


if __name__ == "__main__":
    main()
