"""Real-runtime behaviour of the input and button families (WebKitGTK).

For every value component: a change made in the page reaches Python as the
typed value, a value set from Python shows in the page without an echo
event, and (where relevant) keyboard input, forms and events work.
"""

from __future__ import annotations

import asyncio
import subprocess
from pathlib import Path
from typing import Any

import pytest

from neutralino import ui
from neutralino.ui._session import WindowSession
from tests.support import native
from tests.ui.support import DRIVER, drive, until, wait_driver

TRACK = '[class*="trackContainer"]'
WRAPPER = ".mantine-InputWrapper-root"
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
    """Everything the page queued has been delivered to and handled by Python."""
    await drive(s, "flush")
    await s.drain()
    await asyncio.sleep(0.05)
    await s.drain()


async def real_key(sandbox: native.Sandbox, title: str, key: str) -> None:
    """A real X key press delivered to the app window (private Xvfb)."""
    env = {**sandbox.env(), "DISPLAY": sandbox.display}
    win = subprocess.run(
        ["xdotool", "search", "--name", title], env=env, capture_output=True, text=True, check=True
    ).stdout.split()[-1]
    subprocess.run(["xdotool", "windowfocus", win], env=env, check=True)
    subprocess.run(["xdotool", "key", "--clearmodifiers", key], env=env, check=True)


async def until_shown(s: WindowSession, comp: ui.Component, want: str) -> None:
    async def ok() -> bool:
        return await shown_value(s, comp) == want

    await until(ok)


async def probe(
    s: WindowSession, comp: ui.Component, selector: str | None = None, up: str | None = None
) -> Any:
    """Elements below the component (or below its `up` ancestor): text, value, checked, attributes."""
    return await drive(s, "probe", id=comp.id, selector=selector, up=up)


async def shown_value(s: WindowSession, comp: ui.Component) -> Any:
    return await drive(s, "value", id=comp.id)


def watch(log: list[Any], name: str, comp: ui.Component, event: str = "change") -> None:
    comp.on(
        event, lambda ev: log.append((name, ev.payload.get("value", getattr(ev, "value", None))))
    )


async def test_text_like_inputs(sandbox: native.Sandbox, runtime_bin: Path) -> None:
    app = make_app(sandbox, runtime_bin, "text inputs")
    log: list[Any] = []
    with app.page("/"), ui.Stack(gap="xs"):
        tx = ui.Textarea(label="Notes", value="")
        pw = ui.PasswordInput(label="Secret", value="")
        num = ui.NumberInput(label="Qty", value=1, min=0, max=100, debounce=5000)
        se = ui.SearchInput(placeholder="Search", value="")
        col = ui.ColorInput(label="Colour", value="#ffffff", format="hex")
        ac = ui.Autocomplete(label="Fruit", data=["Apple", "Apricot", "Banana"], value="")
        js = ui.JsonInput(label="Config", value="{}")
        pin = ui.PinInput(length=4, type="number", value="")
        rate = ui.Rating(value=1, count=5)
        nat = ui.NativeSelect(label="Native", data=["Red", "Green", "Blue"], value="Red")
        mask = ui.MaskInput(label="Phone", mask="(999) 999-9999", value="")
        ti = ui.TextInput(label="Title", value="", debounce=5000)
        ti.on("enter", lambda ev: log.append(("ti_enter", ev.name)))
        pin.on("complete", lambda ev: log.append(("pin_complete", ev.payload["value"])))
        mask.on("complete", lambda ev: log.append(("mask_complete", ev.payload["value"])))
        for n, c in [
            ("tx", tx), ("pw", pw), ("num", num), ("se", se), ("col", col), ("ac", ac),
            ("js", js), ("pin", pin), ("rate", rate), ("nat", nat), ("mask", mask), ("ti", ti),
        ]:  # fmt: skip
            watch(log, n, c)
    s = await mount(app)
    try:
        # TextInput: Enter commits the draft at once (debounce is 5 s) and fires `enter`.
        await drive(s, "type", id=ti.id, text="Report")
        await drive(s, "keyOn", id=ti.id, key="Enter")
        await until(lambda: ti.value == "Report" and ("ti_enter", "enter") in log)

        # Textarea: typed text commits after the pause; Python set shows, no echo.
        await drive(s, "type", id=tx.id, text="line one")
        await until(lambda: tx.value == "line one")
        tx.value = "from\npython"
        await s.drain()
        assert await shown_value(s, tx) == "from\npython"

        # PasswordInput: hidden by default (type=password), value reaches Python.
        await drive(s, "type", id=pw.id, text="s3cret")
        await until(lambda: pw.value == "s3cret")
        assert (await probe(s, pw))[0]["attrs"]["type"] == "password"

        # NumberInput: typed number commits on Enter (debounce is 5 s), as a number; empty -> None.
        await drive(s, "setText", id=num.id, text="12")
        await drive(s, "keyOn", id=num.id, key="Enter")
        await until(lambda: num.value == 12)
        assert isinstance(num.value, (int, float)) and not isinstance(num.value, bool)
        await drive(s, "setText", id=num.id, text="")
        await drive(s, "keyOn", id=num.id, key="Enter")
        await until(lambda: num.value is None)
        num.value = 7
        await s.drain()
        assert await shown_value(s, num) == "7"

        # SearchInput: type=search, clear button and Escape clear the value.
        assert (await probe(s, se))[0]["attrs"]["type"] == "search"
        await drive(s, "type", id=se.id, text="needle")
        await until(lambda: se.value == "needle")
        await drive(s, "keyOn", id=se.id, key="Escape")
        await until(lambda: se.value == "")
        assert await shown_value(s, se) == ""

        # ColorInput.
        await drive(s, "setText", id=col.id, text="#112233")
        await drive(s, "blur", id=col.id)
        await until(lambda: col.value == "#112233")

        # Autocomplete: free text, the dropdown filters the data.
        await drive(s, "type", id=ac.id, text="Ap")
        await until(lambda: ac.value == "Ap")
        opts = await drive(s, "selector", selector='[role="option"]')
        assert sorted(opts) == ["Apple", "Apricot"], opts

        await drive(s, "setText", id=js.id, text='{"a": 1}')
        await until(lambda: js.value == '{"a": 1}')

        # PinInput: the typed digits, then complete with the full code.
        assert await drive(s, "typePin", id=pin.id, text="4821") == "4821"
        await until(lambda: ("pin_complete", "4821") in log)
        assert pin.value == "4821"

        # Rating: click the 4th star (its label; label 0 is the clear slot).
        await drive(s, "clickIn", id=rate.id, selector="label", index=4)
        await until(lambda: rate.value == 4)

        # NativeSelect.
        await drive(s, "selectValue", id=nat.id, value="Blue")
        await until(lambda: nat.value == "Blue")

        # MaskInput: masked value, complete event.
        await drive(s, "type", id=mask.id, text="5551234567")
        await until(lambda: mask.value == "(555) 123-4567")
        await until(lambda: ("mask_complete", "(555) 123-4567") in log)

        # No echo: set every value from Python; the page shows them and no change event comes back.
        await settle(s)
        before = len(log)
        col.value = "#abcdef"
        js.value = "[1, 2]"
        rate.value = 2
        nat.value = "Green"
        mask.value = "(111) 222-3333"
        await s.drain()
        await until_shown(s, mask, "(111) 222-3333")
        assert await shown_value(s, col) == "#abcdef"
        assert await shown_value(s, js) == "[1, 2]"
        assert (await probe(s, nat))[0]["value"] == "Green"
        await settle(s)
        assert len(log) == before, log[before:]
        st = await drive(s, "state")
        assert st["errors"] == [], st["errors"]
    finally:
        await app.shutdown()


async def test_choice_inputs(sandbox: native.Sandbox, runtime_bin: Path) -> None:
    app = make_app(sandbox, runtime_bin, "choice inputs")
    log: list[Any] = []
    with app.page("/"), ui.Stack(gap="xs"):
        sel = ui.Select(
            label="Kind",
            data=[
                {"value": "a", "label": "Alpha", "group": "Greek"},
                {"value": "b", "label": "Beta", "group": "Greek"},
                {"value": "x", "label": "Xray", "group": "NATO"},
            ],
            value=None,
            searchable=True,
            client_filter=False,
        )
        sel.on("search", lambda ev: log.append(("search", ev.payload["value"])))
        multi = ui.MultiSelect(label="Tags", data=["red", "green", "blue"], value=[])
        tags = ui.TagsInput(label="Free tags", value=[], data=["urgent"])
        combo = ui.Combobox(
            label="Owner",
            data=[{"value": "ada", "label": "Ada"}, {"value": "bob", "label": "Bob"}],
            value=None,
            searchable=True,
            creatable=True,
        )
        pills = ui.PillsInput(label="To", value=["a@x.io"])
        cb = ui.Checkbox(label="Agree", checked=False)
        with ui.CheckboxGroup(label="Fruits", value=["a"]) as cg:
            ui.Checkbox(value="a", label="Apple")
            ui.Checkbox(value="b", label="Banana")
            ui.Checkbox(value="c", label="Cherry")
        with ui.RadioGroup(label="Size", value="s") as rg:
            ui.Radio(value="s", label="Small")
            ui.Radio(value="m", label="Medium")
            ui.Radio(value="l", label="Large")
        sw = ui.Switch(label="Dark", checked=False)
        with ui.SwitchGroup(label="Alerts", value=[]) as sg:
            ui.Switch(value="mail", label="Mail")
            ui.Switch(value="sms", label="SMS")
        with ui.ChipGroup(multiple=True, value=["a"]) as chg:
            ui.Chip("A", value="a")
            ui.Chip("B", value="b")
        chip = ui.Chip("Solo", checked=False)
        seg = ui.SegmentedControl(data=["Day", "Week", "Month"], value="Day")
        tog = ui.Toggle("Bold", active=False)
        ttog = ui.ToolbarToggle("Italic", active=False)
        card = ui.CheckboxCard(checked=False, with_border=True, children=[ui.Text("Card")])
        casc = ui.Cascader(
            label="Place",
            data=[
                {
                    "value": "de",
                    "label": "Germany",
                    "children": [{"value": "ber", "label": "Berlin"}],
                }
            ],
            value=None,
        )
        tree = ui.TreeSelect(
            label="Files",
            mode="checkbox",
            value=[],
            default_expand_all=True,
            data=[
                {
                    "value": "src",
                    "label": "src",
                    "children": [
                        {"value": "a.py", "label": "a.py"},
                        {"value": "b.py", "label": "b.py"},
                    ],
                }
            ],
        )
        for n, c in [
            ("sel", sel), ("multi", multi), ("tags", tags), ("combo", combo), ("pills", pills),
            ("cb", cb), ("cg", cg), ("rg", rg), ("sw", sw), ("sg", sg), ("chg", chg),
            ("chip", chip), ("seg", seg), ("tog", tog), ("ttog", ttog), ("card", card),
            ("casc", casc), ("tree", tree),
        ]:  # fmt: skip
            watch(log, n, c)
        combo.on("create", lambda ev: log.append(("create", ev.payload["value"])))
    s = await mount(app)
    try:
        # Select: the search event carries the typed text (client filtering is off, so
        # Python would answer by replacing `data`).
        await drive(s, "type", id=sel.id, text="be")
        await until(lambda: ("search", "be") in log)
        sel.data = [{"value": "b", "label": "Beta", "group": "Greek"}]
        await s.drain()
        await drive(s, "clickOption", label="Beta")
        await until(lambda: sel.value == "b")
        sel.data = [
            {"value": "a", "label": "Alpha", "group": "Greek"},
            {"value": "b", "label": "Beta", "group": "Greek"},
            {"value": "x", "label": "Xray", "group": "NATO"},
        ]
        sel.value = None
        await s.drain()
        await until_shown(s, sel, "")
        # Choose by label; Python set shows the label.
        groups = await drive(s, "openAndOption", id=sel.id, label="Beta")
        assert groups
        await until(lambda: sel.value == "b")
        sel.value = "x"
        await s.drain()
        await until_shown(s, sel, "Xray")

        # MultiSelect: two picks -> list; Python set shows pills.
        await drive(s, "openAndOption", id=multi.id, label="red")
        await until(lambda: multi.value == ["red"])
        await drive(s, "openAndOption", id=multi.id, label="blue")
        await until(lambda: multi.value == ["red", "blue"])
        multi.value = ["green"]
        await s.drain()
        await until_text(s, multi, "green", '[class*="Pill-root"]')

        # TagsInput: Enter adds the typed tag.
        await drive(s, "type", id=tags.id, text="alpha")
        await drive(s, "keyOn", id=tags.id, key="Enter")
        await until(lambda: tags.value == ["alpha"])

        # Combobox: pick; create-option fires `create` with the typed text.
        await drive(s, "clickIn", id=combo.id, selector="[data-ui-combobox-target]")
        await drive(s, "clickOption", label="Bob")
        await until(lambda: combo.value == "bob")
        await drive(s, "clickIn", id=combo.id, selector="[data-ui-combobox-target]")
        await drive(s, "type", id=combo.id, text="Zed")
        await drive(s, "clickOption", label='Create "Zed"')
        await until(lambda: ("create", "Zed") in log)
        assert combo.value == "bob"

        # PillsInput: Enter adds, Backspace on empty removes the last pill.
        await drive(s, "type", id=pills.id, text="b@x.io")
        await drive(s, "keyOn", id=pills.id, key="Enter")
        await until(lambda: pills.value == ["a@x.io", "b@x.io"])
        await drive(s, "keyOn", id=pills.id, key="Backspace")
        await until(lambda: pills.value == ["a@x.io"])

        # Checkbox / groups / switches / chips / cards.
        await drive(s, "click", id=cb.id)
        await until(lambda: cb.checked is True)
        cb.checked = False
        await s.drain()
        assert (await probe(s, cb))[0]["checked"] is False

        members = {c.get_prop("value"): c for c in cg.children}
        await drive(s, "click", id=members["b"].id)
        await until(lambda: cg.value == ["a", "b"])
        await drive(s, "click", id=members["a"].id)
        await until(lambda: cg.value == ["b"])
        cg.value = ["c"]
        await s.drain()
        await until(lambda: True)
        flags = [(await probe(s, members[k]))[0]["checked"] for k in "abc"]
        assert flags == [False, False, True]

        radios = {c.get_prop("value"): c for c in rg.children}
        await drive(s, "click", id=radios["l"].id)
        await until(lambda: rg.value == "l")
        rg.value = "m"
        await s.drain()
        flags = [(await probe(s, radios[k]))[0]["checked"] for k in "sml"]
        assert flags == [False, True, False]

        await drive(s, "click", id=sw.id)
        await until(lambda: sw.checked is True)

        switches = {c.get_prop("value"): c for c in sg.children}
        await drive(s, "click", id=switches["sms"].id)
        await until(lambda: sg.value == ["sms"])

        chips = {c.get_prop("value"): c for c in chg.children}
        await drive(s, "click", id=chips["b"].id)
        await until(lambda: chg.value == ["a", "b"])
        await drive(s, "click", id=chip.id)
        await until(lambda: chip.checked is True)

        await drive(s, "click", id=card.id)
        await until(lambda: card.checked is True)

        # SegmentedControl: click, then arrow keys move the selection.
        await drive(s, "clickIn", id=seg.id, selector='input[value="Week"]')
        await until(lambda: seg.value == "Week")
        assert await drive(s, "focusIn", id=seg.id, selector="input:checked")
        await real_key(sandbox, "choice inputs", "Right")
        await until(lambda: seg.value == "Month")
        seg.value = "Day"
        await s.drain()
        checked = await probe(s, seg, "input:checked")
        assert [c["value"] for c in checked] == ["Day"]

        # Toggle buttons.
        await drive(s, "click", id=tog.id)
        await until(lambda: tog.active is True)
        await drive(s, "click", id=ttog.id)
        await until(lambda: ttog.active is True)
        assert (await probe(s, ttog))[0]["attrs"]["aria-pressed"] == "true"
        ttog.active = False
        await s.drain()
        await until_attr(s, ttog, "aria-pressed", "false")

        # Cascader / TreeSelect.
        await drive(s, "openAndOption", id=casc.id, label="Germany")
        await drive(s, "clickOption", label="Berlin")
        await until(lambda: casc.value == ["de", "ber"])
        await drive(s, "openAndOption", id=tree.id, label="a.py")
        await until(lambda: tree.value == ["a.py"])

        # No echo for Python-set values.
        await settle(s)
        before = len(log)
        cb.checked = True
        cg.value = ["a", "b"]
        tree.value = ["b.py"]
        multi.value = ["red"]
        await s.drain()
        await settle(s)
        assert len(log) == before, log[before:]
        st = await drive(s, "state")
        assert st["errors"] == [], st["errors"]
    finally:
        await app.shutdown()


async def until_text(
    s: WindowSession, comp: ui.Component, want: str, selector: str | None, up: str | None = WRAPPER
) -> None:
    async def ok() -> bool:
        return want in [x["text"] for x in await probe(s, comp, selector, up=up)]

    await until(ok)


async def until_attr(s: WindowSession, comp: ui.Component, name: str, want: str) -> None:
    async def ok() -> bool:
        return (await probe(s, comp))[0]["attrs"].get(name) == want

    await until(ok)


async def test_sliders_colors_files_buttons(sandbox: native.Sandbox, runtime_bin: Path) -> None:
    app = make_app(sandbox, runtime_bin, "sliders and buttons")
    log: list[Any] = []
    with app.page("/"), ui.Stack(gap="xs"):
        sl = ui.Slider(value=40, min=0, max=100, step=5)
        rs = ui.RangeSlider(value=[20, 60], min=0, max=100, step=5)
        an = ui.AngleSlider(value=90, step=15, with_label=True)
        hue = ui.HueSlider(value=0)
        alpha = ui.AlphaSlider(value=1, color="#228be6")
        picker = ui.ColorPicker(value="#ffffff", swatches=["#ff0000", "#00ff00"])
        fin = ui.FileInput(label="Files", multiple=True, placeholder="Pick", clearable=True)
        fbtn = ui.FileButton("Upload", multiple=True)
        men = ui.Mentions(
            label="Msg",
            value="",
            triggers=[
                {
                    "trigger": "@",
                    "data": [{"id": "ada", "display": "Ada"}, {"id": "alan", "display": "Alan"}],
                }
            ],
        )
        copy = ui.CopyButton("secret-token", label="Copy token", timeout=400)
        icon = ui.ActionIcon(icon="heart", aria_label="Like")
        burger = ui.Burger(opened=False, aria_label="Menu")
        close = ui.CloseButton(aria_label="Close")
        pill = ui.Pill("tag", with_remove_button=True)
        unstyled = ui.UnstyledButton(children=[ui.Text("Open row")])
        with ui.ButtonGroup() as bg:
            ui.Button("One")
            ui.Button("Two")
        for n, c in [
            ("sl", sl), ("rs", rs), ("an", an), ("hue", hue), ("alpha", alpha), ("picker", picker),
            ("fin", fin),
        ]:  # fmt: skip
            watch(log, n, c)
        for n, c in [("sl", sl), ("rs", rs), ("an", an), ("hue", hue), ("alpha", alpha), ("picker", picker)]:  # fmt: skip
            watch(log, n + "_end", c, "change_end")
        watch(log, "fbtn", fbtn, "select")
        watch(log, "men", men)
        for n, c, e in [
            ("copy", copy, "copy"), ("icon", icon, "click"), ("burger", burger, "click"),
            ("close", close, "click"), ("pill", pill, "remove"), ("unstyled", unstyled, "click"),
        ]:  # fmt: skip
            c.on(e, lambda ev, n=n: log.append((n, ev.name)))
    s = await mount(app)
    try:
        # Slider: nothing is committed while the thumb is held; release commits once.
        await drive(s, "slide", id=sl.id, frac=0.75, selector=TRACK, release=False)
        await asyncio.sleep(0.8)
        assert sl.value == 40
        assert not [e for e in log if e[0] in ("sl", "sl_end")]
        assert await sl.fetch_value() == 75  # the page holds the draft
        await drive(s, "release")
        await until(lambda: sl.value == 75)
        await until(lambda: ("sl_end", 75) in log)
        assert [e for e in log if e[0] == "sl"] == [("sl", 75)]
        # Keyboard: ArrowRight moves one step and commits.
        await drive(s, "keyOn", id=sl.id, selector='[role="slider"]', key="ArrowRight")
        await until(lambda: sl.value == 80)
        await drive(s, "keyOn", id=sl.id, selector='[role="slider"]', key="ArrowLeft")
        await until(lambda: sl.value == 75)
        sl.value = 10
        await s.drain()
        thumb = (await probe(s, sl, '[role="slider"]'))[0]
        assert thumb["attrs"]["aria-valuenow"] == "10"

        # RangeSlider: first thumb keyboard step; Python set moves both thumbs.
        await drive(s, "keyOn", id=rs.id, selector='[role="slider"]', key="ArrowRight")
        await until(lambda: rs.value == [25, 60])
        rs.value = [10, 90]
        await s.drain()
        thumbs = await probe(s, rs, '[role="slider"]')
        assert [t["attrs"]["aria-valuenow"] for t in thumbs] == ["10", "90"]

        # AngleSlider: arrow steps by `step` degrees.
        await drive(s, "keyOn", id=an.id, selector='[role="slider"], [tabindex]', key="ArrowRight")
        await until(lambda: an.value == 105)
        an.value = 0
        await s.drain()

        # Hue/Alpha sliders: press on the track.
        await drive(s, "slide", id=hue.id, frac=0.5)
        await until(lambda: isinstance(hue.value, (int, float)) and 170 <= hue.value <= 190)
        await drive(s, "slide", id=alpha.id, frac=0.25)
        await until(lambda: isinstance(alpha.value, float) and 0.2 <= alpha.value <= 0.3)

        # ColorPicker: choosing a swatch commits that colour.
        await drive(s, "clickIn", id=picker.id, selector="[data-swatch]", index=1)
        await until(lambda: picker.value == "#00ff00")
        picker.value = "#123456"
        await s.drain()

        # FileInput: only {name,size,type} reach Python; Python can clear.
        assert await drive(s, "setFiles", id=fin.id, files=[{"name": "a.txt", "content": "hello"}])
        await until(lambda: bool(fin.value))
        assert fin.value == [{"name": "a.txt", "size": 5, "type": "text/plain"}]
        fin.value = []
        await s.drain()
        await until_text(s, fin, "Pick", "button", up=WRAPPER)

        # FileButton: select event with validated metadata.
        await drive(s, "setFiles", id=fbtn.id, files=[{"name": "b.png", "type": "image/png"}])
        await until(lambda: any(e[0] == "fbtn" for e in log))
        assert next(e for e in log if e[0] == "fbtn")[1] == [
            {"name": "b.png", "size": 1, "type": "image/png"}
        ]

        # Mentions: typing the trigger offers suggestions; picking inserts markup.
        await drive(s, "type", id=men.id, text="Hi @Al")
        await drive(s, "clickOption", label="Alan")
        await until(lambda: isinstance(men.value, str) and "[Alan](alan)" in men.value)

        # CopyButton: event fires and the label confirms, then reverts.
        await drive(s, "click", id=copy.id)
        await until(lambda: ("copy", "copy") in log)
        assert (await probe(s, copy))[0]["text"] == "Copied"
        await until_text(s, copy, "Copy token", None, up=None)

        # Icon/close/burger/unstyled buttons and removable pill emit their events.
        assert (await probe(s, icon, "svg"))[0]["attrs"]["class"]
        await drive(s, "click", id=icon.id)
        await drive(s, "click", id=burger.id)
        await drive(s, "click", id=close.id)
        await drive(s, "click", id=unstyled.id)
        await drive(s, "clickIn", id=pill.id, selector="button")
        await until(lambda: {"icon", "burger", "close", "unstyled", "pill"} <= {e[0] for e in log})
        assert len(await probe(s, bg, "button")) == 2
        assert burger.opened is False  # Python owns `opened`
        burger.opened = True
        await s.drain()

        async def burger_open() -> bool:
            return bool(await probe(s, burger, "[data-opened]"))

        await until(burger_open)
        st = await drive(s, "state")
        assert st["errors"] == [], st["errors"]
    finally:
        await app.shutdown()


async def test_inputs_in_form_and_keyboard_submit(
    sandbox: native.Sandbox, runtime_bin: Path
) -> None:
    app = make_app(sandbox, runtime_bin, "form inputs")
    submitted: list[dict[str, Any]] = []
    changes: list[Any] = []
    with app.page("/"), ui.Stack(gap="xs"):
        with ui.Form(on_submit=lambda ev: submitted.append(ev.values)) as form:
            name = ui.TextInput(label="Name", name="name", value="", required=True)
            qty = ui.NumberInput(label="Qty", name="qty", value=1)
            about = ui.Textarea(label="About", name="about")  # no initial value
            agree = ui.Checkbox(label="Agree", name="agree")  # no initial value
            news = ui.Switch(label="News", name="news", checked=True)
            level = ui.Slider(name="level", value=30, min=0, max=100)
            kind = ui.Select(label="Kind", name="kind", data=["Tool", "Part"], value=None)
            multi = ui.MultiSelect(label="Tags", name="tags", data=["a", "b", "c"], value=[])
            with ui.RadioGroup(label="Size", name="size", value="s") as size:
                ui.Radio(value="s", label="S")
                ui.Radio(value="m", label="M")
            with ui.CheckboxGroup(label="Fruit", name="fruit", value=["x"]) as fruit:
                ui.Checkbox(value="x", label="X")
                ui.Checkbox(value="y", label="Y")
            files = ui.FileInput(label="Files", name="files", multiple=True)
            go = ui.Button("Go", type="submit")
        phone = ui.PhoneInput(label="Phone", default_country="US", value="")
        phone.on("change", lambda ev: changes.append(ev.value))
        search = ui.SearchInput(value="")
        search.on("change", lambda ev: changes.append(("search", ev.value)))
    _ = (form, go)
    s = await mount(app)
    try:
        await drive(s, "type", id=name.id, text="Ada")
        await drive(s, "setText", id=qty.id, text="4")
        await drive(s, "type", id=about.id, text="hi")
        await drive(s, "click", id=agree.id)
        await drive(s, "click", id=news.id)  # on -> off
        await drive(s, "keyOn", id=level.id, selector='[role="slider"]', key="ArrowRight")
        await drive(s, "openAndOption", id=kind.id, label="Part")
        await drive(s, "openAndOption", id=multi.id, label="b")
        radios = list(size.children)
        await drive(s, "click", id=radios[1].id)
        fruits = list(fruit.children)
        await drive(s, "click", id=fruits[1].id)
        await drive(s, "setFiles", id=files.id, files=[{"name": "n.txt", "content": "abc"}])
        # Submit without waiting for any debounce: the form carries the current drafts.
        await drive(s, "click", id=go.id)
        await until(lambda: submitted)
        assert submitted[0] == {
            "name": "Ada",
            "qty": 4,
            "about": "hi",
            "agree": True,
            "news": False,
            "level": 31,
            "kind": "Part",
            "tags": ["b"],
            "size": "m",
            "fruit": ["x", "y"],
            "files": [{"name": "n.txt", "size": 3, "type": "text/plain"}],
        }, submitted[0]
        assert isinstance(submitted[0]["qty"], int)
        assert form.values()["news"] is False

        # An untouched form: defaults carry typed values (no required-field crash).
        submitted.clear()
        await drive(s, "setText", id=name.id, text="")
        await drive(s, "type", id=name.id, text="Bob")
        await drive(s, "enter", id=name.id)  # Enter submits the form
        await until(lambda: submitted)
        assert submitted[0]["name"] == "Bob"

        # PhoneInput value is the raw typed number; SearchInput clear button empties it.
        await drive(s, "setText", id=phone.id, text="+14155552671")
        await until(lambda: isinstance(phone.value, str) and phone.value.endswith("4155552671"))
        digits = "".join(ch for ch in str(phone.value) if ch.isdigit())
        assert digits == "14155552671", phone.value
        phone.value = "+442071838750"
        await s.drain()
        await until_digits(s, phone, "442071838750")
        await drive(s, "type", id=search.id, text="abc")
        await until(lambda: search.value == "abc")
        await drive(s, "clickSelector", selector="[data-ui-search-clear]")
        await until(lambda: search.value == "")
        st = await drive(s, "state")
        assert st["errors"] == [], st["errors"]
    finally:
        await app.shutdown()


async def until_digits(s: WindowSession, comp: ui.Component, want: str) -> None:
    async def ok() -> bool:
        return "".join(ch for ch in await shown_value(s, comp) if ch.isdigit()) == want

    await until(ok)
