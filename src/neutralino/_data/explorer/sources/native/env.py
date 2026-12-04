"""Environment variables of the runtime process (``os.getEnvs``, ``os.getEnv``, ``os.setEnv``).

Run: uv run python examples/native/env.py

"List" shows the runtime's environment filtered by the text in "Filter";
the values of names that look like secrets (``KEY``, ``TOKEN``, ``SECRET``,
``PASSWORD``) are shown as ``***``. "Get" looks one variable up and "Set" sets
one, but only for names that start with ``NEU_EXAMPLE_`` and only in the
runtime process (nothing is written to the shell or to disk), so the example
cannot change ``PATH`` or similar by accident.

``ROUTES`` is the exact native allow list this example needs.
"""

from __future__ import annotations

import asyncio
from pathlib import Path

from neutralino import NativeError, ui

ROUTES = ["os.getEnvs", "os.getEnv", "os.setEnv"]
SECRET_PARTS = ("KEY", "TOKEN", "SECRET", "PASSWORD")
SETTABLE_PREFIX = "NEU_EXAMPLE_"


def masked(name: str, value: str) -> str:
    """``value``, or ``***`` for a name that looks like a secret."""
    return "***" if any(p in name.upper() for p in SECRET_PARTS) else value


def text(comp: ui.TextInput) -> str:
    """The committed value of an input as a string (``""`` when unset)."""
    value = comp.value
    return value if isinstance(value, str) else ""


def build(
    app: ui.AsyncApplication, root: Path | None = None, route: str = "/"
) -> dict[str, ui.Component]:
    with app.page(route), ui.Stack(gap="xs"):
        ui.Title("Environment", order=3)
        filter_in = ui.TextInput(label="Filter (part of a name)", value="")
        name = ui.TextInput(label="Name", value="NEU_EXAMPLE_GREETING")
        value = ui.TextInput(label="Value", value="hello")
        status = ui.Text("ready")
        out = ui.Code("", block=True)

        async def list_envs(ev: ui.Event) -> None:
            try:
                envs = await app.native.os.get_envs()
            except NativeError as err:
                status.update(text=f"list failed: {err.code}")
                return
            wanted = text(filter_in).upper()
            rows = [f"{k}={masked(k, v)}" for k, v in sorted(envs.items()) if wanted in k.upper()]
            out.update(text="\n".join(rows))
            status.update(text=f"{len(rows)} of {len(envs)} variables")

        async def get(ev: ui.Event) -> None:
            try:
                got = await app.native.os.get_env(text(name))
            except NativeError as err:
                status.update(text=f"get failed: {err.code}")
                return
            status.update(text=f"{text(name)} = {masked(text(name), got)}" if got else "not set")

        async def put(ev: ui.Event) -> None:
            if not text(name).startswith(SETTABLE_PREFIX):
                status.update(text=f"only names starting with {SETTABLE_PREFIX} can be set")
                return
            try:
                await app.native.os.set_env(text(name), text(value))
            except NativeError as err:
                status.update(text=f"set failed: {err.code}")
                return
            status.update(text=f"set {text(name)} in the runtime process")

        with ui.Group(gap="xs"):
            list_b = ui.Button("List", on_click=list_envs)
            get_b = ui.Button("Get", on_click=get, variant="light")
            set_b = ui.Button("Set", on_click=put, variant="light")
    return {
        "filter": filter_in, "name": name, "value": value, "status": status, "out": out,
        "list": list_b, "get": get_b, "set": set_b,
    }  # fmt: skip


def main() -> None:
    app = ui.AsyncApplication(
        title="Environment", width=520, height=560, profile="custom", native_allow_list=ROUTES
    )
    build(app)
    asyncio.run(app.run())


if __name__ == "__main__":
    main()
