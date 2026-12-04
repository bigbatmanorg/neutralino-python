# P01.05 Baseline regressions — triage

Date: 2026-12-04. Host: Debian 13 x86_64, 16 CPUs, KDE Plasma 6.3 (kwin-wayland
6.3.6) Wayland session (`WAYLAND_DISPLAY=wayland-0`,
`XDG_RUNTIME_DIR=/run/user/1000`), pinned runtime Neutralino v6.11.0
(hash-checked by the harness). Base commit fd71b83. No `src/` file was changed;
all fixes are in tests. Changed files:
`tests/e2e/test_wayland_smoke.py`, `tests/unit/test_events.py`,
`tests/unit/test_supervisor_lifecycle.py`.

## 1. `tests/e2e/test_wayland_smoke.py::test_live_wayland_smoke` (timeout)

### Reproduction

```
NEUTRALINO_TEST_WAYLAND=1 uv run pytest -q -p no:cacheprovider -m wayland tests
FAILED tests/e2e/test_wayland_smoke.py::test_live_wayland_smoke - TimeoutError
1 failed, 1492 deselected in 31.57s
```

### Diagnosis (scratch script replicating the test with runtime logging)

- Runtime starts (`Auth info was exported ...`), extension socket goes
  CONNECTING -> CONNECTED -> READY; no WebKit/GTK error on stderr.
- The runtime serves `/`, `/neutralino.js` (with `NL_PYTHON_EXTENSION_ID`
  injected) and `/python-bridge.mjs` with HTTP 200.
- **The same scenario also times out under the harness's private Xvfb**
  (`GDK_BACKEND=x11`, no Wayland at all), so the compositor/session is not the
  cause; DMABUF/compositing env toggles were therefore not needed.
- A probe page reporting each stage via `Neutralino.events.broadcast` delivered
  nothing, and a Python-side `window.getTitle` returned
  `NE_RT_NATPRME: Missing permission to execute the native method`.
- `SDK_NATIVE_ALLOW_LIST` (src/neutralino/config.py:82) is
  `app.broadcast, app.exit, extensions.dispatch, extensions.getStats` since
  commit a132a08 ("least-privilege native default", 2026-12-03 23:05). The
  smoke page reports with `Neutralino.events.broadcast` (route
  `events.broadcast`) and the test uses `window.setTitle`; the runtime refuses
  both, the page's promise rejects inside the webview, and Python never sees
  `smoke`.
- History: the smoke test was added in 8eb1c1e and last recorded passing at
  0778695 (P10); `git merge-base --is-ancestor a132a08 0778695` is false, i.e.
  it never ran after the least-privilege default landed. The examples/e2e that
  pass (React, explorer) declare their routes (`native_allow_list=`).

### Root cause

Test defect (stale test after an intentional SDK hardening), not an SDK or
environment defect. The SDK behaved as specified (least-privilege default).

### Fix (red first)

- `tests/e2e/test_wayland_smoke.py`: scenario moved into `run_smoke()`;
  new `test_smoke_under_private_xvfb` (native marker only, runs in the regular
  native gate) reproduced the failure under Xvfb first
  (`1 failed, 1 skipped ... TimeoutError`), then the fix:
  `SMOKE_ROUTES = ("events.broadcast", "window.setTitle", "window.getTitle")`
  (line 34) passed as `native_allow_list=SMOKE_ROUTES` (line 82). The
  `wayland` marker is now on `test_live_wayland_smoke` only.

### Verification

```
uv run pytest -q -p no:cacheprovider tests/e2e/test_wayland_smoke.py
1 passed, 1 skipped in 0.95s              # Xvfb variant; live one opt-in
NEUTRALINO_TEST_WAYLAND=1 uv run pytest -q -p no:cacheprovider -m wayland tests
1 passed, 1493 deselected in 2.35s         # live KDE Wayland, stock env
```

Works with the test's existing env (sandbox HOME/XDG dirs,
`DBUS_SESSION_BUS_ADDRESS=disabled:`, `GDK_BACKEND=wayland`, session
`WAYLAND_DISPLAY`/`XDG_RUNTIME_DIR`); no WebKit env workaround needed.

### Remaining limitation

A refused native call from page code is only visible inside the webview (a
rejected promise); a page that reports through a non-allowed route just times
out on the Python side. Not changed here (SDK behaviour, out of scope).

## 2. Load-sensitive unit tests

### Reproduction

CPU load: `python3 hog.py 48|64 <secs>` (48–64 busy-loop processes on 16
CPUs). The test functions were driven repeatedly from a scratch parametrized
test, and the two modules were run repeatedly as a whole.

| Scenario (under load) | Before | After |
|---|---|---|
| `test_off_from_plain_handler_stops_queued_events` x500, 3 runs | 20, 18, 29 failed / 500 | 4 x 500 passed |
| `test_signal_handlers_installed_once_...` alone, x50, 2 runs | 100/100 passed | 100/100 passed |
| events test left a bus open, then the supervisor test | failed (`['neutralino-ev-0'] == []`) | passed |
| `test_events.py` + `test_supervisor_lifecycle.py`, whole modules | 2/25 runs failed (`test_opened_file_binary_payload_decoded_like_client`, IndexError) | 26/26 runs passed (run stopped early at the coordinator's request) |

### 2a. `tests/unit/test_events.py::test_off_from_plain_handler_stops_queued_events`

Failure signature (gate log and reproduced): `got == [0]` but `removed == []`.
Root cause: test race. The plain handler runs on a pool thread; `bus.off()`
schedules `_stop` on the loop, which cancels the subscription's worker task;
the task can finish while the handler thread has not yet executed
`removed.append(...)`. `_finished(sub)` waited only for the task. This matches
the documented contract of `Subscription.unsubscribe` ("a handler already
running finishes"); `EventBus.aclose()` is the documented way to wait for
running plain handlers. Not a code defect.

Fix: tests/unit/test_events.py:233 — `assert await bus.aclose() == []` (waits
for the handler thread, bounded by its grace) before asserting the thread's
effects.

### 2b. `tests/unit/test_supervisor_lifecycle.py::test_signal_handlers_installed_once_and_restored_after_last_stop`

Failure signature (gate log): `assert ['neutralino-ev-0'] == []` — an
EventBus pool thread, not a supervisor thread. Root cause: cascade from 2a.
When 2a's assertion fails, its `await bus.aclose()` never runs, so the bus's
daemon pool thread `neutralino-ev-0` stays parked; this test counted every
`neutralino-*` thread in the process after a fixed `sleep(0.2)`. Reproduced
exactly by running a scratch test that leaves a bus open before it. In
isolation under load it passed 100/100.

Fix (test is over-broad and used a sleep as a wait):
tests/unit/test_supervisor_lifecycle.py:150 snapshots threads before the test;
lines 170–183 (`ours`, `leaked`) consider only `neutralino-*` threads started during the test and
join them with a 5 s overall deadline instead of `sleep(0.2)`. Mutation check:
a parked `neutralino-log-mutant` thread started from a patched
`RuntimeProcess.start` is still reported as leaked.

### 2c. Other sleep-based waits found by the same reproduction

`test_opened_file_binary_payload_decoded_like_client` failed 2/25 module runs
under load (`got[0]` IndexError after `sleep(0.02)`). Same class: fixed sleeps
waiting for handler threads. Fix: helper `until(cond, timeout=5)` in
tests/unit/test_events.py:24, used instead of the fixed sleeps in
`test_once_and_decorator_and_wildcard` (line 68), `test_overflow_is_explicit_for_handlers`
(line 142), `test_local_dispatch_does_not_use_wire` (line 173) and
`test_opened_file_binary_payload_decoded_like_client` (line 186). Remaining
short sleeps in the file only check that something does *not* happen
(cannot fail spuriously) or are handler latency.

## 3. Suites and static checks

No load generator running:

```
uv run pytest -q -p no:cacheprovider tests/unit
2 failed, 2093 passed, 1 skipped in 74.75s
  FAILED tests/unit/ui/test_ui_contracts_generic.py::test_example_constructs_and_serialises[Toolbar[0]]
  FAILED tests/unit/ui/test_ui_contracts_generic.py::test_example_constructs_and_serialises[ToolbarGroup[0]]
uv run pytest -q -p no:cacheprovider tests/unit --ignore=tests/unit/ui
948 passed, 1 skipped in 72.57s
uv run pytest -q -p no:cacheprovider tests/e2e/test_wayland_smoke.py
1 passed, 1 skipped
NEUTRALINO_TEST_WAYLAND=1 uv run pytest -q -p no:cacheprovider -m wayland tests
1 passed, 2324 deselected
uv run ruff check / ruff format --check (3 touched files): clean
uv run pyright (3 touched files): 0 errors, 0 warnings
```

The two `tests/unit/ui` failures are in another agent's in-progress UI work
(the working tree has unmerged UI files: `src/neutralino/ui/components/_generated.py`,
`src/neutralino/_data/ui/contracts.json`, `renderer/src/generated/contracts.ts`).
This task did not touch them, and they are not baseline regressions.

## Load method note

The early reproductions used 48–64 busy-loop processes. That was too heavy
for this shared host: other agents' native suites were running too. The
coordinator stopped it, and any further load checks should use at most 4
processes for at most 60 s. The before/after evidence above was all collected
before that point.

## Remaining limitations

- The pass on live Wayland was checked on KDE Plasma 6.3 (kwin) only.
- The default nativeAllowList refuses some page calls. When that happens,
  Python sees only a timeout and no error.
