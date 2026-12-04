"""Retained component tree: building, ownership, props, events (no runtime)."""

from __future__ import annotations

from typing import Any

import pytest

from neutralino import ui
from neutralino.errors import ValidationError
from neutralino.types import UNSET


def kinds(c: ui.Component, slot: str = "children") -> list[str]:
    return [x.TYPE for x in c.slot(slot)]


# ------------------------------------------------------------ auto-attach
def test_auto_attach_inside_with() -> None:
    with ui.Stack() as s:
        a = ui.Text("a")
        b = ui.Text("b")
    assert s.children == (a, b)
    assert a.parent is s


def test_nested_with_attaches_to_innermost() -> None:
    with ui.Stack() as outer:
        with ui.Group() as inner:
            t = ui.Text("x")
    assert outer.children == (inner,)
    assert inner.children == (t,)


def test_outside_with_is_not_attached() -> None:
    t = ui.Text("x")
    assert t.parent is None


def test_detached_scope_does_not_attach() -> None:
    with ui.Stack() as s:
        with ui.detached():
            t = ui.Text("free")
        kept = ui.Text("kept")
    assert t.parent is None
    assert s.children == (kept,)


def test_with_inside_detached_still_attaches_children() -> None:
    with ui.Stack() as s:
        with ui.detached():
            with ui.Group() as g:
                inner = ui.Text("in")
    assert g.parent is None
    assert inner.parent is g
    assert s.children == ()


def test_container_reentry_after_exit() -> None:
    s = ui.Stack()
    with s:
        a = ui.Text("a")
    with s:
        b = ui.Text("b")
    assert s.children == (a, b)


# -------------------------------------------------------------- claiming
def test_children_argument_claims_component_built_in_same_with() -> None:
    with ui.Stack() as outer:
        a = ui.Text("a")
        g = ui.Group(children=[a])
    assert a.parent is g
    assert outer.children == (g,)


def test_slot_argument_claims_component_built_in_same_with() -> None:
    with ui.Stack() as outer:
        icon = ui.Text("i")
        btn = ui.Button("b", left_section=icon)
    assert icon.parent is btn
    assert btn.slot("left_section") == (icon,)
    assert outer.children == (btn,)


def test_claiming_otherwise_attached_component_raises() -> None:
    holder = ui.Stack()
    t = holder.add(ui.Text("t"))
    with pytest.raises(ValidationError, match="already attached"):
        ui.Group(children=[t])
    assert t.parent is holder


def test_claim_from_other_with_block_raises() -> None:
    with ui.Stack() as other:
        t = ui.Text("t")
    with ui.Stack():
        with pytest.raises(ValidationError, match="already attached"):
            ui.Group(children=[t])
    assert t.parent is other


def test_claim_of_detached_component_works() -> None:
    t = ui.Text("t")
    g = ui.Group(children=[t])
    assert g.children == (t,)


def test_cannot_claim_disposed_component() -> None:
    t = ui.Text("t")
    t.remove()
    with pytest.raises(ValidationError, match="disposed"):
        ui.Group(children=[t])


def test_children_rejected_when_children_false() -> None:
    with pytest.raises(ValidationError, match="does not take children"):
        ui.Component(children=[ui.Text("x")])


def test_add_child_to_childless_component_raises() -> None:
    with pytest.raises(ValidationError, match="does not take children"):
        ui.Text("t").add(ui.Text("u"))


def test_unknown_slot_rejected() -> None:
    with pytest.raises(ValidationError, match="no slot"):
        ui.Button("b", left_section=ui.Text("x")).add(ui.Text("y"), slot="nope")


def test_slots_validated_in_constructor() -> None:
    with pytest.raises(ValidationError, match="no slot"):
        ui.Component(slots={"bogus": ui.Text("x")})


def test_none_slot_is_skipped() -> None:
    b = ui.Button("b", left_section=None)
    assert b.slot("left_section") == ()


def test_cycle_rejected() -> None:
    a = ui.Stack()
    b = a.add(ui.Group())
    c = b.add(ui.Stack())
    with pytest.raises(ValidationError, match="cycle"):
        c.add(a)
    with pytest.raises(ValidationError, match="cycle"):
        a.move_to(c)


def test_self_containment_rejected() -> None:
    s = ui.Stack()
    with pytest.raises(ValidationError, match="cycle"):
        s.add(s)


def test_add_already_attached_raises() -> None:
    a, b = ui.Stack(), ui.Stack()
    t = a.add(ui.Text("t"))
    with pytest.raises(ValidationError, match="already attached"):
        b.add(t)


# ------------------------------------------------------------ structure
def test_add_index_and_slot() -> None:
    s = ui.Stack()
    a = s.add(ui.Text("a"))
    c = s.add(ui.Text("c"))
    b = s.add(ui.Text("b"), index=1)
    assert s.children == (a, b, c)


def test_detach_keeps_component_alive_and_reusable() -> None:
    s = ui.Stack()
    t = s.add(ui.Text("t"))
    assert t.detach() is t
    assert t.parent is None and not t.disposed
    assert s.children == ()
    s.add(t)
    assert s.children == (t,)


def test_move_to_other_parent() -> None:
    a, b = ui.Stack(), ui.Stack()
    t = a.add(ui.Text("t"))
    t.move_to(b)
    assert a.children == () and b.children == (t,)


def test_move_to_same_parent_reorders() -> None:
    s = ui.Stack()
    a = s.add(ui.Text("a"))
    b = s.add(ui.Text("b"))
    a.move_to(s)
    assert s.children == (b, a)
    a.move_to(s, index=0)
    assert s.children == (a, b)


def test_remove_disposes_subtree() -> None:
    s = ui.Stack()
    g = s.add(ui.Group())
    t = g.add(ui.Text("t"))
    g.remove()
    assert g.disposed and t.disposed
    assert s.children == ()
    g.remove()  # idempotent


def test_clear_removes_all_children() -> None:
    s = ui.Stack()
    kids = [s.add(ui.Text(str(i))) for i in range(3)]
    s.clear()
    assert s.children == ()
    assert all(k.disposed for k in kids)


def test_disposed_component_rejects_update_add_and_on() -> None:
    t = ui.Text("t")
    t.remove()
    with pytest.raises(ValidationError, match="disposed"):
        t.update(text="x")
    with pytest.raises(ValidationError, match="disposed"):
        t.text = "y"  # type: ignore[assignment]
    with pytest.raises(ValidationError, match="disposed"):
        ui.Stack().add(t)
    s = ui.Stack()
    s.remove()
    with pytest.raises(ValidationError, match="disposed"):
        s.add(ui.Text("x"))
    with pytest.raises(ValidationError, match="disposed"):
        with s:
            pass


def test_remove_runs_cleanups_and_swallows_errors() -> None:
    log: list[str] = []
    s = ui.Stack()
    child = s.add(ui.Text("t"))

    def boom() -> None:
        raise RuntimeError("x")

    child._add_cleanup(boom)  # pyright: ignore[reportPrivateUsage]
    child._add_cleanup(lambda: log.append("ran"))  # pyright: ignore[reportPrivateUsage]
    s.remove()
    assert log == ["ran"]


def test_walk_is_preorder_over_all_slots() -> None:
    with ui.Stack() as s:
        with ui.Group() as g:
            a = ui.Text("a")
        icon = ui.Text("i")
        btn = ui.Button("b", left_section=icon)
        b = ui.Text("b")
    assert list(s.walk()) == [s, g, a, btn, icon, b]


def test_ids_are_unique_and_stable() -> None:
    comps = [ui.Text(str(i)) for i in range(50)]
    ids = {c.id for c in comps}
    assert len(ids) == 50
    c = comps[0]
    before = c.id
    c.text = "changed"
    assert c.id == before


# --------------------------------------------------------------- to_node
def test_to_node_shape_uses_wire_names() -> None:
    b = ui.Button("go", full_width=True)
    node = b.to_node()
    assert node["id"] == b.id and node["type"] == "Button"
    assert node["props"] == {"label": "go", "fullWidth": True}
    assert "slots" not in node and "events" not in node and "vrev" not in node


def test_to_node_includes_slots_and_children() -> None:
    with ui.Stack() as s:
        t = ui.Text("t")
        ui.Button("b", left_section=ui.Text("i"))
    node = s.to_node()
    assert node["slots"]["children"][0]["id"] == t.id
    btn = node["slots"]["children"][1]
    assert list(btn["slots"]) == ["left_section"]


def test_common_props_wire_names() -> None:
    t = ui.Text("t", classes=["a", "b"], aria_label="lbl", styles={"color": "red"}, visible=False)
    p = t.to_node()["props"]
    assert p["className"] == "a b"
    assert p["aria-label"] == "lbl"
    assert p["style"] == {"color": "red"}
    assert p["visible"] is False


def test_events_listed_only_with_handlers_or_always() -> None:
    plain = ui.TextInput()
    assert plain.to_node()["events"] == ["change"]  # always=True
    wired = ui.TextInput(on_blur=lambda: None)
    assert wired.to_node()["events"] == ["blur", "change"]
    assert "events" not in ui.Button("b").to_node()
    assert ui.Button("b", on_click=lambda: None).to_node()["events"] == ["click"]


def test_vrev_present_for_value_components_and_bumped_by_python() -> None:
    t = ui.TextInput(value="a")
    assert t.to_node()["vrev"] == 0
    t.value = "b"
    assert t.to_node()["vrev"] == 1
    t.update(label="only label")
    assert t.to_node()["vrev"] == 1
    t.value = "b"  # same value: no change, no bump
    assert t.to_node()["vrev"] == 1


def test_client_commit_does_not_bump_vrev() -> None:
    t = ui.TextInput(value="a")
    t._commit_from_client("value", "z")  # pyright: ignore[reportPrivateUsage]
    assert t.value == "z"
    assert t.to_node()["vrev"] == 0


def test_unset_removes_prop_and_node_omits_it() -> None:
    t = ui.Text("hello", dimmed=True)
    t.update(dimmed=UNSET)
    assert t.dimmed is UNSET
    assert "dimmed" not in t.to_node()["props"]


def test_unset_marker_is_queued_in_change_set(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    seen: list[dict[str, Any]] = []

    class FakeWindow:
        def queue_set(self, comp: ui.Component, changed: dict[str, Any]) -> None:
            seen.append(changed)

    t = ui.Text("hello", dimmed=True)
    t._window = FakeWindow()  # type: ignore[assignment]  # pyright: ignore[reportPrivateUsage]
    t.update(dimmed=UNSET)
    t.update(dimmed=UNSET)  # already unset: nothing queued
    assert seen == [{"__unset": ["dimmed"]}]


def test_update_is_atomic_on_validation_failure() -> None:
    t = ui.Text("a")
    with pytest.raises(ValidationError):
        t.update(text="b", fw="heavy")
    assert t.text == "a"


def test_update_unknown_prop_rejected() -> None:
    with pytest.raises(ValidationError, match="no property"):
        ui.Text("a").update(nope=1)


def test_constructor_validates_props() -> None:
    with pytest.raises(ValidationError):
        ui.Text("a", fw=50)
    with pytest.raises(ValidationError):
        ui.Button("a", variant="weird")  # type: ignore[arg-type]


def test_property_descriptor_roundtrip_and_unset_default() -> None:
    t = ui.Text()
    assert t.text is UNSET
    t.text = "x"
    assert t.text == "x"


def test_visible_helpers_and_classes_setter() -> None:
    t = ui.Text("x")
    assert t.visible is True
    t.visible = False
    assert t.visible is False
    t.classes = ["a", "b"]
    assert t.classes == "a b"


# ---------------------------------------------------------------- events
def test_handler_arity_zero_and_one_ok() -> None:
    b = ui.Button("b")
    b.on("click", lambda: None)
    b.on("click", lambda ev: None)
    b.on("click", lambda ev=None: None)
    b.on("click", lambda *a: None)
    assert [h.arity for h in b.handlers("click")] == [0, 1, 0, 1]


def test_handler_with_two_required_args_rejected() -> None:
    with pytest.raises(ValidationError, match="expected 0 or 1"):
        ui.Button("b").on("click", lambda a, b: None)


def test_handler_with_required_kwonly_rejected() -> None:
    def h(*, x: int) -> None: ...

    with pytest.raises(ValidationError, match="keyword-only"):
        ui.Button("b").on("click", h)


def test_non_callable_handler_rejected() -> None:
    with pytest.raises(ValidationError, match="callable"):
        ui.Button("b").on("click", 5)  # type: ignore[arg-type]


def test_bound_method_arity() -> None:
    class K:
        def one(self, ev: Any) -> None: ...
        def zero(self) -> None: ...

    k = K()
    b = ui.Button("b")
    b.on("click", k.one)
    b.on("click", k.zero)
    assert [h.arity for h in b.handlers("click")] == [1, 0]


def test_unknown_event_rejected_in_on_and_constructor() -> None:
    with pytest.raises(ValidationError, match="no event"):
        ui.Button("b").on("hover", lambda: None)
    with pytest.raises(ValidationError, match="no event"):
        ui.Component(handlers={"x": lambda: None})


def test_on_subscription_dispose() -> None:
    b = ui.Button("b")
    sub = b.on("click", lambda: None)
    assert sub.active and b.wire_events() == ["click"]
    sub.dispose()
    assert not sub.active
    assert b.handlers("click") == []
    assert b.wire_events() == []
    sub.dispose()  # idempotent


def test_subscription_context_manager() -> None:
    b = ui.Button("b")
    with b.on("click", lambda: None):
        assert b.handlers("click")
    assert not b.handlers("click")


def test_dispose_one_of_two_handlers_keeps_event_wired() -> None:
    b = ui.Button("b")
    s1 = b.on("click", lambda: None)
    b.on("click", lambda: None)
    s1.dispose()
    assert len(b.handlers("click")) == 1
    assert b.wire_events() == ["click"]


def test_remove_clears_handlers() -> None:
    b = ui.Button("b", on_click=lambda: None)
    b.remove()
    assert b.handlers("click") == []


def test_on_client_event_default_builds_event() -> None:
    b = ui.Button("b")
    ev = b._on_client_event("click", {"x": 1})  # pyright: ignore[reportPrivateUsage]
    assert ev.name == "click" and ev.sender is b and ev.payload == {"x": 1}


def test_value_component_change_commits_and_builds_change_event() -> None:
    t = ui.TextInput(value="a")
    ev = t._on_client_event("change", {"value": "b"})  # pyright: ignore[reportPrivateUsage]
    assert isinstance(ev, ui.ChangeEvent)
    assert (ev.value, ev.previous) == ("b", "a")
    assert t.value == "b"


def test_value_component_change_validates_type() -> None:
    t = ui.TextInput(value="a")
    with pytest.raises(ValidationError):
        t._on_client_event("change", {"value": 5})  # pyright: ignore[reportPrivateUsage]
    with pytest.raises(ValidationError, match="without value"):
        t._on_client_event("change", {})  # pyright: ignore[reportPrivateUsage]
    assert t.value == "a"


def test_change_event_previous_none_when_unset() -> None:
    t = ui.TextInput()
    ev = t._on_client_event("change", {"value": "x"})  # pyright: ignore[reportPrivateUsage]
    assert isinstance(ev, ui.ChangeEvent) and ev.previous is None


def test_modal_close_sets_opened_false() -> None:
    m = ui.Modal(opened=True)
    m._on_client_event("close", {})  # pyright: ignore[reportPrivateUsage]
    assert m.opened is False
    m.open()
    assert m.opened is True
    m.close()
    assert m.opened is False
