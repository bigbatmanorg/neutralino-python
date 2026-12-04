# Review 2026-12-04 (dry rehearsal, task P09.03)

Rehearsal of `maintenance/REVIEW_PROMPT.md`. No pin, lockfile or generated file was changed. Logs: `reports/consolidation/p09/rehearsal/` (file numbers below).

Environment: Debian 13 x86_64, Linux lab host, repository at the P08 completion state (`ea389c1`), tree clean before the run, `.upstream/` already fetched at the pinned commits, `node_modules` present.

## Upstream (read only)

| Item | Pin | Latest seen | Log |
|---|---|---|---|
| Neutralinojs core | v6.11.0 | v6.11.0 (released 2026-11-30; a nightly pre-release exists, ignored) | 01 |
| neutralino.js client | v6.11.0 | v6.11.0 (2026-11-30) | 02 |
| Core security advisories (`gh api .../security-advisories`) | - | none published (`[]`) | 03 |
| Client security advisories | - | none published (`[]`) | 04 |
| Core issue #1846 (ADR-016 traversal) | - | still OPEN, last updated 2026-09-26, 1 comment | 05 |

v6.11.0 notes (new: `tryFallbackModes`, `logging.format`, `filesystem.getOpenedFiles`) are already the pinned version; nothing newer to evaluate.

## Dependencies

| Command | Result | Log |
|---|---|---|
| `uv lock --upgrade --dry-run` | Resolved 15 packages, no lockfile changes detected | 06 |
| `uv tree --outdated --depth 1` | no newer versions shown | 06b |
| `npm outdated` | 17 packages: all `@mantine/*` 9.8.3 -> 9.9.0; `@types/node` 22.20.7 -> 26.6.11 | 07 |
| `npm audit --omit=dev --json` | online, 0 vulnerabilities of any severity (185 prod deps) | 08 |

## Regeneration, API and coverage (`--check`, all exit 0)

`author_inventory`, `check_inventory` (127 native routes, 143 client exports, 144 entries: 138 wrapped, 4 sdk-equivalent, 2 js-only), `generate_api`, `generate_explorer`, `generate_catalogue`, `generate_docs`, `sync_bridge`, `verify_provenance`, `freeze_coverage`, `close_coverage`, `generate_ui`, `emoji_data`, `build_assets`, `scan_upstream`, `author_contracts` (logs 10-24). No drift. The `tools/check_all.sh` lines for ruff, pyright and `typecheck:renderer` and the full pytest passes were not run (gate belongs to the lead).

## Regressions

- `nice -n 10 uv run pytest -q -p no:cacheprovider -n 4 tests/unit tests/protocol`: 3646 passed, 1 skipped (NTFS junctions, Windows only), 40 s (log 30).
- `pytest tests/ui/test_security_native.py -k adr016` (named in issues.json): 3 passed, native runtime, 1.9 s (log 31). The measured ADR-016 behaviour is unchanged.
- Not run: full `check_all.sh`, e2e, `consumer_check.py` (nothing changed, so no gate was warranted).
- Performance: not run. `docs/performance.md` names no reproducible benchmark command (its figures came from an uncommitted scratch script); only the stream test is recorded. Running `tests/e2e/test_rpc_page.py` is only warranted after a runtime change.

## Candidate updates and decisions

| Candidate | Decision | Reason |
|---|---|---|
| Core/client 6.11.0 | keep (already latest) | no newer release |
| Python deps | keep | lock already current |
| `@mantine/*` 9.8.3 -> 9.9.0 (minor, all 16 packages together) | adopt later | no advisory, no known need; a UI bump needs `build_assets.py`, regenerated Explorer/screenshots and the UI/e2e gates, which is a gate-sized job, not part of a dry run |
| `@types/node` 22 -> 26 | keep | major jump; the Node installed here is v22.23.5, types should match the runtime major |
| Issue #1846 | keep tracked | still open upstream; local ADR-016 tests unchanged |

## Corrections made to REVIEW_PROMPT.md

The prompt was one paragraph with no commands, no review file path or format, no baseline step, no pin-update procedure and no regeneration list. Rewrote it as eight numbered steps with the exact commands run in this rehearsal (read, upstream/deps, reproduce, baseline, selective update, regenerate, full gate and wheel check, record). The ADR-016 test command and `fetch_upstream.py` were checked to work as written. `maintenance/README.md` still says no review has been run; the owner of that file should note this one.

## Next review

Due 2027-01-04 (monthly), or earlier on: a core/client release newer than v6.11.0, a security advisory for either, a change in issue #1846, or a Mantine/uv/npm security advisory. First action then: step 2 of the prompt.
