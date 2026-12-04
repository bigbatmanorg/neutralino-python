# The review, step by step

Give a fresh agent only the repository; the handoff text lives in `maintenance/REVIEW_PROMPT.md`:
review the complete installed toolkit, check actual upstream releases/issues/security fixes, confirm whether
tracked issues remain, reproduce in isolation, fix practical defects, remove obsolete workarounds only after
regression tests, update pins selectively, retain known-good versions when incompatible, regenerate assets, run
full regressions and a clean wheel test, update the records and commit locally. Do not expand scope, rewrite
working architecture, invent passing tests, publish or push without authorization.

## Order of work

1. **Baseline.** `git status` (preserve user work), `uv sync --locked`, note pre-existing failures. Read the
   records listed in the skill entry.
2. **Upstream.** For each entry of `maintenance/upstream.json`: latest release of the pinned project, advisories,
   the tracked issues. Primary sources only (release notes, tags, the upstream repository, a real runtime
   response). `tools/fetch_upstream.py` recreates the git-ignored `.upstream/` from the lock with SHA-256 checks.
3. **Reproduce.** Isolated probes: private Xvfb, temporary home and data directories, marker files, ephemeral ports.
   Re-measure ADR-016 whenever the runtime pin changes (path traversal, Host/Origin checks, token exposure).
4. **Decide per finding:** fix now (normal-workflow defect, critical), mitigate, accept the risk with conditions,
   block (needs access you lack), or defer. Critical issues in a usable normal workflow must be fixed or the
   result is "not ready".
5. **Change.** Failing test first. Smallest coherent change. Selective pin updates only with a green gate. If a
   new upstream is incompatible keep the old pin and record why and the next review date.
6. **Regenerate** whatever the pins feed: API wrappers and inventory, UI contracts and renderer assets,
   docs and skills (`tools/generate_docs.py`), the bridge copy (`tools/sync_bridge.py`).
7. **Gate.** `tools/check_all.sh` once, under `nice`, one gate at a time; then the clean-wheel/packaging checks
   (`tests/unit/test_cli_wheel.py`) and real-runtime e2e tests. Record pass/fail/skip counts honestly.
8. **Record.** Update `maintenance/issues.json`, `upstream.json` (`last_review`), `compatibility.json`; write
   `maintenance/reviews/<YYYY-MM-DD>.md` (environment, upstream status, changed pins, tests, risks, decisions,
   artifacts, commit); commit locally with an imperative message. No push, tag or release without approval.

## What a review report must say

What ran (commands, counts), on which revision and environment, what was not checked (platforms, manual
cases), what changed, which risks remain accepted and their review trigger. A report never turns "not run" into
"verified".
