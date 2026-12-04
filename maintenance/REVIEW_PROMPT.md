# Maintenance review prompt

Give this file to a coding agent (or follow it by hand) in the repository root, monthly or when a trigger in `maintenance/issues.json` fires. Run commands from the repository root with `nice -n 10`. It needs `uv`, Node (the version in `.nvmrc`), `git`, `gh` (logged in, read only) and network access. It also works from a source archive without `.git` (skip the `git` steps).

Goal: confirm the installed toolkit still works, learn what upstream and the dependencies did, and change a pin only when the tests prove it is safe. Do not expand product scope, rewrite working architecture, invent passing tests, publish, tag or push. Commit locally only.

## 1. Read (no commands change anything)

`AGENTS.md`, `specs/20-maintenance-platforms.md`, `maintenance/README.md`, `maintenance/issues.json`, `maintenance/upstream.json`, `maintenance/compatibility.json`, the newest files in `maintenance/reviews/` (the last review states the next trigger), `decisions/` (ADRs), `contracts/upstream-lock.json` (core and client pins with commit and sha256), `uv.lock`, `package-lock.json`, `reports/PROGRESS.md`. Run `git status`; stop and ask if the tree is not clean.

## 2. Upstream and dependencies (read only; changes no file)

```
gh release list -R neutralinojs/neutralinojs -L 6          # compare the newest non-nightly tag with the pin
gh release list -R neutralinojs/neutralino.js -L 6
gh api repos/neutralinojs/neutralinojs/security-advisories
gh api repos/neutralinojs/neutralino.js/security-advisories
gh issue view 1846 -R neutralinojs/neutralinojs --json state,title,updatedAt,closedAt   # ADR-016 traversal; also check each upstream issue named in issues.json
uv lock --upgrade --dry-run          # "No lockfile changes detected" means Python deps are current
npm outdated                          # exit 1 with a table is normal
npm audit --omit=dev --json
```

Skip nightly pre-releases. For every newer release read its notes and compare with the issue register (does it fix or change anything tracked?). A security advisory that affects a pinned version is reported to the owner first and recorded in `issues.json`.

## 3. Reproduce tracked issues

For each issue in `issues.json` whose `review_trigger` fired, run the test or probe it names (for ADR-016: `uv run pytest -q tests/ui/test_security_native.py -k adr016`; it asserts the measured behaviour and fails when it changes). Fix practical defects with a failing test first. Remove a workaround only after a regression test shows it is obsolete. Set status per spec 20; an accepted risk is not a passed test.

## 4. Baseline before any change

```
uv run --no-project python tools/build_dist.py --prepare-only   # npm ci + generated files; needed before uv sync in a fresh tree
uv sync --locked
uv run python tools/fetch_upstream.py      # only if .upstream/ is missing; verifies the pinned sha256 values
nice -n 10 uv run pytest -q -p no:cacheprovider -n 4 tests/unit tests/protocol
```

Record counts. Pre-existing failures are recorded, not hidden.

## 5. Update pins selectively (only for candidates you decided to adopt)

One candidate at a time; commit each separately; keep the old pin if anything fails.

- Neutralino core/client: edit `contracts/upstream-lock.json` (tag, commit, archive size/sha256, binary sha256 values; `fetch_upstream.py` and `gh release view <tag> -R neutralinojs/neutralinojs --json assets` give the digests), copy it to `src/neutralino/_data/upstream-lock.json` (the two files must be byte-identical), delete `.upstream/`, run `uv run python tools/fetch_upstream.py`, then regenerate (step 6) and compare the scan diff (`git diff contracts/`): new, removed or changed routes mean the API review in step 6 must pass before adopting.
- Python: `uv lock --upgrade-package <name>`. Frontend: `npm install <pkg>@<version> --save-exact` as the repository already pins, then `uv run --no-project python tools/build_dist.py --prepare-only` to rebuild compiled assets.
- Mantine and other frontend packages move together (same version across all `@mantine/*`).

## 6. Regenerate and compare

Each generator must report no drift (a non-zero exit after an update means run it without `--check`, review the diff, commit it):

```
uv run python tools/inventory/author_inventory.py --check
uv run python tools/inventory/check_inventory.py
uv run python tools/generate_api.py --check
uv run python tools/generate_explorer.py --check
uv run python tools/generate_catalogue.py --check
uv run python tools/generate_docs.py --check
uv run python tools/sync_bridge.py --check
uv run python tools/freeze_coverage.py --check
uv run python tools/close_coverage.py --check
uv run python tools/generate_ui.py --check
uv run python tools/emoji_data.py --check
uv run python tools/build_assets.py --check
uv run python tools/inventory/scan_upstream.py --check
uv run python tools/inventory/author_contracts.py --check
```

API comparison: `check_inventory.py` and `git diff contracts/` (entry counts, no unwrapped native route). Coverage: the two `*_coverage.py --check` runs. Performance: `docs/performance.md` names no reproducible benchmark command; the figures there came from a scratch script. If you changed the runtime, time `tests/e2e/test_rpc_page.py` (10,000-item stream, baseline about 30 s) and note the result; otherwise write "performance not run" with the reason.

## 7. Full regressions (only when something changed, and before any commit that changes a pin or generated file)

```
nice -n 10 sh tools/check_all.sh          # lint, types, all generators, full pytest incl. native runtime and UI
uv run python tools/consumer_check.py      # clean-wheel install test, offline
uv run --no-project python tools/build_dist.py   # release artifacts, content-verified, dist/SHA256SUMS
```

On a Windows or other lab, follow `maintenance/compatibility.json` and `docs/platforms.md`; a platform you cannot reach is recorded as blocked, never as passed.

## 8. Record and commit locally

1. Write `maintenance/reviews/YYYY-MM-DD.md` (one file per date): environment, every command run with its exact result, upstream versions seen against the pins, each candidate update with a decision (adopt / keep / blocked) and the reason, changed pins, tests with counts, accepted risks, artifacts, commit, and the next review date and trigger.
2. Update `maintenance/upstream.json` (observed latest versions, date checked, `last_review`), `maintenance/issues.json`, `maintenance/compatibility.json`, `maintenance/README.md` if the process changed. Keep command logs in `reports/consolidation/` (one log per command).
3. `git add <exact paths>` and commit with an imperative message. Never push without the owner's approval.

When an update is incompatible, keep the known-good pin, record why and when to look again.
