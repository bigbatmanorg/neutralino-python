"""Read and write text files through the runtime (``filesystem.*``).

Run: uv run python examples/native/read_write.py

A small text editor over a sandbox directory the example creates (a fresh
temporary directory; nothing outside it is touched). Open, Save, Append,
Create (refuses to overwrite an existing file), Rename and Delete (after a
confirmation) call the native filesystem routes from Python handlers; "Read in
chunks" reads the file ``CHUNK`` bytes at a time with a progress bar and can be
cancelled. File names typed in the page are validated: they must stay inside the
sandbox. Native reads and writes are UTF-8; the byte count is shown next to the
character count so multi-byte text is visible.

``ROUTES`` is the exact native allow list this example needs.
"""

from __future__ import annotations

import asyncio
import tempfile
from collections.abc import Coroutine
from pathlib import Path
from typing import Any

from neutralino import NativeError, ui

ROUTES = [
    "filesystem.readFile",
    "filesystem.writeFile",
    "filesystem.appendFile",
    "filesystem.getStats",
    "filesystem.move",
    "filesystem.remove",
]
CHUNK = 64


def text(comp: ui.TextInput | ui.Textarea | ui.Select) -> str:
    """The committed value of an input as a string (``""`` when unset)."""
    value = comp.value
    return value if isinstance(value, str) else ""


def build(
    app: ui.AsyncApplication, root: Path | None = None, route: str = "/"
) -> dict[str, ui.Component]:
    root = root or Path(tempfile.mkdtemp(prefix="neutralino-read-write-"))
    reading: list[asyncio.Task[None]] = []

    def inside(name: str) -> Path:
        path = (root / name).resolve()
        if not name or not path.is_relative_to(root.resolve()) or path == root.resolve():
            raise ValueError(f"{name!r} is outside the sandbox")
        return path

    with app.page(route), ui.Stack(gap="xs"):
        ui.Title("Read and write", order=3)
        ui.Text(f"Sandbox: {root}", size="xs", dimmed=True)
        name = ui.TextInput(label="File", value="notes.txt")
        new_name = ui.TextInput(label="Rename to", value="renamed.txt")
        body = ui.Textarea(label="Content", value="héllo\n")
        status = ui.Text("ready")
        loaded = ui.Code("", block=True)
        bar = ui.Progress(value=0)

        async def run(action: str, job: Coroutine[Any, Any, None]) -> None:
            try:
                await job
            except (NativeError, ValueError) as err:
                status.update(text=f"{action} failed: {getattr(err, 'code', 'INVALID')}")

        async def exists(path: Path) -> bool:
            try:
                await app.native.filesystem.get_stats(path)
            except NativeError:
                return False
            return True

        async def do_open(ev: ui.Event) -> None:
            async def job() -> None:
                data = await app.native.filesystem.read_file(inside(text(name)))
                loaded.update(text=data)
                status.update(text=f"opened: {len(data)} chars, {len(data.encode())} bytes")

            await run("open", job())

        async def do_save(ev: ui.Event) -> None:
            async def job() -> None:
                await app.native.filesystem.write_file(inside(text(name)), text(body) or "")
                status.update(text="saved")

            await run("save", job())

        async def do_append(ev: ui.Event) -> None:
            async def job() -> None:
                await app.native.filesystem.append_file(inside(text(name)), text(body) or "")
                status.update(text="appended")

            await run("append", job())

        async def do_create(ev: ui.Event) -> None:
            async def job() -> None:
                path = inside(text(name))
                if await exists(path):
                    status.update(text="create refused: file exists")
                    return
                await app.native.filesystem.write_file(path, text(body) or "")
                status.update(text="created")

            await run("create", job())

        async def do_rename(ev: ui.Event) -> None:
            async def job() -> None:
                await app.native.filesystem.move(inside(text(name)), inside(text(new_name)))
                status.update(text="renamed")

            await run("rename", job())

        async def do_delete(ev: ui.Event) -> None:
            if not await app.main_window.confirm(
                "Delete", f"Delete {text(name)} from the sandbox?", confirm_label="Delete"
            ):
                status.update(text="delete cancelled")
                return

            async def job() -> None:
                await app.native.filesystem.remove(inside(text(name)))
                status.update(text="deleted")

            await run("delete", job())

        async def read_chunks() -> None:
            path = inside(text(name))
            size = (await app.native.filesystem.get_stats(path))["size"]
            pos, parts = 0, bytearray()
            while pos < size:
                piece = await app.native.filesystem.read_file(path, pos=pos, size=CHUNK)
                parts += piece.encode()
                pos += CHUNK
                bar.update(value=min(100, 100 * pos / size))
                loaded.update(text=f"{min(pos, size)} of {size} bytes")
                await asyncio.sleep(0)
            status.update(text=f"chunked read done: {size} bytes")

        async def do_chunks(ev: ui.Event) -> None:
            if reading and not reading[0].done():
                return
            bar.update(value=0)

            async def job() -> None:
                try:
                    await read_chunks()
                except asyncio.CancelledError:
                    status.update(text="chunked read cancelled")
                    raise
                except (NativeError, ValueError) as err:
                    status.update(text=f"read failed: {getattr(err, 'code', 'INVALID')}")

            reading[:] = [asyncio.ensure_future(job())]

        async def do_cancel(ev: ui.Event) -> None:
            if reading and not reading[0].done():
                reading[0].cancel()
                await asyncio.gather(reading[0], return_exceptions=True)

        with ui.Group(gap="xs"):
            open_b = ui.Button("Open", on_click=do_open)
            save_b = ui.Button("Save", on_click=do_save)
            append_b = ui.Button("Append", on_click=do_append, variant="light")
            create_b = ui.Button("Create", on_click=do_create, variant="light")
            rename_b = ui.Button("Rename", on_click=do_rename, variant="light")
            delete_b = ui.Button("Delete", on_click=do_delete, color="red", variant="outline")
        with ui.Group(gap="xs"):
            chunks_b = ui.Button("Read in chunks", on_click=do_chunks, variant="default")
            cancel_b = ui.Button("Cancel", on_click=do_cancel, variant="default")
    return {
        "name": name, "new_name": new_name, "body": body, "status": status, "loaded": loaded,
        "bar": bar, "open": open_b, "save": save_b, "append": append_b, "create": create_b,
        "rename": rename_b, "delete": delete_b, "chunks": chunks_b, "cancel": cancel_b,
    }  # fmt: skip


def main() -> None:
    app = ui.AsyncApplication(
        title="Read and write", width=560, height=640, profile="custom", native_allow_list=ROUTES
    )
    build(app)
    asyncio.run(app.run())


if __name__ == "__main__":
    main()
