# 01 — Source audit and consolidation inventory

## Provenance

Reopened exact archive `neutralino-python-main (1).zip`, SHA-256 `c4099b83abb99e73ffaf6be8166637fbef7a8d8d814450958d0c62b281249897`. Root `neutralino-python-main`; `pyproject.toml` identifies 0.3.0, Python >=3.11, uv_build, dependencies websockets and Windows tzdata. `AGENTS.md` records stock pinned Neutralino runtime, release rules and platform decisions. Do not assume archive includes a git commit ID. Prior conversation includes targeted test results; this handoff independently inspected source, not reran those suites. F00 must verify actual checkout and tests.

Measured contract file `src/neutralino/_data/ui/contracts.json`: 245 entries, 36 entries with nonempty slots, 21 distinct declared property kinds. Matching names for terminal/stream/log/output/Markdown search: Dialog (substring log), Markdown and MarkdownEditor; no Terminal, LogViewer, StreamingText or StreamingMarkdown. The frontend package already pins React/Mantine, dnd-kit, CodeMirror, marked and DOMPurify. No xterm.js or HTTPX/httpx-sse/MCP declared in package manifests. RPC streams are not SSE. Existing source/skills/README are reference, not substitute for actual tests.

## Migration inventory

| Current path/symbol | Evidence / issue | Target and action |
|---|---|---|
| `src/neutralino/devtools.py:scaffold`, `_scaffold.py:scaffold_template` | Two entry paths and different template behavior | Single planner and feature assembler; legacy CLI translates options or retires redundant layout explicitly |
| `_scaffold._uv_pyproject`, `_with_main`, `_uv_layout` | Flat module-root; exact string substitution for `app.run()`; root shim | Direct structured generation of native package; eliminate string mutation once templates converted |
| `_scaffold.AppConfig`, `PyProject`, `load_app_toml*`, `find_app_toml`, `declared_icon` | Existing metadata validation and merged version/Python range | Centralize config reading, preserve semantics and update callers |
| `application.app_metadata()` | Searches calling directory/package parent; source root metadata not necessarily in wheel | Verify installed wheel, package-local generated metadata/resources; canonical build-time version from pyproject |
| `devtools._write_files`, `_safe_write`, `_check_target`, `_check_parents` | Per-file atomic writes and path preflight, but content conflicts do not stop other writes | Shared filesystem planner; preflight all conflicts, recoverable multi-file commits and no lost writes |
| `_catalog._collect_tree`, `export_example`, `export_skills`, `export_docs` | Existing safe copy/export paths | Reuse shared writer; examples copy verbatim, not regenerate arbitrary code |
| `_data/explorer/app.py:Catalogue`, `coerce`, `_control` | Separate catalogue and property editor/conversion logic | Canonical catalogue and validation; keep Explorer presentation but share metadata and generic editors where practical |
| Explorer `_python_from_example`, `_component_from_example`, `standalone_app`, `export_example`, `jsx_from_nodes` | Standalone recursive source emitter and exporter | One Python emitter/planner and component creation path; retain JSX output as separate legitimate frontend target |
| Explorer `Runner`, `CallLog`; devtools `run_app`, `Watcher`, `_spawn_app`, `_interrupt`, `_terminate`, `_kill` | Related process/diagnostic responsibilities | Shared development process ownership and status; reuse runtime supervisor semantics without coupling child types |
| `ui/schema.py` | Existing validated generic schema builder, Actions, Form schema, bounds/denied types | Reuse validation and component construction; design metadata is NOT wire schema; do not relax security allowlists to accommodate designer |
| `ui/_component.py` | Component construction, attach/move/remove, props/events, `to_node()` | Authoritative reference for property and wire conversion |
| `renderer/src/runtime/session.ts`, `node.tsx`, `store.ts`, `behaviours.ts`, `custom.ts`, `theme.ts`, `main.tsx` | Runtime session has transport and global document effects; store already separate | Extract render host/context interfaces, scoped design host, preserve native session/protocol and adapters |
| `ui/_session.py:queue_append`, `renderer/.../store.ts:append` | History max trims old array items; coalesces/reset snapshots | Suitable for explicitly bounded history, not lossless terminal or text deltas; extend sequenced delivery with ACK/credit and explicit resync |
| `rpc.py:Registry`, `RpcContext`, `RpcStream`, `RpcEndpoint`; `execution.py:ExecutionEngine`; `frontend/python-bridge.mjs` | Existing streaming, flow control, bounded execution, cancellation | Reuse; no replacement transport. Inspect exact sync cancellation semantics; do not promise arbitrary thread kill |
| `api/os.py`, `api/_custom.py` | Native process APIs and request completion; not PTY or HTTP event stream client | Keep native APIs; add dedicated Python services and terminal adapter |
| `devtools._vendor_packages` | Copies all neutralino/websockets package files; ignores .so/.pyd | Runtime payload manifest; cannot rely on pure-Python vendor mode for pywinpty; wheel-aware binary distribution gate |
| `devtools.build`, `_stage_build`, `_collect_sources`, `_check_app_imports`; `_managed.py` | Source-root assumptions, wheelhouse, hashes/markers, existing update packaging | Consolidate package entry resolution, lock handling, distribution strategy; keep build/release/update checks |
| `tools/generate_ui.py`, `generate_catalogue.py`, `generate_explorer.py`, `generate_docs.py`, `sync_bridge.py`, `build_assets.py`, `build_dist.py`, `check_all.sh` | Generated contract/content/assets and strict release gate | Extend canonical inputs and deterministic outputs; no manual edits to generated copies |
| `skills/`, `docs/`, `examples/` | Nine canonical skill directories plus docs and samples | Canonical knowledge service, expanded skills, MCP resources using exact bytes |

## Existing platform and risk facts

`docs/platforms.md`: Linux x64 Xvfb native suite; KDE Wayland smoke, not every manual desktop feature; Windows 11 / Server 2022 x64 supported, Windows 11 actual desktop checks recorded in `reports/windows-desktop/`; native UI suite Linux only; Windows managed install not available, Windows portable/update launcher available. macOS/ARM not verified, Windows ARM unsupported. Owner confirms existing Windows/Linux release is verified; do not extend that to new features. `maintenance/issues.json` contains SEC-001/002/003, NATIVE-001, PERF-001, WIN-TRAY-001, platform/packaging/update issues; all must be reviewed, not erased. Existing native HTTP exposure can leak local files; restrict staged web root and never store credentials in web assets. No upstream fork absent authorization.

## Refactoring guardrails

Extract shared logic based on actual dependency and call graph. Move related responsibilities, not every function. Retire duplicated handwritten implementation only after all callers migrate. Retain generated native API wrappers, generated component wrappers and docs because they are intentional derived artifacts. Measure before/after handwritten modules, dependency cycles, imports, generator paths and asset sizes; no arbitrary line-count goal. Keep full test baseline, update intentionally changed initializer tests with before/after explanations and migration notes. Do not let facade wrappers preserve two implementations indefinitely.
