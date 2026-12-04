"""P06.03 workspace reference applications orders, dashboard, reports, settings, system
(``examples/workspace/<name>/app.py``) on the real runtime.

Each app is loaded from its file and its ``build(app)`` page is driven in a real window under
the private Xvfb the way a user would (click, type, choose, confirm); the assertions are
observable effects: text in the page, sqlite rows, a validation message on a field, a
refused action, an exported file. Every app owns its data in a temp dir.
"""

from __future__ import annotations

import importlib.util
import json
import os
import sys
from pathlib import Path
from types import ModuleType

import pytest

from neutralino import ui
from tests.support import native
from tests.ui.support import drive, until
from tests.ui.test_native_examples_native import (
    answer_confirm,
    click,
    enter,
    make_app,
    running,
    shown,
    stub_answer,
    wait_shown,
)

pytestmark = [pytest.mark.native, pytest.mark.e2e]

REPO = Path(__file__).resolve().parents[2]


def load_workspace(rel: str) -> ModuleType:
    """Import ``examples/<rel>/app.py`` as written (nothing runs on import)."""
    name = rel.split("/")[-1]
    spec = importlib.util.spec_from_file_location(
        f"ws_b_{name}", REPO / "examples" / rel / "app.py"
    )
    assert spec is not None and spec.loader is not None
    mod = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = mod
    spec.loader.exec_module(mod)
    return mod


async def row_keys(w: ui.Window, table: ui.Component) -> list[str]:
    return await drive(w.session, "tableRows", id=table.id)


async def wait_rows(w: ui.Window, table: ui.Component, want: list[str]) -> None:
    last: list[str] = []

    async def seen() -> bool:
        nonlocal last
        last = await row_keys(w, table)
        return last == want

    try:
        await until(seen, timeout=15)
    except TimeoutError:
        raise AssertionError(f"rows {last}, wanted {want}") from None


async def wait_error(w: ui.Window, comp: ui.Component, want: str) -> None:
    """Wait until the input shows ``want`` as its error message (``None`` or text)."""
    last: str | None = None

    async def seen() -> bool:
        nonlocal last
        last = await drive(w.session, "fieldError", id=comp.id)
        return last is not None and want in last

    try:
        await until(seen, timeout=15)
    except TimeoutError:
        raise AssertionError(f"field error {last!r}, wanted {want!r}") from None


async def set_number(w: ui.Window, comp: ui.Component, n: int) -> None:
    """Type a number into a NumberInput and wait until Python holds it."""
    await drive(w.session, "setText", id=comp.id, text=str(n))
    await until(lambda: comp.value == n, timeout=10)


async def choose(w: ui.Window, comp: ui.Select, label: str, value: str) -> None:
    """Choose an option of a Select as a user does and wait until Python holds its value."""
    await drive(w.session, "chooseOption", id=comp.id, label=label)
    try:
        await until(lambda: comp.value == value, timeout=10)
    except TimeoutError:
        raise AssertionError(f"{label!r}: Python holds {comp.value!r}") from None


async def confirm(w: ui.Window, yes: bool) -> None:
    """Answer the table's own confirmation (row action ``confirm=``)."""
    await drive(w.session, "waitSelector", selector="[data-ui-confirm-text]")
    await drive(
        w.session, "clickSelector", selector=f'[data-ui-confirm="{"ok" if yes else "cancel"}"]'
    )


# ===================================================================== orders
async def test_orders_filter_refused_transition_and_new_order(
    sandbox: native.Sandbox, runtime_bin: Path, tmp_path: Path
) -> None:
    ex = load_workspace("workspace/orders")
    app = make_app(sandbox, runtime_bin, "orders", width=1000, height=900)
    c = ex.build(app, tmp_path / "orders.db")
    store, table = c["store"], c["table"]
    async with running(app) as w:
        s = w.session
        await drive(s, "waitRowKey", id=table.id, key="ORD-1008")
        # the status filter carries a count per status and narrows the table
        seg = await shown(w, c["segments"])
        assert "all (8)" in seg and "shipped (1)" in seg and "pending (2)" in seg
        await drive(s, "clickText", selector="label", text="shipped (1)")
        await wait_rows(w, table, ["ORD-1003"])
        # a row click shows that order's history as a timeline
        await drive(s, "clickSelector", selector='tr[data-row-key="ORD-1003"] td')
        await wait_shown(w, c["history"], "ORD-1003: shipped")
        assert "Moved to paid" in await shown(w, c["history"])
        # cancelling a shipped order is refused by Python after the confirmation
        await drive(s, "clickRowAction", id=table.id, key="ORD-1003", action="cancel")
        await confirm(w, True)
        await wait_shown(
            w, c["status"], "refused: An order that is shipped cannot become cancelled"
        )
        assert store.by_number("ORD-1003")["status"] == "shipped"
        # declining the confirmation changes nothing; confirming advances and records history
        await drive(s, "clickRowAction", id=table.id, key="ORD-1003", action="advance")
        await confirm(w, False)
        assert store.by_number("ORD-1003")["status"] == "shipped"
        await drive(s, "clickRowAction", id=table.id, key="ORD-1003", action="advance")
        await confirm(w, True)
        await wait_shown(w, c["status"], "ORD-1003 is now delivered")
        assert store.by_number("ORD-1003")["status"] == "delivered"
        await wait_shown(w, c["history"], "ORD-1003: delivered")
        await wait_rows(w, table, [])  # no shipped order is left under the filter
        await wait_shown(w, c["segments"], "delivered (2)")
        # a delivered order has nothing to advance to
        await drive(s, "clickText", selector="label", text="delivered (2)")
        await drive(s, "waitRowKey", id=table.id, key="ORD-1003")
        await drive(s, "clickRowAction", id=table.id, key="ORD-1003", action="advance")
        await confirm(w, True)
        await wait_shown(w, c["status"], "refused: ORD-1003 is delivered")
        await drive(s, "clickText", selector="label", text="all (8)")
        await drive(s, "waitRowKey", id=table.id, key="ORD-1008")

        # new order: an empty draft shows every error on its own field and writes nothing
        await click(w, c["create"])
        await wait_shown(w, c["status"], "not created")
        await wait_error(w, c["customer"], "Choose a customer")
        await wait_shown(w, c["lines_error"], "Add at least one product")
        assert store.counts()["all"] == 8
        # an inactive customer is refused; an over-stock quantity too
        await choose(w, c["customer"], "Edsger Dijkstra", "4")
        await choose(w, c["product"], "Cable set (12.00)", "5")
        await drive(s, "setText", id=c["qty"].id, text="4")
        await until(lambda: c["qty"].value == 4, timeout=10)
        await click(w, c["add_line"])
        await wait_shown(w, c["lines"], "4 x Cable set: 48.00")
        await click(w, c["create"])
        await wait_error(w, c["customer"], "Edsger Dijkstra is inactive")
        await wait_shown(w, c["lines_error"], "Only 3 in stock for Cable set")
        # a valid order is priced by Python (discount, shipping, tax), stored and listed
        await choose(w, c["customer"], "Ada Lovelace", "1")
        await click(w, c["clear"])
        await wait_shown(w, c["lines"], "no lines yet")
        await choose(w, c["product"], "Monitor (219.00)", "3")
        await drive(s, "setText", id=c["qty"].id, text="3")
        await until(lambda: c["qty"].value == 3, timeout=10)
        await click(w, c["add_line"])
        await wait_shown(w, c["lines"], "3 x Monitor: 657.00")
        await wait_shown(
            w, c["totals"],
            "Subtotal 657.00, discount 32.85, shipping 0.00, tax 131.07, total 755.22",
        )  # fmt: skip
        await click(w, c["create"])
        await wait_shown(w, c["status"], "created ORD-1009")
        order = store.by_number("ORD-1009")
        assert (order["status"], order["total"], order["customer_id"]) == ("pending", 755.22, 1)
        assert [p["stock"] for p in store.products() if p["id"] == 3] == [9]
        assert [h["status"] for h in store.history(order["id"])] == ["pending"]
        await wait_shown(w, c["history"], "ORD-1009: pending")
        await drive(s, "waitRowKey", id=table.id, key="ORD-1009")
        await wait_shown(w, c["segments"], "all (9)")
    store.close()


# ================================================================== dashboard
async def test_dashboard_period_cards_charts_and_live_orders(
    sandbox: native.Sandbox, runtime_bin: Path, tmp_path: Path
) -> None:
    ex = load_workspace("workspace/dashboard")
    app = make_app(sandbox, runtime_bin, "dashboard", width=1200, height=900)
    c = ex.build(app, tmp_path / "dash.db", live_delay=0.02)
    store, state = c["store"], c["state"]
    async with running(app) as w:
        s = w.session
        await wait_shown(w, c["period_text"], "(30 days)")
        # the cards show what the database holds for the period, not a canned number
        lo, hi = ex.TODAY - ex.timedelta(days=29), ex.TODAY
        sold = [o for o in store.orders(lo, hi) if o["status"] in ex.SOLD]
        assert state["ov"]["stats"][1]["value"] == len(sold)
        text = await shown(w, c["stats"])
        for want in ("Revenue", "Orders", "Average order", f"{len(sold)}"):
            assert want in text, (want, text)
        pts = await drive(s, "chartPoints", id=c["revenue"].id)
        assert pts["data"] == 30
        # screenshot finding: a donut without a legend does not say which slice is which
        assert await drive(s, "propOf", id=c["by_status"].id, prop="withLegend") is True
        assert "pending" in await shown(w, c["by_status"])
        top = state["ov"]["top_products"][0]["name"]
        assert top in await shown(w, c["top"])
        # a shorter period re-queries Python and redraws every widget
        await drive(s, "clickText", selector="label", text="7 days")
        await wait_shown(w, c["period_text"], "(7 days)")
        assert state["ov"]["days"] == 7
        await until(lambda: _points(w, c["revenue"], 7), timeout=10)
        lo7 = ex.TODAY - ex.timedelta(days=6)
        sold7 = [o for o in store.orders(lo7, hi) if o["status"] in ex.SOLD]
        assert state["ov"]["stats"][1]["value"] == len(sold7) < len(sold)
        # live orders add revenue to the card until stopped; nothing reaches the database
        before = len(store.orders(lo, hi))
        base = state["ov"]["stats"][0]["value"]
        await click(w, c["live"])
        await until(lambda: state["live_orders"] >= 3, timeout=15)
        await click(w, c["live"])
        await wait_shown(w, c["live_text"], "stopped after")
        n = state["live_orders"]
        await w.session.drain()
        assert state["live_orders"] == n >= 3  # the feed really stopped
        assert state["ov"]["stats"][0]["value"] == base  # the live part is added on top
        await wait_shown(w, c["stats"], f"{base + state['live_revenue']:,.2f}")
        assert f"{n} orders" in await shown(w, c["live_text"])
        assert len(store.orders(lo, hi)) == before
    store.close()


async def _points(w: ui.Window, chart: ui.Component, n: int) -> bool:
    return (await drive(w.session, "chartPoints", id=chart.id))["data"] == n


# ==================================================================== reports
async def test_reports_filters_charts_split_and_csv_export(
    sandbox: native.Sandbox, runtime_bin: Path, tmp_path: Path
) -> None:
    ex = load_workspace("workspace/reports")
    app = make_app(
        sandbox, runtime_bin, "reports", ex, extra_routes=("os.setEnv",), width=1300, height=900
    )
    out = tmp_path / "exports"
    c = ex.build(app, tmp_path / "rep.db", out)
    store, state = c["store"], c["state"]
    async with running(app) as w:
        s = w.session
        want = ex.board(store, 90)["summary"]
        await wait_shown(w, c["summary"], f"revenue {want['revenue']:,.2f}")
        await until(lambda: _points(w, c["line"], 90), timeout=10)
        assert "Electronics" in await shown(w, c["category_table"])
        assert await drive(s, "propOf", id=c["donut"].id, prop="withLegend") is True  # legend shown
        assert "web" in await shown(w, c["donut"])  # the legend names the slices
        # each filter re-queries Python and redraws the charts and tables
        await drive(s, "clickText", selector="label", text="30 days")
        await until(lambda: _points(w, c["line"], 30), timeout=10)
        await choose(w, c["category"], "Electronics", "Electronics")
        await choose(w, c["channel"], "web", "web")
        want = ex.board(store, 30, "Electronics", "web")
        await wait_shown(w, c["summary"], f"revenue {want['summary']['revenue']:,.2f}")
        assert (state["days"], state["category"], state["channel"]) == (30, "Electronics", "web")
        table = await shown(w, c["category_table"])
        assert "Electronics" in table and "Office" not in table and "Accessories" not in table
        assert [r["category"] for r in state["board"]["by_category"]] == ["Electronics"]
        assert [r["name"] for r in state["board"]["by_channel"]] == ["web"]
        # the split view resizes from the keyboard and Python holds the new sizes
        handle = f'[data-ui-id="{c["split"].id}"] [role="separator"]'
        await until(lambda: drive(s, "disp_count", selector=handle), timeout=10)
        await drive(s, "disp_key", selector=handle, key="ArrowRight")
        await until(lambda: c["split"].sizes != [62, 38], timeout=10)
        assert c["split"].sizes[0] > 62
        # export: the dialog answer decides the path; Python writes the filtered CSV there
        target = out / "electronics-web.csv"
        await stub_answer(app, str(target))
        await click(w, c["export"])
        await wait_shown(w, c["status"], f"exported 30 days to {target}")
        assert target.read_text() == ex.build_csv(store, 30, "Electronics", "web")
        assert target.read_text().splitlines()[0] == "date,orders,units,revenue"
        # cancelling the dialog writes nothing; an unwritable path is reported
        await stub_answer(app, "")
        await click(w, c["export"])
        await wait_shown(w, c["status"], "export cancelled, nothing written")
        assert [p.name for p in out.iterdir()] == ["electronics-web.csv"]
        await stub_answer(app, str(out / "missing" / "x.csv"))
        await click(w, c["export"])
        await wait_shown(w, c["status"], "could not write")
        assert [p.name for p in out.iterdir()] == ["electronics-web.csv"]
    store.close()


# =================================================================== settings
async def open_tab(w: ui.Window, label: str, first: ui.Component) -> None:
    """Click a tab as a user does and wait until its first control is in the page."""
    await drive(w.session, "clickText", selector='button[role="tab"]', text=label)
    await drive(w.session, "waitExists", id=first.id)


async def test_settings_tabs_validation_persistence_and_reset(
    sandbox: native.Sandbox, runtime_bin: Path, tmp_path: Path
) -> None:
    ex = load_workspace("workspace/settings")
    app = make_app(sandbox, runtime_bin, "settings", width=760, height=720)
    path = tmp_path / "settings.json"
    c = ex.build(app, path)
    settings = c["settings"]

    def saved() -> dict[str, object]:
        return json.loads(path.read_text())

    async with running(app) as w:
        s = w.session
        # profile: a live avatar, errors on the fields, nothing saved until it is valid
        await drive(s, "waitExists", id=c["name"].id)
        await wait_shown(w, c["avatar"], "AM")
        await enter(w, c["name"], "A")
        await wait_shown(w, c["avatar"], "A")
        await enter(w, c["email"], "nope")
        await click(w, c["save_profile"])
        await wait_error(w, c["name"], "2 to 40 characters")
        await wait_error(w, c["email"], "valid e-mail")
        await wait_shown(w, c["profile_status"], "not saved")
        assert not path.exists()
        await enter(w, c["name"], "Grace Hopper")
        await enter(w, c["email"], "grace@example.com")
        await click(w, c["save_profile"])
        await wait_shown(w, c["profile_status"], "saved Grace Hopper")
        await wait_shown(w, c["avatar"], "GH")
        assert saved()["profile"] == {"name": "Grace Hopper", "email": "grace@example.com"}
        # security: Python scores the strength while typing; a wrong change is refused field by field
        await open_tab(w, "Security", c["current"])
        await enter(w, c["new"], "weak")
        await wait_shown(w, c["checklist"], "[x] Includes lowercase letter")
        assert "[ ] At least 8 characters" in await shown(w, c["checklist"])
        await until(lambda: c["strength"].get_prop("value") < 100, timeout=10)
        await enter(w, c["current"], "wrong")
        await enter(w, c["confirm"], "different")
        await click(w, c["change"])
        await wait_error(w, c["current"], "Current password is wrong")
        await wait_error(w, c["new"], "Missing: at least 8 characters")
        await wait_error(w, c["confirm"], "Passwords do not match")
        await wait_shown(w, c["security_status"], "password not changed")
        assert settings.password_changed is None
        await enter(w, c["current"], ex.DEMO_PASSWORD)
        await enter(w, c["new"], "Better#2027")
        await until(lambda: c["strength"].get_prop("value") == 100, timeout=10)
        await enter(w, c["confirm"], "Better#2027")
        await click(w, c["change"])
        await wait_shown(w, c["security_status"], "password changed 20")
        await until(lambda: c["new"].value == "", timeout=10)
        assert "Better#2027" not in path.read_text() and saved()["password_changed"]
        # notifications: a switch saves at once
        await open_tab(w, "Notifications", c["panel"])
        await drive(
            s,
            "clickSelector",
            selector=f'[data-ui-id="{c["panel"].id}"] input[type="checkbox"]',
            index=2,
        )  # the third switch: Inbox messages
        await wait_shown(w, c["notify_status"], "3 of 4 notifications on")
        assert saved()["notifications"] == {
            "inbox": True, "orders": True, "reports": False, "tasks": True,
        }  # fmt: skip
        # appearance: a bad accent colour is refused, a good one is stored lower-case
        await open_tab(w, "Appearance", c["accent"])
        await drive(s, "clickText", selector="label", text="dark")
        await enter(w, c["accent"], "red")
        await click(w, c["save_appearance"])
        await wait_error(w, c["accent"], "Use #rrggbb")
        assert saved()["appearance"] == ex.defaults()["appearance"]
        await enter(w, c["accent"], "#FF0000")
        await click(w, c["save_appearance"])
        await wait_shown(w, c["appearance_status"], "saved dark, blue, #ff0000")
        assert saved()["appearance"] == {
            "color_scheme": "dark", "primary": "blue", "accent": "#ff0000",
        }  # fmt: skip
        # advanced: the raw config is all-or-nothing; reset asks first
        await open_tab(w, "Advanced", c["config"])
        await enter(w, c["config"], '{"language": "xx", "extra": 1}')
        await click(w, c["save_config"])
        await wait_error(w, c["config"], "language: One of: en, de, fr")
        await wait_shown(w, c["advanced_status"], "config not saved")
        assert saved()["config"] == ex.DEFAULT_CONFIG
        await enter(w, c["config"], "{broken")
        await click(w, c["save_config"])
        await wait_error(w, c["config"], "Not valid JSON")
        await enter(w, c["config"], '{"language": "de", "autosave_minutes": 10}')
        await click(w, c["save_config"])
        await wait_shown(w, c["advanced_status"], "config saved")
        assert saved()["config"] == {**ex.DEFAULT_CONFIG, "language": "de", "autosave_minutes": 10}
        assert ex.Settings(path).config["language"] == "de"  # a new process would read it back
        await click(w, c["reset"])
        await answer_confirm(w, False)
        await wait_shown(w, c["advanced_status"], "reset cancelled")
        assert path.exists() and settings.profile["name"] == "Grace Hopper"
        await click(w, c["reset"])
        await answer_confirm(w, True)
        await wait_shown(w, c["advanced_status"], "data reset to defaults")
        assert not path.exists() and settings.profile == ex.defaults()["profile"]
        await wait_shown(w, c["config"], '"language": "en"')


# ===================================================================== system
async def test_system_live_runtime_jobs_and_log(
    sandbox: native.Sandbox, runtime_bin: Path, tmp_path: Path
) -> None:
    ex = load_workspace("workspace/system")
    app = make_app(sandbox, runtime_bin, "system", ex, width=900, height=1000)
    c = ex.build(app, tmp_path / "sys", interval=0.25, job_delay_ms=10)
    state = c["state"]
    async with running(app) as w:
        s = w.session
        # runtime facts: Python's own and the ones the native calls return
        pid = await app.native.app.get_process_id()
        await wait_shown(w, c["info"], f"runtime pid: {pid}")
        text = await shown(w, c["info"])
        assert f"python: {sys.version.split()[0]} (pid {os.getpid()})" in text
        assert "application id: " in text and "None" not in text
        # live: samples arrive on their own; the history stays bounded; pause really stops them
        await until(lambda: state["samples"] >= 3, timeout=15)
        await until(lambda: _points(w, c["chart"], len(state["history"])), timeout=10)
        last = state["history"][-1]
        assert 0 <= last["memory"] <= 100 and last["memory"] > 0
        await wait_shown(w, c["mem_ring"], "%")
        await click(w, c["pause"])
        await wait_shown(w, c["live_text"], "paused after")
        n = state["samples"]
        await w.session.drain()
        assert state["samples"] == n and len(state["history"]) <= ex.HISTORY
        await click(w, c["pause"])
        await until(lambda: state["samples"] > n, timeout=15)
        # jobs: a bad request is refused on its field; a run finishes and is saved
        await set_number(w, c["steps"], 0)
        await click(w, c["start"])
        await wait_error(w, c["steps"], "1 to 100")
        await wait_shown(w, c["jobs_status"], "not started")
        assert not (c["root"] / "last-run.json").exists()
        await set_number(w, c["steps"], 5)
        await set_number(w, c["jobs"], 2)
        await click(w, c["start"])
        await wait_shown(w, c["jobs_status"], "all jobs done")
        saved = json.loads((c["root"] / "last-run.json").read_text())
        assert [j["state"] for j in saved["jobs"]] == ["done", "done"]
        assert [j["step"] for j in saved["jobs"]] == [5, 7]
        table = await shown(w, c["jobs_table"])
        assert "5 / 5" in table and "7 / 7" in table
        # cancel stops every job and leaves the saved run untouched
        await set_number(w, c["steps"], 100)
        await click(w, c["start"])
        await until(lambda: any(j["step"] > 2 for j in state["jobs"]), timeout=15)
        await click(w, c["cancel"])
        await wait_shown(w, c["jobs_status"], "run cancelled")
        assert all(j["state"] == "cancelled" for j in state["jobs"])
        await wait_shown(w, c["jobs_table"], "cancelled")
        assert json.loads((c["root"] / "last-run.json").read_text()) == saved
        # log: validated writes, a level filter
        await enter(w, c["message"], "x" * 201)
        await click(w, c["write"])
        await wait_error(w, c["message"], "At most 200 characters")
        await wait_shown(w, c["log_status"], "not written")
        before = len(c["feed"].records)
        await choose(w, c["level"], "WARNING", "WARNING")
        await enter(w, c["message"], "disk almost full")
        await set_number(w, c["count"], 2)
        await click(w, c["write"])
        await wait_shown(w, c["log_status"], "wrote 2 WARNING record(s)")
        assert len(c["feed"].records) == before + 2
        await wait_shown(w, c["log"], "WARNING disk almost full")
        assert "all jobs done" in await shown(w, c["log"])
        await drive(s, "clickText", selector="label", text="ERROR")
        await wait_shown(w, c["log"], "no records")
        await drive(s, "clickText", selector="label", text="WARNING")
        await wait_shown(w, c["log"], "disk almost full")
        assert "all jobs done" not in await shown(w, c["log"])  # INFO is below the filter
        c["stop"]()
