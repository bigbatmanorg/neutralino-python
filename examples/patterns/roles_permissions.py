"""Roles and permissions that Python enforces; the page only reflects them.

Run: uv run python examples/patterns/roles_permissions.py

The role is Python state (in a real application it comes from the sign-in).
The UI follows it: a viewer sees disabled buttons and no admin panel. That is
convenience, not security: every write handler calls ``require`` again, and the
same functions are exposed to the page with ``@app.expose``, so a page that
skips the UI (a forged click, ``backend.invoke("delete_note", ...)``) is refused
with ``RpcError("FORBIDDEN")`` and the data stays unchanged.
"""

from __future__ import annotations

from typing import Any

from neutralino import RpcError, ui

PERMISSIONS: dict[str, frozenset[str]] = {
    "viewer": frozenset({"read"}),
    "editor": frozenset({"read", "write"}),
    "admin": frozenset({"read", "write", "delete"}),
}


def require(role: str, permission: str) -> None:
    """The check every handler runs, whatever the UI showed."""
    if permission not in PERMISSIONS.get(role, frozenset()):
        raise RpcError("FORBIDDEN", f"role {role!r} may not {permission}")


def build(app: ui.Application | ui.AsyncApplication) -> dict[str, Any]:
    role: ui.State[str] = ui.State("viewer")
    notes: list[str] = ["first note"]

    @app.expose()
    def add_note(text: str) -> int:
        """Page-callable write: ``backend.invoke('add_note', {text})``."""
        require(role.value, "write")
        notes.append(text)
        return len(notes)

    @app.expose()
    def delete_note(index: int) -> int:
        require(role.value, "delete")
        notes.pop(index)
        return len(notes)

    with app.page("/"), ui.Stack(gap="sm"):
        ui.Title("Roles and permissions", order=3)
        who = ui.SegmentedControl(
            data=list(PERMISSIONS),
            value="viewer",
            on_change=lambda ev: role.set(str(ev.value)),
        )
        listing = ui.Text()
        status = ui.Text("ready", dimmed=True)
        with ui.Group():
            add = ui.Button("Add note")
            remove = ui.Button("Delete last note", color="red")
        admin_panel = ui.Paper(with_border=True, p="sm")
        with admin_panel:
            ui.Text("Admin only: audit trail")

        def attempt(action: str, run: Any) -> None:
            try:
                run()
            except RpcError as err:  # the same error a page would get
                status.update(text=f"{err.code}: {action} refused")
                return
            listing.update(text=" | ".join(notes) or "no notes")
            status.update(text=f"{action} done")

        def on_add(ev: ui.Event) -> None:
            attempt("add", lambda: add_note(f"note {len(notes) + 1}"))

        def on_remove(ev: ui.Event) -> None:
            attempt("delete", lambda: delete_note(len(notes) - 1))

        add.on("click", on_add)
        remove.on("click", on_remove)

        def reflect(r: str) -> None:
            perms = PERMISSIONS[r]
            add.update(disabled="write" not in perms)
            remove.update(disabled="delete" not in perms)
            admin_panel.update(visible=r == "admin")

        role.subscribe(reflect, immediate=True)
        listing.update(text=" | ".join(notes))
    return {
        "role": role, "notes": notes, "who": who, "add": add, "remove": remove,
        "listing": listing, "status": status, "admin_panel": admin_panel,
    }  # fmt: skip


def main() -> None:
    app = ui.Application(title="Roles and permissions", width=480, height=360)
    build(app)
    app.run()


if __name__ == "__main__":
    main()
