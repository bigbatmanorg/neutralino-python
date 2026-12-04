# Implementation plan and phase gates
Execute in topological order (listed order is valid). `tasks.json` is the authoritative dependency/task checklist. Each phase: read applicable specs, inspect existing repo, write failing tests first, implement minimal code, run targeted and regression tests, review changes, update reports/PROGRESS.md, commit. Phase complete only on demonstrated acceptance; if environmental gate unavailable mark BLOCKED and continue independent work. Never change acceptance criteria to conceal failure. For source-sensitive uncertainties add a small probe and ADR before architecture changes. Use detached subagents if available for independent tasks, with non-overlapping file ownership; supervisor reviews and merges. No subagent may approve its own work as independent verification. Record command output and commit hashes, not just narrative.

## P00 — Upstream contract and smoke probe
Dependencies: none; requirements: R02, R03, R04, R05, R12; gates: T01, T02.
- Pin core/client separately; checkout source; enumerate registries and JS exports; verify docs discrepancies.
- Build minimal real-runtime probe for stdin and external auth, native request/response, events, extension registration and permission policy.
- Commit lock, inventories, sanitized fixtures, ADRs and platform observations. No guessed signatures.

## P01 — Transport and lifecycle primitives
Dependencies: P00; requirements: R03, R04, R12; gates: T02, T03, T11.
- Implement transport state machine, auth parser, serialized sends, receive loop, correlation and error types.
- Test malformed, fragmented, oversized, concurrent, timeout and disconnect cases; verify native probe through SDK.

## P02 — Full native bindings
Dependencies: P01; requirements: R02, R05, R15; gates: T01, T04, T13.
- Implement deterministic generator, typed methods, option models, binary codecs and raw invoke.
- Implement complex client helpers and browser delegation; document all unsupported platform cases.
- Exercise every native route with safe test fixture or manual test plan; cover exact mapping.

## P03 — Event subsystem
Dependencies: P01, P02; requirements: R06, R15; gates: T04, T05.
- Implement subscription handles, once/off, dispatch vs broadcast, event mapping and cleanup.
- Verify native file watcher, process and file-stream events; isolate callback failures.

## P04 — Bidirectional RPC and frontend
Dependencies: P03; requirements: R07, R11, R12; gates: T06, T11.
- Implement envelope validator, registration, discovery, hello/welcome, invoke/notify and reverse calls.
- Implement JS/TS companion, explicit targeting, timeout, disposal and tests in actual runtime.

## P05 — Streaming, progress and execution
Dependencies: P04; requirements: R08, R16; gates: T07, T12.
- Implement language execution primitives, credit flow control, sequence validation, cancellation, progress and terminal races.
- Prove concurrent responsiveness and bounded memory under load; document uncooperative execution.

## P06 — Application supervisor and launcher
Dependencies: P01, P03; requirements: R04, R10, R12; gates: T02, T11.
- Implement both modes, instance staging, config merge, credential isolation and process ownership.
- Test startup failure, parallel apps, unicode/space paths, Ctrl-C and deterministic shutdown.

## P07 — Multi-window
Dependencies: P04, P06; requirements: R09; gates: T08, T09.
- Implement per-window runtime session; independent targeting and owned shutdown.
- Exercise real GUI secondary window, per-window RPC and native calls; verify no duplicate backend.

## P08 — Dev tooling, packaging and hot reload
Dependencies: P05, P06, P07; requirements: R01, R10, R11; gates: T10, T14.
- Implement pinned runtime cache, install/doctor/scaffold/build, offline package, optional frontend build and controlled restart.
- Test malicious archives, concurrent installation, clean-machine package install and restart while stream active.

## P09 — Examples, coverage and GUI verification
Dependencies: P02, P05, P07, P08; requirements: R02, R11, R13, R14, R15; gates: T01, T06, T09, T13, T15.
- Produce examples/API Explorer, help/docs, real API evidence and platform matrix.
- Run tests in authorized environments; record unavailable GUI/platform gates as blockers.

## P10 — Release candidate and independent review
Dependencies: P09; requirements: R01, R12, R13, R14; gates: T01, T10, T11, T15.
- Audit entire codebase and generated inventory; fix security, correctness, overengineering, incomplete or untested work.
- Build installable artifacts, dry-run release and local install; assemble reports, changelog, license, third-party notices.
- Commit candidate; no external publication without approval.
