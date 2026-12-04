# ADR-017 No default nativeAllowList for code-only applications

Status: accepted (2026-12-03)

## Context
`Application(resources="frontend")` without a config produces an instance config with `enableNativeAPI: true` and no `nativeAllowList`, `nativeBlockList` or `commandAllowList`. Upstream then allows every native route to every page (`permission::hasMethodAccess` returns true when no list is set). An XSS in such a page can call `Neutralino.os.execCommand(...)` or `Neutralino.filesystem.writeFile(...)` and run code as the user. Spec 07 asks for a default config "with explicit allowlists needed for bridge", and spec 08 for least-privilege native permissions. The final audit (SECURITY-1) found the trade-off undocumented. Six of the eight example pages also had no Content-Security-Policy, and the file_manager example claimed that "everything is confined to ROOT".

## Evidence
- `config.build_instance_config(None, ...)` output: `enableNativeAPI: True` and no allow, block or command list (final audit SECURITY-1).
- The permission lists apply to the Python extension connection exactly like the page (ADR-006, native tests `test_permission_lists_apply_to_python_backend`, `test_filesystem_scope_enforced_for_backend`).

## Alternatives
- **Default `nativeAllowList` limited to what the bridge needs** (`extensions.*`, `app.broadcast`, `events.*`): the page would be safe, but the same list applies to the backend (ADR-006). `app.computer.get_memory_info()`, `app.window.set_title()` and every other native call from Python would fail with `NE_RT_NATPRME` in an app that set no config. Every example and the spec 12 examples, which call natives from Python, would break.
- **Default list covering "common" routes**: any fixed choice is either too wide to protect anything or too narrow for real backends. It would also hide the real model: there is no privilege separation upstream.
- **Startup warning when no list is set**: possible later, but it would fire for every quick script. Documentation and the scaffold give the same information where it is acted on.

## Decision
- The SDK keeps upstream's behaviour when the user sets no list: it adds only its required flags and extension id, never a `nativeAllowList`.
- docs/security.md says so plainly: without a config, every page gets the full native API.
- Recommendation: set `nativeAllowList` in the config to the routes the page and the backend actually use (at least `extensions.getStats` and `app.broadcast` for the SDK, and `extensions.dispatch` for page -> Python calls), add `filesystemScopes` and `commandAllowList` where relevant, and give every page a restrictive CSP. `neutralino init` already scaffolds both: the template's `nativeAllowList` has no `os.*`/`filesystem.*`, and its page CSP is `default-src 'self'; script-src 'self'; style-src 'self'; connect-src 'self' ws://127.0.0.1:* ws://localhost:*; img-src 'self' data:`.
- Every example page now carries that CSP (examples/extension_mode adds a hash for its one inline module script). The examples keep their code-only configs, because their backends call native routes. Their docstrings and READMEs say that the Python-side confinement (file_manager's ROOT, the API Explorer's gates) protects only the RPC surface.

## Consequences
A code-only `Application` is convenient and fully privileged. Applications that load anything they do not fully control must set a list and a CSP. The CSP limits what an injected script can load or run. It does not stop a script that already runs in the page from calling `Neutralino.*`; only the allow list does that.

## Requirement impact
specs/07 "default config with explicit allowlists needed for bridge" is met by the scaffold template, not by the code-only default. This is a documented departure. specs/08 "use restrictive CSP where compatible": met for the template and every example page.

## Verification
The example e2e tests (`tests/e2e/test_examples.py`, `tests/e2e/test_example_explorer.py`, `tests/e2e/test_example_react.py`) load every example page under its CSP in the real runtime.

## Amendment 1 (P05.04, 2026-12-04): the code-only default is least privilege; UI profiles

The Decision above describes the state before commit `a132a08` (independent audit A04). Since then `config.build_instance_config` sets `nativeAllowList` to `SDK_NATIVE_ALLOW_LIST` (`app.broadcast`, `app.exit`, `extensions.dispatch`, `extensions.getStats`) when neither the config nor `native_allow_list=` sets a list; `native_allow_list=[...]` adds routes to that minimum and `"*"` restores upstream's everything-allowed behaviour. The SDK documentation still described the old behaviour; `docs/security.md` and `docs/guide.md` now describe the code (checked by `tests/unit/ui/test_ui_security.py::test_no_profile_keeps_core_defaults_and_explicit_lists`). The consequence in the Alternatives section is real: Python's own native calls need their routes in the list (ADR-006).

`neutralino.ui` adds app-level profiles on top (spec 17): `profile="restricted"` (the SDK minimum plus `window.setTitle`, the default of the UI templates), `"trusted"` (plus the routes of every typed desktop helper, `ui.desktop_routes()`), `"custom"` (explicit `native_allow_list=`). `profile=None` keeps the core rules. A profile is the runtime's single policy for page and Python alike; it is not a sandbox for Python (ADR-006) and does not stop HTTP reads through the runtime's server (ADR-016 Amendment 1). Native evidence: `tests/ui/test_security_native.py`.
