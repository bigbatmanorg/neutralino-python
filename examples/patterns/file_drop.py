"""Dropping files on the window: paths checked in Python, in-page drops limited by a Dropzone.

Run: uv run python examples/patterns/file_drop.py

Two kinds of drop, two safe ways:

* Dropped from the desktop onto the window, the runtime emits ``filesDropped``
  with the *paths*. ``check_path`` decides what each one is without ever opening
  it: it must be an absolute path without ``..``, exist, be a regular file (no
  directories, no symbolic links), have an allowed extension and be at most
  ``MAX_BYTES``. Only the name and size are shown, so a huge file costs nothing
  and no file content travels over the RPC bridge.
* Files chosen or dropped inside the page go through ``ui.Dropzone``: its
  ``accept``, ``max_size`` and ``max_files`` are enforced before Python hears
  about them, and the ``drop`` event lists what was accepted and why the rest
  was rejected.

Native drops need ``Drops.start`` after the application started.
"""

from __future__ import annotations

import os
import stat
from pathlib import Path
from typing import Any, cast

from neutralino import ui
from neutralino.events import Event

ROUTES: list[str] = []  # nothing native is called: the event arrives on its own
ALLOWED = (".txt", ".csv", ".md", ".json", ".png")
MAX_BYTES = 64 * 1024 * 1024
PAGE_MAX_BYTES = 1024 * 1024


def check_path(raw: object) -> tuple[Path | None, str]:
    """``(path, "")`` for a file worth listing, else ``(None, reason)``. Never reads the file."""
    if not isinstance(raw, str) or not raw or "\0" in raw:
        return None, "not a path"
    path = Path(raw)
    if not path.is_absolute() or ".." in path.parts:
        return None, "not a plain absolute path"
    try:
        info = os.lstat(path)
    except OSError:
        return None, "not found"
    if stat.S_ISLNK(info.st_mode):
        return None, "symbolic link"
    if not stat.S_ISREG(info.st_mode):
        return None, "not a regular file"
    if path.suffix.lower() not in ALLOWED:
        return None, f"type {path.suffix or '(none)'} not allowed"
    if info.st_size > MAX_BYTES:
        return None, f"too large (over {MAX_BYTES >> 20} MiB)"
    return path, ""


def describe(raw: object) -> str:
    path, why = check_path(raw)
    if path is None:
        return f"rejected {Path(str(raw)).name or repr(raw)}: {why}"
    return f"accepted {path.name} ({path.stat().st_size} bytes)"


class Drops:
    """Listens for the runtime's ``filesDropped`` and keeps the list shown in the page."""

    def __init__(self, app: ui.AsyncApplication) -> None:
        self.app = app
        self.lines: ui.State[list[str]] = ui.State([])

    async def _on_drop(self, event: Event) -> None:
        data: Any = event.data
        paths: list[Any] = cast("list[Any]", data) if isinstance(data, list) else []
        self.lines.set([describe(p) for p in paths[:50]])

    def start(self) -> None:
        self.app.native.events.on("filesDropped", self._on_drop)

    def stop(self) -> None:
        self.app.native.events.off("filesDropped", self._on_drop)


def build(app: ui.AsyncApplication) -> dict[str, Any]:
    drops = Drops(app)
    in_page: ui.State[list[str]] = ui.State([])

    def dropped(ev: ui.DropEvent) -> None:
        in_page.set(
            [f"accepted {f.name} ({f.size} bytes)" for f in ev.files]
            + [f"rejected {f.name}: {', '.join(f.reasons)}" for f in ev.rejected]
        )

    with app.page("/"), ui.Stack(gap="sm"):
        ui.Title("File drop", order=3)
        ui.Text("Drop files from your desktop onto this window.", dimmed=True)
        native_list = ui.Code("", block=True)
        zone = ui.Dropzone(
            accept=[".txt", ".csv"], max_size=PAGE_MAX_BYTES, max_files=3, on_drop=dropped
        )
        with zone:
            ui.Text("Or drop .txt / .csv files here (1 MiB each, at most 3)")
        page_list = ui.Code("", block=True)
        drops.lines.bind(native_list, "text", lambda lines: "\n".join(lines) or "nothing dropped")
        in_page.bind(page_list, "text", lambda lines: "\n".join(lines) or "nothing chosen")
    return {"drops": drops, "native_list": native_list, "zone": zone, "page_list": page_list}


async def main() -> None:
    app = ui.AsyncApplication(
        title="File drop", width=560, height=420, profile="custom", native_allow_list=ROUTES
    )
    c = build(app)
    await app.start()
    c["drops"].start()
    try:
        await app.run()
    finally:
        c["drops"].stop()


if __name__ == "__main__":
    import asyncio

    asyncio.run(main())
