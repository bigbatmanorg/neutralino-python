"""Browse and change a directory tree through the runtime (``filesystem.*``).

Run: uv run python examples/native/directory.py

A sandbox directory (a fresh temporary directory with a few sample files) is
listed one level at a time with ``filesystem.readDirectory``. Create a folder,
Copy, Move and Remove (after a confirmation) entries of the sandbox, or compute
the recursive size of a folder with ``filesystem.getStats`` over a recursive
listing. Every path typed in the page is validated: it must stay inside the
sandbox, nothing else is touched.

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
    "filesystem.readDirectory",
    "filesystem.createDirectory",
    "filesystem.getStats",
    "filesystem.copy",
    "filesystem.move",
    "filesystem.remove",
    "filesystem.writeFile",
]


def text(comp: ui.TextInput | ui.Textarea | ui.Select) -> str:
    """The committed value of an input as a string (``""`` when unset)."""
    value = comp.value
    return value if isinstance(value, str) else ""


def build(
    app: ui.AsyncApplication, root: Path | None = None, route: str = "/"
) -> dict[str, ui.Component]:
    root = root or Path(tempfile.mkdtemp(prefix="neutralino-directory-"))
    base = root.resolve()

    def inside(rel: str) -> Path:
        path = (base / rel).resolve()
        if not path.is_relative_to(base):
            raise ValueError(f"{rel!r} is outside the sandbox")
        return path

    with app.page(route), ui.Stack(gap="xs"):
        ui.Title("Directories", order=3)
        ui.Text(f"Sandbox: {root}", size="xs", dimmed=True)
        folder = ui.TextInput(label="Folder (relative)", value="")
        target = ui.TextInput(label="Entry / new name (relative)", value="docs")
        dest = ui.TextInput(label="Copy or move to (relative)", value="docs-copy")
        status = ui.Text("ready")
        listing = ui.Code("", block=True)

        async def run(action: str, job: Coroutine[Any, Any, str]) -> None:
            try:
                status.update(text=await job)
            except (NativeError, ValueError) as err:
                status.update(text=f"{action} failed: {getattr(err, 'code', 'INVALID')}")

        async def seed(ev: ui.Event) -> None:
            async def job() -> str:
                fs = app.native.filesystem
                await fs.create_directory(base / "docs")
                await fs.write_file(base / "docs" / "a.txt", "alpha")
                await fs.write_file(base / "docs" / "b.txt", "bravo!")
                await fs.write_file(base / "readme.txt", "sample")
                return "sample files created"

            await run("seed", job())

        async def list_dir(ev: ui.Event) -> None:
            async def job() -> str:
                entries = await app.native.filesystem.read_directory(inside(text(folder)))
                listing.update(
                    text="\n".join(
                        f"{e['type'][:1]} {e['entry']}"
                        for e in sorted(entries, key=lambda e: e["entry"])
                    )
                )
                return f"{len(entries)} entries"

            await run("list", job())

        async def size(ev: ui.Event) -> None:
            async def job() -> str:
                fs = app.native.filesystem
                total = 0
                for e in await fs.read_directory(inside(text(target)), recursive=True):
                    if e["type"] == "FILE":
                        total += (await fs.get_stats(e["path"]))["size"]
                return f"size of {text(target)}: {total} bytes"

            await run("size", job())

        async def mkdir(ev: ui.Event) -> None:
            async def job() -> str:
                await app.native.filesystem.create_directory(inside(text(target)))
                return f"created {text(target)}"

            await run("create", job())

        async def copy(ev: ui.Event) -> None:
            async def job() -> str:
                await app.native.filesystem.copy(inside(text(target)), inside(text(dest)))
                return f"copied to {text(dest)}"

            await run("copy", job())

        async def move(ev: ui.Event) -> None:
            async def job() -> str:
                await app.native.filesystem.move(inside(text(target)), inside(text(dest)))
                return f"moved to {text(dest)}"

            await run("move", job())

        async def remove(ev: ui.Event) -> None:
            if not await app.main_window.confirm(
                "Remove", f"Remove {text(target)} and everything in it?", confirm_label="Remove"
            ):
                status.update(text="remove cancelled")
                return

            async def job() -> str:
                await app.native.filesystem.remove(inside(text(target)))
                return f"removed {text(target)}"

            await run("remove", job())

        with ui.Group(gap="xs"):
            seed_b = ui.Button("Create samples", on_click=seed, variant="default")
            list_b = ui.Button("List folder", on_click=list_dir)
            size_b = ui.Button("Size", on_click=size, variant="light")
            mkdir_b = ui.Button("New folder", on_click=mkdir, variant="light")
        with ui.Group(gap="xs"):
            copy_b = ui.Button("Copy", on_click=copy, variant="light")
            move_b = ui.Button("Move", on_click=move, variant="light")
            remove_b = ui.Button("Remove", on_click=remove, color="red", variant="outline")
    return {
        "folder": folder, "target": target, "dest": dest, "status": status, "listing": listing,
        "seed": seed_b, "list": list_b, "size": size_b, "mkdir": mkdir_b, "copy": copy_b,
        "move": move_b, "remove": remove_b,
    }  # fmt: skip


def main() -> None:
    app = ui.AsyncApplication(
        title="Directories", width=560, height=600, profile="custom", native_allow_list=ROUTES
    )
    build(app)
    asyncio.run(app.run())


if __name__ == "__main__":
    main()
