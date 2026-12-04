# P09.03 maintenance rehearsal logs (2026-12-04)

One log per command; each ends with its exit code where the log was redirected by the rehearsal. Record: `maintenance/reviews/2026-12-04-rehearsal.md`.

- 01-05: `gh` upstream releases, advisories, issue #1846
- 06, 06b: `uv lock --upgrade --dry-run`, `uv tree --outdated --depth 1`
- 07, 08: `npm outdated` (exit 1 = outdated packages), `npm audit --omit=dev --json`
- 10-24: every generator/inventory `--check` from `tools/check_all.sh` (all exit 0)
- 30: `pytest -n 4 tests/unit tests/protocol` (3646 passed, 1 skipped)
- 31: `pytest tests/ui/test_security_native.py -k adr016` (3 passed)

Pins and lockfiles were not changed.
