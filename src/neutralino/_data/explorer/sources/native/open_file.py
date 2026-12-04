"""Pick files with the native open dialog (``os.showOpenDialog``).

Run: uv run python examples/native/open_file.py

"Open one" and "Open several" show the system file dialog with a filter
(text files, or any file) starting in a sandbox directory the example creates
with a few sample files. The chosen paths are listed, and "Read first" shows the
first 200 characters of the first chosen file with ``filesystem.readFile``: a
path returned by a dialog is just a string, reading it is a separate native
call. An empty list means the dialog was cancelled. The dialog waits for the
user (up to a day), not for the SDK's usual 30 second call timeout.

``ROUTES`` is the exact native allow list this example needs.
"""

from __future__ import annotations

import asyncio
import tempfile
from pathlib import Path

from neutralino import NativeError, ui
from neutralino.api.types import FileFilter

ROUTES = ["os.showOpenDialog", "filesystem.readFile"]
DIALOG_TIMEOUT = 24 * 3600.0
FILTERS: list[FileFilter] = [
    {"name": "Text files", "extensions": ["txt", "md"]},
    {"name": "All files", "extensions": ["*"]},
]


def build(
    app: ui.AsyncApplication, root: Path | None = None, route: str = "/"
) -> dict[str, ui.Component]:
    root = root or Path(tempfile.mkdtemp(prefix="neutralino-open-file-"))
    root.mkdir(parents=True, exist_ok=True)
    (root / "a.txt").write_text("alpha\n")
    (root / "b.md").write_text("# bravo\n")
    chosen: list[str] = []

    with app.page(route), ui.Stack(gap="xs"):
        ui.Title("Open files", order=3)
        ui.Text(f"Dialogs start in: {root}", size="xs", dimmed=True)
        status = ui.Text("ready")
        paths = ui.Code("", block=True)
        content = ui.Code("", block=True)

        async def pick(multiple: bool) -> None:
            try:
                found = await app.native.os.show_open_dialog(
                    "Open a file" if not multiple else "Open files",
                    multi_selections=multiple,
                    filters=FILTERS,
                    default_path=root,
                    timeout=DIALOG_TIMEOUT,
                )
            except NativeError as err:
                status.update(text=f"dialog failed: {err.code}")
                return
            chosen[:] = found
            paths.update(text="\n".join(found))
            status.update(text=f"{len(found)} chosen" if found else "cancelled")

        async def one(ev: ui.Event) -> None:
            await pick(False)

        async def several(ev: ui.Event) -> None:
            await pick(True)

        async def read_first(ev: ui.Event) -> None:
            if not chosen:
                status.update(text="nothing chosen yet")
                return
            try:
                text = await app.native.filesystem.read_file(chosen[0], size=1024)
            except NativeError as err:
                status.update(text=f"read failed: {err.code}")
                return
            content.update(text=text[:200])
            status.update(text=f"read {Path(chosen[0]).name}")

        with ui.Group(gap="xs"):
            one_b = ui.Button("Open one", on_click=one)
            several_b = ui.Button("Open several", on_click=several, variant="light")
            read_b = ui.Button("Read first", on_click=read_first, variant="light")
    return {
        "status": status, "paths": paths, "content": content, "one": one_b,
        "several": several_b, "read": read_b,
    }  # fmt: skip


def main() -> None:
    app = ui.AsyncApplication(
        title="Open files", width=520, height=460, profile="custom", native_allow_list=ROUTES
    )
    build(app)
    asyncio.run(app.run())


if __name__ == "__main__":
    main()
