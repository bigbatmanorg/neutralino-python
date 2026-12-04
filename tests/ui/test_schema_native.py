"""P04.08 server-driven UI on the real runtime (WebKitGTK under a private Xvfb).

The four pattern examples (examples/patterns/dynamic_form.py,
dynamic_table.py, dynamic_dashboard.py, content_blocks.py) are imported as
written and rendered in one window: dynamic render from validated schemas,
round trips to registered actions, live widget updates, bounded table pages,
sanitized content and unknown-type placeholders.
"""

from __future__ import annotations

import asyncio
import importlib.util
from pathlib import Path
from types import ModuleType
from typing import Any

import pytest

from neutralino import ui
from neutralino.ui._forms import collect
from neutralino.ui._session import WindowSession
from tests.support import native
from tests.ui.support import DRIVER, drive, until, wait_driver

pytestmark = [pytest.mark.native, pytest.mark.e2e]
PATTERNS = Path(__file__).resolve().parents[2] / "examples" / "patterns"


def example(name: str) -> ModuleType:
    spec = importlib.util.spec_from_file_location(f"pattern_{name}", PATTERNS / f"{name}.py")
    assert spec is not None and spec.loader is not None
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


async def mount(app: ui.AsyncApplication) -> WindowSession:
    await app.start()
    s = (await app.wait_for_window()).session
    await wait_driver(s)
    await s.drain()
    return s


async def test_dynamic_form_table_dashboard_and_content_blocks(
    sandbox: native.Sandbox, runtime_bin: Path
) -> None:
    dyn_form, dyn_table = example("dynamic_form"), example("dynamic_table")
    dashboard_mod, content = example("dynamic_dashboard"), example("content_blocks")
    app = ui.AsyncApplication(
        title="Schema P04", width=1200, height=1000, runtime=runtime_bin, env=sandbox.env()
    )
    app.add_js_module(DRIVER)
    orders: list[dict[str, Any]] = []
    with app.page("/"), ui.Stack():
        form, _ = dyn_form.build(orders)
        table, people, table_log = dyn_table.build()
        dash = dashboard_mod.build()
        doc, notes = content.build()
    s = await mount(app)
    try:
        await drive(s, "watchQueries")
        # ---------------------------------------------------------- dynamic form
        f = form.fields()
        assert await drive(s, "exists", id=f["company.title"].id) is False  # visible_when
        await drive(s, "type", id=f["name"].id, text="Ada")
        await drive(s, "type", id=f["email"].id, text="ada@example.invalid")
        await drive(s, "clickText", selector=f'[data-ui-id="{f["kind"].id}"] label', text="company")
        await drive(s, "waitExists", id=f["company.title"].id)
        await drive(s, "type", id=f["company.title"].id, text="ACME")
        await drive(s, "type", id=f["company.vat"].id, text="NO12")
        await drive(s, "type", id=f["delivery"].id, text="2025-02-30")
        await drive(s, "submitForm", id=form.id)
        await until(lambda: form.errors.get("company.vat") is not None)
        assert form.errors["company.vat"].message == "Two letters and 6-10 digits"
        assert form.errors["delivery"].code == "date"
        await until(lambda: drive(s, "fieldError", id=f["company.vat"].id))
        # server check (domain) runs once the field rules pass
        await drive(s, "setText", id=f["company.vat"].id, text="NO123456")
        await drive(s, "setText", id=f["delivery"].id, text="2025-03-01")
        await drive(s, "submitForm", id=form.id)
        await until(lambda: form.errors.get("email") is not None)
        assert form.errors["email"].message == "This e-mail domain is not accepted"
        assert orders == []
        # add an order line (list from the schema), then a valid submit
        lines = form.field("lines.0.qty").parent.parent  # FieldListItem -> FieldList
        assert isinstance(lines, ui.FieldList)
        await drive(s, "clickSelector", selector=f'[data-ui-id="{lines.id}"] [data-fl-add]')
        await until(lambda: len(lines.items) == 2)
        qty2 = collect(lines.items[1]).fields["qty"]
        await until(lambda: drive(s, "exists", id=qty2.id))
        await drive(s, "setText", id=qty2.id, text="4")
        await drive(s, "setText", id=f["email"].id, text="ada@acme.org")
        await drive(s, "submitForm", id=form.id)
        await until(lambda: orders, timeout=10)  # the registered action ran
        assert orders[0]["company"] == {"title": "ACME", "vat": "NO123456"}
        assert orders[0]["lines"] == [{"sku": "A-100", "qty": 1}, {"sku": "A-100", "qty": 4}]
        assert orders[0]["delivery"] == "2025-03-01" and orders[0]["kind"] == "company"

        # --------------------------------------------------------- dynamic table
        await drive(s, "waitRowKey", id=table.id, key=1)
        assert len(await drive(s, "visibleRowKeys", id=table.id)) == 20
        await drive(
            s,
            "waitSelector",
            selector=f'[data-ui-id="{table.id}"] [data-ui-total]',
            text="5,000 rows",
        )
        await drive(s, "setFilter", id=table.id, col="role", value="admin")
        await until(lambda: people.queries[-1].filters == {"role": "admin"}, timeout=8)
        await drive(
            s,
            "waitSelector",
            selector=f'[data-ui-id="{table.id}"] [data-ui-total]',
            text="1,666 rows",
        )
        await drive(s, "waitRowKey", id=table.id, key=3)
        await drive(s, "clickRowAction", id=table.id, key=3, action="delete")
        await drive(s, "waitSelector", selector="[data-ui-confirm-text]", text="Delete Person 3?")
        await drive(s, "clickSelector", selector='[data-ui-confirm="ok"]')
        await until(lambda: table_log == [("delete", 3)])
        await drive(
            s,
            "waitSelector",
            selector=f'[data-ui-id="{table.id}"] tbody tr[data-row-key="3"]',
            present=False,
        )
        await drive(
            s,
            "waitSelector",
            selector=f'[data-ui-id="{table.id}"] [data-ui-total]',
            text="1,665 rows",
        )
        wire = await drive(s, "queryLog", id=table.id)
        assert wire and all(
            q["limit"] == 20 and q["rows"] <= 20 and q["bytes"] < 5_000 for q in wire
        )
        assert all(q.limit == 20 for q in people.queries)

        # ------------------------------------------------------- dynamic dashboard
        # ui.blocks.DashboardGrid lays out ui.blocks.StatsCard tiles and schema widgets
        refs, stats = dash.refs, dash.stats
        assert isinstance(dash.grid, ui.blocks.DashboardGrid) and len(dash.grid.tiles) == 6
        assert all(isinstance(c, ui.blocks.StatsCard) for c in stats.values())
        users_text = stats["users"].value_text
        assert users_text is not None and stats["orders"].value_text is not None
        assert await drive(s, "text", id=users_text.id) == "0"
        ph = await drive(s, "selector", selector="[data-ui-error], .mantine-Alert-root")
        assert any("Gauge" in t for t in ph) and len(dash.placeholders) == 1
        await drive(s, "click", id=refs["refresh"].id)  # bound to the registered action
        await drive(s, "waitText", id=users_text.id, text="1,207")
        await drive(s, "click", id=refs["refresh"].id)
        await drive(s, "waitText", id=users_text.id, text="1,214")
        assert await drive(s, "text", id=stats["orders"].value_text.id) == "312"
        assert await drive(s, "text", id=stats["users"].delta_text.id) == "+1%"  # type: ignore[union-attr]
        assert (await drive(s, "chartPoints", id=refs["cpu"].id))["data"] == 2
        cells = await drive(s, "selector", selector=f'[data-ui-id="{refs["top"].id}"] tbody td')
        assert cells == ["api", "42", "db", "14"]

        # ---------------------------------------------------------- content blocks
        assert await drive(s, "count", selector=f'[data-ui-id="{doc.id}"] script') == 0
        assert await drive(s, "count", selector=f'[data-ui-id="{doc.id}"] iframe') == 0
        assert await drive(s, "count", selector=f'[data-ui-id="{doc.id}"] [onerror]') == 0
        assert (
            await drive(s, "count", selector=f'[data-ui-id="{doc.id}"] a[href^="javascript"]') == 0
        )
        texts = " ".join(await drive(s, "selector", selector=f'[data-ui-id="{doc.id}"]'))
        assert (
            "Rich text from the CMS." in texts and "Version 2 brings <b>faster</b> sync." in texts
        )
        assert "pip install --upgrade app" in texts and "Blocked content" in texts
        assert "block of type 'block.poll'" in texts
        assert await drive(s, "pwned") is None  # no injected script or handler ran
        assert notes == [
            "block 8 rejected: root.props.href: executable content (script, javascript: URL or inline handler)",
            "block 9 unknown: poll",
        ]
        await asyncio.sleep(0.1)
        st = await drive(s, "state")
        assert st["errors"] == [], st["errors"]
    finally:
        await app.shutdown()
