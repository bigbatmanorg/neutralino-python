"""Server-driven table: columns and row actions from configuration.

The table's layout (columns, sort/filter options, row actions with
confirmation templates, page size) is plain data; the data comes from a
*registered* Python provider answered in bounded pages (paging, sort, search
and a role filter run in Python; only the visible page travels to the
window), and row actions go to a *registered* action. The confirm text
("Delete {name}?") is filled in the page with the row's values as plain text.

Run: ``uv run python examples/patterns/dynamic_table.py``
"""

from __future__ import annotations

from typing import Any

from neutralino import ui

TOTAL = 5_000
ROLES = ["admin", "editor", "viewer"]

CONFIG: dict[str, Any] = {
    "type": "DataTable",
    "key": "people",
    "provider": "people",
    "props": {
        "columns": [
            {"key": "id", "title": "ID", "kind": "number", "sortable": True, "width": 80},
            {"key": "name", "title": "Name", "sortable": True},
            {"key": "role", "title": "Role", "kind": "badge", "filter": "select", "options": ROLES},
            {"key": "active", "title": "Active", "kind": "boolean"},
        ],
        "row_actions": [
            {"action": "promote", "label": "Promote"},
            {"action": "delete", "label": "Delete", "color": "red", "confirm": "Delete {name}?"},
        ],
        "page_size": 20,
        "searchable": True,
        "selection": "multiple",
    },
    "on": {"row_action": "people.row_action"},
}


class People:
    """A synthetic directory: rows are computed per requested window."""

    def __init__(self, total: int = TOTAL) -> None:
        self.total = total
        self.deleted: set[int] = set()
        self.promoted: set[int] = set()
        self.queries: list[ui.TableQuery] = []

    def row(self, i: int) -> dict[str, Any]:
        role = "admin" if i in self.promoted else ROLES[i % 3]
        return {"id": i, "name": f"Person {i}", "role": role, "active": i % 4 != 0}

    def provider(self, q: ui.TableQuery) -> ui.TablePage:
        self.queries.append(q)
        ids: list[int] | range = range(1, self.total + 1)
        if self.deleted:
            ids = [i for i in ids if i not in self.deleted]
        role = q.filters.get("role")
        if role:
            ids = [i for i in ids if self.row(i)["role"] == role]
        if q.search:
            needle = q.search.lower()
            ids = [i for i in ids if needle in f"person {i}"]
        if q.sort in ("id", "name") and q.direction == "desc":
            ids = list(reversed(ids))
        window = ids[q.offset : q.offset + q.limit]
        return ui.TablePage(rows=[self.row(i) for i in window], total=len(ids))


def build(people: People | None = None) -> tuple[ui.DataTable, People, list[tuple[str, Any]]]:
    data = people or People()
    log: list[tuple[str, Any]] = []
    tables: list[ui.DataTable] = []
    actions = ui.schema.Actions()
    actions.add_provider("people", data.provider)

    def on_row_action(ev: ui.schema.ActionEvent) -> None:
        assert isinstance(ev.event, ui.RowActionEvent)
        action, key = ev.event.action, int(ev.event.key)
        log.append((action, key))
        if action == "delete":
            data.deleted.add(key)
        elif action == "promote":
            data.promoted.add(key)
        tables[0].refresh()  # the page re-queries the visible page

    actions.add("people.row_action", on_row_action)
    tree = ui.schema.build(CONFIG, actions=actions)
    table = tree.refs["people"]
    assert isinstance(table, ui.DataTable)
    tables.append(table)
    return table, data, log


def main() -> None:
    app = ui.Application(title="Dynamic table", width=1000, height=800)
    with app.page("/"), ui.Stack():
        ui.Title("People", order=2)
        build()
    app.run()


if __name__ == "__main__":
    main()
