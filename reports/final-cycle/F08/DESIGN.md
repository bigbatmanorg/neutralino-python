# F08 — MCP, skills and automation: design (Linux only)

Date: 2026-12-06. Spec: `final-cycle/specs/09-mcp-skills.md`; proposed tool inventory
`final-cycle/contracts/mcp-tools.json`; F00 decision: `mcp>=2.3,<3` as the extra `[mcp]`,
lazy import, STDIO, fallback (resources + `list_skills`/`get_skill`) is the supported path,
the beta Skills extension opt-in on protocol 2026-07-28 only. Windows and macOS are
deferred (owner, 2026-12-06). Prototype (evidence, not product code):
`reports/final-cycle/F00/prototypes/mcp_project/`.

## What exists

| Area | Code | Tests |
|---|---|---|
| Knowledge index: every skill/doc/example file with URI, size, SHA-256, `sdk_version` | `development/catalogue.py` (`knowledge_index`, `knowledge_manifest`, `read_resource`, `export_skills`) | `tests/unit/test_knowledge_index.py`, `test_catalogue.py` |
| Skills/docs copied into the package, links and API names checked | `tools/generate_docs.py [--check]` | `test_generate_docs.py` |
| One generation planner | `development/generator.py` `plan_package`, used by `templates.scaffold_template` | `test_generator.py`, `test_cli_templates.py` |
| Design transactions: lock, journal, `expected_revision`, `STALE_REVISION`, idempotent token, drift detection | `development/project.py`, `development/design_project.py` (`apply`, `generate`, `plan`, `validate`) | `test_project_txn.py`, `test_design_project.py` |
| Designer working document, `external()` change detection, `save()` → `CONFLICT/STALE_REVISION` | `designer/_service.py` | `tests/unit/designer/*` |
| Owned jobs (run/test/build), bounded redacted logs, cancel, artifacts | `development/jobs.py` `JobManager` | `test_jobs.py` |
| Static function discovery | `development/discovery.py` `discover` | `test_discovery.py` |

Gap: no MCP server in `src/`, no `mcp` dependency, no `neutralino mcp` command; the skills
describe the old `init` options (5 templates, 3 features), and have no routing for the
F02–F06 work (app templates and features, Designer, jobs and testing, Terminal, streaming,
LogViewer) or for MCP.

## F08-01 Skills and docs parity

Smallest change: edit the canonical `skills/` (no parallel MCP text), regenerate with
`tools/generate_docs.py`.
- `neutralino-python`: routing rows for templates/features, Designer, MCP; current `init`
  synopsis in `references/cli.md` (plus `templates`, `designer`, `mcp`).
- New focused references (no new skills, no duplicated docs): 
  `neutralino-python/references/projects-designer-testing.md` (templates, features,
  designer project flow, generate/validate, testing, jobs),
  `neutralino-app-patterns/references/terminal-and-processes.md`,
  `neutralino-app-patterns/references/streaming-and-logs.md`.
- `neutralino-packaging/references/templates-and-config.md`: current templates/features.
- `docs/mcp.md`: server setup, permissions, tool list, client compatibility.
- Version match: a test asserts exported skill bytes == `skills/` == MCP resource bytes,
  and that the MCP manifest names the installed `neutralino.__version__`.

## F08-02 MCP server (`src/neutralino/mcp/`)

- `_service.py` (no `mcp` import, unit-testable): `Policy(workspace, allow_write,
  allow_exec, allow_network)` and `McpService` with one method per tool returning a dict
  (`{"ok": true, ...}` or `{"ok": false, "error": {code, message, details}}`).
- `server.py`: builds an `mcp.server.mcpserver.MCPServer`, imports `mcp` lazily; a missing
  extra exits 4 with `pip install "neutralino-python[mcp]"`.
- CLI: `neutralino mcp --workspace DIR [--allow-write] [--allow-exec] [--allow-network]
  [--skills-extension]` (STDIO only; `--stdio` accepted for the documented config).
  One small additive hook in `cli.py` (parser + lazy dispatch).

Scope rules (every call): `project` is a path relative to `--workspace` (no absolute, no
`..`, no symlink/junction among its parts, via `files.relative_inside`/`check_parents`);
file paths inside a project go through `project.check_rel` (refuses `.neutralino/`) and
`files.check_target`. Write and exec are fixed at launch; there is no per-call escalation.
Exec jobs run `uv run --project ROOT ...` with `UV_OFFLINE=1` unless `--allow-network`
(network is separately authorized). No URL fetch, no shell, no eval.

| Tool | Scope | Shared code |
|---|---|---|
| `get_capabilities` | read | version, policy, protocol, tool list |
| `list_skills`, `get_skill` | read | `catalogue.list_skills`, `knowledge_index`, `read_resource` |
| `search_documentation` | read | lexical search over the indexed skills and docs |
| `list_components`, `describe_component` | read | `catalogue` |
| `list_templates` | read | `apptemplates.list_templates`, `features.FEATURES` |
| `plan_project` | read | `ApplicationSpec.create` + `generator.plan_package` (paths, owners, sizes, digest) |
| `create_project` | write | `templates.scaffold_template` (same planner) into an empty folder |
| `get_project` | read | kind (designer / code-managed), revision, `changed_files`, pending |
| `get_design` | read | `DesignProject.load` + manifest revision |
| `apply_commands` | write | `DesignProject.apply` (atomic, `expected_revision`, token) |
| `validate_project` | read | `DesignProject.validate` / `generator.plan_project` diagnostics |
| `preview_generation` | read | `DesignProject.plan` / `generator.plan_project` |
| `generate_source` | write | `DesignProject.generate` / `generator.apply_project` |
| `read_project_source` | read | bounded, paginated by byte offset, SHA-256 |
| `write_project_source` | write | `files.safe_write`, needs the prior SHA-256 (or absent), refuses generated files |
| `discover_functions` | read | `discovery.discover` (static) |
| `run_application`, `test_application`, `build_application` | exec | `JobManager.start` |
| `stop_application` | exec | `JobManager.cancel` |
| `get_execution_status`, `get_logs`, `list_artifacts` | read | `JobManager.get/list/log`, job artifacts |

Not implemented (deviation, recorded in the README): `inspect_function_runtime`,
`render_preview` (needs a window) and `sync_dependencies` (no `sync` job kind in
`JobManager`; with `--allow-network` the `uv run` of an exec job syncs).

Resources: every `knowledge_index` skill and doc file (exact bytes, `meta` with SHA-256),
plus `neutralino://manifest` (the knowledge manifest with `sdk_version`). Server shutdown
calls `JobManager.close()` (owned jobs only). The SDK's stdio transport diverts fd 1 to
stderr while serving; jobs capture their children's output.

## F08-03 Skills extension

Port the F00 `Extension` (`io.modelcontextprotocol/skills`, `skills/list`, `skills/get`)
behind `--skills-extension`, bound to protocol 2026-07-28 only; nothing is advertised
otherwise. The fallback is always on. Tests: an extension-aware SDK client (advertises the
extension on 2026-07-28), a legacy client (2025-11-25), and a client without resources
(tools only). Client matrix in `docs/mcp.md`: only the `mcp` 2.3.0 SDK client is verified;
every real host (Claude Code, Codex, ...) is labelled not verified.

## F08-04 Headless and live editing

Tests through a real STDIO session: create a designer project, `get_design`,
`apply_commands`, `validate_project`, `preview_generation`/`generate_source`; a
code-managed app template: create, `write_project_source`, `test_application` and
`build_application` with `--allow-exec` (offline), job status/logs/stop. Live editing: a
`DesignerService` opens the project, MCP commits a batch, the service's `external()`
reports the change and its `save()` of local edits is refused with
`CONFLICT/STALE_REVISION`; an MCP batch with an old `expected_revision` is refused with
`STALE_REVISION`. No change to `designer/_service.py` is needed.
