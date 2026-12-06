# Application updates (`neutralino.updates`)

Optional, per application. An app that does not configure `[updates]` runs no
update code. This is **not** the native runtime updater
(`Application.updater`, Neutralino's `updater.*` API), which stays unchanged
and separate: `neutralino.updates` installs complete application versions
side by side and switches between them when the app is launched.

Linux x86_64 and Windows x64 are tested. On Windows the update flow (zip
archives, `msvcrt` locks, the launcher waiting for the app) was run end to end
with the real runtime; the generated installer is a POSIX shell script, so a
first install on Windows is done with the release's launcher (see
[Limitations](#limitations)). macOS code paths exist but are **untested**.

## Configuration (`app.toml`)

Structure, unknown keys and value types are checked by one shared loader
(also used by `neutralino init` and the managed packager; from Python,
`neutralino.updates.load_config(path)`); `neutralino.updates` adds the update rules
(choices, ranges, provider/repository/url consistency, URL policy, relative
paths). Every failure is a `ConfigError`.

```toml
[app]
id = "org.example.inventory"      # same rule as ui.Application(app_id=)
name = "Inventory"
version = "1.2.0"                  # SemVer 2.0.0
entry = "app.py"                   # relative to the project root

[updates]                          # optional; absent or enabled = false: no update code runs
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

`neutralino.updates.load_config(path)` returns a frozen `AppConfig`
(`.app`, `.updates`, `.package`).

## Using it in an app

```python
from pathlib import Path
from neutralino import Application
from neutralino.updates import UpdateManager, load_config, start_background_checks

config = load_config(Path(__file__).with_name("app.toml"))
updates = UpdateManager(config)
app = Application(resources="frontend")


@app.expose()
def page_ready() -> None:  # called by the page once it is usable
    updates.confirm_healthy()  # ends this version's trial (see below)
    start_background_checks(app, updates)


app.run()
```

| API | Behaviour |
| --- | --- |
| `UpdateManager(config, paths=None)` | `paths`: `InstallPaths`, an `AppPaths`, or default `InstallPaths.for_app(config.app.id)` |
| `check() -> UpdateResult` | manual check; raises a typed `UpdateError` on failure (message + `hint`) |
| `check_quietly()` | same, failures returned as `UpdateStatus.ERROR` |
| `download_and_stage(result=None)` | download, verify, extract, stage; `UpdateStatus.STAGED` |
| `pending_restart` / `staged_version` | a staged version starts at the next launch |
| `activate_staged()` | `activation = "prompt"`: after the user agreed |
| `confirm_healthy()` | end the running version's trial (also `neutralino.updates.confirm_healthy()`) |
| `relaunch(argv=None)` | on the user's explicit request, after `app.run()` returned: exec the install's `launcher.py`, which starts the pending version as a trial; False if nothing is pending; `UpdateError` if not started by the launcher |
| `start_background_checks(app, manager)` | daemon thread; never blocks the event loop, never raises, stops with `stop()` or when `app` (core or `ui.Application`) reaches `STOPPED` |

In a `ui` app, confirm after the page has rendered: `await
app.wait_for_window()` (or the blocking `app.wait_for_window()`) returns
once the page has committed and rendered its first tree, past the loading
spinner, so a
release whose page never renders is not confirmed and rolls back. The
packaged example `neutralino examples export updater DEST` does this.

`UpdateResult(status, current_version, latest_version=None, manifest=None,
asset=None, error=None, detail="")` is what `check()`/`check_quietly()`
return; `.available` is `status == "available"` and `.message` is a
one-line text for the user. Building one yourself (as the example does to
report an error) is supported.

`UpdateStatus`: `disabled`, `no-update`, `available`, `staged`,
`quarantined`, `error`. Errors: `NoReleaseError`, `NotFoundError`,
`GhMissingError`, `UnauthorizedError`, `RateLimitedError`, `NetworkError`,
`UnsafeUrlError`, `InvalidManifestError`, `WrongApplicationError`,
`WrongPlatformError`, `IntegrityError`, `UnsafeArchiveError`, `LockedError`,
`ConfigError` (all `UpdateError`).

### Sources and test isolation (Python API)

`UpdateManager(config, paths=None, *, source=None, platform=None,
running_version=None, http=None, env=None, archive_limits=None)`: by
default the source comes from `[updates]` and the paths from the app id.
Tests and custom setups pass them explicitly:

* `InstallPaths(root, cache_dir=None)`: the install folder (`versions/`,
  `current.json`, ...) and the update cache; `InstallPaths.for_app(app_id)`
  is the default.
* `UrlSource(url, *, application_id)`: a self-hosted `manifest.json`
  (plain `http` only on loopback).
* `GitHubSource(repository, *, application_id, auth="auto",
  api="https://api.github.com", env=None, gh_timeout=10.0,
  gh_candidates=(...))`: the GitHub REST API. It calls `GET
  /repos/{repo}/releases/latest` (with `auth = "auto"` an anonymous
  `GET /repos/{repo}` after a 404), then fetches `manifest.json` and the
  archive through each asset's API `url` with `Accept:
  application/octet-stream`, following the redirect to the storage host
  without the token. `api=` points it at GitHub Enterprise or a local fake;
  `app.toml` has no key for this, so the CLI and `install.sh` always use
  `api.github.com`.
* `find_github_token(*, env=None, hostname="github.com", timeout=10.0,
  gh_candidates=(...))`: the credential lookup described under
  [Security policy](#security-policy).
* `running_version=` overrides the version read from the install pointer.

To test the private flow without your real credentials, pass an `env`
whose `PATH` holds only a fake `gh` (or no `gh`) and `gh_candidates=()`:
an explicit `env` is the whole environment, and `gh` is looked up on its
`PATH`, then in `gh_candidates`.

Version rules: strict SemVer 2.0.0 (no `v` prefix, no leading zeros);
precedence per semver.org (build metadata ignored); only strictly newer
versions are offered (no downgrade); prereleases only with
`channel = "prerelease"`; a version that failed its trial is never offered
again.

## Releases

`neutralino.updates.release.build_release(project_dir, out_dir, platform=None, version=None, *, base_url=None, runtime_path=None, vendor=(), mode="portable", requirements=None, wheelhouse=None, python_version=None, platforms=None)`
(also `neutralino release --out DIR`, see [cli.md](cli.md), or
`python -m neutralino.updates.release PROJECT --out DIR`) builds locally,
never publishes:

| File | Content |
| --- | --- |
| `<app id>-<version>-<platform>.tar.gz` (`.zip` on Windows) | the portable `neutralino build` (frontend, backend, `vendor/` with neutralino + websockets + `--vendor` distributions, pinned runtime, `boot.py`), `release.json`, `app/app.toml` with the release version |
| `manifest.json` | schema below |
| `install.sh` | first-time installer for Linux, generated from the app's own `app.toml` (the template has no hardcoded identity) |
| `SHA256SUMS` | of the three files above |

`mode="managed"` (`neutralino release --mode managed`) builds the archive
with `neutralino build --mode managed` instead: it also holds the wheelhouse,
`requirements.lock.txt` and the offline `install.sh`/`install.py`
([packaging.md](packaging.md)), and `release.json` says `"mode": "managed"`.
Its version is `[app] version` of `app.toml` (a different `version` is
refused). Use it for apps installed with the managed installer and for any
app with compiled dependencies:

* the updater, after verifying and extracting such an archive, creates
  `venv/` in the new version with a CPython of the build's target version
  (the running interpreter, its base, or `pythonX.Y` on `PATH`, each probed
  for `venv`/`ensurepip`) and runs `pip install --no-index --find-links
  wheelhouse --require-hashes --only-binary=:all: -r requirements.lock.txt`
  with `PIP_*`/`PYTHON*` cleared: no network, every wheel hash-checked. Only
  then is the version moved to `versions/` and marked pending; any failure
  (no interpreter, hash mismatch) is an `UpdateError` with a hint and stages
  nothing. The wheelhouse is removed afterwards;
* a release without a wheelhouse is refused (`InvalidManifestError`) for an
  install whose running version has a `venv/`;
* the first-time `install.sh` hands a managed archive, after its checksum
  checks, to the bundled offline installer.

Archives are reproducible (sorted members, uid/gid 0, mtime 0, gzip mtime 0).
The build manifest's `built_at` is the newest app source file's modification
time in UTC, so two builds of the same sources match byte for byte;
`SOURCE_DATE_EPOCH` overrides it. Only the
build machine's platform can be built (the archive ships that machine's
pinned runtime).

Publishing is the owner's step, e.g. `gh release create v1.2.0 out/*` (tag
`v<version>` or `<version>`; it must equal the manifest's version).

### Manifest (`schema_version` 1)

```json
{
  "schema_version": 1,
  "applicationId": "org.example.inventory",
  "version": "1.2.0",
  "assets": {
    "linux-x86_64": {"name": "org.example.inventory-1.2.0-linux-x86_64.tar.gz",
                      "url": "org.example.inventory-1.2.0-linux-x86_64.tar.gz",
                      "sha256": "<64 lowercase hex>", "size": 123456}
  }
}
```

Platforms: `linux-x86_64`, `windows-x86_64`, `macos-arm64`, `macos-x86_64`.
`url` may be relative to the manifest. The legacy `update.json` format
(no `schema_version`, `linux_x64`) is still read.

### First install

```sh
# public repository or any static host
curl -fsSLO https://github.com/OWNER/REPO/releases/latest/download/install.sh && sh install.sh
# private repository (GitHub CLI logged in with an account that can read it)
gh release download -R OWNER/REPO -p install.sh -O - | sh
```

The installer tries the public download first and falls back to `gh release
download` when that fails and `gh` is logged in; it verifies the manifest's
application id and the archive against both `manifest.json` and
`SHA256SUMS`, unpacks with `tarfile`'s `data` filter (links and devices
refused) into its own `staging/<version>.install.*` folder, and hands the
rest to the release's launcher (`_layout.py --install`): under `.launch.lock`
and `install.lock`, both taken without waiting, it moves the build into
`versions/` (a complete version already there is kept; an incomplete one is
replaced by renames), records the version and writes `launcher.py`,
`~/.local/bin/<app id>` and a `.desktop` entry. `NEUTRALINO_RELEASE_BASE=URL`
installs from another location; `sh install.sh --uninstall` runs the
installed `launcher.py --uninstall`, which removes only the managed names (see
Install layout) and keeps data, settings and logs. Both refuse (exit 1, nothing
changed) while the app runs or while another install or update holds
`install.lock`, and neither overwrites nor removes a command or menu entry
that lacks the installers' marker (`# neutralino-python managed launcher`,
`X-Neutralino-Python-App=<app id>`); links are never followed or removed.

## Install layout

The per-app data directory (`AppPaths(app_id).location("data")`, XDG on
Linux) is the install root. It is the same layout the managed installer
(`neutralino build --mode managed`, P07.03) writes: `versions/<v>/`,
`current.json` (`{"current", "previous", "pending"}`, extra keys added by the
updater) and `install.lock`. The updater only ever touches the names below;
everything else in the directory is the application's own data.

```
~/.local/share/<app id>/
  current.json             pointer: current, previous, pending (+ staged, trial, quarantined, schema)
  current.json.bak         the pointer before its last change
  versions/<semver>/       complete builds (boot.py, app/, vendor/, runtime/, venv/?)
  staging/                 downloads (<sha256>.tar.gz.part, resumable) and extraction
  quarantine/<semver>/     the most recent version whose trial failed
  launcher.py              the launcher (copy of neutralino/updates/_layout.py)
  launcher.log             launcher decisions (no secrets)
  install.lock             held briefly to change the pointer or versions/ (shared with the managed installer)
  .launch.lock             held by the running app: one copy at a time
  <anything else>          the application's data: never touched by updates
~/.cache/<app id>/updates/http-cache.json    ETags and rate-limit backoff
```

A pointer without `schema` (as older managed installers wrote it) is read as
schema 1. Both installers (the release `install.sh` and the managed
`install.sh`/`install.py`) write `launcher.py` and a `~/.local/bin/<app id>`
command that runs it, so pending/trial/rollback apply to every install. Both
uninstallers (`install.sh --uninstall`, `uninstall.py`) remove exactly the
managed names (the names listed above plus the managed installer's
`install.json`, `uninstall.py` and `install.lock`) and keep everything
else.

The launcher (`python3 -I launcher.py --app-dir ROOT -- ARGS` or
`python -m neutralino.updates.launcher`) takes the launch lock (a second
launch exits 0 with "already running"), resolves the pointer under the
update lock, then execs `versions/<v>/venv/bin/python` (when a managed venv
exists, P07.03) or its own interpreter with `-I versions/<v>/boot.py`,
exporting `NEUTRALINO_UPDATE_ROOT` and `NEUTRALINO_UPDATE_VERSION`. The
exec'd app inherits the launch lock.

Pointer writes are temp file + fsync + rename + directory fsync; a torn or
corrupt pointer is replaced by the backup, else rebuilt from the newest
usable version in `versions/`. A version is usable when its `boot.py` exists
and, if it has a `venv/`, the venv's interpreter exists (a failed dependency
install makes it unusable).

## Staging, trial and rollback

1. A check finds a newer version. `download_and_stage` downloads into
   `staging/` (a separate download lock prevents two downloads; an
   interrupted download resumes with an HTTP Range request, or restarts if
   the server does not support ranges), verifies size and SHA-256, extracts
   safely, checks `release.json` (application id, version, platform) and
   `boot.py`, moves it to `versions/<v>/` and sets `pending` (or `staged` for
   `activation = "prompt"`). Running files are never replaced; nothing
   restarts the app.
2. The next launch activates `pending`: `previous = current`, `current =
   trial = <v>`.
3. The new version calls `confirm_healthy()` once its backend and page are
   really ready (in a `ui` app: after `wait_for_window()`): the trial ends, old versions are pruned (current, previous
   if `keep_versions >= 2`, pending/staged, and newer extras up to
   `keep_versions`), and `launcher.py` is refreshed from the running version.
4. If the app crashes, exits or is closed before confirming, the next launch
   finds `trial == current`: it switches back to `previous`, moves the failed
   version to `quarantine/` and never activates or stages it again. With no
   usable previous version it keeps the current one.

Rollback restores application **files** only. Application data is never
rolled back: data migrations must stay compatible with the previous version
or back up their data themselves.

## Security policy

* **Integrity, not authenticity (accepted risk).** Each release asset is
  checked against the SHA-256 and size in a manifest fetched over HTTPS from
  the configured repository or URL. There is no signature verification (no
  crypto dependency, no custom crypto): whoever can publish releases in the
  repository (or serve the manifest URL) can ship code. Owners who need more
  must sign out of band. Recorded in the maintenance risk register.
* HTTPS only; plain `http` is accepted for loopback hosts only (tests,
  same-machine manifests), checked on every redirect hop; https -> http
  redirects are refused; at most 5 redirects; 15 s timeouts; bounded
  responses (API 4 MiB, manifest 256 KiB, asset size from the manifest, at
  most 1 GiB).
* Archives: relative names only, no `..`, absolute paths, backslashes or
  control characters, regular files and directories only (links, devices,
  FIFOs refused), no duplicates (also case-insensitive), at most 50 000
  members, 2 GiB expanded, ratio 200:1; files written by the updater with
  modes 0644/0755, byte counts enforced while streaming.
* GitHub authentication (`auth`):
  * `public`: anonymous API only.
  * `auto` (default): anonymous first; if refused (404/401/403 without a rate
    limit), the user's own credentials.
  * `private`: credentials directly.

  Credentials come from `GH_TOKEN` / `GITHUB_TOKEN`, else `gh auth token
  --hostname github.com` (10 s timeout, `GH_PROMPT_DISABLED=1`, the token
  read from stdout). The token is sent only to the configured API origin
  (`https://api.github.com`; with `github_url` set, `<github_url>/api/v3`, the
  GitHub Enterprise Server layout; the Python API's `GitHubSource(api=...)` can
  name any other) as `Authorization: Bearer`. For another API address `gh` is
  asked for that address's host, never for `github.com`, so a test or
  enterprise API never receives the user's github.com token; a `GH_TOKEN` you
  set yourself is sent to whichever API you configured. An explicit `env=`
  mapping is the whole environment: without `PATH` in it no `gh` is found
  except through `gh_candidates`. The token is never sent to the storage
  host GitHub redirects asset downloads to, never in a URL, never in the
  arguments of a process, never logged, and never written to disk (the cache
  holds public metadata and ETags; for a private repository that includes the
  release JSON, in the user's 0700 cache directory). No other token sources
  are searched.
* Rate limits: a 403/429 with `X-RateLimit-Remaining: 0` (or `Retry-After`)
  pauses checks until the reset time, persisted in the cache file; ETags make
  repeated checks conditional.
* Background checks are silent on failure (`debug` log, `warning` if
  `silent_on_failure = false`); messages contain error types and hosts, not
  credentials.

## Limitations

* Linux x86_64 is tested end to end (real runtime, real installer, real
  launcher). Windows x64 (zip, `msvcrt` locking, no `exec`: the launcher waits
  for the app) is tested from the first install onwards with the real runtime
  and launcher (`reports/windows-desktop/update_flow.py`), but the generated
  installer (`install.sh`) is a POSIX shell script. On Windows, install the
  first version by creating the install directory, unpacking
  `<app id>-<version>-windows-x86_64.zip` into `<install dir>\staging\<version>`
  (the launcher moves that folder into `versions\`, so it must be on the same
  drive), and running
  `python -I <install dir>\staging\<version>\vendor\neutralino\updates\_layout.py --app-dir <install dir> --install <version> --from <install dir>\staging\<version>`;
  start the app with `python -I <install dir>\launcher.py --app-dir <install dir>`.
  macOS is implemented but untested.
* No signed manifests (see the accepted risk above).
* Cross-platform release builds are not supported: build on each platform.
* A trial that the user closes before the page confirmed counts as failed
  (rolled back at the next launch).
* Restart policy: nothing restarts the app on its own. A staged version
  starts at the next launch; an app may offer "restart now" and call
  `UpdateManager.relaunch()` after `app.run()` returned (POSIX `exec`; the
  restarted launcher takes over the inherited launch lock).
* Manual checks (`neutralino updates check`, `UpdateManager.check()`) raise
  or print typed, actionable errors; background checks never raise and log
  at debug level (`silent_on_failure = true`).
* A remote private-repository smoke against github.com is not part of the
  automated tests (it needs owner-authorized credentials and a fixture
  repository); the private flow is tested against a local fake API and a fake
  `gh`.
