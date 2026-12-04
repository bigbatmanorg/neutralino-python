# Components and the tree

Every component is a PascalCase class in `ui` with snake_case keyword arguments, typed and
validated against its contract. The contracts ship in the package; read them with the CLI:

```bash
neutralino components list                 # name, family, description (about 245 in this version)
neutralino components describe Select      # props with kinds and allowed values, events, slots
neutralino components describe Select --json
```

Families (from `components list`): layout, typography, display, buttons, inputs, inputs-choice,
inputs-advanced, dates, forms, feedback, navigation, overlays, overlays-extra, charts, schedule,
editors, extensions, misc, icons. The same reference is the offline `reference/components.md` of
the installed docs.

## Common to every component

`id` (read-only), `visible`, `classes`, `styles`, `aria_label`, `visible_from`/`hidden_from`
(breakpoints), `update(**props)` (atomic), `on(event, handler)` (returns a subscription you can
dispose), `remove()`, `children` (read-only view), `focus()`, `scroll_into_view()`.

Handlers are the `on_<event>` keyword (`on_click`, `on_change`, `on_submit`, `on_row_action`).
Inputs also take `validator=` and `sync=` (`change`, `debounce`, `blur`).

## Building

```python
from neutralino import ui

app = ui.Application(title="Tree", profile="restricted")
with app.page("/"):
    with ui.Stack(gap="sm") as stack:
        ui.Title("Items", order=3)
        row = ui.Group()
        ui.Button("Add")

with ui.detached():  # constructed but not attached to the open container
    note = ui.Text("later")
note.move_to(stack)  # explicit attach (also: stack.add(note))
```

- Context managers attach children to the innermost open container of the page being built.
  Construct detached with `ui.detached()` (a context
  manager) and attach later with `parent.add(child)` or `child.move_to(parent)`.
- A component has one parent; attaching twice or creating a cycle is refused.
- Slots such as `left_section`/`right_section` take a component as keyword argument.
- Containers expose `add`, `clear`, `children`, `walk()`.
- Props with `UNSET` mean "not specified"; `None` is an explicit null only where the contract says
  `nullable`.

## Tables and charts

- `ui.Table` renders static `data`; `ui.DataTable` takes `columns`, `rows` or a `provider`
  (`TableQuery` -> `TablePage`), `page_size`, `selection`, `row_actions`, and events
  `on_row_click`, `on_row_action`, `on_cell_edit`, `on_sort`, `on_selection_change`.
  Columns are `ui.Column(key, title, kind, sortable, editable, ...)`, actions `ui.RowAction(...)`;
  serialize both with `.to_json()` (as `examples/patterns/sqlite.py` does).
- Charts (`ui.LineChart`, `ui.BarChart`, `ui.DonutChart`, ...) take data props as listed by
  `components describe`; update by assigning a new data list, not by mutating the old one.

## Custom and trusted content

`ui.CustomComponent(name, props=..., on_event=..., on_error=...)` mounts a JS or React adapter
registered in the page (see neutralino-frontend). `ui.Html(text)` sanitises; `ui.Html(text,
trusted=True)` and `ui.HtmlFile(path)` are for markup you wrote and cannot run scripts or inline
handlers under the page CSP.

## Pitfalls

- Do not copy a prop name from the Mantine docs: the contract is authoritative (`full_width`, not
  `fullWidth`; `left_section`, not `leftSection`).
- Changing a list prop in place does nothing; assign a new list or call `update(...)`.
- Dozens of single updates in a loop are many patches; wrap them in `with app.batch():`.
