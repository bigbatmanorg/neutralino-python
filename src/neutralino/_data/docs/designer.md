# Visual Designer and `neutralino adopt`

The Designer edits the pages of a *designer project*: a normal uv package whose
`design/project.json` describes the pages, and whose `<package>/ui/` modules are
generated from it. Your own code (functions, the application module) is never
overwritten.

```sh
neutralino init myapp --template designer   # a new designer project
neutralino designer myapp                   # open it in the Designer
neutralino generate --project myapp         # regenerate ui/ after editing the JSON
```

## Working in the Designer

* **Palette**: every UI component, by category. A compound part (`GridColumn`,
  `TabsTab`, `MenuItem`, ...) can be dropped only inside the component it belongs
  to; containers such as `Tabs`, `Stepper` and `SplitPane` take only their parts.
  Python checks every rule (`INVALID_PARENT`); the page shows Python's message.
* **Edit, undo, redo**: each gesture (drop, move, property change, paste) is one
  step. Undo past a save is an ordinary unsaved change.
* **Copy and paste, duplicate**: pasted nodes get new ids; event bindings of a
  copied button follow the copy.
* **Fragments**: save a selection as `design/fragments/<name>.json` and insert it
  again on any page (with new ids).
* **Assets**: images, icons, fonts and files listed in the design are files of
  the package (a relative path, no `..`, no symbolic link). A property set to
  `asset:<id>` becomes the asset's URL in the generated code.
* **Theme**: colour scheme, primary colour, font family, radius, spacing and font
  sizes, the keys of `ui.theme()`.

### Limits: page size

The supported size is **1,000 nodes per page**. At that size the canvas meets
the performance targets on the reference Linux machine (Xvfb): frame interval
p95 23-27 ms during pointer moves (target 33 ms), no Python call while the
pointer moves, and an edit or undo returns in 175-197 ms p95 (target 250 ms).
Larger pages work but are slower: at 2,000 nodes an edit takes 312-334 ms p95,
because an edit's cost grows with the size of the design. The outline shows every
row (no search, no virtualisation yet). Split a larger UI over several pages.
Making large pages faster is on the backlog (register `PERF-002`).

### Drafts and changes on disk

Unsaved work is kept in `.neutralino/designer/draft.json` (ignored by Git) at
every change. If the Designer is closed or killed before saving, opening the
project again offers to restore or discard the draft; nothing else can be edited
until you decide. When `design/project.json` changes on disk (another Designer, a
`git pull`), the Designer says so; reload, or save your changes, which is refused
if they would overwrite the other change.

## Functions, bindings and Quick GUI

The pages call ordinary Python functions. **Discovery** reads a module and
describes its public top-level functions (parameters, annotations, literal
defaults, sync/async/generator). It only parses the file: nothing is imported
or run. Enums and dataclasses of the same module become options and nested
fields. Decorated functions, methods and star imports are reported.

```sh
neutralino discover myapp/myapp/functions/files.py          # signatures and notes
neutralino discover myapp/myapp/functions/files.py --json   # the descriptors
```

"Inspect by running" in the Designer imports the module in a separate process
that is killed after 20 seconds. That process runs your code with your rights;
it is not a sandbox, so the Designer asks for approval first.

A **binding** connects a trigger (a button click, any component event, or the
page being built) to a function. Each parameter takes its value from a
component property, a literal (`null` means unset), page state, the event, the
selected table rows, or the fields of a dataclass. A transform takes a field
(`path`) and converts the value (`int`, `float`, `str`, `bool`, `date`, `path`,
`json`). Transforms never evaluate expressions.

The result goes to its outputs: a component property (`log` appends to a
`LogViewer`), page state, a notification, or navigation to another route.
Optional parts of a binding:

* `loading`: a button shows it is busy while the call runs.
* `progress`: generator items or `(done, total)` tuples drive a progress bar.
* `error`: show the exception as a notification or in a component.
* `cancel`: an event that cancels the call.

`concurrency` decides what a new trigger does while a call runs:
`single_flight` ignores it, `latest_wins` cancels the running call, and
`parallel` starts another call.

Cancelling works differently for each kind of function:

* An async function is cancelled.
* A generator is closed between items.
* A synchronous function cannot be stopped. Its late result is dropped, and a
  function with a `ctx` parameter can check `ctx.cancelled`
  (`neutralino.ui.CallContext`).

A cancelled or superseded call never writes its result. When a function's
signature changes, the Designer marks it stale. Review its bindings then.

**Quick GUI** makes a working app from a file of functions. Each function gets
its own page with a form for its parameters, Run and Cancel buttons, and an
output. When there are several functions, every page links to the others.

```sh
neutralino quickgui tools/files.py --out filetool                 # all functions
neutralino quickgui tools/files.py --function summarize --out filetool --copy
```

The form follows each parameter's type:

| Parameter type | Input |
|---|---|
| `str` | text input |
| numbers | number input |
| `bool` | switch |
| `Literal` or `Enum` | select |
| `Path` | text input; the path is typed, because the generated app does not allow the native file dialogs |
| dates | date picker |
| `list[str]` | tags input |
| dataclass | a fieldset of its fields |
| anything else | JSON input |

The output follows the return type:

| Return type | Output |
|---|---|
| text and numbers | text |
| a list of records | a table |
| `dict` | a JSON viewer |
| a generator | a log that shows one line per item |

By default the project loads the file from where it is: the module
`<package>/functions/<name>.py` names it in `QUICKGUI_SOURCE`. With `--copy`, the
file is copied into the package instead. In the Designer, Quick GUI works on a
module inside the project's package and is one undoable edit.

## Adopting existing code: `neutralino adopt`

`neutralino adopt` reads the pages of a code-managed project into a design. It
only *parses* the Python files: it never imports or runs your code.

```sh
neutralino adopt --project myapp --dry-run      # report only
neutralino adopt --project myapp --dry-run --json
neutralino adopt --project myapp                # write design/ into the project
```

A page is adopted when every statement in it is static:

```python
from neutralino import ui

app = ui.Application(title="Hand App")


@app.page("/")
def home() -> None:
    with ui.Stack(gap="md"):
        ui.Title("Welcome", order=2)
        name = ui.TextInput(label="Your name")
        name.add(ui.Badge(text="?"), slot="right_section")
```

Accepted: literal `ui.Type(...)` calls (the variable name becomes the node id),
`with` blocks, `x.add(child, slot="...")`, `@app.page("/route")` functions,
`with app.page("/route"):` blocks and modules with `ROUTE` and `build()` (the
generated form). Loops, conditionals, callbacks (`on_click=...`), computed values
and unknown keywords are reported with file and line; that page stays in code.
Writing needs a project without `design/` whose generated `ui/` files do not exist
yet. The new `<package>/ui/` modules are not wired into your application module:
use `register(app)` from them when you switch, or keep your own pages.
