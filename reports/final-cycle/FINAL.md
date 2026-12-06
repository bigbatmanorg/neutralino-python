# Final cycle — release candidate 0.4.0 (2026-12-06)

**Proposed version: 0.4.0** (new features: Designer, MCP server, terminal, streaming,
unified generator; no removed public API; 0.x minor bump). Nothing is tagged or published.
The release needs the owner's approval (tag `v0.4.0` → `.github/workflows/release.yml` →
PyPI) and, before it, a decision on Windows (below).

## Release candidate

| Item | Value |
|---|---|
| Commit | `main` at the commit that adds this file. Product code last changed in `625fdfb` (Designer screenshot window choice); later commits change tests and reports only |
| Full gate (Linux) | `nice -n 10 sh tools/check_all.sh` at `f3305bc`: EXIT 0; 5543 passed, 28 skipped; serial 16 passed, 1 xfailed; 10 min (`F11/logs/full-gate.log`). The first run at `61fe7a5` had 1 failure (terminal RPC test race, fixed in the test, `f3305bc`). The gate now runs both test passes even when the first fails, so one run lists every failure |
| GitHub CI | static, build, native-other (Windows, macOS, Linux ARM smoke) and both Linux unit jobs green from `02c427b` on. native-linux (the full gate on a 4-core runner) failed in every run with a different native GUI timing failure; seven were fixed at their cause (`F11/README.md`), the last run before the change below (`067203b`) still had 3 (`test_onboarding_resumes_at_step_and_is_skipped_once_done`, `test_scroll_intent_follows_only_at_the_bottom`, `test_input_blocks_settings_choice_slider_actions`). From `1bbdd3b`, CI runs that gate with 2 workers instead of 4 (every test still runs): run 47634489264 at `1bbdd3b`: parallel pass 5543 passed, **1 failed** (`tests/ui/test_forms_native.py::test_typed_then_enter_submits_unsynced_draft_nested_list_conditional`: two events arrived in the other order), 29 skipped; serial pass 16 passed, 1 xpassed. **native-linux is not green**: one intermittent native GUI timing failure per run, a different test each time (`CI-NATIVE-001`). Windows and macOS unit jobs: red (`CI-OTHER-001`) |
| Fresh-cache gate | `UV_CACHE_DIR=fresh sh tools/check_all.sh` (new uv cache warmed by the same script CI uses) at `067203b`: parallel pass 5545 passed, 28 skipped, 0 failed; serial pass 16 passed, 1 failed: `test_window_events_icon_menu_snapshot_states` timed out (upstream `UPS-THREAD-001`, owner-accepted 2026-12-04; its xfail covers runtime loss, not this timeout) |
| Wheel | `neutralino_python-0.4.0-py3-none-any.whl` sha256 `d8c1574451105ca7c3b3f9ea51f10010636501c0580982f9c81f0cd2b7c7b759` |
| sdist | `neutralino_python-0.4.0.tar.gz` sha256 `117d2bdef30bad611ee6c6f2a17d416d4369cdc34b766ef2f29778f46d16bb93` |
| Build | `tools/build_dist.py` at `ebed8ac` (same product code as `625fdfb`): `build_dist: OK` (content checks, SHA256SUMS); also built at `f3305bc`. The release workflow rebuilds from the tag; these hashes identify the local build |
| Fresh install | wheel installed offline into a new venv outside the checkout (Python 3.13): `neutralino --version` = 0.4.0 (runtime 6.11.0); installed `designer/_run.py` byte-identical to the checkout; `neutralino doctor --json --smoke` on a private Xvfb display: runtime answered |

## Released (2026-12-06)

Tag `v0.4.0` on `d933a47`; release workflow run 47637739377: build and PyPI jobs
succeeded. PyPI serves `neutralino_python-0.4.0-py3-none-any.whl` sha256 `d8c15744…b759`
and `neutralino_python-0.4.0.tar.gz` sha256 `117d2bde…bb93`, byte-identical to the local
build above (reproducible). Installed from PyPI into a fresh venv outside the checkout
with an empty uv cache: `neutralino --version` = 0.4.0 (runtime 6.11.0), installed
`designer/_run.py` identical to the tag, doctor smoke on a private Xvfb display passed.

## Owner decision (2026-12-06): release 0.4.0 now

The owner chose option 2 below: release 0.4.0 with the Windows/macOS unit jobs and the
intermittent native-linux failures as a one-time exception (AGENTS.md; register
`CI-OTHER-001` and `CI-NATIVE-001`, now accepted-risk). A-F11-04 is met by this
owner-approved exception.

## The decision as it was put to the owner

AGENTS.md: "Linux x86_64 and Windows x64 are supported; their CI jobs must pass", and
"check that CI is green on main before tagging". The owner deferred Windows and macOS on
2026-12-06. The Windows unit CI jobs fail (`CI-OTHER-001`: 11 offline generated-project
tests, likely because the uv cache warm step is Linux-only; the other failures not
diagnosed), Windows job
cancel does not end the process tree (`WIN-PROC-002`), and the Windows parts of A-F07-02,
A-F07-03, A-F09-02 and A-F11-03 were not verified. Options:

1. **Fix Windows first** (recommended if 0.4.0 keeps "Windows supported"): extend the CI
   warm step to Windows, diagnose the other failures, fix `WIN-PROC-002`, re-run the
   Windows desktop scripts (`reports/windows-desktop/`).
2. **Release 0.4.0 for Linux now** with an owner-approved exception: the changelog already
   says Windows and macOS were not verified for this release; AGENTS.md's CI rule would
   need the dated exception.

Linux too: the native GUI job on CI is not green (`CI-NATIVE-001`, one intermittent
failure per run, different tests). Next step, if wanted: sweep the test driver's
remaining fixed sleeps and order assumptions in one pass, or run native GUI tests as a
separate non-blocking CI job. Either changes what counts as release-ready: owner's call.

## Acceptance IDs

All 67 are mandatory. "Pass (Linux)" = verified on Linux; the Windows part, where the
criterion has one, is named. Evidence per phase: `reports/final-cycle/F0x/README.md`, the
gate logs under `F0x/logs/`, and `PROGRESS.md`.

| ID | Result | Note |
|---|---|---|
| A-F00-01 | Pass | Linux gate and Windows baseline captured (`F00/`) |
| A-F00-02 | Pass | |
| A-F00-03 | Pass | portable on both OS checked in F00 |
| A-F00-04 | Pass | POSIX PTY and Windows ConPTY probes (`F00/`) |
| A-F00-05 | Pass | |
| A-F00-06 | Pass | |
| A-F00-07 | Pass | owner approval 2026-12-05 (`F00/DECISION.md`) |
| A-F01-01 | Pass | |
| A-F01-02 | Pass | |
| A-F01-03 | Pass | |
| A-F01-04 | Pass | |
| A-F02-01 | Pass | |
| A-F02-02 | Pass | |
| A-F02-03 | Pass | |
| A-F02-04 | Pass | |
| A-F02-05 | Pass | |
| A-F02-06 | Pass | |
| A-F02A-01 | Pass | |
| A-F02A-02 | Pass | |
| A-F02A-03 | Pass | Windows Server 2022 run before the deferral (`F02A/evidence/windows/`) |
| A-F02A-04 | Pass | |
| A-F02A-05 | Pass | |
| A-F02A-06 | Pass | |
| A-F02B-01 | Pass | |
| A-F02B-02 | Pass | |
| A-F02B-03 | Pass | |
| A-F02C-01 | Pass | |
| A-F02C-02 | Pass | |
| A-F02C-03 | Pass | |
| A-F03-01 | Pass (Linux) | |
| A-F03-02 | Pass (Linux) | |
| A-F03-03 | Pass (Linux) | |
| A-F03-04 | Pass (Linux) | |
| A-F04-01 | Pass (Linux) | |
| A-F04-02 | Pass (Linux) | |
| A-F04-03 | Pass (Linux) | |
| A-F04-04 | Pass (Linux) | |
| A-F04-05 | Pass (Linux) | |
| A-F05-01 | Pass | |
| A-F05-02 | Pass (Linux) | |
| A-F05-03 | Pass | |
| A-F05-04 | Pass | |
| A-F06-01 | Pass (Linux) | |
| A-F06-02 | Pass (Linux) | |
| A-F06-03 | Pass (Linux) | |
| A-F06-04 | Pass (Linux) | |
| A-F06-05 | Pass (Linux) | |
| A-F07-01 | Pass (Linux) | |
| A-F07-02 | **Partial** | Linux verified; Windows terminal build not verified (deferral) |
| A-F07-03 | **Partial** | Linux verified; Windows portable updater not verified (deferral) |
| A-F07-04 | Pass | |
| A-F08-01 | Pass | |
| A-F08-02 | Pass (Linux) | |
| A-F08-03 | **Partial** | negotiation and fallback verified with the official SDK client; no real agent host (Claude Code, Codex) was available |
| A-F08-04 | Pass (Linux) | |
| A-F09-01 | Pass | owner decisions EXEC-001, PERF-002, PERF-003 (2026-12-06) |
| A-F09-02 | **Partial** | Linux Xvfb and private KDE Wayland verified; Windows WebView2 desktop not verified (deferral) |
| A-F09-03 | Pass (Linux) | budgets owner-approved |
| A-F09-04 | Pass | |
| A-F10-01 | Pass (Linux) | |
| A-F10-02 | Pass (Linux) | |
| A-F10-03 | Pass (Linux) | driven by the official Python MCP client from scripts, not a native host |
| A-F10-04 | Pass (Linux) | |
| A-F11-01 | Pass | `F11/README.md`; A3, A5–A7, A9, A10 deferred (documentation and naming) |
| A-F11-02 | Pass | independent review: 2 blockers, 4 important, 3 minor, 1 backlog; all fixed except R5 (`WIN-PROC-002`, Windows) |
| A-F11-03 | **Fail** | Linux gate green locally, artifacts and fresh install verified; CI native-linux intermittent (`CI-NATIVE-001`); Windows CI red (`CI-OTHER-001`) |
| A-F11-04 | Pass (owner exception) | owner approved the release with the Partial/Fail rows as a one-time exception, 2026-12-06 |

## Risks and limits (register `maintenance/issues.json`)

Blocked: `CI-OTHER-001`, `WIN-PROC-002`, `PLAT-001`, `UPD-002`, `WIN-TLS-001`,
`PLAT-WIN11-001`, `DEP-001` (no online advisory scan), `UPS-WEBKIT-002` (upstream
WebKitGTK crash under load, seen once). Accepted risks include `EXEC-001` (Designer and MCP
for trusted single-user use) and unsigned update manifests. Not verified: macOS, ARM,
native dialogs and tray on Linux in this cycle, rebuilding a React widget (needs Node).
