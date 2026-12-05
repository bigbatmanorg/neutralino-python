# GitHub CI (`.github/workflows/ci.yml`), 2026-12-04

`ci.yml` was never a release gate and had never been green. This report records how it was made to
pass, what each job covers, and what is still allowed to fail.

## Jobs

| Job | Runs | Blocking |
| --- | --- | --- |
| `static` | ruff, pyright, inventory, generator and upstream-drift checks | yes |
| `unit (ubuntu-24.04, 3.11 / 3.13)` | `pytest -m "not native"` | yes |
| `native-linux` | `tools/check_all.sh` (the local gate: parallel pass, then the serial pass for UPS-THREAD-001) with the real runtime on Xvfb | yes |
| `native-other (windows-2022, macos-15, ubuntu-24.04-arm)` | `neutralino runtime install`, `doctor --smoke` | yes |
| `build` | `tools/build_dist.py`, wheel and sdist installed without Node | yes |
| `unit (windows-2022, 3.11 / 3.13)` | `pytest -m "not native"` | yes, since 0.3.0 (Windows supported, PLAT-002); before: `continue-on-error`, owner decision 2026-12-04 |
| `unit (macos-15, 3.11 / 3.13)` | `pytest -m "not native"` | no: `continue-on-error` (macOS not verified, PLAT-003) |

## Starting point

Runs 47398995778 and 47419366656/47419751343 (commits up to `5cea914`):
- static, build and native-other arm64 passed;
- every unit job failed: a shallow checkout (`test_register_evidence` could not resolve commits);
- native-linux: about 195 failures, 177 of them because the renderer was not built (fixed earlier
  by the prepare step), then 34 more; offline tests reported BLOCKED;
- Windows failed in `build_dist --prepare-only`;
- macOS jobs were never started: `macos-14` is no longer offered ("configuration
  'macos-14-arm64-us-xl' is not supported"), not a private-repository limit.

## Causes and fixes

**Environment (workflow only)**
- full-history checkout (`fetch-depth: 0`);
- `kernel.apparmor_restrict_unprivileged_userns=0`: Ubuntu 24.04 blocks the user namespaces that
  `unshare -rn` needs, so 26 offline tests were skipped as BLOCKED; they now run;
- the uv cache warmed with the project's dependencies: `uv sync --locked` caches wheels but not the
  index pages an offline `uv pip install` resolves from (reproduced with an empty `UV_CACHE_DIR`);
- npm cache warmed with the pinned TypeScript;
- xdotool, x11-utils (xprop, xwininfo) and ImageMagick (`import`) installed;
- `LANG=en_US.UTF-8` in native-linux: the UI tests read numbers as the page formats them for the
  user's locale ("5,000 rows"); the runner's C.UTF-8 prints "5000" (reproduced locally);
- `core.autocrlf false` before the Windows checkouts: CRLF made every generated-file check drift;
- `macos-14` replaced by `macos-15`; job timeouts instead of the 6-hour default.

**Product defects (each with a test written first)**
- `b1849bc`: `tools/build_dist.py` ran the bare name `npm`, which Windows cannot launch (`npm.cmd`).
- `0f1ab60`: the renderer's licence-attribution plugin compared forward-slash module ids with a
  backslash repository path, so a Windows build listed every own module as unattributed.
- `Application.run()` returned without shutting down when Ctrl-C landed right after `start()`
  succeeded (`test_sync_run_ctrl_c_right_after_startup_still_shuts_down`).

**Test defects**
- two races: the spawned-process test accepted the pre-`exec` command line; the Ctrl-C test sent
  SIGINT before `run()`;
- offline-install venvs were created with the runner's default Python instead of the test's;
- the ResizeObserver loop notice (a spec notification under load, not a page error) was counted as
  a page error by the UI driver.

**Secondary platforms (non-blocking)**
- Windows: the `tsc.cmd` shim, POSIX directory modes, the 15.6 ms clock (bounds now use the clock
  resolution), and the managed install, which is Linux-only by design (`docs/platforms.md`), now
  skipped with that reason. Verified on the Windows lab before pushing:
  [`windows-lab-unit.log`](windows-lab-unit.log) shows 3618 passed, 216 skipped and the one
  managed-install failure that led to that skip.
- macOS: tests of the Linux XDG layout now skip on every non-Linux platform; a `/proc`-based
  liveness helper read every process as gone (now `ps`); three tests of Linux-only supervisor
  features (PR_SET_PDEATHSIG trampoline, stale-root sweep) skip with that reason.

## Results

| Run | Commit | Linux jobs | Windows unit | macOS unit |
| --- | --- | --- | --- | --- |
| 47426011205 | `74ef4af` | unit pass; native-linux parallel pass 4148 passed, serial pass failed (no `xprop`) | 4 / 6 failed | 11 failed |
| **47430728555** | **`f8602da`** | **all pass**: native-linux 4150 passed, 4 skipped; serial 6 passed, 1 xpassed (UPS-THREAD-001); unit 3766 passed, 84 skipped (3.11 and 3.13) | **pass**: 3620 passed, 231 skipped (3.11 and 3.13) | **pass**: 3734 passed, 116 skipped (3.11 and 3.13) |

All 12 jobs of run 47430728555 passed, including static, build and native-other on Windows,
macOS and Linux arm64.

**Skips in that run**
- native-linux: 4, each with a reason: opt-in Wayland smoke; per-window focus without a window
  manager (manual check MC-ICON); NTFS junctions; pinned sources not fetched.
- The unit jobs skip what needs the pinned runtime (they do not fetch it; native-linux runs those
  tests).
- On Windows and macOS the offline wheel test reports BLOCKED: it needs `unshare(1)`, which is
  Linux-only, and it runs in the Linux jobs.

Local gate `sh tools/check_all.sh` on the tree of `f8602da`: 4151 passed, 3 skipped; serial
6 passed, 1 xpassed.
