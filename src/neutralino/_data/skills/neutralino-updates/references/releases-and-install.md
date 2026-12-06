# Releases and install layout

## Building a release (local, never publishes)

```text
neutralino release --out ../release [--project DIR] [--version X.Y.Z] [--base-url URL] [--mode managed]
```

Equivalent API: `neutralino.updates.release.build_release(project_dir, out_dir, platform=None, version=None,
*, base_url=None, vendor=(), mode="portable", requirements=None, wheelhouse=None, python_version=None)`.

| File | Content |
|---|---|
| `<app id>-<version>-<platform>.tar.gz` (`.zip` on Windows) | the portable build: frontend, backend, `vendor/`, pinned runtime, `boot.py`, `release.json`, `app/app.toml` with the release version |
| `manifest.json` | schema below |
| `install.sh` | first-time installer for Linux, generated from the app's own `app.toml` |
| `SHA256SUMS` | of the three files above |

- `--version` defaults to `[app] version`; managed mode refuses a different one (exit 3).
- Only the build machine's platform can be built (the archive ships its pinned runtime).
- `--base-url` makes asset URLs absolute (https, or http for loopback).
- `--mode managed` adds the wheelhouse, `requirements.lock.txt` and the offline installer; the updater builds
  each new version's venv from it with no network and every wheel hash-checked, and removes the wheelhouse
  afterwards. A failure stages nothing.
- Archives are reproducible (sorted members, uid/gid 0, mtime 0); `built_at` is the newest app source's mtime
  (UTC), so rebuilding the same sources gives the same bytes; `SOURCE_DATE_EPOCH` overrides it.
- Publishing is the owner's step, e.g. `gh release create v1.2.0 out/*`.

## Manifest (`schema_version` 1)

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

Platforms: `linux-x86_64`, `windows-x86_64`, `macos-arm64`, `macos-x86_64`. `url` may be relative to the
manifest. The historical `update.json` without `schema_version` is still read.

## First install

```bash
curl -fsSLO https://github.com/OWNER/REPO/releases/latest/download/install.sh && sh install.sh
gh release download -R OWNER/REPO -p install.sh -O - | sh      # private repository, gh logged in
```

The installer tries the public download first, falls back to `gh release download`, verifies the manifest's
application id and the archive against `manifest.json` and `SHA256SUMS`, unpacks with `tarfile`'s `data`
filter, records the version and writes `~/.local/bin/<app id>` and a `.desktop` entry.
`NEUTRALINO_RELEASE_BASE=URL` installs from another location. `sh install.sh --uninstall` removes only the
managed names, the command and the menu entry.

## Install layout (`~/.local/share/<app id>/`)

```
current.json        pointer: current, previous, pending (+ staged, trial, quarantined, schema)
current.json.bak    pointer before its last change
versions/<semver>/  complete builds (boot.py, app/, vendor/, runtime/, venv/?)
staging/            downloads (<sha256>.tar.gz.part, resumable) and extraction
quarantine/<semver>/ the most recent version whose trial failed
launcher.py, launcher.log, install.lock, .launch.lock
<anything else>     the application's data: never touched
~/.cache/<app id>/updates/http-cache.json    ETags and rate-limit backoff
```

The launcher (`python3 -I launcher.py --app-dir ROOT -- ARGS` or `python -m neutralino.updates.launcher`) takes
the launch lock (a second launch exits 0 with "already running"), resolves the pointer under the update lock
and execs `versions/<v>/venv/bin/python` (managed) or its own interpreter with `-I versions/<v>/boot.py`,
exporting `NEUTRALINO_UPDATE_ROOT` and `NEUTRALINO_UPDATE_VERSION`. Pointer writes are temp file + fsync +
rename + directory fsync; a torn pointer is replaced by the backup, else rebuilt from the newest usable
version (one with a `boot.py` and, if it has a `venv/`, its interpreter).
