# P11.03 — release artifact verification

Artifacts built at commit `2cbe931` with `uv build` (gitignored `dist/`, not committed, not published):

| Artifact | SHA256 |
| --- | --- |
| `neutralino_python-0.1.0rc1-py3-none-any.whl` | `99cddd33acd98ba9fdbe418cae694516cf24ad76de7f999d47f3898e4810b7d9` |
| `neutralino_python-0.1.0rc1.tar.gz` | `b5c2db8bf6b09f325da3d95ffc9c6139532680f5f1ce9496436aa6931330be30` |

## Method

`scripts/verify.sh DIST OUT` runs the same 16 steps for the wheel and for the sdist, each in a
fresh `uv` venv (Python 3.13) outside the checkout:

- install with `uv pip install --offline` inside `unshare -rn` (no network: loopback only);
- every later step runs under `env -i` with a private `HOME`/XDG tree and a `PATH` holding only
  the venv and a few system tools (no `node`), again in its own network namespace;
- CLI: `--version`, `runtime install --archive <pinned zip> --offline`, `runtime path`,
  `components list --json`, `skills export`, `docs export`, `examples export crud`,
  `init` with the `python-ui` template (non-ASCII name and a space in the path) and the `hybrid`
  template;
- GUI on a private Xvfb (`-displayfd`, killed by PID at the end): `doctor --json --smoke`, then
  each template's `app.py` is started by `scripts/smoke_app.py`, which waits for
  `wait_for_window`, grabs the screen and shuts the app down;
- `neutralino build --project` of the python-ui app.

`scripts/smoke_stable.py` is the rerun used for the sdist hybrid shot (below): it grabs until
two consecutive screen grabs are identical.

Paths in the logs are rewritten to `$REL` (the scratch folder holding the scripts) and `<repo>`.

## Results

| Check | wheel | sdist |
| --- | --- | --- |
| Steps with exit 0 | 16 / 16 | 16 / 16 |
| Offline install (only dependency `websockets`) | ok | ok (built offline from the uv cache) |
| `node` on PATH | none | none |
| Runtime archive sha256 matches the lock | yes | yes |
| `doctor --smoke` | pass | pass |
| python-ui template renders | [wheel-python-ui.png](wheel-python-ui.png) | [sdist-python-ui.png](sdist-python-ui.png) |
| hybrid template renders | [wheel-hybrid.png](wheel-hybrid.png) | [sdist-hybrid-stable.png](sdist-hybrid-stable.png) |
| portable build | 584 files | 584 files |
| Xvfb left running | no | no |

Each screenshot was read. The two python-ui shots are byte-identical, and so are
`wheel-hybrid.png` and `sdist-hybrid-stable.png` (the hybrid page with its plain-JS counter at 0).

`sdist-hybrid.png` is kept as the evidence for UI-002 (`maintenance/issues.json`): it was grabbed
0.26 s after `wait_for_window` returned and shows the Python-rendered heading but not yet the
counter that the page's own script adds. The stable-screen rerun settled 0.17 s after return and
shows the full page. Screenshot code must wait for the screen, as the
`wait_for_window` docstring says.

## Not verified here

- Windows, macOS and ARM installs of these exact artifacts (the Windows lab ran the test tree and
  real-window smoke checks on P09 revisions; see `reports/consolidation/p09/platforms/`).
- Python 3.11/3.12 installs of these artifacts (Python 3.11.18 unit + protocol tests ran in P09).
- Upload to PyPI or GitHub: not done and not approved.
