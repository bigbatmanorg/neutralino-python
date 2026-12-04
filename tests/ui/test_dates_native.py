"""Real-runtime behaviour of the dates family (WebKitGTK under private Xvfb).

Picking dates, ranges, months, weeks, times in the page reaches Python as
typed values (``datetime.date``/``datetime``/``time``, tuples for ranges,
lists for multiple selections); Python updates show in the page; real
keyboard navigation in the calendar; min/max/excluded dates and time limits
are enforced by the page and re-checked in Python (a forged edit is
rejected and the page shows the Python value again); datetimes follow the
component's time zone across the Europe/Prague DST transitions.
"""

from __future__ import annotations

import asyncio
import datetime as dt
import subprocess
from pathlib import Path
from typing import Any
from zoneinfo import ZoneInfo

import pytest

from neutralino import ui
from neutralino.ui._session import WindowSession
from tests.support import native
from tests.ui.support import DRIVER, drive, until, wait_driver

pytestmark = [pytest.mark.native, pytest.mark.e2e]
PRAGUE = ZoneInfo("Europe/Prague")
D = dt.date


def make_app(sandbox: native.Sandbox, runtime_bin: Path, title: str) -> ui.AsyncApplication:
    app = ui.AsyncApplication(
        title=title, width=1100, height=900, runtime=runtime_bin, env=sandbox.env()
    )
    app.add_js_module(DRIVER)
    return app


async def mount(app: ui.AsyncApplication, *comps: ui.Component) -> WindowSession:
    await app.start()
    s = (await app.wait_for_window()).session
    await wait_driver(s)
    for c in comps:  # the dates chunk loads lazily
        await drive(s, "waitExists", id=c.id, timeout=15000)
    await s.drain()
    return s


async def settle(s: WindowSession) -> None:
    await drive(s, "flush")
    await s.drain()
    await asyncio.sleep(0.05)
    await s.drain()


def real_keys(sandbox: native.Sandbox, title: str, *keys: str) -> None:
    """Real X key presses delivered to the app window (private Xvfb)."""
    env = {**sandbox.env(), "DISPLAY": sandbox.display}
    win = subprocess.run(
        ["xdotool", "search", "--name", title], env=env, capture_output=True, text=True, check=True
    ).stdout.split()[-1]
    subprocess.run(["xdotool", "windowfocus", "--sync", win], env=env, check=True, timeout=10)
    for k in keys:
        subprocess.run(["xdotool", "key", "--clearmodifiers", k], env=env, check=True, timeout=10)


def day_label(d: dt.date) -> str:
    return f"{d.day} {d.strftime('%B')} {d.year}"


async def day_attrs(s: WindowSession, comp: ui.Component, d: dt.date, doc: bool = False) -> Any:
    return await drive(s, "dates_attrs", id=comp.id, label=day_label(d), doc=doc)


async def click_day(s: WindowSession, comp: ui.Component, d: dt.date, doc: bool = False) -> None:
    await drive(s, "dates_click", id=comp.id, label=day_label(d), doc=doc)


async def test_date_pickers_typed_values_and_python_updates(
    sandbox: native.Sandbox, runtime_bin: Path
) -> None:
    app = make_app(sandbox, runtime_bin, "dates pickers")
    log: list[Any] = []
    with app.page("/"), ui.SimpleGrid(cols=2):
        single = ui.DatePicker(
            value=D(2026, 3, 12),
            date=D(2026, 3, 1),
            min_date=D(2026, 3, 5),
            max_date=D(2026, 3, 28),
            excluded_dates=[D(2026, 3, 25)],
            first_day_of_week=1,
            on_change=lambda ev: log.append(("single", ev.value, ev.previous)),
        )
        rng = ui.DatePicker(
            type="range",
            date=D(2026, 3, 1),
            on_change=lambda ev: log.append(("range", ev.value)),
        )
        multi = ui.DatePicker(
            type="multiple",
            value=[],
            date=D(2026, 3, 1),
            on_date_change=lambda ev: log.append(("month", ev.payload["value"])),
        )
        cal = ui.Calendar(
            date=D(2026, 3, 1),
            selected_dates=[D(2026, 3, 3)],
            indicators=[{"date": D(2026, 3, 20), "label": "2", "color": "red"}],
            on_day_click=lambda ev: log.append(("cal", ev.payload["value"])),
        )
        mini = ui.MiniCalendar(date=D(2026, 3, 9), number_of_days=7)
    s = await mount(app, single, rng, multi, cal, mini)
    try:
        # pick a day: typed value, typed previous
        await click_day(s, single, D(2026, 3, 18))
        await until(lambda: ("single", D(2026, 3, 18), D(2026, 3, 12)) in log)
        assert single.value == D(2026, 3, 18)
        assert (await day_attrs(s, single, D(2026, 3, 18))).get("data-selected") == "true"
        # Python update reaches the page (no echo change event)
        n = len(log)
        single.value = D(2026, 3, 20)
        await until(lambda: drive(s, "dates_attrs", id=single.id, label=day_label(D(2026, 3, 20))))
        await until(async_selected(s, single, D(2026, 3, 20)))
        await settle(s)
        assert len(log) == n
        # min/max/excluded are disabled in the page
        for d in (D(2026, 3, 4), D(2026, 3, 29), D(2026, 3, 25)):
            assert (await day_attrs(s, single, d)).get("data-disabled") == "true", d
        # ... and re-checked in Python: a forged edit is rejected and reverted
        for bad in ("2026-03-25", "2026-03-02", "2026-04-02", ["2026-03-10"]):
            await drive(s, "dates_edit", id=single.id, value=bad)
            await settle(s)
            assert single.value == D(2026, 3, 20), bad
        await until(async_selected(s, single, D(2026, 3, 20)))
        # max_date in March: the next-month control is disabled
        nxt = await drive(s, "dates_attrs", id=single.id, selector="button[data-direction=next]")
        assert "data-disabled" in nxt or "disabled" in nxt, nxt

        # range: (start, end) tuple of dates; partial range while picking
        await click_day(s, rng, D(2026, 3, 10))
        await until(lambda: rng.value == (D(2026, 3, 10), None))
        await click_day(s, rng, D(2026, 3, 14))
        await until(lambda: rng.value == (D(2026, 3, 10), D(2026, 3, 14)))
        await until(lambda: ("range", (D(2026, 3, 10), D(2026, 3, 14))) in log)
        assert (await day_attrs(s, rng, D(2026, 3, 12))).get("data-in-range") == "true"
        rng.value = (D(2026, 3, 2), D(2026, 3, 4))
        await until(async_attr(s, rng, D(2026, 3, 3), "data-in-range", "true"))
        await drive(s, "dates_edit", id=rng.id, value=["2026-03-09", "2026-03-01"])
        await settle(s)
        assert rng.value == (D(2026, 3, 2), D(2026, 3, 4))  # reversed range rejected

        # multiple: a list of dates
        await click_day(s, multi, D(2026, 3, 2))
        await click_day(s, multi, D(2026, 3, 6))
        await until(lambda: multi.value == [D(2026, 3, 2), D(2026, 3, 6)])
        # navigating months commits `date` and sends a typed date
        await drive(s, "dates_click", id=multi.id, selector="button[data-direction=next]")
        await until(lambda: ("month", D(2026, 4, 1)) in log)
        assert multi.date == D(2026, 4, 1)
        multi.date = D(2026, 1, 1)  # Python moves the shown month
        await until(lambda: month_label(s, multi, "January 2026"))

        # Calendar: declarative selection, indicators, typed day clicks
        assert (await day_attrs(s, cal, D(2026, 3, 3))).get("data-selected") == "true"
        ind = await drive(s, "probe", id=cal.id, selector="[data-indicator='2026-03-20']")
        assert ind and ind[0]["text"] == "220"  # label "2" + day 20
        await click_day(s, cal, D(2026, 3, 7))
        await until(lambda: ("cal", D(2026, 3, 7)) in log)

        # MiniCalendar
        await drive(s, "dates_click", id=mini.id, label="2026-03-11")
        await until(lambda: mini.value == D(2026, 3, 11))
        assert not (await drive(s, "state"))["errors"]
    finally:
        await app.shutdown()


def async_selected(s: WindowSession, comp: ui.Component, d: dt.date) -> Any:
    return async_attr(s, comp, d, "data-selected", "true")


def async_attr(s: WindowSession, comp: ui.Component, d: dt.date, name: str, want: str) -> Any:
    async def ok() -> bool:
        return (await day_attrs(s, comp, d)).get(name) == want

    return ok


async def test_calendar_keyboard_navigation(sandbox: native.Sandbox, runtime_bin: Path) -> None:
    title = "dates keyboard"
    app = make_app(sandbox, runtime_bin, title)
    with app.page("/"):
        picker = ui.DatePicker(
            value=D(2026, 3, 12), date=D(2026, 3, 1), max_date=D(2026, 3, 27), first_day_of_week=1
        )
    s = await mount(app, picker)
    try:
        assert await drive(s, "dates_focus", id=picker.id, label=day_label(D(2026, 3, 12)))
        real_keys(sandbox, title, "Right")
        await until(lambda: active_is(s, D(2026, 3, 13)))
        real_keys(sandbox, title, "Down")
        await until(lambda: active_is(s, D(2026, 3, 20)))
        real_keys(sandbox, title, "Left", "Up")
        await until(lambda: active_is(s, D(2026, 3, 12)))
        real_keys(sandbox, title, "Down", "Down", "Return")
        await until(lambda: picker.value == D(2026, 3, 26))
        # max_date: the next week is out of range, focus skips past disabled days only
        real_keys(sandbox, title, "Right", "Right", "Return")
        await settle(s)
        assert picker.value == D(2026, 3, 27)
    finally:
        await app.shutdown()


async def month_label(s: WindowSession, comp: ui.Component, text: str) -> bool:
    return text in await drive(s, "dates_text", id=comp.id, selector="button[data-level-control]")


async def active_is(s: WindowSession, d: dt.date) -> bool:
    a = await drive(s, "dates_active")
    return bool(a) and a["label"] == day_label(d)


async def test_picker_inputs_and_lists(sandbox: native.Sandbox, runtime_bin: Path) -> None:
    app = make_app(sandbox, runtime_bin, "dates inputs")
    log: list[Any] = []
    with app.page("/"), ui.SimpleGrid(cols=3):
        dpi = ui.DatePickerInput(label="Stay", type="range", clearable=True)
        di = ui.DateInput(label="Birthday", value_format="DD.MM.YYYY", max_date=D(2026, 1, 1))
        month = ui.MonthPicker(type="multiple", value=[], date=D(2026, 1, 1))
        quarter = ui.QuarterPicker(value=None, date=D(2026, 1, 1))
        year = ui.YearPicker(type="range", date=D(2026, 1, 1))
        week = ui.WeekPicker(date=D(2026, 3, 1), first_day_of_week=1)
        week_in = ui.WeekPickerInput(label="Week", first_day_of_week=1)
        month_in = ui.MonthPickerInput(label="Month")
        quarter_in = ui.QuarterPickerInput(label="Quarter")
        year_in = ui.YearPickerInput(label="Year", type="multiple")
        masked = ui.MaskedDateInput(label="Delivery", fields_order=["day", "month", "year"])
        with ui.Form(on_submit=lambda ev: log.append(("form", ev.values))) as form:
            fdate = ui.DatePickerInput(name="when", label="When", value=D(2026, 5, 4))
            ui.Button("Send", type="submit")
    s = await mount(
        app,
        dpi,
        di,
        month,
        quarter,
        year,
        week,
        week_in,
        month_in,
        quarter_in,
        year_in,
        masked,
        fdate,
    )
    try:
        # DatePickerInput: open the dropdown, pick a range in the portaled calendar
        await drive(s, "click", id=dpi.id)
        today = dt.date.today()
        a, b = today.replace(day=10), today.replace(day=14)
        await until(lambda: drive(s, "dates_attrs", id=dpi.id, label=day_label(a), doc=True))
        await click_day(s, dpi, a, doc=True)
        await click_day(s, dpi, b, doc=True)
        await until(lambda: dpi.value == (a, b))
        await drive(s, "pressEscape")

        # DateInput: free text in the value format
        await drive(s, "setText", id=di.id, text="31.12.1990")
        await until(lambda: di.value == D(1990, 12, 31))
        await drive(s, "blur", id=di.id)  # Mantine refreshes the text with the dropdown closed
        di.value = D(1985, 1, 2)
        await until(lambda: shown(s, di, "02.01.1985"))
        await drive(s, "dates_edit", id=di.id, value="2027-01-01")  # after max_date
        await settle(s)
        assert di.value == D(1985, 1, 2)

        # Month / quarter / year / week pickers: first day of the period as date
        await drive(s, "dates_click", id=month.id, text="Feb")
        await drive(s, "dates_click", id=month.id, text="Apr")
        await until(lambda: month.value == [D(2026, 2, 1), D(2026, 4, 1)])
        await drive(s, "dates_click", id=quarter.id, text="Q3")
        await until(lambda: quarter.value == D(2026, 7, 1))
        await drive(s, "dates_click", id=year.id, text="2024")
        await drive(s, "dates_click", id=year.id, text="2027")
        await until(lambda: year.value == (D(2024, 1, 1), D(2027, 1, 1)))
        await click_day(s, week, D(2026, 3, 18))
        await until(lambda: week.value == D(2026, 3, 16))  # Monday of that week
        await drive(s, "click", id=week_in.id)
        wd = dt.date.today().replace(day=15)
        await click_day(s, week_in, wd, doc=True)
        await until(lambda: week_in.value == wd - dt.timedelta(days=wd.weekday()))
        await drive(s, "pressEscape")
        await drive(s, "click", id=month_in.id)
        # the dropdown is portaled after the inline MonthPicker's "Sep": take the last match
        await drive(s, "dates_click", id=month_in.id, text="Sep", doc=True, index=-1)
        await until(lambda: month_in.value == dt.date.today().replace(month=9, day=1))
        await drive(s, "pressEscape")
        await drive(s, "click", id=quarter_in.id)
        await drive(s, "dates_click", id=quarter_in.id, text="Q2", doc=True, index=-1)
        await until(lambda: quarter_in.value == dt.date.today().replace(month=4, day=1))
        await drive(s, "pressEscape")
        await drive(s, "click", id=year_in.id)
        decade = dt.date.today().year // 10 * 10
        for y in (decade + 8, decade + 2):
            await drive(s, "dates_click", id=year_in.id, text=str(y), doc=True, index=-1)
        # a multiple selection arrives as a list of dates (in the page's order)
        await until(
            lambda: sorted(year_in.value or []) == [D(decade + 2, 1, 1), D(decade + 8, 1, 1)]
        )
        await drive(s, "pressEscape")

        # MaskedDateInput: separate fields
        fields = await drive(s, "probe", id=masked.id, selector="input:not([type=hidden])")
        assert len(fields) >= 3
        for i, part in enumerate(("12", "03", "2026")):
            await drive(s, "dates_typeField", id=masked.id, index=i, text=part)
        await until(lambda: masked.value == D(2026, 3, 12))
        masked.value = D(2027, 8, 9)
        await until(lambda: masked_shows(s, masked, ["09", "08", "2027"]))

        # Form: the date field's committed value arrives typed in the submission
        await drive(s, "submitForm", id=form.id)
        await until(lambda: any(e[0] == "form" for e in log))
        assert ("form", {"when": D(2026, 5, 4)}) in log
        assert not (await drive(s, "state"))["errors"]
    finally:
        await app.shutdown()


async def shown(s: WindowSession, comp: ui.Component, text: str) -> bool:
    return await drive(s, "value", id=comp.id) == text


async def shown_any(s: WindowSession, comp: ui.Component, texts: tuple[str, ...]) -> bool:
    return await drive(s, "value", id=comp.id) in texts


async def masked_shows(s: WindowSession, comp: ui.Component, parts: list[str]) -> bool:
    fields = await drive(s, "probe", id=comp.id, selector="input:not([type=hidden])")
    return [f["value"] for f in fields[:3]] == parts


async def test_datetime_time_zone_and_dst(sandbox: native.Sandbox, runtime_bin: Path) -> None:
    """Europe/Prague: 2026-03-29 02:00 -> 03:00 (gap), 2026-10-25 03:00 -> 02:00 (overlap)."""
    app = make_app(sandbox, runtime_bin, "dates dst")
    log: list[Any] = []
    with app.page("/"), ui.Stack():
        dtp = ui.DateTimePicker(
            label="Meeting",
            timezone="Europe/Prague",
            value_format="YYYY-MM-DD HH:mm",
            value=dt.datetime(2026, 3, 29, 0, 30, tzinfo=dt.UTC),  # 01:30 CET
            on_change=lambda ev: log.append(ev.value),
        )
        inline = ui.InlineDateTimePicker(
            timezone="Europe/Prague",
            date=D(2026, 10, 1),
            value=dt.datetime(2026, 10, 25, 1, 30, tzinfo=dt.UTC),  # 02:30 CET (second 02:30)
            on_submit=lambda: log.append("submit"),
        )
        naive = ui.DateTimePicker(label="Naive", value_format="YYYY-MM-DD HH:mm")
    s = await mount(app, dtp, inline, naive)
    try:
        assert await shown_button(s, dtp, "2026-03-29 01:30")
        # one hour later in UTC is 03:30 local (the 02:xx hour does not exist)
        dtp.value = dt.datetime(2026, 3, 29, 1, 30, tzinfo=dt.UTC)
        await until(lambda: shown_button(s, dtp, "2026-03-29 03:30"))
        assert dtp.value == dt.datetime(2026, 3, 29, 3, 30, tzinfo=PRAGUE)
        # a wall time inside the gap from the page moves forward by the gap
        await drive(s, "dates_edit", id=dtp.id, value="2026-03-29 02:30:00")
        await until(lambda: bool(log))
        v = log[-1]
        assert isinstance(v, dt.datetime) and v.tzinfo is not None
        assert v == dt.datetime(2026, 3, 29, 1, 30, tzinfo=dt.UTC)  # 03:30 CEST
        assert v.utcoffset() == dt.timedelta(hours=2)
        # the October overlap: 02:30 is ambiguous; the page's wall time is the first (CEST)
        await drive(s, "dates_edit", id=dtp.id, value="2026-10-25 02:30:00")
        await until(lambda: len(log) >= 2)
        assert log[-1].utcoffset() == dt.timedelta(hours=2)
        assert log[-1].astimezone(dt.UTC) == dt.datetime(2026, 10, 25, 0, 30, tzinfo=dt.UTC)
        # the inline picker shows the second 02:30 (CET) as wall time 02:30 too
        texts = await drive(s, "probe", id=inline.id, selector="input")
        assert any(t["value"] in ("02", "2") for t in texts), texts
        # picking a day in the inline picker keeps the time; the submit button fires `submit`
        await click_day(s, inline, D(2026, 10, 26))
        await until(lambda: inline.value is not None and inline.value.date() == D(2026, 10, 26))
        assert inline.value is not None and inline.value.tzinfo is not None
        await drive(s, "dates_click", id=inline.id, selector="button[class*=submitButton]")
        await until(lambda: "submit" in log)
        # naive component: naive wall time both ways (a time outside any local DST gap:
        # the page parses wall times in the host zone, see the documented limitation)
        naive.value = dt.datetime(2026, 3, 29, 12, 15)
        await until(lambda: shown_button(s, naive, "2026-03-29 12:15"))
        assert naive.value == dt.datetime(2026, 3, 29, 12, 15)
        await drive(s, "dates_edit", id=naive.id, value="2026-03-30 08:05:00")
        await until(lambda: naive.value == dt.datetime(2026, 3, 30, 8, 5))
        assert naive.value is not None and naive.value.tzinfo is None
    finally:
        await app.shutdown()


async def shown_button(s: WindowSession, comp: ui.Component, text: str) -> bool:
    return str(await drive(s, "text", id=comp.id)).strip() == text


async def test_time_components(sandbox: native.Sandbox, runtime_bin: Path) -> None:
    app = make_app(sandbox, runtime_bin, "dates times")
    log: list[Any] = []
    with app.page("/"), ui.Stack():
        ti = ui.TimeInput(
            label="Start",
            min_time=dt.time(8, 0),
            max_time=dt.time(18, 0),
            on_change=lambda ev: log.append(("ti", ev.value)),
        )
        tp = ui.TimePicker(label="Alarm", value=dt.time(7, 15), with_seconds=False)
        tg = ui.TimeGrid(
            data=["09:00", "09:30", "10:00"],
            disable_time=[dt.time(10, 0)],
            on_change=lambda ev: log.append(("tg", ev.value)),
        )
        tv = ui.TimeValue(value=dt.time(18, 45), format="12h")
    s = await mount(app, ti, tp, tg, tv)
    try:
        await drive(s, "setText", id=ti.id, text="10:15")
        await until(lambda: ("ti", dt.time(10, 15)) in log)
        assert ti.value == dt.time(10, 15)
        ti.value = dt.time(11, 0)
        await until(lambda: shown_any(s, ti, ("11:00:00", "11:00")))
        await drive(s, "dates_edit", id=ti.id, value="07:00")  # before min_time
        await settle(s)
        assert ti.value == dt.time(11, 0)

        fields = await drive(s, "probe", id=tp.id, selector="input:not([type=hidden])")
        assert [f["value"] for f in fields[:2]] == ["07", "15"]
        await drive(s, "dates_typeField", id=tp.id, index=0, text="21")
        await drive(s, "dates_typeField", id=tp.id, index=1, text="05")
        await until(lambda: tp.value == dt.time(21, 5))
        tp.value = dt.time(6, 40)
        await until(lambda: tp_shows(s, tp, ["06", "40"]))

        await drive(s, "dates_click", id=tg.id, text="09:30")
        await until(lambda: ("tg", dt.time(9, 30)) in log)
        assert tg.value == dt.time(9, 30)
        await drive(s, "dates_click", id=tg.id, text="10:00")  # disabled in the page
        await settle(s)
        assert tg.value == dt.time(9, 30)
        await drive(s, "dates_edit", id=tg.id, value="10:00:00")  # and rejected in Python
        await drive(s, "dates_edit", id=tg.id, value="11:00:00")  # not a slot
        await settle(s)
        assert tg.value == dt.time(9, 30)

        assert str(await drive(s, "text", id=tv.id)).strip() == "6:45 PM"
        tv.update(format="24h", with_seconds=True)
        await drive(s, "waitText", id=tv.id, text="18:45:00")
    finally:
        await app.shutdown()


async def tp_shows(s: WindowSession, comp: ui.Component, parts: list[str]) -> bool:
    fields = await drive(s, "probe", id=comp.id, selector="input:not([type=hidden])")
    return [f["value"] for f in fields[: len(parts)]] == parts
