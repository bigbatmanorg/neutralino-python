"""Optimistic updates: change the UI first, ask Python second, roll back on failure.

Run: uv run python examples/patterns/optimistic_updates.py

A ``ui.Switch`` per row. Toggling it shows the new value at once (the page is
the source of the optimistic value); Python then tries to save it. On success
the *server row* (with its new ``revision``) replaces whatever the page showed;
on failure the switch is put back to the stored value and an error is shown.
Revisions let the save reject stale writes: a save carries the revision it was
based on and fails with ``CONFLICT`` when the stored row moved on.
"""

from __future__ import annotations

import asyncio
from dataclasses import dataclass, replace

from neutralino import RpcError, ui


@dataclass(frozen=True)
class Row:
    key: str
    label: str
    enabled: bool
    revision: int = 0


class Store:
    """The authoritative rows. ``fail_next`` injects a failure for demos and tests."""

    def __init__(self, rows: list[Row], delay: float = 0.05) -> None:
        self.rows = {r.key: r for r in rows}
        self.delay = delay
        self.fail_next: str | None = None
        self.forced: dict[str, bool] = {}  # server-side policy that overrides the request
        self.saves: list[tuple[str, bool, int]] = []

    async def save(self, key: str, enabled: bool, base_revision: int) -> Row:
        await asyncio.sleep(self.delay)  # the "network"
        self.saves.append((key, enabled, base_revision))
        if self.fail_next:
            msg, self.fail_next = self.fail_next, None
            raise RpcError("SAVE_FAILED", msg)
        row = self.rows[key]
        if row.revision != base_revision:
            raise RpcError("CONFLICT", f"{key} changed (now revision {row.revision})")
        saved = replace(row, enabled=self.forced.get(key, enabled), revision=row.revision + 1)
        self.rows[key] = saved
        return saved


def build(
    app: ui.Application | ui.AsyncApplication, store: Store | None = None
) -> tuple[Store, dict[str, ui.Switch], ui.State[str]]:
    store = store or Store([Row("wifi", "Wi-Fi", False), Row("bt", "Bluetooth", True)])
    switches: dict[str, ui.Switch] = {}
    message: ui.State[str] = ui.State("")

    with app.page("/"), ui.Stack(gap="sm"):
        ui.Title("Optimistic updates", order=3)
        notice = ui.Text()
        message.bind(notice, "text")
        for row in store.rows.values():

            async def on_change(ev: ui.ChangeEvent[bool], key: str = row.key) -> None:
                wanted = bool(ev.value)  # already shown in the page: the optimistic value
                current = store.rows[key]
                try:
                    saved = await store.save(key, wanted, current.revision)
                except RpcError as err:
                    switches[key].update(checked=store.rows[key].enabled)  # roll back
                    message.set(f"{current.label}: {err.message}")
                    return
                switches[key].update(checked=saved.enabled)  # the server row wins
                message.set(f"{saved.label} saved (revision {saved.revision})")

            switches[row.key] = ui.Switch(label=row.label, checked=row.enabled, on_change=on_change)
    return store, switches, message


def main() -> None:
    app = ui.Application(title="Optimistic updates", width=420, height=300)
    build(app)
    app.run()


if __name__ == "__main__":
    main()
