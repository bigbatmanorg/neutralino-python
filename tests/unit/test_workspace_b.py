"""Pure Python logic of the workspace reference apps orders, dashboard, reports, settings and
system (``examples/workspace/<name>/app.py``): pricing, transitions, aggregation, validation.

Each module is loaded from its file; nothing runs on import. The native tests
(``test_workspace_b_native.py``) drive the same logic through a real window.
"""

from __future__ import annotations

import importlib.util
import sys
from pathlib import Path
from types import ModuleType

import pytest

REPO = Path(__file__).resolve().parents[2]


def load(name: str) -> ModuleType:
    path = REPO / "examples" / "workspace" / name / "app.py"
    spec = importlib.util.spec_from_file_location(f"ws_b_unit_{name}", path)
    assert spec is not None and spec.loader is not None
    mod = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = mod
    spec.loader.exec_module(mod)
    return mod


# ===================================================================== orders
@pytest.fixture
def orders(tmp_path: Path) -> tuple[ModuleType, object]:
    mod = load("orders")
    return mod, mod.Store(tmp_path / "orders.db")


def test_orders_price_discount_shipping_and_tax(orders: tuple[ModuleType, object]) -> None:
    mod, store = orders
    prods = {p["id"]: p for p in store.products()}  # type: ignore[attr-defined]
    cheap = min(prods.values(), key=lambda p: p["price"])
    small = mod.price([{"product_id": cheap["id"], "qty": 1}], prods)
    assert small["discount"] == 0 and small["shipping"] == mod.SHIPPING
    # tax is charged on the goods (after discount), shipping is added untaxed
    assert small["total"] == round(small["subtotal"] * 1.21 + mod.SHIPPING, 2)
    big = mod.price([{"product_id": cheap["id"], "qty": 1000}], prods)
    assert big["discount"] == round(big["subtotal"] * 0.05, 2) and big["shipping"] == 0
    assert mod.price([], prods)["total"] == 0 and mod.price([], prods)["shipping"] == 0
    # unknown products and quantities below one are ignored
    assert (
        mod.price([{"product_id": 999, "qty": 2}, {"product_id": cheap["id"], "qty": 0}], prods)[
            "lines"
        ]
        == []
    )


def test_orders_validation_reports_every_field(orders: tuple[ModuleType, object]) -> None:
    mod, store = orders
    lines = [{"product_id": 1, "qty": 1}]
    assert mod.validate_order(store, 1, lines, "web", "") == {}
    errs = mod.validate_order(store, None, [], "fax", "x" * 201)
    assert set(errs) == {"customer", "lines", "channel", "note"}
    inactive = next(c for c in store.customers() if not c["active"])  # type: ignore[attr-defined]
    assert "inactive" in mod.validate_order(store, inactive["id"], lines, "web", "")["customer"]
    stock = store.products()[0]["stock"]  # type: ignore[attr-defined]
    over = mod.validate_order(store, 1, [{"product_id": 1, "qty": stock + 1}], "web", "")
    assert f"Only {stock} in stock" in over["lines"]


def test_orders_transitions_refuse_and_record_history(orders: tuple[ModuleType, object]) -> None:
    mod, store = orders
    number = store.create(1, [{"product_id": 1, "qty": 1}], "web", "first")  # type: ignore[attr-defined]
    oid = store.by_number(number)["id"]  # type: ignore[attr-defined]
    with pytest.raises(ValueError, match="pending cannot become delivered"):
        store.set_status(oid, "delivered")  # type: ignore[attr-defined]
    store.set_status(oid, "paid")  # type: ignore[attr-defined]
    store.set_status(oid, "shipped")  # type: ignore[attr-defined]
    with pytest.raises(ValueError, match="shipped cannot become cancelled"):
        store.set_status(oid, "cancelled")  # type: ignore[attr-defined]
    assert [h["status"] for h in store.history(oid)] == ["pending", "paid", "shipped"]  # type: ignore[attr-defined]
    assert mod.next_status("pending") == "paid" and mod.next_status("delivered") is None


# =================================================================== dashboard
def test_dashboard_overview_aggregates_period_and_previous(tmp_path: Path) -> None:
    mod = load("dashboard")
    store = mod.Store(tmp_path / "dash.db")
    ov = mod.overview(store, 7)
    assert ov["days"] == 7 and len(ov["daily"]) == 7
    assert ov["daily"][-1]["date"] == mod.TODAY.isoformat()
    # the headline numbers are the sums of what the charts show
    stats = {s["key"]: s for s in ov["stats"]}
    assert stats["revenue"]["value"] == round(sum(d["revenue"] for d in ov["daily"]), 2)
    assert stats["orders"]["value"] == sum(d["orders"] for d in ov["daily"])
    assert round(sum(c["revenue"] for c in ov["channels"]), 2) == stats["revenue"]["value"]
    assert sum(s["value"] for s in ov["status"]) >= stats["orders"]["value"]
    # cancelled and refunded orders earn nothing: recompute from the raw rows
    raw = store.orders(mod.TODAY - mod.timedelta(days=6), mod.TODAY)
    assert {o["status"] for o in raw} - mod.SOLD, "the seed has orders that earn nothing"
    assert stats["revenue"]["value"] == round(
        sum(o["total"] for o in raw if o["status"] in mod.SOLD), 2
    )
    # the change is against the previous period of equal length
    prev = mod.overview(store, 7, end=mod.TODAY - mod.timedelta(days=7))
    want = round(
        (stats["revenue"]["value"] - prev["stats"][0]["value"]) / prev["stats"][0]["value"] * 100, 1
    )
    assert stats["revenue"]["diff"] == want
    assert ov["top_products"] == sorted(ov["top_products"], key=lambda r: -r["revenue"])


def test_dashboard_period_is_validated(tmp_path: Path) -> None:
    mod = load("dashboard")
    store = mod.Store(tmp_path / "dash.db")
    for bad in (0, -3, mod.MAX_DAYS + 1):
        with pytest.raises(ValueError, match="days"):
            mod.overview(store, bad)
    assert mod.diff(0, 0) == 0.0 and mod.diff(5, 0) == 100.0 and mod.diff(110, 100) == 10.0


# ===================================================================== reports
def test_reports_board_filters_and_totals_agree(tmp_path: Path) -> None:
    mod = load("reports")
    store = mod.Store(tmp_path / "rep.db")
    everything = mod.board(store, 90)
    assert len(everything["daily"]) == 90
    assert everything["summary"]["revenue"] == round(
        sum(d["revenue"] for d in everything["daily"]), 2
    )
    # one number three ways: daily series, category split and channel split agree
    assert everything["summary"]["revenue"] == round(
        sum(r["revenue"] for r in everything["by_category"]), 2
    )
    assert everything["summary"]["revenue"] == round(
        sum(r["value"] for r in everything["by_channel"]), 2
    )
    cat = everything["by_category"][0]["category"]
    only = mod.board(store, 90, category=cat)
    assert [r["category"] for r in only["by_category"]] == [cat]
    assert only["summary"]["revenue"] == everything["by_category"][0]["revenue"]
    web = mod.board(store, 90, channel="web")
    assert [r["name"] for r in web["by_channel"]] == ["web"]
    assert web["summary"]["revenue"] < everything["summary"]["revenue"]
    # the radar scales every metric to 100 for the leading category
    assert max(r["revenue"] for r in everything["radar"]) == 100
    assert everything["funnel"][0]["value"] >= everything["funnel"][-1]["value"] > 0


def test_reports_csv_and_validation(tmp_path: Path) -> None:
    mod = load("reports")
    store = mod.Store(tmp_path / "rep.db")
    text = mod.build_csv(store, 30, channel="web")
    rows = text.splitlines()
    assert rows[0] == "date,orders,units,revenue" and len(rows) == 31
    assert sum(float(r.split(",")[3]) for r in rows[1:]) == pytest.approx(
        mod.board(store, 30, channel="web")["summary"]["revenue"]
    )
    with pytest.raises(ValueError, match="days"):
        mod.board(store, 0)
    with pytest.raises(ValueError, match="category"):
        mod.board(store, 30, category="Nope")
    with pytest.raises(ValueError, match="channel"):
        mod.board(store, 30, channel="fax")


# ==================================================================== settings
def test_settings_validation_rules() -> None:
    mod = load("settings")
    assert mod.validate_profile("Al", "al@example.com") == {}
    assert set(mod.validate_profile("A", "nope")) == {"name", "email"}
    assert mod.initials("  grace  brewster hopper ") == "GB" and mod.initials("") == "?"
    assert mod.validate_appearance("dark", "teal", "#7950F2") == {}
    assert set(mod.validate_appearance("sepia", "beige", "red")) == {
        "color_scheme", "primary", "accent",
    }  # fmt: skip
    ok = mod.validate_config({"language": "de", "autosave_minutes": 10})
    assert ok == {}
    assert mod.validate_config({"language": "xx"}).keys() == {"language"}
    assert mod.validate_config({"autosave_minutes": True}).keys() == {"autosave_minutes"}
    assert mod.validate_config({"autosave_minutes": 61}).keys() == {"autosave_minutes"}
    assert mod.validate_config({"surprise": 1}) == {"surprise": "Unknown key"}
    assert mod.validate_config([1]).keys() == {"_"}
    weak, strong = mod.score_password("abc"), mod.score_password("Abcdef1!x")
    assert weak["strength"] < 60 and strong["strength"] == 100
    assert mod.score_password("")["strength"] == 0


def test_settings_persist_atomically_and_ignore_a_corrupt_file(tmp_path: Path) -> None:
    mod = load("settings")
    path = tmp_path / "settings.json"
    s = mod.Settings(path)
    s.notifications["inbox"] = True
    s.save()
    assert not path.with_suffix(".tmp").exists()
    assert mod.Settings(path).notifications["inbox"] is True
    path.write_text("{ not json")
    assert mod.Settings(path).notifications == mod.defaults()["notifications"]
    path.write_text('{"appearance": {"primary": "beige"}}')  # invalid values are not trusted
    assert mod.Settings(path).appearance == mod.defaults()["appearance"]


def test_settings_password_change_checks_current_strength_and_confirmation(tmp_path: Path) -> None:
    mod = load("settings")
    s = mod.Settings(tmp_path / "s.json")
    errs = s.change_password("wrong", "weak", "different")
    assert set(errs) == {"current", "new", "confirm"}
    assert s.change_password(mod.DEMO_PASSWORD, mod.DEMO_PASSWORD, mod.DEMO_PASSWORD) == {
        "new": "Must differ from the current password"
    }
    assert s.change_password(mod.DEMO_PASSWORD, "Better#2027", "Better#2027") == {}
    assert s.password_changed
    assert "Better#2027" not in (tmp_path / "s.json").read_text()  # only a salted hash is kept
    assert s.change_password("Better#2027", "Third#2028", "Third#2028") == {}


# ====================================================================== system
def test_system_cpu_and_memory_parsing() -> None:
    mod = load("system")
    stat = "cpu  100 0 50 800 50 0 0 0 0 0\ncpu0 1 1 1 1\n"
    assert mod.parse_cpu_times(stat) == (150, 1000)  # busy = everything but idle and iowait
    assert mod.parse_cpu_times("garbage") is None
    assert mod.cpu_percent((150, 1000), (250, 1200)) == 50.0
    assert mod.cpu_percent((150, 1000), (150, 1000)) is None  # no time passed
    assert mod.cpu_percent(None, (1, 2)) is None
    assert mod.memory_percent(8000, 2000) == 75.0
    assert mod.memory_percent(0, 0) is None


def test_system_job_runner_and_request_validation() -> None:
    mod = load("system")
    assert mod.validate_jobs(3, 20, 100) == {}
    assert mod.validate_jobs(0, 101, 4).keys() == {"jobs", "steps", "delay_ms"}
    jobs = mod.new_jobs(2, 3)
    assert [j["total"] for j in jobs] == [3, 5] and all(j["state"] == "running" for j in jobs)
    for _ in range(3):
        mod.advance(jobs)
    assert [j["state"] for j in jobs] == ["done", "running"] and jobs[1]["step"] == 3
    mod.advance(jobs)
    mod.advance(jobs)
    assert all(j["state"] == "done" for j in jobs)
    mod.advance(jobs)  # finished jobs stay finished
    assert [j["step"] for j in jobs] == [3, 5]
    assert mod.validate_log("INFO", "ok", 1) == {}
    assert mod.validate_log("TRACE", "x" * 201, 0).keys() == {"level", "message", "count"}
