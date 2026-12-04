"""Standard folders of the system (``os.getPath``).

Run: uv run python examples/native/paths.py

Lists every name ``os.getPath`` accepts with the folder the runtime answers.
Guidance for your own application: keep settings in ``config``, caches in
``cache``, state and databases in ``data``, scratch files in ``temp`` and
documents the user creates in ``documents`` (with the user's consent), always in
a sub-folder named after your application. The SDK's own helper
``app.paths`` does this per application id.

``ROUTES`` is the exact native allow list this example needs.
"""

from __future__ import annotations

import asyncio
from pathlib import Path

from neutralino import NativeError, ui

ROUTES = ["os.getPath"]
NAMES = [
    "config",
    "data",
    "cache",
    "documents",
    "pictures",
    "music",
    "video",
    "downloads",
    "savedGames1",
    "savedGames2",
    "temp",
]
GUIDE = {
    "config": "settings",
    "data": "state and databases",
    "cache": "files you can rebuild",
    "temp": "scratch files",
    "documents": "files the user creates",
}


def build(
    app: ui.AsyncApplication, root: Path | None = None, route: str = "/"
) -> dict[str, ui.Component]:
    with app.page(route), ui.Stack(gap="xs"):
        ui.Title("Standard paths", order=3)
        status = ui.Text("ready")
        table = ui.Table(data={"head": ["Name", "Path", "Use it for"], "body": []})

        async def load(ev: ui.Event) -> None:
            rows: list[list[str]] = []
            for name in NAMES:
                try:
                    path = await app.native.os.get_path(name)
                except NativeError as err:
                    path = f"({err.code})"
                rows.append([name, path, GUIDE.get(name, "")])
            table.update(data={"head": ["Name", "Path", "Use it for"], "body": rows})
            status.update(text=f"{len(rows)} names")

        load_b = ui.Button("Show paths", on_click=load)
    return {"status": status, "table": table, "load": load_b}


def main() -> None:
    app = ui.AsyncApplication(
        title="Standard paths", width=720, height=520, profile="custom", native_allow_list=ROUTES
    )
    build(app)
    asyncio.run(app.run())


if __name__ == "__main__":
    main()
