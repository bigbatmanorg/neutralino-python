"""Print the page and save a picture of the window (``window.print``, ``window.snapshot``).

Run: uv run python examples/native/print_snapshot.py

"Snapshot" writes a PNG of the window (``window.snapshot``) into a sandbox
directory the example creates and shows it in the page. "Print" opens the
system print dialog for the page (``window.print``); it is interactive, so it
asks for a confirmation first, and the call returns only when the dialog is
closed. Printing needs a print system on the machine, and the dialog is a
native window the example cannot drive: check it by hand
(``reports/manual-checklist.json``, MC-PRINT).

``ROUTES`` is the exact native allow list this example needs.
"""

from __future__ import annotations

import asyncio
import base64
import tempfile
from pathlib import Path

from neutralino import NativeError, ui

ROUTES = ["window.print", "window.snapshot"]
PRINT_TIMEOUT = 3600.0


def build(
    app: ui.AsyncApplication, root: Path | None = None, route: str = "/"
) -> dict[str, ui.Component]:
    root = root or Path(tempfile.mkdtemp(prefix="neutralino-print-snapshot-"))
    root.mkdir(parents=True, exist_ok=True)

    with app.page(route), ui.Stack(gap="xs"):
        ui.Title("Print and snapshot", order=3)
        ui.Text(f"Snapshots go to: {root}", size="xs", dimmed=True)
        status = ui.Text("ready")
        shot = ui.Image(alt="window snapshot", w=240)

        async def snapshot(ev: ui.Event) -> None:
            target = root / "snapshot.png"
            try:
                await app.native.window.snapshot(target)
            except NativeError as err:
                status.update(text=f"snapshot failed: {err.code}")
                return
            data = target.read_bytes()
            shot.update(src="data:image/png;base64," + base64.b64encode(data).decode())
            status.update(text=f"snapshot saved: {len(data)} bytes")

        async def print_page(ev: ui.Event) -> None:
            if not await app.main_window.confirm(
                "Print", "Open the print dialog for this page?", confirm_label="Print"
            ):
                status.update(text="print cancelled")
                return
            try:
                await app.native.window.print(timeout=PRINT_TIMEOUT)
            except NativeError as err:
                status.update(text=f"print failed: {err.code}")
                return
            status.update(text="print dialog closed")

        with ui.Group(gap="xs"):
            snap_b = ui.Button("Snapshot", on_click=snapshot)
            print_b = ui.Button("Print", on_click=print_page, variant="light")
    return {"status": status, "shot": shot, "snapshot": snap_b, "print": print_b}


def main() -> None:
    app = ui.AsyncApplication(
        title="Print and snapshot",
        width=420,
        height=480,
        profile="custom",
        native_allow_list=ROUTES,
    )
    build(app)
    asyncio.run(app.run())


if __name__ == "__main__":
    main()
