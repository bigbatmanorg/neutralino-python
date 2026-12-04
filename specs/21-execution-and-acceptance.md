# 21 — Autonomous execution and final acceptance

## Process
`tasks.json` authoritative active P00–P11, each task has deliverables and executable evidence requirement; all initially pending. Existing native tasks archived, not reset/reimplemented. Record status pending/in-progress/passed/blocked/accepted-limitation (latter only for documented nonmandatory/platform/risk criteria; never for required functionality). Update evidence with command, date, environment, actual exit code/output path, commit, test IDs; maintain `reports/PROGRESS.md`, per-phase reports, coverage inventory, maintenance records. Never mark passed on compilation alone where runtime behavior required. Use TDD and independent subagents when available, verify result, local commits per phase. On resume inspect git and first unmet gate. P00 hard gate automatically proceeds if all pass; unresolved fundamental architecture failure stop before P01. Later blockers: continue unrelated work, final status accurate. No arbitrary time promise. No publish/push/tag.

| Phase | Gate |
|---|---|
| P00 | All spec 14 vertical slice probes incl real runtime, wheel, offline, hybrid, state, performance; freeze protocol/ADR. |
| P01 | Original SDK preserved, exact coverage frozen, canonical build/workspace, provenance, baseline failures triaged, no active second project. |
| P02 | UI engine/state/session/form/theme lifecycle complete, unit/browser/real-runtime tests and concurrency/limits. |
| P03 | All primitive/core/behavior rows resolved with typed wrappers, generator check, render/event/keyboard tests. |
| P04 | All advanced/composite/server-driven rows resolved, real forms/tables/charts/editors/scheduler/blocks, large-data tests. |
| P05 | Three modes, local assets, JS/React adapters, custom frontend examples, security checks, compatible original bridge. |
| P06 | 449 rows resolved (native/hooks/patterns/workspace included), Explorer offline install and all-route smoke, source/API links and actual wrappers. |
| P07 | CLI/templates, portable and managed installs incl compiled dependency, public/private fake GitHub and real local update/rollback, no Node runtime. |
| P08 | Offline skills/docs/manifests, generated drift check and export; docs runnable. |
| P09 | Issue register, upstream/pin review, risk decisions, matrix, maintenance rehearsal. |
| P10 | Independent installed-wheel application builds per spec 19, package/run/update without framework modifications; fix gaps and retest. |
| P11 | Independent audit and fixes, full regression, real Linux verification, wheel/sdist, clean offline install, owner checklist, final verdict; optional platform blockers documented. |

## Test matrix
Use existing `tools/check_all.sh` (uv locked, ruff/format, pyright, inventory/generator and native pytest); extend with UI contracts `--check`, renderer TypeScript/lint/build/test, browser interaction and actual Neutralino WebView tests, Explorer separate pytest config until migrated, route smoke that fails on errors, packaging/updater e2e and installed-wheel consumer tests. Pin test tools as dev-only. Existing SDK tests and contract coverage must not be weakened. Record regression baseline original 825 passed/2 skipped (historical), PMO 1171 recorded, not new results. Preserve historical platform limitations. Test Python 3.11 and pinned dev version, Node absent pure Python, offline after pre-cache, isolated HOME/XDG dirs and private displays, no access to real user files or publishing. Real runtime mandatory for critical features, mocks only for protocol/fault/unit/remote fixture. Record performance baseline p50/p95 and memory under load; compare after changes with explained tolerances. No skipped required gate with no reason; manual opt-in checklist separate.

## Final release gate
- Single wheel and sdist built locally, verify metadata/version, contents/assets/skills/templates/Explorer, hashes, third-party notices, clean install outside repo from wheel and sdist (no Node), run examples offline. No runtime dependency on PMO/Git or source checkout.
- All native APIs preserved and regression checks pass, original CLI behavior compatible; no mandatory unresolved tasks, coverage rows complete, docs and generated contracts consistent. User can build Python, hybrid, custom web apps; install/package compiled wheel dependency; public/private updater and rollback proven on local fixtures; no framework edits needed by independent consumer.
- Security/compatibility decisions recorded with evidence and residual risks, mandatory Linux runtime pass, live/manual/platform gaps explicitly classified. Windows tested if available, otherwise unverified. Report accepted risks separately. No fake success, no hidden TODO/placeholder or unresolved critical defect. Do not claim fully verified if mandatory/manual gates remain outstanding.
- Produce `reports/consolidation/FINAL.md`, structured test matrix, coverage report, known limitations, artifact paths + SHA256, exact owner quick test checklist (install, Explorer, Python app, hybrid, package/update smoke), release commands for owner (not executed). Local commits, clean working tree or documented changes. Publishing optional and never performed autonomously.
