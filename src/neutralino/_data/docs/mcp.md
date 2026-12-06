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
| (none) | read: skills, docs, components, templates, plans, designs, source, diagnostics, `apply_commands` dry runs |
| `--allow-write` | create projects, apply design commands, generate, write source files |
| `--allow-exec` | run, test and build projects as owned jobs (this runs the project's code and tools) |
| `--allow-network` | lets a job's `uv run` resolve and download dependencies; without it jobs run with `UV_OFFLINE=1` |
| `--skills-extension` | also serve the beta skills extension (below) |
| `--workspace` | the folder that holds the projects (required) |
| `--stdio` | the transport; STDIO is the only one |

- Projects are folders relative to the workspace: absolute paths, `..`, and symbolic
  links or junctions on the way are refused (`PERMISSION_DENIED`). Files are relative
  to their project. A `.neutralino` folder (the project's transaction state; in any letter
  case and with trailing dots or spaces too) is never a project and never readable or
  writable through MCP (`PERMISSION_DENIED`).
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
`NOT_FOUND`, `CONFLICT`, `STALE_REVISION`, `PERMISSION_DENIED`, `NOT_ALLOWED`, `LIMIT`,
`TIMEOUT` (the project lock stayed busy: another tool is writing the project; retry),
`IO_ERROR` (the file system refused: permissions, a full disk; the message names the file).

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
| `apply_commands` | write | an atomic batch at `expected_revision`; a retried `transaction_id` commits once; `dry_run` checks without committing and needs only the read scope |
| `validate_project` | read | diagnostics; never imports project code |
| `preview_generation` | read | what `generate_source` would write, conflicts included |
| `generate_source` | write | regenerate; files changed by hand are conflicts unless named in `force` |
| `detach_file` | write | make generated files your own: kept as they are, never regenerated (`neutralino generate --detach`) |
| `read_project_source` | read | one UTF-8 file with its SHA-256, in pages |
| `write_project_source` | write | replace a user file given the SHA-256 you read; generated files, `design/project.json` and `design/manifest.json` are refused (`NOT_ALLOWED`) |
| `discover_functions` | read | a module's functions, parsed, not imported; a Quick GUI module's file only if it is inside the project (no link on the way) |
| `run_application` | exec | start the app as a job (needs a desktop to show a window) |
| `test_application` | exec | `pytest -q` in the project as a job |
| `build_application` | exec | a portable build as a job |
| `stop_application` | exec | cancel a job: interrupt, terminate, then kill its process group |
| `get_execution_status` | read | one job or all: status, exit code, duration |
| `get_logs` | read | a job's redacted log lines from a sequence number |
| `list_artifacts` | read | a build job's output files with SHA-256 |

`written` (from `apply_commands`, `generate_source`) lists only the files whose content
changed. `validate_project` reports warnings (`severity: "warning"`) without making the
project invalid, for example `STALE_FUNCTION` when a function's code changed after
`discover_functions` (signature, body or line): rediscover it and set it again.

Not offered: running a function to inspect it, preview screenshots or any check that a
run job's window is visible (a running job only shows that the process is alive and what
it logged; check the window yourself or with `neutralino run` on a desktop), and a
separate dependency sync (with `--allow-network`, a job's `uv run` syncs).

## The design command language

`apply_commands` takes the ops of the frozen schema
`neutralino://docs/contracts/commands.schema.json` (the document's shapes, bindings
included: `neutralino://docs/contracts/design.schema.json`). The guide
[design-commands.md](design-commands.md) lists every op and the binding trigger,
argument and output shapes, with a worked example. Send a new batch with
`dry_run: true` first: it is validated and planned exactly like a commit (refusals carry
`error.details.diagnostics` with a `path` into the batch) and returns the would-be
`design` and `written` list, while the revision stays unchanged.

## Jobs: prerequisites, lifetime and results

- `uv` must be on the server's `PATH` (the host's environment for the server process).
- Without `--allow-network`, jobs run with `UV_OFFLINE=1`: the uv cache must already hold
  everything the project resolves: `neutralino-python` and its dependencies, `uv_build`
  (the project is built), and `pytest` for `test_application`. Run the project once
  online (`uv sync`), point the server's `UV_CACHE_DIR` at a populated cache, or start the
  server with `--allow-network`.
- To use a local SDK wheel instead of the index, add it to the project's
  `pyproject.toml` with `write_project_source` (read the file first for its sha256):

  ```toml
  [tool.uv.sources]
  neutralino-python = { path = "/absolute/path/neutralino_python-0.4.0-py3-none-any.whl" }
  ```

  There is deliberately no tool argument for this: the file is the project's, and the
  agent edits it like any other source file.
- A run job needs a desktop session (`DISPLAY` or `WAYLAND_DISPLAY`); see above for
  what MCP cannot check about its window.
- Jobs, their logs and artifact lists live in the server process: they end with it (the
  32 most recent finished jobs are kept). A new server knows no earlier job; files the
  build wrote to `dist/` stay on disk.

Result shapes (inside `{"ok": true, ...}`):

| Tool | Result |
|---|---|
| `run_application`, `test_application`, `build_application`, `stop_application` | `{job}` |
| `get_execution_status` | `{job}` for one id, `{jobs: [job]}` without one |
| `get_logs` | `{lines: [{seq, stream, text}], next, dropped, status, exit_code}` |
| `list_artifacts` | `{job_id, status, artifacts: [{path, sha256, files, error?}]}` |

A `job` is `{id, kind, root, argv, pid, status, exit_code, started, duration, next,
artifacts?}`; `status` is `running`, `cancelling`, `succeeded`, `failed` or `cancelled`.
`get_logs` returns at most 1000 lines with `seq >= since`; call it again with
`since = next` until the status is final and no line comes back. `dropped` counts older
lines the bounded log no longer holds. Log text is redacted (tokens, keys).

An artifact is a top-level entry of `dist/` that the build wrote. For a file, `sha256` is
the digest of its bytes. For a directory, it is the SHA-256 of the UTF-8 text made of one
line `<path> <sha256>\n` per regular file below it (path relative to the directory, `/`
separators, sorted; links skipped; at most 10 000 files), and `files` is their number.
To check one: hash every file, build those lines, hash the text. An entry that could not
be read has `sha256` and `files` set to null and `error` naming the file and the reason;
the job's log has the same message ("artifact not hashed: ...").

## MCP-only workflow

The CLI steps of the skills, as tools (`DIR` is the project folder relative to the
workspace):

| CLI | MCP |
|---|---|
| `neutralino templates list` | `list_templates` |
| `neutralino init DIR --template T` | `plan_project`, then `create_project(project=DIR, template=T, plan_id=...)` |
| edit a file | `read_project_source`, then `write_project_source` with the `sha256` you read |
| `neutralino designer` (edit the design) | `get_design`, `apply_commands` (`dry_run` first) |
| `neutralino discover FILE` | `discover_functions(project=DIR, target=FILE)` |
| `neutralino validate` | `validate_project` |
| `neutralino generate` / `--force P` / `--detach P` | `preview_generation`, `generate_source` / `force=[P]` / `detach_file` |
| `neutralino run` | `run_application`, then `get_logs`, `stop_application` |
| `uv run pytest` | `test_application`, then `get_execution_status`, `get_logs` |
| `neutralino build` | `build_application`, then `list_artifacts` |
| `neutralino release`, `neutralino build --mode managed`, `neutralino doctor`, `neutralino runtime` | not offered: ask the user to run them |
| `neutralino skills export`, `neutralino docs export` | the `skill://` and `neutralino://docs/` resources, or `list_skills`, `get_skill`, `search_documentation` |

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
