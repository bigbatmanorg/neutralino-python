# 02 — Integrated architecture

## Boundaries

```mermaid
flowchart TD
  CLI[CLI init/generate/run/build] --> Services[Development command services]
  Designer[Designer custom React frontend] --> RPC[Existing SDK RPC]
  RPC --> Services
  Explorer[Explorer] --> Services
  MCP[MCP stdio] --> Services
  Services --> Project[Project model, revision, filesystem, history]
  Services --> Gen[Planner and native Python emitter]
  Services --> Knowledge[Contracts, templates, skills, docs]
  Services --> Lifecycle[Run/test/build services]
  Gen --> NativeApp[Ordinary uv package]
  NativeApp --> UI[Python UI + native SDK]
  Designer --> Render[Shared renderer adapters + local design host]
  UI --> Render
  UI --> IO[Optional terminal, HTTP streams, process APIs]
```

One repository, one distribution, no dependency from runtime into editor/knowledge/MCP except lazy public development entry points. SDK runtime must not require Designer assets, uv, Node, MCP or PTY deps unless corresponding features are selected. Keep the existing native process supervisor and RPC. The Designer is itself a Neutralino custom frontend application using precompiled React/Mantine/dnd-kit/CodeMirror. Two frontend build entries, one source for adapters and contracts. Reuse SDK's existing `ui` types/state/events/components and ordinary Python logic.

## Proposed logical package structure (refine to avoid tiny needless modules)

```
src/neutralino/
  api/ ui/ updates/ frontend/       # existing public SDK
  application.py rpc.py execution.py runtime.py supervisor.py ...
  process/                        # reusable application process/terminal service
  streaming/                      # HTTP and decoding primitives
  development/
    catalogue.py                  # shared discovery (or cohesive subpackage)
    project.py commands.py history.py files.py validation.py
    generator/                    # plan, feature registry, Python emitter
    discovery/                    # AST, descriptors
    bindings/                     # validation and generation, no runtime interpreter
    processes.py                  # project run/build/test coordination
    packaging/                    # existing builder internals, shared payload rules
  designer/                       # GUI host and RPC exposure
  explorer/                       # existing host relocated only if beneficial
  mcp/                            # optional dependency loaded lazily
  _data/{renderer,designer,explorer,skills,docs,examples,...}
  cli.py                          # thin parsing/dispatch
renderer/src/                     # shared adapters, RenderHost abstraction, runtime entry
designer/src/                     # workbench, canvas, inspector, design host
contracts/                        # canonical native/UI + design/editor metadata
```

Use existing `devtools.py`, `_scaffold.py`, `_catalog.py` as migration facades if useful, not long-term duplicate engines. Reorganize `tools/`, tests and docs consistently. Prefer stdlib dataclasses, typed request/response, JSON Schema and existing validation; dependencies must earn their place. No service container or heavyweight workflow engine.

## Services and result shapes

ApplicationSpec -> GenerationPlan -> validate -> commit. ProjectService loads code-managed/design-managed project, checks supported version and exposes snapshot/revision. DesignService applies typed commands in transaction. CatalogueService returns full contracts, derived editor metadata, skills and resources. DiscoveryService static AST; approved runtime worker for optional richer metadata. GeneratorService plans files, compiles code, checks conflicts and produces diff. ExecutionService manages process IDs, environment, logs, status, cancellation. PackagingService existing SDK tooling with validated target capability. Interfaces share typed DTOs and stable error codes (`INVALID_ARGUMENT`, `UNSUPPORTED`, `CONFLICT`, `STALE_REVISION`, `PERMISSION_DENIED`, `NOT_FOUND`, `DEPENDENCY_MISSING`, `EXECUTION_FAILED`, `CANCELLED`, `TIMEOUT`, `IO_ERROR`). Return path/node/field, actionable diagnostics, safe structured metadata and bounded logs. No raw secrets in errors.

CLI, Designer RPC and MCP are adapters; validation and permission decisions are not implemented independently. CLI uses exit codes documented in current CLI; machine commands output JSON on request. MCP and GUI get common results (with appropriate protocol wrapping). No arbitrary Python eval as project command. Native Python source may be edited normally by developer; code-writing tools limited by path scope, ownership and permissions.

## Project data flow

Three forms: design authoring tree with stable IDs and references; validated SDK component schema for design-time construction; wire tree with runtime IDs/props/revisions. Never persist wire nodes as source. Code generator creates static native Python code from authoring tree and binding specs. At runtime, generated Python and user modules use normal UI construction and callbacks. No `design/` read, no Designer import, no agent service. Design session has mock events/results only; real Run launches child process in project uv environment. Runtime screenshot differs from mock? Show actual output and diagnostics, do not misrepresent fidelity.

## Cross-process consistency

Project files are authoritative; no always-running server. GUI optimistically updates transient local tree, submits validated commands with expected revision, reconciles authoritative response. GUI/MCP/CLI use same process-safe lock, revision/hash preconditions and journal; watch committed revision and detect external edits. Unsaved GUI drafts are not overwritten. Use a single logical writer per transaction, no blanket lock over entire editor session. No collaboration service. Headless MCP does not require desktop runtime to discover/edit/generate.
