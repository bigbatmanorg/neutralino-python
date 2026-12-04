---
name: neutralino-maintenance
description: Maintain the neutralino-python toolkit itself - run the periodic review, track upstream runtime and dependency releases and issues, keep the issue register and compatibility matrix honest, update pins only when tests pass, and avoid scope expansion. Use it for a monthly review, an upstream bump, a defect triage, or before calling a version ready.
---

# neutralino-maintenance

For the owner or an agent maintaining the repository (not for app authors). The audience is one person: a
working, stable toolkit beats new features. The pinned core and client are Neutralinojs 6.11.0, used stock
(no fork without the owner's approval). You need the repository checkout for everything below; these paths
are in the repository, not in this skill.

## Records (canonical, machine-readable JSON)

| File | Holds |
|---|---|
| `maintenance/issues.json` | risks, limitations, deferred defects: id, title, severity, status, source, mitigation_or_action, review_trigger, acceptance_reason, evidence |
| `maintenance/upstream.json` | pinned upstream projects and the issues tracked against them, `last_review` |
| `maintenance/compatibility.json` | platform and feature entries (priority, current status, historical evidence) |
| `maintenance/reviews/YYYY-MM-DD.md` | one report per review: environment, upstream status, changed pins, tests, risks, decisions, commit |
| `decisions/ADR-*.md`, `reports/` | historical evidence; never erased, never counted as a new test pass |

Statuses: `pending`, `investigating`, `mitigated`, `accepted-risk`, `fixed`, `blocked`.
`accepted-risk` is not a pass: it needs the impact, the conditions and a review trigger. Only close a
record with evidence (a test, a reproduction, an upstream fix verified on the pinned build).

```python
import json
from pathlib import Path

register = json.loads(Path("maintenance/issues.json").read_text("utf-8"))
open_items = [i for i in register["issues"] if i["status"] not in ("fixed", "mitigated")]
for item in open_items:
    print(item["id"], item["severity"], item["status"], item["title"])
```

## The review (monthly, or before a release)

1. Read `AGENTS.md`, the specs, `maintenance/*.json`, the ADRs, the lock files (`uv.lock`,
   `package-lock.json`, `src/neutralino/_data/upstream-lock.json`) and the latest test evidence.
2. Check upstream: new Neutralinojs core and client releases, security advisories, and the tracked issues
   (including core issue 1846, the HTTP server exposure SEC-001). Verify each tracked item's current status
   on the pinned build; never assume it is fixed.
3. Reproduce relevant problems in isolation (private display, temp directories, marker files; never against
   the user's live state).
4. Fix practical defects with a failing test first. Remove an obsolete workaround only after a regression
   test proves it unnecessary. Fix any defect in the normal workflow; document accepted residual risk.
5. Update pins selectively: only when the full gate passes. If a new version is incompatible keep the known-good
   pin, record why and set the next review date. Do not update every dependency or rewrite the architecture.
6. Regenerate what depends on the pins: contracts, API wrappers, UI contracts, docs, skills, compiled assets
   (`tools/generate_api.py`, `generate_ui.py`, `generate_docs.py`, and the others the gate checks; each has
   `--check`). Compiled assets and generated copies: `uv run --no-project python tools/build_dist.py
   --prepare-only` (npm ci with the Node in `.nvmrc`, bridge copies, emoji data, renderer); in a fresh clone or
   source archive run it before `uv sync`.
7. Run the full gate once, `tools/check_all.sh` (ruff, pyright, every generator `--check`, the whole pytest
   suite in parallel then the serial window tests). Also the clean-wheel and packaging tests, and the release
   build `uv run --no-project python tools/build_dist.py` (refuses incomplete artifacts; writes SHA256SUMS).
8. Update `maintenance/*.json`, `compatibility.json`, add `maintenance/reviews/<date>.md`, commit locally.
   Do not push, tag or publish without the owner's authorization.

## Rules

- No scope expansion: no new features, abstractions or platforms during a maintenance review. A blocked
  optional platform (Windows, macOS, Wayland live checks) is a recorded limitation, not a reason to stop.
- Never write "verified" for a platform or feature without evidence in the matrix. Manual-only checks stay
  separate (`reports/manual-checklist.json`, `docs/manual-checklist.md`): unverified until someone runs them.
- Do not equate historical acceptance (an old ADR) with a new pass.
- Never fabricate evidence, test counts or approvals; a skipped test is not a pass; zero collected tests is a failure.
- The generated docs and skills must not drift: `uv run python tools/generate_docs.py --check` prints
  "docs, skills and examples up to date".
- The final verdict distinguishes an automated release candidate from a fully verified release.

## Pitfalls

- A mock answering where the runtime should (a green suite that never started the pinned binary).
- Stale generated assets after a pin change (renderer digest, contracts, wrappers).
- Running the window tests under heavy parallel load (they run serially for a documented upstream reason).
- Updating the pin without re-measuring ADR-016 (HTTP traversal, token exposure): it must be re-reproduced
  on the new build.

## References

- [references/review-process.md](references/review-process.md): the review checklist in order, evidence to record, handoff prompt.
- [references/records.md](references/records.md): register fields, statuses, how to write an accepted risk, upstream tracking.
- [references/platforms-and-gates.md](references/platforms-and-gates.md): platform matrix rules, gates, what each check proves.
