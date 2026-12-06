"""P04.01 forms: validators, nested/repeated/conditional fields, dirty/touched/
reset, server validation, async submit with cancel (no runtime)."""

from __future__ import annotations

import asyncio
import threading
from collections.abc import AsyncIterator, Mapping
from dataclasses import dataclass, field
from typing import Any

import pytest

from neutralino import ui
from neutralino.errors import ValidationError
from neutralino.execution import ExecutionEngine
from neutralino.types import UNSET
from neutralino.ui import validators as v
from neutralino.ui._forms import collect, flatten, nest


@dataclass
class FakeCore:
    engine: ExecutionEngine
    limits: ui.UiLimits = field(default_factory=ui.UiLimits)
    errors: list[tuple[str, BaseException]] = field(default_factory=list[tuple[str, BaseException]])

    def report_error(
        self, window: Any, err: BaseException, where: str, *, notify: bool = True
    ) -> None:
        self.errors.append((where, err))


@dataclass
class FakeWindow:
    core: FakeCore


@pytest.fixture
async def window() -> AsyncIterator[FakeWindow]:
    engine = ExecutionEngine()
    yield FakeWindow(FakeCore(engine))
    await engine.shutdown(grace=0.1)


async def submit(form: ui.Form, window: FakeWindow, snap: Mapping[str, Any] | None = None) -> Any:
    return await form.handle_submit(snap or {}, window)  # type: ignore[arg-type]


# ------------------------------------------------------------- validators
def test_validators_return_typed_errors() -> None:
    e = v.required()("")
    assert isinstance(e, ui.FieldError) and e.code == "required" and str(e) == "Required"
    assert v.required()("x") is None
    assert v.required()(False) is not None  # an unchecked required checkbox
    assert v.not_empty()("   ") is not None and v.not_empty()(" a ") is None
    assert v.email()("a@b.org") is None
    err = v.email()("nope")
    assert err is not None and err.code == "email"
    assert v.email()("") is None  # empty: only required() reports it
    assert v.url()("https://x.org/a") is None and v.url()("javascript:alert(1)") is not None
    ln = v.length(min=3, max=5)
    got = ln("ab")
    assert got is not None and got.code == "length" and got.params == {"min": 3, "max": 5}
    assert str(got) == "Must be 3 to 5 characters"
    assert ln("abcd") is None and ln("abcdef") is not None
    assert v.matches(r"[a-z]+")("abc") is None and v.matches(r"[a-z]+")("ab1") is not None
    assert v.range(min=1, max=10)(5) is None
    r = v.range(min=1, max=10)(11)
    assert r is not None and r.code == "range" and str(r) == "Must be between 1 and 10"
    assert v.range(min=1)("x") is not None  # not a number
    assert v.range(max=1)(float("nan")) is not None
    assert v.integer()(3) is None and v.integer()(3.5) is not None
    assert v.is_number()("2.5") is None and v.is_number()("x") is not None
    assert v.one_of(["a", "b"])("a") is None and v.one_of(["a", "b"])(["a", "c"]) is not None
    m = v.matches_field("password")
    assert m("x", {"password": "x"}) is None
    assert m("x", {"password": "y"}) is not None
    assert v.matches_field("a.b")("1", {"a": {"b": "1"}}) is None
    both = v.all_of(v.required(), v.email(), lambda s: "no example.org" if "example" in s else None)
    assert both("")
    assert both("a@b.org") is None
    e2 = both("a@example.org")
    assert e2 is not None and e2.code == "invalid" and str(e2) == "no example.org"


@pytest.mark.parametrize(
    "call",
    [
        lambda: v.length(),
        lambda: v.length(min=-1),
        lambda: v.range(min=float("inf")),
        lambda: v.range(),
        lambda: v.matches(""),
        lambda: v.matches("(" * 3),
        lambda: v.matches("a" * 201),
        lambda: v.matches_field(""),
        lambda: v.all_of(),
    ],
)
def test_validator_factories_reject_bad_parameters(call: Any) -> None:
    with pytest.raises(ValidationError):
        call()


def test_validators_from_spec_declarative_only() -> None:
    rule = v.from_spec({"required": True, "min_length": 3, "pattern": "^[a-z]+$"})
    assert rule is not None
    assert rule("") is not None and rule("ab") is not None and rule("Abc") is not None
    assert rule("abc") is None
    assert v.from_spec({}) is None
    with pytest.raises(ValidationError, match="unknown validation keys"):
        v.from_spec({"validate": "lambda v: True"})
    with pytest.raises(ValidationError, match="boolean"):
        v.from_spec({"required": "yes"})
    with pytest.raises(ValidationError):
        v.from_spec({"one_of": "abc"})
    e = v.from_spec({"email": True, "message": "Bad mail"})
    assert e is not None and str(e("x")) == "Bad mail"


# ------------------------------------------------------- nested / repeated
def line_template() -> None:
    ui.TextInput(name="sku", value="")
    ui.NumberInput(name="qty", value=1)


def order_form(**kw: Any) -> tuple[ui.Form, ui.FieldList]:
    form = ui.Form(**kw)
    with form:
        with ui.Field(name="company"):
            ui.TextInput(name="name", value="ACME", required=True)
            ui.TextInput(name="address.city", value="Oslo")
        lines = ui.FieldList(
            name="lines",
            template=line_template,
            initial=[{"sku": "A", "qty": 2}, {"sku": "B", "qty": 3}],
            min_items=1,
            max_items=3,
        )
    return form, lines


def test_paths_and_nested_values() -> None:
    form, lines = order_form()
    assert sorted(form.fields()) == [
        "company.address.city",
        "company.name",
        "lines.0.qty",
        "lines.0.sku",
        "lines.1.qty",
        "lines.1.sku",
    ]
    assert form.values() == {
        "company": {"name": "ACME", "address": {"city": "Oslo"}},
        "lines": [{"sku": "A", "qty": 2}, {"sku": "B", "qty": 3}],
    }
    assert lines.values() == [{"sku": "A", "qty": 2}, {"sku": "B", "qty": 3}]
    assert not form.dirty and form.touched == frozenset()


def test_nest_and_flatten_helpers() -> None:
    assert nest({"a.b": 1, "l.1.x": 3, "l.0.x": 2}, {"l": 2}) == {
        "a": {"b": 1},
        "l": [{"x": 2}, {"x": 3}],
    }
    assert nest({}, {"l": 0}) == {"l": []}
    assert dict(flatten({"a": {"b": 1, "c": {"d": 2}}, "e": [1]})) == {
        "a.b": 1,
        "a.c.d": 2,
        "e": [1],
    }


def test_duplicate_paths_and_bad_names_rejected() -> None:
    with ui.Form() as form, ui.Field(name="a"):
        ui.TextInput(name="b")
    ui.TextInput(name="a.b").move_to(form)
    with pytest.raises(ValidationError, match="duplicate"):
        form.fields()
    with ui.Form() as f2:
        ui.TextInput(name="a..b")
    with pytest.raises(ValidationError, match="empty path segment"):
        f2.fields()


def test_fieldlist_add_remove_move_with_limits_and_stable_keys() -> None:
    form, lines = order_form()
    first, second = lines.items
    ev = lines._on_client_event("add", {})  # pyright: ignore[reportPrivateUsage]
    third = lines.items[2]
    assert ev.payload == {"key": third.id}
    assert form.values()["lines"][2] == {"sku": "", "qty": 1}
    with pytest.raises(ValidationError, match="at most 3"):
        lines._on_client_event("add", {})  # pyright: ignore[reportPrivateUsage]
    lines._on_client_event("move", {"key": third.id, "index": 0})  # pyright: ignore[reportPrivateUsage]
    assert [i.id for i in lines.items] == [third.id, first.id, second.id]
    assert sorted(form.fields())[2:4] == ["lines.0.qty", "lines.0.sku"]
    assert form.fields()["lines.0.sku"] in third.walk()
    lines._on_client_event("remove", {"key": first.id})  # pyright: ignore[reportPrivateUsage]
    lines._on_client_event("remove", {"key": third.id})  # pyright: ignore[reportPrivateUsage]
    assert first.disposed and [i.id for i in lines.items] == [second.id]
    with pytest.raises(ValidationError, match="at least 1"):
        lines._on_client_event("remove", {"key": second.id})  # pyright: ignore[reportPrivateUsage]
    with pytest.raises(ValidationError, match="no item"):
        lines._on_client_event("move", {"key": "n0", "index": 0})  # pyright: ignore[reportPrivateUsage]
    for bad in ({"key": 3}, {"key": second.id, "index": "1"}, {"key": second.id, "x": 1}):
        with pytest.raises(ValidationError):
            lines._on_client_event("move", bad)  # pyright: ignore[reportPrivateUsage]
    assert form.dirty and "lines" in form.dirty_fields()


def test_fieldlist_without_template_cannot_add_and_items_must_be_items() -> None:
    fl = ui.FieldList(name="x")
    assert fl.get_prop("addable") is False
    with pytest.raises(ValidationError):
        fl._on_client_event("add", {})  # pyright: ignore[reportPrivateUsage]
    with pytest.raises(ValidationError, match="FieldListItem"):
        fl.add(ui.Text("no"))
    with pytest.raises(ValidationError, match="callable"):
        ui.FieldList(template="lambda: 1")  # type: ignore[arg-type]
    fixed = ui.FieldList(name="y", template=line_template, removable=False, reorderable=False)
    item = fixed.append({"sku": "Z"})
    with pytest.raises(ValidationError, match="cannot be removed"):
        fixed._on_client_event("remove", {"key": item.id})  # pyright: ignore[reportPrivateUsage]
    with pytest.raises(ValidationError, match="reordered"):
        fixed._on_client_event("move", {"key": item.id, "index": 0})  # pyright: ignore[reportPrivateUsage]


def test_template_with_values_argument() -> None:
    seen: list[dict[str, Any]] = []

    def tpl(values: dict[str, Any]) -> None:
        seen.append(values)
        ui.TextInput(name="sku", label=f"SKU {values.get('sku', '')}")

    fl = ui.FieldList(name="l", template=tpl, initial=[{"sku": "Q"}])
    assert seen == [{"sku": "Q"}]
    assert collect(fl.items[0]).fields["sku"].get_prop("value") == "Q"


async def test_submit_nested_values_and_path_keyed_errors(window: FakeWindow) -> None:
    got: list[dict[str, Any]] = []

    def check(values: dict[str, Any]) -> dict[str, str] | None:
        if sum(line["qty"] for line in values["lines"]) > 4:
            return {
                "lines": "Too many units",
                "lines.1.qty": "Reduce",
                "company.name": "Over quota",
            }
        return None

    form, lines = order_form(validate=check, on_submit=lambda e: got.append(e.values))
    f = form.fields()
    res = await submit(form, window, {f["lines.1.qty"].id: 3, f["company.address.city"].id: "Rome"})
    assert res["ok"] is False
    assert lines.error == "Too many units"
    assert f["lines.1.qty"].get_prop("error") == "Reduce"
    assert form.errors["company.name"].message == "Over quota"
    assert res["errors"][lines.id] == "Too many units"
    res = await submit(form, window, {f["lines.1.qty"].id: 1, f["company.address.city"].id: "Rome"})
    assert res == {"ok": True, "errors": {}, "error": None}
    await asyncio.sleep(0.05)
    assert got == [
        {
            "company": {"name": "ACME", "address": {"city": "Rome"}},
            "lines": [{"sku": "A", "qty": 2}, {"sku": "B", "qty": 1}],
        }
    ]
    assert lines.get_prop("error") is ui.Text().text  # cleared (UNSET)
    assert form.errors == {}
    assert form.touched == frozenset({"lines.1.qty", "company.address.city"})
    assert form.dirty and form.dirty_fields() == ["company.address.city", "lines.1.qty"]


async def test_cross_field_and_required_and_type_errors(window: FakeWindow) -> None:
    with ui.Form() as form:
        pw = ui.PasswordInput(name="password", value="", required=True)
        again = ui.PasswordInput(name="again", value="", validator=v.matches_field("password"))
        age = ui.NumberInput(name="age", validator=v.range(min=18))
    res = await submit(form, window, {pw.id: "", again.id: "x", age.id: "old"})
    assert res["ok"] is False
    assert form.errors["password"].code == "required"
    assert form.errors["age"].code == "type"
    res = await submit(form, window, {pw.id: "s3cret", again.id: "nope", age.id: 12})
    assert form.errors["again"].code == "matches_field"
    assert form.errors["age"].code == "range"
    res = await submit(form, window, {pw.id: "s3cret", again.id: "s3cret", age.id: 30})
    assert res["ok"] is True


async def test_async_server_validator_and_form_level_error(window: FakeWindow) -> None:
    taken = {"admin", "root"}

    async def available(name: str) -> ui.FieldError | None:
        await asyncio.sleep(0.01)  # e.g. a database or HTTP lookup
        return ui.FieldError("taken", f"{name} is taken") if name in taken else None

    async def whole(values: dict[str, Any]) -> str | None:
        return "Server rejected the request" if values["user"] == "blocked" else None

    with ui.Form(validate=whole) as form:
        user = ui.TextInput(name="user", validator=available)
    res = await submit(form, window, {user.id: "root"})
    assert res["errors"] == {user.id: "root is taken"} and form.errors["user"].code == "taken"
    res = await submit(form, window, {user.id: "blocked"})
    assert res["error"] == "Server rejected the request" and form.errors[""].code == "invalid"
    assert (await submit(form, window, {user.id: "alice"}))["ok"] is True


async def test_conditional_fields_hidden_not_validated_or_submitted(window: FakeWindow) -> None:
    got: list[dict[str, Any]] = []
    with ui.Form(on_submit=lambda e: got.append(e.values)) as form:
        kind = ui.Select(name="kind", data=["person", "company"], value="person")
        with ui.Field(name="company") as company:
            vat = ui.TextInput(name="vat", required=True)
    form.show_when(company, lambda vals: vals.get("kind") == "company")
    assert company.visible is False
    assert "company.vat" in form.layout().hidden
    # Hidden: required is not enforced and the value is not submitted.
    assert (await submit(form, window, {kind.id: "person"}))["ok"] is True
    await asyncio.sleep(0.05)
    assert got[-1] == {"kind": "person"}
    # The submitted snapshot decides visibility before validation.
    res = await submit(form, window, {kind.id: "company", vat.id: ""})
    assert res["ok"] is False and company.visible is True
    assert (await submit(form, window, {kind.id: "company", vat.id: "NO123"}))["ok"] is True
    await asyncio.sleep(0.05)
    assert got[-1] == {"kind": "company", "company": {"vat": "NO123"}}
    # A committed change from the page re-evaluates conditions at once.
    kind._on_client_event("change", {"value": "person"})  # pyright: ignore[reportPrivateUsage]
    assert company.visible is False and kind.touched


async def test_async_submit_can_be_cancelled(window: FakeWindow) -> None:
    started = asyncio.Event()
    finished: list[bool] = []

    async def slow(e: ui.SubmitEvent) -> None:
        started.set()
        await asyncio.sleep(10)
        finished.append(True)

    form = ui.Form(on_submit=slow, cancelable=True)
    with form:
        ui.TextInput(name="a", value="x")
    assert form.cancel_submit() is False  # nothing running
    task = asyncio.ensure_future(submit(form, window))
    await asyncio.wait_for(started.wait(), 2)
    assert form.submitting
    form._on_client_event("cancel", {})  # pyright: ignore[reportPrivateUsage] # the page's Cancel
    res = await asyncio.wait_for(task, 2)
    assert res == {"ok": False, "errors": {}, "error": "Submission cancelled", "cancelled": True}
    assert finished == [] and form.submitting is False
    # Cancellation of the RPC request itself still propagates.
    task = asyncio.ensure_future(submit(form, window))
    await asyncio.sleep(0.05)
    task.cancel()
    with pytest.raises(asyncio.CancelledError):
        await task
    assert form.submitting is False


async def test_cancel_from_another_thread(window: FakeWindow) -> None:
    started = asyncio.Event()

    async def slow() -> None:
        started.set()
        await asyncio.sleep(10)

    form = ui.Form(on_submit=slow)
    task = asyncio.ensure_future(submit(form, window))
    await asyncio.wait_for(started.wait(), 2)
    ok = await asyncio.to_thread(form.cancel_submit)
    assert ok and (await asyncio.wait_for(task, 2))["cancelled"] is True


async def test_overlapping_submissions_run_on_submit_once(window: FakeWindow) -> None:
    """P11-A06: the busy flag was set only after async validators had run, so
    a second submission during validation also reached on_submit."""
    validating, release = asyncio.Event(), asyncio.Event()
    calls: list[dict[str, Any]] = []

    async def check(value: Any) -> None:
        validating.set()
        await release.wait()

    form = ui.Form(on_submit=lambda e: calls.append(dict(e.values)))
    with form:
        name = ui.TextInput(name="name", validator=check)
    first = asyncio.ensure_future(submit(form, window, {name.id: "a"}))
    await asyncio.wait_for(validating.wait(), 2)
    assert form.submitting
    second = await submit(form, window, {name.id: "b"})
    assert second["busy"] is True
    release.set()
    assert (await asyncio.wait_for(first, 2))["ok"] is True
    assert calls == [{"name": "a"}] and form.submitting is False
    # A failed validation releases the flag too.
    form.validate_fn = lambda values: "no"
    assert (await submit(form, window, {name.id: "c"}))["ok"] is False
    assert form.submitting is False and "busy" not in (await submit(form, window, {name.id: "d"}))


def test_dirty_touched_and_reset_to_initial_and_new_initial() -> None:
    form, lines = order_form()
    name = form.field("company.name")
    name._on_client_event("change", {"value": "Beta"})  # pyright: ignore[reportPrivateUsage]
    lines._on_client_event("add", {})  # pyright: ignore[reportPrivateUsage]
    name.update(error="bad")
    assert form.dirty and form.is_touched("company.name") and len(lines.items) == 3
    form.reset()
    assert not form.dirty and form.touched == frozenset()
    assert name.value == "ACME" and name.get_prop("error") is ui.Text().text
    assert len(lines.items) == 2 and form.values()["lines"][1] == {"sku": "B", "qty": 3}
    form.reset({"company": {"name": "Gamma"}})
    assert name.value == "Gamma" and not form.dirty
    with pytest.raises(ValidationError, match="no field"):
        form.reset({"nope": 1})
    form._on_client_event("reset", {})  # pyright: ignore[reportPrivateUsage] # Button type=reset
    assert name.value == "Gamma"


def test_set_errors_by_path_and_clear() -> None:
    form, lines = order_form()
    form.set_errors(
        {"company.name": "Taken", "lines": ui.FieldError("min", "Need two"), "": "Oops"}
    )
    assert form.field("company.name").get_prop("error") == "Taken"
    assert lines.error == "Need two" and form.error == "Oops"
    form.set_errors({"company.name": None})
    assert "company.name" not in form.errors
    with pytest.raises(ValidationError, match="no field"):
        form.set_errors({"x.y": "no"})
    form.clear_errors()
    assert form.errors == {} and lines.get_prop("error") is ui.Text().text


def test_sync_policy_is_a_typed_per_instance_prop() -> None:
    t = ui.TextInput(name="a", sync="blur")
    assert t.sync == "blur" and t.to_node()["props"]["sync"] == "blur"
    assert ui.TextInput().sync == "debounce" and ui.Select().sync == "change"
    t.sync = "change"
    assert t.get_prop("sync") == "change"
    with pytest.raises(ValidationError):
        ui.TextInput(sync="later")  # type: ignore[arg-type]


def test_show_when_validates_and_disposes() -> None:
    with ui.Form() as form:
        a = ui.Checkbox(name="a", checked=False)
        b = ui.TextInput(name="b")
    with pytest.raises(ValidationError):
        form.show_when(b, "a == True")  # type: ignore[arg-type]
    sub = form.show_when(b, lambda vals: vals["a"])
    assert b.visible is False
    a._on_client_event("change", {"value": True})  # pyright: ignore[reportPrivateUsage]
    assert b.visible is True
    sub.dispose()
    a._on_client_event("change", {"value": False})  # pyright: ignore[reportPrivateUsage]
    assert b.visible is True


async def test_typed_date_values_reach_validators_conditions_and_handler(
    window: FakeWindow,
) -> None:
    """Integration of the P04 data forms with the P04.04 typed value kinds:
    everything Python sees is a ``date``; what is committed stays the wire form."""
    import datetime as dt

    seen: dict[str, Any] = {}

    def check_start(value: Any, values: Any = None) -> Any:
        seen["field"] = value
        return None if value is None or value.year >= 2026 else ui.FieldError("range", "too early")

    def check_form(values: Mapping[str, Any]) -> Any:
        seen["form"] = values["trip"]["start"]
        return None

    got: list[dict[str, Any]] = []
    with ui.Form(on_submit=lambda e: got.append(e.values), validate=check_form) as form:
        kind = ui.Select(name="kind", data=["day", "trip"], value="trip")
        with ui.Field(name="trip") as trip:
            start = ui.DateInput(name="start", validator=check_start)
    conds: list[Any] = []

    def show(vals: Mapping[str, Any]) -> bool:
        conds.append(vals.get("trip", {}).get("start"))
        return vals.get("kind") == "trip"

    form.show_when(trip, show)
    assert trip.visible is True

    res = await submit(form, window, {kind.id: "trip", start.id: "2025-12-31"})
    assert res["ok"] is False and form.errors["trip.start"].code == "range"
    assert seen["field"] == dt.date(2025, 12, 31)

    res = await submit(form, window, {kind.id: "trip", start.id: "2026-03-29"})
    assert res["ok"] is True
    await asyncio.sleep(0.05)
    assert seen["field"] == dt.date(2026, 3, 29) and seen["form"] == dt.date(2026, 3, 29)
    assert dt.date(2026, 3, 29) in conds  # conditions see the typed snapshot value
    assert got[-1] == {"kind": "trip", "trip": {"start": dt.date(2026, 3, 29)}}
    # committed as the wire value, read back typed
    assert start._props["value"] == "2026-03-29"  # pyright: ignore[reportPrivateUsage]
    assert start.value == dt.date(2026, 3, 29)
    assert form.values() == {"kind": "trip", "trip": {"start": dt.date(2026, 3, 29)}}
    # an invalid wire date is a type error on that path, nothing committed
    res = await submit(form, window, {start.id: "2026-02-30"})
    assert res["ok"] is False and "trip.start" in form.errors
    assert start.value == dt.date(2026, 3, 29)


async def test_sync_validators_and_providers_run_off_the_loop(window: FakeWindow) -> None:
    """P11-A03: sync table providers, field validators and the form's
    ``validate=`` ran on the event-loop thread (docs: sync callbacks run on
    worker threads), so a slow query froze every window."""
    loop_thread = threading.get_ident()
    seen: dict[str, int] = {}

    def check(value: Any) -> None:
        seen["validator"] = threading.get_ident()

    def whole(values: dict[str, Any]) -> None:
        seen["validate"] = threading.get_ident()

    def provider(q: ui.TableQuery) -> list[dict[str, Any]]:
        seen["provider"] = threading.get_ident()
        return [{"id": 1}]

    form = ui.Form(validate=whole, on_submit=lambda: None)
    with form:
        name = ui.TextInput(name="n", validator=check)
    assert (await submit(form, window, {name.id: "x"}))["ok"] is True
    table = ui.DataTable(columns=[{"key": "id"}], provider=provider)
    res = await table.handle_query({"offset": 0, "limit": 5}, window)  # type: ignore[arg-type]
    assert res["rows"] == [{"id": 1}]
    assert set(seen) == {"validator", "validate", "provider"}
    assert loop_thread not in seen.values(), seen


# ------------------------------------------- R2: submit enforces constraints
async def test_submit_enforces_declared_constraints_like_change(window: FakeWindow) -> None:
    """R2a: min/max, max_length, min_date/max_date and FieldList min_items/
    max_items are checked on change but were skipped on submit, so a page
    could submit values the change path rejects."""
    import datetime as dt

    with ui.Form() as form:
        qty = ui.NumberInput(name="qty", value=1, min=0, max=10)
        code = ui.TextInput(name="code", value="", max_length=3)
        when = ui.DatePickerInput(name="when", min_date=dt.date(2026, 1, 1))
        with ui.Field(name="g"):
            inner = ui.NumberInput(name="n", value=1, min=0, max=5)
        lines = ui.FieldList(name="lines", template=line_template, min_items=1, max_items=3)
    with pytest.raises(ValidationError):  # the change path rejects these
        qty._on_client_event("change", {"value": 50})  # pyright: ignore[reportPrivateUsage]
    res = await submit(
        form,
        window,
        {qty.id: 50, code.id: "abcd", when.id: "2025-06-01", inner.id: 9},
    )
    assert res["ok"] is False
    assert set(form.errors) == {"qty", "code", "when", "g.n", "lines"}, form.errors
    assert form.errors["qty"].code == "constraint" and "max" in str(form.errors["qty"])
    assert form.errors["lines"].code == "min_items"
    assert qty.value == 1  # nothing committed
    lines.append()
    res = await submit(
        form, window, {qty.id: 5, code.id: "abc", when.id: "2026-06-01", inner.id: 2}
    )
    assert res["ok"] is True, res


# ------------------------------------------- R2: stale async field validation
async def test_stale_async_field_validation_does_not_overwrite_newer(window: FakeWindow) -> None:
    """R2b: with validate_on="change" a slow validation of an older value
    (A) finished after the newer one (B) and overwrote its result."""
    release = {"A": asyncio.Event(), "B": asyncio.Event()}
    started = {"A": asyncio.Event(), "B": asyncio.Event()}
    tasks: list[asyncio.Task[Any]] = []

    async def slow(value: str) -> str | None:
        started[value].set()
        await release[value].wait()
        return "A is bad" if value == "A" else None

    @dataclass
    class LiveWindow(FakeWindow):
        live: bool = True

        def call_soon(self, fn: Any, *args: Any, label: str = "") -> None:
            tasks.append(asyncio.ensure_future(fn(*args)))

    with ui.Form(validate_on="change") as form:
        user = ui.TextInput(name="user", validator=slow)
    form._window = LiveWindow(window.core)  # type: ignore[assignment] # pyright: ignore[reportPrivateUsage]
    user._on_client_event("change", {"value": "A"})  # pyright: ignore[reportPrivateUsage]
    await started["A"].wait()
    user._on_client_event("change", {"value": "B"})  # pyright: ignore[reportPrivateUsage]
    await started["B"].wait()
    release["B"].set()
    await tasks[1]
    release["A"].set()
    await tasks[0]
    assert form.errors == {}
    assert user.get_prop("error") is ui.Text().text  # UNSET: B's (valid) result stands


# ------------------------------------------- R2: conflicting field paths
@pytest.mark.parametrize(
    ("build", "paths"),
    [
        (lambda: (ui.TextInput(name="a"), ui.TextInput(name="a.b")), ("a", "a.b")),
        (lambda: (ui.TextInput(name="a.b"), ui.TextInput(name="a")), ("a", "a.b")),
        (
            lambda: (
                ui.FieldList(name="lines", template=line_template, initial=[{}]),
                ui.TextInput(name="lines.x"),
            ),
            ("lines", "lines.x"),
        ),
        (
            lambda: (
                ui.FieldList(name="lines", template=line_template, initial=[{}]),
                ui.TextInput(name="lines.0"),
            ),
            ("lines.0", "lines.0.sku"),  # a value at an item index
        ),
        (
            lambda: (
                ui.FieldList(name="lines", template=line_template, initial=[{}]),
                ui.TextInput(name="lines.5.sku"),
            ),
            ("lines", "lines.5.sku"),
        ),
    ],
)
def test_conflicting_hierarchical_paths_rejected(build: Any, paths: tuple[str, str]) -> None:
    """R2c: overlapping paths made nest() raise TypeError/IndexError or
    silently drop one value."""
    with ui.Form() as form:
        build()
    with pytest.raises(ValidationError, match="conflict") as info:
        form.fields()
    for p in paths:
        assert repr(p) in str(info.value)


def test_group_and_value_field_with_same_path_rejected() -> None:
    with ui.Form() as form:
        with ui.Field(name="a"):
            ui.TextInput(name="b")
        ui.TextInput(name="a")
    with pytest.raises(ValidationError, match="'a'"):
        form.fields()


@pytest.mark.parametrize(
    ("flat", "lists"),
    [
        ({"a": 1, "a.b": 2}, None),
        ({"a.b": 2, "a": 1}, None),
        ({"l.x": 1}, {"l": 1}),
        ({"l.3.x": 1}, {"l": 1}),
        ({"l.0": 1}, {"l": 1}),
        ({"l": 1}, {"l": 1}),
        ({"a": {"b": 1}, "a.c": 2}, None),  # a dict *value* is a leaf
    ],
)
def test_nest_raises_validation_error_on_conflict(
    flat: dict[str, Any], lists: dict[str, int] | None
) -> None:
    with pytest.raises(ValidationError, match="conflict"):
        nest(flat, lists)


# ------------------------------------------- untouched text inputs (F10 S1)
TEXT_INPUTS = [
    ui.TextInput,
    ui.Textarea,
    ui.PasswordInput,
    ui.SearchInput,
    ui.JsonInput,
    ui.MaskInput,
    ui.PhoneInput,
    ui.PinInput,
    ui.Autocomplete,
]


@pytest.mark.parametrize("cls", TEXT_INPUTS)
async def test_untouched_text_input_submits_an_empty_string(cls: Any, window: FakeWindow) -> None:
    """S1: an untouched text input (no ``value=``) submitted None and the
    form refused it ("None is not allowed"); its natural empty value is ""."""
    got: list[Any] = []
    with ui.Form(on_submit=lambda e: got.append(e.values)) as form:
        field = cls(name="note")
    assert field.value == ""
    assert form.values() == {"note": ""}
    res = await submit(form, window)
    assert res["ok"], res
    assert got == [{"note": ""}]
    assert not form.dirty and not field.touched
    # A page snapshot carrying null for the untouched field reads the same.
    res = await submit(form, window, {field.id: None})
    assert res["ok"], res
    assert got[-1] == {"note": ""}


async def test_untouched_required_text_input_reports_required(window: FakeWindow) -> None:
    with ui.Form() as form:
        title = ui.TextInput(name="title", required=True)
    res = await submit(form, window)
    assert not res["ok"]
    assert res["errors"] == {title.id: "Required"}
    assert form.errors["title"].code == "required"


def test_untouched_text_input_value_outside_a_form_is_empty() -> None:
    """D1: handlers outside a form read ``Unset`` from an untouched input."""
    assert ui.TextInput().value == ""
    assert ui.Textarea().value == ""
    with pytest.raises(ValidationError, match="None is not allowed"):
        ui.TextInput(value=None)  # type: ignore[arg-type]


def test_nullable_inputs_keep_none_for_no_value() -> None:
    assert ui.Select(data=["a"]).value is UNSET
    assert ui.NumberInput().value is UNSET
