"""File stats and permissions through the runtime (``filesystem.*``).

Run: uv run python examples/native/stats_permissions.py

Creates two sample files in a sandbox directory (``data.txt`` and ``run.sh``)
and shows, field by field, what ``filesystem.getStats`` and
``filesystem.getPermissions`` report. "Make executable" and "Remove execute"
change the owner execute bit with ``filesystem.setPermissions`` (``ADD`` /
``REMOVE``), and "Access" asks ``filesystem.access`` for read, write and
execute. Permission bits are POSIX: on Windows the runtime maps them differently
and the example is only meaningful on Linux and macOS.

``ROUTES`` is the exact native allow list this example needs.
"""

from __future__ import annotations

import asyncio
import tempfile
from collections.abc import Coroutine
from pathlib import Path
from typing import Any

from neutralino import NativeError, ui

ROUTES = [
    "filesystem.writeFile",
    "filesystem.getStats",
    "filesystem.getPermissions",
    "filesystem.setPermissions",
    "filesystem.access",
    "filesystem.chmod",
]
FILES = ("data.txt", "run.sh")


def text(comp: ui.TextInput | ui.Textarea | ui.Select) -> str:
    """The committed value of an input as a string (``""`` when unset)."""
    value = comp.value
    return value if isinstance(value, str) else ""


def build(
    app: ui.AsyncApplication, root: Path | None = None, route: str = "/"
) -> dict[str, ui.Component]:
    root = root or Path(tempfile.mkdtemp(prefix="neutralino-stats-"))

    with app.page(route), ui.Stack(gap="xs"):
        ui.Title("Stats and permissions", order=3)
        ui.Text(f"Sandbox: {root}", size="xs", dimmed=True)
        pick = ui.Select(label="File", data=list(FILES), value="run.sh")
        status = ui.Text("ready")
        info = ui.Code("", block=True)

        async def run(action: str, job: Coroutine[Any, Any, str]) -> None:
            try:
                status.update(text=await job)
            except NativeError as err:
                status.update(text=f"{action} failed: {err.code}")

        def path() -> Path:
            return root / (text(pick) if text(pick) in FILES else FILES[0])

        async def create(ev: ui.Event) -> None:
            async def job() -> str:
                fs = app.native.filesystem
                await fs.write_file(root / "data.txt", "some data\n")
                await fs.write_file(root / "run.sh", "#!/bin/sh\necho hi\n")
                await fs.chmod(root / "data.txt", 0o644)
                await fs.chmod(root / "run.sh", 0o644)
                return "files created (mode 0644)"

            await run("create", job())

        async def stats(ev: ui.Event) -> None:
            async def job() -> str:
                s = await app.native.filesystem.get_stats(path())
                info.update(text="\n".join(f"{k}: {v}" for k, v in s.items()))
                return f"stats of {path().name}"

            await run("stats", job())

        async def perms(ev: ui.Event) -> None:
            async def job() -> str:
                p = await app.native.filesystem.get_permissions(path())
                info.update(text="\n".join(f"{k}: {v}" for k, v in p.items()))
                return f"permissions of {path().name}"

            await run("permissions", job())

        async def set_exec(add: bool) -> None:
            async def job() -> str:
                fs = app.native.filesystem
                await fs.set_permissions(path(), {"ownerExec": True}, "ADD" if add else "REMOVE")
                p = await fs.get_permissions(path())
                return f"{path().name} owner execute: {p['ownerExec']}"

            await run("set permissions", job())

        async def make_exec(ev: ui.Event) -> None:
            await set_exec(True)

        async def drop_exec(ev: ui.Event) -> None:
            await set_exec(False)

        async def access(ev: ui.Event) -> None:
            async def job() -> str:
                out: list[str] = []
                for label, mode in (("read", 4), ("write", 2), ("execute", 1)):
                    try:
                        await app.native.filesystem.access(path(), mode)
                        out.append(f"{label}: yes")
                    except NativeError:
                        out.append(f"{label}: no")
                info.update(text="\n".join(out))
                return f"access to {path().name}"

            await run("access", job())

        with ui.Group(gap="xs"):
            create_b = ui.Button("Create files", on_click=create, variant="default")
            stats_b = ui.Button("Stats", on_click=stats)
            perms_b = ui.Button("Permissions", on_click=perms)
            access_b = ui.Button("Access", on_click=access, variant="light")
        with ui.Group(gap="xs"):
            exec_b = ui.Button("Make executable", on_click=make_exec, variant="light")
            noexec_b = ui.Button("Remove execute", on_click=drop_exec, variant="light")
    return {
        "pick": pick, "status": status, "info": info, "create": create_b, "stats": stats_b,
        "perms": perms_b, "access": access_b, "exec": exec_b, "noexec": noexec_b,
    }  # fmt: skip


def main() -> None:
    app = ui.AsyncApplication(
        title="Stats and permissions",
        width=520,
        height=560,
        profile="custom",
        native_allow_list=ROUTES,
    )
    build(app)
    asyncio.run(app.run())


if __name__ == "__main__":
    main()
