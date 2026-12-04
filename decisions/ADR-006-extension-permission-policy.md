# ADR-006 Native permission policy applies to extension connections too

Status: accepted (2026-12-03)

## Evidence
`router::executeNativeMethod` checks token, `enableNativeAPI`, then `permission::hasMethodAccess` for every message, regardless of whether it came from an app or an extension socket. Capture (`reports/p00-probe-results.json` -> `permission_policy_applies_to_extension_connection`): with `nativeAllowList:["computer.getArch"]` the extension gets `NE_RT_NATPRME` for everything else; `nativeBlockList:["computer.*"]` blocks the extension; `enableNativeAPI:false` yields `NE_RT_APIPRME`; `commandAllowList:["echo"]` and `filesystemScopes` restrict the extension exactly like the app. `commandAllowList` matches the first token only; a bare name does not match an absolute path or a case variant (`reports/p00-probe-exit.json`). It is not a shell filter (amendment below).

### Amendment (2026-12-03): commandAllowList does not stop shell injection
The original text said `commandAllowList` "rejects shell metacharacters". That was based on unquoted probes only (`echo ok; echo chained`, `echo $(echo subst)`) and is wrong. Upstream `helpers::tokenizeCommand` rejects ``;|&><$`(){}\`` and newlines only outside quotes. The permission check (`permission::hasCommandExecutionAccess`) then matches only the first token. tinyprocess runs the whole string through `/bin/sh -c`, and an empty list allows every command.

Native evidence (pinned v6.11.0 under the test harness, `commandAllowList: ["echo"]`, final audit SECURITY-4):

| Command | Result |
|---|---|
| `echo "$(id -u)"` | allowed; ran, and stdOut was the numeric uid (the substitution executed) |
| `echo '$(id -u)'` | allowed; printed `$(id -u)` literally |
| `echo $(id -u)` (unquoted) | refused, `NE_OS_CMDNALW` |

Consequence: the allow list limits which program starts first, nothing more. Documentation (docs/security.md, reports/security.md, the `os.exec_command` docstring, the API Explorer README) now says so. Applications must not build command strings from untrusted input, quoted or not. The API Explorer example runs only fixed fixture commands by absolute path with a fixed environment.

## Decision
- The Python backend has the same native privileges as the frontend; there is no way at v6.11.0 to grant the backend more than the page. The security documentation says so plainly.
- The SDK template enables the native API with an allow list sized for the example and recommends moving privileged work to Python RPC methods while keeping `nativeAllowList` minimal; it does not claim the backend is sandboxed.
- The SDK never relaxes a user's allow/block list in backend-owned mode; if a route the backend itself needs (`extensions.getStats`, `app.broadcast`) is blocked, startup fails with an actionable error. If a route only the page companion needs for page -> Python calls (`extensions.dispatch`, `extensions.getStats`) is blocked, startup logs a warning: an app may legitimately use only Python -> page calls.

## Consequences
`specs/08` "extension privilege differences": none exist upstream. Because the backend shares the page's list, the SDK sets no default `nativeAllowList` (ADR-017). RPC requires `app.broadcast` and `extensions.getStats` (backend) and `extensions.dispatch` (page -> Python) to be allowed.

## Amendment 2 (P05.04, 2026-12-04): UI profiles use the same single policy
`ui.Application(profile=...)` only chooses the runtime's `nativeAllowList`. Re-measured: under `profile="restricted"` page script gets `NE_RT_NATPRME` for ten non-listed routes and Python's own `os.getEnv` call gets `NE_RT_NATPRME` as well (`tests/ui/test_security_native.py::test_restricted_profile_runs_the_ui_and_refuses_other_native_routes`). Python code outside the native API keeps every privilege of its process; docs/security.md says so.
