"""Serve a folder from the runtime's web server (``server.*``).

Run: uv run python examples/native/server_mount.py

Creates a sandbox directory with a small SVG image, mounts it at a virtual path
(``server.mount``), shows the image from that path in the page, lists the mounts
(``server.getMounts``) and unmounts it (``server.unmount``). The directory to
mount is fixed to the sandbox; the virtual path is validated (``/`` followed by
letters, digits, ``_`` or ``-``). While mounted, anything in that directory can
be fetched from the runtime's local web server by any local process that finds
the port (ADR-016), so mount only what you mean to publish.

``ROUTES`` is the exact native allow list this example needs.
"""

from __future__ import annotations

import asyncio
import re
import tempfile
from pathlib import Path

from neutralino import NativeError, ui

ROUTES = ["server.mount", "server.unmount", "server.getMounts"]
MOUNT = "/example-files"
VIRTUAL = re.compile(r"/[A-Za-z0-9_-]{1,40}")
SVG = (
    '<svg xmlns="http://www.w3.org/2000/svg" width="64" height="64">'
    '<rect width="64" height="64" fill="#3b82f6"/></svg>'
)


def build(
    app: ui.AsyncApplication, root: Path | None = None, route: str = "/"
) -> dict[str, ui.Component]:
    root = root or Path(tempfile.mkdtemp(prefix="neutralino-server-mount-"))
    root.mkdir(parents=True, exist_ok=True)
    (root / "pic.svg").write_text(SVG)

    with app.page(route), ui.Stack(gap="xs"):
        ui.Title("Server mount", order=3)
        ui.Text(f"Sandbox: {root}", size="xs", dimmed=True)
        virtual = ui.TextInput(label="Virtual path", value=MOUNT)
        status = ui.Text("ready")
        mounts = ui.Code("", block=True)
        pic = ui.Image(alt="mounted image", w=64, h=64)

        def path() -> str | None:
            value = virtual.value
            if isinstance(value, str) and VIRTUAL.fullmatch(value):
                return value
            status.update(text="invalid virtual path: use / and 1-40 letters, digits, _ or -")
            return None

        async def mount(ev: ui.Event) -> None:
            if (p := path()) is None:
                return
            try:
                await app.native.server.mount(p, root)
            except NativeError as err:
                status.update(text=f"mount failed: {err.code}")
                return
            pic.update(src=f"{p}/pic.svg")
            status.update(text=f"mounted at {p}")

        async def unmount(ev: ui.Event) -> None:
            if (p := path()) is None:
                return
            try:
                await app.native.server.unmount(p)
            except NativeError as err:
                status.update(text=f"unmount failed: {err.code}")
                return
            pic.update(src=None)
            status.update(text=f"unmounted {p}")

        async def listing(ev: ui.Event) -> None:
            try:
                found = await app.native.server.get_mounts()
            except NativeError as err:
                status.update(text=f"list failed: {err.code}")
                return
            mounts.update(text="\n".join(f"{k} -> {v}" for k, v in sorted(found.items())))
            status.update(text=f"{len(found)} mounts")

        with ui.Group(gap="xs"):
            mount_b = ui.Button("Mount", on_click=mount)
            unmount_b = ui.Button("Unmount", on_click=unmount, variant="light")
            list_b = ui.Button("List mounts", on_click=listing, variant="light")
    return {
        "virtual": virtual, "status": status, "mounts": mounts, "pic": pic, "mount": mount_b,
        "unmount": unmount_b, "list": list_b,
    }  # fmt: skip


def main() -> None:
    app = ui.AsyncApplication(
        title="Server mount", width=520, height=460, profile="custom", native_allow_list=ROUTES
    )
    build(app)
    asyncio.run(app.run())


if __name__ == "__main__":
    main()
