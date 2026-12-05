"""F00-06 prototype: STDIO MCP server on the official Python SDK (mcp==2.3.0).

    python -I mcp_server.py --workspace DIR [--allow-write] [--skills-extension] [--noise-probe]

Read-only by default. ``--allow-write`` enables apply_commands; it cannot be
granted per call. All decisions live in service.py; this file only wraps
results (``isError`` set when ``ok`` is false).
"""

from __future__ import annotations

import argparse
import json
import logging
import subprocess
import sys
from pathlib import Path
from typing import Any

sys.path.insert(0, str(Path(__file__).resolve().parent))  # -I drops the script directory

import service
from mcp.server.extension import Extension, MethodBinding
from mcp.server.mcpserver import MCPServer
from mcp.server.mcpserver.resources import TextResource
from mcp_types import CallToolResult, TextContent, ToolAnnotations
from pydantic import BaseModel, ConfigDict

import neutralino
from neutralino import _catalog  # pyright: ignore[reportPrivateUsage]

SKILLS_EXT = "io.modelcontextprotocol/skills"
INSTRUCTIONS = """\
neutralino-python: Python desktop apps on the stock Neutralinojs runtime.
Start by reading skill://neutralino-python/SKILL.md (resources/read) or call the
list_skills / get_skill tools if your host cannot read resources. Project tools
take paths relative to the server's --workspace. inspect_project and validate
are read-only; apply_commands needs a server started with --allow-write and an
expected_revision from inspect_project. Errors carry a stable code
(INVALID_ARGUMENT, NOT_FOUND, CONFLICT, STALE_REVISION, PERMISSION_DENIED, ...).
"""

log = logging.getLogger("neutralino.mcp")


def wrap(result: dict[str, Any]) -> CallToolResult:
    return CallToolResult(
        content=[TextContent(type="text", text=json.dumps(result, sort_keys=True))],
        structured_content=result,
        is_error=not result["ok"],
    )


def _frontmatter(data: bytes) -> dict[str, Any]:
    """Flat ``key: value`` front matter (what the canonical skills use; no YAML dependency)."""
    lines = data.decode("utf-8").splitlines()
    out: dict[str, Any] = {}
    if lines and lines[0].strip() == "---":
        for line in lines[1:]:
            if line.strip() == "---":
                break
            k, sep, v = line.partition(":")
            if sep:
                out[k.strip()] = v.strip()
    return out


class _Params(BaseModel):
    model_config = ConfigDict(extra="allow")
    cursor: str | None = None
    uri: str | None = None


class SkillsExtension(Extension):
    """Beta ``io.modelcontextprotocol/skills`` as custom methods (SDK 2.3.0 has no Skills API)."""

    identifier = SKILLS_EXT

    def __init__(self, entries: list[dict[str, Any]]) -> None:
        self.entries = entries

    def methods(self) -> list[MethodBinding]:
        # The extension is specified against protocol 2026-07-28; the SDK also drops
        # capabilities.extensions from a 2025-11-25 initialize result, so gate the methods.
        v = frozenset({"2026-07-28"})
        return [
            MethodBinding("skills/list", _Params, self._list, protocol_versions=v),
            MethodBinding("skills/get", _Params, self._get, protocol_versions=v),
        ]

    async def _list(self, ctx: Any, params: Any) -> dict[str, Any]:
        return {
            "resultType": "complete",
            "skills": self.entries,
            "ttlMs": 0,
            "cacheScope": "public",
        }

    async def _get(self, ctx: Any, params: Any) -> dict[str, Any]:
        from mcp.shared.exceptions import MCPError

        for e in self.entries:
            if e["uri"] == params.uri:
                return {"resultType": "complete", "skill": e, "ttlMs": 0, "cacheScope": "public"}
        raise MCPError(code=-32602, message=f"No skill is served at {params.uri}")


def build(args: argparse.Namespace) -> MCPServer:
    ws: Path = args.workspace.resolve()
    entries = []
    resources = []
    for skill in _catalog.list_skills():
        files = _catalog._collect_tree(skill.path)  # pyright: ignore[reportPrivateUsage]
        fm = _frontmatter(files["SKILL.md"])
        manifest = []
        for rel, data in sorted(files.items()):
            uri = f"skill://{skill.name}/{rel}"
            digest = service.sha256(data)
            manifest.append({"uri": uri, "digest": f"sha256:{digest}", "size": len(data)})
            resources.append(
                TextResource(
                    uri=uri,
                    name=fm.get("name", skill.name) if rel == "SKILL.md" else f"{skill.name}/{rel}",
                    description=fm.get("description") if rel == "SKILL.md" else None,
                    mime_type="text/markdown" if rel.endswith(".md") else "text/plain",
                    text=data.decode("utf-8"),
                    meta={"neutralino/sha256": digest, "neutralino/size": len(data)},
                )
            )
        entries.append(
            {"uri": f"skill://{skill.name}/SKILL.md", "frontmatter": fm, "resources": manifest}
        )

    server = MCPServer(
        name="neutralino",
        version=neutralino.__version__,
        instructions=INSTRUCTIONS,
        resources=resources,
        extensions=[SkillsExtension(entries)] if args.skills_extension else None,
        log_level="WARNING",
    )

    @server.resource("neutralino://skills/{name}/manifest", mime_type="application/json")
    def skill_manifest(name: str) -> str:
        for e in entries:
            if e["frontmatter"].get("name") == name:
                return json.dumps(e, sort_keys=True)
        raise ValueError(f"no skill named {name!r}")

    ro = ToolAnnotations(read_only_hint=True, open_world_hint=False)
    rw = ToolAnnotations(
        read_only_hint=False, destructive_hint=False, idempotent_hint=True, open_world_hint=False
    )

    @server.tool(annotations=ro)
    def list_skills(cursor: int = 0, limit: int = 50) -> CallToolResult:
        """List the SDK's agent skills (fallback for hosts without the Skills extension).
        Each file is also a resource skill://<skill>/<path> with its SHA-256."""
        return wrap(service.list_skills(cursor, limit))

    @server.tool(annotations=ro)
    def get_skill(name: str, path: str = "SKILL.md") -> CallToolResult:
        """Exact text of one skill file (default SKILL.md), its SHA-256 and reference paths."""
        return wrap(service.get_skill(name, path))

    @server.tool(annotations=ro)
    def inspect_project(project: str) -> CallToolResult:
        """Revision, managed files with drift status and pending transactions of a project."""
        return wrap(service.inspect_project(ws, project))

    @server.tool(annotations=ro)
    def validate(project: str) -> CallToolResult:
        """Structural diagnostics of a design project. Never imports project code."""
        return wrap(service.validate_project(ws, project))

    @server.tool(annotations=ro)
    def read_project_source(project: str, path: str) -> CallToolResult:
        """Bounded read of one file inside a project."""
        return wrap(service.read_project_source(ws, project, path))

    @server.tool(annotations=rw)
    def apply_commands(project: str, request: dict[str, Any]) -> CallToolResult:
        """Atomic batch of design commands (contracts/commands.schema.json): all or nothing,
        rejected with STALE_REVISION if expected_revision is old. Needs --allow-write."""
        return wrap(service.apply_commands(ws, project, request, allow_write=args.allow_write))

    if args.noise_probe:

        @server.tool(annotations=ro)
        def noise_probe() -> CallToolResult:
            """Test only: logs, prints and runs a child that writes to stdout."""
            log.warning("NOISE-LOGGING marker")
            print("NOISE-PRINT marker")
            sys.stdout.flush()
            child = subprocess.run(
                [
                    sys.executable,
                    "-I",
                    "-c",
                    "import sys; sys.stdout.write('NOISE-CHILD marker\\n')",
                ],
                check=True,
            )
            return wrap({"ok": True, "child_exit": child.returncode})

    return server


def main() -> None:
    ap = argparse.ArgumentParser(prog="neutralino mcp")
    ap.add_argument("--workspace", type=Path, required=True)
    ap.add_argument("--allow-write", action="store_true")
    ap.add_argument("--skills-extension", action="store_true")
    ap.add_argument("--noise-probe", action="store_true")
    ap.add_argument("--noise-before-serve", action="store_true", help="negative control")
    args = ap.parse_args()
    if not args.workspace.is_dir():
        ap.error(f"--workspace {args.workspace} is not a directory")
    if args.noise_before_serve:  # before stdio_server() claims fd 1: this does corrupt stdout
        print("NOISE-EARLY marker", flush=True)
    build(args).run("stdio")


if __name__ == "__main__":
    main()
