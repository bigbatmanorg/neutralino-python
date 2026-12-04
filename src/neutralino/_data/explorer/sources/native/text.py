"""Clipboard text and HTML (``clipboard.*``).

Run: uv run python examples/native/text.py

"Write text" and "Write HTML" put the typed text on the system clipboard
(``clipboard.writeText`` / ``clipboard.writeHTML``, the HTML variant wraps it in
``<b>``), "Read text" and "Read HTML" read it back, "Format" shows what the
clipboard holds (``clipboard.getFormat``: ``text``, ``image`` or ``unknown``) and
"Clear" empties it (``clipboard.clear``) after a confirmation. The clipboard is
shared with every other program, so writing is off until "Allow overwriting my
clipboard" is switched on.

``ROUTES`` is the exact native allow list this example needs.
"""

from __future__ import annotations

import asyncio
import html
from pathlib import Path

from neutralino import NativeError, ui

ROUTES = [
    "clipboard.writeText",
    "clipboard.writeHTML",
    "clipboard.readText",
    "clipboard.readHTML",
    "clipboard.getFormat",
    "clipboard.clear",
]


def build(
    app: ui.AsyncApplication, root: Path | None = None, route: str = "/"
) -> dict[str, ui.Component]:
    with app.page(route), ui.Stack(gap="xs"):
        ui.Title("Clipboard text", order=3)
        data = ui.TextInput(label="Text", value="héllo clipboard")
        allow = ui.Switch(label="Allow overwriting my clipboard", checked=False)
        status = ui.Text("ready")
        out = ui.Code("", block=True)

        def text() -> str:
            value = data.value
            return value if isinstance(value, str) else ""

        def allowed() -> bool:
            if allow.checked is True:
                return True
            status.update(text="writing is off: switch on 'Allow overwriting my clipboard'")
            return False

        async def write_text(ev: ui.Event) -> None:
            if not allowed():
                return
            try:
                await app.native.clipboard.write_text(text())
            except NativeError as err:
                status.update(text=f"write failed: {err.code}")
                return
            status.update(text="text written")

        async def write_html(ev: ui.Event) -> None:
            if not allowed():
                return
            try:
                await app.native.clipboard.write_html(f"<b>{html.escape(text())}</b>")
            except NativeError as err:
                status.update(text=f"write failed: {err.code}")
                return
            status.update(text="html written")

        async def read_text(ev: ui.Event) -> None:
            try:
                out.update(text=await app.native.clipboard.read_text())
            except NativeError as err:
                status.update(text=f"read failed: {err.code}")
                return
            status.update(text="text read")

        async def read_html(ev: ui.Event) -> None:
            try:
                out.update(text=await app.native.clipboard.read_html())
            except NativeError as err:
                status.update(text=f"read failed: {err.code}")
                return
            status.update(text="html read")

        async def fmt(ev: ui.Event) -> None:
            try:
                status.update(text=f"format: {await app.native.clipboard.get_format()}")
            except NativeError as err:
                status.update(text=f"format failed: {err.code}")

        async def clear(ev: ui.Event) -> None:
            if not allowed():
                return
            if not await app.main_window.confirm(
                "Clear clipboard", "Empty the system clipboard?", confirm_label="Clear"
            ):
                status.update(text="clear cancelled")
                return
            try:
                await app.native.clipboard.clear()
            except NativeError as err:
                status.update(text=f"clear failed: {err.code}")
                return
            status.update(text="clipboard cleared")

        with ui.Group(gap="xs"):
            wt = ui.Button("Write text", on_click=write_text)
            wh = ui.Button("Write HTML", on_click=write_html, variant="light")
            rt = ui.Button("Read text", on_click=read_text, variant="light")
            rh = ui.Button("Read HTML", on_click=read_html, variant="light")
            fm = ui.Button("Format", on_click=fmt, variant="default")
            cl = ui.Button("Clear", on_click=clear, color="red", variant="outline")
    return {
        "data": data, "allow": allow, "status": status, "out": out, "write_text": wt,
        "write_html": wh, "read_text": rt, "read_html": rh, "format": fm, "clear": cl,
    }  # fmt: skip


def main() -> None:
    app = ui.AsyncApplication(
        title="Clipboard text", width=560, height=480, profile="custom", native_allow_list=ROUTES
    )
    build(app)
    asyncio.run(app.run())


if __name__ == "__main__":
    main()
