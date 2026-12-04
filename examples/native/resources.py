"""Bundled resources through the runtime (``resources.*``).

Run: uv run python examples/native/resources.py

Lists the files the runtime serves as application resources
(``resources.getFiles``), shows the head of a text resource
(``resources.readFile``) and the stats of one (``resources.getStats``), and
extracts a resource into a sandbox directory the example creates
(``resources.extractFile``). For an application started by this SDK the
runtime reads the staged page directory, and ``getFiles`` lists it with paths
the other routes do not accept: reading, stats and extraction then fail with a
native error that the page shows with a hint. The routes work on a packaged
application, where the resources come from ``resources.neu``
(``tests/integration/test_resources_bundle_native.py`` runs them against a real
bundle). If the runtime reports no resources the page says so.

``ROUTES`` is the exact native allow list this example needs.
"""

from __future__ import annotations

import asyncio
import tempfile
from pathlib import Path

from neutralino import NativeError, ui

ROUTES = [
    "resources.getFiles",
    "resources.readFile",
    "resources.getStats",
    "resources.extractFile",
]
HEAD = 200
HINT = " (the runtime reads resources.neu: run a packaged application to see its resources)"


def build(
    app: ui.AsyncApplication, root: Path | None = None, route: str = "/"
) -> dict[str, ui.Component]:
    root = root or Path(tempfile.mkdtemp(prefix="neutralino-resources-"))
    files: list[str] = []

    with app.page(route), ui.Stack(gap="xs"):
        ui.Title("Resources", order=3)
        ui.Text(f"Extract into: {root}", size="xs", dimmed=True)
        name = ui.TextInput(label="Resource", value="/index.html")
        status = ui.Text("ready")
        out = ui.Code("", block=True)

        def resource() -> str:
            value = name.value
            return value if isinstance(value, str) and value else "/index.html"

        async def listing(ev: ui.Event) -> None:
            try:
                # the runtime lists in directory order; show top-level files first
                listed = await app.native.resources_api.get_files()
                files[:] = sorted(listed, key=lambda p: (p.count("/"), p))
            except NativeError as err:
                status.update(text=f"list failed: {err.code}")
                return
            out.update(text="\n".join(files[:30]))
            status.update(text=f"{len(files)} resources" if files else "no resources reported")

        async def head(ev: ui.Event) -> None:
            try:
                text = await app.native.resources_api.read_file(resource())
            except NativeError as err:
                status.update(text=f"read failed: {err.code}{HINT}")
                return
            out.update(text=text[:HEAD])
            status.update(text=f"read {len(text)} chars of {resource()}")

        async def stats(ev: ui.Event) -> None:
            try:
                s = await app.native.resources_api.get_stats(resource())
            except NativeError as err:
                status.update(text=f"stats failed: {err.code}{HINT}")
                return
            status.update(text=f"{resource()}: {s['size']} bytes, file: {s['isFile']}")

        async def extract(ev: ui.Event) -> None:
            target = root / Path(resource()).name
            try:
                await app.native.resources_api.extract_file(resource(), target)
            except NativeError as err:
                status.update(text=f"extract failed: {err.code}{HINT}")
                return
            status.update(text=f"extracted to {target.name}: {target.stat().st_size} bytes")

        with ui.Group(gap="xs"):
            list_b = ui.Button("List", on_click=listing)
            head_b = ui.Button("Read head", on_click=head, variant="light")
            stats_b = ui.Button("Stats", on_click=stats, variant="light")
            extract_b = ui.Button("Extract", on_click=extract, variant="light")
    return {
        "name": name, "status": status, "out": out, "list": list_b, "head": head_b,
        "stats": stats_b, "extract": extract_b,
    }  # fmt: skip


def main() -> None:
    app = ui.AsyncApplication(
        title="Resources", width=560, height=520, profile="custom", native_allow_list=ROUTES
    )
    build(app)
    asyncio.run(app.run())


if __name__ == "__main__":
    main()
