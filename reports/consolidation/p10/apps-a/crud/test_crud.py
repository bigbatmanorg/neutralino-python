"""Real-runtime tests for the CRUD app: a real window, real mouse/keyboard events (xdotool),
observed through the SQLite file, the app's query log and X11 windows."""

from __future__ import annotations

import re
import sqlite3
import time
from pathlib import Path

import pytest

from harness import wait_for

APP = Path(__file__).parent / "app.py"
APP_ID = "cleanroom.crud"
TITLE = "Items CRUD"

# Layout of the 1000x720 window (px, window-relative), read from the screenshots.
NAME_INPUT = (126, 117)
QTY_INPUT = (540, 117)
ADD_BUTTON = (700, 117)
SEARCH = (500, 198)
CATEGORY_FILTER = (432, 283)
QTY_HEADER = (730, 242)
ROW1_NAME = (200, 322)
ROW1_QTY = (730, 322)
ROW1_DELETE = (931, 323)
CONFIRM = (658, 401)


class Ctx:
    def __init__(self, env, xdo, start_app):
        self.env, self.xdo = env, xdo
        self.proc = start_app(APP)
        self.wid = self.proc.wait_window(TITLE)
        self.xdo.focus(self.wid)
        self.db_path = env.data(APP_ID) / "crud.db"
        self.log_path = env.root / "state" / APP_ID / "log" / "crud.log"
        # first query proves the page rendered and asked Python for rows
        wait_for(lambda: self.queries(), 45, "first table query")

    def sql(self, q, *a):
        con = sqlite3.connect(self.db_path, timeout=5)
        try:
            return con.execute(q, a).fetchall()
        finally:
            con.close()

    def queries(self):
        return [m for m in self.log_path.read_text().splitlines() if " query " in m]

    def click(self, xy, **kw):
        self.xdo.click(self.wid, *xy, **kw)


@pytest.fixture
def ctx(env, xdo, start_app):
    return Ctx(env, xdo, start_app)


def test_seeded_with_many_rows(ctx):
    assert ctx.sql("select count(*) from items") == [(20000,)]
    first = ctx.queries()[0]
    assert "total=20000" in first
    m = re.search(r"limit=(\d+) .*rows=(\d+)", first)
    assert int(m.group(1)) <= 200 and int(m.group(2)) <= 200  # only a window of rows travels


def test_add_row(ctx):
    ctx.click(NAME_INPUT)
    ctx.xdo.type("Zed Widget")
    ctx.click(QTY_INPUT)
    ctx.xdo.key("ctrl+a")
    ctx.xdo.type("7")
    ctx.click(ADD_BUTTON)
    wait_for(lambda: ctx.sql("select count(*) from items") == [(20001,)], 15, "row inserted")
    assert ctx.sql("select name, category, qty from items order by id desc limit 1") == [("Zed Widget", "Tool", 7)]


def test_add_validation_rejects_short_name(ctx):
    n0 = len(ctx.queries())
    ctx.click(NAME_INPUT)
    ctx.xdo.type("x")
    ctx.xdo.key("Return")  # Enter in a field submits the form; the error line then shifts the layout
    time.sleep(0.8)  # negative check below: give a wrong insert time to land
    # a valid add afterwards proves the rejected one did not slip in and the form still works
    ctx.click(NAME_INPUT)
    ctx.xdo.key("ctrl+a")
    ctx.xdo.type("Valid Name")
    ctx.xdo.key("Return")
    wait_for(lambda: ctx.sql("select count(*) from items") == [(20001,)], 15, "valid row inserted")
    assert ctx.sql("select count(*) from items where name = 'x'") == [(0,)]
    assert ctx.sql("select name from items order by id desc limit 1") == [("Valid Name",)]


def test_search_is_sent_to_python_and_filters(ctx):
    ctx.click(SEARCH)
    ctx.xdo.type("Item 00042")
    q = wait_for(lambda: [m for m in ctx.queries() if "search='Item 00042'" in m], 15, "search query")
    assert "total=1 " in q[-1] and "rows=1" in q[-1]


def test_search_escapes_like_wildcards(ctx):
    ctx.click(SEARCH)
    ctx.xdo.type("%")
    q = wait_for(lambda: [m for m in ctx.queries() if "search='%'" in m], 15, "search query")
    assert "total=0 " in q[-1]  # a literal percent matches nothing, not everything


def test_category_filter_select(ctx):
    ctx.click(CATEGORY_FILTER)
    time.sleep(0.5)  # native popup opens
    ctx.click((355, 363))  # "Part"
    q = wait_for(lambda: [m for m in ctx.queries() if "'category'" in m], 15, "filter query")
    expected = ctx.sql("select count(*) from items where category = 'Part'")[0][0]
    assert "Part" in q[-1] and f"total={expected} " in q[-1]
    # combine with a search: both reach the SQL layer together
    ctx.click(SEARCH)
    ctx.xdo.type("0001")
    q = wait_for(lambda: [m for m in ctx.queries() if "search='0001'" in m and "Part" in m], 15, "combined query")
    exp = ctx.sql("select count(*) from items where category='Part' and name like '%0001%'")[0][0]
    assert f"total={exp} " in q[-1]


def test_sort_by_clicking_header(ctx):
    ctx.click(QTY_HEADER)
    q = wait_for(lambda: [m for m in ctx.queries() if "sort=qty" in m], 15, "sort query")
    assert "dir=asc" in q[-1]
    ctx.click(QTY_HEADER)
    q = wait_for(lambda: [m for m in ctx.queries() if "sort=qty dir=desc" in m], 15, "desc sort")
    assert q


def test_edit_name_cell(ctx):
    ctx.click(ROW1_NAME, repeat=2)
    time.sleep(0.4)  # editor mount
    ctx.xdo.key("ctrl+a")
    ctx.xdo.type("Renamed One")
    ctx.xdo.key("Return")
    wait_for(lambda: ctx.sql("select name from items where id = 1") == [("Renamed One",)], 15, "name updated")
    assert ctx.sql("select count(*) from items") == [(20000,)]


def test_edit_qty_cell_and_reject_out_of_range(ctx):
    ctx.click(ROW1_QTY, repeat=2)
    time.sleep(0.4)
    ctx.xdo.key("ctrl+a")
    ctx.xdo.type("55")
    ctx.xdo.key("Return")
    wait_for(lambda: ctx.sql("select qty from items where id = 1") == [(55,)], 15, "qty updated")
    ctx.click(ROW1_QTY, repeat=2)
    time.sleep(0.4)
    ctx.xdo.key("ctrl+a")
    ctx.xdo.type("99999999")
    ctx.xdo.key("Return")
    # the server-side rule (<= 1 000 000) must hold whatever the page allowed
    time.sleep(1.0)  # negative check: give a wrong write time to land
    assert ctx.sql("select qty from items where id = 1") == [(55,)]


def test_delete_requires_confirmation_then_deletes(ctx, shots):
    ctx.click(ROW1_DELETE)
    time.sleep(0.8)
    # modal open: nothing deleted yet
    assert ctx.sql("select count(*) from items where id = 1") == [(1,)]
    ctx.click(CONFIRM)
    wait_for(lambda: ctx.sql("select count(*) from items where id = 1") == [(0,)], 15, "row deleted")
    assert ctx.sql("select count(*) from items") == [(19999,)]


def test_delete_cancel_keeps_row(ctx):
    ctx.click(ROW1_DELETE)
    time.sleep(0.8)
    ctx.click((553, 401))  # Cancel
    time.sleep(1.0)
    assert ctx.sql("select count(*) from items where id = 1") == [(1,)]


def test_persists_across_restart(env, xdo, start_app):
    c = Ctx(env, xdo, start_app)
    c.click(NAME_INPUT)
    c.xdo.type("Persisted Item")
    c.click(ADD_BUTTON)
    wait_for(lambda: c.sql("select count(*) from items where name='Persisted Item'") == [(1,)], 15, "insert")
    c.proc.stop()
    c2 = Ctx(env, xdo, start_app)
    assert c2.sql("select count(*) from items") == [(20001,)]  # not re-seeded


def test_screenshot(ctx, shots):
    ctx.click(SEARCH)
    ctx.xdo.type("Item 0001")
    wait_for(lambda: [m for m in ctx.queries() if "search='Item 0001'" in m], 15, "search")
    time.sleep(1.0)  # short paint wait before the screenshot
    ctx.xdo.screenshot(shots / "crud.png")
    assert (shots / "crud.png").stat().st_size > 5000
