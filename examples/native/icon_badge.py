"""The window icon and a badge count (``window.setIcon``, ``window.setBadge``).

Run: uv run python examples/native/icon_badge.py

"Set icon" generates a small PNG in Python (a coloured square with a letter
bar, chosen with the colour menu), copies it into the runtime's private
instance directory and sets it as the window icon (``Window.set_icon``, which
ends in ``window.setIcon``). "Set badge" sets a count on the application icon
(``window.setBadge``; 0 clears it). Support differs by platform: the badge is
a dock or taskbar feature of macOS and Windows and of some Linux desktops;
where it is unsupported the runtime accepts the call and nothing shows. A
window manager reads the icon; a bare X server shows none.

``ROUTES`` is the exact native allow list this example needs.
"""

from __future__ import annotations

import asyncio
import struct
import tempfile
import zlib
from pathlib import Path
from typing import Any

from neutralino import NativeError, ValidationError, ui

ROUTES = ["window.setIcon", "window.setBadge"]
COLORS = {"Blue": (59, 130, 246), "Green": (34, 197, 94), "Red": (239, 68, 68)}


def icon_png(path: Path, rgb: tuple[int, int, int], size: int = 64) -> Path:
    """A ``size`` x ``size`` PNG: a square of ``rgb`` with a white bar (8-bit RGBA)."""

    def chunk(kind: bytes, data: bytes) -> bytes:
        body = kind + data
        return struct.pack(">I", len(data)) + body + struct.pack(">I", zlib.crc32(body))

    rows = bytearray()
    for y in range(size):
        rows += b"\x00"
        for _x in range(size):
            bar = size // 2 - size // 8 <= y < size // 2 + size // 8
            rows += bytes((255, 255, 255, 255) if bar else (*rgb, 255))
    path.write_bytes(
        b"\x89PNG\r\n\x1a\n"
        + chunk(b"IHDR", struct.pack(">IIBBBBB", size, size, 8, 6, 0, 0, 0))
        + chunk(b"IDAT", zlib.compress(bytes(rows)))
        + chunk(b"IEND", b"")
    )
    return path


def build(
    app: ui.AsyncApplication, root: Path | None = None, route: str = "/"
) -> dict[str, ui.Component]:
    root = root or Path(tempfile.mkdtemp(prefix="neutralino-icon-badge-"))
    root.mkdir(parents=True, exist_ok=True)

    with app.page(route), ui.Stack(gap="xs"):
        ui.Title("Icon and badge", order=3)
        color = ui.Select(label="Icon colour", data=list(COLORS), value="Blue")
        count = ui.NumberInput(label="Badge count", value=3, min=0, max=999)
        status = ui.Text("ready")

        async def set_icon(ev: ui.Event) -> None:
            name = color.value if isinstance(color.value, str) and color.value in COLORS else "Blue"
            png = icon_png(root / f"icon-{name.lower()}.png", COLORS[name])
            try:
                await app.main_window.set_icon(png)
            except (NativeError, ValidationError) as err:
                status.update(text=f"icon failed: {getattr(err, 'code', 'INVALID')}")
                return
            status.update(text=f"icon set ({name.lower()})")

        async def set_badge(ev: ui.Event) -> None:
            value: Any = count.value
            n = int(value) if isinstance(value, (int, float)) and not isinstance(value, bool) else 0
            try:
                await app.native.window.set_badge(max(0, min(999, n)))
            except NativeError as err:
                status.update(text=f"badge failed: {err.code}")
                return
            status.update(text=f"badge set to {max(0, min(999, n))}")

        with ui.Group(gap="xs"):
            icon_b = ui.Button("Set icon", on_click=set_icon)
            badge_b = ui.Button("Set badge", on_click=set_badge, variant="light")
    return {"color": color, "count": count, "status": status, "icon": icon_b, "badge": badge_b}


def main() -> None:
    app = ui.AsyncApplication(
        title="Icon and badge", width=420, height=320, profile="custom", native_allow_list=ROUTES
    )
    build(app)
    asyncio.run(app.run())


if __name__ == "__main__":
    main()
