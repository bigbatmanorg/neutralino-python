# Spec 23 M0: uv export markers and vendored copies

Date: 2026-12-05. uv 0.13.10, Linux x86_64. neutralino-python 0.1.0 from PyPI (no path
dependency). Fixtures: `tests/fixtures/uv_export/`. Scratch: `<scratch>/m0-uv/`.

## What ran

```sh
uv init --package --name m0-<t> <t>     # t = python-ui, hybrid, react; uv wrote requires-python >=3.14
uv add "neutralino-python==0.1.0"       # template requirements.txt lists nothing (comments only)
uv lock
uv export --format requirements-txt --no-dev --no-emit-project [--no-hashes]  # <t>-export.txt
uv pip compile pyproject.toml --generate-hashes --python-platform <p> --python-version 3.11
```

Extra probes (not templates, `requires-python >=3.11`): neutralino-python only
(`python-ui-py311-export.txt`); "common" + requests httpx numpy pydantic rich click tqdm
keyring psutil pillow matplotlib pandas; "wide" + ipython uvloop aiohttp pywebview watchdog
sqlalchemy scipy torch (`probe-*-export-nohashes.txt`, saved without hashes to stay small).
The three template projects give the same export apart from the `# via m0-<t>` comment.

## 1. Marker inventory: Verified

Template exports (all three): one marker line, `tzdata==2026.6 ; sys_platform == 'win32'`.

Probe exports: 14 distinct expressions on 57 lines. Most complex ones:
`(platform_machine == 'aarch64' or platform_machine == 'x86_64') and sys_platform == 'linux'`,
`implementation_name != 'PyPy' and platform_python_implementation != 'PyPy' and sys_platform == 'linux'`,
`sys_platform != 'android' and sys_platform != 'cygwin' and sys_platform != 'emscripten'`.
`uv.lock` also holds `sys_platform == 'emscripten' or sys_platform == 'win32'`.

| Variable | Operators seen | Values seen |
| --- | --- | --- |
| `sys_platform` | `==`, `!=` | linux, win32, darwin, openbsd6, emscripten, android, cygwin |
| `python_full_version` | `<`, `>=` | 3.12, 3.15, 3.16 (3.13 in uv.lock) |
| `platform_machine` | `==` | aarch64, x86_64 |
| `implementation_name` | `!=` | PyPy (sic, capitalised) |
| `platform_python_implementation` | `!=` | PyPy |

Grammar seen: `and`, `or`, parentheses, single-quoted strings, variable on the left.
Not seen: `python_version`, `platform_system`, `os_name`, `extra`, `platform_release`,
`platform_version`, `in`/`not in`, `~=`, `===`, `<=`, `>`, string on the left.

uv rewrites source markers: tqdm's wheel METADATA says `colorama; platform_system == "Windows"`;
`uv.lock` and the export say `colorama==0.4.6 ; sys_platform == 'win32'`.

Forked resolutions: the same package appears twice with opposite markers
(`numpy==2.4.6 ; python_full_version < '3.12'` and `numpy==2.5.5 ; python_full_version >= '3.12'`;
also contourpy, networkx). Stripping markers is therefore wrong: the evaluator must drop
false lines before the duplicate check.

`uv export` has no target option: no `--python-platform`, no `--python-version`, only
`-p/--python` (resolution interpreter). `--format`: `requirements.txt`, `pylock.toml`,
`cyclonedx1.5`. `uv pip compile --python-platform` accepts `linux`/`windows`/`macos`, triples
(`x86_64-unknown-linux-gnu`, `x86_64-pc-windows-msvc`, `aarch64-apple-darwin`, ...) and `*-manylinux_2_NN`.

## 2. Per-target pass: Verified

| Target | Packages | Hashes |
| --- | --- | --- |
| x86_64-unknown-linux-gnu | neutralino-python, websockets | 156 |
| aarch64-apple-darwin | neutralino-python, websockets | 156 |
| x86_64-pc-windows-msvc | neutralino-python, **tzdata**, websockets | 158 |

Linux and macOS outputs are identical apart from the header line; Windows adds tzdata.
No compile output has markers; all pass `parse_requirements` unchanged.
Surprise: hash coverage depends on `requires-python`. uv init wrote `>=3.14`, so `uv.lock`
keeps only cp314-and-later websockets wheels plus `py3-none-any` (86 hashes in the export);
with `>=3.11` the export has 158 and its websockets hashes equal the compile output's.
`uv pip compile --python-version 3.11` on the `>=3.14` project gave no warning.

## 3. Vendored-copy conflict: Verified

Code: `parse_requirements` and `select_wheels` have no rule for `neutralino-python` or
`websockets`; they are ordinary requirements. `devtools._vendor_packages` always copies
the builder's installed `neutralino` and `websockets` into `vendor/`. Managed runs start
`venv/bin/python -I boot.py`, and `boot.py` puts `vendor/` first on `sys.path`.

`parse_requirements` on the saved files (probe script `<scratch>/m0-uv/scripts/parse_probe.py`):

| Input | Result |
| --- | --- |
| template export, raw | refused: "environment markers are not supported" (tzdata line) |
| template export, markers evaluated (`packaging`, probe only) | Linux: neutralino-python, websockets; Windows: + tzdata |
| probe exports, markers stripped | refused: "contourpy is listed twice" / "networkx is listed twice" |
| probe exports evaluated (Linux, Windows); every compile output | accepted |

Real experiment (network: PyPI only): `neutralino init --template python-ui`, requirements =
the template export with the tzdata block removed, `neutralino build --mode managed
--python-version 3.13` (rc 0, "591 files, 2 wheels"), then `install.sh --no-desktop` with
uv's CPython 3.13 and HOME/XDG_* in scratch (rc 0; system python3.13 failed first: no ensurepip).

Result: **two copies**: `vendor/{neutralino,websockets}` and `venv/.../site-packages/`
`neutralino` (18 MB) and `websockets` (1.8 MB) with dist-info. With boot's path order the
vendored copies win; `importlib.metadata.version("neutralino-python")` reports the venv copy.
The copies differ (vendored = builder's checkout, venv = PyPI 0.1.0; one file differs here).
Nothing checks that the locked version equals the vendored one.

Answer: no hard failure, but a dead second copy and a misleading version. Exclusion is needed. `--no-emit-package neutralino-python --no-emit-package websockets` removes both
lines, but **not** `tzdata ; sys_platform == 'win32'` (still emitted, `# via neutralino-python`).
So the marker evaluator is needed either way. Simplest robust fix: `parse_requirements`
(or the managed build) drops `_SDK_DISTRIBUTIONS` names itself, with a note, instead of
relying on users to pass `--no-emit-package`.

## Recommendation for D4

A small evaluator covers everything seen with: `and`, `or`, parentheses, `==`, `!=`, `<`,
`<=`, `>`, `>=` (version compare for `python_*`, exact string compare otherwise), both
quote styles. Minimal variables: `sys_platform`, `python_full_version`, `platform_machine`,
`implementation_name`, `platform_python_implementation`. `python_version`,
`platform_system`, `os_name` were not seen but are cheap to add for hand-written files.
Refuse `extra` and any other variable. The spec's D4 list lacks `platform_python_implementation`.

## Not verified

- Windows, macOS: resolution only; no managed build or install there (Not run).
- Managed app not started (no GUI); path order checked by importing with boot's `sys.path`.
- `pylock.toml` format Not run. Marker set comes from 3 + 3 projects only.
- The probe evaluated markers with `packaging.markers` (dev venv), not a neutralino evaluator.
