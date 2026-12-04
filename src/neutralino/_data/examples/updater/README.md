# Auto-updating app: managed install with NumPy, staged updates and rollback of a broken release

A `neutralino.ui` app installed with the managed installer (its own venv with NumPy, a
compiled wheel) that updates itself from a release server on `127.0.0.1`: version 2.0.0 is
staged and starts as a trial at the next launch, a deliberately broken 3.0.0 is rolled back
to 2.0.0, and the user's data file is never touched. Linux x86_64, CPython 3.12 target.
Synthetic data only; nothing is published anywhere.

| File | Purpose |
| --- | --- |
| `app.py` | the app: version, a NumPy value, the update source, the user's `notes.txt`, "Check for updates", "Restart now"; `--check-and-exit` for scripts |
| `app.toml` | id, version 1.0.0, `[updates]` with a loopback manifest URL, `[package]` requirements |
| `sources/github-public.toml`, `sources/github-private.toml` | the same app updating from GitHub releases of a public repository (`auth = "public"`: anonymous) or a private one (`auth = "private"`: `GH_TOKEN`/`GITHUB_TOKEN` or a logged-in `gh`); copy one over `app.toml` to use it |
| `requirements.txt` | `numpy==2.2.6` pinned by the SHA-256 of its CPython 3.12 manylinux x86_64 wheel |
| `demo.py` | `release VERSION [--broken]`, `publish VERSION`, `serve` (loopback only) |

## Run

Needs: `neutralino-python` installed (the `neutralino` command), the pinned runtime
(`neutralino runtime install`), `python3.12` with `venv`/`ensurepip` on `PATH`, Linux x86_64.

```sh
# 0. once: the NumPy wheel (the only network step; or copy the wheel from any other source)
python3.12 -m pip download --only-binary=:all: --no-deps --dest wheelhouse numpy==2.2.6

# 1. build three managed releases into releases/ (3.0.0 exits at start on purpose)
python demo.py release 1.0.0
python demo.py release 2.0.0
python demo.py release 3.0.0 --broken

# 2. serve releases/site on http://127.0.0.1:8765 (keep it running), publish 1.0.0, install it
python demo.py serve &
python demo.py publish 1.0.0
NEUTRALINO_RELEASE_BASE=http://127.0.0.1:8765 sh releases/site/install.sh --no-desktop

# 3. run it; publish 2.0.0 and click "Check for updates", then "Restart now" (or start it again)
~/.local/bin/org.example.updaterdemo
python demo.py publish 2.0.0
~/.local/bin/org.example.updaterdemo

# 4. publish the broken 3.0.0: 2.0.0 stages it, 3.0.0 exits (status 3), the next start is 2.0.0
python demo.py publish 3.0.0
~/.local/bin/org.example.updaterdemo --check-and-exit
~/.local/bin/org.example.updaterdemo
~/.local/bin/org.example.updaterdemo --check-and-exit

# clean up: uninstall (keeps notes.txt unless --purge), stop the server
python3 ~/.local/share/org.example.updaterdemo/uninstall.py
kill %1
```

`demo.py serve --port 0` picks a free port (printed); then build the releases with
`demo.py release VERSION --url http://127.0.0.1:PORT/manifest.json`.

`python app.py` (with NumPy installed) runs the app from source: it checks the configured
source but stages nothing, because only an installed copy has versions to switch between.

## Expected output

* Step 2 ends with `installed Updater demo 1.0.0`.
* The window is titled `Updater demo 1.0.0` and shows `NumPy 2.2.6 says 3628`,
  `Self-hosted manifest at http://127.0.0.1:8765/manifest.json`, the path and text of
  `notes.txt` (`Synthetic notes, written once by version 1.0.0.`) and, after the check,
  `Version 2.0.0 is ready: it starts at the next launch.`
* `--check-and-exit` prints one line per run; in step 4:

  ```
  updater-demo 2.0.0: confirmed=False check=staged latest=3.0.0 Version 3.0.0 is ready: it starts at the next launch.
  updater-demo: this release is broken on purpose; exiting before the window opens
  updater-demo 2.0.0: confirmed=False check=quarantined latest=3.0.0 Version 3.0.0 failed before and is not offered again.
  ```

* `~/.local/share/org.example.updaterdemo/launcher.log` ends with
  `version 3.0.0 never confirmed a healthy start; rolling back to 2.0.0`; `current.json` says
  `"current": "2.0.0"` and `"quarantined": ["3.0.0"]`; `notes.txt` is unchanged.

## Test

`tests/integration/test_example_updater.py` in the neutralino-python repository runs these
commands from a freshly installed wheel with a private X display and checks the output,
`current.json`, `launcher.log` and `notes.txt`. It also checks both `sources/` files
against a local fake GitHub API (public: anonymous; private: token only).
