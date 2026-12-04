# ADR-016 Upstream HTTP server: no Host check, path traversal, token exposure

Status: accepted (2026-12-03)

## Context
The runtime's single local server does two jobs: it upgrades WebSocket connections for pages and extensions (native API) and serves the app's resources over plain HTTP. Earlier SDK documents (docs/security.md, reports/security.md) said the runtime "rejects connections whose Host is not localhost/127.0.0.1" and that tokens live only "in the runtime, the page globals and SDK memory". The final audit (SECURITY-2) found that only the WebSocket path checks anything.

## Evidence
Source (pinned core v6.11.0):
- `server/neuserver.cpp::handleValidate` checks Host (localhost/127.0.0.1, skipped in cloud mode), the connect token and the extension id, but only for WebSocket upgrades. `Origin` is not checked.
- `server/neuserver.cpp::handleHTTP` prefixes the document root to the request path and calls `router::serve`, with no Host or token check.
- `server/router.cpp::serve` URL-decodes the path (`helpers::urldecode`) and does not normalise it, so `..%2f` segments leave the document root. Any path ending in `neutralino.js` or `__neutralino_globals.js` gets `settings::getGlobalVars()` prepended, and that includes `NL_TOKEN`.
- `auth/authbasic.cpp::getToken` returns the token to the first caller when `tokenSecurity` is `"one-time"` and to every caller when it is `"none"`. The connect token is the suffix of `NL_TOKEN`.

Native (2026-12-03, pinned v6.11.0 under the test harness: private Xvfb, sandbox HOME, final audit SECURITY-2):

| Check | Result |
|---|---|
| HTTP request with `Host: evil.example` | HTTP 200 (window mode and browser mode) |
| `GET /..%2f..%2f...<marker path>` | returned a marker file outside the document root (window mode and browser mode) |
| `/__neutralino_globals.js`, `tokenSecurity: "none"` | `NL_TOKEN` served, equal to the real token |
| `/__neutralino_globals.js`, browser mode, `"one-time"`, before the browser loaded the page | `NL_TOKEN` served to the foreign requester |
| `/__neutralino_globals.js`, window mode, `"one-time"`, after the page loaded | token not served again |
| WebSocket with `Origin: http://evil.example` and the served token | `os.getEnv` succeeded |

So any local process, of any user, that finds the port can read every file the app's user can read, as long as the runtime runs. Ports are discoverable by scanning 127.0.0.1. A process that asks before the page does, or any process when `tokenSecurity` is `"none"`, also gets the full native API the config allows. In cloud mode the server binds 0.0.0.0, so the same reaches the network.

## Alternatives
- Fork or patch the runtime (Host check, path normalisation, token delivery bound to the page): excluded by the baseline (stock runtime, ADR-001) and specs/08 "do not claim guarantees not enforced upstream".
- Put a proxy in front of the runtime: the page must still load from the runtime's own origin, and other local processes can still reach the runtime's port directly. No gain.
- Random high port only: already the case (`port: 0`), but it can be found by scanning.

## Decision
- The SDK cannot fix this without forking the runtime. It documents the behaviour as an upstream limitation (docs/security.md, reports/security.md). It should be reported upstream; no report was filed from this offline machine.
- Defaults that keep the exposure smallest: `tokenSecurity: "one-time"` and window mode (`DEFAULTS_IF_UNSET` in `config.py`). In window mode the app's own page normally takes the one-time token during start-up, and the runtime does not serve it again.
- The SDK's config check (`config.py`) refuses every `tokenSecurity` other than `"one-time"` (upstream `authbasic.cpp` treats any other value as `"none"`: token to every local process, always), at top level and per mode, the same way it already refuses `dataLocation` values that would export the token. Cloud mode (0.0.0.0, no Host check) is never chosen by the SDK; an explicit `mode="cloud"` is allowed (specs/08: cloud mode explicit, documented) and logs a warning. Runtime arguments that bypass the config check (`--config-file`, `--path`, `--mode`, ...) are refused.
- Recommendation to applications: use window mode, keep `nativeAllowList` minimal (ADR-017), and do not run SDK apps with sensitive data on machines where other local users are not trusted.

## Consequences
Residual risk, stated plainly: while an SDK application runs, any local user can read the app user's files through the runtime's HTTP server. In browser mode, or in the short window before the page loads, a local process can also race the page for the token and get native API access. Nothing in the SDK removes this. Re-check when upgrading the pinned runtime.

## Requirement impact
specs/08 "another local process may attempt credential access" and "do not expose tokens ... beyond official runtime requirements": met only within upstream limits; documented as a limitation, not a guarantee. R12 stays partial for this item.

## Verification
Native probe from the final audit (`native_token_over_http.py`, run by the coordinator under the harness) with the results above. The SDK side is covered by `tests/unit/test_lifecycle_regressions.py::test_token_exposing_settings_are_refused`, `::test_runtime_args_that_bypass_the_config_rules_are_refused` and `::test_cloud_mode_is_allowed_but_warned`.

## Amendment 1 (P05.04, 2026-12-04): re-measured with the UI facade, profiles and bundle mode

Re-run in isolation on the same pinned v6.11.0 binary (SHA-256 checked) under the private-Xvfb harness, marker files in temporary trees only. Full record: `reports/consolidation/p05/security/adr016-investigation.md` (observations `adr016-probes.json`, log `native-security.log`). The probes are now permanent tests (`tests/ui/test_security_native.py::test_adr016_*`) that assert the measured behaviour, so an upstream change makes them fail.

New or refined evidence:
- Directory mode (every `ui.Application`, staging tree as document root): `..%2f`, `%2e%2e%2f`, `%2e%2e/` **and plain `../`** in a raw request target all serve a marker outside the root (browsers and curl normalise the last two unless `--path-as-is`). An absolute request target is not served (the root is prefixed). Host `evil.example` is answered on HTTP, including traversal; curl from a separate process reads the marker.
- Page script can read the same files with `fetch('/..%2f…')` under the page CSP (`connect-src 'self'`); the native profile does not apply to HTTP reads.
- One-time token in window mode: after the page loaded, neither `/__neutralino_globals.js` nor `/neutralino.js` (globals still prepended) contains the real token. Browser mode with no page loaded: the first requester gets the real token, the second does not.
- WebSocket: upgrade with `Host: evil.example` -> 400; with `Origin: http://evil.example` -> 101. A token holder with a foreign Origin can call `extensions.getStats` but gets `NE_RT_NATPRME` for `os.execCommand` under `profile="restricted"`; a wrong token -> `NE_RT_INVTOKN`.
- Bundle mode (`resources.neu`, packed by the pinned official `neu`): traversal targets return 404; the runtime looks paths up in the archive tree (`resources.cpp::__seekFilePos`). Host is still not checked there.
- Upstream issue status (#1846 and later releases) could not be checked: no network access for this review. It is neither claimed fixed nor claimed open beyond the pinned version.

Mitigations implemented or confirmed in P05.04: UI templates use `profile="restricted"` (five routes; a token thief or page XSS cannot run commands, read files through the native API, read the environment or use storage/clipboard); per-app staging with only the renderer and app-owned files (traversal names refused, symlinks not staged); CSP blocks injected inline scripts and inline handlers and untrusted markup is sanitised, so injected data does not become script; peer-supplied keys/values are redacted from debug logs; one-time token, window mode, loopback and port 0 stay the defaults. Not adopted: dropping `'self'` from `connect-src` (breaks `fetch()` of app data assets and leaves `<link>`/`Worker`/`<script>` loads), a proxy, or a patched runtime (needs owner approval, ADR-001).

Residual risk (accepted for trusted single-user use, owner decision for anything else): while an app runs in directory mode, any local user can read the app user's files through the port; page script can do the same despite the profile; in explicitly chosen browser mode the first local requester gets the token and the routes the profile allows; Origin is never checked. Review on the next upstream release by re-running `tests/ui/test_security_native.py -k adr016`.
