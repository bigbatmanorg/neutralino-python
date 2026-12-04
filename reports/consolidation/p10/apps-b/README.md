# P10 clean-room apps (set b): hybrid/custom, own frontend, distribution + updates

Built on 2026-12-04 by an agent that used only the installed wheel `neutralino_python-0.1.0rc1`
(venv, CPython 3.13.5), its exported docs (`neutralino docs export`), skills and CLI, the public
API via `help()`/`inspect.signature`, and exported examples as reading material. The framework
repository and the installed package's `.py`/`.js` sources were not read. No private (`_`) names
are imported. Runs: Linux x86_64, Debian 13, a private `Xvfb -displayfd` per test session,
`env -u WAYLAND_DISPLAY`, `GDK_BACKEND=x11`, private HOME/XDG dirs under the pytest basetemp.
User input is real X11 input (`xdotool` mouse clicks).

| App | Proves | Test command (in the app folder) | Result | Screenshot |
|---|---|---|---|---|
| `hybridchart/` (P10.03a) | Python UI with a hand-written SVG bar chart (`ui.CustomComponent` + `app.add_js_module`): Python props -> JS render; real click -> `select` event in Python; Python `update(props=...)` re-renders; `await chart.request("selection")` returns the page's answer; Ctrl-C exits 0. The same flow on the output of `neutralino build` (portable, run with the system `python3`, no SDK installed there). | `python -m pytest tests -v -s --basetemp=$PWD/.pytest-tmp` | 2 passed, 0 failed (`pytest.log`) | `hybridchart/hybridchart.png` |
| `reactbridge/` (P10.03b) | Own Vite 8 + React 19 page (no TS) built with `npm ci`/`vite build`, served by `neutralino.Application(resources=web/dist)`, talking to Python only through the exported `python-bridge.mjs`: `invoke` (call), `stream` stopped by `break` (Python generator's `finally` runs with `ctx.cancelled`, page's `it.result` rejects `CANCELLED`), `invoke` with `onProgress` cancelled by `AbortSignal` (Python sees `ctx.cancelled`, page gets `RpcError CANCELLED`). Build test: relative URLs, classic `neutralino.js` copied unchanged, bridge bundled, no CDN. | same | 2 passed, 0 failed (`pytest.log`) | `reactbridge/reactbridge.png` (job at ~95/400 just before the cancel click) |
| `numpyupd/` (P10.04) | Compiled dependency (NumPy 2.2.6 cp312 manylinux wheel, hash-pinned); three managed releases (`neutralino release --mode managed --python-version 3.12 --wheelhouse`); loopback release server (127.0.0.1, port 0) with request log; first install with the release `install.sh` (`NEUTRALINO_RELEASE_BASE`); 1.0.0 runs NumPy from its own 3.12 venv; 2.0.0 published -> `neutralino updates check --app-id --json` = available -> app stages it and `relaunch()`es into it in the same PID, confirms the trial; broken 3.0.0 (NumPy `LinAlgError` at start) staged, its trial run exits 1, next launch rolls back to 2.0.0 (`quarantine/3.0.0`, launcher.log, `quarantined` in the pointer); a user file and the app's journal survive everything including `install.sh --uninstall`. GitHub path against a fake API + separate fake storage origin: missing token -> `GhMissingError` with no request, wrong token -> `UnauthorizedError` (header seen by the fake), `auth=public` sends no header, `auth=auto` goes anonymous first then a fake `gh` token, correct token -> check + download + stage 2.0.0 with the token on every API request and never on the storage host. | same (needs `python3.12` with ensurepip; NumPy wheel in `$NUMPYUPD_WHEELHOUSE`, default `../wheelhouse`) | 2 passed, 0 failed, 37 s (`pytest.log`) | `numpyupd/numpyupd-2.0.0.png` |

All three screenshots were read: the chart shows 5 bars with the clicked bar (Fri) highlighted and
"Selected Fri: 26"; the React page shows the greeting from Python, "stopped after 13" with the
items, and a running progress bar; the updater app shows version 2.0.0, the NumPy result and
"10 earlier launch(es)". The first chart screenshot had horizontally stretched labels
(`preserveAspectRatio="none"`); fixed by sizing the viewBox to the element. The first updater
screenshot showed only the renderer's spinner (see finding 1); fixed in the app.

Not covered: Windows/macOS; the CLI `neutralino updates check` against the fake GitHub API (no
documented way to point it there, finding 4); `activation = "prompt"`; Range-resumed downloads.

## Findings

Ordered by impact. "Expected" is what an outside user needs.

1. **No documented "page is ready" signal for `ui` apps; the updater pattern confirms health too
   early.** `docs/updates.md` and `skills/neutralino-updates/references/security-rollback.md` say
   to call `confirm_healthy()` "once its backend and page are really ready". The only `ui` example
   (`neutralino examples export updater`, `app.py`) calls it right after
   `await app.wait_for_window()`. Observed: at that moment the window shows only the renderer's
   loading spinner (first `numpyupd` screenshot), so a release whose page fails to render would
   still be confirmed and never rolled back. `ui.Application.start`, `run` and `wait_for_window`
   have no docstrings (`inspect.getdoc` returns `None`). Workaround used: `await
   asyncio.wait_for(some_text_input.fetch_value(), 60)` (a page round trip) before confirming.
   Expected: a documented `await app.wait_for_page()`/`on_ready` hook, or docs that say
   `wait_for_window()` does not mean the page rendered.
2. **`GitHubSource` token handling differs from the docs and its test knobs do not isolate.**
   `docs/updates.md` ("Security policy") says the token "is sent only to the API origin
   (`https://api.github.com`)". `GitHubSource(..., api=URL)` (public, undocumented) sends the
   user's token (from `GH_TOKEN` or `gh auth token --hostname github.com`) to any `api` origin,
   including plain-http loopback. Observed while probing: with `env={}` or
   `env={"X": "1"}` plus `gh_candidates=("/nonexistent/gh",)` the real `/usr/bin/gh` was still
   run and the developer's real github.com token reached the probe's loopback fake (in-process
   only, never stored or logged). Behaviour inferred from black-box runs: `gh` is looked up on
   `env["PATH"]` first, an `env` mapping without `PATH` falls back to a default system PATH, and
   `gh_candidates` is consulted only after that; `gh` itself returned the token even with a
   private `HOME` and `GH_CONFIG_DIR`. Isolation that works: `env={"PATH": "/nonexistent", ...}`
   or `env={"PATH": <dir with a fake gh>}`. Expected: `env`/`gh_candidates` documented,
   `gh_candidates` honoured as given, and the docs stating that `api=` receives the token.
3. **The updater's GitHub contract is undocumented.** `GitHubSource`, `UrlSource`,
   `UpdateManager(source=, running_version=, env=, http=)`, `InstallPaths(root, cache_dir)` and
   `find_github_token` are public (no `_`) but appear in no doc or skill. The REST calls used
   had to be discovered from the fake server's log: `GET /repos/{repo}/releases/latest`
   (`Accept: application/vnd.github+json`), with `auth=auto` an anonymous
   `GET /repos/{repo}` after a 404, then `GET` of the asset's API `url`
   (`Accept: application/octet-stream`) for `manifest.json` and the archive, following a 302 to
   the storage origin without the token. `docs/updates.md` ("Limitations") says the private flow
   "is tested against a local fake API and a fake `gh`" but not how a user can do the same.
4. **No way to point an app or the CLI at another GitHub API base.** `app.toml` `[updates]` has
   no API-URL key (GitHub Enterprise or a local fake), so `neutralino updates check`, the
   generated `install.sh` and an app that builds `UpdateManager(load_config(...))` cannot use
   the fake; only code that constructs `GitHubSource(api=...)` can.
5. **`NEUTRALINO_RUNTIME` is undocumented.** It appears only in the error text of `neutralino
   runtime path` ("or set NEUTRALINO_RUNTIME to a binary"). With a private `XDG_CACHE_HOME` (as
   isolated tests need) the cached runtime is not found; the variable is the only offline fix.
   Expected in `docs/cli.md` (`runtime`), `docs/platforms.md` or the neutralino-python skill.
6. **User docs reference repository-only paths and private names** that a wheel user cannot
   open: `docs/custom-frontends.md` (`src/neutralino/frontend/python-bridge.mjs`,
   `examples/hello_world`, `tests/e2e/test_custom_frontend_bridge.py`,
   `tests/frontend/test_bridge_consumer_types.py`), `docs/updates.md`
   (`reports/consolidation/p07/app-config-schema.md`, `neutralino._scaffold.load_app_toml_text`,
   `neutralino.updates._layout.MANAGED_NAMES`), `docs/packaging.md`
   (`vendor/neutralino/updates/_layout.py`, `_layout.MANAGED_NAMES`),
   `skills/neutralino-frontend/references/bridge.md` and `frameworks.md`,
   `skills/neutralino-updates/references/security-rollback.md` ("Tests that exist (repository)"),
   `skills/neutralino-python/SKILL.md` (`src/neutralino/templates/python-ui/app.py`). Expected:
   `neutralino examples export ...` / `neutralino frontend export` equivalents, public names.
7. **Updater example README lists a file the export lacks.** `neutralino examples export
   updater` README names `sources/github-public.toml` and `sources/github-private.toml`; only
   `sources/github-private.toml` is exported.
8. **`UpdateResult` is under-documented.** `skills/neutralino-updates/references/config-and-api.md`
   lists `available, latest_version, message, detail, asset, manifest, error`; the object also
   has `status` (used by every example) and a public constructor
   `UpdateResult(status, current_version, latest_version=None, ..., error=None, detail="")`
   that the packaged example uses to report errors.
9. **Ctrl-C with `ui.AsyncApplication` is not described.** `docs/guide.md` ("Lifecycle") covers
   the blocking `run()` (Ctrl-C there exits 0, observed). With `asyncio.run(main())` and
   `AsyncApplication`, SIGINT ended the process with -2 (uncaught `KeyboardInterrupt`) until the
   app caught it. Expected: one sentence and the pattern in the async docs/example.
10. **`neutralino doctor`'s fix for missing ensurepip only says `sudo apt install python3-venv`.**
    A user-level CPython X.Y on `PATH` (used here: uv's `python3.12`) works for managed builds,
    installs and update staging, as `docs/packaging.md` explains; doctor could say so.
11. **`neutralino frontend export --with-client` writes `neutralino.js` next to the bridge**
    (`src/bridge/`), while the same docs say to keep it as a static asset loaded by a script tag
    (`public/` in Vite). The user must move it; Vite also prints a (harmless)
    "can't be bundled without type=module" warning that the docs do not mention.
12. **No exclude mechanism for builds.** `docs/packaging.md` excludes only hidden names and a
    fixed list, so a portable/managed build ships the project's `tests/` and evidence images. A
    documented ignore list (or advice to keep tests outside the project) would help.

No errors were found in the documented CustomComponent contract (event payload
`{"name", "data"}`, `update`/`request`), the bridge contract (`stream` `result` rejecting
`CANCELLED` after `break`, `signal` aborting `invoke`, progress) or the managed install/update/
rollback layout; each behaved as written.

## Evidence files

Per app: sources, `tests/`, `pytest.log` (one log per test command, `-v -s`), the screenshot.
`reactbridge/web/src/bridge/` are the files `neutralino frontend export` wrote. Build outputs,
`node_modules`, venvs and installs were deleted after the runs.
