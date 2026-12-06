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

### Drafts and changes on disk

Unsaved work is kept in `.neutralino/designer/draft.json` (ignored by Git) at
every change. If the Designer is closed or killed before saving, opening the
project again offers to restore or discard the draft; nothing else can be edited
until you decide. When `design/project.json` changes on disk (another Designer, a
`git pull`), the Designer says so; reload, or save your changes, which is refused
if they would overwrite the other change.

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
