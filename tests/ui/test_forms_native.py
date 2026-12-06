"""P04.01 forms on the real runtime (WebKitGTK under a private Xvfb).

Nested Field scopes, a FieldList (add / remove / reorder with stable keys),
conditional fields, server validation (sync + async, on change and on
submit), async submit with cancel, dirty/touched/reset, the explicit fresh
snapshot and, above all, that a submission carries text typed into a
debounced field that has not synced yet (real X key presses then Enter).
"""

from __future__ import annotations

import asyncio
import subprocess
from pathlib import Path
from typing import Any

import pytest

from neutralino import ui
from neutralino.ui._forms import collect
from neutralino.ui._session import WindowSession
from tests.support import native
from tests.ui.support import DRIVER, drive, until, wait_driver

pytestmark = [pytest.mark.native, pytest.mark.e2e]


def make_app(sandbox: native.Sandbox, runtime_bin: Path, title: str) -> ui.AsyncApplication:
    app = ui.AsyncApplication(
        title=title, width=1000, height=900, runtime=runtime_bin, env=sandbox.env()
    )
    app.add_js_module(DRIVER)
    return app


async def mount(app: ui.AsyncApplication) -> WindowSession:
    await app.start()
    s = (await app.wait_for_window()).session
    await wait_driver(s)
    await s.drain()
    return s


async def settle(s: WindowSession) -> None:
    await drive(s, "flush")
    await s.drain()
    await asyncio.sleep(0.05)
    await s.drain()


def xdo(sandbox: native.Sandbox, title: str, *args: str) -> None:
    """Real X input to the app window (private Xvfb)."""
    env = {**sandbox.env(), "DISPLAY": sandbox.display}
    win = subprocess.run(
        ["xdotool", "search", "--name", title], env=env, capture_output=True, text=True, check=True
    ).stdout.split()[-1]
    subprocess.run(["xdotool", "windowfocus", "--sync", win], env=env, check=True)
    subprocess.run(["xdotool", *args], env=env, check=True)


def item_field(fl: ui.FieldList, index: int, name: str) -> ui.ValueComponent:
    return collect(fl.items[index]).fields[name]


async def test_typed_then_enter_submits_unsynced_draft_nested_list_conditional(
    sandbox: native.Sandbox, runtime_bin: Path
) -> None:
    title = "Forms P04 A"
    app = make_app(sandbox, runtime_bin, title)
    submits: list[dict[str, Any]] = []
    changes: list[Any] = []

    def line() -> None:
        ui.TextInput(name="sku", label="SKU", value="")
        ui.NumberInput(
            name="qty", label="Qty", value=1, validator=ui.validators.range(min=1, max=99)
        )

    def totals(values: dict[str, Any]) -> dict[str, str] | None:
        if not values["lines"]:
            return {"lines": "Add at least one line"}
        return None

    with (
        app.page("/"),
        ui.Form(on_submit=lambda e: submits.append(e.values), validate=totals) as form,
    ):
        note = ui.TextInput(label="Note", name="note", value="", debounce=5000)
        note.on("change", lambda e: changes.append(e.value))
        with ui.Field(name="company", legend="Company"):
            cname = ui.TextInput(label="Name", name="name", value="ACME", required=True)
            city = ui.TextInput(label="City", name="address.city", value="Oslo")
        kind = ui.Select(label="Kind", name="kind", data=["person", "business"], value="person")
        with ui.Field(name="tax") as tax:
            vat = ui.TextInput(
                label="VAT",
                name="vat",
                value="",
                validator=ui.validators.all_of(
                    ui.validators.required(), ui.validators.matches(r"[A-Z]{2}\d{3,}")
                ),
            )
        lines = ui.FieldList(
            name="lines",
            label="Lines",
            template=line,
            initial=[{"sku": "A-1", "qty": 2}],
            max_items=3,
            add_label="Add line",
        )
        ui.Button("Save", type="submit")
    form.show_when(tax, lambda vals: vals.get("kind") == "business")
    s = await mount(app)
    try:
        assert await drive(s, "exists", id=vat.id) is False  # conditional: hidden at start

        # 1. Real keys: type into the debounced (5 s) field, then Enter at once.
        await drive(s, "focus", id=note.id)
        xdo(sandbox, title, "type", "--delay", "20", "urgent")
        xdo(sandbox, title, "key", "Return")
        await until(lambda: submits, timeout=10)
        assert submits[-1] == {
            "note": "urgent",
            "company": {"name": "ACME", "address": {"city": "Oslo"}},
            "kind": "person",
            "lines": [{"sku": "A-1", "qty": 2}],
        }
        assert note.value == "urgent" and changes in ([], ["urgent"])

        # 2. FieldList: add, type into the new item, reorder, remove.
        first = lines.items[0]
        await drive(s, "clickSelector", selector=f'[data-ui-id="{lines.id}"] [data-fl-add]')
        await until(lambda: len(lines.items) == 2)
        second = lines.items[1]
        await until(lambda: drive(s, "exists", id=item_field(lines, 1, "sku").id))
        await drive(s, "type", id=item_field(lines, 1, "sku").id, text="B-2")
        await drive(s, "clickSelector", selector=f'[data-fl-item="{second.id}"] [data-fl-up]')
        await until(lambda: [i.id for i in lines.items] == [second.id, first.id])
        order = await drive(
            s, "selAttrs", selector=f'[data-ui-id="{lines.id}"] [data-fl-item]', name="data-fl-item"
        )
        assert order == [second.id, first.id]  # the page shows Python's order, same keys
        await drive(s, "submitForm", id=form.id)
        await until(lambda: len(submits) == 2)
        assert submits[-1]["lines"] == [{"sku": "B-2", "qty": 1}, {"sku": "A-1", "qty": 2}]
        # remove both -> the form validator reports a list-level error
        await drive(s, "clickSelector", selector=f'[data-fl-item="{first.id}"] [data-fl-remove]')
        await until(lambda: first.disposed)
        await drive(s, "clickSelector", selector=f'[data-fl-item="{second.id}"] [data-fl-remove]')
        await until(lambda: not lines.items)
        await drive(s, "waitSelector", selector=f'[data-ui-id="{lines.id}"] [data-fl-empty]')
        await drive(s, "submitForm", id=form.id)
        await until(lambda: lines.error == "Add at least one line")
        await drive(
            s,
            "waitSelector",
            selector=f'[data-ui-id="{lines.id}"] [data-ui-group-error]',
            text="Add at least one line",
        )
        assert len(submits) == 2

        # 3. Conditional field appears after a committed choice; then validates.
        await drive(s, "clickSelector", selector=f'[data-ui-id="{lines.id}"] [data-fl-add]')
        await until(lambda: len(lines.items) == 1)
        await drive(s, "chooseOption", id=kind.id, label="business")
        await drive(s, "waitExists", id=vat.id)
        await until(lambda: drive(s, "exists", id=item_field(lines, 0, "qty").id))
        await drive(s, "setText", id=item_field(lines, 0, "qty").id, text="500")
        await drive(s, "type", id=vat.id, text="no")
        await drive(s, "submitForm", id=form.id)
        await until(lambda: vat.get_prop("error") == "Invalid format")
        await until(lambda: drive(s, "fieldError", id=vat.id))
        assert await drive(s, "fieldError", id=vat.id) == "Invalid format"
        assert item_field(lines, 0, "qty").get_prop("error") == "Must be between 1 and 99"
        await drive(s, "setText", id=vat.id, text="NO123")
        await drive(s, "setText", id=item_field(lines, 0, "qty").id, text="5")
        await drive(s, "setText", id=cname.id, text="Beta")
        await drive(s, "submitForm", id=form.id)
        await until(lambda: len(submits) == 3)
        assert submits[-1] == {
            "note": "urgent",
            "company": {"name": "Beta", "address": {"city": "Oslo"}},
            "kind": "business",
            "tax": {"vat": "NO123"},
            "lines": [{"sku": "", "qty": 5}],
        }
        assert await drive(s, "fieldError", id=vat.id) is None
        assert city.value == "Oslo"
        st = await drive(s, "state")
        assert st["errors"] == [], st["errors"]
    finally:
        await app.shutdown()


async def test_enter_in_open_choice_dropdown_picks_option_not_submit(
    sandbox: native.Sandbox, runtime_bin: Path
) -> None:
    """S2: Enter while a Select/MultiSelect/Autocomplete/TagsInput dropdown is
    open chooses the highlighted option and never submits the form; with the
    dropdown closed, Enter submits as in any other field (real X keys)."""
    title = "Forms S2 Enter"
    app = make_app(sandbox, runtime_bin, title)
    submits: list[dict[str, Any]] = []
    fruits = ["apple", "banana", "cherry"]
    with app.page("/"), ui.Form(on_submit=lambda e: submits.append(e.values)):
        fruit = ui.Select(label="Fruit", name="fruit", data=fruits, searchable=True)
        many = ui.MultiSelect(label="Many", name="many", data=fruits, searchable=True, value=[])
        auto = ui.Autocomplete(label="Auto", name="auto", data=fruits, value="")
        tags = ui.TagsInput(label="Tags", name="tags", data=fruits, value=[])
        ui.Button("Save", type="submit")
    s = await mount(app)

    async def keys(field: ui.ValueComponent, *steps: tuple[str, ...]) -> None:
        assert await drive(s, "focus", id=field.id)
        for step in steps:
            xdo(sandbox, title, *step)
        await settle(s)

    try:
        # Searchable Select: filter, highlight, Enter picks it; no submit.
        await keys(fruit, ("type", "--delay", "20", "ban"), ("key", "Down"), ("key", "Return"))
        await until(lambda: fruit.value == "banana")
        # Dropdown open with nothing highlighted: Enter does nothing, no submit.
        await keys(many, ("type", "--delay", "20", "ch"), ("key", "Return"))
        assert submits == [] and many.value == []
        # MultiSelect: highlight then Enter adds the option; no submit.
        await keys(many, ("key", "Down"), ("key", "Return"))
        await until(lambda: many.value == ["cherry"])
        # Autocomplete: highlight then Enter takes the suggestion; no submit.
        await keys(auto, ("type", "--delay", "20", "ap"), ("key", "Down"), ("key", "Return"))
        await until(lambda: auto.value == "apple")
        # TagsInput: Enter adds the typed tag; no submit.
        await keys(tags, ("type", "--delay", "20", "kiwi"), ("key", "Return"))
        await until(lambda: tags.value == ["kiwi"])
        assert submits == []

        # Dropdown closed (Escape): Enter submits as in other fields.
        await keys(fruit, ("key", "Escape"), ("key", "Return"))
        await until(lambda: submits, timeout=10)
        assert submits == [
            {"fruit": "banana", "many": ["cherry"], "auto": "apple", "tags": ["kiwi"]}
        ]
        st = await drive(s, "state")
        assert st["errors"] == [], st["errors"]
    finally:
        await app.shutdown()


async def test_async_submit_cancel_reset_dirty_snapshot_and_blur_validation(
    sandbox: native.Sandbox, runtime_bin: Path
) -> None:
    app = make_app(sandbox, runtime_bin, "Forms P04 B")
    started = asyncio.Event()
    outcome: list[str] = []
    taken = {"root", "admin"}

    async def save(e: ui.SubmitEvent) -> None:
        started.set()
        try:
            await asyncio.sleep(30)
            outcome.append("saved")
        except asyncio.CancelledError:
            outcome.append("cancelled")
            raise

    async def available(name: str) -> ui.FieldError | None:
        await asyncio.sleep(0.05)  # server lookup
        return ui.FieldError("taken", f"{name} is taken") if name in taken else None

    with app.page("/"):
        with ui.Form(on_submit=save, cancelable=True, validate_on="change") as form:
            # use-focus-within: the section commits (and validates) when focus leaves it
            user = ui.TextInput(
                label="User", name="user", value="", sync="blur", validator=available
            )
            email = ui.TextInput(
                label="Email",
                name="email",
                value="a@b.org",
                sync="blur",
                validator=ui.validators.email(),
            )
            save_btn = ui.Button("Save", type="submit")
            reset_btn = ui.Button("Reset", type="reset")
        with ui.Form() as big:
            many = [ui.TextInput(name=f"f{i}", value="", sync="blur") for i in range(305)]
    s = await mount(app)
    try:
        # Blur policy: typing does not commit; leaving the field commits and validates.
        await drive(s, "type", id=user.id, text="root")
        await asyncio.sleep(0.4)
        await s.drain()
        assert user.value == "" and not form.touched
        await drive(s, "blur", id=user.id)
        await until(lambda: user.get_prop("error") == "root is taken")
        await until(lambda: drive(s, "fieldError", id=user.id))
        assert await drive(s, "fieldError", id=user.id) == "root is taken"
        assert form.touched == frozenset({"user"}) and form.dirty
        await drive(s, "setText", id=user.id, text="alice")
        await drive(s, "blur", id=user.id)
        await until(lambda: user.get_prop("error") is ui.Text().text)
        # Fresh snapshot: a draft that was not committed yet.
        await drive(s, "setText", id=email.id, text="new@b.org")
        snap = await form.snapshot()
        assert snap == {"user": "alice", "email": "new@b.org"} and email.value == "a@b.org"

        # Async submit with cancel from the page.
        await drive(s, "click", id=save_btn.id)
        await asyncio.wait_for(started.wait(), 10)
        assert form.submitting
        await drive(s, "waitSelector", selector=f'[data-ui-id="{form.id}"] [data-ui-form-cancel]')
        await drive(s, "clickSelector", selector=f'[data-ui-id="{form.id}"] [data-ui-form-cancel]')
        await until(lambda: outcome == ["cancelled"])
        await until(lambda: drive(s, "formError", id=form.id))
        assert await drive(s, "formError", id=form.id) == "Submission cancelled"
        assert not form.submitting and email.value == "new@b.org"  # validated values committed
        assert await drive(s, "count", selector="[data-ui-form-cancel]") == 0

        # Reset button: Python restores initial values; the page drops its drafts.
        await drive(s, "setText", id=user.id, text="typed-not-committed")
        await drive(s, "click", id=reset_btn.id)
        await until(lambda: not form.dirty)
        await drive(s, "waitValue", id=email.id, value="a@b.org")
        assert await drive(s, "value", id=user.id) == ""
        assert user.value == "" and form.touched == frozenset()

        # Uncontrolled large form: 305 fields, drafts read on demand only.
        before = s.stats["events"]
        for i in (0, 150, 304):
            await drive(s, "setText", id=many[i].id, text=f"v{i}")
        snap = await big.snapshot()
        assert len(snap) == 305 and snap["f0"] == "v0" and snap["f150"] == "v150"
        assert snap["f304"] == "v304" and snap["f1"] == ""
        await settle(s)
        # blur policy: only fields that lost focus (and the flush) committed
        assert s.stats["events"] - before <= 3
        st = await drive(s, "state")
        assert st["errors"] == [], st["errors"]
    finally:
        await app.shutdown()


async def test_untouched_text_inputs_submit_empty_strings(
    sandbox: native.Sandbox, runtime_bin: Path
) -> None:
    """F10 S1: text inputs without ``value=`` that the user never typed in
    submit "" from the real page (the form refused None before)."""
    app = make_app(sandbox, runtime_bin, "Forms S1 untouched")
    submits: list[dict[str, Any]] = []
    with app.page("/"), ui.Form(on_submit=lambda e: submits.append(e.values)) as form:
        ui.TextInput(label="Name", name="name")
        ui.Textarea(label="Notes", name="notes")
        ui.PasswordInput(label="Secret", name="secret")
        save = ui.Button("Save", type="submit")
    s = await mount(app)
    try:
        await drive(s, "click", id=save.id)
        await until(lambda: submits, timeout=10)
        assert submits == [{"name": "", "notes": "", "secret": ""}]
        assert form.errors == {}
        st = await drive(s, "state")
        assert st["errors"] == [], st["errors"]
    finally:
        await app.shutdown()
