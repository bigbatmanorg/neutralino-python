"""A tray icon with a menu (``os.setTray`` and ``trayMenuItemClicked``).

Run: uv run python examples/native/tray.py

"Show tray icon" puts an icon with a small menu (built from ``MENU``, a list
of dictionaries) into the system tray. Clicking an item sends
``trayMenuItemClicked`` with the item's id, text and state; the page logs it.
"Empty menu" sets an empty menu. A tray needs a desktop that hosts one: on Linux the runtime needs
GTK and an AppIndicator library; without one ``os.setTray`` fails with
``NE_OS_TRAYIER`` and the page says so. The icon is a PNG the example generates
in a sandbox directory.

``ROUTES`` is the exact native allow list this example needs.
"""

from __future__ import annotations

import asyncio
import struct
import tempfile
import zlib
from pathlib import Path

from neutralino import NativeError, ui
from neutralino.api.types import TrayMenuItem
from neutralino.events import Event

ROUTES = ["os.setTray"]
MENU: list[TrayMenuItem] = [
    {"id": "hello", "text": "Say hello"},
    {"id": "check", "text": "A checked item", "isChecked": True},
    {"id": "off", "text": "A disabled item", "isDisabled": True},
    {"text": "-"},
    {"id": "bye", "text": "Goodbye"},
]


def tray_icon(path: Path, size: int = 32) -> Path:
    """A solid blue PNG icon (8-bit RGBA) built with ``zlib`` and ``struct``."""

    def chunk(kind: bytes, data: bytes) -> bytes:
        body = kind + data
        return struct.pack(">I", len(data)) + body + struct.pack(">I", zlib.crc32(body))

    rows = (b"\x00" + bytes((59, 130, 246, 255)) * size) * size
    path.write_bytes(
        b"\x89PNG\r\n\x1a\n"
        + chunk(b"IHDR", struct.pack(">IIBBBBB", size, size, 8, 6, 0, 0, 0))
        + chunk(b"IDAT", zlib.compress(rows))
        + chunk(b"IEND", b"")
    )
    return path


def build(
    app: ui.AsyncApplication, root: Path | None = None, route: str = "/"
) -> dict[str, ui.Component]:
    root = root or Path(tempfile.mkdtemp(prefix="neutralino-tray-"))
    root.mkdir(parents=True, exist_ok=True)
    icon = tray_icon(root / "tray.png")
    lines: list[str] = []
    subscribed: list[bool] = []

    with app.page(route), ui.Stack(gap="xs"):
        ui.Title("Tray icon", order=3)
        status = ui.Text("no tray icon yet")
        log = ui.Code("", block=True)

        def on_click(event: Event) -> None:
            d = event.data
            if isinstance(d, dict):
                lines.append(f"clicked {d['id']} ({d['text']})")
                log.update(text="\n".join(lines[-20:]))

        async def show(ev: ui.Event) -> None:
            if not subscribed:
                app.native.events.on("trayMenuItemClicked", on_click)
                subscribed.append(True)
            try:
                await app.native.os.set_tray(icon=str(icon), menu_items=MENU)
            except NativeError as err:
                status.update(text=f"tray failed: {err.code} (needs a desktop with a tray host)")
                return
            status.update(text=f"tray icon set with {len(MENU)} menu entries")

        async def clear(ev: ui.Event) -> None:
            try:
                await app.native.os.set_tray(icon=str(icon), menu_items=[])
            except NativeError as err:
                status.update(text=f"tray failed: {err.code}")
                return
            status.update(text="tray menu emptied")

        with ui.Group(gap="xs"):
            show_b = ui.Button("Show tray icon", on_click=show)
            clear_b = ui.Button("Empty menu", on_click=clear, variant="light")
    return {"status": status, "log": log, "show": show_b, "clear": clear_b}


def main() -> None:
    app = ui.AsyncApplication(
        title="Tray icon", width=460, height=340, profile="custom", native_allow_list=ROUTES
    )
    build(app)
    asyncio.run(app.run())


if __name__ == "__main__":
    main()
