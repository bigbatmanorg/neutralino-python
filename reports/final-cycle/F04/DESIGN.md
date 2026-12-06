# F04 — complete visual design: frozen design (Linux first)

Date: 2026-12-06. Specs: `final-cycle/specs/05-designer-renderer.md`, `04-project-engine.md`;
contracts `final-cycle/contracts/{design,commands}.schema.json` (brought up to the ops the
code has, plus the ones below). Builds on `F03/DESIGN.md`. Python is the authority for
every rule; the page checks shape only and shows Python's diagnostics.

## Names (final)

### New or changed design ops (`development/design.py`, `commands.schema.json`)

| Op | Fields | Meaning |
|---|---|---|
| `paste_nodes` | `page, parent, slot, index, nodes: [node]` | insert copies; every id remapped to a free one (`remap_ids`), binding triggers inside the copies follow their nodes; result reports the id map |
| `duplicate_node` | unchanged | now also copies the bindings of the subtree with remapped ids |
| `set_asset` | `asset: {id, path, kind: image|icon|font|file}` | `path` relative to the package, checked with `ui._assets.check_app_path` rules (no absolute, no `..`, no symlink, exists) |
| `remove_asset` | `id` | refused while a prop references `asset:<id>` |
| `set_theme` | unchanged op; keys extended within Mantine: `color_scheme, primary_color, font_family, radius, default_radius, headings_font_family, font_size, spacing, breakpoints?` (only these) | |

### Structure rules (`development/structure.py`)

`allowed_parents(type) -> list[str] | None` (None: anywhere) and `slot_rules`, from one
table (the renderer's `STANDALONE.needs` plus Tabs → TabsList/TabsPanel, Stepper,
AppShell slots). `validate_design` and `apply_commands` refuse a node under a wrong
parent (`INVALID_PARENT`). `designer_catalogue` entries gain `parents` and `slots_info`.

### Classification and coverage (`development/designer_meta.py`)

Every contract type gets `{class: visual|structural|behavior|trusted_code_only|unsupported, reason?, category, skeleton?}`.
`tools/designer_coverage.py [--check]` writes `reports/final-cycle/F04/coverage.json`
(every type classified, every prop kind with its editor) and fails on a gap; the gate runs
`--check`. Catalogue entries gain `class`; `unsupported` types are not insertable.

### RPC additions (`designer/_service.py`, `designer/app.py`)

| Method | Params | Result |
|---|---|---|
| `designer_undo` / `designer_redo` | `{base}` | as `designer_edit`; one step = one gesture (one `designer_edit` call); undo past a save is a new edit (allowed) |
| `designer_state` | — | adds `can_undo, can_redo, draft: {commands: n, base_revision} | null, external: {changed, disk_revision}` |
| `designer_restore_draft` | `{accept: bool}` | state; unsaved commands persisted at every edit to `.neutralino/designer/draft.json` (atomic, inside the project, gitignored) are re-applied (accept) or discarded |
| `designer_external` | — | `{changed, disk_revision}`: the page polls every 2 s; `changed` when `design/project.json` changed on disk since open/save |
| `designer_reload` | `{discard: bool}` | state from disk; refused with `CONFLICT` if dirty and `discard` is not true |
| `designer_fragments` | — | `{fragments: [{name, nodes: n}]}` from `design/fragments/*.json` |
| `designer_fragment` | `{name}` | `{name, nodes: [node]}` (the page inserts with `paste_nodes`) |
| `designer_save_fragment` | `{name, page, nodes: [id]}` | writes `design/fragments/<name>.json` (`{schema_version:1, name, nodes}`) atomically; name `[a-z][a-z0-9_-]{0,63}` |
| `designer_adopt` | `{path, dry_run}` | `adopt.adopt(...)` result; with `dry_run: false` writes a new designer project beside or into a project without `design/` |

### Source adoption (`development/adopt.py`, CLI `neutralino adopt --project PATH [--dry-run] [--json]`)

`ast.parse` only: never imports or runs project code. Accepted: module-level or
page-function trees of literal `ui.<Type>(...)` calls, `with ui.<Container>(...):`
blocks, `x.add(child, slot="...")`, page registration with literal route and title.
Every other construct (loops, comprehensions, conditionals around components,
non-literal arguments, unknown keywords, callbacks) gives a diagnostic with file and line
and leaves that page code-managed; nothing is silently dropped. A page is adopted only
when every node in it is accepted. Result: `{pages: [{route, title, file, adopted, diagnostics}], design}`.

## Page (designer/src)

Slot-aware outline (a row per named slot) and drops with Python's parent rules shown;
resize handles mapping to `span` (GridColumn), `ratio`/size props (SplitPane), `w`/`h`;
"open overlay" toggle for Modal/Drawer/Popover in design mode; page and window panel
(`add_page`, `update_page`, `remove_page`, `set_window`); one editor per prop kind
(21 kinds; records/table columns, chart series, schedule events, dates/times, options,
icon, color, size get specialized editors; json is the fallback only for `json`);
multi-select (Shift/Ctrl) with copy, paste, duplicate, delete and Ctrl+Z/Y through the
RPC; draft-restore and external-change dialogs; theme switcher and viewport presets for
the canvas only; assets panel; fragments palette; docs panel from the contract.

## Tests

Python unit per op, rule, RPC and the adopt fixtures (emitted round trip, a hand-written
app, an unsupported mix; a test that `adopt` imports and executes nothing). Crash test:
kill the Designer process between edits and during save → the draft restores, the project
is consistent. Frontend node tests per editor kind against parity fixtures. Native:
complex fixture (AppShell, Tabs, Accordion, Grid, Modal, SplitPane, Stepper) with
keyboard move into a slot, multi-select copy/paste, undo/redo, light/dark screenshots.
