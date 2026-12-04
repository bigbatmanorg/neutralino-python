# SQLite CRUD: an editable, filterable, virtualized table over 100 000 synthetic rows

A `neutralino.ui` app. Only Python opens the SQLite file. `ui.DataTable(provider=...,
virtual=True)` renders the rows in view and asks Python for one bounded window at a time
(offset/limit, a whitelisted sort column, the search box and the per-column filters on Name
and Category as bound SQL parameters); the page never holds the 100 000 rows. Create with a
validated form, update with inline cell edits (Name, Qty; checked again in Python), delete
with a row action that asks first. Pure Python, no Node.js.

## Run

```sh
neutralino runtime install        # once: the pinned Neutralino runtime
python app.py items.db            # a database file that persists between runs
python app.py                     # or: a fresh temporary database
```

## Build

```sh
neutralino build                  # portable app in dist/<folder name>/, start it with run.sh
```

## Expected output

A window titled `Inventory` with the add form (Name, Category, Qty, `Add item`),
`100,000 items` and the table starting with `item 000000` (`hardware`, `0`). Adding a row
prints `added #100001`; an empty name prints `not added: the name is empty`; editing a Qty
to `-1` prints `not saved: the quantity must be between 0 and 1,000,000`; deleting asks
`Delete <name>?`.

## Test

From the installed wheel: `tests/integration/test_examples_installed.py` (window, total and
the first virtual rows). The same store and table contract over 100 000 rows (paged
variant): `tests/ui/test_patterns_p06_native.py::test_sqlite_crud_and_bounded_pages_over_100k_rows`.
