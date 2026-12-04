# ADR-003 Credential bootstrap: exact keys, types and file protection

Status: accepted (2026-12-03)

## Evidence
- Source: `auth/authbasic.cpp` (`__makeAuthInfoPayload`, `exportAuthInfo`), `extensions_loader.cpp` (`__buildExtensionProcessInput`).
- Capture: `contracts/fixtures/native/auth_info.json`, `stdin_bootstrap.json`; `reports/p00-probe-results.json` keys `auth_file`, `stdin_bootstrap`.

## Observed
| | Auth export file | Stdin bootstrap |
|---|---|---|
| Location | `<NL_DATAPATH>/.tmp/auth_info.json`; `NL_DATAPATH` = `--path` value, else the binary's directory (not the cwd), or the system data dir when `dataLocation` is `system` | child stdin, then stdin is closed (EOF) |
| Keys | `nlToken`, `nlConnectToken`, `nlPort` | `nlPort`, `nlToken`, `nlConnectToken`, `nlExtensionId` |
| `nlPort` type | **integer** | **string** |
| Trailing newline | no | no |
| Mode | created with the process umask (observed `0664`); a pre-created `.tmp` with `0700` is left as is | n/a |
| Written | ~50 ms after start, before extensions are spawned; never deleted by the runtime | once per spawn |

`nlConnectToken` equals the part of `nlToken` after the first `.`. The bootstrap child inherits the runtime cwd, gets argv from the shell-split `command`, and no `NL_TOKEN` environment variable.

## Decision
- The credential parser accepts `nlPort` as an integer or a decimal string, 1..65535; requires non-empty `nlToken` and `nlConnectToken`; requires `nlExtensionId` for stdin and takes it from the launch configuration for the auth file. Unknown extra keys are ignored. Bounded input (64 KiB), strict JSON, no trailing garbage.
- For SDK-launched runtimes: a private instance directory (`0700`), `.tmp` pre-created `0700`, and the runtime is started with umask `077`, so the auth file is `0600` and never readable by other users. On Windows the instance directory gets a user-only ACL (code path written, not tested here).
- The SDK reads the file once, then deletes it after connecting (only files inside its own instance directory; the frontend does not use the file).

## Consequences
The doc example in `specs/03` (`nlPort` as number in stdin) is wrong for stdin; tests cover both types.
