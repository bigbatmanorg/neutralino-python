# F09 security: risk register and adversarial tests (F09-01, F09-04)

Linux only (owner decision 2026-12-06: Windows and macOS deferred). Date 2026-12-06.
The platform and performance part of F09 is in `README-platform.md` (another worker).

## Commits

| Commit | What |
| --- | --- |
| `af7670b` | Designer reads its draft and fragments without following links; no draft removal below a linked folder (`files.read_inside`); F09 adversarial path and MCP scope tests |
| `9e7cf61` | Leak tests: job cancel/close and Designer preview stop leave no descriptor, child or thread |
| `8dfccfd` | Native test: LogViewer shows hostile HTML and ANSI/OSC messages as inert text |
| `4f58e22` | Project lock writes its owner record through an exclusive temp file |
| (this commit) | Register, `upstream.json`, `docs/security.md` (+ packaged copy), this report and evidence |

## Defects found and fixed (test first)

1. **PATH-001 (medium).** The Designer read `design/fragments/*.json` through a linked
   `design/fragments` folder, offered a draft from a linked `draft.json` or a linked
   `.neutralino/designer` folder, and, when nothing was unsaved, *deleted* the draft file
   outside the project through the linked folder. Writes already refused links. Fix:
   `development/files.py::read_inside` (parent check + `O_NOFOLLOW`), used for draft and
   fragment reads; `_remove_draft` skips removal below a linked folder. Three tests failed
   before the fix (observed in this run, no log kept), and the removal case failed with
   the outside file gone; all pass after.
2. **PATH-002 (low).** `ProjectLock.acquire` wrote `.neutralino/lock.owner.<pid>.tmp` with
   `write_text`, following a link planted at that guessable name: the owner record
   overwrote the file outside. Fix: `mkstemp` + rename. Test failed before, passes after.

## Register changes (`maintenance/issues.json`)

| Id | Change |
| --- | --- |
| SEC-001, SEC-002, SEC-003, NATIVE-001 | Revalidated on Linux: evidence tests re-run and pass; pin unchanged; upstream issue/PR status **not** re-checked (offline); `last_verified` 2026-12-06 |
| STREAM-001 | blocked -> **fixed**: F02B (`a1c40c5`) tests compressed bodies, proxy and TLS |
| MCP-SKILLS-001 | blocked -> **mitigated**: fallback is the supported path; negotiation tested |
| PLAT-WIN11-001 | stays blocked; Windows deferral (owner, 2026-12-06) recorded |
| EXEC-001 (new, **high**) | Designer/MCP execution runs project code with the user's rights; MCP write+exec = arbitrary code execution by the agent. **blocked: owner approval needed** |
| PATH-001, PATH-002 (new) | fixed (above) |
| PATH-003 (new, low) | mitigated: lstat-then-act races by a same-user process; three pid-named temp writes in private directories not changed |
| UI-MARKUP-001 (new, medium) | mitigated: sanitiser, text-only LogViewer/StreamingText, terminal OSC 52 |
| DEP-001 (new, low) | blocked: no advisory scan offline; `mcp>=2.3,<3` is a range |

Not changed (no new evidence in this run): PERF-001 (perf worker), UPD-*, UPS-*,
WIN-* (Windows deferred), WIN-TLS-001 (owner decision pending), PLAT-*.

`maintenance/upstream.json`: tracked entries added for httpx2, mcp, pywinpty and the
untrusted-content frontend packages (pins from the lock files), plus an
`f09_offline_check` record. `docs/security.md`: new section "Designer, MCP, streams and
terminal"; `src/neutralino/_data/docs` regenerated (`tools/generate_docs.py --check` clean).

## Residual HIGH risks needing the owner

- **EXEC-001**: recommend accepting for trusted single-user use with `--allow-write` /
  `--allow-exec` off by default as documented, without a sandbox in this cycle.
- **SEC-001, SEC-002** (already accepted-risk by the owner earlier): unchanged at the pin;
  recommend keeping the acceptance and re-checking upstream #1846/#1847 with network
  before release.

## Tests added

- `tests/unit/security/test_adversarial_paths.py` (12): fragment file and folder links,
  draft file and folder links (read, rewrite, clean-removal, discard-reload), data
  inspector links/absolute paths, every MCP write/exec tool refused for 4 flag
  combinations before its (hostile) arguments are read with nothing written or started,
  MCP read of a linked source file, project lock with a linked lock file and planted
  owner-record links.
- `tests/unit/security/test_cleanup_leaks.py` (3): 3 concurrent jobs cancelled or closed,
  and a Designer preview stopped, each with a grandchild that ignores SIGINT/SIGTERM:
  no owned process alive, no job thread, children reaped, `/proc/self/fd` back to the
  baseline. The checker was mutation-checked (a leaked pipe and a live child both fail it).
- `tests/ui/test_security_native.py::test_log_viewer_shows_hostile_messages_as_inert_text`
  (real runtime, private Xvfb): HTML, ANSI and OSC 0/8/52 in messages and sources render
  as text nodes only; nothing runs on click.

Not duplicated (already covered): MCP project/source traversal, writes through links,
Markdown/Html/RichText sanitising, streamed model text sanitising, terminal OSC,
PTY/ProcessSession and SSE leak tests (see the module docstrings).

## Evidence (revision `4f58e22`, Linux x86_64, Debian 13, CPython from `uv`)

- `evidence/security/pytest-register-revalidation.log`: `pytest -n 4` over
  `tests/ui/test_security_native.py`, `tests/unit/maintenance`, the SEC-003 docstring
  test, extension window gate, `tests/integration/test_lifecycle_native.py`,
  lifecycle/supervisor regressions, `tests/unit/updates`, licences, vendor ABI, devtools,
  runtime cache and updater security, `tests/unit/streaming`, `tests/unit/agent_mcp`,
  `tests/unit/security`, `tests/integration/test_process_native.py`:
  **815 passed, 1 skipped** (NTFS junctions, Windows only), 39 s.
- `evidence/security/python-extras-licences.log`: licences of the extras' dependencies.
- Touched-area runs: designer + agent_mcp + development files + security: 139 passed;
  project txn/design project/designer/agent_mcp/design ops/security: 205 passed;
  docs generator + knowledge index + agent_mcp: 47 passed; register tests: 99 passed;
  native `test_security_native.py`: 13 passed; the new native test 3 runs in a row.
- ruff format/check and pyright clean on every touched Python file.

## Independent review F07-F09: fixes and owner decisions (2026-12-06)

Fixes, each test first (the new test failed, then passed):

| Commit | Finding | Fix |
| --- | --- | --- |
| `47ee007` | MCP `create_project(project="a/b/c")` wrote into `ws/a/` (first missing ancestor) and reported ok | `_root(exists=False)` returns the full requested path; containment checks unchanged |
| `a203e0a` | **PATH-004 (new, medium, fixed)**: MCP `discover_functions` (read scope) followed a Quick GUI shim's `QUICKGUI_SOURCE` (absolute, `..`, links) out of the workspace and returned names and defaults | `discover(..., contain=True)` for MCP: target below the project root with no link on the way, else `PERMISSION_DENIED`. The Designer, Quick GUI and the `discover` CLI still follow a shim outside the project: Quick GUI leaves the user's file where it is by design (pinned by existing tests), and the shim's loader imports it at run time anyway |
| `405662d` | PATH-002 (evidence added): the lock timeout read `lock.owner` through a planted link and returned its content in the error details | read with `files.read_regular` (`O_NOFOLLOW`), at most 4 KiB, only `pid`/`host`/`acquired` |
| `ea49317` | MCP `write_project_source` wrote without the project lock | hash check and write under `ProjectLock` (TIMEOUT while another tool holds it) |
| `3810431` | the build dropped any top-level `design/` with a `project.json`, also in code-managed apps | dropped only with `design/project.json` and `design/manifest.json` (a Designer project) |
| `62eee87` | `updates/release.py` (imports `neutralino.development`) shipped in the desktop payload; the dev-import check missed it | left out of the payload (`sdk_excluded`) and `neutralino.updates.release` imports refused in apps |

Owner decisions recorded (2026-12-06, in chat):

- **EXEC-001**: blocked -> **accepted-risk** for 0.3.0: trusted single-user use;
  `--allow-write`/`--allow-exec` off by default; documented. Boundary: the Designer and
  MCP run project code with the user's rights; `UV_OFFLINE` is not a network sandbox.
  Revisit: next cycle. `docs/security.md` says so.
- **PERF-002** (new, accepted-risk): 1,000 nodes per page is the supported canvas size
  at the spec targets; larger pages to the backlog (`docs/designer.md`, "Limits").
- **PERF-003** (new, accepted-risk): renderer budgets initial load < 1.9 MB, total < 7 MB.

## Not verified

- Windows and macOS (deferred): Windows case/reparse/ADS path cases, WebView2, ConPTY
  cleanup, Windows TLS store.
- No network: upstream issue/PR/release status, `pip-audit`, `npm audit` (DEP-001).
- The full gate (`tools/check_all.sh`) was not run (coordinator's gate).
- The Designer window's own native allow list was not re-audited route by route.
- Hostile design documents in the Designer canvas beyond the shared sanitiser; Explorer
  export paths beyond their existing tests; Windows junctions in the new path tests
  (the tests skip on Windows).
- No independent review of this work (self-review only).
