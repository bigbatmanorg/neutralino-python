# F03 — Designer foundation: evidence

Date: 2026-12-06. Frozen design: `DESIGN.md`. User documentation: `docs/designer.md`
(written with F04). Linux: Debian 13 x86_64, CPython 3.13, WebKitGTK on a private Xvfb
(X11, no window manager). Windows and macOS: deferred by the owner (2026-12-06).

## Commits

| Commit | Content |
|---|---|
| `a8f0acd` | Frozen design (layout, RPC, behaviour, tests) |
| `48d24b5` | `DesignerService`: wire trees with design ids, catalogue, new/open/edit/save, conflicts |
| `508b242`, `2cd93e1`, `91e1edd` | Actual preview: approved owned child, group stop, window-only screenshot (fixes from the native test and the review) |
| `c2004fd` | Renderer: `RenderHost` interface, DOM lookups scoped to the host root |
| `8f227d5`, `8077177`, `ec4e08b` | Host app, `neutralino designer`, build target, wheel/sdist checks, gate type check, licence manifest |
| `65cc32b`, `7e9a8b9`, `401a3e7` | Designer page: `DesignerSession`, canvas, workbench, simulate mode |
| `d50a1cb` | Palette inserts props Python checked (`insert_props`) |
| `fc2f872` | Native Linux GUI test |
| `04ef843` | A failed open/new keeps the running preview (review) |

## Acceptance

| ID | Evidence |
|---|---|
| A-F03-01 | One adapter set: the Designer imports `renderer/src` adapters through `RenderHost` (`renderer/src/runtime/host.ts`); `Session` implements it, wire protocol unchanged (renderer frontend and native suites green after the change). `DesignerSession` never touches the bridge (`tests/frontend/designer_session.test.ts`: only `designer/src/rpc.ts` imports `@bridge`). Native parity (`tests/ui/test_designer_native.py`): the generated page in the stock runtime equals the canvas on type, tag, role, text, value, shown and portal for every node (widths recorded, not asserted) |
| A-F03-02 | Second Vite entry `vite.designer.config.ts` (entry 24 kB, workbench lazy chunk), staged by `tools/build_assets.py --target designer` with manifest, licences (143 packages) and staleness `--check` in the gate; two builds byte-identical (worker run); `neutralino designer [PROJECT]`; `main()` launched from the staged build closes with exit 0 and no process left (native). The runtime imports no designer module (`tests/unit/designer/test_service.py`) |
| A-F03-03 | Native with real X11 input: canvas ids equal design ids; a canvas click selects with no Python call; palette click and palette drag each one `designer_edit`; outline Space/Down/Space one `move_node`; inspector one `update_props`; Save writes `design/project.json`, manifest revision 2→3, journal entry, log `save rev 2->3, 4 commands`, regenerated `ui/main.py`. RPC trace: `evidence/linux/rpc_trace.json`; screenshots `evidence/linux/01–07` |
| A-F03-04 | Simulate mode: real clicks and typing reach adapters and are logged in the page, no Python call; back to design resets typed values. Designing never imports or runs project code (`test_designing_never_imports_or_runs_project_code`: open, edit, save, reopen with trap modules). Run: Cancel starts nothing; Run sends `{approved: true}` once, the child leads its own process group, its window belongs to a descendant; Screenshot returns the app window only (PNG equals the 900x380 window); Stop ends the group and every descendant. Unit: approval literal, stop after reap signals nothing, bounded in-memory log, covered window refused |

## Independent review (fresh context, 2026-12-06)

| # | Finding | Severity | Outcome |
|---|---|---|---|
| 1 | Trusted raw `Html` from a design renders in the Designer document | important | Fixed `f44add4` (labelled placeholder in design and simulate; native test `724bfc1`) |
| 2 | `stop()` after the child was reaped could SIGKILL a reused group | important | Fixed `91e1edd` |
| 3 | Screenshot could include pixels of a window covering the app | important | Fixed `91e1edd` (refused with CONFLICT); Wayland not covered |
| 4 | No test runs a real `uv run` child | important | Deferred to F07 (needs an installed wheel offline); no-execution test added `91e1edd` |
| 5 | Installed-wheel launch not shown | important | Deferred to F07-01 (installed wheel resources) |
| 6 | Parity thin (3–4 nodes, no geometry) | minor | F04 native complex fixture extends it |
| 7 | Simulate mode could open links with the system browser | minor | Fixed `724bfc1` (logged, `os.open` never called; native spy) |
| 8 | A failed open stopped a valid preview | minor | Fixed `04ef843` |
| 9 | Run log unbounded on disk | minor | Fixed `91e1edd` |
| 10 | Overlay Escape listener moved from `window` to the host root | minor | Accepted: no caller depends on `window` dispatch |
| 11 | Approval lives in the page | backlog | Accepted with item 1 fixed (page cannot be scripted by a design) |
| 12 | A superseded edit result is dropped until the next CONFLICT | backlog | Accepted (recovers on the next round trip) |

## Not verified

Windows, macOS, Wayland screenshots, `uv run` as the interpreter (F07), New/Open through
the native folder dialog (stubbed in the native test), page CONFLICT reconcile in the GUI
(unit-tested in `tests/frontend/designer_sync.test.ts`).
