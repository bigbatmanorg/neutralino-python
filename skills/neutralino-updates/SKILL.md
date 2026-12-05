---
name: neutralino-updates
description: Add optional per-application updates with neutralino.updates - app.toml configuration, public or private GitHub releases, staged versions, trial start and automatic rollback - and build and publish releases safely. Use it when an installed app must update itself or when you must produce release assets and test an update flow.
---

# neutralino-updates

Optional and per application: an app without `[updates]` runs no update code. This is not the runtime's
native `updater.*` API (`Application.updater`); `neutralino.updates` installs complete application versions
side by side and switches between them at launch. Linux x86_64 and Windows x64 are tested
with the real runtime; the generated installer is POSIX sh, so on Windows the first install uses the
release's launcher (`docs/updates.md`, Limitations). macOS code paths exist but are untested.

## Decision rules

- Enable updates when the app is installed with a managed installer or the release `install.sh`
  (both write the launcher and pointer the updater needs). A plain `python app.py` run has no install root.
- GitHub public repo or any static host (`provider = "url"`): no credentials. Private repo: the user's own
  `GH_TOKEN`/`GITHUB_TOKEN` or `gh auth token`; never a token in config, args or logs.
- Compiled dependencies: build releases with `--mode managed`; the updater builds each new venv offline
  from the release's wheelhouse.
- Never publish from an agent session without the owner's explicit approval: the CLI only writes local files.

## Commands

```bash
neutralino init myapp --template python-ui --updates github --repo owner/inventory
neutralino release --out ../release                       # portable assets, local files only
neutralino release --out ../release --mode managed        # with wheelhouse and offline installer
neutralino release --out ../release --base-url https://example.org/inventory/ --version 1.3.0
neutralino updates check --config app.toml --json         # manual check
neutralino updates check --app-id org.example.inventory --stage   # installed app: also download and stage
```

Release assets: `<app id>-<version>-<platform>.tar.gz`, `manifest.json`, `install.sh`, `SHA256SUMS`.
Publishing is the owner's step, for example `gh release create v1.3.0 ../release/*` (tag `v<version>` or
`<version>` must equal the manifest's version). `--out` must be outside the project or under its `dist/`.

## App wiring

```python
from pathlib import Path

from neutralino import Application
from neutralino.updates import UpdateManager, load_config, start_background_checks

config = load_config(Path(__file__).with_name("app.toml"))
updates = UpdateManager(config)
app = Application(resources="frontend")


@app.expose()
def page_ready() -> None:  # called by the page once backend and page are really usable
    updates.confirm_healthy()  # ends this version's trial
    start_background_checks(app, updates)


app.run()
```

For a Python UI call `updates.confirm_healthy()` once `await app.wait_for_window()` has returned: it
returns after the page has applied its first tree (past the loading spinner), so a release whose page
never renders is not confirmed and rolls back. `neutralino examples export updater DEST` is a runnable
`neutralino.updates` app (managed install with NumPy, staged update, rollback); it is not the runtime's
native `updater.*` API (a `resources.neu` bundle), which `neutralino.updates` does not use.

## Behaviour to rely on

1. A check finds a strictly newer version (SemVer 2.0.0, no `v` prefix; prereleases only with
   `channel = "prerelease"`; a version that failed its trial is never offered again; no downgrade).
2. `download_and_stage()` downloads into `staging/` (resumes), verifies size and SHA-256, extracts safely,
   checks `release.json` (application id, version, platform) and `boot.py`, moves it to `versions/<v>/`
   and marks it pending (or staged with `activation = "prompt"`). Running files are never replaced.
3. Nothing restarts the app. The next launch activates the pending version as a trial; the new version
   calls `confirm_healthy()` when really ready. A crash or close before that rolls back to the previous
   version at the next launch and quarantines the bad one.
4. Rollback restores files only; application data is never rolled back.
5. Background checks never raise and log at debug level (`silent_on_failure = true`). Manual checks
   (`UpdateManager.check()`, `neutralino updates check`) raise or print typed, actionable errors.

## Pitfalls

- Forgetting `confirm_healthy()`: every update then looks like a failed trial and is rolled back.
- A trial the user closes before the page confirmed counts as failed.
- Integrity is not authenticity: whoever can publish releases in the repository can ship code. No signed
  manifests (accepted risk). Do not call it secure beyond HTTPS plus SHA-256.
- Cross-platform release builds are not supported: build on each platform.
- `http` is accepted only for loopback hosts; https to http redirects are refused.
- A release without a wheelhouse is refused for an install whose running version has a `venv/`.

## References

- [references/config-and-api.md](references/config-and-api.md): `[updates]` keys, `UpdateManager` API, statuses and errors.
- [references/releases-and-install.md](references/releases-and-install.md): release assets, manifest schema, first install, layout, launcher.
- [references/security-rollback.md](references/security-rollback.md): auth, limits, archive rules, trial and rollback, tests that exist.
