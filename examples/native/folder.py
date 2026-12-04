"""Pick a folder with the native dialog and list it (``os.showFolderDialog``).

Run: uv run python examples/native/folder.py

"Choose folder" shows the system folder dialog, starting in a sandbox directory
the example creates with a few sample entries, then lists the chosen folder in
a table with ``filesystem.readDirectory`` (read only, one level). Cancelling the
dialog changes nothing. The dialog waits for the user (up to a day), not for the
SDK's usual 30 second call timeout.

``ROUTES`` is the exact native allow list this example needs.
"""

from __future__ import annotations

import asyncio
import tempfile
from pathlib import Path

from neutralino import NativeError, ui

ROUTES = ["os.showFolderDialog", "filesystem.readDirectory"]
DIALOG_TIMEOUT = 24 * 3600.0


def build(
    app: ui.AsyncApplication, root: Path | None = None, route: str = "/"
) -> dict[str, ui.Component]:
    root = root or Path(tempfile.mkdtemp(prefix="neutralino-folder-"))
    root.mkdir(parents=True, exist_ok=True)
    (root / "sub").mkdir(exist_ok=True)
    (root / "a.txt").write_text("alpha\n")
    (root / "b.txt").write_text("bravo\n")

    with app.page(route), ui.Stack(gap="xs"):
        ui.Title("Choose a folder", order=3)
        ui.Text(f"The dialog starts in: {root}", size="xs", dimmed=True)
        status = ui.Text("ready")
        table = ui.Table(data={"head": ["Name", "Type"], "body": []})

        async def choose(ev: ui.Event) -> None:
            try:
                picked = await app.native.os.show_folder_dialog(
                    "Choose a folder", default_path=root, timeout=DIALOG_TIMEOUT
                )
                if not picked:
                    status.update(text="cancelled")
                    return
                entries = await app.native.filesystem.read_directory(picked)
            except NativeError as err:
                status.update(text=f"failed: {err.code}")
                return
            rows = sorted((e["entry"], e["type"].lower()) for e in entries)
            table.update(data={"head": ["Name", "Type"], "body": [list(r) for r in rows]})
            status.update(text=f"{picked}: {len(rows)} entries")

        choose_b = ui.Button("Choose folder", on_click=choose)
    return {"status": status, "table": table, "choose": choose_b}


def main() -> None:
    app = ui.AsyncApplication(
        title="Choose a folder", width=520, height=420, profile="custom", native_allow_list=ROUTES
    )
    build(app)
    asyncio.run(app.run())


if __name__ == "__main__":
    main()
