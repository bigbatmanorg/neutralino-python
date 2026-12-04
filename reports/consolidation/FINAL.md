# Consolidation final report (P11.05, 2026-12-04)

> **Superseded for release readiness by [`../remediation/README.md`](../remediation/README.md)**
> (remediation R1, same day): new artifacts and hashes, the gate at `7f6338e`, and UPD-005,
> PKG-002 and UI-001 fixed. The owner checklist is now
> [`../remediation/OWNER_CHECKLIST.md`](../remediation/OWNER_CHECKLIST.md). This report remains the
> P11 record.

## Verdict

**Ready for owner testing; not release-ready.** The mandatory final gate passes (below) and the
release candidate `0.1.0rc1` installs and runs from both artifacts. Before a public release:

1. **Manual desktop checks pending** (PLAT-001): the owner checklist and
   `docs/manual-checklist.md`.
2. **Licences:** LIC-001 (blocked) and LIC-002 (accepted-risk, needs owner confirmation).

**UPS-THREAD-001, decided by the owner on 2026-12-04: accept the risk, no runtime fork.** On
Linux the pinned runtime runs `window.*` (including `setMainMenu`, which destroys and packs GTK
widgets) on its server thread, not the GTK main thread. After a full parallel pass the serial test
`tests/ui/test_native_examples_native.py::test_window_events_icon_menu_snapshot_states` lost its
runtime in 4 of 5 earlier gate runs. It now carries a non-strict `xfail` limited to runtime loss
(`ConnectionLostError`, `NotReadyError`, `RpcError`); any other failure still fails the gate. The
remaining user impact: a menu change or hide/show while the GTK main thread is busy can rarely
crash the runtime on Linux.

Nothing was pushed, tagged or published.

## Phases

| Phase | Status | Evidence |
| --- | --- | --- |
| P00–P10 | passed | `reports/PROGRESS.md`, `reports/consolidation/p00`–`p10` |
| P11.01 independent audit | passed | [`p11/audit/REPORT.md`](p11/audit/REPORT.md): 6 findings (4 important, 2 minor), all fixed with regression tests |
| P11.02 full regression | passed | gate below (UPS-THREAD-001 accepted by the owner) |
| P11.03 release artifacts | passed | [`p11/release/README.md`](p11/release/README.md) |
| P11.04 owner checklist | passed | [`p11/OWNER_CHECKLIST.md`](p11/OWNER_CHECKLIST.md) |
| P11.05 final verdict | passed | this report: ready for owner testing; release items above |

## Final gate (`tools/check_all.sh`, exit 0)

Run on `cdd59d1` plus the `xfail` marker and register update, committed together with this
report. Log: [`p11/check_all_p11_xfail.log`](p11/check_all_p11_xfail.log).

| Step | Result |
| --- | --- |
| ruff, pyright, generator `--check`s (UI, catalogue, Explorer, docs) | pass |
| parallel pass `pytest -n auto -m "not serial"` | 4021 passed, 3 skipped, 0 failed (4:05) |
| serial pass `pytest -m serial` | 6 passed, 1 xpassed (the window-state test passed this run) |

The `xfail` path itself (runtime lost) did not occur in this run; this run proves the gate is
green with the marker, not that the marker absorbs a crash. The marker's `raises=` list matches
the exceptions seen in the earlier failing runs (`RpcError` TIMEOUT after `ConnectionLostError`).

The previous run at `2cbe931`, before the decision, failed only that test:
[`p11/check_all_p11_final_2cbe931.log`](p11/check_all_p11_final_2cbe931.log) (parallel 4021
passed, 3 skipped; serial 6 passed, 1 failed).

The three skips: NTFS junctions (Windows only), Xvfb focus, and the opt-in live Wayland smoke
(run separately on the Debian 13 lab in P09).

History of the serial failure, all in `p11/gate/` and `p11/check_all_p11_gate_5b0172c.log`: the
test passes alone (10 of 10) and in a serial pass on its own (4 of 4); only after a full parallel
pass does it lose the runtime. Moving the five `window.focus()` tests into the serial pass made
it worse (3 of 3) and was reverted. Earlier gates passed it (P10 at `d47bb49`: 4009 + 7 serial).

## Coverage (`contracts/ui/showcase-coverage.json`)

All 449 rows have an explicit treatment: **413 implemented, 18 internal, 18 excluded** (each
exclusion has a reason). Implemented and internal rows cite the closing commit and gate. By group:
core 131, hooks 83, ui 82, extensions 76, native 39, patterns 28, workspace 10.

## Platforms

| Platform | Status |
| --- | --- |
| Linux x86_64, X11 (Xvfb) | **Verified, automated**: full gate (serial caveat above), release artifacts, GUI screenshots |
| Linux x86_64, Wayland | Smoke verified under `kwin_wayland --virtual` (P09) |
| Windows Server 2022 | Test tree 3499 passed, 0 failed, 498 skipped; real-window smoke; Settings, CRUD and a portable build screenshotted (P09). Not verified: `run.bat`, the native UI suite, tray/dialogs/notifications/clipboard |
| Python 3.11.18 | Unit + protocol 3686 passed (P09). The final artifacts were verified on 3.13 only |
| macOS, Linux ARM | Not verified (PLAT-003, UPD-002) |
| Owner's real desktop | Not verified (PLAT-001): owner checklist |

## Accepted risks and open records (`maintenance/issues.json`)

- **accepted-risk:** SEC-001, SEC-002, SEC-003 (upstream runtime security model), PERF-001,
  UPD-001 (manifests checksummed, not signed), UPD-003, LIC-002, UPS-THREAD-001, UI-002
  (`wait_for_window` returns before WebKitGTK may present the frame; up to about 0.3 s).
- **mitigated:** NATIVE-001, PLAT-002.
- **blocked on the owner or a platform:** PLAT-001, PLAT-003, UPD-002, LIC-001, UPD-005, PKG-002,
  UI-001.

Each record states its impact, evidence and review trigger.

## Artifacts

Built at `2cbe931` into the gitignored `dist/`; verified offline outside the repository with no
Node on PATH (16 of 16 steps for each, see [`p11/release/`](p11/release/README.md)):

| File | SHA256 |
| --- | --- |
| `neutralino_python-0.1.0rc1-py3-none-any.whl` | `99cddd33acd98ba9fdbe418cae694516cf24ad76de7f999d47f3898e4810b7d9` |
| `neutralino_python-0.1.0rc1.tar.gz` | `b5c2db8bf6b09f325da3d95ffc9c6139532680f5f1ce9496436aa6931330be30` |

## Owner next steps

1. Run [`p11/OWNER_CHECKLIST.md`](p11/OWNER_CHECKLIST.md) and `docs/manual-checklist.md` on your
   desktop.
2. Settle LIC-001 and LIC-002; decide UPD-005, PKG-002 and UI-001.
3. The release commands are in the checklist; none were run.

## Limits of this report

- The independent reviewers were delegated agents of the same model family, not separate people.
- The artifacts were built at `2cbe931`. Later commits change only reports, `tasks.json`,
  `maintenance/issues.json`, one test marker (tests are not in the wheel or sdist) and a ruff
  exclude in `pyproject.toml`; an sdist rebuilt now would differ in that `pyproject.toml` line
  only. Any package code change invalidates the hashes and the gate result.
