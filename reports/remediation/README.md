# Remediation R1: release readiness (2026-12-04)

**Verdict:** published. `neutralino-python 0.1.0rc1` is on PyPI
(<https://pypi.org/project/neutralino-python/>), released by the owner's authorization on 2026-12-04
from tag `v0.1.0rc1` (commit `5cea914`). Every R1 task (R1.01–R1.13 in `tasks.json`) is passed with
evidence; LIC-001 and LIC-002 are closed (see "Release preparation"). The manual desktop checks
([`OWNER_CHECKLIST.md`](OWNER_CHECKLIST.md), PLAT-001) remain open. No GitHub release was created.

## Artifacts

Built by `tools/build_dist.py` in a fresh `git clone` of `2a3f64d`:
- [`release/build_dist_clean_clone.log`](release/build_dist_clean_clone.log)
- Node 22.23.5 from `.nvmrc`
- `npm ci` added 219 packages
- renderer build `a7261fccb957`, identical to the working tree's, so the build is reproducible

The files were copied to the gitignored `dist/`:

| File | SHA-256 |
| --- | --- |
| `neutralino_python-0.1.0rc1-py3-none-any.whl` | `eab531774bc486fef4126383888c06bbc40825dda7b20671ddc1e7ec672dad46` |
| `neutralino_python-0.1.0rc1.tar.gz` | `4f8702b517ef2e1587cc7f1f7defcc4315f2143d8b4a3612383c135f50d948fd` |

Also in [`release/SHA256SUMS`](release/SHA256SUMS) and `dist/SHA256SUMS`.

**Contents.** `build_dist` compared both artifacts byte for byte with the prepared `src/neutralino`. Each holds 514 package files:

| Group | Files |
| --- | --- |
| renderer | 194 |
| skills | 37 |
| examples | 60 |
| templates | 21 |
| documentation | 20 |
| Explorer | 86 |
| page bridge | 2 |

It also checked:
- the renderer manifest hashes;
- the wheel's `licenses/` entries;
- that the sdist has no file outside `src/neutralino`, apart from the root files.

**Superseded artifacts.** The R1 artifacts built from `7f6338e` (wheel `0e8b6b1e…11ff84`, sdist `2d57e08e…012016`) were replaced after the release preparation changed the licence texts, docstrings and project URLs. Later commits change only tests and records, which are not part of either artifact.

## Results

| Check | Revision | Result | Evidence |
| --- | --- | --- | --- |
| Full gate `tools/check_all.sh` (locked env, ruff, pyright, 15 generator checks, renderer typecheck) | `7f6338e` | exit 0; parallel **4140 passed, 3 skipped**; serial **6 passed, 1 xpassed** (UPS-THREAD-001 marker); 6:24 | [`check_all_7f6338e.log`](check_all_7f6338e.log) |
| Same gate, first run | `887a866` | exit 1; 4137 passed, **2 failed** (both fixed in `7f6338e`, see below) | [`check_all_887a866.log`](check_all_887a866.log) |
| Clean-clone canonical build | `7f6338e` | OK, artifacts verified | [`release/build_dist_clean_clone.log`](release/build_dist_clean_clone.log) |
| Source archive (`git archive`, no `.git`): prepare, `uv sync --frozen`, the 15 maintenance checks of `maintenance/REVIEW_PROMPT.md` | `bf62c16` | 15/15 ok | [`release/source_archive_checks.txt`](release/source_archive_checks.txt) |
| Wheel installed alone, outside the repo | dist above | 19/19 steps exit 0; suites **370 passed, 6 skipped**; update suites **9 passed** | [`release/wheel.log`](release/wheel.log), [`release/wheel-updates.log`](release/wheel-updates.log) |
| Sdist installed alone, outside the repo | dist above | 19/19 steps exit 0; suites **370 passed, 6 skipped**; update suites **9 passed** | [`release/sdist.log`](release/sdist.log), [`release/sdist-updates.log`](release/sdist-updates.log) |
| `test_updates_e2e.py` after the helper fix | `bf62c16` | 6 passed | scoped run |
| Full gate after the release preparation | `2a3f64d` | exit 0; parallel **4141 passed, 3 skipped**; serial **6 passed, 1 xpassed** | [`check_all_2a3f64d.log`](check_all_2a3f64d.log) |
| Clean-clone build, both artifacts re-verified as above (wheel and sdist logs in `release/` are from this run) | `2a3f64d` | OK; 19/19 steps each; suites 370 passed, 6 skipped; update suites 9 passed each | [`release/`](release/) |
| `twine check --strict` (PyPI metadata and README rendering) | `2a3f64d` | PASSED for both | manual run |

**What each installed artifact went through** ([`release/scripts/verify_final.sh`](release/scripts/verify_final.sh)):
- **Install and CLI steps** ran in a fresh venv and its own network namespace (`unshare -rn`, offline), with a private HOME and no Node on PATH (`node on PATH: None` in the logs):
  - install the artifact;
  - `--version`;
  - `runtime install` from the pinned archive;
  - `components list`;
  - `skills`/`docs`/`examples export`;
  - `init` of the python-ui, hybrid and vanilla templates in paths with spaces and non-ASCII characters;
  - `doctor --smoke`.
- **Real runtime on a private Xvfb:**
  - The python-ui and hybrid apps rendered. The screenshots were read: `release/*-python-ui.png`, `release/*-hybrid.png`.
  - `neutralino build` produced a portable build.
- **Repository suites run by the installed interpreter** (`neutralino` imported from the venv):
  - custom frontend bridge;
  - updates e2e;
  - managed updates e2e;
  - packaging native;
  - updater example;
  - examples;
  - UI-001 native;
  - `install.sh`;
  - Explorer native;
  - display behaviour native;
  - the unit regression files of the audit (assets, tables, forms, session, config, layout locks).
- **The 6 skips in that run** were the managed update and rollback suites. They need `python3.12` and `uv` on PATH, and that run's PATH held only system directories.
  - They were rerun with only `python3.12` and `uv` added (`*-updates.log`): 9 passed, 0 skipped for each artifact.
  - They cover managed install, update, rollback of a broken version and data preservation.
  - In this rerun `/usr/bin` (which holds a `node`) was on PATH. The no-Node condition applies to the install, CLI and template steps, not to the repository suites.

## Remediation items

| Task | Result | Main commits |
| --- | --- | --- |
| R1.01 canonical build, CI, Node pin, incomplete artifacts refused, sdist without Node | passed | 9601300, b5514c3, 0266e3e, beebe8c |
| R1.02 forms: authoritative constraints on submit, stale async validation, path conflicts | passed | f6c88f0 |
| R1.03 bounded patch recovery, per-app batching, `drain()` on a stalled window | passed | f6c88f0, 5a50dbe |
| R1.04 self-healing renderer stages, in-use protection, stale lock sweep | passed | 95597ed, e52cf44, 887a866 |
| R1.05 install/uninstall safety, shared Python logic | passed | 764a850, 887a866 |
| R1.06 `[package].exclude` for portable, managed and release builds | passed | 764a850 |
| R1.07 UI-001 (row-action `when`, `Window.close()`, `Settings.path`, unhandled-action warning) | passed | 329354b, 887a866 |
| R1.08 Explorer: property editor, frontend source views, RPC log, generated examples | passed | 14aae4c |
| R1.09 component coverage evidence | passed | ff19054 |
| R1.10 source-archive maintenance, docs, owner checklist | passed | 9601300, beebe8c, this report |
| R1.11 UPD-005 `[updates] github_url` | passed | c263340, 887a866, 7f6338e |
| R1.12 independent audit, findings fixed | passed | 887a866 |
| R1.13 final gate, artifacts, report | passed | this report |

`reports/external-audit/`, named in the brief, does not exist in the repository. The audit defects
were taken from the brief itself and reproduced against the source before each fix.

**Coverage rows (R1.09).** `contracts/ui/showcase-coverage.json` has 449 rows:
- 413 implemented, each with tests;
- 18 renderer-internal;
- 18 excluded, each with a reason.

`close_coverage --check` verified 431 closed rows with 0 errors. The 28 display and layout rows whose evidence was construction-only now have real-runtime DOM tests (`tests/ui/test_display_behaviour_native.py`).

**Explorer (R1.08).** The probe [`release/scripts/export_all.py.txt`](release/scripts/export_all.py.txt) exported and built the standalone example of all 229 contract-example entries, with 0 failures. The exported Switch and DatePicker apps were run in the real runtime and their screenshots were read.

## Regression tests

R1 added 64 test functions in 17 files. They include these regressions derived from the audit and from the gate:

- **Build:**
  - `test_build_dist.py`: incomplete wheel rejected; modified or stray file rejected; bare backend build without the renderer fails; `.gitignore` honoured without git; `--out` with other files refused (audit #5).
  - `test_build_packaging.py`: `[package].exclude` in portable, managed and release builds.
- **Forms and session:**
  - `test_ui_forms_p04.py`: submit-time constraints, stale validation, path conflicts.
  - `test_ui_session.py`: retry limit, backoff, cancel, stall and recovery, per-app batching, `drain()` on a stall.
- **Renderer stages (`test_ui_assets.py`):** damaged or missing file rebuilt; in-use stage kept by prune; stale lock sweep; a build that lost the race keeps the complete stage (audit #1).
- **Install safety:**
  - `test_install_sh.py`: active install, unrelated launcher, launch lock, concurrent installs, Enterprise host.
  - `test_layout_launcher.py`: lock on an unlinked file not shared (audit #6).
- **UI-001:**
  - `test_ui_tables_p04.py`: `when` enforced, with JavaScript truthiness (audit #2).
  - `test_ui001_native.py`.
- **UPD-005 (`test_semver_config_manifest.py`):** `github_url`, including the normalisation of github.com (audit #3).
- **Gate-found:**
  - `test_updates_e2e.py::test_private_install_through_gh[github.com|Enterprise]`: `gh -R` form.
  - Native test races fixed in `test_navigation_native.py`, `test_blocks_layout_native.py` and `test_extensions_native.py`.

## Independent audit (R1.12)

A fresh-context agent reviewed `47d42b0..ff19054` read-only, ran 368 targeted tests and wrote 3 probes. It made six findings:

| # | Finding | Severity | Outcome |
| --- | --- | --- | --- |
| 1 | A stage build that lost a race replaced a complete stage that another process was using | important | fixed |
| 2 | `RowAction.when`: Python and JavaScript disagreed on what counts as true | minor | fixed |
| 3 | `github_url` normalisation only recognised the exact spelling of github.com | minor | fixed |
| 4 | Installs made by the pre-R1 shell installer cannot be upgraded or uninstalled by the new `install.sh` | minor | not fixed |
| 5 | `build_dist --out` could wipe any folder | minor | fixed |
| 6 | A waiting installer could lock an unlinked `install.lock` | minor | fixed |

- Findings 1, 2, 3, 5 and 6 were fixed with failing-first tests in `887a866`.
- Finding 4 is not applicable: that installer was never released (no tag, nothing published), so no such installs exist.
- The Explorer commit was reviewed by the coordinator, not by the audit agent.
- The reviewer is a delegated agent of the same model family, not a separate person.

The full gate then found two more problems, both fixed in `7f6338e`:
- **`gh -R` form:** `install.sh` passed `-R github.com/OWNER/REPO` since UPD-005. The ordinary workflow now keeps the plain `OWNER/REPO`.
- **A test race:** a sync handler runs on a worker thread after the state change it reports. The same race existed in five more assertions in other native tests, which were fixed as well.

## Accepted limitations and open records (`maintenance/issues.json`)

**Unchanged owner decisions:**
- the stock Neutralino runtime, with no fork;
- SEC-001, SEC-002, SEC-003 (the upstream security model);
- UPD-001 (unsigned manifests);
- PLAT-002 and PLAT-003, UPD-002 (secondary platforms);
- UPS-THREAD-001 (the non-strict `xfail`; it xpassed in the final gate).

**Other accepted risks:** PERF-001, UPD-003, UI-002.

**Blocked on the owner:** PLAT-001 (the manual desktop checklist).

**Fixed in the release preparation:** LIC-001, LIC-002.

**Fixed in R1:** UPD-005, PKG-002, UI-001.

## Release preparation (2026-12-04, owner request)

- **Trusted publishing:** `.github/workflows/release.yml`. A pushed tag `vX.Y.Z` that equals the pyproject version builds with `tools/build_dist.py`, installs once without Node, and publishes to PyPI (environment `pypi`). Production only: TestPyPI and the manual trigger were removed at the owner's request (2026-12-04). No API token is stored; `SHA256SUMS` goes to the job summary.
- **Metadata:** `[project.urls]` added. The README links are absolute (PyPI renders the README) and its status line no longer says "not published".
- **LIC-001, fixed (owner decision 2026-12-04):** the project is no longer about PMO. PMO-derived material ships under MIT, and PMO references are removed from the package, docs and examples. Repository-internal history keeps them as records.
- **LIC-002, fixed:** the two supplied npm licence texts are now byte-identical copies of the upstream LICENSE files (compared with `gh api` and `diff`). A test pins their copyright lines.
- The renderer licences were rebuilt, so the artifacts above replace the earlier R1 artifacts.

## Publication (2026-12-04)

- **Release run:** Actions run `47419757759`, triggered by the tag. Jobs `build` and `pypi` both succeeded, uploading through trusted publishing (environment `pypi`).
- **Files on PyPI:** byte-identical to the artifacts verified above. The SHA-256 values from the PyPI JSON API equal `release/SHA256SUMS`, so the GitHub build reproduced the local one.
- **Wheel install:** plain `pip install neutralino-python` (pip 26.3, Python 3.13, fresh venv outside the repository, no `--pre`) installed 0.1.0rc1.
  - `neutralino runtime install` downloaded the runtime, whose sha256 matches the pinned lock.
  - `doctor --smoke` reported ok.
  - A python-ui app created with `init` rendered in the real runtime on a private Xvfb ([`release/pypi-install-python-ui.png`](release/pypi-install-python-ui.png)).
- **Sdist install:** `pip install --no-binary neutralino-python neutralino-python` on Python 3.11, with no Node on PATH, installed 0.1.0rc1 with the renderer and the bridge.
- **GitHub CI (`ci.yml`)** was never green for this repository, and it was not a release gate here (the local full gate is).
  - The latest completed run (`47398995778`, at `47d42b0`) failed on Linux, Windows and ARM jobs. The causes include a shallow checkout (the register tests resolve commit IDs), `unshare` not being permitted, an offline npm cache, and the pre-pin Node 20.
  - The macOS jobs were cancelled at start.
  - Getting CI green is follow-up work.

## Not verified

- **Owner desktop:** KDE on X11 or Wayland, real dialogs, tray and notifications (PLAT-001).
- **Other platforms:** Windows, macOS and other architectures were not re-run for R1. The R1 changes touch Windows-relevant code (`msvcrt` locks, stage renames).
- **Explorer "Run" button:** not driven through its UI in the runtime. Exported apps were run directly instead.
- **The gate at the final HEAD:** it was not re-run after `bf62c16`, which changes only a test helper; the affected file was re-run (6 passed).
