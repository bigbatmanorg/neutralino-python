"""Persistence: one settings object, saved to an atomic JSON file and to
Neutralino storage, restored on load.

Run: uv run python examples/patterns/persistence.py

* ``State.persist(app.settings, "prefs")`` loads the value under ``prefs`` from
  the app's settings file (atomic JSON in ``app.paths.config_dir``) and writes
  every change back. ``decode`` validates what was read; a damaged or foreign
  value is ignored and the defaults stay.
* The same value is mirrored to Neutralino storage (``app.storage.set_data``)
  and used by ``restore`` when the file is missing, for example after the
  config directory was cleaned.
* Browser ``localStorage`` is not authoritative: a page may be served from a
  different origin or profile, and the user can clear it. Treat it as a cache
  at best; Python owns the data.
"""

from __future__ import annotations

import asyncio
import json
import logging
from typing import Any, cast

from neutralino import NativeError, ui

log = logging.getLogger(__name__)
DEFAULTS: dict[str, Any] = {"theme": "light", "volume": 5}
THEMES = ("light", "dark")
KEY = "prefs"
STORAGE_METHODS = ["storage.setData", "storage.getData"]  # the ui allow list is explicit


def decode(raw: Any) -> dict[str, Any]:
    """Validate a stored value (raise to ignore it)."""
    if not isinstance(raw, dict):
        raise ValueError("prefs must be an object")
    stored = cast("dict[str, Any]", raw)
    theme, volume = stored.get("theme"), stored.get("volume")
    if theme not in THEMES or not isinstance(volume, int) or isinstance(volume, bool):
        raise ValueError("invalid prefs")
    return {"theme": theme, "volume": max(0, min(10, volume))}


async def restore(app: ui.AsyncApplication, prefs: ui.State[dict[str, Any]]) -> str:
    """Load from the settings file (already done by ``persist``) or, when it
    had no ``prefs``, from Neutralino storage. Returns the source used."""
    if KEY in app.settings:
        try:
            decode(app.settings.get(KEY))
            return "file"
        except ValueError:
            pass  # present but unusable: fall through to storage
    try:
        raw = await app.storage.get_data(KEY)
    except NativeError:  # NE_ST_NOSTKEX: nothing stored yet
        return "defaults"
    try:
        prefs.set(decode(json.loads(raw)))
    except ValueError:  # includes JSONDecodeError
        return "defaults"
    return "storage"


def build(app: ui.AsyncApplication) -> ui.State[dict[str, Any]]:
    prefs: ui.State[dict[str, Any]] = ui.State(dict(DEFAULTS))
    prefs.persist(app.settings, KEY, decode=decode)
    pending: set[asyncio.Task[None]] = set()

    def mirror(value: dict[str, Any]) -> None:
        async def save() -> None:
            try:
                await app.storage.set_data(KEY, json.dumps(value))
            except Exception as err:  # the runtime may be stopping
                log.warning("storage mirror failed: %s", err)

        t = asyncio.ensure_future(save())
        pending.add(t)
        t.add_done_callback(pending.discard)

    prefs.subscribe(mirror)

    with app.page("/"), ui.Stack(gap="sm"):
        ui.Title("Persistence", order=3)

        def set_theme(ev: ui.ChangeEvent[str]) -> None:
            prefs.set({**prefs.value, "theme": ev.value})

        def set_volume(ev: ui.ChangeEvent[float]) -> None:
            prefs.set({**prefs.value, "volume": int(ev.value or 0)})

        ui.SegmentedControl(data=list(THEMES), value=prefs.value["theme"], on_change=set_theme)
        ui.Slider(min=0, max=10, value=prefs.value["volume"], on_change=set_volume)
        summary = ui.Text()
        prefs.bind(summary, "text", lambda p: f"{p['theme']} / volume {p['volume']}")
    return prefs


async def main() -> None:
    app = ui.AsyncApplication(
        title="Persistence",
        width=420,
        height=300,
        app_id="neutralino_persistence_demo",  # keys paths.config_dir and the runtime's storage
        native_allow_list=STORAGE_METHODS,
    )
    prefs = build(app)
    await app.start()
    print("restored from", await restore(app, prefs))
    await app.run()


if __name__ == "__main__":
    asyncio.run(main())
