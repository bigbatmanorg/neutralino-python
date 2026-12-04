# Platforms and gates

## Platform rules

- Linux x86_64 is primary: real X11/Xvfb and KDE Wayland live smoke where an owner workstation is available;
  test the system WebView, Python 3.11 (minimum) and the current locked version. A Chromium page can never
  substitute for the real Linux runtime.
- Windows x64 is secondary: run unit and static checks, then window/UI/installer/update smoke on an actual
  VM before advertising it; until then it is "not verified". Linux ARM and macOS keep compatible APIs where
  reasonable, with no release guarantee. Windows arm64 is unsupported (no official runtime binary).
- If live Wayland or manual interaction is unavailable, mark owner verification pending with a precise
  checklist (`docs/manual-checklist.md`, generated from `reports/manual-checklist.json`), not a false pass.
- Current status per platform is in `docs/platforms.md`; `neutralino doctor` reports the local environment.
- No infrastructure changes or VM access without the owner's authorization.

## What each check proves

| Check | Proves | Does not prove |
|---|---|---|
| `ruff`, `pyright` | style and static types | behaviour |
| generators with `--check` | generated files match their sources (no drift) | that the source is right |
| `tools/generate_docs.py --check` | skill/doc links resolve, API names exist, snippets bind to real signatures, CLI lines parse | that a snippet runs or a window opens |
| unit tests | logic, errors, limits | the real runtime |
| e2e tests (real pinned runtime, private display) | the actual window, RPC, install, update flows on Linux | other platforms, other desktops |
| clean-wheel test | the built package works outside the source tree | upgrade from an older install |
| manual checklist | desktop-only behaviour | anything until a person runs and records it |

## Gate discipline

Run the full gate once per phase, under `nice`, with parallel workers on all cores, and never while another
gate runs. Wait on events and exit codes, not on sleeps. A failure under load is a race to fix, not a flake to
retry. Record counts: passed, failed, skipped, not run. Zero collected tests, a suite finishing in
milliseconds, or a mock where the real thing belongs is suspicious: prove the check exercised the real code.
Window-geometry tests run serially because the pinned runtime runs `window.*` off the GTK main thread on
Linux and a call can be lost under load (register item UPS-THREAD-001).
