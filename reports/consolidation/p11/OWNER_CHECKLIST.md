# Owner smoke checklist (P11.04)

## What this covers

These are the quick checks that only the owner can run, on a real desktop: a window manager, your own session, your eyes.

- **Automated already:** every step below was automated on Linux x86_64 under a private Xvfb. Each check notes where. What it could not cover is your desktop: KDE on X11 or Wayland, real dialogs, tray and notifications, and the look and feel.
- **Status:** every item is **pending owner verification** until you record a result.
- **Recording a result:** add a line under the item with the date, your desktop, and pass/fail plus what you saw.
- **Native desktop routes:** dialogs, tray, print, drag, the window states and the other native routes are in [`docs/manual-checklist.md`](../../../docs/manual-checklist.md). It is generated from `reports/manual-checklist.json`; record results there.

## Artifacts

The files are in `dist/` of the repository, built at commit `2cbe931` (also in [`FINAL.md`](../FINAL.md#artifacts)):

| File | SHA256 |
| --- | --- |
| `neutralino_python-0.1.0rc1-py3-none-any.whl` | `99cddd33acd98ba9fdbe418cae694516cf24ad76de7f999d47f3898e4810b7d9` |
| `neutralino_python-0.1.0rc1.tar.gz` | `b5c2db8bf6b09f325da3d95ffc9c6139532680f5f1ce9496436aa6931330be30` |

Check them with `sha256sum dist/*` before installing.

Nothing was published.

## 1. Install outside the repository (about 2 minutes)

```sh
python3 -m venv /tmp/np-owner && . /tmp/np-owner/bin/activate
pip install ~/projects/neutralino-python-project/neutralino-python/dist/neutralino_python-0.1.0rc1-py3-none-any.whl
neutralino --version
neutralino runtime install
neutralino doctor --smoke
```

Expected results:

- **`--version`:** prints `neutralino-python 0.1.0rc1 (runtime 6.11.0)`.
- **`runtime install`:**
  - downloads the pinned runtime once;
  - prints a sha256 that "matches the pinned release lock".

  With no network, use `--archive <neutralinojs-v6.11.0.zip> --offline` instead.
- **`doctor --smoke`:** `ok: true`. Warnings for node/npm are fine (they are only needed for React/bundling); so are warnings for the dialog helpers if `zenity`/`kdialog` is missing.

Automated: `reports/consolidation/p11/release/` ran the wheel and the sdist offline, with no Node on PATH and a private HOME.

## 2. Explorer (about 3 minutes)

```sh
neutralino explorer
```

1. The component list shows all categories.
2. Pick `Button`, `DataTable` and `DatePicker`; each renders and its props are editable.
3. Switch the color scheme (light/dark) in the header; every component follows.
4. Open the native API part. Filter `os.getEnv`, run it with `HOME`, and check that the result appears.

Expected: no blank panes; clicks respond at once; closing the window ends the command.

Automated: `tests/ui/test_explorer_native.py` and `tests/integration/test_explorer_install.py`.

## 3. Python UI app (about 3 minutes)

```sh
neutralino init /tmp/np-owner-app --template python-ui --name "Owner App"
cd /tmp/np-owner-app && neutralino run
```

1. The window opens with the title "Owner App". The page shows a name field and a Greet button; there is no lasting spinner.
2. Type your name and press Greet: the text changes to "Hello, <name>!".
3. Resize the window, then close it: the command exits with no traceback.

Try one bigger example too:

```sh
neutralino examples export crud /tmp/np-crud && python /tmp/np-crud/app.py
```

Expected: the table scrolls smoothly through 100 000 rows; sorting, filtering and editing a cell (double-click or Enter) work.

Automated: `reports/consolidation/p11/release/` (template screenshots) and `tests/e2e/test_examples.py`.

## 4. Hybrid app (about 3 minutes)

```sh
neutralino init /tmp/np-owner-hybrid --template hybrid --name "Owner Hybrid"
cd /tmp/np-owner-hybrid && neutralino run
```

Expected: the Python widgets and the template's own JavaScript component render on one page, and its button round-trips to Python (see the template's README).

Automated: `tests/ui/test_hybrid_native.py`, plus the P10 clean-room `apps-b/hybridchart`.

## 5. Package and update (about 10 minutes, Linux x86_64)

Portable build:

```sh
cd /tmp/np-owner-app && neutralino build --out /tmp/np-owner-build && /tmp/np-owner-build/run.sh
```

Expected: the same app starts from the build folder, which needs only Python 3.11+.

Managed install with updates and rollback: export the updater example and follow its README step by step.

```sh
neutralino examples export updater /tmp/np-upd
```

It needs `python3.12` with `venv`/`ensurepip`, plus one download of the NumPy wheel.

Expected:

1. 1.0.0 installs and starts.
2. After publishing 2.0.0, "Check for updates" stages it, and "Restart now" runs 2.0.0.
3. The broken 3.0.0 is rolled back to 2.0.0.
4. `notes.txt` keeps your text throughout.

Automated: `tests/e2e/test_updates_e2e.py` and `tests/integration/test_example_updater.py`, plus the P10 clean-room `apps-b/numpyupd`.

## 6. Clean up

```sh
deactivate; rm -rf /tmp/np-owner /tmp/np-owner-app /tmp/np-owner-hybrid /tmp/np-owner-build /tmp/np-crud /tmp/np-upd
~/.local/share/org.example.updaterdemo/uninstall.py --purge   # only if step 5 installed it
```

## Decided

- **UPS-THREAD-001** (decided 2026-12-04: accept the risk, no runtime fork): the pinned runtime
  runs `window.*` calls off the GTK main thread on Linux, so the serial test
  `tests/ui/test_native_examples_native.py::test_window_events_icon_menu_snapshot_states` can lose
  its runtime after a full parallel pass. It now carries a non-strict `xfail` limited to runtime
  loss; any other failure still fails the gate. On your desktop, a menu change or hide/show while
  the app is busy can rarely crash the runtime (the window-state items of
  `docs/manual-checklist.md` exercise these routes).

## Pending owner decisions (not tests)

- **LIC-001** (`blocked`): the PMO third-party notices were not in the input archive. Supply them or confirm the replacement before any public release.
- **LIC-002** (`accepted-risk`): four bundled MIT npm packages ship no licence file; reviewed supplement texts are included. Confirm before a public release.
- **Feature decisions** (`blocked`, see `maintenance/issues.json`):
  - UPD-005: an `app.toml` GitHub API base for GitHub Enterprise;
  - PKG-002: a build exclude list;
  - UI-001: per-row DataTable action visibility, `ui.Window.close()`, `Settings.path`, the unhandled-action warning.

## Release commands (for the owner; not executed)

Only after the checks above, and after LIC-001 and LIC-002 are settled:

```sh
cd ~/projects/neutralino-python-project/neutralino-python
git push origin main
git tag -a v0.1.0rc1 -m "neutralino-python 0.1.0rc1" && git push origin v0.1.0rc1
uv publish --publish-url https://test.pypi.org/legacy/ dist/*   # TestPyPI first
uv publish dist/*                                               # then PyPI
gh release create v0.1.0rc1 dist/* --title "neutralino-python 0.1.0rc1" --notes-file reports/consolidation/FINAL.md
```
