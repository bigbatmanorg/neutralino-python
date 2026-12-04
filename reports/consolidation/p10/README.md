# P10: independent application verification (2026-12-04)

## Method and delegation limits

Two delegated agents built consumer apps in a clean room under `/tmp/.../cleanroom`. They used only:

- the installed wheel `0.1.0rc1`;
- its exported docs and skills;
- the CLI and public-API introspection.

They were told not to read the repository, the installed package's sources, or any private (`_`) name. The coordinator checked their delivered app code: no private imports. Their claims to have read no source are reported but not independently verified.

The agents were not separate people:

- Agent A was Claude Sonnet; agent B was Claude Opus. The coordinator is the same model family.
- They worked from briefs written by the coordinator.

Every test ran on the real runtime (Neutralino 6.11.0, WebKitGTK) under a private `Xvfb -displayfd`, with private HOME and XDG folders. Input was real X11 input (xdotool).

| Task | App | Agent | Tests |
| --- | --- | --- | --- |
| P10.01 | `apps-a/crud`: SQLite CRUD, 20 000 rows, virtual DataTable provider | A (Sonnet) | 13 |
| P10.01 | `apps-a/settings`: validated form, live theme, atomic persistence | A | 11 |
| P10.02 | `apps-a/filemanager`: multi-window file manager on `app.native.filesystem` | A | 12 |
| P10.02 | `apps-a/monitor`: streaming chart, progress, cancel, SIGINT | A | 5 |
| P10.03 | `apps-b/hybridchart`: Python UI + own JS custom component; portable build run | B (Opus) | 2 |
| P10.03 | `apps-b/reactbridge`: own Vite + React page over `python-bridge.mjs` | B | 2 |
| P10.04 | `apps-b/numpyupd`: NumPy managed releases; install, update, restart, rollback, persistence; GitHub public/private auth on a fake API | B | 2 |

Each agent folder holds:

- the sources and tests;
- one pytest log per suite;
- the screenshots (read by the coordinator);
- a README with the agent's full findings.

## P10.05: findings and what was done

| Finding | Disposition | Commit |
| --- | --- | --- |
| B2: a loopback or other GitHub API got the user's github.com token from `gh`; `env` without PATH found the system `gh` | fixed (UPD-004) | 3899319 |
| B1, A2: `wait_for_window()` returned at the handshake (spinner); the updater confirmed too early | fixed | 5f403d7 |
| Gate run: a schedule view switch sent `range_change` twice (upstream calls `onViewChange` twice) | fixed; the test now flushes before asserting | c9e9328 |
| A1: umask 002 made the cache root 0775; the runtime then refused it | fixed | b7d84c3 |
| A4: `filesystemScopes` permission `"rw"` accepted, then upstream denied every path | fixed (validated) + documented; real-runtime test | 6fb9125, 03f00c5 |
| A5: no way to pass data to a new window | fixed: `window(..., state=)` | 0bd73f9 |
| A8d: footer "1 rows" | fixed | 5839feb |
| A7: `components describe` omitted handler/sync/validator keywords | fixed | ab75748 |
| B3, B5, B6, B8, B9, B10, B11, A2, A3, A6, A7, A8a/b, A11, A12 | documented: docs, skills and the doctor hint | 830649a, 03f00c5 |
| B7: updater example lacks `sources/github-public.toml` | rejected: present in the clean-room wheel and in a fresh export | n/a |
| A9: `Button.focus()` once did not take focus | not reproduced (observed once) | n/a |
| B4: no `app.toml` GitHub API base | blocked on an owner decision (UPD-005) | n/a |
| B12: no build exclude list | blocked on an owner decision (PKG-002) | n/a |
| A8c, A8e, A10: row-action visibility, `Window.close()`, `Settings.path`, unhandled-action warning | blocked on an owner decision (UI-001) | n/a |

## Repeat on the final wheel

The final wheel (sha256 in `rerun/wheel.sha256`) was built from 03f00c5 and installed into a fresh venv outside the repository. All seven suites were rerun unchanged:

- 47 passed, 0 failed (`rerun/apps-*.log`);
- no Xvfb or runtime process was left behind;
- no token appears in any file under `reports/consolidation/p10` (regex scan).

## Not verified

- The consumer apps ran on Linux x86_64 X11 only: not Wayland, Windows or macOS.
- No native dialogs.
- `activation = "prompt"` and resumed downloads were not exercised by the consumers.
- `neutralino updates check` was not run against a fake GitHub, because `app.toml` has no API key (UPD-005).
