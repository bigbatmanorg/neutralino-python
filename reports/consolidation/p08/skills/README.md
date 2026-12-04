# P08.02 skills and docs/ui.md

Nine portable Agent Skills under `skills/` (canonical), copied identically by `tools/generate_docs.py`
into `src/neutralino/_data/skills/`, plus the Python UI guide `docs/ui.md` (P08.01). Environment: Linux
x86_64, `uv run`, neutralino-python 0.1.0rc1 (runtime 6.11.0). Logs in this folder, one per command.

## Skills (lines of `SKILL.md` / references)

| Skill | SKILL.md | references |
|---|---|---|
| neutralino-python | 108 | architecture 52, cli 59, platforms-security 44 |
| neutralino-ui | 104 | components-and-tree 74, state-forms-events 85, themes-profiles-assets 103 |
| neutralino-native | 101 | api-conventions 66, desktop-helpers 53, permissions-windows 48 |
| neutralino-frontend | 117 | bridge 60, custom-components 84, frameworks 62 |
| neutralino-rpc | 111 | errors-and-limits 44, expose-and-context 72, streams-and-cancellation 53 |
| neutralino-app-patterns | 99 | dashboards-and-background-work 55, storage-and-settings 57, tables-and-crud 76 |
| neutralino-packaging | 99 | build-layout 50, managed-install 59, templates-and-config 63 |
| neutralino-updates | 94 | config-and-api 70, releases-and-install 77, security-rollback 48 |
| neutralino-maintenance | 82 | platforms-and-gates 35, records 38, review-process 36 |

`docs/ui.md`: 206 lines (`linecounts.log`). Descriptions are 289-349 characters (limit 1024).

## Checks that ran

| Command | Result | Log |
|---|---|---|
| `uv run python tools/generate_docs.py` then `--check` | "docs, skills and examples up to date", no problem lines | `generate.log`, `check.log` |
| `uv run pytest -q -p no:cacheprovider tests/unit/test_generate_docs.py tests/unit/test_cli_wheel.py` | 8 passed | `pytest.log` |
| `neutralino skills list --json` | 9 skills | `skills-list.json` |
| `neutralino skills export <scratch>` + link walk | 9 directories, 27 relative links, 0 outside their skill or missing | `export.log` |

The validator checks every inline `ui.X`/`neutralino.X` name, `neutralino` imports, call signatures in python
blocks and `neutralino ...` lines in bash blocks. Syntax-notation usage lines (`[--name NAME]`) are in `text`
blocks because the parser cannot accept them.

## Python snippets run (`snippets.log`)

Each ```python block of the skills and `docs/ui.md` was executed with `uv run python` as a non-`__main__`
module (so `app.run()` guards keep windows closed): 29 ran without error, including the full UI app with form
and validators, the paged table, the state binding, the theme and profile examples, the native storage app
(built, not run), the `load_config` and `UpdateManager.check_quietly()` snippets (against a scratch
`app.toml`) and the maintenance register listing (run from the repository root, separately).

Not run, and why (9 blocks): fragments that need a surrounding `app` or `store` (tables-and-crud handlers,
rpc expose and stream fragments); `asset_roots=["../shared"]` and `add_css_file("web/app.css")` (the validator
requires the directories and files to exist, which shows the rule works); `Extension.from_stdin()` (needs the
runtime's bootstrap on stdin); the updates app wiring (needs a `frontend/` folder and would call `app.run()`);
the maintenance snippet from the scratch directory (ran from the repo root instead).

## Limitations

- No window was opened and no real runtime was started: GUI behaviour described in the skills comes from the docs,
  docstrings and the existing tested examples, not from a new run. JS and Svelte/Vue snippets are not executed.
- Example names (`settings`, `crud`, ...) belong to the examples work; skills say `neutralino examples list` is the
  authority and give repository paths as plain text.
- Windows and macOS are described as unverified, exactly as `docs/platforms.md`.
- The generated `src/neutralino/_data/examples/` is not part of this work.
