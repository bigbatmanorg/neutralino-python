"""The effective runtime configuration (``app.getConfig``), read only.

Run: uv run python examples/native/config.py

Shows the configuration the running runtime was started with, as sorted JSON.
Values of keys that look like secrets (``token``, ``secret``, ``password``,
``key``) are replaced by ``***``. The page also checks the permissions the
application really got: the runtime's ``nativeAllowList`` against this
example's ``ROUTES`` (plus the SDK minimum). An application started by this SDK
builds its configuration in memory, so there is no ``neutralino.config.json``
to compare with; the allow-list check is the comparison that matters here.

``ROUTES`` is the exact native allow list this example needs.
"""

from __future__ import annotations

import asyncio
import json
from pathlib import Path

from neutralino import NativeError, ui
from neutralino.config import SDK_NATIVE_ALLOW_LIST
from neutralino.types import JSONValue

ROUTES = ["app.getConfig"]
SECRET_PARTS = ("token", "secret", "password", "key")


def redact(value: JSONValue, key: str = "") -> JSONValue:
    """Copy of ``value`` with secret-looking entries masked."""
    if any(p in key.lower() for p in SECRET_PARTS):
        return "***"
    if isinstance(value, dict):
        return {k: redact(v, k) for k, v in value.items()}
    if isinstance(value, list):
        return [redact(v, key) for v in value]
    return value


def build(
    app: ui.AsyncApplication, root: Path | None = None, route: str = "/"
) -> dict[str, ui.Component]:
    with app.page(route), ui.Stack(gap="xs"):
        ui.Title("Runtime configuration", order=3)
        status = ui.Text("ready")
        shown = ui.Code("", block=True)

        async def load(ev: ui.Event) -> None:
            try:
                cfg = await app.native.app.get_config()
            except NativeError as err:
                status.update(text=f"get_config failed: {err.code}")
                return
            allowed = cfg.get("nativeAllowList")
            wanted = sorted({*ROUTES, *SDK_NATIVE_ALLOW_LIST})
            same = isinstance(allowed, list) and sorted(str(r) for r in allowed) == wanted
            shown.update(text=json.dumps(redact(cfg), indent=2, sort_keys=True))
            status.update(text=f"{len(cfg)} keys, native allow list as expected: {same}")

        load_b = ui.Button("Read configuration", on_click=load)
    return {"status": status, "shown": shown, "load": load_b}


def main() -> None:
    app = ui.AsyncApplication(
        title="Runtime configuration",
        width=560,
        height=600,
        profile="custom",
        native_allow_list=ROUTES,
    )
    build(app)
    asyncio.run(app.run())


if __name__ == "__main__":
    main()
