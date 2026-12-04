# ADR-016 investigation: the runtime's local HTTP server (P05.04, 2026-12-04)

Scope: spec 20 asks for an isolated re-check of the stock runtime's resource
path traversal, Host/Origin checks and token exposure, with the pinned runtime
and the SDK's actual defaults, plus the mitigations that are practical without
a fork. This report records what was run and what was observed. It does not
rely on the earlier audit (SECURITY-2); every row below was measured again.

## Environment

| Item | Value |
|---|---|
| Runtime | Neutralinojs core v6.11.0, commit `6bb1ec044ae25fa13bc1018fdc8b4ac7d12d3f4b`, `neutralino-linux_x64` SHA-256 `b6ac7dec872810037a74cb64dcb3671c3cc955ecec4511fda22e9b57b4228a1e` (checked by `tests/support/native.py::binary_path` against `contracts/upstream-lock.json`) |
| Host | Linux 6.12.118+deb13-amd64 x86_64, WebKitGTK `libwebkit2gtk-4.1-0` 2.54.3, Python 3.13.5 (uv venv) |
| Isolation | private Xvfb per session, sandbox HOME/XDG dirs, stubbed `xdg-open`/dialog programs, umask 077, runtime bound to 127.0.0.1 with `port: 0` |
| Files read by probes | a random-content `marker.txt` in the test's own `tmp_path` (outside the document root); nothing else |
| SDK config | window mode, `tokenSecurity: "one-time"` (SDK default), `profile="restricted"` (`nativeAllowList`: `app.broadcast`, `app.exit`, `extensions.dispatch`, `extensions.getStats`, `window.setTitle`); the UI app's document root is `<private instance root>/app` -> symlink to the per-app staging directory |
| Upstream issue status | **not checked**: this machine has no network access for the agent (no browsing). The status of neutralinojs issue #1846 and of any later release is unknown here. |

## Commands

```sh
NEUTRALINO_SECURITY_EVIDENCE=$PWD/reports/consolidation/p05/security/adr016-probes.json \
  nice -n 10 uv run pytest -p no:cacheprovider -v -rs \
  tests/ui/test_security_native.py tests/ui/test_engine_native.py
# exit 0, 13 passed (log: native-security.log, observations: adr016-probes.json)
```

The probes are ordinary tests (`test_adr016_*` in `tests/ui/test_security_native.py`),
so they re-run with every native gate. They assert the measured behaviour: a
runtime upgrade that changes it makes them fail, which is the trigger to
revisit ADR-016 and the docs.

Request targets are sent byte-for-byte over a raw socket (`http_raw`), because
browsers and curl normalise `../` and `%2e%2e` before sending; curl
`--path-as-is` is used once as a separate local process.

## Observations (window mode, UI app, restricted profile)

`M` = absolute path of the marker file, `N` = 40 repetitions.

| Probe | Request | Result |
|---|---|---|
| Encoded slash traversal | `GET /` + `..%2f`×N + `M` | **200, marker content served** |
| Plain dot segments | `GET /` + `../`×N + `M` | **200, marker served** |
| Fully encoded | `GET /` + `%2e%2e%2f`×N + `M` | **200, marker served** |
| Encoded dots | `GET /` + `%2e%2e/`×N + `M` | **200, marker served** |
| Absolute target | `GET M` | 404 (document root is prefixed) |
| Host not checked (HTTP) | `GET /index.html`, `Host: evil.example` | **200** |
| Host + traversal | `..%2f` traversal with `Host: evil.example` | **200, marker served** (DNS-rebinding style request is answered) |
| Another local process | `curl -s --path-as-is -H 'Host: evil.example' http://127.0.0.1:<port>/..%2f...M` | **marker served** |
| Page script (XSS) | `fetch('/..%2f…M')` from the app page (CSP `connect-src 'self'`) | **200, marker served**; the restricted profile does not stop this, because it is a plain HTTP read, not a native call |
| Token after page load | `GET /__neutralino_globals.js` | 200, `NL_TOKEN` **not** the real token (one-time token already taken by the page) |
| Client library after page load | `GET /neutralino.js` | 200, globals prepended, real token **not** included |
| WebSocket Host check | upgrade with `Host: evil.example` and the valid connect token | **400** (refused) |
| WebSocket Origin check | upgrade with `Host: 127.0.0.1:<port>`, `Origin: http://evil.example` | **101** (accepted; Origin is not checked) |
| Token holder with foreign Origin | WS with `Origin: http://evil.example`, real access token: `extensions.getStats` / `os.execCommand` | `ok` / **`NE_RT_NATPRME`** (the profile limits what a token holder can do) |
| Wrong access token | WS request with a same-length wrong token | `NE_RT_INVTOKN` |

## Observations (other modes)

| Probe | Result |
|---|---|
| Browser mode (explicit, never an SDK default), core `Application`, nobody loaded the page (xdg-open stubbed): first `GET /__neutralino_globals.js` | **real token served** to the requester |
| Same, second request | token not served again |
| Bundle mode (`resources.neu` packed by the pinned official `neu`, offline): `..%2f`, `../`, absolute traversal to `M` | 404 for all, marker **not** served. Source: `resources.cpp::__seekFilePos` looks segments up in the archive's JSON file tree, so `..` finds nothing |
| Bundle mode, `GET /a.txt` with `Host: evil.example` | 200 (Host still not checked) |

## Source reading (pinned v6.11.0, `.upstream/core`)

- `server/neuserver.cpp::handleHTTP` prefixes the document root to the raw request target and calls `router::serve`; no Host, Origin or token check.
- `server/router.cpp::serve` URL-decodes the whole path (`helpers::urldecode`) and never normalises it; any path ending in `neutralino.js` gets `settings::getGlobalVars()` (which contains `NL_TOKEN`) prepended; `__neutralino_globals.js` returns the globals.
- `resources.cpp::getFile`: directory mode reads `appPath + path` from the filesystem (traversable); bundle/embedded mode looks the path up in the archive tree (not traversable).
- `handleValidate` (WebSocket only) checks Host and the connect token, not Origin.
- `server` binds 127.0.0.1 except in cloud mode (0.0.0.0).

## Mitigations in place (SDK side, verified)

| Mitigation | Evidence |
|---|---|
| Loopback only, random port (`port: 0`), cloud mode never chosen by the SDK | ADR-016; `tests/unit/test_lifecycle_regressions.py::test_cloud_mode_is_allowed_but_warned` |
| `tokenSecurity: "one-time"` enforced; any other value refused | `test_token_exposing_settings_are_refused`; native: token not re-served after page load (rows above) |
| Window mode by default (the page takes the one-time token at start-up) | `DEFAULTS_IF_UNSET`; browser-mode race demonstrated only when explicitly chosen |
| `profile="restricted"` for UI templates: a token thief or page XSS gets only five routes; `os.execCommand`, `filesystem.*`, `os.getEnv`, `storage.*`, `computer.*`, `clipboard.*`, `os.open` refused | `test_restricted_profile_runs_the_ui_and_refuses_other_native_routes`, `test_adr016_runtime_http_server_window_mode` |
| Per-app staging tree with only renderer + app-owned files; names with `..`/absolute/encoded segments refused; symlinks not staged | `test_path_traversal_against_app_assets_and_staging`, `tests/unit/ui/test_ui_assets.py`, `tests/unit/ui/test_ui_security.py` |
| CSP blocks injected inline scripts and inline handlers (`script-src-elem`, `script-src-attr` violations recorded), untrusted markup sanitised, so data injection does not become script execution | `test_csp_blocks_injected_inline_script_and_token_is_one_time`, `test_untrusted_markup_is_sanitised` |
| No token or payload secrets in logs (redaction fix in this phase) | `test_logs_never_contain_the_token_or_payload_secrets`, `tests/unit/ui/test_ui_security.py::test_rejected_event_reasons_do_not_log_payload_keys_or_values` |
| Bundle mode is not traversable | `test_adr016_bundle_mode_does_not_serve_files_outside_the_bundle` (core SDK `neutralino build --bundle` apps; UI apps run in directory mode) |

Considered and not adopted: removing `'self'` from `connect-src` would block
page `fetch()` traversal but also legitimate `fetch()` of app data assets
(`add_asset`), and same-origin `<link>`/`Worker`/`<script>` loads would still
reach outside files; a path-restricted source (`'self'` cannot carry a path,
and the port is only known after start) would at best allow a prefix such as
`/custom/files/`, under which `..%2f` traversal still starts (not tested). A proxy or a patched
runtime is excluded by ADR-001/ADR-016 without owner approval.

## Remaining impact (not fixed; upstream)

1. While any SDK app runs in directory mode (every `ui.Application` and every
   code-only `Application`), **any local process of any user** that finds the
   loopback port can read every file the app's user can read, with any Host
   header. Port scanning of 127.0.0.1 finds it.
2. **Script that already runs in the page** (an XSS through a trusted custom
   module or `Html(trusted=True)` misuse) can read the same files with
   `fetch()`, whatever the native profile. The profile limits native calls,
   not HTTP reads.
3. In explicitly chosen browser mode, or before the window has loaded the page,
   the first local requester gets the one-time token and with it every route
   the profile allows (restricted: `app.exit`, `app.broadcast`,
   `extensions.dispatch`, `extensions.getStats`, `window.setTitle`, i.e. it can
   stop the app, send events to it and call exposed Python functions).
4. WebSocket connections do not check `Origin`; only the token protects them.

Verdict: accepted risk for a trusted, single-user local environment (owner
decision required before use on shared multi-user machines or with data other
local users must not read). Fixing it needs an upstream change (normalise and
contain the path, check Host on HTTP, bind token delivery to the page) or a
patched runtime, which requires owner approval. Review on the next upstream
release: re-run `tests/ui/test_security_native.py -k adr016`; the probes fail
when the behaviour changes.
