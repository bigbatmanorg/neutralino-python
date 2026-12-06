# F04 — complete visual design: evidence

Date: 2026-12-06. Frozen design and deviations: `DESIGN.md` (deviations below). User
documentation: `docs/designer.md`. Linux: Debian 13 x86_64, CPython 3.13, WebKitGTK on a
private Xvfb. Windows and macOS: deferred by the owner (2026-12-06).

## Commits

Python side: `9be1be3` structure rules, `c969576` ops/assets/theme/schemas, `6a2ac1b`
classification and coverage ledger, `4c49be9` undo/redo/draft/external/fragments with the
crash test, `832c2d4` adoption, `60d4f6c` docs. Page: `4580a5b` editors, `f44add4` and
`724bfc1` trusted-code placeholder and simulated links (F03 review), `a84f579` slots and
clipboard, `4b1acd3` remote gestures, `a81b1ed` resize, `592b7ad` workbench, `f3725ef`,
`9af4a4e`, `7d0558c`, `d1188af` native tests and the fixes they found, `1c08ec7` evidence.

## Acceptance

| ID | Evidence |
|---|---|
| A-F04-01 | `development/structure.py` (ancestor rules mirrored from the renderer table, pinned equal by a test that parses `display.tsx`), `INVALID_PARENT` in validation (`tests/unit/test_design_structure.py`); page `structure.ts` checks drops before sending. Native complex fixture (Grid, SplitPane, AppShell, Tabs, Accordion, Stepper, Modal): keyboard move into AppShell `navbar` one `move_node`; GridColumn out of its Grid refused with no RPC; resize gesture `{span: 4}`; Modal open on the canvas; pages panel `add_page` (screenshots 01–05, 12) |
| A-F04-02 | `reports/final-cycle/F04/coverage.json` (`tools/designer_coverage.py --check` in the gate): 249 types classified (visual 180, structural 57, behavior 10, trusted_code_only 2, unsupported 0), all 21 prop kinds mapped to an editor; page editors per kind with node tests (29), records table cell edit in the native test |
| A-F04-03 | Python: `tests/unit/designer/{test_history,test_crash}.py`, the crash test kills a real child after 1, 2, 3 edits and at every commit step (prepared, applying, applied_1, published, committed) and a fresh service restores every edit. Native: Ctrl multi-select, Ctrl+C/V one `paste_nodes` with remapped ids, Ctrl+D, Ctrl+Z/Y through `designer_undo/redo`; Designer process SIGKILLed then a second Designer restores the draft; an external write shows the reload dialog (screenshots 06–10) |
| A-F04-04 | Theme keys checked by the SDK theme; canvas-only scheme/primary/viewport presets (light/dark screenshots 01, 05; 375 px viewport 14); assets validated (`set_asset` refused for a missing file, accepted for a package file); fragments save and insert with new ids (`tests/unit/test_design_ops.py`, native) |
| A-F04-05 | `development/adopt.py` AST only; `tests/unit/test_adopt.py`: emitted round trip, hand-written app, unsupported mix with file/line diagnostics, nothing imported or executed (import-marker fixture and guarded builtins); native adopt wizard dry run: 1 page adoptable, 3 code-managed with diagnostics, the fixture's marker never written (screenshot 11) |

## Deviations from DESIGN.md (accepted)

- Theme keys are the SDK theme's (`color_scheme, primary_color, font_family, radius,
  spacing, font_sizes`); the others need SDK theme and renderer support (backlog).
- Save writes the whole working document in one transaction (`DesignProject.put`), so undo
  past a save works; the draft stores the working document, restored only on the same disk
  revision (else `CONFLICT STALE_REVISION`, draft kept); edits wait while a draft is
  undecided (`DRAFT_PENDING`); a draft is never replaced by another Designer session.
- Structure rules are stricter where adapters drop other children (Tabs, Stepper, Tour,
  SplitPane, Timeline accept only their parts; TabsTab inside TabsList).
- Adopt writes only into the project (no "beside" destination in the RPC/CLI); slot keyword
  arguments are accepted; bindings, state and extra windows are not adopted (pages with
  callbacks stay code-managed).

## Not verified

Windows, macOS; pointer drag into a named slot (keyboard path tested); SplitPane `sizes`
and `w`/`h` resize in a real window (node tests only); every editor kind in a real window
(node tests); system clipboard paste event; "Keep mine" and Discard dialog branches; page
and asset removal in the GUI. Known visual issue: AppShell header/footer paint above an
open Modal's backdrop on the canvas (not investigated; may also occur in the runtime).
The draft write is atomic but not fsynced (safe against a killed process, not power loss).
