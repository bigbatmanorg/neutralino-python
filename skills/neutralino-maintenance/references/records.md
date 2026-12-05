# Records

## `maintenance/issues.json`

`{"schema_version": 1, "note": ..., "issues": [...]}`; each issue has `id`, `title`, `severity`, `status`,
`source`, `mitigation_or_action`, `review_trigger`, `target_phase`, `last_verified`, `acceptance_reason`, `evidence`.

- Statuses: `pending`, `investigating`, `mitigated`, `accepted-risk`, `fixed`, `blocked`.
- `accepted-risk` entries must state the impact that remains, the conditions under which it is acceptable
  (for example "trusted single-user local machine") and the review trigger (for example "next upstream
  release"). They are not passes and do not appear as passed tests in any report.
- Close a record (`fixed`) only with evidence: a regression test, a reproduction on the pinned build, or a
  verified upstream fix. Record the date in `last_verified`.
- Do not silently dismiss a significant defect or a missing mandatory function; do not add speculative items.
- `tests/unit/test_maintenance_register.py` validates the register's shape; run it after editing.

Examples of what is tracked: upstream local HTTP file exposure and token race (SEC-001, high, accepted risk with
mitigations: loopback, port 0, `tokenSecurity: "one-time"`, window mode, restricted profile, per-app staging);
shared page/Python allow list (ADR-006: not an independent sandbox); unsigned update manifests (integrity
only); macOS unverified; Windows tray attaching to another app's window (upstream); manual GUI checks
pending.

## `maintenance/upstream.json`

`tracked`: project, `pin`, `source` (lock file), `issues` (register ids), `url`; and `last_review`.
Projects: Neutralinojs core and client (6.11.0, `src/neutralino/_data/upstream-lock.json`), Mantine and
frontend dependencies (`package-lock.json`), Python dependencies (`uv.lock`).

## `maintenance/compatibility.json`

Per platform: priority, current consolidation status, historical evidence. Allowed wording follows the evidence:
"verified" only with a run recorded; "smoke-verified", "verified under a private Xvfb only", "not verified" are
the honest shades. Keep it in step with `docs/platforms.md`.

## Rules for editing records

- JSON only (no YAML dependency). Keep keys and the schema version; add fields only with a decision.
- Historical ADRs and reports are evidence: append new notes, never rewrite or erase.
- One review file per date under `maintenance/reviews/`.
