"""``neutralino mcp`` over a real STDIO subprocess, driven by the official MCP
SDK client (offline). Each server runs behind ``_tee.py`` so its exact stdout
is checked for non-protocol bytes."""

from __future__ import annotations

import hashlib
import json
import os
import sys
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Any, Literal

import mcp_types as types
import pytest
from mcp import Client, MCPError
from mcp.client.extension import advertise
from mcp.client.stdio import StdioServerParameters
from pydantic import TypeAdapter

import neutralino
from neutralino.development.catalogue import export_skills, knowledge_index, read_resource
from neutralino.mcp._service import TOOLS
from neutralino.mcp.server import SKILLS_EXTENSION

REPO = Path(__file__).resolve().parents[3]
TEE = Path(__file__).with_name("_tee.py")
ANY = TypeAdapter(dict[str, Any])


class SkillsList(types.Request[dict[str, Any] | None, Literal["skills/list"]]):
    method: Literal["skills/list"] = "skills/list"
    params: dict[str, Any] | None = None


class SkillsGet(types.Request[dict[str, Any], Literal["skills/get"]]):
    method: Literal["skills/get"] = "skills/get"
    params: dict[str, Any]


def params(tmp_path: Path, *flags: str) -> tuple[StdioServerParameters, Path]:
    ws = tmp_path / "ws"
    ws.mkdir(exist_ok=True)
    raw = tmp_path / f"stdout-{len(list(tmp_path.glob('stdout-*')))}.log"
    args = [str(TEE), str(raw), "--", sys.executable, "-m", "neutralino", "mcp", "--stdio"]
    args += ["--workspace", str(ws), *flags]
    env = server_env()
    return StdioServerParameters(command=sys.executable, args=args, cwd=str(tmp_path), env=env), raw


def server_env() -> dict[str, str]:
    """The MCP client's default environment (HOME, PATH, ...) plus the uv cache
    the offline jobs read and the runtime a build job bundles: the client passes
    nothing else to the server."""
    from mcp.client.stdio import get_default_environment

    from tests.support.native import binary_path

    env = get_default_environment()
    if "UV_CACHE_DIR" in os.environ:
        env["UV_CACHE_DIR"] = os.environ["UV_CACHE_DIR"]
    runtime = os.environ.get("NEUTRALINO_RUNTIME") or binary_path()
    if runtime:
        env["NEUTRALINO_RUNTIME"] = str(runtime)
    return env


@asynccontextmanager
async def session(
    tmp_path: Path, *flags: str, mode: str = "auto", ext: bool = False
) -> AsyncIterator[Client]:
    p, raw = params(tmp_path, *flags)
    extensions = [advertise(SKILLS_EXTENSION)] if ext else None
    async with Client(p, mode=mode, extensions=extensions, read_timeout_seconds=60) as c:
        yield c
    lines = raw.read_bytes().splitlines()
    assert lines, "the server wrote nothing"
    for line in lines:
        msg = json.loads(line)  # every stdout line is one JSON-RPC message
        assert msg.get("jsonrpc") == "2.0", line


def data(r: types.CallToolResult) -> dict[str, Any]:
    out = r.structured_content
    assert isinstance(out, dict)
    assert bool(r.is_error) == (not out["ok"])
    assert json.loads(r.content[0].text) == out  # type: ignore[union-attr]
    return out


async def call(c: Client, tool: str, /, **args: Any) -> dict[str, Any]:
    return data(await c.call_tool(tool, args))


async def resources(c: Client) -> dict[str, types.Resource]:
    out: dict[str, types.Resource] = {}
    cursor = None
    while True:
        page = await c.list_resources(cursor=cursor)
        out.update({str(r.uri): r for r in page.resources})
        cursor = page.next_cursor
        if not cursor:
            return out


@pytest.mark.parametrize("mode", ["auto", "legacy"])
async def test_read_only_session_serves_exact_skills(tmp_path: Path, mode: str) -> None:
    export = tmp_path / "export"
    export_skills(export)
    async with session(tmp_path, mode=mode) as c:
        assert "skill://neutralino-python/SKILL.md" in (c.instructions or "")
        tools = {t.name: t for t in (await c.list_tools()).tools}
        assert set(tools) == set(TOOLS)
        apply = tools["apply_commands"]
        assert "neutralino://docs/contracts/commands.schema.json" in (apply.description or "")
        assert "dry_run" in apply.input_schema["properties"]
        assert "since=next" in (tools["get_logs"].description or "")
        for name, scope in TOOLS.items():
            ann = tools[name].annotations
            assert ann is not None and ann.read_only_hint is (scope == "read")
        res = await resources(c)
        skill_files = [r for r in knowledge_index() if r.kind == "skill"]
        assert len(skill_files) >= 36
        for r in skill_files:
            src = (REPO / "skills" / r.name / r.rel).read_bytes()
            exported = (export / r.name / r.rel).read_bytes()
            assert src == exported == read_resource(r.uri)
            assert res[r.uri].meta == {
                "neutralino/sha256": hashlib.sha256(src).hexdigest(),
                "neutralino/size": len(src),
            }
            got = (await c.read_resource(r.uri)).contents[0]
            assert got.text.encode("utf-8") == src  # type: ignore[union-attr]
        man = json.loads((await c.read_resource("neutralino://manifest")).contents[0].text)  # type: ignore[union-attr]
        assert man["sdk_version"] == neutralino.__version__
        assert {m["uri"]: m["sha256"] for m in man["resources"]} == {
            r.uri: r.sha256 for r in knowledge_index()
        }
        denied = await call(c, "create_project", project="app", name="App")
        assert denied["error"]["code"] == "PERMISSION_DENIED"
        denied = await call(c, "test_application", project="app")
        assert denied["error"]["code"] == "PERMISSION_DENIED"
        esc = await call(c, "get_project", project="../")
        assert esc["error"]["code"] == "PERMISSION_DENIED"
    assert not (tmp_path / "ws" / "app").exists()


async def test_tools_only_fallback_gives_the_same_bytes(tmp_path: Path) -> None:
    """A host that never reads resources: list_skills + get_skill only."""
    async with session(tmp_path, mode="legacy") as c:
        listed = await call(c, "list_skills", limit=100)
        assert len(listed["skills"]) == 9
        for entry in listed["skills"]:
            for f in entry["files"]:
                text, offset, digests = "", 0, set[str]()
                while offset is not None:
                    part = await call(
                        c, "get_skill", name=entry["name"], path=f["path"], offset=offset
                    )
                    text += part["text"]
                    digests.add(part["sha256"])
                    offset = part["next_offset"]
                src = (REPO / "skills" / entry["name"] / f["path"]).read_bytes()
                assert text.encode("utf-8") == src
                assert digests == {f["sha256"]} == {hashlib.sha256(src).hexdigest()}


async def test_skills_extension_is_negotiated_only_where_supported(tmp_path: Path) -> None:
    async with session(tmp_path, "--skills-extension", ext=True) as c:
        assert c.protocol_version == "2026-07-28"
        assert SKILLS_EXTENSION in (c.server_capabilities.extensions or {})
        listed = await c.session.send_request(SkillsList(), ANY)
        assert len(listed["skills"]) == 9
        digests = {r.uri: f"sha256:{r.sha256}" for r in knowledge_index()}
        for s in listed["skills"]:
            assert all(digests[f["uri"]] == f["digest"] for f in s["resources"])
        got = await c.session.send_request(
            SkillsGet(params={"uri": "skill://neutralino-ui/SKILL.md"}), ANY
        )
        assert got["skill"]["frontmatter"]["name"] == "neutralino-ui"
        with pytest.raises(MCPError) as e:
            await c.session.send_request(SkillsGet(params={"uri": "skill://no/SKILL.md"}), ANY)
        assert e.value.error.code == -32602
    # a legacy handshake (2025-11-25): nothing advertised, the methods do not exist
    async with session(tmp_path, "--skills-extension", mode="legacy") as c:
        assert c.protocol_version == "2025-11-25"
        assert SKILLS_EXTENSION not in (c.server_capabilities.extensions or {})
        with pytest.raises(MCPError) as e:
            await c.session.send_request(SkillsList(), ANY)
        assert e.value.error.code == -32601
        assert (await call(c, "get_skill", name="neutralino-ui"))["ok"]  # the fallback
    # not enabled: never advertised, even to an extension-aware client
    async with session(tmp_path, ext=True) as c:
        assert SKILLS_EXTENSION not in (c.server_capabilities.extensions or {})
        with pytest.raises(MCPError) as e:
            await c.session.send_request(SkillsList(), ANY)
        assert e.value.error.code == -32601


async def test_missing_extra_is_a_clear_environment_error(tmp_path: Path) -> None:
    import subprocess

    code = (
        "import sys, importlib.util as u; u.find_spec = lambda n, *a: None if n == 'mcp' "
        "else _f(n, *a)\n"
    )
    script = (
        "import importlib.util as u, sys\n_f = u.find_spec\n"
        + code
        + "from neutralino.cli import main\nsys.exit(main(['mcp', '--workspace', '.']))\n"
    )
    r = subprocess.run(
        [sys.executable, "-c", script],
        capture_output=True,
        text=True,
        encoding="utf-8",
        timeout=60,
        cwd=tmp_path,
    )
    assert r.returncode == 4 and r.stdout == ""
    assert 'pip install "neutralino-python[mcp]"' in r.stderr
