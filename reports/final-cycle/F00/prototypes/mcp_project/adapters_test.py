"""F00-06: one service, three adapters: CLI subprocess, MCP STDIO tool, SDK RPC (expose).

Run: ``python -I adapters_test.py [--tmp DIR]``. The RPC leg uses the in-process
RpcEndpoint with the FakeHost/FakePage peer from tests/unit/test_rpc.py (needs
pytest importable). Every adapter runs the same request sequence on an
identical fresh workspace; the result dicts must be equal across adapters.
"""

from __future__ import annotations

import argparse
import asyncio
import json
import platform
import shutil
import subprocess
import sys
import tempfile
from collections.abc import Awaitable, Callable
from pathlib import Path
from typing import Any

HERE = Path(__file__).resolve().parent
REPO = HERE.parents[4]
sys.path.insert(0, str(HERE))
sys.path.insert(1, str(REPO))  # for tests.unit.test_rpc

import service  # noqa: E402
from mcp import Client  # noqa: E402
from mcp.client.stdio import StdioServerParameters  # noqa: E402

from neutralino import Application  # noqa: E402
from neutralino.rpc import RpcEndpoint  # noqa: E402
from tests.unit.test_rpc import FakeHost, FakePage  # noqa: E402

DESIGN = json.loads((REPO / "final-cycle/fixtures/example-design.json").read_text("utf-8"))
BASE = json.loads((REPO / "final-cycle/fixtures/example-command.json").read_text("utf-8"))
Call = Callable[[bool, str, dict[str, Any]], Awaitable[dict[str, Any]]]


def steps(ws: Path) -> list[tuple[str, bool, str, dict[str, Any], Callable[[], None] | None]]:
    ok = {**BASE, "expected_revision": 1}
    other = [{"op": "update_props", "page": "main", "node": "run", "props": {"label": "other"}}]
    edit = ws / "app" / service.GENERATED

    def external_edit() -> None:
        edit.write_bytes(b"# external\n")

    return [
        ("success", True, "app", ok, None),
        ("idempotent_replay", True, "app", ok, None),
        ("token_reuse_conflict", True, "app", {**ok, "commands": other}, None),
        (
            "stale_revision",
            True,
            "app",
            {**ok, "transaction_id": "t-stale", "commands": other},
            None,
        ),
        (
            "invalid_argument",
            True,
            "app",
            {
                **ok,
                "transaction_id": "t-bad",
                "expected_revision": 2,
                "commands": [{"op": "explode"}],
            },
            None,
        ),
        (
            "not_found",
            True,
            "app",
            {
                **ok,
                "transaction_id": "t-nf",
                "expected_revision": 2,
                "commands": [{"op": "remove_node", "page": "main", "node": "zz"}],
            },
            None,
        ),
        ("path_escape", True, "../outside", ok, None),
        (
            "read_only_launch",
            False,
            "app",
            {**ok, "transaction_id": "t-ro", "expected_revision": 2},
            None,
        ),
        (
            "external_edit_conflict",
            True,
            "app",
            {**ok, "transaction_id": "t-ext", "expected_revision": 2, "commands": other},
            external_edit,
        ),
    ]


def fresh(tmp: Path) -> Path:
    ws = tmp / "ws"
    shutil.rmtree(ws, ignore_errors=True)
    ws.mkdir()
    r = service.create_project(ws, "app", DESIGN, allow_write=True)
    assert r["ok"], r
    return ws


async def run_cli(ws: Path, tmp: Path) -> Call:
    async def call(write: bool, project: str, req: dict[str, Any]) -> dict[str, Any]:
        f = tmp / "req.json"
        f.write_text(json.dumps(req), "utf-8")
        args = [
            sys.executable,
            "-I",
            str(HERE / "cli_adapter.py"),
            "apply",
            "--workspace",
            str(ws),
            "--project",
            project,
            "--request",
            str(f),
        ]
        if write:
            args.append("--allow-write")
        p = await asyncio.to_thread(
            subprocess.run, args, capture_output=True, text=True, check=False
        )
        result = json.loads(p.stdout)
        result["_exit"] = p.returncode  # CLI-only wrapping, dropped before comparison
        return result

    return call


async def with_mcp(
    ws: Path, body: Callable[[Call], Awaitable[list[dict[str, Any]]]]
) -> list[dict[str, Any]]:
    def params(write: bool) -> StdioServerParameters:
        flags = ["--allow-write"] if write else []
        return StdioServerParameters(
            command=sys.executable,
            args=["-I", str(HERE / "mcp_server.py"), "--workspace", str(ws), *flags],
        )

    async with (
        Client(params(True), read_timeout_seconds=60) as rw,
        Client(params(False), read_timeout_seconds=60) as ro,
    ):

        async def call(write: bool, project: str, req: dict[str, Any]) -> dict[str, Any]:
            r = await (rw if write else ro).call_tool(
                "apply_commands", {"project": project, "request": req}
            )
            data = dict(r.structured_content or {})
            data["_is_error"] = bool(r.is_error)
            return data

        return await body(call)


async def with_rpc(
    ws: Path, body: Callable[[Call], Awaitable[list[dict[str, Any]]]]
) -> list[dict[str, Any]]:
    pages: dict[bool, FakePage] = {}
    endpoints = []
    for write in (True, False):
        app = Application()

        @app.expose("apply_commands")
        def apply_commands(
            project: str, request: dict[str, Any], _w: bool = write
        ) -> dict[str, Any]:
            return service.apply_commands(ws, project, request, allow_write=_w)

        host = FakeHost()
        ep = RpcEndpoint(host, app.registry)  # type: ignore[arg-type]
        ep.start()
        endpoints.append(ep)
        page = FakePage(host)
        await page.hello()
        pages[write] = page
    n = 0

    async def call(write: bool, project: str, req: dict[str, Any]) -> dict[str, Any]:
        nonlocal n
        n += 1
        msg = await pages[write].call(
            "apply_commands", {"project": project, "request": req}, rid=f"c{n}"
        )
        assert msg["kind"] == "result", msg
        return msg["value"]

    try:
        return await body(call)
    finally:
        for ep in endpoints:
            await ep.close()


async def sequence(ws: Path, call: Call) -> list[dict[str, Any]]:
    out = []
    for name, write, project, req, before in steps(ws):
        if before:
            before()
        r = await call(write, project, req)
        out.append({"step": name, "result": r})
    return out


async def main_async(tmp: Path) -> dict[str, Any]:
    results: dict[str, list[dict[str, Any]]] = {}
    ws = fresh(tmp)
    results["cli"] = await sequence(ws, await run_cli(ws, tmp))
    ws = fresh(tmp)
    results["mcp"] = await with_mcp(ws, lambda c: sequence(ws, c))
    ws = fresh(tmp)
    results["rpc"] = await with_rpc(ws, lambda c: sequence(ws, c))

    def core(r: dict[str, Any]) -> dict[str, Any]:
        return {k: v for k, v in r.items() if not k.startswith("_")}

    table = []
    failures = []
    for i, (name, *_rest) in enumerate(steps(ws)):
        rs = {a: results[a][i]["result"] for a in results}
        same = core(rs["cli"]) == core(rs["mcp"]) == core(rs["rpc"])
        code = rs["rpc"]["error"]["code"] if not rs["rpc"]["ok"] else "ok"
        table.append(
            {
                "step": name,
                "code": code,
                "identical": same,
                "cli_exit": rs["cli"]["_exit"],
                "mcp_isError": rs["mcp"]["_is_error"],
            }
        )
        if not same:
            failures.append({name: {a: core(r) for a, r in rs.items()}})
    expected = [
        "ok",
        "ok",
        "CONFLICT",
        "STALE_REVISION",
        "INVALID_ARGUMENT",
        "NOT_FOUND",
        "PERMISSION_DENIED",
        "PERMISSION_DENIED",
        "CONFLICT",
    ]
    got = [t["code"] for t in table]
    if got != expected:
        failures.append({"codes": got, "expected": expected})
    return {
        "table": table,
        "sample": {
            k: core(results["rpc"][k2]["result"])
            for k, k2 in (("success", 0), ("stale_revision", 3))
        },
        "failures": failures,
    }


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--tmp", type=Path, default=None)
    a = ap.parse_args()
    tmp = Path(tempfile.mkdtemp(prefix="npadp-", dir=a.tmp))
    try:
        out = asyncio.run(main_async(tmp))
    finally:
        shutil.rmtree(tmp, ignore_errors=True)
    out = {"platform": platform.platform(), "python": sys.version.split()[0], **out}
    print(json.dumps(out, indent=1))
    return 1 if out["failures"] else 0


if __name__ == "__main__":
    sys.exit(main())
