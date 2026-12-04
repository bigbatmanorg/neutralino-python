# Independent audit remediation (A01–A32)

Input: `reports/independent-audit/AUDIT.md` (2026-12-03) and its prompt. Baseline commit
`20d8460` (audit inputs committed as `4b257c6`). This file is the tracked checklist; status
values: FIXED (code + regression test, failing before), MITIGATED (partial, residual risk
stated), BLOCKED (cannot be closed here; blocker named), DOCUMENTED-DISAGREEMENT (evidence
says the finding is wrong or different), OPEN.

## Baseline (2026-12-03, commit 20d8460 + lint exclusion of the audit inputs)

| Item | Result |
|---|---|
| Machine | Debian 13 x86_64, KDE Plasma Wayland session; native tests under a private Xvfb |
| Python / websockets / uv | 3.13.5 / 17.4 (locked) / 0.13.10 |
| Pinned runtime | neutralinojs v6.11.0, `neutralino-linux_x64` sha256 `b6ac7dec872810037a74cb64dcb3671c3cc955ecec4511fda22e9b57b4228a1e` |
| `./tools/check_all.sh -rs` | ruff, format, pyright (strict, 0 errors), inventory/generator/explorer/upstream-scan/contracts checks pass; pytest **824 passed, 1 failed, 2 skipped** (exit 1) |
| Failure | `tests/unit/test_process_ownership.py::test_fatal_signal_stops_owned_runtime_and_removes_root[SIGHUP]` — intermittent (2 of 5 isolated reruns): child does not die from the re-raised SIGHUP within 10 s. Not in the audit; tracked under A20 |
| Skips | opt-in live Wayland smoke; per-window focus not observable on Xvfb without a window manager |
| `reports/independent-audit/reproduce.py` | every observation in `reproduction.log` reproduced on the baseline (A02, A04, A06, A08, A09, A11, A13, A14, A16, A17) |
| Upstream releases (GitHub API) | latest stable is still v6.11.0 (2026-11-30); `nightly` and `main` (790080cb7e) carry no change to the HTTP server code |

## Checklist

| ID | Sev | Evidence (audit) | Status | Regression tests | Commit | Blockers / notes |
|---|---|---|---|---|---|---|
| A01 | P0 | REPORTED | OPEN | | | |
| A02 | P0 | CONFIRMED | OPEN | | | |
| A03 | P0 | STATIC | OPEN | | | |
| A04 | P0 | CONFIRMED | OPEN | | | |
| A05 | P0 | STATIC | OPEN | | | |
| A06 | P0 | CONFIRMED | OPEN | | | |
| A07 | P1 | CONFIRMED | OPEN | | | |
| A08 | P1 | CONFIRMED | OPEN | | | |
| A09 | P1 | CONFIRMED | OPEN | | | |
| A10 | P1 | STATIC | OPEN | | | |
| A11 | P1 | CONFIRMED | OPEN | | | |
| A12 | P1 | STATIC | OPEN | | | |
| A13 | P1 | CONFIRMED | OPEN | | | |
| A14 | P1 | CONFIRMED | OPEN | | | |
| A15 | P1 | STATIC | OPEN | | | |
| A16 | P1 | CONFIRMED | OPEN | | | |
| A17 | P1 | CONFIRMED | OPEN | | | |
| A18 | P1 | STATIC | OPEN | | | |
| A19 | P1 | STATIC | OPEN | | | |
| A20 | P1 | STATIC/GATE | OPEN | | | |
| A21 | P1 | STATIC | OPEN | | | |
| A22 | P1 | STATIC | OPEN | | | |
| A23 | P2 | GATE | OPEN | | | |
| A24 | P2 | GATE | OPEN | | | |
| A25 | P2 | GATE | OPEN | | | |
| A26 | P2 | GATE | OPEN | | | |
| A27 | P2 | GATE | OPEN | | | |
| A28 | P2 | STATIC/GATE | OPEN | | | |
| A29 | P2 | GATE | OPEN | | | |
| A30 | P2 | STATIC | OPEN | | | |
| A31 | P2 | P2 | OPEN | | | |
| A32 | P2 | GATE | OPEN | | | |
