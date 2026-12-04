# P07.07 evidence: update UX and gate (packaging x updates integration)

Environment: Linux 6.12.118+deb13-amd64 x86_64, Debian 13, glibc 2.41; dev interpreter CPython 3.13.5 (no ensurepip); managed target CPython 3.12 (`python3.12`, with ensurepip); pinned Neutralino runtime under a private Xvfb; branch `p07-integration`. Date 2026-12-04. All pytest runs `nice -n 10`, serial, no xdist.

## Seams closed

1. Managed installer command `~/.local/bin/<id>` now runs `<data>/launcher.py` (copied from the bundle's `vendor/neutralino/updates/_layout.py`), so pending/trial/confirm/rollback apply to managed installs; the launcher execs `versions/<v>/venv/bin/python`. The installer writes the updater's schema-1 pointer (no trial, keeps previous, drops pending, un-quarantines the installed version, keeps `current.json.bak`).
2. One list of managed names, `neutralino.updates._layout.MANAGED_NAMES`, rendered into both uninstallers (`install.sh --uninstall` of the release installer and the managed `uninstall.py`). `uninstall.py` refuses while the app runs (`.launch.lock` held). User data stays; `--purge` unchanged.
3. CLI: `neutralino release` (wraps `build_release`, local files only; `--mode managed`) and `neutralino updates check (--config APP_TOML | --app-id ID) [--stage] [--json]`; existing commands and exit codes unchanged; documented in docs/cli.md.
4. Managed update path: `build_release(mode="managed")` ships the managed bundle (wheelhouse, lock, offline installer) in the archive; the updater builds the new version's venv from it offline (`pip --no-index --require-hashes`) before staging; a release without a wheelhouse is refused for a managed install; the release `install.sh` hands managed archives to the bundled offline installer.
5. Restart policy: `UpdateManager.relaunch()` on explicit request only (after `app.run()` returned; exec of `launcher.py`, which activates the pending version as a trial). Nothing restarts automatically.

## Commands

| Command | Exit | Result | File |
|---|---|---|---|
| baseline before edits: `nice -n 10 uv run pytest -q -p no:cacheprovider tests/unit` | 1 | 2465 passed, 1 skipped, 1 failed (pre-existing: `tests/unit/ui/test_ui_behaviours.py::test_hooks_evidence_maps_every_hooks_row_to_existing_tests`, UI hooks evidence mapping, unrelated to P07) | — |
| `nice -n 10 uv run pytest -q -p no:cacheprovider tests/unit` | 1 | 2482 passed, 1 skipped (NTFS, Windows only), 1 failed (the same pre-existing UI hooks test) | unit.txt |
| `nice -n 10 uv run pytest -p no:cacheprovider -v -rs tests/e2e/test_managed_updates_e2e.py tests/e2e/test_updates_e2e.py tests/integration/test_packaging_native.py tests/unit/updates/test_managed_updates.py tests/unit/updates/test_cli_updates.py tests/unit/updates/test_release.py` | 0 | 30 passed, 0 skipped (52 s) | gate-e2e.txt |
| `uv run ruff check .` / `uv run ruff format --check .` / `uv run pyright` | 0 / 0 / 0 | clean, 0 errors | lint.txt |
| `pgrep -a -f "Xvfb|neutralino-linux|release_server"` after the runs | 1 | no lingering processes | — |

The NumPy E2E really ran (not skipped): the network was reachable, the NumPy 2.5.5 cp312 manylinux wheel was downloaded at build time (the only internet use). In a verification run, the status records showed 1.0.0 and 1.1.0 rendering `numpy says 3628` with `numpy.__file__` under `versions/1.0.0/venv` and `versions/1.1.0/venv` respectively, and the same PID for 1.0.0 and the relaunched 1.1.0 (exec restart).

## What the new tests prove

* `tests/e2e/test_managed_updates_e2e.py::test_managed_numpy_app_update_restart_and_rollback` (real runtime, Xvfb, loopback release server): `neutralino release --mode managed` for 1.0.0/1.1.0/1.2.0 from a local NumPy wheelhouse; 1.0.0 installed offline from its release archive inside `unshare -rn`; the installed command goes through `launcher.py`; 1.0.0's page shows a NumPy-computed value, its background check stages 1.1.0 (new venv built offline from the release wheelhouse), `relaunch()` restarts into 1.1.0 as a trial, whose page shows the NumPy value with NumPy imported from `versions/1.1.0/venv` and which confirms; a broken 1.2.0 is staged, exits 3 as a trial, the next launch rolls back to 1.1.0 (NumPy still works, page renders), quarantines 1.2.0; every request hit the local server; user data/settings untouched; uninstall leaves only the user's file.
* `tests/unit/test_build_packaging.py::test_managed_launcher_applies_trial_rollback_and_uninstall_is_complete`: the managed command activates a pending version as a trial with its own venv, rolls back an unconfirmed trial, uninstall refuses while `.launch.lock` is held, then removes every managed name (staging, quarantine, logs, backup, launcher.py) and keeps the user's file.
* `tests/unit/updates/test_managed_updates.py`: managed update builds `venv/` from bundled wheels with pip --no-index (only loopback requests); a tampered wheel (hash mismatch) stages nothing; a portable release is refused for a managed install (portable installs unchanged); a missing target interpreter is an actionable `UpdateError`; `relaunch()` returns False with nothing pending and refuses outside the launcher.
* `tests/unit/updates/test_cli_updates.py`: usage errors (exit 2), `updates check --config` statuses and `--json`, offline manual check exits 1 with an actionable message, invalid/missing app.toml exit 3, `--app-id` not installed exit 3, `--app-id --stage` stages, `release` writes the four local files and maps refusals to exit 3.
* `tests/unit/updates/test_release.py::test_installer_and_managed_uninstaller_share_the_managed_names`, `::test_public_installer_installs_a_managed_release` (release `install.sh` from a loopback server delegates a managed archive to the bundled installer; `--uninstall` keeps user data).
* Existing `tests/e2e/test_updates_e2e.py` (public/private install, tampered archive, trial/confirm/rollback) and `tests/integration/test_packaging_native.py` (templates Node-free; managed NumPy offline install; pointer assertion updated to the schema-1 pointer) still pass.

## Limitations / not claimed

* Linux x86_64 only; Windows/macOS untested (UPD-002). `relaunch()` needs POSIX exec.
* Managed updates need the target CPython with venv/ensurepip at update time (accepted risk UPD-003 in maintenance/issues.json).
* `install.sh --uninstall` (release installer, shell) does not check whether the app is running; the managed `uninstall.py` does.
* The release installer's options (e.g. `--no-desktop`) are not forwarded to the bundled managed installer.
* Independent agent review was not run in this task; review evidence is limited to the tests above.
