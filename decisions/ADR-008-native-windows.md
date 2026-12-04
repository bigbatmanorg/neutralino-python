# ADR-008 Window model: separate runtime processes

Status: accepted (2026-12-03)

## Evidence
Client `window.create` (`src/api/window.ts`) builds a command line from `NL_ARGS` (argv[0], `--path=`, `--debug-mode`, `--load-dir-res`) plus `--url` and `--window-*` flags and runs it via `os.execCommand({background:true})`. There is no native `window.create` route. Every `window.*` route acts on the runtime's single `nativeWindow`.

## Decision
- `client.window.create(url, options, argv=...)` reproduces the client transform exactly when given the runtime argv (Application supplies it); the child is a different runtime with different credentials and the parent socket cannot address it.
- SDK-managed windows (`app.windows.create`) launch an additional owned runtime per window through the supervisor, each with its own instance root, credentials, extension id and connection, sharing the parent's resources directory and the same Python RPC registry. Closing a secondary window stops only that runtime.
- A child started with raw `window.create` from a backend-owned instance would share the instance root and overwrite `.tmp/auth_info.json`; the docs warn about this and recommend `app.windows.create`.
- Storage is per instance root (`.storage/`): managed windows do not share `storage.*` data with the main window unless the application shares explicitly (documented).
