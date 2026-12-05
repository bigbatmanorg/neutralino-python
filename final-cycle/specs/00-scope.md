# 00 — Scope and product contract

## Locked requirements

The owner wants the final substantial development cycle for a toolkit intended to be used for years. The released SDK provides a recovery point. Refactoring is authorized where it reduces duplicate handwritten logic, improves maintainability or enables the approved features. Compatibility with old *generated application layouts* is not required; preserve existing native/typed SDK, UI, RPC, custom frontend, extension, hybrid, update, example, docs and packaging capabilities. Public API or CLI syntax changes need a documented migration/compatibility rationale; changing the default initializer to uv is approved in principle. A breaking generated-project change is not blanket permission to break existing SDK consumers.

### Deliverables (all mandatory unless noted)

- Unified development engine: CLI initializer, reusable template/features, Explorer export, visual Designer, headless generation, source regeneration, diagnostics, run/test/build/release, and MCP all reuse services; one canonical contracts/knowledge pipeline.
- Native Python uv application output: readable source, conventional package and entry point, installed wheel correctness, portable desktop output, Linux managed installer, existing release/update flow, optionally configure settings/logging/tray/tests/skills/release automation. No Designer runtime, custom DSL interpreter or proprietary runtime loader in generated apps. Explicit authored design metadata only for editing.
- Designer: fully functional component catalogue, canvas, outline, nested slots/layouts, property editors, windows/pages/dialogs, themes/assets, clipboard, history, generation diff, validation, mock simulation and actual run preview. Every baseline and new component has documented Designer disposition; not every structural/nonvisual component is draggable. Code-only features remain accessible.
- Python discovery, manual descriptors, typed parameter forms, event/input/state/result bindings, Python callbacks, provider/stream/progress/error/cancellation mappings, Quick GUI, templates and reusable fragments; inspect data outputs and show diagnostics.
- Agent support: exportable existing and new skills, standard MCP resources and discovery tools for the *same* files, structured project/command operations and live updates via files, headless operation; Skills extension negotiated when supported by real client and dependency. MCP-only agent acceptance, skills-only acceptance, no AI required. Agents remain free to write arbitrary Python independently.
- Terminal component: real terminal emulator, backend-independent transport, Linux PTY, Windows ConPTY, output-only and attachable process/remote/custom streams, replay and recording, terminal panel/process output. Reliable ordered delivery, bounded buffering, lifecycle and security.
- HTTP streaming: GET/POST SSE, NDJSON/raw data, async and sync API, bounded/cancellable stream handling with existing RPC, optional explicit safe reconnect. StreamingText/StreamingMarkdown/LogViewer, efficient presentation and consumer templates.
- Final quality cycle: security/maintenance risk review, offline package assets, release reproducibility, native Linux and Windows qualification, independent consumer and reviewer acceptance. No mandatory external service or Node runtime.

## Scope fences

One repo / distribution. Optional dependency extras are not extra products. No external builder (Puck/GrapesJS), new UI library, shared renderer repository, separate permanent Studio, PowerShell unification, cloud backend, multiuser collaboration, marketplace, built-in agent harness, general visual programming language, arbitrary code round-trip or host security sandbox claim. Absolute-position/free-layout, GPU terminal rendering, extensive test recorder, self-contained CPython distribution, signed updater and macOS/ARM qualification are deferred/optional only; do not substitute these for required work. Existing owner decision excludes Windows managed installer (Windows portable/update launcher remains required). Evaluate previously accepted unsigned updates and security constraints, but no runtime fork or new signing infrastructure without owner decision.

## Product modes

1. Code-managed: ordinary SDK project; no design required; full freedom, CLI/skills/MCP discovery/validation/run/build applicable.
2. Designer-managed: per-page/section generated Python plus versioned design source; arbitrary business logic in user files; generated files checked for external edits. Can detach from visual management and continue manually.
3. AI-assisted: either mode through same operations; no guarantee a client auto-loads every skill. MCP server offers sufficient discoverable onboarding and scoped tools without separate skill installation.

## Release definition

All tasks and required acceptance criteria green with evidence; explicit owner-approved accepted residual risks only. No incomplete feature represented as supported, no hidden skips, no release without approval. Target Python >=3.11 (test 3.11 and current locked 3.13 or revised pin), Windows x64 and Linux x64; validate real supported desktop sessions and state platform limitations. Future work primarily bug fixes, dependency upgrades, periodic upstream review.
