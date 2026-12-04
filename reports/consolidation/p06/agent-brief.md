# P06 brief (Explorer, examples, row closure)

Binding: AGENTS.md, specs/19 (Explorer), 16, 21, 22. Owner efficiency rules (2026-12-04):
agents never edit `tasks.json` / `reports/PROGRESS.md`; evidence only under
`reports/consolidation/p06/<area>/` (one log per command + short README); native tests wait on
observable state, never fixed sleeps, and a failure under load is a race to fix; agents run only
their area's tests + ruff/format/pyright, serially under `nice -n 10`, never `check_all.sh`;
scope = exactly what the rows and acceptance criteria name.

Global rules update (owner, 2026-12-04, `~/.claude/CLAUDE.md`), applied from here on; where it
conflicts with AGENTS.md the stricter rule wins:
- agents work in the main checkout on disjoint files and commit only their own paths
  (`git add <paths>`), no feature branches; the lead changes shared wiring after verifying;
- nothing is pushed (AGENTS.md: no push without explicit owner approval);
- gates run the full suite once per phase under `nice` with `pytest -n auto`, no agents meanwhile;
- reuse tested solutions from the owner's other projects before designing, and say where from;
- user-visible work gets a GUI check with screenshots on a private display (each one read);
- Windows is tried on the owner's Windows lab before any platform is called untested.

## Architecture decisions

- **Explorer = a Python UI application shipped as package data**: `src/neutralino/_data/explorer/`
  (`app.py` entry, which `neutralino explorer` already launches via `_catalog.explorer_entry()`), using
  only the public `neutralino.ui` API, as an external consumer would. No React shell, no second
  bridge copy, no Node at runtime. The PMO `explorer/` tree stays an inert migration reference.
- **Catalogue generated, not hand-written**: from `contracts/ui/showcase-coverage.json` (449 rows:
  id, title, group, classification, disposition, public_api, tests, evidence, exclusion_reason) and
  `src/neutralino/_data/ui/contracts.json` (props/events/slots/examples). A generator writes
  `_data/explorer/catalogue.json` with `--check` (drift check in check_all). Every one of the 449 IDs
  is reachable by route and by search.
- **Entry page**: classification, disposition, live preview (component rows: the contract examples
  rendered with the real component; blocks: the block), Python source (the runnable example file,
  read from the packaged examples), props/events table from the contract, tests and evidence,
  limitations/exclusion reason, related patterns. Rows with a runnable example get a "Run example"
  action that starts it as its own process (`sys.executable <example>`), so native effects stay in
  that example's own sandbox and permission list; the Explorer itself runs with
  `profile="restricted"`.
- **Examples ship in the wheel**: `src/neutralino/_data/examples/` is generated from `examples/`
  (copy with `--check`, no hand edits), so source view and export work from an installed wheel with
  no absolute dev paths.
- **Example convention** (as `examples/patterns/*.py`): docstring with `Run:` line, `build(app)`
  mounting the page, `main()`; nothing runs on import; safe by default (temp sandbox, confirmation
  before effects), explicit `profile="custom"` allow list when native routes are used.
- **P06.02 PMO hooks**: the PMO `explorer/web/src/lib/backend.ts` hooks (`useQuery`, `useMutation`,
  `useStream`, call log) move, fixed, to the custom React frontend example
  (`examples/react/frontend/src/`), as framework-free controllers + thin React hooks, with node tests
  per regression: stream log status, concurrent mutation loading, query cancel/stale response,
  bounded + redacted call log.

## Work split (at most 2 agents at a time)

1. native examples (39 rows) — `wt/native`.
2. pattern examples (16 rows) + P06.02 hooks.
3. workspace reference applications (10 rows) on `ui.blocks`.
4. Explorer app, catalogue generator, packaged examples, `neutralino explorer` all-route smoke from an
   installed wheel (P06.01, P06.05).
Then: close all rows with `tools/close_coverage.py --phases P06 --write` (lead), P06.04 449/449.
