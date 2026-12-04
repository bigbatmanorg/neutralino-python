"""File manager: browse and edit files under one root using native filesystem
routes from Python. The Python handlers below confine every path to ROOT (a
fresh temporary directory with sample files unless FILE_MANAGER_ROOT is set).
That confines this page's RPC calls only: the page itself still has the full
native API (it could call Neutralino.filesystem.* directly) because this example
sets no nativeAllowList; a real application should set one, plus
filesystemScopes, in its config (ADR-006, ADR-017).

"Open folder in new window" asks Python to open the current folder in another
window (``app.windows.create``): its own runtime process and RPC session, the
same Python functions, closed with the application.

Run: uv run python examples/file_manager/app.py
"""

from __future__ import annotations

import os
import tempfile
from pathlib import Path
from typing import Any
from urllib.parse import quote

from neutralino import Application, NativeError, RpcContext, RpcError

ROOT = Path(os.environ.get("FILE_MANAGER_ROOT") or tempfile.mkdtemp(prefix="file-manager-"))
if not os.environ.get("FILE_MANAGER_ROOT"):
    (ROOT / "docs").mkdir(exist_ok=True)
    (ROOT / "docs" / "readme.txt").write_text("Sample file. Edit me.\n")
    (ROOT / "notes.txt").write_text("Created by the file manager example.\n")

ROOT_RESOLVED = str(ROOT.resolve())

app = Application(
    resources="frontend",
    title="File manager",
    width=900,
    height=720,  # tall enough to show "Open folder in new window" without scrolling
    # Least privilege (ADR-017): only the native routes this backend uses.
    native_allow_list=[
        "filesystem.createDirectory",
        "filesystem.getStats",
        "filesystem.readDirectory",
        "filesystem.readFile",
        "filesystem.remove",
        "filesystem.writeFile",
    ],
)


def inside_root(rel: str) -> str:
    """Resolve ``rel`` under ROOT; refuse anything that escapes it."""
    target = (ROOT / rel).resolve()
    if target != ROOT.resolve() and ROOT.resolve() not in target.parents:
        raise RpcError("INVALID_PARAMS", "path is outside the managed root")
    return str(target)


@app.expose()
async def list_dir(path: str, ctx: RpcContext) -> dict[str, Any]:
    entries = await ctx.client.filesystem.read_directory(inside_root(path))
    out: list[dict[str, Any]] = []
    for e in sorted(entries, key=lambda e: (e["type"] != "DIRECTORY", e["entry"])):
        stats = await ctx.client.filesystem.get_stats(e["path"])
        out.append(
            {
                "name": e["entry"],
                "type": e["type"],
                "size": stats["size"],
                "modified": stats["modifiedAt"],
            }
        )
    return {"root": str(ROOT), "path": path, "entries": out}


@app.expose()
async def read_text(path: str, ctx: RpcContext) -> str:
    try:
        return await ctx.client.filesystem.read_file(inside_root(path))
    except NativeError as e:
        raise RpcError(e.code, e.message) from None


@app.expose()
async def write_text(path: str, text: str, ctx: RpcContext) -> None:
    await ctx.client.filesystem.write_file(inside_root(path), text)


@app.expose()
async def make_dir(path: str, ctx: RpcContext) -> None:
    await ctx.client.filesystem.create_directory(inside_root(path))


@app.expose()
async def delete(path: str, ctx: RpcContext) -> None:
    target = inside_root(path)
    if target == ROOT_RESOLVED:
        raise RpcError("INVALID_PARAMS", "refusing to delete the root")
    await ctx.client.filesystem.remove(target)


@app.expose()
def open_window(path: str) -> str:
    """Open the folder ``path`` in another window; returns its window id.

    A plain function runs on the SDK's worker threads, so the blocking
    ``app.windows.create`` does not stall the event loop."""
    target = Path(inside_root(path))
    if not target.is_dir():
        raise RpcError("INVALID_PARAMS", "not a folder")
    rel = target.relative_to(ROOT_RESOLVED).as_posix()
    win = app.windows.create(
        url=f"/index.html?path={quote(rel)}", title=f"File manager: {rel}", width=760, height=700
    )
    return win.id


if __name__ == "__main__":
    print(f"managing {ROOT}")
    app.run()
