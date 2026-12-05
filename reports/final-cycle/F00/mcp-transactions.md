# F00-06: MCP server, project transactions, one service for three adapters

Probe for acceptance entry A-F00-06. Revision `c6ae4bd` (0.3.0) plus the uncommitted
`final-cycle/` drafts, on Linux x86_64 (Debian, kernel 6.12, CPython 3.11.18), 2026-12-05.
This is research code under `reports/final-cycle/F00/prototypes/mcp_project/`. Nothing
under `src/`, `tests/`, `tools/`, `skills/`, `renderer/` or the project's dependency files
was changed. Third-party packages were installed only into the throwaway venv
`<scratch>/mcp-venv` (mcp 2.3.0, the repository
installed editable, and pytest for the RPC helpers).

Status words: **Verified** (ran here, result seen), **Failed**, **Not run**, **Blocked**.
"Reported" marks a fact taken from an upstream document and not checked by running it.

## Summary of verdicts

| # | Item | Verdict | Evidence |
|---|---|---|---|
| 1 | Official Python SDK: latest stable is `mcp` 2.3.0 (MIT). Python >=3.10. v2 is stable now; no newer pre-release | Verified | `logs/mcp-pypi-facts.log`, `logs/mcp-ext-skills-facts.log` |
| 1 | Installed 2.3.0 has **no** Skills extension API (no `skills/list`, `skills/get`, no `mcp/server/skills.py`). It does have the generic extension framework (SEP-2133) | Verified | `logs/mcp-skills-ext-grep.log` |
| 1 | Skills support is merged into python-sdk `main` (PR #3485, merged 2026-10-11, after 2.3.0) but not released. The v2 docs page already documents `mcp.server.skills.Skills` | Verified (gh, docs page) | `logs/mcp-ext-skills-facts.log` |
| 2 | STDIO server on the SDK: instructions, 36 skill resources with exact bytes, 1 resource template, 6 tools; SDK client over a real subprocess, on both the legacy handshake (2025-11-25) and the 2026-07-28 `server/discover` path | Verified, 184 checks passed, 0 failed | `logs/mcp-client-linux.log`, `logs/mcp-trace-*.log` |
| 2 | Hash parity: 36/36 skill files identical in `skills/`, `uv run neutralino skills export`, and the MCP resource (read and meta) | Verified | `logs/mcp-skill-hash-parity.log`, `logs/mcp-client-linux.log` |
| 2 | Clean stdout: logging, `print()` and a child process writing to stdout all go to stderr; every server stdout line was JSON-RPC 2.0 (0 bad lines in 9 sessions). A negative control (a print before the server starts) was detected | Verified | `logs/mcp-client-linux.log`, `logs/mcp-trace-readonly-auto.log`, `logs/mcp-trace-negative.log` |
| 2 | Permissions: writes refused without `--allow-write`; 11 path escapes refused per session (`..`, absolute, `C:\`, ADS `:`, symlinked dir, symlink inside the project, symlinked file); `file://` and `skill://../` resources refused | Verified (symlinks); junctions Not run | `logs/mcp-client-linux.log` |
| 2 | Beta Skills extension, implemented as a custom SDK `Extension`: advertised and served only on 2026-07-28. The legacy handshake gets no advertisement and gets -32601 | Verified with the SDK client only | `logs/mcp-trace-skillsext-auto-1.log`, `logs/mcp-trace-skillsext-legacy-1.log` |
| 2 | A real extension-aware host (Claude Code, VS Code, MCP Inspector) | Not run | upstream matrix is reported only |
| 3 | Cross-process lock: `fcntl.flock` blocks a second process and is released by the kernel when the holder is killed. The O_EXCL lock file stays stale after a kill (10/10) | Verified on Linux; `msvcrt.locking` Not run | `logs/tx-linux.log` |
| 3 | Journaled 3-file commit with kill injection at 7 transitions × 2 variants × 10 runs: 140 kills, 0 mixed generations after recovery, 0 external edits overwritten, exactly-once on retry | Verified, 1150 checks passed, 0 failed | `logs/tx-linux.log` |
| 3 | Stale revision (10/10), 2 concurrent writers × 50 rounds (exactly one commit each time: 50/50), idempotent replay (10/10), token reuse gives CONFLICT (10/10), external edit gives CONFLICT (10/10) | Verified | `logs/tx-linux.log` |
| 4 | One service function behind CLI, MCP and `Application.expose` RPC: 9 scenarios, results identical across all three adapters | Verified (RPC in-process with the `tests/unit/test_rpc.py` FakeHost); real runtime window Not run | `logs/mcp-adapters-linux.log` |
| 5 | Scripts run with `python -I`, no fork, subprocess kills, platform branches for locks and links | Written for Windows; **Not run on Windows** | coordinator to run on the lab |

## 1. MCP SDK facts

- **PyPI** (`logs/mcp-pypi-facts.log`, queried 2026-12-05): `mcp` info.version **2.3.0**,
  uploaded 2026-10-02, licence MIT, `Requires-Python >=3.10` (so 3.11+ is covered).
  Release order: 2.0.0a1–rc1 (June–July 2026), 2.0.0 (2026-07-28), 2.0.1, 2.1.0/2.1.1,
  2.2.0, 2.3.0. The v1 line is still maintained (1.29.0, 1.29.1, 1.30.0 on 2026-09-07).
  There is no pre-release after 2.3.0. None are yanked. Wheel
  `mcp-2.3.0-py3-none-any.whl` sha256 `dd0c44c0…2b377`, 368,664 bytes.
- **Exact pin probed:** `mcp==2.3.0`. It brings `mcp-types==2.3.0` (MIT), which holds the
  `_v2025_11_25` and `_v2026_07_28` wire models.
- **Transitive install** into a clean 3.11 venv: 28 distributions, **29.5 MiB** in
  site-packages. The largest are cryptography 51.0.1 (15.1 MiB), pydantic-core
  (5.3 MiB), pydantic (1.9 MiB), mcp (1.2 MiB) and rpds-py (1.0 MiB). Licences: MIT,
  BSD-3-Clause, Apache-2.0, `Apache-2.0 OR BSD-3-Clause` (cryptography), MIT-0 (cffi) and
  PSF-2.0 (typing_extensions). There is no copyleft. Full list with versions and sizes:
  `logs/mcp-install.log`. HTTP/auth dependencies (starlette, uvicorn, sse-starlette,
  httpx2, pyjwt[crypto]) are unconditional, even for a STDIO-only server. `pywin32>=311`
  is added on Windows (not measured).
- **Import cost:** `import mcp` / `mcp.server.mcpserver` takes about 0.49–0.53 s; `import
  neutralino` takes about 0.08 s. Importing `neutralino`, `neutralino.cli` or
  `neutralino.devtools` does not load `mcp` (`logs/mcp-import-cost.log`). Lazy import
  behind an `[mcp]` extra is therefore needed, not just tidy.
- **Skills extension status:**
  - The installed 2.3.0 has no Skills API: a grep for `io.modelcontextprotocol/skills`,
    `skills/list`, `skills/get` and `resources/directory` in `mcp` and `mcp_types` finds
    nothing (`logs/mcp-skills-ext-grep.log`).
  - It does ship the SEP-2133 `mcp.server.extension.Extension` framework (tools,
    resources, additive `MethodBinding`s with `protocol_versions`) and
    `mcp.client.extension.advertise`. The prototype uses these.
  - python-sdk PR #3485 "Add `Skills` extension" was merged 2026-10-11, after the 2.3.0
    release. PR #3795 (filesystem provider) is still open.
  - The v2 docs page (`py.sdk.modelcontextprotocol.io/v2/api/mcp/server/skills/`)
    documents `mcp.server.skills.Skills(list_skills, get_skill, read_directory=None)`
    with no version note. **The documentation is ahead of the release.**
- **ext-skills repository** (`logs/mcp-ext-skills-facts.log`):
  - `modelcontextprotocol/ext-skills`, Apache-2.0, HEAD `c040fe23` (2026-11-29).
  - Release `v0.1.0` (2026-11-20) is marked **prerelease**.
  - The spec `specification/beta/skills.mdx` is "Beta" and targets base protocol
    **2026-07-28 or later**.
  - A server that declares the extension must implement `skills/list` and `skills/get`
    and must also declare `resources`.
  - The `Skill` entry carries the verbatim frontmatter and a full file manifest with
    `sha256:` digests and sizes.
  - Its `docs/implementations.md` says the Python SDK has it "merged but not yet
    released". It lists Claude Code (beta since v2.1.331), Claude, VS Code 1.147+ and
    the MCP Inspector (partial) as hosts. Those host statuses are **Reported**, not
    verified here.

## 2. STDIO server prototype

Files: `mcp_server.py` (server), `service.py` (all decisions), `stdio_tee.py` (a proxy
that keeps the exact server stdout plus a two-way trace), `mcp_client_test.py` (SDK
`mcp.Client` over `StdioServerParameters`).

- **Surface:**
  - Concise `instructions`. They point to `skill://neutralino-python/SKILL.md` and the
    fallback tools, and list the error codes.
  - 36 `TextResource`s `skill://<skill>/<path>`. Their exact bytes come from
    `neutralino._catalog` (the same source as `skills export`). Metadata:
    `neutralino/sha256` and size. For SKILL.md, the name and description come from the
    frontmatter.
  - One resource template, `neutralino://skills/{name}/manifest`.
  - Tools: `list_skills`, `get_skill`, `inspect_project`, `validate`,
    `read_project_source` (all readOnly) and `apply_commands` (readOnly=false,
    idempotent).
  - Tool results are `CallToolResult`, with the service dict as `structuredContent`
    plus JSON text and `isError` set when `ok` is false.
- **Sessions run** (each against a fresh server process): read-only and write, each on
  `mode="legacy"` (initialize, negotiated 2025-11-25) and `mode="auto"` (discover,
  negotiated 2026-07-28). Also the Skills extension with and without the client
  advertising it, on both modes; no extension; and the negative control. Result:
  184 checks passed, 0 failed, 9.1 s.
- **Hash parity** (Verified): all 36 skill files are byte-identical in canonical
  `skills/<name>/…`, in `uv run --frozen neutralino skills export DIR`, in
  `resources/read` text (UTF-8) and in the resource metadata digest
  (`logs/mcp-skill-hash-parity.log`; checked again inside each read-only session). The
  top-level `skills/README.md` belongs to no skill and is neither exported nor served.
- **Stdout cleanliness** (Verified):
  - SDK 2.3.0's `stdio_server()` keeps the wire on a private duplicate of fd 1 and points
    fd 1 at stderr (and fd 0 at /dev/null) while it serves (source:
    `mcp/server/stdio.py`).
  - Observed: the `noise_probe` tool logged, called `print()` and ran a child writing to
    stdout. All three markers appeared only in the server's stderr. In 9 sessions every
    raw stdout line parsed as a JSON-RPC 2.0 object, and the session kept working
    afterwards.
  - Negative control: a `print()` **before** `run("stdio")` lands on the wire. The check
    caught it (the one non-JSON line was `NOISE-EARLY marker`), and the SDK client
    skipped that line and went on.
  - Consequence: the production entry point must not write to stdout before the
    transport starts, and must not import modules that print at import time.
- **Permissions** (Verified): a read-only launch gives `PERMISSION_DENIED` on
  `apply_commands`, and the revision does not change. There is no per-call escalation.
  The adapter passes the launch flag and `service.py` decides. These are refused with
  `PERMISSION_DENIED`, 11 per read-only session:
  - project `../outside`, an absolute path, `app/../../outside` and `C:\Windows`;
  - source paths `../../outside/secret.txt`, `/etc/hosts` and
    `design/project.json:stream`;
  - `get_skill` with a `../` path;
  - a symlinked workspace directory, a symlinked directory inside the project and a
    symlinked file inside the project.

  `file:///etc/passwd` and `skill://neutralino-ui/../../etc/passwd` raise an MCP error
  (unknown resource). Link checks reuse `neutralino.devtools._check_parents`,
  `_check_target` and `_read_regular`. Windows junctions use the same code path
  (`_is_link` knows reparse points) but were **Not run**.
- **Skills extension (beta)** (Verified with the SDK client only):
  - `SkillsExtension(Extension)` advertises `io.modelcontextprotocol/skills: {}` (no
    `directoryRead`). It serves `skills/list` (9 entries, 36 manifest digests, all equal
    to the resource digests) and `skills/get`; an unknown URI gives -32602.
  - Observed SDK behaviour: on a 2025-11-25 `initialize` the server's capabilities have
    no `extensions` key (`mcp_types._v2025_11_25` has no such field), so the extension
    cannot be advertised there. The methods are therefore bound with
    `protocol_versions={"2026-07-28"}`; on the legacy handshake `skills/list` returns
    -32601.
  - Without `--skills-extension` nothing is advertised and `skills/list` returns -32601.
    Whether the client advertises the extension made no difference to the server.
  - Frontmatter is parsed as flat `key: value`, which is all the nine canonical skills
    use. The spec asks for verbatim YAML-as-JSON, which needs a YAML parser that `mcp`
    does not bring.
- **Not covered:**
  - The SDK `MCPServer` returned all 36 resources in one `resources/list` page, so
    resource pagination was not exercised. `list_skills` has its own cursor.
  - Progress, cancellation, long jobs and the exec permission were out of scope for this
    probe.

## 3. Project transactions (stdlib plus the SDK's own path guards)

Files: `projlock.py`, `txn.py`, `tx_child.py` (a subprocess writer or lock holder) and
`tx_test.py`.

- **Layout:** the project holds `design/project.json`, `src/app/generated_ui.py` and
  `generated/manifest.json`. Under `.neutralino/` it keeps `state.json` (revision, file
  digests, up to 64 idempotency records), `lock` and `lock.owner`, and
  `txn/<id>/{journal.json,staged/,backup/}`.
- **Commit order, all under the project lock:**
  1. Recover leftovers; refuse with CONFLICT if a blocked journal remains.
  2. Check the idempotency token: the same request digest returns the stored result; a
     different digest gives CONFLICT.
  3. Check `expected_revision` (STALE_REVISION).
  4. Check that every managed file's digest still matches `state.json` (external edit
     gives CONFLICT). This happens before building, because the builder reads the design.
  5. Build the new files from the locked state.
  6. Stage the new bytes and back up the old bytes, with fsync of each file and of the
     directory on POSIX.
  7. Write the journal as PREPARED, then as APPLYING.
  8. For each file, re-check its digest, then `os.replace` from staging.
  9. Write `state.json`. This is the commit point, and it is written last.
  10. Write the journal as COMMITTED and delete the transaction directory.
- **Recovery:**
  - With no journal, staging is discarded.
  - PREPARED, or APPLYING with the old revision published, rolls back.
  - APPLYING with the new revision published, or COMMITTED, rolls forward or cleans up.
  - A file whose digest is neither old nor new is **never written**. The conflict is
    reported, and the journal is kept and marked blocked.
- **Probe design:** a real subprocess writer reaches a transition (`NPTX_PAUSE_AT`),
  prints `REACHED <point>`, and the parent kills it with `Popen.kill()` (SIGKILL;
  TerminateProcess on Windows).
- **Found during the probe and fixed in the prototype:** the first version checked
  digests only of the files about to be written. An external edit that broke the design
  JSON then crashed the builder. The engine now checks all managed files first, and
  `inspect_project` reports an unreadable design as `design_error` instead of raising.

Results from `logs/tx-linux.log`: `--repeat 10 --rounds 50`, 40.2 s, **1150 checks
passed, 0 failed**.

| Kill point | Files on disk at kill | Recovery result (clean, 10 runs) | External edit of `design/project.json` after kill (10 runs) |
|---|---|---|---|
| staged_partial | old | rolled back to old 10/10; retry commits exactly once | edit kept 10/10; no journal yet; retry CONFLICT 10/10 |
| prepared | old | old 10/10 | edit kept; recovery reports conflict and blocks 10/10; retry CONFLICT |
| applying | old | old 10/10 | same as prepared |
| applied_1 | **mixed** (1 of 3 replaced) | old 10/10 | edit kept; conflict reported; others old 10/10 |
| applied_all | new (state not published) | old 10/10 | edit kept; conflict reported; others old 10/10 |
| published | new | **new** 10/10 (rolled forward) | edit kept; conflict reported; others new 10/10 |
| committed | new | new 10/10 (cleanup) | edit kept; retry with the same token returns the stored result (no write) 10/10 |

The clean runs at every point also check that the final revision is 2 after a retry with
the same token, and that the disk equals the reference new generation: exactly once.

| Scenario | Count |
|---|---|
| Stale `expected_revision` gives STALE_REVISION | 10/10 |
| 2 writer processes behind a start barrier, same base revision | 50/50 rounds: exactly 1 ok and 1 STALE_REVISION, final revision 2 |
| Same token, same request gives identical result with no new revision | 10/10 |
| Same token, different request gives CONFLICT | 10/10 |
| External edit of a managed file, then commit | CONFLICT with path 10/10; file untouched; revision unchanged; `inspect_project` shows `modified` |
| `ProjectLock` (flock) with a holder process | second acquirer blocked 10/10; owner record names the holder PID 10/10; re-acquire after `kill` succeeds 10/10 at under 1 ms |
| `ExclusiveFileLock` (O_EXCL) with a holder process | blocked 10/10; **stale after kill 10/10**; the PID-liveness break works 10/10 but is racy by design |

Limits:

- Readers using the service see whole generations. External tools can see intermediate
  files during APPLYING (spec 04 already says this).
- A process kill is not a power loss. fsync is called, but durability after power loss
  was not tested.
- On Windows a directory cannot be fsynced; the code skips it (Not run).
- An external editor can still write between the digest re-check and `os.replace`. This
  narrows the window; it is not a sandbox.
- Not run:
  - disk full, denied writes;
  - a target held open on Windows (`os.replace` fails; the expected path is IO_ERROR,
    then rollback on the next recovery);
  - case aliases;
  - network filesystems (flock semantics vary).

## 4. One service, three adapters

`service.apply_commands(workspace, project, request, allow_write)` returns
`{"ok": true, ...}` or `{"ok": false, "error": {"code", "message", "details"}}` with the
spec-02 codes. It is called from:

- **(a)** `cli_adapter.py`, which prints JSON. Exit 0 on ok, 3 on invalid input or
  conflict, 1 or 4 for IO and environment errors, following `neutralino.cli`'s
  `EXIT_*` codes.
- **(b)** the MCP `apply_commands` tool, which wraps the result as `structuredContent`
  and sets `isError`.
- **(c)** `@Application().expose("apply_commands")`, driven through `RpcEndpoint` with
  `FakeHost`/`FakePage` from `tests/unit/test_rpc.py`.

`adapters_test.py` runs 9 steps on identical fresh workspaces: success, idempotent
replay, token-reuse CONFLICT, STALE_REVISION, INVALID_ARGUMENT (unknown op),
NOT_FOUND (missing node), PERMISSION_DENIED (`../outside`), PERMISSION_DENIED
(read-only launch) and CONFLICT (external edit). **All 9 result dicts were identical
across CLI, MCP and RPC** (`logs/mcp-adapters-linux.log`). Errors travel as values in all
three adapters. The RPC layer could instead raise `RpcError(code, message, details)`,
which has the same three fields on the wire; that is a choice for F08. A real runtime
window was **Not run**: the RPC leg is in-process, and `xdisplay.py` was not needed.

## 5. Windows readiness

- **Design:** every script runs as `python -I <script>`. Each inserts its own directory
  into `sys.path` because `-I` drops it.
- **Requirements:**
  - Each script needs `neutralino` importable.
  - `mcp_client_test.py` and `adapters_test.py` also need `mcp==2.3.0`.
  - `adapters_test.py` also needs `pytest`, because it imports `tests/unit/test_rpc.py`.
- **Code paths:**
  - There is no `fork`; kills use `Popen.kill()`.
  - Locks use `msvcrt.locking` (one byte, non-blocking, polled up to the timeout).
  - Link tests fall back to `mklink /J` junctions when symlinks need privileges. A
    file symlink that cannot be created is skipped and recorded in `links_tested`.
  - Directory fsync is skipped.
- **Status:** all of this is **Not run** on Windows.
- **Possible Windows finding:** a checkout with `core.autocrlf=true` would change the
  bytes in `skills/`. The parity test compares canonical against packaged data and would
  show it.

## Rerun commands

```sh
S=<scratch>            # any scratch dir
uv venv -p 3.11 $S/mcp-venv
uv pip install --python $S/mcp-venv/bin/python "mcp==2.3.0" -e . pytest
cd reports/final-cycle/F00/prototypes/mcp_project
nice -n 10 $S/mcp-venv/bin/python -I tx_test.py --repeat 10 --rounds 50 --tmp $S
nice -n 10 $S/mcp-venv/bin/python -I mcp_client_test.py --tmp $S --trace-dir $S/traces
nice -n 10 $S/mcp-venv/bin/python -I adapters_test.py --tmp $S
uv run ruff check reports/final-cycle/F00/prototypes/mcp_project    # from the repo root
uv run ruff format --check reports/final-cycle/F00/prototypes/mcp_project
```

On Windows, use `$S\mcp-venv\Scripts\python.exe -I ...` with the same arguments. Each
script prints one JSON summary and exits 1 if any check failed.

## Not verified, and why

- Windows: every item is Not run. The coordinator will run the scripts on the lab
  machine.
- `msvcrt.locking`, junction escapes and Windows `os.replace` with open handles are Not
  run for the same reason.
- A real extension-aware host (Claude Code, VS Code, Inspector) and a real coding-agent
  trial are Not run: there was no host in this probe. The client matrix in ext-skills is
  Reported only.
- The released SDK Skills API (`mcp.server.skills`) is Blocked: it is not in any
  released `mcp`. The prototype's custom extension cannot be compared with it yet.
- Not run:
  - power-loss durability, disk full, denied writes;
  - more than 2 concurrent writers, network filesystems;
  - resource pagination, progress and cancellation;
  - RPC through a real runtime window.
- Whole-tree lint: the files in this directory pass `ruff check` and `ruff format
  --check`. `ruff check .` still reports 127 findings, all in other F00 prototype
  directories (`streaming/` 90, `generator/` 24, `designer/` 6, `terminal/` 2,
  `prototypes/*.py` 3) and in `final-cycle/tools/` (2).

## Recommended decisions

- **Spec 13 row "MCP SDK":**
  - Use the official `mcp` **2.3.0** (MIT), stable v2 line, as the optional extra
    `neutralino-python[mcp]` with `mcp>=2.3,<3`. Pin exactly in `uv.lock`, and import it
    lazily only in the `neutralino mcp` entry point: the import takes 0.5 s and the
    dependencies are 29.5 MiB.
  - Use `MCPServer` with STDIO and keep `stdio_server()`'s fd diversion. Write nothing to
    stdout before `run("stdio")`.
  - The mandatory fallback is resources plus `list_skills`/`get_skill`. It works on both
    protocol revisions today.
  - Offer the beta Skills extension only on 2026-07-28 sessions, and only behind an
    explicit opt-in. Implement it as a small custom `Extension` until a released `mcp`
    ships `mcp.server.skills`, then switch to it and delete the custom class.
  - Do not make beta host support a release blocker.
- **Spec 13 row "Project files":**
  - Keep the single tracked design document plus generated files, with a separate
    commit-point file written last, and per-transaction journals.
  - Open point for the owner: `state.json` currently mixes the revision and digests
    (which belong in a tracked manifest) with idempotency history (which is local state
    to ignore in Git). Split them, but keep exactly one file as the commit point.
- **Lock implementation:**
  - Use an OS advisory lock on `.neutralino/lock`: `fcntl.flock` on POSIX and
    `msvcrt.locking` on Windows, with a bounded polled timeout that returns TIMEOUT and
    the owner record.
  - Write an informational owner record (PID, host, time) for error messages only.
  - Hold the lock only around commit and recovery.
  - Do not use an O_EXCL lock file: it stayed stale after 10/10 kills, and PID-liveness
    breaking is racy.
  - Document that network filesystems are unsupported for concurrent writers.
  - Verify `msvcrt.locking` release-on-kill on the Windows lab before accepting it.

## Files written

- `reports/final-cycle/F00/prototypes/mcp_project/`: `projlock.py`, `txn.py`,
  `service.py`, `mcp_server.py`, `stdio_tee.py`, `cli_adapter.py`, `tx_child.py`,
  `tx_test.py`, `mcp_client_test.py`, `adapters_test.py`.
- `reports/final-cycle/F00/logs/`:
  - probe results: `tx-linux.log`, `mcp-client-linux.log`, `mcp-adapters-linux.log`;
  - SDK and extension facts: `mcp-pypi-facts.log`, `mcp-install.log`,
    `mcp-skills-ext-grep.log`, `mcp-ext-skills-facts.log`, `mcp-import-cost.log`,
    `mcp-skill-hash-parity.log`;
  - protocol traces (lines cut at 400 chars, server stderr appended):
    `mcp-trace-{readonly-legacy,readonly-auto,write-legacy,write-auto,skillsext-legacy-1,skillsext-auto-1,noext,negative}.log`.
