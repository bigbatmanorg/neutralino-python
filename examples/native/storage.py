"""The runtime's key-value storage (``storage.*``).

Run: uv run python examples/native/storage.py

A small key-value editor: Set stores the text under a key
(``storage.setData``), Get reads it back (``storage.getData``), Keys lists every
key (``storage.getKeys``) and Remove deletes one (``storage.removeData``). Keys
are limited to letters, digits, ``_`` and ``-`` (1 to 50 characters) before any
call is made. The values live in the application's storage directory, per
application, and persist across runs.

``ROUTES`` is the exact native allow list this example needs.
"""

from __future__ import annotations

import asyncio
import re
from pathlib import Path

from neutralino import NativeError, ui

ROUTES = ["storage.setData", "storage.getData", "storage.getKeys", "storage.removeData"]
KEY = re.compile(r"[A-Za-z0-9_-]{1,50}")


def text(comp: ui.TextInput) -> str:
    """The committed value of an input as a string (``""`` when unset)."""
    value = comp.value
    return value if isinstance(value, str) else ""


def build(
    app: ui.AsyncApplication, root: Path | None = None, route: str = "/"
) -> dict[str, ui.Component]:
    with app.page(route), ui.Stack(gap="xs"):
        ui.Title("Storage", order=3)
        key = ui.TextInput(label="Key", value="greeting")
        data = ui.TextInput(label="Value", value="hello")
        status = ui.Text("ready")
        keys = ui.Code("", block=True)

        def valid_key() -> str | None:
            if KEY.fullmatch(text(key)):
                return text(key)
            status.update(text="invalid key: use 1-50 letters, digits, _ or -")
            return None

        async def put(ev: ui.Event) -> None:
            if (k := valid_key()) is None:
                return
            try:
                await app.native.storage.set_data(k, text(data))
            except NativeError as err:
                status.update(text=f"set failed: {err.code}")
                return
            status.update(text=f"stored {k}")

        async def get(ev: ui.Event) -> None:
            if (k := valid_key()) is None:
                return
            try:
                value = await app.native.storage.get_data(k)
            except NativeError as err:
                status.update(text=f"get failed: {err.code}")
                return
            status.update(text=f"{k} = {value}")

        async def list_keys(ev: ui.Event) -> None:
            try:
                found = await app.native.storage.get_keys()
            except NativeError as err:
                status.update(text=f"keys failed: {err.code}")
                return
            keys.update(text="\n".join(sorted(found)))
            status.update(text=f"{len(found)} keys")

        async def remove(ev: ui.Event) -> None:
            if (k := valid_key()) is None:
                return
            try:
                await app.native.storage.remove_data(k)
            except NativeError as err:
                status.update(text=f"remove failed: {err.code}")
                return
            status.update(text=f"removed {k}")

        with ui.Group(gap="xs"):
            set_b = ui.Button("Set", on_click=put)
            get_b = ui.Button("Get", on_click=get, variant="light")
            keys_b = ui.Button("Keys", on_click=list_keys, variant="light")
            remove_b = ui.Button("Remove", on_click=remove, color="red", variant="outline")
    return {
        "key": key, "data": data, "status": status, "keys": keys, "set": set_b, "get": get_b,
        "list": keys_b, "remove": remove_b,
    }  # fmt: skip


def main() -> None:
    app = ui.AsyncApplication(
        title="Storage", width=520, height=460, profile="custom", native_allow_list=ROUTES
    )
    build(app)
    asyncio.run(app.run())


if __name__ == "__main__":
    main()
