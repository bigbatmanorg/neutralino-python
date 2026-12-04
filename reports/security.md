# Security report (linux-x86_64, runtime v6.11.0)

Threat model (specs/08): trusted local app and backend; a page may contain XSS or load external content; other local processes may try to read credentials; archives, configs and payloads may be malicious; handlers may crash or hang. The Neutralino extension API supplies no OS sandbox.

## Verified upstream behaviour (P00 probes and native tests)

| Property | Result | Evidence |
|---|---|---|
| Server bind | 127.0.0.1 only (0.0.0.0 only in cloud mode, which the SDK never selects; an explicit `mode="cloud"` logs a warning) | `server/neuserver.cpp::init`; probes |
| Host header, WebSocket upgrade | non-localhost Host rejected (HTTP 400); not checked in cloud mode | `reports/p00-probe-results.json` `admission.host_header_spoofed`; `server/neuserver.cpp::handleValidate` |
| Host header, HTTP resource server | **not checked** (upstream limitation, ADR-016): HTTP 200 with `Host: evil.example` in window and browser mode | *native* 2026-12-03, pinned v6.11.0 under the test harness (`reports/audit-final.md` SECURITY-2); `server/neuserver.cpp::handleHTTP` |
| HTTP path traversal | **`..%2f` is URL-decoded and not normalised** (upstream limitation, ADR-016): a request read a marker file outside the document root in window and browser mode, so any local process that finds the port can read the app user's files | *native* 2026-12-03 (SECURITY-2); `server/router.cpp::serve` |
| Token over HTTP | **`/__neutralino_globals.js` serves `NL_TOKEN` to the first requester** (upstream limitation, ADR-016). `tokenSecurity: "none"`: served to every requester, always. Browser mode: served to a foreign requester before the user's browser loaded the page. Window mode with `one-time`: not served again after the page loaded. With the served token a foreign-Origin WebSocket called `os.getEnv` successfully | *native* 2026-12-03 (SECURITY-2); `auth/authbasic.cpp`, `server/router.cpp` |
| Origin header | **not checked** by the runtime | `admission.origin_header_foreign` accepted |
| Connect token / extension id | wrong or missing -> HTTP 400 | probes; `test_wrong_connect_token_rejected_by_runtime` |
| Access token | wrong -> `NE_RT_INVTOKN` | probes; `test_wrong_access_token_is_native_error` |
| Permission lists | apply to the Python extension exactly like the page (no privilege separation) | ADR-006; `test_permission_lists_apply_to_python_backend`, `test_filesystem_scope_enforced_for_backend` |
| commandAllowList | **not a shell filter** (upstream limitation, ADR-006). Only the first token is matched; a bare name does not match an absolute path or a case variant. Shell metacharacters are rejected only outside quotes. With `["echo"]`: `echo "$(id -u)"` ran and printed the uid; `echo '$(id -u)'` printed `$(id -u)` literally; unquoted `echo $(id -u)` and `echo ok; echo chained` were refused (`NE_OS_CMDNALW`). An empty list allows every command | *native* 2026-12-03 (`reports/audit-final.md` SECURITY-4); `reports/p00-probe-exit.json` (unquoted forms); `helpers.cpp::tokenizeCommand`, `auth/permission.cpp::hasCommandExecutionAccess` |
| Spawned processes | `os.spawnProcess` and background `os.execCommand` children get their own process group (`setpgid(0,0)`) and are **not stopped when the runtime exits** (upstream limitation): a child spawned through `os.spawn_process` was still alive after `Application.shutdown()` | *native* 2026-12-03 (`reports/audit-final.md` SECURITY-8); `lib/tinyprocess/process_unix.cpp` |
| Malformed frames | no response, connection stays open, logged as NE_SR_UNBPARS | ADR-002 |
| Duplicate extension id | newer socket takes over routing; both can call natives | ADR-004 (SDK uses a random id per instance) |
| Auth export | written with the process umask; never deleted by the runtime | ADR-003 |
| Early `window.*` / `app.exit` in window mode | crash the runtime (SIGSEGV/SIGABRT) | ADR-005, ADR-011, ADR-012 |

## SDK controls and their tests

| Control | Test |
|---|---|
| Instance directory 0700, auth file 0600 (umask 077), deleted after connect; ownership/symlink/freshness checks | `test_auth_file_private_and_parsed`, `test_backend_owned_window_lifecycle`, `supervisor.py::_read_auth` |
| Tokens never in repr/str/logs/errors/argv/env; websockets frame debug logs filtered | `TestCredentials::test_secrets_not_in_repr_or_str`, `test_errors_never_echo_secrets`, `test_token_not_in_repr_or_logs`, `test_doctor_json_never_leaks_secrets` |
| Strict credential parsing (size, JSON, types, port range, token charset) | `tests/unit/test_protocol.py::TestCredentials` |
| Tokens kept out of traceback locals (locals-capturing crash reporters) | `tests/protocol/test_transport.py::test_tokens_absent_from_traceback_locals` |
| `from_auth_file` refuses symlinks, non-regular files, files of another user, other-writable files and group-writable files outside a private directory (`CredentialsError`); it does not delete the file (the runtime's starter removes it) | `tests/protocol/test_lifecycle_bounds.py::test_from_auth_file_refuses_unsafe_files` |
| Request validation before send (JSON-only, depth, size, method names) | `TestEncode`, `test_oversized_request_rejected_before_send` |
| Bounded pending calls, queues, message size; explicit overflow | `test_bounded_outstanding_calls`, `test_oversized_incoming_message_fails_session_explicitly`, `test_overflow_is_explicit_for_handlers`, `test_event_queue_overflow_reported_not_silent` |
| RPC: only registered functions; strict envelope; session/generation/recipient binding; replay cache; hostile names; no stack traces in errors | `test_invalid_fixtures` (28 cases, same verdicts in JS), `test_wrong_session_recipient_and_duplicates_ignored`, `test_handshake_request_result_and_errors` |
| Concurrency caps (BUSY), timeouts, cooperative cancellation | `test_timeout_and_busy`, `test_cancel_async_and_sync_handlers` |
| No eval, no generic native proxy to pages | design (rpc.py has no lookup outside the registry); the API Explorer example uses a narrow allowlisted dispatcher, not part of the SDK |
| Runtime archive/binary SHA-256, unsafe archive rejection, concurrent install lock | `tests/unit/test_runtime_install.py` |
| Only owned processes are signalled, via the held handle; no orphaned SDK-owned runtime after shutdown (the runtime's own process group is empty). This covers runtimes the SDK launched, not processes the app starts through `os.spawn_process`/`exec_command(background=True)` (see limitations) | `test_backend_owned_window_lifecycle` (process group empty), `test_managed_windows_are_independent`, session leak check in `tests/conftest.py` |
| Runtime started with umask 077: files and directories it creates through native APIs are 0600/0700 (documented in `docs/security.md`) | `supervisor.py` (`umask=0o077`) |
| SIGKILL of the owning Python process takes its runtime down on Linux (`PR_SET_PDEATHSIG`, set from a long-lived spawner thread); stale instance roots of dead SDK processes (owner pid + start time in `<root>/.owner`) are swept on the next start; a forked child never stops the parent's runtimes; exiting without `shutdown()` does not hang and stops the runtime | `tests/unit/test_lifecycle_regressions.py::test_sigkilled_owner_takes_its_runtime_down`, `::test_runtime_survives_the_exit_of_the_thread_that_started_it`, `::test_stale_roots_of_dead_owners_are_swept`, `::test_forked_child_does_not_stop_the_parents_runtime`, `::test_exit_without_shutdown_does_not_hang_and_stops_the_runtime` |
| Startup failure cleans up | `test_startup_failures_clean_up` |
| Ctrl-C clean shutdown | `test_sync_application_ctrl_c_shuts_down_cleanly` |
| SDK refuses configs that block its required routes | `test_startup_failures_clean_up`, `tests/unit/test_config.py` |

## Limitations (documented, not mitigated by the SDK)

Upstream limitations of the pinned runtime (the SDK can only document them and choose safe defaults; fixing them needs a runtime change):

- **HTTP server (ADR-016).** No Host check, `..%2f` path traversal, and the access token served by `/__neutralino_globals.js` to the first requester (to every requester with `tokenSecurity: "none"`). Any local process of any user that finds the port can read every file the app's user can read while the app runs, and can obtain the token whenever the page has not taken it first (browser mode before the browser loads the page; `tokenSecurity: "none"` always). SDK position: `tokenSecurity: "one-time"` and window mode by default; the config check refuses every `tokenSecurity` other than `"one-time"` (upstream treats any other value as `"none"`), and cloud mode is allowed only when chosen explicitly and logs a warning about 0.0.0.0; window mode recommended.
- **Origin.** The runtime does not check `Origin`; whoever holds the token can connect from any page. Tokens live in the runtime, the page globals, SDK memory and, as above, the runtime's HTTP responses.
- **commandAllowList is not a shell filter (ADR-006).** First token only; `$(...)` and backticks inside double quotes reach `/bin/sh -c`; an empty list allows everything. `os.exec_command`/`spawn_process` go through the shell by upstream design.
- **Spawned processes outlive the runtime.** `Application.shutdown()` stops the SDK-owned runtime only. Applications must stop their own children (`os.update_spawned_process(id, "exit")`) before shutdown.
- All pages of a runtime and the Python backend share one trust domain; RPC peer ids are not credentials, and backend->page messages are broadcast to every page of that runtime.
- The Python backend cannot hold more native privileges than the page (ADR-006). For that reason the SDK sets no default `nativeAllowList`: an `Application` without a config gives its pages the full native API (ADR-017). The scaffold template sets a minimal list and a CSP, and every example page has a CSP.
- Upstream publishes no signatures; hashes prove integrity against the reviewed release only.
- Windows ACL and junction code paths are not verified on this machine.

## Dependency and licence audit

Runtime dependency: `websockets` 17.4 (BSD-3-Clause, pure-Python fallback available). Dev: pytest, pytest-asyncio, ruff, pyright. No secrets in fixtures (all captures redacted: tokens, ports, pids, paths, user, host); `grep` for the developer's user/host name in `contracts/` and `reports/` is empty. Licences: `LICENSE`, `THIRD_PARTY_NOTICES.md`.
