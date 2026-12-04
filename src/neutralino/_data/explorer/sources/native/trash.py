"""Move a file to the trash (recoverable) or delete it for good.

Run: uv run python examples/native/trash.py

Two buttons act on a sample file in a sandbox directory the example creates:
"Move to trash" (``os.trashItem``, the file can be restored from the desktop
trash) and "Delete forever" (``filesystem.remove``, gone). Both ask for a
confirmation first and only ever touch the sandbox file. On Linux the runtime
needs the freedesktop trash: it uses ``$XDG_DATA_HOME/Trash`` when the file is on
the same filesystem, otherwise ``.Trash-<uid>`` on that filesystem. Without a
desktop trash the call fails with a native error that the page shows.

``ROUTES`` is the exact native allow list this example needs.
"""

from __future__ import annotations

import asyncio
import tempfile
from pathlib import Path

from neutralino import NativeError, ui

ROUTES = ["filesystem.writeFile", "filesystem.getStats", "filesystem.remove", "os.trashItem"]


def build(
    app: ui.AsyncApplication, root: Path | None = None, route: str = "/"
) -> dict[str, ui.Component]:
    root = root or Path(tempfile.mkdtemp(prefix="neutralino-trash-"))
    sample = root / "sample.txt"

    with app.page(route), ui.Stack(gap="xs"):
        ui.Title("Trash or delete", order=3)
        ui.Text(f"Sandbox file: {sample}", size="xs", dimmed=True)
        status = ui.Text("ready")

        async def exists() -> bool:
            try:
                await app.native.filesystem.get_stats(sample)
            except NativeError:
                return False
            return True

        async def create(ev: ui.Event) -> None:
            try:
                await app.native.filesystem.write_file(sample, "sample\n")
            except NativeError as err:
                status.update(text=f"create failed: {err.code}")
                return
            status.update(text="sample created")

        async def trash(ev: ui.Event) -> None:
            if not await app.main_window.confirm(
                "Move to trash", f"Move {sample.name} to the trash?", confirm_label="Move"
            ):
                status.update(text="trash cancelled")
                return
            try:
                await app.native.os.trash_item(sample)
            except NativeError as err:
                status.update(text=f"trash failed: {err.code}")
                return
            status.update(text=f"trashed, still in sandbox: {await exists()}")

        async def delete(ev: ui.Event) -> None:
            if not await app.main_window.confirm(
                "Delete forever",
                f"Delete {sample.name} permanently? This cannot be undone.",
                confirm_label="Delete",
                confirm_color="red",
            ):
                status.update(text="delete cancelled")
                return
            try:
                await app.native.filesystem.remove(sample)
            except NativeError as err:
                status.update(text=f"delete failed: {err.code}")
                return
            status.update(text=f"deleted, still in sandbox: {await exists()}")

        with ui.Group(gap="xs"):
            create_b = ui.Button("Create sample", on_click=create, variant="default")
            trash_b = ui.Button("Move to trash", on_click=trash, variant="light")
            delete_b = ui.Button("Delete forever", on_click=delete, color="red", variant="outline")
    return {"status": status, "create": create_b, "trash": trash_b, "delete": delete_b}


def main() -> None:
    app = ui.AsyncApplication(
        title="Trash", width=520, height=300, profile="custom", native_allow_list=ROUTES
    )
    build(app)
    asyncio.run(app.run())


if __name__ == "__main__":
    main()
