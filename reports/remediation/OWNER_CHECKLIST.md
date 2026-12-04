# Owner checklist (remediation R1)

This replaces [`../consolidation/p11/OWNER_CHECKLIST.md`](../consolidation/p11/OWNER_CHECKLIST.md),
which lists older artifacts.

Everything below was automated on Linux x86_64 under a private Xvfb (see [`README.md`](README.md)).
What only you can check is your own desktop. Record each result under its item: the date, your
desktop, pass or fail, and what you saw.

## 0. Check the artifacts

The artifacts are in `dist/` (gitignored), built from a clean clone of `2a3f64d`:

```sh
cd ~/projects/neutralino-python-project/neutralino-python/dist && sha256sum -c SHA256SUMS
```

Expected:

```
neutralino_python-0.1.0rc1-py3-none-any.whl: OK   (eab53177…2dad46)
neutralino_python-0.1.0rc1.tar.gz: OK             (4f8702b5…d948fd)
```

To rebuild them yourself, run `uv run --no-project python tools/build_dist.py` from a fresh clone.
It needs `uv` and the Node version in `.nvmrc`.

## 1. Install outside the repository (2 min)

```sh
python3 -m venv /tmp/np-owner && . /tmp/np-owner/bin/activate
pip install ~/projects/neutralino-python-project/neutralino-python/dist/neutralino_python-0.1.0rc1.tar.gz
neutralino --version && neutralino runtime install && neutralino doctor --smoke
```

This installs the sdist; installing the wheel instead should work the same way.

Expected:
- `--version` prints `neutralino-python 0.1.0rc1 (runtime 6.11.0)`.
- Installing the sdist does not need Node.
- `doctor --smoke` reports `ok: true`.

## 2. Explorer (5 min)

Run `neutralino explorer`, then:

1. Open **Core components → Switch**. In **Edit properties**:
   - toggle a boolean;
   - pick another `label_position`;
   - type invalid JSON into a JSON field.

   Expected: the preview follows each valid change; invalid JSON shows an error and the preview keeps its last value. **Reset** restores the example.
2. **Source tabs:**
   - `preview.py` shows your edits.
   - `Example.jsx` shows React and Mantine code for a custom frontend.
   - A native API entry (for example `os.getEnv`) shows `frontend.js` with the `Neutralino.*` call.
3. **RPC log** (header button):
   - Calls appear newest first and are at most 200.
   - Secret-looking keys show as `[redacted]`.
   - **Clear** empties the list.
4. **Standalone example:**
   - Export to an empty folder: `app.py` is written there, and a second export refuses to overwrite it.
   - **Run** opens the example in its own window; **Stop** ends it.
5. Switch light and dark mode; closing the window ends the command.

## 3. Python UI, hybrid, packaging (5 min)

```sh
neutralino init /tmp/np-app --template python-ui --name "Owner App" && (cd /tmp/np-app && neutralino run)
neutralino init /tmp/np-hyb --template hybrid --name "Owner Hybrid" && (cd /tmp/np-hyb && neutralino run)
cd /tmp/np-app && neutralino build --out /tmp/np-build && /tmp/np-build/run.sh
```

Expected:
- **Python UI:** Greet answers "Hello, <name>!".
- **Hybrid:** the JavaScript counter round-trips to Python.
- **Portable build:** it starts.

New in R1: add `exclude = ["README.md"]` under `[package]` in `/tmp/np-app/app.toml` and build
again. `README.md` is then missing from the build, and `manifest.json` lists it under `excluded`.

## 4. Updates and rollback (10 min)

```sh
neutralino examples export updater /tmp/np-upd
```

Follow its README. It needs `python3.12` with `venv`, plus one download of the NumPy wheel.

Expected:
1. 1.0.0 installs and starts.
2. After you publish 2.0.0, it updates to 2.0.0.
3. The broken 3.0.0 is rolled back to 2.0.0.
4. `notes.txt` keeps your text throughout.
5. Running `install.sh` again while the app is open is refused ("the application is running").

## 5. Native desktop routes

Run [`docs/manual-checklist.md`](../../docs/manual-checklist.md) (PLAT-001): dialogs, tray, print,
drag and window states. It is generated from `reports/manual-checklist.json`; record your results
there.

## 6. Clean up

```sh
deactivate; rm -rf /tmp/np-owner /tmp/np-app /tmp/np-hyb /tmp/np-build /tmp/np-upd
~/.local/share/org.example.updaterdemo/uninstall.py --purge   # only if step 4 installed it
```

## Decisions settled

- **LIC-001:** settled by your decision of 2026-12-04. PMO-derived material ships under MIT, and the PMO references are removed.
- **LIC-002:** fixed. The supplied licence texts are copies of the upstream LICENSE files.

## Publishing (PyPI only, trusted publishing; not run)

TestPyPI is not used (owner decision 2026-12-04).

One-time setup:
- on pypi.org, add the pending publisher: project `neutralino-python`, owner `bigbatmanorg`, repository `neutralino-python`, workflow `release.yml`, environment `pypi`;
- on GitHub, create the environment `pypi`.

Then push the version tag; the workflow builds, checks and uploads:

```sh
cd ~/projects/neutralino-python-project/neutralino-python
git tag -a v0.1.0rc1 -m "neutralino-python 0.1.0rc1" && git push origin v0.1.0rc1
gh release create v0.1.0rc1 dist/*.whl dist/*.tar.gz dist/SHA256SUMS --title "neutralino-python 0.1.0rc1" --notes-file reports/remediation/README.md
```

The workflow rebuilds the artifacts on GitHub; those are the files PyPI receives. A version can be
uploaded only once: a failed or wrong upload needs a new version number.
