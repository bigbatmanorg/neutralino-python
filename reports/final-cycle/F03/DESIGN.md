# F03 — Designer foundation: frozen design (Linux first)

Date: 2026-12-06. Specs: `final-cycle/specs/05-designer-renderer.md`, `02-architecture.md`,
`11-security-testing.md`; decision `F00/DECISION.md` (one renderer, no iframe; RenderHost
per canvas plus a design overlay policy). Windows and macOS are deferred (owner,
2026-12-06). Scope is the F03 requirement lines; the wider spec 05 workbench (undo/redo,
clipboard, all property editors, themes, fragments) belongs to F04.

## Layout and ownership

| Path | What |
|---|---|
| `renderer/src/runtime/host.ts` | `RenderHost` interface: the members adapters, editors and extensions use from a session (store, status, edit, emit, report, submit, query, commands, notify, root element). `Session` implements it; the wire protocol is unchanged. |
| `renderer/src/**` | `document`-wide lookups scoped to the host root (`adapters/misc.tsx`, `runtime/session.ts`). |
| `designer/index.html`, `designer/src/**` | The Designer page: `DesignerSession` (a `RenderHost` over a local `Store`, never imports `@bridge` itself), `Canvas` (own React root, scoped `MantineProvider`, portal layer, notifications store), workbench (palette, inspector, outline, canvas, selection overlay, dnd-kit), simulate mode. |
| `vite.designer.config.ts`, `package.json` `build:designer` | Second compiled entry; workbench-heavy parts loaded with `import()`. |
| `src/neutralino/_data/designer/` | Built Designer (untracked, like `_data/renderer`), staged by `tools/build_assets.py` with a manifest and a staleness check. |
| `src/neutralino/designer/` | Python host: `AsyncApplication(resources=_data/designer)`, the RPC below, the run/screenshot service. |
| `neutralino designer [PROJECT]` | CLI (spec 03 name), lazy import. The runtime never imports `neutralino.designer`. |

## RPC (Python exposes, the Designer page calls; names are final)

All inputs are validated; errors are `RpcError` codes from `contracts/errors.json`. The
Python side holds the working document: the one source of truth for the open project.

| Method | Params | Result |
|---|---|---|
| `designer_catalogue` | — | `{components: [entry]}`: each entry exactly as `catalogue.describe_component` returns it (`name`, `family`, `description`, `children`, `slots`?, `props: [{name, kind, nullable, values?, wire, ...}]`, `events`, `examples`, `keywords`); the palette inserts `examples[0].props` (or `{}`) |
| `designer_state` | — | `{project: {root, name, project_id} | null, revision, saved_revision, dirty, doc, wires: {page_id: wire}}` |
| `designer_new` | `{path, title}` | as `designer_state`; creates a uv designer project (refuses a non-empty folder) |
| `designer_open` | `{path}` | as `designer_state`; refuses a folder without `design/project.json` |
| `designer_choose_folder` | `{title}` | `{path: str | null}` (native folder dialog) |
| `designer_edit` | `{base, commands}` | `{revision, doc, wires}`: `commands` (`commands.schema.json` items) applied in memory to the working document at revision `base`; `base` other than the current revision → `CONFLICT` with the current state, so the page reconciles |
| `designer_save` | — | `{revision, saved_revision, written}`: one project transaction (`DesignProject.apply`) with every command since the last save; a file changed on disk since open → `CONFLICT` (`STALE_REVISION` in data) and nothing written |
| `designer_run` | `{approved: true}` | `{pid}`: saves first, then `uv run` of the project as an owned child process group; `approved` must be literally true (the page asks the user) |
| `designer_run_state` | — | `{running, pid, exit_code, log_tail}` |
| `designer_screenshot` | — | `{png_base64, width, height}` of the running child's own window (X11 `import -window <id>`, found by the child's PID); never the whole screen |
| `designer_stop` | — | `{exit_code}`: stops only the child's process group |

Wire trees: `designer.wire_page(root)` builds the page with the real SDK classes
(`design.build_page`) and returns its `to_node()` with node ids replaced by the design
ids, so `data-ui-id` on the canvas equals the design node id. A page that fails to build
returns `{error: diagnostics}` for that page instead of a wire.

## Behaviour

- Edits: one command batch per gesture (insert from the palette, drop, outline keyboard
  move, inspector field commit). The page applies the change to its local store at once
  (optimistic), sends `designer_edit`, and replaces the canvas tree with the returned wire
  (reconcile). A `CONFLICT` reloads `designer_state`.
- Design mode: pointer and keyboard input on the canvas selects; nothing reaches adapters.
  Simulate mode: input reaches adapters; events, edits, submits and queries are logged in
  the page only (deterministic mocks: empty query results, `submit` ok). No Python call,
  no project import, no process.
- Actual preview: a separate owned `uv run` child, started only after the user approves
  in the page; stop kills its process group; the screenshot is that window only.
- Transaction trace: every save writes the project's journal as `project.commit` does; the
  Designer logs `save rev A→B, N commands, files` to its own log.

## Tests

Python unit (`tests/unit/designer/`): wire ids, every RPC with refusals, edit/save/conflict,
run approval and stop, screenshot window selection (mocked X11), the runtime importing no
designer module. Frontend (`tests/frontend/designer_*.test.ts`): `DesignerSession` never
touches the bridge, simulate log, optimistic edit and reconcile. Native (Xvfb,
`tests/ui/test_designer_native.py`): installed-style launch from `_data/designer`, palette
insert, outline move, inspector edit, save to disk, parity of a canvas with the runtime
page, simulate click logged, run plus screenshot of the child window.
