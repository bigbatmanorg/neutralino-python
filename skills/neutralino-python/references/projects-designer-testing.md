# Projects: templates, features, the Designer, tests and jobs

Every way of starting a project (`neutralino init`, the Designer's New, the Explorer
export, the MCP tool `create_project`) uses one planner, so the same choices give the
same files.

## Pick a template and features

```bash
neutralino templates list                    # working app templates, legacy ids, features
neutralino init notes --template crud-sqlite --feature settings --feature logging
neutralino init tool --template blank --feature none
```

- App templates (`blank`, `script-gui`, `dashboard`, `crud-sqlite`, `file-processor`,
  `sysadmin`, `api-client`, `monitoring`, `document-editor`, `settings-editor`,
  `multi-window`, `ai-chat`, `terminal-console`) are complete apps with sample data and
  their own `tests/test_app.py`. Start from the closest one instead of an empty window.
- `python-ui`, `hybrid`, `react`, `designer` and `vanilla` keep their meaning.
- Features add files and wiring: `tests` (default), `agents`, `ci`, `icons`, `logging`,
  `multi_window`, `settings`, `skills`, `theme`, `tray` (needs `icons`), `updates`
  (needs `--updates github --repo OWNER/NAME`). `ci` tests and builds, never publishes.
- Starter files are yours from the first write. `<pkg>/_app_metadata.json` is generated
  from `app.toml`: edit `app.toml`, then `neutralino generate --project .`.

## Code-managed or designer-managed

| The UI lives in | Edit with | Regenerate |
|---|---|---|
| Your Python (`@app.page`, `ui.*` calls) | any editor | nothing (only `_app_metadata.json`) |
| `design/project.json` (`--template designer`) | `neutralino designer PATH`, or MCP `apply_commands` | `neutralino generate --project PATH` writes `<pkg>/ui/` |

Designer projects:

- `design/project.json` is the source of truth; `<pkg>/ui/*.py` is generated from it.
  Your functions (`<pkg>/functions/`) and the application module are never rewritten.
- Every save is one transaction with a revision. A change made by someone else (another
  Designer, `git pull`, an agent through MCP) is detected: the Designer reports it and a
  save that would overwrite it is refused. Reload, or save first.
- A hand edit of a generated file is a conflict: `neutralino generate --force FILE`
  replaces it, `--detach FILE` keeps it as your file. `neutralino validate --project PATH`
  lists such files.
- `neutralino adopt --project PATH --dry-run` reads static UI code into a design;
  `neutralino quickgui FILE.py --out DIR` makes a page per function;
  `neutralino discover FILE.py` lists functions without running them.

Full guide: `docs/designer.md` (also `neutralino://docs/designer.md` over MCP).

## Testing an app

`uv run pytest` runs the generated tests. Keep logic in plain functions and classes
(`store.py`, `model.py`) and test them directly; build a page without a window to check
what it shows:

```python
from neutralino import ui

app = ui.Application(title="Greeter")


@app.page("/")
def home() -> None:
    ui.Title("Hello", order=2)
    ui.Button("Greet")


def test_home_page_builds() -> None:
    with ui.detached(), ui.Stack() as holder:
        home()
    node = holder.to_node()
    assert [child["type"] for child in node["slots"]["children"]] == ["Title", "Button"]
```

Event handlers and form submissions are not triggered headlessly: there is no public API
to submit a `ui.Form` or click a button without a window. Keep each handler's work in a
plain function that takes the event's data (for a form, the `SubmitEvent.values` dict) and
test that function; the `crud-sqlite` template does this (`add_contact`, `edit_cell`).

What the window really renders (WebView, native dialogs, focus) needs a desktop; the
SDK's own native tests run the pinned runtime on a private display. Set
`NEUTRALINO_RUNTIME` to a runtime binary when the test's cache is private or offline.

## Run, test and build as jobs

The Designer's Run/Test/Build buttons and the MCP tools `run_application`,
`test_application` and `build_application` start the same owned jobs:
`uv run --project ROOT app.py`, `uv run --project ROOT pytest -q`,
`uv run --project ROOT neutralino build`. Each job has its own process group, a bounded
log with secrets redacted, a status (`running`, `succeeded`, `failed`, `cancelled`) and,
for a build, the artifacts with SHA-256. Stopping a job interrupts, then terminates,
then kills its whole group. Only jobs the tool started are ever signalled.

## Agents over MCP

`neutralino mcp --workspace DIR` (extra `neutralino-python[mcp]`) serves these skills,
the docs and the project tools to a coding agent; see `docs/mcp.md`.
