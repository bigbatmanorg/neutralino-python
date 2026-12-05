# Neutralino Python — Final Development Cycle

**Implementation handoff | approved product scope | baseline 0.3.0 | 2026-12-05**

This is a specification and migration overlay, not a replacement SDK or a completed implementation. Extract this directory into the existing repository as `final-cycle/`. Do not replace the current `specs/`, `tasks.json`, `AGENTS.md` or historical reports blindly. The final-cycle roadmap supersedes conflicting *future* product decisions; historical evidence remains intact.

## Start here

1. Read `IMPLEMENTATION_PROMPT.md`, `specs/00-scope.md`, `specs/01-baseline-audit.md`, `specs/02-architecture.md` and `specs/12-migration-roadmap.md`.
2. Review all subsystem specifications, `tasks.json`, and `acceptance.json` before touching production code.
3. Run **F00 only**. Save baseline results, source provenance and real prototype evidence. Stop at the mandatory gate and return the evidence and decision report to the owner.
4. After explicit owner approval, implement F01–F11 autonomously, following the task dependencies and gates. Track progress, test evidence, residual risks and commits. Never publish or tag without authorization.

## Documents

| File | Purpose |
|---|---|
| `specs/00-scope.md` | Locked product scope, boundaries, priorities and end state |
| `specs/01-baseline-audit.md` | Source-grounded findings and opportunities for deletion/consolidation |
| `specs/02-architecture.md` | Layer boundaries, project model, service API, data flow |
| `specs/03-generator-packaging.md` | Standard uv projects, code generation, ownership, wheels, portable/managed builds |
| `specs/04-project-engine.md` | Design documents, revisions, safe transactions, undo/redo, migration |
| `specs/05-designer-renderer.md` | Shared renderer, workbench, interactions, component coverage |
| `specs/06-functions-bindings.md` | Static discovery, Quick GUI, binding and native Python generation |
| `specs/07-terminal.md` | xterm.js, PTY/ConPTY, output integrity and process ownership |
| `specs/08-streaming.md` | HTTP/SSE/NDJSON, cancellation, text/Markdown/log components |
| `specs/09-mcp-skills.md` | Unified knowledge, MCP tools/resources, permissions, interoperability |
| `specs/10-productivity.md` | Templates, Explorer, diagnostics, project lifecycle and reusable fragments |
| `specs/11-security-testing.md` | Threat model, platforms, performance, regression and consumer verification |
| `specs/12-migration-roadmap.md` | Ordered phases, gates, migrations, evidence and release |
| `specs/13-decisions-sources.md` | ADR-style decisions, verified sources, F00 unknowns |
| `contracts/` | Draft executable design/command contracts and MCP inventory; refine at F00/F01 |
| `fixtures/` | Non-executing design fixture and matching user-owned Python logic |
| `tasks.json` | Dependency-ordered final-cycle backlog (initially pending) |
| `acceptance.json` | Traceable acceptance matrix; no test result is implied |
| `PROGRESS_TEMPLATE.md` | Agent reporting format |
| `tools/check_handoff.py` | Verify handoff integrity and cross-reference consistency |

## Non-negotiable end state

One `neutralino-python` distribution, native Python applications, uv by default, one generator and shared services, one maintained renderer, built-in Designer and MCP aligned with exportable skills. Existing SDK capabilities stay available. PowerShell, external visual builder frameworks, cloud services and mandatory AI are excluded. Node is build-time only. Terminal and HTTP SSE are mandatory additions, not optional future backlog. Linux x64 and Windows x64 receive real native acceptance tests. No claim of macOS/ARM support until verified.

The original source archive is not embedded in this ZIP: use your latest repository or exact uploaded archive. The included source audit records its SHA-256. No SDK files have been modified by this handoff. No feasibility prototypes or full regression tests were executed in this preparation turn.
