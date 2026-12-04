# P10 clean-room apps (set A)

Four apps built by an outside developer using only the installed wheel (0.1.0rc1, runtime 6.11.0),
the exported `docs/` and `skills/`, `neutralino ... --help` / `components describe` and Python
introspection of the public API (`help`, `inspect.signature`, `dir`). The packaged `file-manager`
example was exported and read once (only to look for the `filesystemScopes` format; it has none).
Nothing under the framework repository or `site-packages/neutralino/*.py` was read.

Environment: Linux x86_64, CPython 3.13.5, private `Xvfb` (1280x800, no window manager), private
HOME/XDG dirs per test, `GDK_BACKEND=x11`, WAYLAND_DISPLAY unset. Wayland, Windows and macOS were not tried.

Every test starts the real app as a subprocess (`python app.py`), which starts the pinned runtime and
a real WebKitGTK window, drives it with real X11 input (`xdotool`) and asserts on observable effects:
SQLite rows, `settings.json`, files on disk, X11 windows (`xdotool search --name`), screen pixels
(`import ... -crop`) and the app's own event/query log. Waits are bounded polls on those effects;
the only fixed sleeps are short negative-check waits ("a wrong write would have landed by now") and
paint waits before pixel checks/screenshots. No test uses component handlers directly.

Run (from an app folder, venv python so the harness finds the SDK; needs `Xvfb`, `xdotool`, ImageMagick `import`):

    python -m pytest -v -p no:asyncio test_*.py

Each run of the four suites was repeated twice; both repeats were fully green (the first complete
run of the file manager suite was not: see finding F13, a test-side race that is now closed).

| App | What it does | Test command | Result (final run) | Screenshot |
|---|---|---|---|---|
| `crud/` (P10.01) | SQLite CRUD over 20 000 seeded rows: virtual `DataTable` with a Python provider, search, per-column select filter, sort, inline edit (name, qty), row delete with confirm, add form with validators | `pytest -v -p no:asyncio test_crud.py` (log `crud/pytest-crud.log`) | 13 passed, 0 failed, 29 s | `crud/screenshots/crud.png` |
| `settings/` (P10.01) | Validated profile form (name, e-mail, rows per page, notifications), live dark/light switch, atomic persistence to `settings.json`, corrupt/hand-edited file handling | `pytest -v -p no:asyncio test_settings.py` (log `settings/pytest-settings.log`) | 11 passed, 0 failed, 24 s | `settings/screenshots/settings.png` |
| `filemanager/` (P10.02a) | Multi-window file manager on a temp root using `app.native.filesystem`: list, create file/folder, rename (inline edit), delete with confirm, open folder in a NEW window, sibling windows refresh | `pytest -v -p no:asyncio test_filemanager.py` (log `filemanager/pytest-filemanager.log`) | 12 passed, 0 failed, 31 s | `filemanager/screenshots/filemanager.png` (two windows) |
| `monitor/` (P10.02b) | Background job (sync handler on a worker thread) sampling /proc into a `LineChart.append` stream and a `Progress` bar, Start/Cancel | `pytest -v -p no:asyncio test_monitor.py` (log `monitor/pytest-monitor.log`) | 5 passed, 0 failed, 24 s | `monitor/screenshots/monitor.png`, `monitor-running.png` |

Total 41 tests, 41 passed. Every screenshot was opened and read: layout correct, nothing clipped except
the intended scroll area of the virtual table; dark theme actually applied in `settings.png`; the file
manager shows both windows; the monitor chart is filled and Cancel is disabled after cancel.

What the tests really prove, and what they do not:

- crud: inserts, edits, deletes are asserted in the SQLite file. Search, filter and sort are asserted on the
  app's own query log (the page sent that query to Python and Python answered with that total); the rendered
  rows themselves were checked only by reading the screenshot, not by a pixel/text assertion.
- settings: file contents, file mode 0600, `.corrupt-*` rename and the dark background pixel after restart.
- filemanager: files/folders on disk, windows counted by X11 name, listings per window id from the app log.
- monitor: tick events stop after Cancel (count unchanged over 1.5 s and chart pixels frozen), live chart pixels
  change while running, process tree gone after SIGINT with exit status 0.
- Not covered: keyboard-only use, window close by the user (no WM), default error notice of an unhandled handler
  exception (the apps install `app.on_error`), `neutralino run/build/doctor` on these apps, `ui.AsyncApplication`.

## Findings

Severity: B = blocked or wasted real time, M = misleading/missing, m = minor. "Expected" says what I looked for.

**F1 (B) The runtime-cache directory check rejects a directory the SDK itself creates under umask 002.**
Fresh `XDG_CACHE_HOME` (private test home), user umask `002` (Debian/Ubuntu default): `app.start()` raises
`RuntimeIntegrityError: runtime cache directory .../neutralino-python is group/world-writable (mode 0775)`.
`neutralino-python/ui-stage` is created by the SDK first, with the process umask, and the runtime integrity
check then refuses its parent. Workaround: pre-create `neutralino-python` with `mkdir -m 700` (and, because the
cache was private, copy the runtime in). Docs: `docs/packaging.md:79` and `skills/neutralino-packaging/SKILL.md:79`
mention `$XDG_CACHE_HOME/neutralino-python/ui-stage/` but nothing says the directory must not be
group-writable, that it is created at run time, or that `neutralino doctor` (`[ok] cache: ...`) does not test
for this. Expected: the SDK creates it 0700 itself, or docs/`doctor` say so. Also not documented anywhere:
the runtime lives in the same `$XDG_CACHE_HOME`, so a private cache means no runtime until one is copied or
`neutralino runtime install` is run (`docs/cli.md:140-150` describes `install`/`path` but not the cache location
rules or which variable moves it).

**F2 (B) No guidance for testing an app on the real runtime.** Nothing in `docs/` or the nine skills explains how
to test: how to run on a headless display, how to know the page is loaded and the first render happened, or how
to drive it. `docs/manual-checklist.md` is manual only. What I had to discover: (a) the window appears long
before the page is hydrated; a click right after `xdotool search` finds the window is lost. The only
page-originated "loaded" signal is `Window.on_environment_change` (found in `help(ui.Window)`; it is not in
`docs/ui.md`, `skills/neutralino-ui/*`). My first file-manager runs flaked until I gated on it (F13).
(b) with no window manager `xdotool windowfocus` is required before typing. (c) there is no public way to
inject a UI event from Python into a running window (`Component.handlers(event)` exists but is undocumented
and returns internals). Expected: a short "Testing your app" section (e.g. in `docs/ui.md` and
`skills/neutralino-ui`): the ready signal, `Component.focus()`, Xvfb recipe, and whether a supported event
injection hook exists.

**F3 (M) Page builders run on the event-loop thread; blocking native calls there raise.**
`docs/ui.md:50-52` and `skills/neutralino-ui/SKILL.md` ("Threads") say sync callbacks run on worker threads and
the blocking facade raises `RuntimeError` on the loop thread, but never say that the `@app.page` builder itself
runs on the loop thread. Calling `app.native.filesystem.read_directory(...)` inside a builder raised
`RuntimeError: blocking neutralino call on the client's own event-loop thread would deadlock`. Expected: one
sentence plus the recommended pattern (start a thread / use `AsyncApplication`, then `table.update(rows=...)`).
Related: `app.native` is usable only after `start()` (accessing `app.native.filesystem` at import time raises
`StartupError: application is not started`); `skills/neutralino-native/SKILL.md` "Where you get a client" does not say so.

**F4 (M) `filesystemScopes`: advised three times, format documented nowhere.** `docs/security.md:7`,
`skills/neutralino-native/SKILL.md:83`, `skills/neutralino-native/references/permissions-windows.md:19` say "add
`filesystemScopes`". The config validator only says `config.filesystemScopes has the wrong type or range
(expected str_dict)`. I tried `{root: "rw"}`, `{root + "/**": "rw"}`, `{root + "/*": "read"}`, `{"*": "rw"}`,
`{"root": root}` (+ `/**`, `/*`, `/`): the runtime accepted every one and then denied every path, my root
included, with `NE_FS_SCOPERR ... outside configured filesystem scopes`. I could not find a working format and
shipped the file manager without scopes (my own path checks only; the allow list names six `filesystem.*`
routes). The packaged `file-manager` example and its README say "a real application should also set one"
without showing it. Expected: the key syntax with one working example and the glob/permission rules.

**F5 (M) Passing data to a new window is undocumented and the obvious attempt fails.**
`docs/ui.md:45-46` says `app.window("/route", ...)` opens a window; routes are "local". `app.window("/folder?path=x")`
raises `ValidationError: invalid route`; `{id}`-style routes are also refused when registering; any other
character (spaces, `%`, `:`, `#`, 300 chars) is accepted. No doc says how a new window learns what to show. What worked:
`w = app.window("/folder"); w.state["path"] = ...` with the builder reading `ui.current_window().state`.
That works only because the page is built lazily after the window connects (the builder ran after my
`state` assignment in every run); no ordering guarantee is documented. Expected: a documented way (route
parameters, or `app.window(..., state={...})`).

**F6 (M) The skills point at examples a wheel user cannot reach.** `skills/neutralino-app-patterns/SKILL.md`
("Every pattern below exists as a tested example", `examples/patterns/sqlite.py`, `long_tasks.py`,
`python_push.py`, `multi_window_sync.py`, `settings_page.py`, `persistence.py`, ...),
`skills/neutralino-native/SKILL.md` ("one tested example per native area under `examples/native/`;
`neutralino examples list` shows which are packaged") and `references/tables-and-crud.md` cite repository paths.
`neutralino examples list` shows only 11 whole apps (crud, dashboard, editor, file-manager, hybrid, monitor,
react, settings, updater, vanilla); none of the pattern or native snippets is exportable, so the "ROUTES in each
`examples/native/*.py`" advice cannot be followed. Expected: either export them (`examples list --patterns`)
or inline the 20-line cores in the references.

**F7 (M) Style props: undocumented and inconsistent across components.** `ui.Stack(p="lg")`, `ui.Text(c="red")`,
`ui.Text(fw=600)` work, `ui.Select(..., w=110)` raises `TypeError: unexpected keyword argument 'w'`. `ui.md` only
shows `p="lg"`. `neutralino components describe TextInput` lists no `sync`, `validator` or any `on_*` keyword
although `skills/neutralino-ui/references/components-and-tree.md:24` documents `sync=`/`validator=` and the
signatures accept them. Expected: describe output (and `reference/components.md`) listing common/base keywords
(`sync`, `validator`, `on_<event>`, which style props each component takes).

**F8 (M) DataTable details missing from `docs/` and `reference/components.md`.**
(a) The gesture that starts an inline edit (double-click; Enter commits) is not stated. (b) The shape of
`TableQuery.filters` is not documented; observed `{'category': 'Part'}` (scalar string for a `select` filter);
I coded for string or list. (c) `RowAction` is shown on every row: there is no per-row visibility/disabled
(my file manager shows "Open" on plain files and answers with a message). Public API missing: per-row action
filtering. (d) The footer reads "1 rows" (no singular). (e) `tables-and-crud.md` shows `on_cell_edit=` wiring
correctly, but a mis-wired handler (I forgot to pass `on_row_action=` to the constructor; my mistake) fails
silently: the click does nothing and `app.on_error` is not called, so a "declared actions with no handler" check
would help.

**F9 (m) `Button.focus()` did not move keyboard focus (observed once, 1.5 s wait, after a TextInput had focus);
`TextInput.focus()` did.** `Tab` then `Return` activated the button. `docs/ui.md:58` lists `focus()` as a
universal component method. Expected: either documented per component or working for Button.

**F10 (m) Public API missing or undocumented in `ui.Window`:** no `close()` (I looked through `help(ui.Window)`:
only `closed`, `close_modal`, `close_all_modals`), so a file manager cannot close a folder window it opened
without going through `Window.native` (`ManagedWindow`, not described in `docs/ui.md`). `ui.Settings` has no
`path` property although `docs/desktop-helpers.md:117-118` says the file is `paths.config_dir/"settings.json"`
(I recomputed the path). Both are small.

**F11 (m) Template vs docs.** `neutralino init --template python-ui` generates `app.py` reading `name.value` in a
button handler, the pitfall `docs/ui.md` and the ui skill warn about ("`.value` is not DOM access"). It works
because a click flushes pending drafts, as the docs say, but the doc and the template contradict each other in
tone. Also `neutralino doctor` warns `ensurepip missing` (no `python3-venv`) which is only relevant to managed
builds; the warning has a fix line, which is good.

**F12 (m) Logging side effect.** When an app calls `logging.basicConfig(filename=...)` the SDK's runtime log
lines (`[main] INFO ... Auth info was exported to /tmp/neutralino-py-xxxx/.tmp/auth_info.json ...`) land in the app's
log file. No token, but the private instance path appears; `docs/security.md` ("Logs") says tokens are kept out
of logs and does not mention that runtime stdout is routed through the root logger.

**F13 (m, test-side, resolved) Race in my own file-manager suite.** Before I gated on the page-ready signal
(F2) the suite failed intermittently: runs of the same code gave 10/12, 11/12, 8/12 passed with a different
test failing each time ("file created" timeout). After gating on `Window.on_environment_change`: 12/12 twice.
Recorded because a user following only the docs would hit the same wall.

What went well (so it is not lost): form validation, `Form` Enter-to-submit, `form.reset()`, virtual DataTable with a provider (20 000 rows, window of 25 rows per request, `limit` capped in my
provider), `LineChart.append` streaming (live pixel change confirmed), `app.set_theme` live, atomic
`app.settings` incl. corrupt-file handling, multi-window with a shared Python-side registry, SIGINT shutdown
leaving no process behind (checked via `/proc` descendants after every test).

## Could not do / not verified

- `filesystemScopes` (F4): no working format found, so no scope-enforced file manager.
- Did not run `neutralino run`, `build`, `doctor --smoke` on these apps (they are started with `python app.py`;
  each has an `app.toml` copied from the `python-ui` template layout, which was not exercised).
- Wayland, Windows, macOS, real window managers (positions of new windows are all 0,0 under bare Xvfb;
  the screenshot test moves the second window with `xdotool windowmove`).
- Native dialogs (`open_file`, `save_file`), `ui.AsyncApplication`, packaging, updates.
- The rendered table rows are not asserted textually (no way to read page DOM through public API).
- The coordinates in the tests are for the fixed window sizes used here; a theme or font change would move them.
