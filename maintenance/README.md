# Maintenance

Canonical records: `issues.json` (risks, limitations, deferred defects), `upstream.json` (pins and issue tracking), `compatibility.json` (platforms). Historical SDK evidence remains in `reports/` and `decisions/`. Do not equate historical acceptance with a new test pass. Review using `REVIEW_PROMPT.md`, record results under `reviews/YYYY-MM-DD.md`, update locks/generated assets and tests only when justified. See spec 20. No automatically expanded scope or mandatory upstream upgrades. Fix normal-workflow defects, document accepted residual risk and conditions; never waive mandatory implementation gates. No publication without owner approval.

History: the pre-release history was squashed into the first public commit `b7f5d61` on 2026-12-04. Register evidence `commit <sha>` entries point at that commit; older commit IDs quoted in prose, `tasks.json` and `reports/` name pre-release commits that are no longer in the repository.
