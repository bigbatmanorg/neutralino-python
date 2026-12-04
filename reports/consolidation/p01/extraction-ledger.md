# P01 extraction ledger (skeleton)

Source: PMO areas under `explorer/` (moved from the PMO archive; see `migration/README.md`).
Every row is `not yet extracted`. Tests and deletion/replacement reasons are filled in when a row is worked.
Generated alongside `provenance.json` (`tools/verify_provenance.py`).

| Source path | Intended target | Status | Notes |
|---|---|---|---|
| `explorer/app/app.py`, `explorer/app/neutralino.config.json` | `src/neutralino/_data/explorer` | not yet extracted | Explorer app entry and Neutralino config |
| `explorer/app/pmo/__init__.py`, `launch.sh` | `src/neutralino/_data/explorer` | not yet extracted | Package init and launcher |
| `explorer/app/pmo/showcase/registry.py` | `src/neutralino/ui` | not yet extracted | Showcase registry (demo discovery); candidate for UI engine registry |
| `explorer/app/pmo/showcase/{seed,store,system}.py` | `src/neutralino/_data/explorer` | not yet extracted | Seed data, store, system info for demos |
| `explorer/app/pmo/updater.py` | `src/neutralino/updates` | not yet extracted | Updater (GitHub release download via urllib); review against existing SDK update bundle verification |
| `explorer/showcase/core/` (723 files) | `src/neutralino/_data/explorer` | not yet extracted | Core component demos; most repetitive, candidates for generation |
| `explorer/showcase/ui/` (545 files) | `src/neutralino/ui` | not yet extracted | UI component demos / blocks |
| `explorer/showcase/extensions/` (456 files) | `src/neutralino/_data/explorer` | not yet extracted | Extension demos |
| `explorer/showcase/hooks/` (363 files) | `src/neutralino/ui` | not yet extracted | Hook demos (state/event hooks) |
| `explorer/showcase/native/` (234 files) | `src/neutralino/_data/explorer` | not yet extracted | Native API demos |
| `explorer/showcase/patterns/` (168 files) | `templates` | not yet extracted | Pattern demos; candidates for templates |
| `explorer/showcase/workspace/` (60 files) | `src/neutralino/_data/explorer` | not yet extracted | Workspace shell demos |
| `explorer/showcase/conftest.py` | reference only | not yet extracted | Test configuration for showcase |
| `explorer/web/src/App.tsx`, `main.tsx` | `src/neutralino/_data/explorer` | not yet extracted | App shell |
| `explorer/web/src/shell/` (Layout, Home, DemoPage, NotFound, devhooks, primaryColor) | `src/neutralino/_data/explorer` | not yet extracted | App shell pages |
| `explorer/web/src/theme.ts` | `src/neutralino/ui` | not yet extracted | Theme; compare with `src/neutralino/ui/_theme.py` |
| `explorer/web/src/lib/` (backend, catalog, format, native, placeholder) | `src/neutralino/_data/explorer` | not yet extracted | Frontend helpers |
| `explorer/web/src/workspace/` (WorkspaceShell.tsx, buttons, combobox, data-display, feedback, inputs) | `src/neutralino/_data/explorer` | not yet extracted | Workspace blocks |
| `explorer/web/src/bridge/python-bridge.{mjs,d.mts}` | reference only | not yet extracted | Bridge copies; active ones are the audited SDK version (see `migration/pmo/*.diff`) |
| `explorer/web/{index.html,postcss.config.cjs,public/}` | `src/neutralino/_data/explorer` | not yet extracted | Web entry assets |
| `explorer/web/dist/` | reference only | not yet extracted | Built output; regenerate, do not hand-extract |
| `explorer/scripts/build_release.py` | reference only | not yet extracted | Release asset builder (see findings) |
| `explorer/scripts/scaffold.py` | templates | not yet extracted | Scaffolding |
| `explorer/scripts/{smoke.sh,verify_demos.sh}` | reference only | not yet extracted | Smoke/verify scripts |
| `explorer/installers/install.sh` | reference only | not yet extracted | Installer pulling from PMO GitHub releases |
| `explorer/docs/{mantine-showcase-plan,showcase-conventions}.md` | reference only | not yet extracted | Conventions to inform the extraction |
| `explorer/tests/`, `explorer/pytest.ini` | reference only | not yet extracted | PMO tests; port real behavior tests with each extracted feature |
| `explorer/reports/PROGRESS.md` | reference only | not yet extracted | Historical PMO evidence |

## Archived publisher (inert)

`migration/pmo/scripts-release.py.original` is the archived PMO publisher. It is inert: do not run it. It was only read as text. It contains `git add`, `git commit`, `git tag`, `git push --atomic origin master ...` and a printed `gh release create` hint (lines ~57-70).

## Publisher and remote git dependency findings (grep, factual)

Pattern: `git push|twine|gh release|npm publish|git\+`

- `explorer/` (excluding `node_modules`, `dist`): no `git push`, `twine`, `npm publish` or `git+` matches. Matches for `gh release`:
  - `explorer/installers/install.sh` lines 6, 15, 66: `gh release download` from `bigbatmanorg/PMO` (download only, usage comment and fallback download path).
  - `explorer/reports/PROGRESS.md` lines 52, 61: documentation text mentioning `gh release download`.
- `explorer/scripts/build_release.py` has no publishing commands; it runs `neutralino build` via subprocess and writes archives under `dist/` plus a manifest whose URLs point to `https://github.com/<REPO>/releases/download/...` (URL strings only, nothing is uploaded).
- No active publisher script found in `explorer/`. The only publisher is the inert `.original` file above.
- No remote git dependency in active files: `tools/verify_provenance.py` finds 0 `git+`/git-source matches in `pyproject.toml`, `package.json`, `uv.lock` (`explorer/package.json` does not exist).
