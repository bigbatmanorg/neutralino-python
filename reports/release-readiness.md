# Release readiness: neutralino-python 0.1.0rc1

> **Current release readiness: [`remediation/README.md`](remediation/README.md)** (remediation R1,
> 2026-12-04). This file is the earlier SDK-phase record.

**Verdict: Linux x86_64 release candidate (not a final release).** Every automated gate passes on
Linux x86_64 and every finding of the final audit is fixed or documented with evidence
(`reports/audit-final.md`). A final Linux x86_64 release is still blocked by items that cannot be
done on this machine under its rules, listed under "Before a final release". Not published (no
remote, no PyPI, no tag). Windows, macOS and Linux arm64 are out of scope for this release and
unverified.

## Gates (2026-12-03, recorded on commit `91b7b9c`)

| Gate | Result |
|---|---|
| `uv sync --locked`, `ruff check`, `ruff format --check`, `pyright` (strict) | ok, 0 errors |
| `author_inventory.py --check`, `check_inventory.py` (now also wire methods vs client calls, categories, argument optionality/defaults/types, base64 codecs), `generate_api.py --check`, `generate_explorer.py --check`, `scan_upstream.py --check`, `author_contracts.py --check` | ok |
| `NEUTRALINO_RECORD_RESULTS=reports/test-results/pytest-results.json ./tools/check_all.sh -rs` (Python 3.13.5) | **825 passed, 2 skipped**, exit 0, clean tree; `reports/test-results/pytest-results.json` |
| Python 3.11.18 (minimum), same suite, private venv | **825 passed, 2 skipped**, exit 0; `reports/test-results/pytest-results-py311.json` |
| live KDE Plasma Wayland smoke (opt-in) | **1 passed**; `reports/test-results/wayland-smoke.json` |
| `uv build --offline` | `neutralino_python-0.1.0rc1-py3-none-any.whl` sha256 `ebadf04ce7a8a354bcbb3aca6434a06b35265e511d7fc34fd0489a8ee2646e61`; `neutralino_python-0.1.0rc1.tar.gz` sha256 `f1daf2ec44d652a91bd7831165d041da3af666e76faa454d8b48692b9d1d78be` (copies in the git-ignored `dist/`) |
| fresh Python 3.11 venv, wheel installed offline | `neutralino --version`, `runtime install --archive ... --offline` (binary hash matches the lock), `doctor --json` ok, Hello World from the wheel under the private Xvfb: backend and page connected, auth export removed, clean Ctrl-C exit (`reports/off-suite-evidence.json` OSE-1) |
| `neutralino build` of examples/hello_world, run with `/usr/bin/python3` and no Node on PATH under the private Xvfb | checksums verify, backend and page connected, clean exit (OSE-1); the suite's native test also runs a built app inside `unshare -rn` (no network) |

Skipped tests: the opt-in live Wayland smoke (run separately, passed) and
`test_window_focus_is_per_window` (no window manager on the private Xvfb: GTK takes X input focus
only for the first focused window; manual item MC-ICON).

Test categories (both interpreters): unit 676, protocol 51, native 92 (real runtime under a private
Xvfb, includes the real-page RPC/e2e and example tests and bundle-mode tests), e2e non-native 5,
frontend 1 pytest wrapper running 37 Node companion tests, wayland 1 (opt-in).

## GitHub (public repository)
https://github.com/bigbatmanorg/neutralino-python. GitHub Actions (latest code run 47193134411):
static checks, build, Linux unit (3.11, 3.13) and the Linux native suite under Xvfb (823 passed,
4 skipped) pass; `doctor --smoke` passes on windows-2022 and ubuntu-24.04-arm. Windows unit tests
fail (48, POSIX path expectations; out of scope) and macOS jobs get no runner. A fresh clone passes
the full gate locally, and `pip install git+https://github.com/bigbatmanorg/neutralino-python` works
in a fresh Python 3.11 venv.

## Coverage
127 native routes and 143 client exports in 144 inventory entries, 138 wrapped. Wire parity with the
official client: 181 equivalent calls produced identical wire calls (final audit). From the recorded
run (`reports/api-coverage.json`): 101 native-verified, 37 native-route-exercised (the route fires
under Xvfb, stubs or a contained fixture; behaviour is in the manual checklist), 1 manual-only
(`window.print`), 2 js-only, 3 SDK equivalents. Native category: 87 verified, 37 route-exercised,
1 manual-only of 125. (Earlier reports said 104 native-verified; `window.focus`, `window.setIcon` and
`window.setBadge`, a Linux no-op upstream, are now route-exercised.)

Requirements (`reports/traceability.json`): R03, R04, R06, R07, R08, R10, R11, R12, R16 verified on
linux-x86_64. Partial: R01 and R14 (T15: README commands not all run as written here), R02 and R05
(T01: 37 route-exercised + 1 manual-only entries), R09 (T08: per-window focus not observable without
a window manager), R13 and R15 (T09: manual GUI checklist unverified). The result recorder and the
report tools now count only passed tests as evidence and verify nothing from a failed run.

## Final audit
72 findings (1 critical, 9 high, 37 medium, 25 low) plus 3 found during the fix round (RPC-8 high:
progress from a busy thread handler starved the event loop; two low evidence-tooling issues). All
fixed or documented, each with a regression test written first and checked against the pre-fix
code where a test could fail. Details, commands and commits: `reports/audit-final.md`.

## Known limitations (see ADRs)
- Upstream HTTP server (ADR-016): no Host check, `..%2f` path traversal and the access token served
  to the first requester. Any local user who finds the port can read the app user's files while the
  app runs. The SDK cannot fix this without forking the runtime; it enforces `tokenSecurity:
  "one-time"`, never selects cloud mode and documents the risk.
- No default `nativeAllowList` for code-only applications (ADR-017): the backend shares the page's
  permissions (ADR-006). The scaffold template and every example page carry a restrictive CSP.
- `commandAllowList` checks the first token only; quoted `"$(...)"` runs (ADR-006, amended).
- Processes started with `os.spawn_process` / background `exec_command` outlive `Application.shutdown()`
  (upstream semantics; documented).
- `app.exit` crashes the runtime in window mode on Linux (ADR-005); early `window.*` calls crash it
  (gated, ADR-011/012); page round trips cost ~44 ms (no TCP_NODELAY upstream, ADR-013).
- Bundle mode reads the config from inside `resources.neu` (ADR-015).
- Window-manager states, dialogs, notifications, tray, print, drag/drop, icon/focus and live-session
  clipboard/input are in `docs/manual-checklist.md` and UNVERIFIED. Xvfb proves the X11 code path,
  not a real X11 desktop; Wayland is covered by one live smoke.

## Before a final release (Linux x86_64)
1. Run the 13 Linux items of `docs/manual-checklist.md` (MC-MENU-MACOS is macOS-only) on a KDE (and ideally GNOME and X11) desktop with a
   window manager and record the results in `reports/manual-checklist.json` (closes T09, R13, R15,
   and with MC-ICON also T08/R09 and part of T01).
2. Run the README "Install and run" commands exactly as written on a disposable desktop session
   (network allowed for `runtime install`) and record them in `reports/off-suite-evidence.json` as
   `docs-commands-as-written` (closes T15, R01, R14).
3. Decide whether to ship with the documented upstream HTTP server exposure (ADR-016) or wait for an
   upstream fix; report it upstream (not filed from this offline machine).
4. Then tag and publish only with the owner's approval.
