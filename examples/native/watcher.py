"""Watch directories for changes (``filesystem.createWatcher`` and ``watchFile``).

Run: uv run python examples/native/watcher.py

Two sandbox directories ("a" and "b", created when the page is built) can be watched
independently: "Start" creates a watcher for the selected directory
(``filesystem.createWatcher``), "Stop" removes it (``filesystem.removeWatcher``)
and "Active" lists them (``filesystem.getWatchers``). "Change files" creates,
appends to, renames and deletes a file in the selected directory through the
runtime, and the page logs every ``watchFile`` event with its watcher id,
directory and action. In a watched directory each step waits for its event
before the next: when the runtime cannot get an inotify instance it polls the
directory, and a file created and deleted between two polls is never reported.
Watchers live in the runtime process and end with it.

``ROUTES`` is the exact native allow list this example needs.
"""

from __future__ import annotations

import asyncio
import tempfile
from collections.abc import Awaitable
from pathlib import Path

from neutralino import NativeError, ui
from neutralino.events import Event

ROUTES = [
    "filesystem.createWatcher",
    "filesystem.removeWatcher",
    "filesystem.getWatchers",
    "filesystem.writeFile",
    "filesystem.appendFile",
    "filesystem.move",
    "filesystem.remove",
]
DIRS = ("a", "b")


def text(comp: ui.TextInput | ui.Textarea | ui.Select) -> str:
    """The committed value of an input as a string (``""`` when unset)."""
    value = comp.value
    return value if isinstance(value, str) else ""


def build(
    app: ui.AsyncApplication, root: Path | None = None, route: str = "/"
) -> dict[str, ui.Component]:
    root = root or Path(tempfile.mkdtemp(prefix="neutralino-watcher-"))
    for name in DIRS:
        (root / name).mkdir(parents=True, exist_ok=True)
    ids: dict[str, int] = {}  # directory name -> watcher id
    lines: list[str] = []

    with app.page(route), ui.Stack(gap="xs"):
        ui.Title("File watchers", order=3)
        ui.Text(f"Sandbox: {root}", size="xs", dimmed=True)
        pick = ui.Select(label="Directory", data=list(DIRS), value="a")
        status = ui.Text("ready")
        log = ui.Code("", block=True)

        # (action, filename) -> future resolved by the matching watchFile event
        waiting: dict[tuple[str, str], asyncio.Future[None]] = {}

        async def on_watch(event: Event) -> None:  # async: runs on the event loop
            d = event.data
            if isinstance(d, dict):
                action, filename = str(d.get("action")), str(d.get("filename"))  # pyright: ignore[reportUnknownMemberType, reportUnknownArgumentType]
                lines.append(f"watcher {d.get('id')} {action} {filename}")  # pyright: ignore[reportUnknownMemberType]
                log.update(text="\n".join(lines[-20:]))
                fut = waiting.get((action, filename))
                if fut is not None and not fut.done():
                    fut.set_result(None)

        async def step(watched: bool, action: str, filename: str, op: Awaitable[object]) -> None:
            """Run one file operation; in a watched directory, wait for its event
            before the next one (the runtime may poll the directory instead of
            using inotify, and then only sees what lasts until its next poll)."""
            if not watched:
                await op
                return
            fut = waiting[(action, filename)] = asyncio.get_running_loop().create_future()
            try:
                await op
                await asyncio.wait_for(fut, timeout=10)
            finally:
                waiting.pop((action, filename), None)

        async def start(ev: ui.Event) -> None:
            name = text(pick) or "a"
            if name in ids:
                status.update(text=f"{name} is already watched")
                return
            try:
                if not ids:
                    app.native.events.on("watchFile", on_watch)
                ids[name] = await app.native.filesystem.create_watcher(root / name)
            except NativeError as err:
                status.update(text=f"start failed: {err.code}")
                return
            status.update(text=f"watching {name} (watcher {ids[name]})")

        async def stop(ev: ui.Event) -> None:
            name = text(pick) or "a"
            if name not in ids:
                status.update(text=f"{name} is not watched")
                return
            try:
                await app.native.filesystem.remove_watcher(ids.pop(name))
            except NativeError as err:
                status.update(text=f"stop failed: {err.code}")
                return
            if not ids:
                app.native.events.off("watchFile", on_watch)
            status.update(text=f"stopped watching {name}")

        async def active(ev: ui.Event) -> None:
            try:
                found = await app.native.filesystem.get_watchers()
            except NativeError as err:
                status.update(text=f"list failed: {err.code}")
                return
            status.update(
                text="active: "
                + (", ".join(f"{w['id']}:{Path(w['path']).name}" for w in found) or "none")
            )

        async def change(ev: ui.Event) -> None:
            fs = app.native.filesystem
            name = text(pick) or "a"
            d = root / name
            w = name in ids
            try:
                await step(w, "add", "n.txt", fs.write_file(d / "n.txt", "1"))
                await step(w, "modified", "n.txt", fs.append_file(d / "n.txt", "2"))
                await step(w, "moved", "m.txt", fs.move(d / "n.txt", d / "m.txt"))
                await step(w, "delete", "m.txt", fs.remove(d / "m.txt"))
            except NativeError as err:
                status.update(text=f"change failed: {err.code}")
                return
            except TimeoutError:
                status.update(text=f"no watchFile event from {d.name} within 10 s")
                return
            status.update(text=f"changed files in {d.name}")

        with ui.Group(gap="xs"):
            start_b = ui.Button("Start", on_click=start)
            stop_b = ui.Button("Stop", on_click=stop, variant="light")
            active_b = ui.Button("Active", on_click=active, variant="light")
            change_b = ui.Button("Change files", on_click=change, variant="default")
    return {
        "pick": pick, "status": status, "log": log, "start": start_b, "stop": stop_b,
        "active": active_b, "change": change_b,
    }  # fmt: skip


def main() -> None:
    app = ui.AsyncApplication(
        title="File watchers", width=520, height=520, profile="custom", native_allow_list=ROUTES
    )
    build(app)
    asyncio.run(app.run())


if __name__ == "__main__":
    main()
