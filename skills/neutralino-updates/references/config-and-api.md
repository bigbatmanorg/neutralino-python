# Configuration and API

## `app.toml`

```toml
[app]
id = "org.example.inventory"      # same rule as ui.Application(app_id=)
name = "Inventory"
version = "1.2.0"                  # SemVer 2.0.0
entry = "app.py"

[updates]                          # absent or enabled = false: no update code runs
enabled = true
provider = "github"                # "github", or "url" (self-hosted manifest / loopback tests)
repository = "owner/name"          # github only
# github_url = "https://ghe.example.com"   # github only: GitHub Enterprise host (default https://github.com)
# url = "https://example.org/inventory/manifest.json"   # provider = "url" only
auth = "auto"                      # auto | public | private
channel = "stable"                 # stable | prerelease
check_on_startup = true
check_interval_hours = 24          # 0: no periodic checks (only the startup check, if enabled)
silent_on_failure = true           # background failures logged at debug level only
activation = "next-start"          # next-start | prompt
keep_versions = 2                  # current + previous kept when pruning
```

`neutralino.updates.load_config(path)` returns a frozen `AppConfig` (`.app`, `.updates`, `.package`).
Structure, unknown keys and types are checked by the shared loader; update rules (choices, ranges,
provider/repository/url consistency, URL policy) by `neutralino.updates`. Every failure is a `ConfigError`.

## `UpdateManager`

| API | Behaviour |
|---|---|
| `UpdateManager(config, paths=None)` | `paths`: `InstallPaths`, an `AppPaths`, or the default for `config.app.id` |
| `check() -> UpdateResult` | manual check; raises a typed `UpdateError` (message + `hint`) |
| `check_quietly()` | same, failures returned as `UpdateStatus.ERROR` |
| `download_and_stage(result=None)` | download, verify, extract, stage; `UpdateStatus.STAGED` |
| `pending_restart`, `staged_version` | a staged version starts at the next launch |
| `activate_staged()` | with `activation = "prompt"`, after the user agreed |
| `confirm_healthy()` | end the running version's trial (also module-level `neutralino.updates.confirm_healthy()`) |
| `relaunch(argv=None)` | on explicit user request, after `app.run()` returned: exec the install's `launcher.py`; False if nothing pending; `UpdateError` if not started by the launcher |
| `start_background_checks(app, manager)` | daemon thread; never blocks the loop, never raises, stops with `stop()` or when `app` reaches STOPPED |

`UpdateResult(status, current_version, latest_version=None, manifest=None, asset=None, error=None,
detail="")` (public constructor; `available` and `message` are properties).
`UpdateStatus`: `disabled`, `no-update`, `available`, `staged`, `quarantined`, `error`.

Explicit sources and paths (tests, custom setups): `UpdateManager(config, paths, *, source=, platform=,
running_version=, http=, env=, archive_limits=)`; `InstallPaths(root, cache_dir=None)`;
`UrlSource(url, *, application_id)`; `GitHubSource(repository, *, application_id, auth="auto",
api="https://api.github.com", env=None, gh_candidates=(...))` (`api=` for GitHub Enterprise or a local fake;
`app.toml` has no API key); `find_github_token(*, env=None, hostname="github.com", gh_candidates=(...))`.
To test without real credentials pass `env={"PATH": <dir with a fake gh or none>}` and `gh_candidates=()`.
Full contract: docs `updates.md`, "Sources and test isolation".

Errors (all `UpdateError`): `NoReleaseError`, `NotFoundError`, `GhMissingError`, `UnauthorizedError`,
`RateLimitedError`, `NetworkError`, `UnsafeUrlError`, `InvalidManifestError`, `WrongApplicationError`,
`WrongPlatformError`, `IntegrityError`, `UnsafeArchiveError`, `LockedError`, `ConfigError`.

```python
from neutralino.updates import UpdateManager, UpdateStatus, load_config

manager = UpdateManager(load_config("app.toml"))
result = manager.check_quietly()  # never raises
if result.available:
    print("update", result.latest_version)
elif result.error is not None:
    print("check failed:", result.error)
```

## CLI

`neutralino updates check (--config APP_TOML | --app-id APP_ID) [--stage] [--json]` prints one line:
`version 1.3.0 is available (running 1.2.0)`, `1.2.0 is up to date`, `... is ready and starts at the next launch`,
`... failed to start before and is skipped`, `updates are disabled in app.toml`. `--json`:
`{"status", "current", "latest", "message", "root"}`. Exit 0 for each such outcome; 1 for a failed check
(network, not found, refused credentials, rate limit, checksum, unsafe archive); 4 when credentials are
needed but neither a token nor `gh` exists; 3 for a missing or invalid `app.toml` or an app id that is not
installed. `--stage` downloads and stages but never restarts the running app.
