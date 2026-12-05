# 12 — Ordered migration and implementation plan

The roadmap is finite. `tasks.json` is the authoritative new backlog; `acceptance.json` maps requirements to evidence. Keep historical `tasks.json` and reports; merge or link final-cycle status explicitly, do not overwrite old evidence. Use `reports/final-cycle/` for new evidence. Every phase completes with actual tests, generated output checks, code review, documentation, progress and task ledger updates. F00 requires explicit owner approval before any production refactor; after approval continue autonomously through F11 unless a mandatory blocker.

## F00 — Baseline and feasibility gate (STOP)

- Freeze checkout: commit/diff/version/hash, released artifact or recovery reference, source inventories (native/245 UI/9 skills/CLI/templates/assets), current dependencies and generated outputs. Run baseline Linux full gate, Windows existing unit and desktop relevant tests; record environmental blockers. No change to release tags or user files.
- Prototype design host using existing adapters without changing runtime behavior: Stack/Group/AppShell, tabs/slots, DataTable/chart, modal/portal, overlays and keyboard drag/resize; multiple canvas instances, no project execution or document leakage; native WebKitGTK and WebView2. Compare screenshots and renderer semantics. Choose scoped host vs isolated canvas based on evidence, no second renderer.
- Prototype unified scaffold and Python emitter, same entry point, flat vs src if worthwhile. Build standard uv wheel, install clean outside checkout, run on Linux/Windows; prove portable and Linux managed/update compatibility; investigate wheel-as-payload. Test package-local metadata/assets and no design dependency. Prove binary ConPTY portable dependencies (not pure-Python stripping). Choose layout and packaging strategy, preserve current user workflow.
- Prototype xterm/PTY/ConPTY: actual interactive TUI, resize, Ctrl+C, ordered chunk delivery + ACK/credit, slow consumer, lifecycle and native packaging. Evaluate pywinpty pins/license/ABI. Prototype SSE/NDJSON fragmentation, bounded events, HTTPX cancellation and explicit retry, existing RPC, incremental Markdown/text and stream parity. Verify no Node runtime.
- Prototype MCP STDIO official SDK, fallback skills/resources and beta support where actual SDK/client available, shared typed operation and live revision/lock. Verify client discovery and no protocol stdout contamination. Test scoped permissions. Prototype safe multi-file transaction recovery and shared service API with GUI/CLI/MCP parity.
- Produce decision report with exact pins, tested evidence, unresolved limits and blockers. Any critical failure (renderer, generated wheel/native package, PTY/ConPTY, SSE, shared transaction, MCP basic operations or supported platform) = NO GO until resolved/owner scope change. Beta extension alone may be unavailable if fallback proven. **Stop for owner approval even on GO.**

## F01 — Internal consolidation

Inventory consumers/import graph; add regression tests before moving. Extract common path validation/writer, catalogue, metadata/config and generation plan. Move development lifecycle/packaging responsibilities in cohesive modules; preserve public API and old CLI capability via thin adapters while migrating. Replace Explorer Python emission and scaffold paths with shared planner/emitter, preserve legitimate example copy/JS export. Migrate canonical generators/skills/docs and test paths. Delete unused duplicate handwritten code only after parity tests and reference search. Update old layout tests explicitly; no core runtime rewrite for aesthetics. Gate same baseline, no circular deps or new runtime imports.

## F02 — Native app generator

Implement ApplicationSpec, composable template/features and deterministic code emitter, normal uv default (chosen layout from F00), plan/validate/apply, project-local metadata/resources, source and installed entrypoint, project env management, explicit generation ownership. Implement project command/revision/journal basics before Designer. Headless `generate`/`validate`; new init CLI and Explorer export consume same service. Verify installed wheel, flat/source/portable/managed as chosen; no runtime interpreter. Gate end-to-end standard app and no user-code overwrite.

## F02A — Terminal and process

Implement process abstraction, POSIX PTY, Windows ConPTY, real xterm adapter, reliable ordered sequence/ACK/backpressure, terminal display/attach/read-only/resize/search/history/replay, TerminalPanel/ProcessOutput. Integrate contracts/generator/docs/Explorer/basic mock preview and wheel-aware packaging; native tests as spec 07. Gate both platforms and cleanup.

## F02B — HTTP/SSE streaming

Implement HTTPX-based async/sync client, SSE/NDJSON/raw decoders, bounds/cancellation/explicit resume and existing RPC integration. Test local deterministic HTTP fixtures and auth/POST/fragments/reconnect. Gate actual native streaming delivery, no lost bytes and prompt cancellation.

## F02C — Streaming UI

Shared sequenced stream delivery where appropriate (no lossy chart append for terminal/text); StreamingText/StreamingMarkdown/LogViewer, final parity, batching and retention, tests/performance, examples/skills. Gate concurrent native streams and final content fidelity. Freeze complete expanded registry before Designer coverage.

## F03 — Shared renderer and Designer foundation

Implement RenderHost split and dual build, Designer host (existing SDK custom frontend), project command/revision, canvas/outline/palette/property inspector, local dnd/selection, file save/reopen, mock simulation and actual run. Test runtime renderer parity, generated contract metadata and scoped overlays. Use shared engine, no duplicate editor generator. Gate representative real native canvas and generated app.

## F04 — Complete visual design

Nested slots/layout/resize, windows/routes/dialogs, themes/assets, clipboard/multi-select/history/recovery, reusable fragments, responsive preview, specialized property editors and catalogue coverage disposition. Static partial adoption, no arbitrary code round-trip. Complete expanded component ledger, complex native test cases and usability. Gate all supported visual/structural types and no silently unclassified contract.

## F05 — Functional app generation

Static Python discovery/descriptors, manual overrides, explicit dynamic inspection, parameter forms, event/input/state/result/provider/lifecycle bindings, sync/async/stream/progress/error/cancel code generation, Quick GUI. Verify generated code normal SDK and no runtime design interpreter, correct refs per window. Gate script import no side effects and generated functional apps.

## F06 — Productivity and diagnostics

Functional template collection incl terminal/SSE/agent console, optional common app features, output inspector, reusable fragments, recent projects, project settings, source/diff, run/watch/test/preview screenshots/diagnostics, packaging dialogs. Migrate Explorer presentation to common services; no independent generator. Gate usable GUI end-to-end and actual outputs, no duplicated functionality.

## F07 — Distribution consolidation

Implement chosen wheel/source payload strategy, artifact manifest, package metadata and update integration, binary-compatible Windows dependencies, runtime-only payload and verified exclusions, Linux managed wheelhouse, clean wheel/portable/managed/update tests. Update build_assets/build_dist, manifests/licenses, deterministic packaged Designer assets, release docs. Gate no Node/Designer/MCP required at runtime, both supported OS, no source checkout dependency.

## F08 — Unified skills, MCP and automation

Complete shared commands and MCP stdio tools/resources/prompt onboarding, skill hash parity and optional beta extension, permission controls, headless ops, live revision and conflicts, job progress/log/cancel. CLI and GUI parity; skills-only and MCP-only onboarding docs. Gate real protocol tests and installed headless operation; no separate skills installation required for fallback.

## F09 — Security/platform revalidation

Review current risk register and new threat model, upstream status, dependencies, native Linux/Windows tests, lifecycle and resource limits, performance/asset budgets. Fix regressions, document owner-accepted residual risks; no unsupported platform claims. Gate all required security and platform criteria; macOS/ARM excluded unless explicitly qualified.

## F10 — Independent consumer verification

Fresh installed SDK and no source checkout; produce acceptance apps across GUI/CLI/skills-only/MCP-only. Actual agent tasks with no separately provided MCP skills, record tool/resource discovery and outputs. Verify generated package independence, real running app screenshots/behavior, terminal and SSE, modify/regenerate, update/rollback. Separate consumer reviewer identifies gaps; fix, rerun. Gate acceptance matrix across modes; do not mark pass if real client/platform unavailable.

## F11 — Final cleanup and release candidate

Remove obsolete code/facades, consolidate docs/skills/release notes, final coverage and risk ledger, complete independent source/product audit, resolve blockers and rerun full checks. Build wheel/sdist/checksums and sample distributions, installed offline verification, CI green on Linux/Windows before tagging (existing rules). `FINAL.md` maps each task/acceptance ID to evidence, unresolved owner decisions, release version proposal. Owner decides version/tag/publish; no automated external release. Final goal is completed product, not another speculative roadmap.
