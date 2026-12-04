# P09.01 issue triage (2026-12-04)

Every record of `maintenance/issues.json` re-checked against code, tests and upstream. Tests ran on Linux x86_64 under a private Xvfb with the pinned runtime v6.11.0, at base commit ea389c1 or 128a05e. 128a05e adds only maintenance review files. The working tree also held the lead's uncommitted edits in `src/` and `tools/` while they ran. Upstream status was read with `gh api`: read only, public neutralinojs repositories, 2026-12-04 14:04 UTC (`upstream-status.log`). Platform records (PLAT-*, UPD-002) belong to the platform work and were not changed.

| id | old status | new status | evidence |
|---|---|---|---|
| SEC-001 | accepted-risk | accepted-risk | adr016 native tests re-run (`pytest-security-native.log`). #1846 open, fix PRs #1847/#1854/#1855/#1856 unmerged, 0 advisories, v6.11.0 is latest |
| SEC-002 | accepted-risk | accepted-risk | restricted-profile native test, `tests/unit/ui/test_ui_security.py` |
| SEC-003 | accepted-risk (unverified) | accepted-risk | new `tests/unit/maintenance/test_command_allow_list_native.py` reproduces the double-quote `$(...)` bypass with marker files. Upstream #1835 open, PR #1836 unmerged |
| NATIVE-001 | investigating | mitigated | window gate, SIGTERM shutdown and lifetime tests (`pytest-lifecycle-rpc-perf-native.log`, `pytest-unit-cited.log`) |
| PERF-001 | investigating | accepted-risk | perf test re-measured: click-to-render p50 51 ms, p95 54 ms; keystroke p95 18 ms (`pytest-perf-baseline.log`) |
| PLAT-001 | blocked | blocked (unchanged) | platform work |
| PLAT-002 | blocked | blocked (unchanged) | platform work |
| PLAT-003 | blocked | blocked (unchanged) | platform work |
| PMO-001 | pending | fixed | e6a358e, 36bb9cd, ac9ab37. Update E2E, updater example and installed Explorer tests (`pytest-packaging-updates-explorer-native.log`) |
| PMO-002 | investigating | fixed | 211c315, bf2ff91. `sync_bridge --check` passed for 17 files. New drift-gate test, Node and page RPC tests |
| PMO-003 | pending | fixed | abf670c. `tests/frontend/test_react_calls.py` (11 Node tests) |
| PMO-004 | investigating | fixed | 3393b52, 6c455ea. Updater source tests. New check that no archived PMO identity is left |
| PMO-005 | pending | fixed | a847005, c457e4e. `close_coverage --check`: 431 closed rows, 0 errors. `freeze_coverage --check`: 449 rows |
| PKG-001 | pending | fixed | 36bb9cd, ad788f0. Managed NumPy offline install (native). Portable mode refuses compiled distributions |
| LIC-001 | pending | blocked | needs the owner's statement that PMO-derived material may ship under MIT. Distribution licence test passed |
| VERIFY-001 | pending | fixed | ac9ab37. Installed-Explorer route test. New check that no gate script or test calls the archived scripts |
| UPD-001 | accepted-risk | accepted-risk | checksum, size, tampered-archive and plain-HTTP refusal tests. Impact and conditions now stated |
| UPD-002 | blocked | blocked (unchanged) | platform work |
| UPD-003 | accepted-risk | accepted-risk | `test_missing_interpreter_is_actionable` re-run |
| LIC-002 | accepted-risk | accepted-risk | upstream LICENSE compared (`licence-compare.log`): bodies identical, copyright lines differ. Replace them before a public release |
| UPS-THREAD-001 | accepted-risk | accepted-risk | 6 serial UI tests passed (`pytest-serial-ui.log`). Upstream router.cpp still marshals only on macOS |

Logs (one per command): `pytest-unit-cited.log` (353 passed), `pytest-security-native.log` (4 passed), `pytest-lifecycle-rpc-perf-native.log` (14 passed), `pytest-perf-baseline.log` (1 passed, report printed), `pytest-packaging-updates-explorer-native.log` (11 passed), `pytest-serial-ui.log` (6 passed), `pytest-maintenance.log` (40 passed), `tool-{sync_bridge,close_coverage,freeze_coverage}-check.log` (exit 0), `ruff-check.log`, `ruff-format.log`, `pyright.log` (0 errors), `upstream-status.log`, `licence-compare.log`.
