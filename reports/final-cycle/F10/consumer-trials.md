# F10-02 and F10-03 — consumer agent trials (2026-12-06, Linux)

Both trials ran a fresh agent (Claude, fresh context) against the SDK wheel built from
`b244483` (version 0.3.0), installed offline into a fresh venv outside the checkout and
verified byte-identical to the checkout (sha256 of `neutralino/mcp/server.py`). The
runtime binary was a copy of the pinned one (`NEUTRALINO_RUNTIME`). Neither agent was
allowed to read the checkout. GUI ran only on private Xvfb displays the agents started.

## F10-02 — skills-only agent

Given: the exported skills (`neutralino skills export`), the installed CLI, no MCP.
Task: an "Expense Tracker" (form, sortable table, chart per category, delete, SQLite).

Result: **Verified.** Built from the `crud-sqlite` template, rewritten per the skills
(provider-backed DataTable, `ui.Form`, confirmed RowAction delete, BarChart); 20 pytest
tests passed; two expenses added with real X11 input (xdotool), sorting, delete with
confirm, persistence across restart, all seen in 16 screenshots; `neutralino build` and
`neutralino release` (portable tar.gz, SHA256SUMS verified), the extracted archive ran on
a fresh profile with the bundled runtime.

Findings (fixed or documented in F11, see `F11/README.md`):

| # | Kind | Finding |
|---|---|---|
| S1 | SDK defect | An untouched optional `ui.TextInput` in a `ui.Form` submits `None` and is refused with "None is not allowed (omit the argument for the default)"; every skill example writes text inputs this way |
| S2 | SDK defect | Enter in a searchable `ui.Select` submits the form without choosing the filtered option |
| S3 | docs | `NEUTRALINO_RUNTIME` undocumented in the skills; `init`'s "Next:" line needs the network |
| S4 | template | `crud-sqlite` contradicts the app-patterns skill (full row list, hand wiring, no delete confirm) |
| S5 | docs/packaging | the packaging skill says portable builds refuse non-stdlib imports, yet `tests/` importing pytest shipped; `[package] exclude` only in a reference; `neutralino release` (archive + sums) documented in the updates skill only |
| S6 | docs | the renamed runtime process, testing a form submission, and `ui.Column` kinds are not described |

## F10-03 — MCP-only agent

Given: `neutralino mcp --workspace WS --allow-write --allow-exec`, driven with the
official Python MCP client (`mcp` 2.3.0) from scripts — **there is no native MCP host in
this environment**; everything the agent knew came from the server's tools, resources and
results. Task: a "Server Monitor" (services table with status, refresh button, log view;
then a filter input and an About page), validate, generate, test, build, refusals.

Result: **Verified, with two environment workarounds.** 25 tools and 63 resources
(9 skills, docs, manifest) discovered; project created from a `plan_id`; functions written
and discovered; design built with `apply_commands` (nodes, bindings incl. `page_build`,
`latest_wins`, a second page and navigation), an idempotent retry by `transaction_id`;
validate valid, generation consistent; test job 8 passed; build job succeeded (directory
artifact, 399 files). Refusals observed: workspace escapes, absolute paths, the reserved
`.neutralino/`, generated files, stale revisions and hashes, non-empty create target, and
every exec or write tool without its flag (`PERMISSION_DENIED`).
Workarounds: `uv` had to be put on the server's PATH; offline jobs needed a uv cache that
already held pytest and the SDK's dependencies (the agent pointed `UV_CACHE_DIR` at the
user's existing cache; network stayed off). Not verified: that a run job's window was
shown (no screenshot tool; the run produced no log lines in 25 s).

Findings (fixed or documented in F11):

| # | Kind | Finding |
|---|---|---|
| M1 | MCP resources | the design command language (`contracts/commands.schema.json`) is not served by any resource; the agent learned the shapes from about 15 refused batches (two probes committed by accident); no dry run |
| M2 | docs | exec prerequisites undocumented (uv on PATH, offline cache contents); no tool to point a project at a local wheel or index |
| M3 | MCP | jobs and artifacts end with the server process (not stated) |
| M4 | docs | the directory artifact digest is not explained |
| M5 | MCP | the generated-file refusal suggests detaching, but no tool detaches |
| M6 | MCP messages | `.neutralino/` reported as "outside the project"; name errors say project not workspace; `discover_functions` `..` gives INVALID_ARGUMENT where docs say PERMISSION_DENIED; "a exec tool" |
| M7 | MCP | `apply_commands` lists unchanged files as written |
| M8 | validation | stale function descriptors (source digest, line) pass `validate_project` |
| M9 | MCP | no output schemas; `get_logs` paging only learnable by trying |
| M10 | MCP | a run job cannot be checked for a visible window |
| M11 | docs | `docs/mcp.md` and the skills assume CLI steps without MCP equivalents |
