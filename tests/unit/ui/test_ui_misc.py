"""Python-side rules of the misc family (Portal target, ThemeScope theme,
ComboboxPopover value) without a runtime."""

from __future__ import annotations

from typing import Any

import pytest

from neutralino import ui
from neutralino.errors import ValidationError
from neutralino.types import UNSET
from neutralino.ui._theme import normalize_theme


def test_portal_target_accepts_ids_and_component_ids() -> None:
    with ui.detached():
        box = ui.Box()
        p = ui.Portal(target=box.id)
        assert p.target == box.id
        assert p.to_node()["props"]["target"] == box.id
        p.target = "portal-target_2"
        assert p.target == "portal-target_2"
        assert "target" not in ui.Portal().to_node()["props"]  # default: document body


@pytest.mark.parametrize(
    "bad",
    [
        "",
        "#portal",
        ".cls",
        "a b",
        'x"]',
        "body > div",
        "1abc",
        "x" * 65,
        "a,b",
        "[data-ui-id]",
    ],
)
def test_portal_target_rejects_selectors_and_unsafe_strings(bad: str) -> None:
    with ui.detached():
        with pytest.raises(ValidationError):
            ui.Portal(target=bad)
        p = ui.Portal()
        with pytest.raises(ValidationError):
            p.target = bad
        assert p.get_prop("target") is UNSET


def test_theme_scope_normalises_through_the_ui_theme_rules() -> None:
    with ui.detached():
        s = ui.ThemeScope(theme={"primary_color": "grape", "radius": "xl"})
        # only the keys given are sent: everything else inherits the page theme
        assert s.theme == {"primaryColor": "grape", "radius": "xl"}
        full = ui.ThemeScope(theme=ui.theme(primary_color="red", color_scheme="dark"))
        assert full.theme == normalize_theme({"primary_color": "red", "color_scheme": "dark"})
        pal = ["#f0f"] * 10
        s.theme = {"colors": {"brand": pal}, "primaryColor": "brand"}
        assert s.theme == {"colors": {"brand": pal}, "primaryColor": "brand"}
        assert s.to_node()["props"]["theme"] == s.theme


@pytest.mark.parametrize(
    "bad",
    [
        {"primary_color": "not a token!"},
        {"colors": {"brand": ["#fff"] * 9}},
        {"radius": "url(x)"},
        {"font_family": "a;}body{color:red"},
        {"unknown": 1},
        {"color_scheme": "sepia"},
        "dark-ish",
        5,
        ["primaryColor"],
    ],
)
def test_theme_scope_rejects_invalid_themes(bad: Any) -> None:
    with ui.detached():
        with pytest.raises(ValidationError):
            ui.ThemeScope(theme=bad)
        s = ui.ThemeScope(theme={"primary_color": "teal"})
        with pytest.raises(ValidationError):
            s.theme = bad
        assert s.theme == {"primaryColor": "teal"}


def test_theme_scope_accepts_a_scheme_name() -> None:
    with ui.detached():
        assert ui.ThemeScope(theme="dark").theme == {"colorScheme": "dark"}


def test_normalize_theme_partial_keeps_only_given_keys() -> None:
    assert normalize_theme({"radius": 4}, partial=True) == {"radius": 4}
    assert normalize_theme({}, partial=True) == {}
    assert normalize_theme({}) == {"colorScheme": "system", "primaryColor": "blue", "radius": "sm"}


def test_combobox_popover_value_shapes() -> None:
    with ui.detached():
        single = ui.ComboboxPopover(data=["a", "b"], value="a", target=ui.Button("Pick"))
        assert single.value == "a"
        multi = ui.ComboboxPopover(
            data=["a", "b"], value=["a"], multiple=True, target=ui.Button("Pick")
        )
        assert multi.value == ["a"]
        node = multi.to_node()
        assert node["props"]["multiple"] is True
        assert node["slots"]["target"]
        single.value = None
        assert single.value is None


def test_input_wrapper_and_input_contract_shapes() -> None:
    with ui.detached():
        w = ui.InputWrapper(label="Name", error="Required", required=True)
        i = ui.Input(value="x", clearable=True)
        w.add(i)
        node = w.to_node()
        assert node["props"] == {"label": "Name", "error": "Required", "required": True}
        assert node["slots"]["children"][0]["props"] == {"value": "x", "clearable": True}
        with pytest.raises(ValidationError):
            ui.Input(type="file")  # type: ignore[arg-type]
        with pytest.raises(ValidationError):
            ui.Transition(transition="explode")  # type: ignore[arg-type]
