# F11 — final cleanup and release candidate (2026-12-06, Linux)

Scope as the owner set it on 2026-12-06: Linux first; Windows and macOS deferred. One
coordinator, two fix workers at a time on disjoint files, one read-only auditor and one
independent reviewer (fresh context). Nothing was tagged or published.

## GitHub CI on main (before F11-01)

CI had failed on every push of run 2 since `3399310` (last green `a0d0348`). Linux jobs:

| Failure | Cause | Fix |
|---|---|---|
| 20 offline generated-project tests (templates, jobs, managed build, wheel install, Designer from the wheel) | the runner's uv cache lacked pytest and uv_build, and `uv run` locks for every platform (tzdata on Windows), which `uv pip install` does not cache; two wheel-install helpers dropped `UV_CACHE_DIR` | CI warm step installs the dev group and build backend and locks a throwaway project (`tools/warm_lock_project.py`), helpers keep `UV_CACHE_DIR` (`c6c140b`). Replayed on an empty cache warmed by exactly those steps: 47 selected, 47 passed |
| `test_stdin_write_then_eof` | `cat` ended before the late write: "session is exited" instead of the closed input | a write after `close_stdin()` always names the closed input (`7ea9620`, test first) |
| `test_interrupt_sends_sigint` | the test program printed LOOP before its `try` (same race as `59adde5`) | LOOP inside the `try` (`7ea9620`) |

Windows and macOS unit jobs still fail: `CI-OTHER-001` (blocked, owner deferral).

## F11-01 — architecture audit

Read-only audit (separate agent). Findings and outcomes:

| # | Severity | Finding | Outcome |
|---|---|---|---|
| A1 | important | `final-cycle/contracts/mcp-tools.json` is a stale draft catalogue | kept as historical handoff input (spec 09 calls it "proposed"); the only live catalogue is `TOOLS` in `mcp/_service.py`, and `docs/mcp.md` matches it (A11) |
| A2 | important | `tools/generate_icons.py --check` not in the gate | added to `tools/check_all.sh` (`06261af`) |
| A3 | important | `_data/upstream-lock.json` copy of `contracts/upstream-lock.json` | pinned by `tests/unit/test_runtime_install.py`; deferred: generator check |
| A4 | important | shipped docs copied `commands`/`design.schema.json` from the `final-cycle/` handoff folder | moved to `contracts/`, generator, tests and handoff checker repointed (`06261af`, `a392f60`) |
| A5–A7 | minor | mirrored template/feature lists and `validate_app_id` twice (guarded by import-time asserts and tests) | deferred (naming only) |
| A8 | minor | `doctor.port_available` unused | removed (`06261af`) |
| A9 | minor | evidence tools outside the gate (`coverage_report`, `build_reports`, `consumer_check`, `probe/`) | deferred: document |
| A10 | minor | no table of derived copies in `_data/` | deferred: document |
| A11 | — | `docs/mcp.md` tools = server tools; `skills/` = `_data/skills` | no action |

## F11-02 — independent review and remediation

Fresh-context reviewer over `v0.3.0..HEAD` (src, tools), probes reproduced on Linux.

| # | Severity | Finding | Outcome |
|---|---|---|---|
| R1 | blocker | `generate_source` wrote outside the project through `module-root = "../.."` | fixed `7313de3`: module-root/module-name validated; low-level writers refuse `..` and absolute parts. Probe re-run by the coordinator: refused, nothing written outside |
| R2 | blocker | `project="p/.neutralino"` reached the token cache and faked an `apply_commands` success | fixed `cb7e8a6`: `.neutralino` refused in any project or file path part, any case, trailing dots/spaces. Probe re-run: refused |
| R3 | important | `write_project_source` overwrote `design/manifest.json` | fixed `7169e53` |
| R4 | important | an unreadable build artifact left the job "running" forever | fixed `24577c9`; docs `c4a5fc6` |
| R5 | important | Windows: job cancel does not end the process tree | `WIN-PROC-002`, blocked (Windows deferred) |
| R6 | important | Windows/macOS: "Open in editor" ran the file | fixed `4298477` (edit verb / notepad; `open -t`); not run on Windows or macOS |
| R7 | minor | a secret across the 64 KiB line cap escaped redaction | fixed `63f9229` |
| R8 | minor | undocumented MCP error codes | fixed `cd93aff` (pinned by a test) |
| R9 | minor | `dry_run` needed `--allow-write` | fixed `92a1f50` |
| R10 | backlog | engine state files read through links | fixed `7728d68` |

Every fix was written test first (the workers saw each new test fail). Docs: `1e5f15a`.

## F11-03 — release gates

See `FINAL.md` for the gate, CI and artifact results at the release candidate.

## Slips, recorded

- The coordinator committed `06261af` after a pytest call that ran no tests (a path glob
  matched nothing); two schema tests broke and were pushed with `c6c140b`; the path
  worker found and fixed them (`a392f60`).
- The path worker appended R8 tests with a heredoc, then tidied them with Edit.
