"""Live config reload: a JSON file is validated and pushed to the page, a broken one is ignored.

Run: uv run python examples/patterns/live_config_reload.py

``Config.start`` watches the directory of the config file with the runtime's
file watcher (``filesystem.createWatcher``, ``watchFile`` events) and reloads
whenever that file changes. ``validate`` is strict: only known keys, the right
types and ranges. A valid file replaces the config held in a ``ui.State`` (and
the page follows); an invalid or unreadable one leaves the last good config in
place and shows the reason in an alert instead of crashing. The buttons write
sample files through the same native filesystem API, as an editor would.
"""

from __future__ import annotations

import json
import tempfile
from pathlib import Path
from typing import Any, cast

from neutralino import NativeError, ui
from neutralino.events import Event

ROUTES = [
    "filesystem.createWatcher",
    "filesystem.removeWatcher",
    "filesystem.readFile",
    "filesystem.writeFile",
]
DEFAULTS: dict[str, Any] = {"title": "Dashboard", "refresh_seconds": 30, "accent": "blue"}
ACCENTS = ("blue", "teal", "grape", "orange")


def validate(raw: str) -> dict[str, Any]:
    """The config in ``raw`` or ``ValueError`` saying what is wrong (never a crash)."""
    try:
        data: Any = json.loads(raw)
    except ValueError as err:
        raise ValueError(f"not valid JSON ({err})") from None
    if not isinstance(data, dict):
        raise ValueError("the top level must be an object")
    given = cast("dict[str, Any]", data)
    unknown = sorted(set(given) - set(DEFAULTS))
    if unknown:
        raise ValueError(f"unknown keys: {', '.join(unknown)}")
    cfg: dict[str, Any] = {**DEFAULTS, **given}
    if not isinstance(cfg["title"], str) or not 1 <= len(cfg["title"]) <= 60:
        raise ValueError("title must be text of 1 to 60 characters")
    refresh = cfg["refresh_seconds"]
    if not isinstance(refresh, int) or isinstance(refresh, bool) or not 1 <= refresh <= 3600:
        raise ValueError("refresh_seconds must be a whole number from 1 to 3600")
    if cfg["accent"] not in ACCENTS:
        raise ValueError(f"accent must be one of {', '.join(ACCENTS)}")
    return cfg


class Config:
    """The config file, its watcher and the last good value."""

    def __init__(self, app: ui.AsyncApplication, path: Path) -> None:
        self.app = app
        self.path = path
        self.state: ui.State[dict[str, Any]] = ui.State(dict(DEFAULTS))
        self.error: ui.State[str] = ui.State("")
        self.watcher: int | None = None
        self.loads = 0

    async def reload(self) -> None:
        self.loads += 1
        try:
            raw = await self.app.native.filesystem.read_file(self.path)
        except NativeError as err:
            self.error.set(f"cannot read {self.path.name}: {err.code}")
            return
        try:
            self.state.set(validate(raw))
        except ValueError as err:
            self.error.set(f"{self.path.name}: {err}; keeping the last good config")
        else:
            self.error.set("")

    async def _on_event(self, event: Event) -> None:
        d = event.data
        if isinstance(d, dict) and self.path.name in (d.get("filename"), d.get("oldFilename")):  # pyright: ignore[reportUnknownMemberType]
            await self.reload()

    async def start(self) -> None:
        """Call after the application started: first load, then watch the directory."""
        self.app.native.events.on("watchFile", self._on_event)
        self.watcher = await self.app.native.filesystem.create_watcher(self.path.parent)
        if self.path.exists():
            await self.reload()

    async def stop(self) -> None:
        self.app.native.events.off("watchFile", self._on_event)
        if self.watcher is not None:
            await self.app.native.filesystem.remove_watcher(self.watcher)
            self.watcher = None


def build(app: ui.AsyncApplication, root: Path | None = None) -> dict[str, Any]:
    root = root or Path(tempfile.mkdtemp(prefix="neutralino-config-"))
    config = Config(app, root / "config.json")

    async def write(text: str) -> None:
        await app.native.filesystem.write_file(config.path, text)

    async def write_valid(ev: ui.Event) -> None:
        n = config.loads + 1
        await write(
            json.dumps({"title": f"Dashboard {n}", "refresh_seconds": 5 * n, "accent": "teal"})
        )

    async def write_broken(ev: ui.Event) -> None:
        await write('{"title": "half written", ')

    async def write_invalid(ev: ui.Event) -> None:
        await write(json.dumps({"title": "x", "refresh_seconds": 0}))

    with app.page("/"), ui.Stack(gap="sm"):
        ui.Text(f"Editing {config.path}", size="xs", dimmed=True)
        title = ui.Title(order=3)
        details = ui.Text()
        alert = ui.Alert(text="", title="Config problem", color="red", visible=False)
        with ui.Group(gap="xs"):
            valid = ui.Button("Save valid config", on_click=write_valid)
            broken = ui.Button("Save broken JSON", on_click=write_broken, variant="light")
            invalid = ui.Button("Save invalid values", on_click=write_invalid, variant="light")
        config.state.bind(title, "text", lambda c: c["title"])
        config.state.bind(
            details,
            "text",
            lambda c: f"refresh every {c['refresh_seconds']} s, accent {c['accent']}",
        )
        config.state.bind(title, "c", lambda c: c["accent"])
        config.error.bind(alert, "text")
        config.error.bind(alert, "visible", bool)
    return {
        "config": config, "title": title, "details": details, "alert": alert,
        "valid": valid, "broken": broken, "invalid": invalid,
    }  # fmt: skip


async def main() -> None:
    app = ui.AsyncApplication(
        title="Live config", width=560, height=320, profile="custom", native_allow_list=ROUTES
    )
    c = build(app)
    await app.start()
    await c["config"].start()
    try:
        await app.run()
    finally:
        await c["config"].stop()


if __name__ == "__main__":
    import asyncio

    asyncio.run(main())
