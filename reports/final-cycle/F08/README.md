# F08 — MCP, skills and automation (Linux)

Date: 2026-12-06. Linux only (owner decision 2026-12-06: Windows and macOS deferred).
Design: `DESIGN.md` in this folder. Not pushed, no tag, nothing published.

## Commits

| Commit | What |
|---|---|
| `a1118dd` | `[mcp]` extra `mcp>=2.3,<3` and the dev dependency (uv.lock: mcp 2.3.0) |
| `9a16de0` | F08 design |
| `d970084` | `neutralino.mcp._service`: scoped tool service over the shared SDK operations |
| `3a6af19` | `neutralino mcp` STDIO server (official SDK), resources, opt-in skills extension, CLI command |
| `d6128f2` | Headless and live editing tests (STDIO + DesignerService, jobs) |
| `3865df6` | Skills/docs parity: three new references, current `init` synopsis, `docs/mcp.md`, regenerated `_data` |
| `778ce12` | Lazy-import test: only the server imports `mcp` |

## Acceptance

| Id | Status | Evidence |
|---|---|---|
| A-F08-01 skills and guidance, version-matched resources | **Verified** (Linux) | `test_read_only_session_serves_exact_skills[auto,legacy]`: all 39 skill files are byte-identical in `skills/`, `neutralino skills export` and MCP `resources/read`, with matching SHA-256 in `_meta`; `neutralino://manifest` names `neutralino.__version__` and equals `knowledge_index()`. `test_skills_guidance.py` pins the `init` synopsis to the parser, every template and feature to the packaging reference, every reference to a link from its SKILL.md, the entry skill's routing, and the `docs/mcp.md` tool table to `TOOLS`. `tools/generate_docs.py --check` passes (its code-block checks cover the new Python examples). |
| A-F08-02 STDIO, fallback, shared operations, scopes, no shell | **Verified** (Linux) | `test_stdio.py` drives `python -m neutralino mcp` with the `mcp` 2.3.0 client through a tee: every stdout line is JSON-RPC; the tool list equals `TOOLS` with read-only annotations matching scope; write/exec without the launch flag give `PERMISSION_DENIED` naming the flag; workspace escapes (`..`, absolute, symlink, NUL) refused (`test_project_paths_stay_in_the_workspace`, 7 cases; file paths incl. `.neutralino/`, `\\`, symlinked dirs). Missing extra: exit 4 with the install hint. Tools call `plan_package`/`scaffold_template`, `DesignProject.apply/plan/generate/validate`, `generator.plan_project/apply_project`, `discovery.discover`, `JobManager`. No shell/eval/URL tool (`test_tool_scopes_have_no_generic_shell`). |
| A-F08-03 extension negotiation, explicit fallback, client matrix | **Verified for the SDK client**; real hosts **Not verified** | `test_skills_extension_is_negotiated_only_where_supported`: extension-aware client on 2026-07-28 sees `io.modelcontextprotocol/skills`, `skills/list` digests match the index, unknown skill is -32602; legacy 2025-11-25 handshake: not advertised, `skills/list` is -32601, `get_skill` fallback works; without `--skills-extension` never advertised. `test_tools_only_fallback_gives_the_same_bytes`: tools-only host reassembles every skill file byte for byte via paged `get_skill`. Matrix in `docs/mcp.md`. |
| A-F08-04 headless and live editing, jobs, stale conflicts | **Verified** (Linux) | `test_projects.py`: designer project create (plan_id checked), `apply_commands` with idempotent `transaction_id`, `STALE_REVISION`, diagnostics on invalid commands, validate/preview/generate, a hand-edited generated file is a conflict until `force`; an open `DesignerService` reports `external() == {changed: True, disk_revision: 2}` after an MCP batch and its save is refused `CONFLICT/STALE_REVISION`, after reload its own save makes the next stale MCP batch fail; code-managed app: hash-checked write, offline test job (the test asserts `UV_OFFLINE=1`), stop of a running job → `cancelled`, build job with artifacts. Installed tool run: `evidence/installed-wheel-mcp-run.json` (see below). |

Installed-tool run (Verified, Linux, CPython 3.13): a wheel built from this checkout with
`uv build --wheel` (working tree at `778ce12` plus the F07 worker's uncommitted
`development/packaging.py`/`managed.py` edits, which MCP does not use), installed offline
with `[mcp]` into a fresh venv; the installed `neutralino mcp` in an empty workspace: get
capabilities and the entry skill, create a `blank` app, edit `hello/app.py` by hash,
validate, generate, create a designer project, apply a batch (revision 1 → 2), validate;
`test_application` (`uv run --project ... pytest -q`, offline) succeeded; `build_application`
succeeded with one artifact. A second session with the hidden `--interpreter current` built
too; its test job failed with "No module named pytest", which is correct (the tool venv has
no pytest). The generated project's `uv run` resolved `neutralino-python` 0.3.0 from the uv
cache (the published release, not this wheel).

## Tests run

- `tests/unit/agent_mcp`: 30 tests (service 16, stdio 5, projects 3, guidance 6), all
  passed, about 16 s.
- Last run on `778ce12`: `pytest -n 4 tests/unit/agent_mcp tests/unit/test_cli.py
  tests/unit/test_generate_docs.py tests/unit/test_knowledge_index.py
  tests/unit/test_catalogue.py tests/unit/designer/test_service.py`: 112 passed, 0 failed,
  0 skipped.
- Also run during the work: `test_development_boundary`, `test_inventory_tools`,
  `test_api_mapping`, `test_installed_package` (322 passed), `test_inventory_tools`,
  `test_reports`, `maintenance`, `test_cli_templates`, `test_knowledge_index` (191 passed),
  `test_features`, `test_explorer_app` (in a 338-passed run).
- Generators: `generate_docs.py --check`, `generate_catalogue.py --check`,
  `generate_api.py --check`, `generate_explorer.py --check`, `author_inventory.py --check`,
  `freeze_coverage.py --check`, `close_coverage.py --check`: all pass.
- ruff format/check and pyright (strict config): 0 errors on `src/neutralino/mcp`,
  `src/neutralino/cli.py`, `tests/unit/agent_mcp`.
- The full gate (`tools/check_all.sh`) was not run (phase gate, coordinator's).

## Deviations

- Not implemented from the proposed inventory: `inspect_function_runtime`,
  `render_preview` (needs a window) and `sync_dependencies` (`JobManager` has no sync kind,
  and `development/jobs.py` changes were out of scope). With `--allow-network`, a job's
  `uv run` syncs; without it, jobs get `UV_OFFLINE=1`. Documented in `docs/mcp.md`.
- `apply_commands` takes typed arguments (`expected_revision`, `commands`,
  `transaction_id`) and fills `project_id` from the design instead of a raw envelope.
- The MCP transaction origin is not written into the manifest (no hook in
  `DesignProject.apply`); the Designer sees the new revision, not that it came from MCP.
- `cli.py` got one additive command (`mcp`, with a hidden `--interpreter` used by tests).
  `designer/_service.py` was not changed.
- Test directory is `tests/unit/agent_mcp/` (a `tests/unit/mcp` package name would risk
  shadowing the `mcp` SDK).
- `search_documentation` is a simple lexical scan (first matching line per file), no index.

## Not verified

- Any real agent host (Claude Code, Codex, ...) and the MCP-only / skills-only coding-agent
  trial required by the spec: **Blocked** (no host configured in this run; not fabricated).
- Windows and macOS (deferred by the owner).
- `run_application` showing a real window (only its job plumbing is shared with
  test/build; no window was opened through MCP).
- The beta skills extension against an independent implementation: there is none in a
  released SDK; only our own client request types were used.
- Behaviour with more than one MCP server or Designer writing at once beyond the
  two-party stale-revision cases tested here (the transaction layer's own race tests are
  F04 evidence).
