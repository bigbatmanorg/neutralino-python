"""The STDIO adapter: :class:`~neutralino.mcp._service.McpService` on the
official MCP Python SDK (``neutralino-python[mcp]``, imported only here).

Tools return the service's dict as structured content (and as JSON text for
hosts that read only text); ``isError`` is set when ``ok`` is false. Every
packaged skill and doc file is a read-only resource with its exact bytes and
SHA-256, plus ``neutralino://manifest`` (the index and the SDK version). The
beta Skills extension (``io.modelcontextprotocol/skills``) is served only with
``--skills-extension`` and only on protocol 2026-07-28; the resources and the
``list_skills``/``get_skill`` tools are the fallback that always works.

The SDK's stdio transport points fd 1 at stderr while it serves, so a stray
``print`` cannot corrupt the protocol stream; jobs capture their children.
"""

# No ``from __future__ import annotations``: the SDK evaluates the tool
# functions' annotations, and CallToolResult is imported inside build_server.
import json
import logging
from typing import TYPE_CHECKING, Any

from ._service import ENTRY_SKILL, MANIFEST_URI, TOOLS, McpService, Policy

if TYPE_CHECKING:
    from mcp.server.mcpserver import MCPServer

__all__ = ["INSTRUCTIONS", "SKILLS_EXTENSION", "build_server", "serve"]

SKILLS_EXTENSION = "io.modelcontextprotocol/skills"
SKILLS_PROTOCOLS = frozenset({"2026-07-28"})
INSTRUCTIONS = f"""\
neutralino-python: Python desktop apps on the stock Neutralinojs runtime.
Start with the entry skill {ENTRY_SKILL}: read it as a resource, or call
get_skill(name="neutralino-python") if your host cannot read resources;
list_skills names the others. search_documentation finds guidance.
Projects are folders relative to the server's workspace. Designer projects
(design/project.json): get_design, then apply_commands with its revision as
expected_revision (the command language: neutralino://docs/design-commands.md and
the schema neutralino://docs/contracts/commands.schema.json; dry_run=true checks a
batch without committing), then validate_project. Code-managed projects:
read_project_source, then write_project_source with the sha256 you read.
create_project/apply_commands/generate_source/write_project_source need a server
started with --allow-write (an apply_commands dry run does not);
run/test/build_application need --allow-exec and
return a job id for get_execution_status, get_logs and stop_application (jobs
need uv on the server's PATH and, offline, a populated uv cache). Jobs and
artifacts live as long as this server process.
Errors carry a stable code (INVALID_ARGUMENT, NOT_FOUND, CONFLICT,
STALE_REVISION, PERMISSION_DENIED, NOT_ALLOWED, LIMIT, TIMEOUT, IO_ERROR)."""

log = logging.getLogger("neutralino.mcp")


def _frontmatter(text: str) -> dict[str, str]:
    lines = text.splitlines()
    out: dict[str, str] = {}
    if lines and lines[0].strip() == "---":
        for line in lines[1:]:
            if line.strip() == "---":
                break
            k, sep, v = line.partition(":")
            if sep:
                out[k.strip()] = v.strip()
    return out


def _skill_entries() -> list[dict[str, Any]]:
    from ..development.catalogue import knowledge_index, read_resource

    entries: dict[str, dict[str, Any]] = {}
    for r in knowledge_index():
        if r.kind != "skill":
            continue
        e = entries.setdefault(
            r.name, {"uri": f"skill://{r.name}/SKILL.md", "frontmatter": {}, "resources": []}
        )
        e["resources"].append({"uri": r.uri, "digest": f"sha256:{r.sha256}", "size": r.size})
        if r.rel == "SKILL.md":
            e["frontmatter"] = _frontmatter(read_resource(r.uri).decode("utf-8"))
    return [entries[k] for k in sorted(entries)]


def _skills_extension(entries: list[dict[str, Any]]) -> Any:
    from mcp.server.extension import Extension, MethodBinding
    from mcp.shared.exceptions import MCPError
    from pydantic import BaseModel, ConfigDict

    class Params(BaseModel):
        model_config = ConfigDict(extra="allow")
        cursor: str | None = None
        uri: str | None = None

    class SkillsExtension(Extension):
        identifier = SKILLS_EXTENSION

        def methods(self) -> list[MethodBinding]:
            return [
                MethodBinding(
                    "skills/list", Params, self._list, protocol_versions=SKILLS_PROTOCOLS
                ),
                MethodBinding("skills/get", Params, self._get, protocol_versions=SKILLS_PROTOCOLS),
            ]

        async def _list(self, ctx: Any, params: Any) -> dict[str, Any]:
            del ctx, params
            return {"resultType": "complete", "skills": entries, "ttlMs": 0, "cacheScope": "public"}

        async def _get(self, ctx: Any, params: Any) -> dict[str, Any]:
            del ctx
            for e in entries:
                if e["uri"] == params.uri:
                    return {
                        "resultType": "complete",
                        "skill": e,
                        "ttlMs": 0,
                        "cacheScope": "public",
                    }
            raise MCPError(code=-32602, message=f"no skill is served at {params.uri}")

    return SkillsExtension()


def build_server(service: McpService, *, skills_extension: bool = False) -> "MCPServer":
    """The MCP server object for ``service`` (resources, tools, extension)."""
    from mcp.server.mcpserver import MCPServer
    from mcp.server.mcpserver.resources import TextResource
    from mcp_types import CallToolResult, TextContent, ToolAnnotations

    from .. import __version__
    from ..development.catalogue import knowledge_index, knowledge_manifest, read_resource

    resources: list[Any] = []
    for r in knowledge_index():
        if r.kind not in ("skill", "doc"):
            continue
        resources.append(
            TextResource(
                uri=r.uri,
                name=r.uri.split("://", 1)[1],
                mime_type="text/markdown"
                if r.rel.endswith(".md")
                else "application/json"
                if r.rel.endswith(".json")
                else "text/plain",
                text=read_resource(r.uri).decode("utf-8"),
                meta={"neutralino/sha256": r.sha256, "neutralino/size": r.size},
            )
        )
    resources.append(
        TextResource(
            uri=MANIFEST_URI,
            name="manifest",
            description="Every packaged skill, doc and example file with its SHA-256, "
            "and the SDK version it belongs to",
            mime_type="application/json",
            text=json.dumps(knowledge_manifest(), sort_keys=True),
        )
    )
    entries = _skill_entries()
    server = MCPServer(
        name="neutralino",
        version=__version__,
        instructions=INSTRUCTIONS,
        resources=resources,
        extensions=[_skills_extension(entries)] if skills_extension else None,
        log_level="WARNING",
    )
    net = service.policy.allow_network
    notes = {
        "read": ToolAnnotations(read_only_hint=True, open_world_hint=False),
        "write": ToolAnnotations(
            read_only_hint=False,
            destructive_hint=True,
            idempotent_hint=False,
            open_world_hint=False,
        ),
        "exec": ToolAnnotations(
            read_only_hint=False, destructive_hint=True, idempotent_hint=False, open_world_hint=net
        ),
    }

    def result(tool_name: str, /, **args: Any) -> CallToolResult:
        data = service.call(tool_name, **{k: v for k, v in args.items() if v is not None})
        return CallToolResult(
            content=[TextContent(type="text", text=json.dumps(data, sort_keys=True))],
            structured_content=data,
            is_error=not data["ok"],
        )

    def tool(fn: Any) -> Any:
        return server.tool(annotations=notes[TOOLS[fn.__name__]])(fn)

    @tool
    def get_capabilities() -> CallToolResult:
        """SDK version, the server's write/exec/network policy and every tool with its scope."""
        return result("get_capabilities")

    @tool
    def list_skills(cursor: int = 0, limit: int = 50) -> CallToolResult:
        """The SDK's agent skills with every file's resource URI and SHA-256 (paginated)."""
        return result("list_skills", cursor=cursor, limit=limit)

    @tool
    def get_skill(
        name: str, path: str = "SKILL.md", offset: int = 0, max_chars: int = 65536
    ) -> CallToolResult:
        """Exact text of one skill file (default SKILL.md), its SHA-256 and the skill's
        other files (references). Long files continue at next_offset."""
        return result("get_skill", name=name, path=path, offset=offset, max_chars=max_chars)

    @tool
    def search_documentation(query: str, limit: int = 10) -> CallToolResult:
        """Lexical search of the packaged skills and docs: matching lines with their URI."""
        return result("search_documentation", query=query, limit=limit)

    @tool
    def list_components(query: str = "", limit: int = 100) -> CallToolResult:
        """UI components (name, family, description), filtered by name or family."""
        return result("list_components", query=query, limit=limit)

    @tool
    def describe_component(name: str) -> CallToolResult:
        """The authoritative contract of one UI component: props, events, slots, examples."""
        return result("describe_component", name=name)

    @tool
    def list_templates() -> CallToolResult:
        """Project templates and optional features of create_project (neutralino init)."""
        return result("list_templates")

    @tool
    def plan_project(
        name: str,
        template: str | None = None,
        features: list[str] | None = None,
        app_id: str | None = None,
    ) -> CallToolResult:
        """The files create_project would write (path, owner, size, sha256) and a plan_id.
        Writes nothing. Skill: neutralino-python, references/projects-designer-testing.md."""
        return result(
            "plan_project", name=name, template=template, features=features, app_id=app_id
        )

    @tool
    def create_project(
        project: str,
        name: str,
        template: str | None = None,
        features: list[str] | None = None,
        app_id: str | None = None,
        plan_id: str | None = None,
    ) -> CallToolResult:
        """Create a uv project in an empty workspace folder (needs --allow-write). Pass the
        plan_id from plan_project to refuse a plan that changed. The project depends on
        neutralino-python from the index; to use a local wheel offline, add
        [tool.uv.sources] to its pyproject.toml with write_project_source (docs/mcp.md)."""
        return result(
            "create_project",
            project=project,
            name=name,
            template=template,
            features=features,
            app_id=app_id,
            plan_id=plan_id,
        )

    @tool
    def get_project(project: str) -> CallToolResult:
        """Kind (designer/code), revision, files changed outside, pending changes, file list."""
        return result("get_project", project=project)

    @tool
    def get_design(project: str) -> CallToolResult:
        """The design document of a designer project and its revision."""
        return result("get_design", project=project)

    @tool
    def apply_commands(
        project: str,
        expected_revision: int,
        commands: list[dict[str, Any]],
        transaction_id: str | None = None,
        dry_run: bool = False,
    ) -> CallToolResult:
        """Atomic batch of design commands: all or nothing, STALE_REVISION if the project
        moved past expected_revision; regenerates the ui/ modules. commands is a list of
        {"op": ...} objects in the language of the JSON Schema resource
        neutralino://docs/contracts/commands.schema.json (shapes of nodes, functions and
        bindings: neutralino://docs/contracts/design.schema.json); the guide with every op,
        binding trigger/argument/output shapes and a worked example is
        neutralino://docs/design-commands.md (also via search_documentation). A retry with
        the same transaction_id commits once. dry_run=true validates and plans exactly as a
        commit would and writes nothing (revision unchanged). Result: {revision, written:
        [paths whose content changed]}, plus {dry_run: true, design} for a dry run.
        Needs --allow-write; a dry run needs only the read scope."""
        return result(
            "apply_commands",
            project=project,
            expected_revision=expected_revision,
            commands=commands,
            transaction_id=transaction_id,
            dry_run=dry_run,
        )

    @tool
    def validate_project(project: str) -> CallToolResult:
        """{valid, diagnostics: [{code, path, message, severity?}]}; never imports or runs
        project code. Warnings (severity "warning", e.g. STALE_FUNCTION when a function's
        code changed since discover_functions) leave the project valid."""
        return result("validate_project", project=project)

    @tool
    def preview_generation(project: str) -> CallToolResult:
        """What generate_source would write, with conflicts. Writes nothing."""
        return result("preview_generation", project=project)

    @tool
    def generate_source(project: str, force: list[str] | None = None) -> CallToolResult:
        """Regenerate generated files; files changed by the user are conflicts unless named
        in force (replaced) or detached with detach_file (kept). Result: {revision?,
        written: [paths whose content changed]}. Needs --allow-write."""
        return result("generate_source", project=project, force=force)

    @tool
    def detach_file(project: str, paths: list[str]) -> CallToolResult:
        """Designer projects: make generated files (e.g. a ui/ module you edited) your own;
        they stay on disk as they are and are never regenerated or overwritten again (the
        same as neutralino generate --detach). Then write_project_source may edit them.
        Result: {revision, detached: [paths]}. Needs --allow-write."""
        return result("detach_file", project=project, paths=paths)

    @tool
    def read_project_source(
        project: str, path: str, offset: int = 0, max_chars: int = 65536
    ) -> CallToolResult:
        """Bounded UTF-8 read of one project file with its sha256."""
        return result(
            "read_project_source", project=project, path=path, offset=offset, max_chars=max_chars
        )

    @tool
    def write_project_source(
        project: str, path: str, content: str, expected_sha256: str | None = None
    ) -> CallToolResult:
        """Replace one user-owned file; expected_sha256 is the sha256 you read (omit only for
        a new file). Generated files are refused. Needs --allow-write."""
        return result(
            "write_project_source",
            project=project,
            path=path,
            content=content,
            expected_sha256=expected_sha256,
        )

    @tool
    def discover_functions(project: str, target: str) -> CallToolResult:
        """Top-level functions of a project module (target: a project-relative .py path),
        read statically (nothing is imported): {module, path, functions: [descriptor],
        records, diagnostics}. Pass a descriptor to apply_commands' set_function."""
        return result("discover_functions", project=project, target=target)

    @tool
    def run_application(project: str) -> CallToolResult:
        """Start the app (uv run app.py) as an owned job; needs --allow-exec and a desktop
        (DISPLAY/WAYLAND_DISPLAY in the server's environment). There is no screenshot or
        window check over MCP: a running job only shows the process is alive and its log.
        Prerequisites of every job: uv on the server's PATH; without --allow-network jobs
        run offline (UV_OFFLINE=1), so the uv cache must already hold the project's
        dependencies (pytest for tests). Result: {job} as in get_execution_status."""
        return result("run_application", project=project)

    @tool
    def test_application(project: str) -> CallToolResult:
        """Run the project's tests (uv run pytest -q) as an owned job; needs --allow-exec,
        uv on PATH, and offline a uv cache holding pytest and the project's dependencies
        (else start the server with --allow-network). Result: {job}."""
        return result("test_application", project=project)

    @tool
    def build_application(project: str) -> CallToolResult:
        """Build a portable app (uv run neutralino build) as an owned job; needs --allow-exec
        (same uv prerequisites as test_application). When it succeeded, list_artifacts names
        the dist/ outputs. Result: {job}."""
        return result("build_application", project=project)

    @tool
    def stop_application(job_id: str) -> CallToolResult:
        """Cancel an owned job (interrupt, terminate, kill its process group). Result: {job}."""
        return result("stop_application", job_id=job_id)

    @tool
    def get_execution_status(job_id: str | None = None) -> CallToolResult:
        """One owned job ({job}) or all of them ({jobs: [...]}). A job is {id ("j1"...),
        kind (run|test|build), root, argv, pid, status (running|cancelling|succeeded|
        failed|cancelled), exit_code, started (epoch s), duration (s), next (log sequence
        number of the next line), artifacts? (build)}. Jobs, their logs and artifact lists
        live only as long as this server process (the 32 most recent finished jobs are
        kept); a restarted server knows none of them, while files in dist/ stay."""
        return result("get_execution_status", job_id=job_id)

    @tool
    def get_logs(job_id: str, since: int = 0) -> CallToolResult:
        """Redacted log lines of an owned job: {lines: [{seq, stream (stdout|stderr),
        text}], next, dropped, status, exit_code}. A page holds at most 1000 lines with
        seq >= since; call again with since=next until status is no longer running and
        no lines come back. dropped counts older lines the bounded log discarded."""
        return result("get_logs", job_id=job_id, since=since)

    @tool
    def list_artifacts(job_id: str) -> CallToolResult:
        """What a succeeded build job wrote to dist/: {job_id, status, artifacts: [{path
        (absolute), sha256, files}]}. A file's sha256 is of its bytes; a directory's is the
        sha256 of the UTF-8 text of lines "<relative/posix/path> <file sha256>\\n", one per
        regular file, sorted by path (links skipped; at most 10000 files). Kept for the
        server process's lifetime only."""
        return result("list_artifacts", job_id=job_id)

    return server


def serve(policy: Policy, *, skills_extension: bool = False) -> None:
    """Serve on STDIO until the client closes; owned jobs are stopped on exit."""
    service = McpService(policy)
    try:
        build_server(service, skills_extension=skills_extension).run("stdio")
    finally:
        service.close()
