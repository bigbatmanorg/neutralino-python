# P07.01-P07.03 evidence (templates, CLI discovery, portable and managed packaging)

Environment: Linux 6.12.118+deb13-amd64 x86_64; Debian GNU/Linux 13 (trixie); glibc 2.41; dev interpreter 3.13.5; managed target CPython 3.12 (3.12.16); node v22.23.5; branch p07-packaging.
Date: 2026-12-04T07:51Z.

| Command | Exit | Result |
|---|---|---|
| `uv run pytest -q -p no:cacheprovider tests/unit tests -k "cli or build or template or packag"` | 0 | 164 passed, 1 skipped (NTFS junctions, Windows only) — gate.txt |
| `uv run pytest -v tests/integration/test_packaging_native.py tests/integration/test_tooling_native.py tests/ui/test_hybrid_native.py tests/frontend/test_react_template_widget.py tests/unit/test_cli_wheel.py` | 0 | 12 passed — native.txt |
| `uv run pytest -q tests/unit` | 0 | 1547 passed, 1 skipped (before the final installer hardening; the gate above reran after it) |
| `uv run ruff check .` / `uv run ruff format --check .` | 0 | clean |
| `uv run pyright` | 0 | 0 errors |

What the native tests prove (real pinned runtime, private Xvfb, `unshare -rn`, PATH without node/npm/npx):

* python-ui, hybrid and react templates, unchanged, built with `neutralino build`, started through `run.sh` with the system python3: page renders (title), python-ui greets after typing + click, hybrid plain-JS counter emits events to Python, react widget (prebuilt, shared React/Mantine) updates; no page errors; SDK loaded from the build's vendor/.
* managed: NumPy wheel pinned with its sha256 (network used only at build time, `pip download` for cp312), wrong-ABI wheelhouse (target 3.11) rejected with exit 3, offline `install.sh` (no network namespace interfaces) creates versions/0.1.0/venv via pip --no-index --require-hashes, current.json `{"current": "0.1.0", "previous": null, "pending": null}`, installed launcher runs the app offline whose page shows a NumPy-computed value; NumPy imported from the app venv; uninstall keeps the data file the app wrote, --purge removes it.

Not run here: Windows/macOS (untested, documented in docs/packaging.md).
