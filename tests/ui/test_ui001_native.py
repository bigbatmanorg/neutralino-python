"""UI-001 on the real runtime: per-row action visibility (``RowAction(when=)``)
and ``ui.Window.close()`` for secondary and main windows (remediation R1.07)."""

from __future__ import annotations

import asyncio
from pathlib import Path

import pytest

from neutralino import ui
from tests.support import native
from tests.ui.support import drive, until
from tests.ui.test_p00_native import make_app, mounted

pytestmark = [pytest.mark.native, pytest.mark.e2e]


async def test_row_action_when_and_window_close(sandbox: native.Sandbox, runtime_bin: Path) -> None:
    app = make_app(sandbox, runtime_bin)
    got: list[tuple[str, object]] = []
    with app.page("/"):
        table = ui.DataTable(
            columns=[{"key": "name"}],
            rows=[{"id": 1, "name": "docs", "is_dir": True}, {"id": 2, "name": "a.txt"}],
            row_actions=[ui.RowAction("open", "Open", when="is_dir"), ui.RowAction("info")],
            on_row_action=lambda ev: got.append((ev.action, ev.key)),
        )

    @app.page("/second")
    def second() -> None:
        ui.Text("second window")

    await app.start()
    try:
        s0 = await mounted(app)
        assert await drive(s0, "rowActions", id=table.id, key=1) == ["open", "info"]
        assert await drive(s0, "rowActions", id=table.id, key=2) == ["info"]
        await drive(s0, "clickRowAction", id=table.id, key=1, action="open")
        await until(lambda: got == [("open", 1)])

        w = await app.window("/second", title="Second")
        s1 = await mounted(app, w)
        await w.close()
        assert w.closed and s1.closed and not s1.live
        assert w.native is not None and w.native.closed
        await w.close()  # idempotent
        assert not s0.closed  # the main window is unaffected

        # The main window: run() returns, as when the user closes it.
        runner = asyncio.ensure_future(app.run())
        await asyncio.sleep(0)
        await app.main_window.close()
        await asyncio.wait_for(runner, 30)
        assert app.native.state.name == "STOPPED"
    finally:
        await app.shutdown()
