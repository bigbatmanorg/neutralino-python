# Coding agents over MCP: `neutralino mcp`

`neutralino mcp` is a local [Model Context Protocol](https://modelcontextprotocol.io)
server on stdin/stdout. A coding agent that has only this server configured can find the
SDK's skills and docs, create and edit projects, and run, test and build them. It uses
the same code as the CLI and the Designer: one generation planner, the design
transactions with revisions, static function discovery and the owned job manager.

```sh
pip install "neutralino-python[mcp]"          # the official MCP Python SDK (mcp>=2.3,<3)
neutralino mcp --workspace ~/projects          # read-only
neutralino mcp --workspace ~/projects --allow-write --allow-exec
```

Host configuration (the usual `mcpServers` form; the command is the one above):

```json
{
  "mcpServers": {
    "neutralino": {
      "command": "uvx",
      "args": ["--from", "neutralino-python[mcp]", "neutralino", "mcp", "--stdio",
               "--workspace", "/home/user/projects"]
    }
  }
}
```

Generated apps do not depend on MCP; only the tool that serves agents does.

## Permissions

The user chooses them when starting the server; no tool call can grant more.

| Option | Allows |
|---|---|
| (none) | read: skills, docs, components, templates, plans, designs, source, diagnostics |
| `--allow-write` | create projects, apply design commands, generate, write source files |
| `--allow-exec` | run, test and build projects as owned jobs (this runs the project's code and tools) |
| `--allow-network` | lets a job's `uv run` resolve and download dependencies; without it jobs run with `UV_OFFLINE=1` |
| `--skills-extension` | also serve the beta skills extension (below) |
| `--workspace` | the folder that holds the projects (required) |
| `--stdio` | the transport; STDIO is the only one |

- Projects are folders relative to the workspace: absolute paths, `..`, and symbolic
  links or junctions on the way are refused (`PERMISSION_DENIED`). Files are relative
  to their project; `.neutralino/` is never readable or writable through MCP.
- There is no shell, eval or URL-fetch tool. Jobs run exactly `uv run --project ROOT
  app.py`, `... pytest -q` or `... neutralino build`.
- The server runs with your rights. The scopes stop an agent's mistakes; they are not a
  sandbox. Tool annotations (read-only, destructive) describe the tools; enforcement is
  the server's, never the host's.
- Only jobs this server started are signalled; they are stopped when the server exits.
- The protocol stream is stdout only. While serving, the SDK points file descriptor 1 at
  stderr, so a stray `print` cannot corrupt it; jobs capture their children's output.

## Tools

Every tool returns `{"ok": true, ...}` or `{"ok": false, "error": {"code", "message",
"details"}}` as structured content (and the same JSON as text). Codes: `INVALID_ARGUMENT`,
`NOT_FOUND`, `CONFLICT`, `STALE_REVISION`, `PERMISSION_DENIED`, `NOT_ALLOWED`, `LIMIT`.

| Tool | Scope | Does |
|---|---|---|
| `get_capabilities` | read | SDK version, the server's policy, every tool and whether it is enabled |
| `list_skills` | read | the skills with each file's URI, size and SHA-256 (paginated) |
| `get_skill` | read | the exact text of one skill file, in pages (`offset`, `next_offset`) |
| `search_documentation` | read | matching lines of the skills and docs, with their URI |
| `list_components` | read | UI components by name or family |
| `describe_component` | read | one component's contract: props, events, slots, examples |
| `list_templates` | read | templates and features of `create_project` |
| `plan_project` | read | every file `create_project` would write, and a `plan_id` |
| `create_project` | write | a uv project in an empty folder; a changed `plan_id` is `STALE_REVISION` |
| `get_project` | read | kind (`designer`, `code`), revision, files changed outside, file list |
| `get_design` | read | a designer project's design document and revision |
| `apply_commands` | write | an atomic batch at `expected_revision`; a retried `transaction_id` commits once |
| `validate_project` | read | diagnostics; never imports project code |
| `preview_generation` | read | what `generate_source` would write, conflicts included |
| `generate_source` | write | regenerate; files changed by hand are conflicts unless named in `force` |
| `read_project_source` | read | one UTF-8 file with its SHA-256, in pages |
| `write_project_source` | write | replace a user file given the SHA-256 you read; generated files are refused |
| `discover_functions` | read | a module's functions, parsed, not imported; a Quick GUI module's file only if it is inside the project (no link on the way) |
| `run_application` | exec | start the app as a job (needs a desktop to show a window) |
| `test_application` | exec | `pytest -q` in the project as a job |
| `build_application` | exec | a portable build as a job |
| `stop_application` | exec | cancel a job: interrupt, terminate, then kill its process group |
| `get_execution_status` | read | one job or all: status, exit code, duration |
| `get_logs` | read | a job's redacted log lines from a sequence number |
| `list_artifacts` | read | a build job's output files with SHA-256 |

Not offered yet: running a function to inspect it, preview screenshots, and a separate
dependency sync (with `--allow-network`, a job's `uv run` syncs).

## Editing while the Designer is open

`apply_commands` commits a transaction, exactly like a Designer save. An open Designer
notices the new revision on disk ("changed on disk") and refuses to save over it; the
user reloads or saves first. A batch at an old `expected_revision` is refused with
`STALE_REVISION`: read the design again (`get_design`) and redo the change. Hand edits
of generated files are never overwritten silently.

## Skills and docs

Every skill file is a read-only resource `skill://<skill>/<path>` and every doc
`neutralino://docs/<path>`, each with its SHA-256 in `_meta` (`neutralino/sha256`).
`neutralino://manifest` lists them all with the SDK version. They are byte for byte the
files of `neutralino skills export` and `neutralino docs export` of the same installed
version. Start with `skill://neutralino-python/SKILL.md`; the server's instructions say so.

Hosts that do not read resources use the tools `list_skills`, `get_skill` and
`search_documentation`: this fallback always works and returns the same bytes.

With `--skills-extension` the server also offers the beta extension
`io.modelcontextprotocol/skills` (`skills/list`, `skills/get` with SHA-256 digests), but
only to a client that negotiates protocol 2026-07-28. On older protocol versions it is not
advertised and the methods do not exist. The extension is not in a released `mcp` SDK
yet; this server implements it as a small custom extension.

## Client compatibility

| Client | Protocol | Resources | Fallback tools | Skills extension | Status |
|---|---|---|---|---|---|
| `mcp` 2.3.0 Python SDK client, `mode="auto"` | 2026-07-28 | yes | yes | yes, when the client advertises it and the server has `--skills-extension` | Verified (`tests/unit/agent_mcp`, Linux) |
| `mcp` 2.3.0 Python SDK client, `mode="legacy"` | 2025-11-25 | yes | yes | not offered (correct) | Verified (Linux) |
| A client that only calls tools | either | not used | yes | no | Verified (Linux) |
| Claude Code, Codex, other agent hosts | | | | | Not verified |

Not verified: Windows and macOS, and any real agent host. Whether a host loads skills by
itself is up to the host; do not rely on it, the fallback tools are always there.
