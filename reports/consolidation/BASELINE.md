# Replacement baseline verification — 2026-12-04

This is the delivery of the consolidated source baseline and implementation specifications, not P00 or release completion. No UI engine or generalized updater has been implemented in this assembly. All 69 new tasks in 12 phases are pending. Historical SDK evidence (825 passed, 2 skipped; separate Wayland smoke) and PMO evidence remain under their original reports. They are not new test results.

## Assembly validation

- Input archives: `neutralino-python-main(1).zip` (298 files), `PMO-master(1).zip` (2601 files); exact SHA256 and original Git archive comments recorded in `migration/source-manifest.json`.
- 2899 mapped files, all destinations exist. 17 active destinations changed from original content (root guidance, configuration, progress and task plan; PMO README, npm manifest/lock/config paths, refreshed bridge). Every SDK `src/neutralino` file, original SDK tests and examples remained byte-identical. Archived original guidance and PMO bridge hashes verified. All 449 showcase rows and individual reference file hashes verified unchanged; all historical metadata statuses `done`, all new dispositions `pending`. Group counts: core 131, extensions 76, hooks 83, UI 82, native 39, patterns 28, workspace 10.
- Root npm manifest dependency/devDependency pins match root package-lock; official client and active Explorer bridge match SDK canonical source byte-for-byte. Root Python distribution remains `neutralino-python`, version 0.1.0rc1. PMO Python project/lock/publisher archived rather than installed or executed. Root lint excludes legacy Explorer and migration temporarily; production implementation must pass normal quality gates.
- SDK tests run using available Python 3.13.5 environment, **not the original locked environment**:
  `PYTHONPATH=src PYTHONDONTWRITEBYTECODE=1 python -m pytest -q -p no:cacheprovider tests/unit/test_api_mapping.py tests/unit/test_config.py tests/unit/test_protocol.py tests/unit/test_examples_companion_sync.py` → **370 passed, 1 skipped** (git checkout check skipped: archive intentionally has no `.git`). Log `sdk-targeted.log`.
- `PYTHONDONTWRITEBYTECODE=1 python -m pytest -c explorer/pytest.ini explorer/tests/test_showcase_registry.py explorer/tests/test_updater.py -q -p no:cacheprovider` → **25 passed**. Log `pmo-targeted.log`. This validates legacy registration and legacy updater unit behavior only; not new generalized updater.
- `python tools/generate_explorer.py --check` → passed (existing SDK API Explorer assets match inventory).
- `python tools/generate_api.py --check` → blocked by missing Ruff (subprocess nonzero). No generated SDK files modified by this attempt. Must rerun in locked environment.
- Not run: full SDK/PMO regression suites, locked environment synchronization, npm ci/typecheck/build, native runtime/desktop smoke, new UI tests, wheel/sdist build, app distribution and real updater tests. Frontend workspace path changes and refreshed bridge are structurally verified but not independently built or runtime-tested. P00 must resolve these technical gates. No publication, push, tag or remote Git actions performed.

## Decisions made in assembly

Use root npm workspace to avoid multiple dependency locks; preserve PMO tree under `explorer/` rather than pretending its demos are finished UI wrappers. Preserve old bridge copies as inert migration references. Use JSON for maintenance registers (stdlib, no added YAML requirement). Retain original default CLI scaffold for backward compatibility; new Python UI explicit template. Archive old publisher script to prevent accidental release. Keep existing version until implementation and final review.
