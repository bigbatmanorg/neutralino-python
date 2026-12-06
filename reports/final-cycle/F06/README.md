# F06 — productivity and diagnostics: evidence

Date: 2026-12-06. Frozen design: `DESIGN.md` (deviations below). Linux only: Debian 13
x86_64, CPython 3.13, WebKitGTK on a private Xvfb. Windows and macOS deferred by the owner
(2026-12-06). User docs: `docs/cli.md` (templates, features, doctor uv check).

## Commits

Python: `4246da2` JobManager (AppRun wraps a run job), `b1ff7fb` editor and doctor uv
check, `32f2755` template registry, features, `templates list`, `977d705` Designer RPCs,
`377f730` and `c486694` the 13 templates, `5d6038d` `python -m neutralino`, `d2eba6e`
Explorer `CatalogueService` and export parity, `ac91fa5` native template test, `20525bf`
docs. Page: `384ad74`, `4e151b0`, `d7d8c91`, `f60d998`, `ca8b909`, `3775793`, `7af40cc`,
`ad9bd87`. Coordinator: `0960d01` build artifact check, `e562abb` native test races.
Review fixes: `a5c9f82`, `7379491`, `ec0c877`, `4053868`, `2b9472f`, `5554ec2`,
`a1b7a3c`, `51f4ff2`, `61ed7e1`, `4bc4dff`, `cfefeb1`, `83316a3` (Python), `f3ba41d` (page).

## Acceptance

| ID | Evidence |
|---|---|
| A-F06-01 | `tests/unit/test_apptemplates.py`: each of the 13 templates generated through `plan_package`, linted, its own `tests/test_app.py` run with `uv run pytest` offline. `tests/ui/test_templates_native.py`: every template's home page opens in a real window without page errors (13 screenshots read); `script-gui` with a real interaction (Run shows the result, Top words = 2 changes it) |
| A-F06-02 | `tests/unit/test_features.py`: requires/conflicts, refusal before any write, no SDK code copied, `ci` installs the runtime, tests and builds and never publishes (`permissions: contents: read`), `updates` writes no token. Native: one dashboard project with logging, tray, icons, updates, settings, theme, multi_window runs its own tests and `features.started(app)` on the real runtime; the update check reaches only a loopback fake (`/releases/latest`) |
| A-F06-03 | `tests/unit/test_jobs.py`: run/watch/test/build with real processes, bounded log, redaction (env secrets, `--token VALUE`, quoted JSON keys, `*_KEY=`), cancel SIGINT→SIGTERM→SIGKILL of the job's group, a grandchild that outlives the leader is still cancelled or swept, nothing signalled after reaping; a real `uv run --project` test job offline (job log shows "5 passed"). `test_editor_doctor_uv.py`: `$VISUAL`/`$EDITOR`/`xdg-open`, path inside the project, the editor reaped; doctor uv check |
| A-F06-04 | `tests/unit/designer/test_tools.py` (RPCs: recent projects in a test settings file, settings with refusal before writing, plan diff, create, build, inspect_data bounds, library). Page logic tests (`designer_tools.test.ts`, 16). Native `test_designer_native.py` (15, 3 runs in a row at 8 parallel workers): launcher → New wizard (identity, template, features, plan) → edit and favourite → test job → build (folder artifact, sha256 recomputed by the test); settings, diff, data inspector, library, cancel a job. Screenshots in `evidence/linux/page/` |
| A-F06-05 | `tests/unit/test_explorer_app.py`: `CatalogueService` (search, groups, entries, examples) and export parity: the Explorer export equals `neutralino init` plus the app module |

## Gate

`nice -n 10 sh tools/check_all.sh` at `af1850b` (F06 before the review fixes): EXIT 0,
5293 passed, 19 skipped, serial 6 passed and 1 xpassed, 7 min 51 s (`logs/full-gate.log`).
After the review fixes the touched areas were rerun together: 471 passed at `e562abb`.
The next full gate runs at the end of F07.

## Independent review (fresh context)

0 blockers, 4 important, 9 minor, 3 backlog; all fixed except where noted.

| Finding | Outcome |
|---|---|
| I1 a job's surviving grandchild could not be cancelled and outlived the Designer | fixed `a5c9f82` (leader kept unreaped until the group is swept; `linger` sweep) |
| I2 `ci` workflow built without installing the runtime | fixed `ec0c877` |
| I3 "Cancel build" cancelled the selected job | fixed `f3ba41d` (cancel needs an explicit id; type-checked) |
| I4 test coverage below DESIGN "Tests" | fixed `4bc4dff`, `cfefeb1`, `83316a3` (interaction only for script-gui: deviation) |
| m5 log following stopped after a job switch | fixed `f3ba41d` |
| m6 updates could not be removed; a refused save cleared the draft; CLI wording | fixed `4053868`, `f3ba41d` |
| m7 the wizard's update-repository check never fired | fixed `f3ba41d` |
| m8 redaction gaps | fixed `7379491` |
| m9 designer-template plan omitted files | fixed `2b9472f` |
| m10 recent code-managed projects could not be opened | fixed `5554ec2`, `f3ba41d` (Adopt…; "Open in editor" needs an open project: not offered) |
| m11 settings write error made a good open look failed | fixed `a1b7a3c` |
| m12 unbounded read, RecursionError, doctor read errors | fixed `51f4ff2` |
| m13 two app instances | fixed `61ed7e1` |
| backlog: editor zombie | fixed `51f4ff2`; New wizard default `tests` fixed `f3ba41d`; SDK-copy check only catches identical files: deferred |

## Deviations from DESIGN.md (accepted)

- The Explorer runner keeps `processes.spawn` (Windows Job-object containment that
  `JobManager` lacks); `designer_catalogue` stays palette-only.
- Artifacts: the portable build is a folder; its sha256 is over the sorted `path sha256` lines.
- "Save log" is "Copy log" (clipboard); favourites live in the page's `localStorage`; the
  library is `<chosen folder>/neutralino-fragments.json`.
- `designer_create` returns `{plan, created, state}`; code-managed templates open nothing
  and point to Adopt or an editor. Project settings change name, id and update repository.
- Only `script-gui` gets a real interaction in a window; the other 12 open and render.

## Not verified

Windows, macOS; the generated `ci.yml` on GitHub Actions (read and unit-tested only);
tray, multi-window and settings features in a window beyond `started()`; "Open in
editor", "Copy log" and the launcher's Adopt button in a window; keyboard access to the
new panels; favourites across Designer restarts.
