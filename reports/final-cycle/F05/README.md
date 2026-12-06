# F05 — functional app generation: evidence

Date: 2026-12-06. Frozen design: `DESIGN.md` (deviations below). User documentation:
`docs/designer.md` (functions, bindings, Quick GUI). Linux: Debian 13 x86_64, CPython 3.13,
WebKitGTK on a private Xvfb. Windows and macOS: deferred by the owner (2026-12-06).

## Commits

Python: `d7639e9` schema and binding validation, `ec77bb2` static discovery and stale
checks, `f533771` emitter outputs/transforms/page_build/loading/progress/error/cancel,
`5d463dc` approved dynamic inspection, `5624c4a` path/json conversions, `2bad288` forms
and Quick GUI, `bcb6d15` RPCs and CLI, `edfe878` native functional test, `1b4dc24` edit
warnings, `d5a9288` docs. Page: `0d4f766` logic model, `dbf5571` functions/binding/state
panels and Quick GUI wizard, `7e3920c` native tests, `2e1f1e7` evidence.

## Acceptance

| ID | Evidence |
|---|---|
| A-F05-01 | `tests/unit/test_discovery.py` (27): AST only, fixtures with import side effects that never happen; positional-only, keyword-only, `*args`/`**kw`, non-literal defaults, async generators, Literal/Enum/dataclass, syntax errors; `stale()` `STALE_FUNCTION`/`MISSING_FUNCTION`; dynamic inspection only with literal approval, own process group, timeout kill. Native: discovery imports nothing (marker absent), the approval dialog, inspection imports in a separate process (marker present, function not called), the stale warning after a signature change |
| A-F05-02 | `tests/unit/test_bindings_f05*.py` (70) and `test_emitter.py` (90): outputs (component, state, notify, navigate), transforms and conversions, null, selection paths, dataclass `fields`, page_build, type mismatch warnings; generated modules built and run with the SDK. Native: a binding built with real X11 input (Button → `greet(name=TextInput.value)` → Text), a missing required argument refused with Python's `MISSING` diagnostic, and the saved app run from the Designer: real typing "Ada" and a click show "Hello, Ada!" in the app's own window |
| A-F05-03 | Emitter tests: an exception resets loading and reports the error, cancel mid-stream closes the generator, a superseded sync result is never written, latest_wins cancels superseded async work, single_flight ignores calls while running (mutation-checked: cancel not cancelling makes the native test see 8 lines instead of 3). Native `tests/ui/test_functional_native.py`: required-field notification, streaming log with a busy Run button, Cancel stops at 3 lines and resets the button |
| A-F05-04 | `tests/unit/test_quickgui.py` (38): output inference, plan and create for a file-processor fixture, generated pages built and run with the SDK. Native: the Designer Quick GUI wizard (discover without import, dry-run preview leaves the revision unchanged, apply adds pages, functions and bindings, saved code names both functions); the generated file processor in a real window (form, table of results, streaming log, count page) |

## Deviations from DESIGN.md (accepted)

- Path parameters get a text input converted to `Path` (a browser file input gives no
  path; generated projects use the restricted native profile without dialogs).
- Added conversions `path`, `json`; a `fields` source kind and `structure`/`fields`
  parameter keys for dataclass parameters; public `ui.CallGroup` beside `ui.CallContext`.
- Quick GUI without `--copy` writes a shim module (`QUICKGUI_SOURCE`) that discovery,
  stale checks and inspection follow; only modules inside the project package are accepted.
- Parameters with a non-literal default get no form field (the function's default applies).
- Stale checks run while the Designer's logic view is open (not on every edit).

## Gate (F03–F05, 2026-12-06)

`nice -n 10 sh tools/check_all.sh` at `59adde5`: EXIT 0, 5219 passed, 19 skipped
(Windows-only and opt-in Wayland), serial 6 passed and 1 xpassed (UPS-THREAD-001), 7 min 35 s
(`logs/full-gate.log`). Two earlier runs failed and were fixed, not retried: an
EncodingWarning in the Designer's X11 helpers (`6720f70`), a LogStore query that scanned
every record (`59adde5`, a real O(n) cost found by its timing bound), and a race in the PTY
test program (`59adde5`).

## Not verified

Windows, macOS; a list of dicts without a sample becomes a JSON viewer (columns unknown);
relative imports inside a file loaded through the shim; an old error notification stays
after a later success (SDK notification default); in the native functional test, input
goes through the page driver, not X11 (the Designer native tests use real X11 input).
No independent review for F05 (the next one is due at F06).
