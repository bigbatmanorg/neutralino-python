# Tables and CRUD

## The provider contract

`ui.DataTable(provider=fn)`: `fn(query: ui.TableQuery)` returns `ui.TablePage(rows, total)`, a list of
row mappings, or an awaitable of either. `TableQuery` has `offset`, `limit`, `sort`, `direction`
(`"asc"`/`"desc"`), `search` and `filters`. Only the visible window travels to the page
(`UiLimits.max_query_rows`, 1000, bounds it). The table checks events against its declared columns and actions:
sort and filter only on sortable/filterable columns, `row_action` only for declared actions, `cell_edit`
only on editable columns (value typed by the column kind). Row keys are strings or safe integers; set
`row_key="id"`.

Rules for your provider: cap `limit`, whitelist `sort` against column names (never interpolate it into
SQL otherwise), escape `LIKE` patterns, return `total` for paging, hold a lock around a shared
`sqlite3` connection (`examples/patterns/sqlite.py` does all four).

## Columns and actions

```python
from neutralino import ui

columns = [
    ui.Column("id", "ID", kind="number", sortable=True),
    ui.Column("name", "Name", sortable=True, editable=True),
    ui.Column("qty", "Qty", kind="number", sortable=True, editable=True),
]
actions = [ui.RowAction("delete", "Delete", color="red", confirm="Delete {name}?")]
table = ui.DataTable(
    columns=[c.to_json() for c in columns],
    row_actions=[a.to_json() for a in actions],
    rows=[{"id": 1, "name": "Bolt", "qty": 3}],  # small data; or provider=fn for big data
    row_key="id",
)
```

`ui.Column(key, title=None, kind="text", sortable=False, filter=None, options=(), editable=False,
width=None, align=None)`: `kind` is one of `text`, `number`, `boolean`, `date`, `badge` (it formats the
cell and types inline edits); `filter` is `text` (contains) or `select` (equals one of `options`).

`confirm` text is filled in the page with the row's values as plain text. `RowAction("open",
when="is_dir")` shows the button only on rows whose `is_dir` field is truthy; with local `rows`
Python also rejects the action on other rows (with a `provider`, check in the handler). A table that
declares row actions without an `on_row_action` handler logs a warning once: clicks would do nothing. `ui.blocks.TableBlock` and
`ui.blocks.UsersTable` are ready-made variants (selection, roles, add/save/remove events;
`examples/workspace/customers/app.py` uses `TableBlock(variant="selection", provider=..., row_key="id")`).

## CRUD flow

```python
def edited(ev: ui.TableEvent) -> None:  # on_cell_edit
    item_id, column, value = ev.keys[0], str(ev.column), ev.value
    ok = store.update(int(item_id), column, value)  # validate again: the page is advisory
    table.refresh()  # re-query the provider


def acted(ev: ui.RowActionEvent) -> None:  # on_row_action
    if ev.action == "delete" and store.delete(int(ev.key)):
        table.refresh()


def added(ev: ui.SubmitEvent) -> None:  # Form on_submit: ev.values is validated and nested
    store.add(str(ev.values["name"]).strip(), int(ev.values["qty"]))
    table.refresh()
```

Wire them with `on_cell_edit=edited`, `on_row_action=acted` and `with ui.Form(on_submit=added):` around named
`ui.TextInput(name="name", required=True)` and `ui.NumberInput(name="qty", min=0)`. After the write, reflect the
outcome in a status `ui.Text`. Source: `examples/patterns/sqlite.py`; the `crud-sqlite` template
(`neutralino init DIR --template crud-sqlite`) is this pattern as a project, with its tests.

Testing: there is no public way to submit a `ui.Form` without a window. Put each handler's work in a
plain function that takes what the event carries (`add_contact(store, ev.values)`,
`edit_cell(store, key, column, value)`) and test that function with a dict of values; the handler only
calls it and updates the page. The real submission (focus, typing, Enter) is checked in the window.

Server-driven variant (columns and actions as plain data, registered provider and actions, nothing
evaluated): `examples/patterns/dynamic_table.py`; forms from a schema: `dynamic_form.py`
(`ui.Form.from_schema`).

## Edit dialog pattern

Open a `ui.Drawer`/`ui.Modal` on `on_row_click`, fill a form's fields by assigning `.value`, submit with `ui.Form`
and `on_submit`. `form.reset()` returns fields to their initial values, `form.dirty` tells whether anything changed,
`form.set_errors({"email": "already used"})` shows a server-side failure on one field
(`examples/workspace/customers`, `tasks`, `calendar`).

## Pitfalls

- A row action or edit for a row that was deleted meanwhile: re-read, handle `None`, tell the user.
- Optimistic UI needs a rollback path (`examples/patterns/optimistic_updates.py`).
- Do not rely on `ev.value` types for numbers from untrusted pages: convert and bound them in Python.
