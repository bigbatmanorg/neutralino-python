"""P03.06 window behaviours without a runtime: environment/idle reports,
hotkey grammar, debounce/throttle, derived and persisted State, overlays,
notifications, navigation progress and native-window argument checks."""

from __future__ import annotations

import asyncio
import json
import os
import threading
import time
from collections.abc import AsyncIterator, Iterator
from pathlib import Path
from typing import Any

import pytest

from neutralino import ui
from neutralino._icon import RUNTIME_MIN_BYTES, png_size
from neutralino.errors import ValidationError
from neutralino.ui._behaviours import (
    Limited,
    parse_environment,
    read_icon,
    stage_icon,
)
from neutralino.ui._protocol import COMMANDS
from neutralino.ui._session import WindowSession, _current_window  # pyright: ignore[reportPrivateUsage]
from tests.support.images import make_png

ENDPOINT = object()

ENV: dict[str, Any] = {
    "color_scheme": "light",
    "system_color_scheme": "dark",
    "reduced_motion": False,
    "visible": True,
    "online": True,
    "languages": ["en-US", "de"],
    "viewport": [1024, 768],
    "orientation": "landscape",
}


def wait_for(cond: Any, timeout: float = 3.0) -> None:
    deadline = time.monotonic() + timeout
    while not cond():
        if time.monotonic() > deadline:
            raise AssertionError("condition not met")
        time.sleep(0.005)


# ---------------------------------------------------------------- fixtures
class Commands:
    def __init__(self) -> None:
        self.sent: list[tuple[str, dict[str, Any]]] = []


@pytest.fixture
def loop() -> Iterator[asyncio.AbstractEventLoop]:
    lp = asyncio.new_event_loop()
    yield lp
    lp.close()


def make_app() -> tuple[ui.AsyncApplication, WindowSession]:
    app = ui.AsyncApplication(title="t")
    with app.page("/"):
        ui.Text("a")
    with app.page("/b"):
        ui.Text("b")
    return app, app._core.main  # pyright: ignore[reportPrivateUsage]


@pytest.fixture
def mounted(
    loop: asyncio.AbstractEventLoop, monkeypatch: pytest.MonkeyPatch
) -> tuple[ui.Window, WindowSession, Commands]:
    app, s = make_app()
    cmds = Commands()
    monkeypatch.setattr(s, "_kick", lambda: None)
    monkeypatch.setattr(
        s, "command_nowait", lambda comp, name, args: cmds.sent.append((name, dict(args)))
    )
    # callbacks run inline (the loop of this fixture is not running)
    monkeypatch.setattr(s, "call_soon", lambda fn, *a, label="": fn(*a))  # pyright: ignore[reportUnknownLambdaType]
    s.mount(ENDPOINT, "p1", loop)  # type: ignore[arg-type]
    return app.main_window, s, cmds


@pytest.fixture
async def live() -> AsyncIterator[tuple[ui.AsyncApplication, WindowSession]]:
    """A mounted session on the running loop (handlers really run)."""
    app, s = make_app()
    s.mount(ENDPOINT, "p1", asyncio.get_running_loop())  # type: ignore[arg-type]
    s.peer = None  # nothing to send to: flushes and commands are no-ops
    s.generation = 1
    yield app, s
    await s.close_session()
    await app.native.engine.shutdown(grace=0.1)


def ev(eid: str, nid: str, name: str, payload: Any = None) -> dict[str, Any]:
    out: dict[str, Any] = {"eid": eid, "id": nid, "name": name}
    if payload is not None:
        out["payload"] = payload
    return out


# ------------------------------------------------------------- environment
def test_parse_environment_accepts_a_full_report() -> None:
    env = parse_environment(ENV)
    assert env.viewport == ui.Viewport(1024, 768)
    assert env.viewport.width == 1024
    assert env.languages == ("en-US", "de")
    assert env.system_color_scheme == "dark"
    assert env.breakpoint == "md"
    assert env.to_json() == ENV


@pytest.mark.parametrize(
    "patch",
    [
        {"color_scheme": "auto"},
        {"visible": 1},
        {"languages": ["en US"]},
        {"languages": ["x"] * 17},
        {"viewport": [10]},
        {"viewport": [10, -1]},
        {"viewport": [True, 10]},
        {"orientation": "up"},
        {"extra": 1},
    ],
)
def test_parse_environment_rejects_bad_reports(patch: dict[str, Any]) -> None:
    with pytest.raises(ValidationError):
        parse_environment({**ENV, **patch})


def test_parse_environment_rejects_missing_keys() -> None:
    raw = dict(ENV)
    del raw["online"]
    with pytest.raises(ValidationError):
        parse_environment(raw)


@pytest.mark.parametrize(
    ("width", "bp"), [(300, "base"), (576, "xs"), (800, "sm"), (1200, "lg"), (2000, "xl")]
)
def test_environment_breakpoint(width: int, bp: str) -> None:
    assert parse_environment({**ENV, "viewport": [width, 600]}).breakpoint == bp


def test_environment_report_is_stored_and_dispatched_with_changes(
    mounted: tuple[ui.Window, WindowSession, Commands], monkeypatch: pytest.MonkeyPatch
) -> None:
    w, s, _ = mounted
    seen: list[Any] = []
    monkeypatch.setattr(s, "run_handler", lambda h, e: seen.append((h.fn, e)))
    handler = lambda e: None  # noqa: E731
    sub = w.on_environment_change(handler)
    root = s.current_page().id
    assert w.environment is None
    res = s.handle_events([ev("e1", root, "environment_change", {"value": ENV})])
    assert res == {"accepted": 1, "rejected": 0}
    assert w.environment is not None and w.environment.online is True
    ((fn, event),) = seen
    assert fn is handler
    assert isinstance(event, ui.EnvironmentEvent)
    assert event.changed == frozenset(ENV)
    seen.clear()
    s.handle_events([ev("e2", root, "environment_change", {"value": {**ENV, "online": False}})])
    assert seen[0][1].changed == frozenset({"online"})
    assert w.environment.online is False
    sub.dispose()
    seen.clear()
    s.handle_events([ev("e3", root, "environment_change", {"value": ENV})])
    assert seen == []
    assert w.environment.online is True


def test_environment_handlers_survive_navigation(
    mounted: tuple[ui.Window, WindowSession, Commands], monkeypatch: pytest.MonkeyPatch
) -> None:
    w, s, _ = mounted
    seen: list[Any] = []
    monkeypatch.setattr(s, "run_handler", lambda h, e: seen.append(e))
    w.on_environment_change(lambda: None)
    w.navigate("/b")
    s.handle_events([ev("e1", s.current_page().id, "environment_change", {"value": ENV})])
    assert len(seen) == 1


def test_bad_environment_report_is_rejected(
    mounted: tuple[ui.Window, WindowSession, Commands],
) -> None:
    w, s, _ = mounted
    root = s.current_page().id
    res = s.handle_events(
        [
            ev("e1", root, "environment_change", {"value": {**ENV, "visible": "yes"}}),
            ev("e2", root, "environment_change", {"value": ENV, "x": 1}),
            ev("e3", root, "idle_change", {"value": "idle"}),
        ]
    )
    assert res == {"accepted": 0, "rejected": 3}
    assert w.environment is None


def test_window_handler_validation(mounted: tuple[ui.Window, WindowSession, Commands]) -> None:
    _, s, _ = mounted
    with pytest.raises(ValidationError):
        s.add_window_handler("click", lambda: None)
    with pytest.raises(ValidationError):
        s.add_window_handler("idle_change", lambda a, b: None)  # pyright: ignore[reportUnknownLambdaType]


# -------------------------------------------------------------------- idle
def test_idle_timeout_command_and_validation(
    mounted: tuple[ui.Window, WindowSession, Commands],
) -> None:
    w, _, cmds = mounted
    w.set_idle_timeout(1500)
    assert w.idle_timeout == 1500
    assert cmds.sent[-1] == ("idle_timeout", {"ms": 1500})
    w.set_idle_timeout(None)
    assert cmds.sent[-1] == ("idle_timeout", {"ms": None})
    for bad in (999, 86_400_001, 1.5, True, "1000"):
        with pytest.raises(ValidationError):
            w.set_idle_timeout(bad)  # type: ignore[arg-type]


def test_idle_report_updates_state_and_reload_reapplies_timeout(
    mounted: tuple[ui.Window, WindowSession, Commands],
    monkeypatch: pytest.MonkeyPatch,
    loop: asyncio.AbstractEventLoop,
) -> None:
    w, s, cmds = mounted
    seen: list[Any] = []
    monkeypatch.setattr(s, "run_handler", lambda h, e: seen.append(e))
    w.on_idle_change(lambda e: None)
    w.set_idle_timeout(2000)
    root = s.current_page().id
    s.handle_events([ev("e1", root, "idle_change", {"value": True})])
    assert w.idle is True
    assert isinstance(seen[0], ui.IdleEvent) and seen[0].idle is True
    # First environment report of a page load re-sends the timeout (reload).
    cmds.sent.clear()
    s.handle_events([ev("e2", root, "environment_change", {"value": ENV})])
    assert cmds.sent == [("idle_timeout", {"ms": 2000})]
    s.handle_events([ev("e3", root, "environment_change", {"value": {**ENV, "visible": False}})])
    assert cmds.sent == [("idle_timeout", {"ms": 2000})]  # once per generation
    s.mount(ENDPOINT, "p2", loop)  # type: ignore[arg-type]
    s.handle_events([ev("e4", s.current_page().id, "environment_change", {"value": ENV})])
    assert cmds.sent[-1] == ("idle_timeout", {"ms": 2000}) and len(cmds.sent) == 2


# ------------------------------------------------------------------ hotkeys
@pytest.mark.parametrize(
    ("raw", "norm"),
    [
        ("mod+s", "mod+s"),
        ("Shift+Mod+S", "mod+shift+s"),
        (" ctrl + k ", "ctrl+k"),
        ("escape", "escape"),
        ("alt+arrowup", "alt+arrowup"),
        ("f12", "f12"),
        ("ctrl+plus", "ctrl+plus"),
        ("meta+/", "meta+/"),
        ("alt+shift+ctrl+meta+1", "ctrl+alt+shift+meta+1"),
    ],
)
def test_binding_grammar_normalises(raw: str, norm: str) -> None:
    assert ui.normalize_binding(raw) == norm


@pytest.mark.parametrize(
    "bad",
    [
        "",
        "ctrl+",
        "+",
        "ctrl++",
        "hyper+k",
        "ctrl+ctrl+k",
        "mod+ctrl+k",
        "shift",
        "ctrl+kk",
        "f25",
        1,
    ],
)
def test_binding_grammar_rejects(bad: Any) -> None:
    with pytest.raises(ValidationError):
        ui.normalize_binding(bad)


def test_hotkeys_component_normalises_and_validates_bindings() -> None:
    with ui.detached():
        hk = ui.Hotkeys(["Mod+S", "escape"], prevent_default=False)
    assert hk.bindings == ["mod+s", "escape"]
    assert hk.to_node()["props"] == {"bindings": ["mod+s", "escape"], "preventDefault": False}
    hk.bindings = ["ctrl+k"]
    assert hk.bindings == ["ctrl+k"]
    with pytest.raises(ValidationError):
        hk.bindings = ["ctrl+k", "CTRL+K"]  # duplicate after normalisation
    with pytest.raises(ValidationError):
        hk.update(bindings="ctrl+k")
    with ui.detached(), pytest.raises(ValidationError):
        ui.Hotkeys(["nope+x"])
    with ui.detached(), pytest.raises(ValidationError):
        ui.Hotkeys(
            [f"ctrl+{c}" for c in "abcdefghijklmnopqrstuvwxyz0123456789"]
            + ["f" + str(i) for i in range(1, 25)]
            + ["alt+" + c for c in "abcde"]
        )


def test_hotkey_event_only_for_bound_keys(
    mounted: tuple[ui.Window, WindowSession, Commands], monkeypatch: pytest.MonkeyPatch
) -> None:
    _, s, _ = mounted
    seen: list[Any] = []
    monkeypatch.setattr(s, "run_handler", lambda h, e: seen.append(e))
    hk = ui.Hotkeys(["mod+s"], on_hotkey=lambda e: None)
    s.current_page().add(hk)
    res = s.handle_events(
        [
            ev("e1", hk.id, "hotkey", {"value": "mod+s"}),
            ev("e2", hk.id, "hotkey", {"value": "ctrl+x"}),
            ev("e3", hk.id, "hotkey", {"value": 5}),
        ]
    )
    assert res == {"accepted": 1, "rejected": 2}
    assert seen[0].payload == {"value": "mod+s"}


# --------------------------------------------------------- debounce/throttle
def test_debounce_runs_once_with_latest_arguments() -> None:
    calls: list[Any] = []
    done = threading.Event()

    @ui.debounce(40)
    def f(x: int) -> None:
        calls.append(x)
        done.set()

    for i in range(5):
        f(i)
    assert f.pending
    assert done.wait(2)
    time.sleep(0.08)
    assert calls == [4]
    assert f.calls == 1 and not f.pending


def test_debounce_cancel_and_flush() -> None:
    calls: list[int] = []
    f = ui.debounce(30)(calls.append)
    f(1)
    f.cancel()
    time.sleep(0.08)
    assert calls == []
    f(2)
    f.flush()
    assert calls == [2]
    time.sleep(0.08)
    assert calls == [2]


def test_throttle_leading_and_trailing() -> None:
    calls: list[int] = []
    f = ui.throttle(60)(calls.append)
    for i in range(10):
        f(i)
    assert calls == [0]  # leading call at once
    wait_for(lambda: calls == [0, 9])  # trailing call with the latest value
    time.sleep(0.1)
    assert calls == [0, 9]
    f(10)
    assert calls == [0, 9, 10]


def test_limited_trims_event_argument_for_zero_arg_functions() -> None:
    hits: list[int] = []
    f = ui.throttle(1000)(lambda: hits.append(1))
    f(object())  # an event handler call passes the event
    assert hits == [1]


@pytest.mark.parametrize("wait", [0, -1, float("nan"), 3_600_001, True, "10"])
def test_limited_rejects_bad_wait(wait: Any) -> None:
    with pytest.raises(ValidationError):
        ui.debounce(wait)


def test_async_limited_needs_a_loop_outside_windows() -> None:
    async def f() -> None:
        pass

    g = ui.debounce(10)(f)
    with pytest.raises(ValidationError):
        g()


async def test_async_limited_runs_on_the_running_loop() -> None:
    got = asyncio.Event()

    @ui.debounce(20)
    async def f(x: int) -> None:
        assert x == 3
        got.set()

    f(1)
    f(3)
    await asyncio.wait_for(got.wait(), 2)


class FakeWindow:
    def __init__(self) -> None:
        self.closed = False
        self.calls: list[Any] = []
        self.closers: list[Any] = []

    def on_close(self, fn: Any) -> Any:
        self.closers.append(fn)
        return lambda: None

    def call_soon(self, fn: Any, *args: Any, label: str = "") -> None:
        fn(*args)

    def close(self) -> None:
        self.closed = True
        for fn in self.closers:
            fn()


def test_debounce_is_per_window_and_cancelled_on_close() -> None:
    calls: list[tuple[str, int]] = []
    f: Limited[[str, int]] = ui.debounce(40)(lambda who, i: calls.append((who, i)))
    a, b = FakeWindow(), FakeWindow()
    tok = _current_window.set(a)  # type: ignore[arg-type]
    f("a", 1)
    _current_window.reset(tok)
    tok = _current_window.set(b)  # type: ignore[arg-type]
    f("b", 1)
    f("b", 2)
    _current_window.reset(tok)
    a.close()  # a's pending call is dropped
    wait_for(lambda: calls == [("b", 2)])
    time.sleep(0.08)
    assert calls == [("b", 2)]


async def test_debounced_handler_in_a_real_window_session(
    live: tuple[ui.AsyncApplication, WindowSession],
) -> None:
    _, s = live
    got: list[Any] = []

    # The quiet period must exceed the loop's dispatch gap between the four
    # events even on a loaded host (30 ms was not: the handler fired after the
    # third event), so use 250 ms; the assertion stays exact.
    @ui.debounce(250)
    async def on_click(e: ui.Event) -> None:
        got.append(e.payload["n"])

    btn = ui.Button("b", on_click=on_click)
    s.current_page().add(btn)
    s.handle_events([ev(f"e{i}", btn.id, "click", {"n": i}) for i in range(4)])
    for _ in range(250):
        if got:
            break
        await asyncio.sleep(0.02)
    await asyncio.sleep(0.4)
    assert got == [3]


# ------------------------------------------------------------------- State
def test_state_debounced_follows_after_quiet_period() -> None:
    src = ui.State(0)
    d = src.debounced(40)
    seen: list[int] = []
    d.subscribe(seen.append)
    for i in range(1, 6):
        src.set(i)
    assert d.value == 0
    wait_for(lambda: d.value == 5)
    time.sleep(0.08)
    assert seen == [5]


def test_state_throttled_leading_then_latest() -> None:
    src = ui.State(0)
    t = src.throttled(60)
    for i in range(1, 8):
        src.set(i)
    assert t.value == 1
    wait_for(lambda: t.value == 7)


def test_state_persist_loads_saves_and_follows_settings(tmp_path: Path) -> None:
    settings = ui.Settings(tmp_path / "s.json")
    settings.set("theme", "dark")
    st = ui.State("light").persist(settings, "theme")
    assert st.value == "dark"
    st.set("blue")
    assert json.loads((tmp_path / "s.json").read_text())["theme"] == "blue"
    settings.set("theme", "green")
    assert st.value == "green"
    # a fresh process sees the saved value
    again = ui.State("x").persist(ui.Settings(tmp_path / "s.json"), "theme")
    assert again.value == "green"
    with pytest.raises(ValidationError):
        st.set(object())  # type: ignore[arg-type]  # not JSON


def test_state_persist_decode_and_missing_key(tmp_path: Path) -> None:
    settings = ui.Settings(tmp_path / "s.json")
    st = ui.State(3).persist(settings, "n", decode=int)
    assert st.value == 3 and "n" not in settings
    settings.set("n", "oops")
    assert st.value == 3  # decode failed: kept
    settings.set("n", "7")
    assert st.value == 7
    with pytest.raises(ValidationError):
        ui.State(1).persist(settings, "")
    with pytest.raises(ValidationError):
        ui.State(1).persist({}, "k")  # type: ignore[arg-type]


def test_state_bound_to_modal_opened_is_disclosure() -> None:
    """use-disclosure: State[bool] bound to an overlay's opened prop."""
    opened = ui.State(False)
    with ui.detached():
        m = ui.Modal(title="x")
    opened.bind(m, "opened")
    opened.set(not opened.value)
    assert m.opened is True
    opened.set(False)
    assert m.opened is False


# ----------------------------------------------------------------- overlays
def test_open_modal_mounts_in_overlay_root_and_closes_once(
    mounted: tuple[ui.Window, WindowSession, Commands],
) -> None:
    w, s, _ = mounted
    closed: list[int] = []
    with ui.Stack() as content:
        ui.Text("hello")
    h = w.open_modal("Title", content, on_close=lambda: closed.append(1), size="lg")
    page = s.current_page()
    assert page.slot("overlays") == (h.modal,)
    assert h.modal.opened is True and h.modal.title == "Title" and h.modal.size == "lg"
    assert content.parent is h.modal
    assert w.modals == (h,)
    w.close_modal(h)
    assert h.closed and h.modal.disposed and content.disposed
    assert page.slot("overlays") == () and w.modals == ()
    w.close_modal(h)  # idempotent
    assert closed == [1]


def test_user_close_event_removes_modal(
    mounted: tuple[ui.Window, WindowSession, Commands], monkeypatch: pytest.MonkeyPatch
) -> None:
    w, s, _ = mounted
    with ui.detached():
        body = ui.Text("x")
    h = w.open_modal(None, body)
    # dispatch the handlers synchronously (no worker threads in this test)
    monkeypatch.setattr(s, "run_handler", lambda handler, e: handler.fn())
    s.handle_events([ev("e1", h.modal.id, "close")])
    assert h.closed and w.modals == ()


def test_update_modal_replaces_content_and_validates(
    mounted: tuple[ui.Window, WindowSession, Commands],
) -> None:
    w, _, _ = mounted
    with ui.detached():
        a = ui.Text("a")
        b = ui.Text("b")
    h = w.open_modal("t", a)
    w.update_modal(h, title="t2", content=b, centered=True)
    assert h.modal.title == "t2" and h.modal.centered is True
    assert a.disposed and h.modal.children == (b,)
    with pytest.raises(ValidationError):
        h.update(bogus=1)
    w.close_all_modals()
    with pytest.raises(ValidationError):
        w.update_modal(h, title="again")


def test_open_modal_rejects_bad_content(
    mounted: tuple[ui.Window, WindowSession, Commands],
) -> None:
    w, s, _ = mounted
    attached = ui.Text("x")
    s.current_page().add(attached)
    with pytest.raises(ValidationError):
        w.open_modal("t", attached)
    with pytest.raises(ValidationError):
        w.open_modal("t", "not a component")  # type: ignore[arg-type]
    with ui.detached():
        t = ui.Text("y")
    with pytest.raises(TypeError):
        w.open_modal("t", t, unknown=True)  # type: ignore[call-arg]


def test_modal_handle_of_another_window_is_refused(
    mounted: tuple[ui.Window, WindowSession, Commands],
) -> None:
    w, _, _ = mounted
    other_app, _ = make_app()
    with ui.detached():
        t = ui.Text("x")
    h = w.open_modal("t", t)
    with pytest.raises(ValidationError):
        other_app.main_window.close_modal(h)


async def test_confirm_resolves_true_on_confirm_and_false_on_close(
    live: tuple[ui.AsyncApplication, WindowSession],
) -> None:
    app, s = live
    w = app.main_window
    p = w.confirm("Delete?", "Really delete it?", confirm_label="Delete", cancel_label="Keep")
    (h,) = w.modals
    buttons = [c for c in h.modal.walk() if isinstance(c, ui.Button)]
    assert [b.label for b in buttons] == ["Keep", "Delete"]
    s.handle_events([ev("c1", buttons[1].id, "click")])
    assert await asyncio.wait_for(p, 3) is True
    for _ in range(50):
        if not w.modals:
            break
        await asyncio.sleep(0.01)
    assert w.modals == ()

    p2 = w.confirm("Q", "?")
    (h2,) = w.modals
    s.handle_events([ev("c2", h2.modal.id, "close")])
    assert await asyncio.wait_for(p2, 3) is False

    p3 = w.confirm("Q", "?")
    with pytest.raises(RuntimeError):
        p3.result()  # on the loop thread: would deadlock
    w.close_all_modals()
    assert await asyncio.wait_for(p3, 3) is False


async def test_confirm_settles_false_when_window_closes(
    live: tuple[ui.AsyncApplication, WindowSession],
) -> None:
    app, s = live
    p = app.main_window.confirm("Q", "?")
    await s.close_session()
    assert await asyncio.wait_for(p, 3) is False


def test_modals_follow_navigation(mounted: tuple[ui.Window, WindowSession, Commands]) -> None:
    w, s, _ = mounted
    with ui.detached():
        t = ui.Text("x")
    h = w.open_modal("t", t)
    w.navigate("/b")
    assert s.current_page().slot("overlays") == (h.modal,)


# ------------------------------------------------------------ notifications
def test_notify_returns_handle_and_commands(
    mounted: tuple[ui.Window, WindowSession, Commands],
) -> None:
    w, _, cmds = mounted
    n = w.notify("Saving", title="Job", loading=True, auto_close=False, id="job-1")
    assert isinstance(n, ui.NotificationHandle) and n.id == "job-1"
    assert cmds.sent[-1] == (
        "notify",
        {"message": "Saving", "title": "Job", "autoClose": False, "loading": True, "id": "job-1"},
    )
    n.update(message="Saved", loading=False, color="teal", auto_close=2000)
    assert cmds.sent[-1] == (
        "update_notification",
        {"message": "Saved", "color": "teal", "autoClose": 2000, "loading": False, "id": "job-1"},
    )
    w.update_notification("job-1", title="T")
    assert cmds.sent[-1] == ("update_notification", {"title": "T", "id": "job-1"})
    w.hide_notification(n)
    assert cmds.sent[-1] == ("hide_notification", {"id": "job-1"})
    w.clean_notifications()
    assert cmds.sent[-1] == ("clean_notifications", {})
    auto = w.notify("x")
    assert auto.id.startswith("py-") and cmds.sent[-1][1]["id"] == auto.id


@pytest.mark.parametrize(
    "kw",
    [
        {"auto_close": 0},
        {"auto_close": 4_000_000},
        {"auto_close": 1.5},
        {"loading": "yes"},
        {"id": "bad id"},
        {"color": "red; x:url(y)"},
    ],
)
def test_notify_validates(mounted: tuple[ui.Window, WindowSession, Commands], kw: Any) -> None:
    w, _, _ = mounted
    with pytest.raises(ValidationError):
        w.notify("x", **kw)


def test_navigation_progress_commands(mounted: tuple[ui.Window, WindowSession, Commands]) -> None:
    w, _, cmds = mounted
    np = w.navigation_progress
    np.start()
    np.set(40)
    np.increment()
    np.decrement()
    np.stop()
    np.complete()
    np.reset()
    assert [c[1]["action"] for c in cmds.sent] == [
        "start",
        "set",
        "increment",
        "decrement",
        "stop",
        "complete",
        "reset",
    ]
    assert cmds.sent[1] == ("navigation_progress", {"action": "set", "value": 40.0})
    for bad in (-1, 101, float("nan"), True):
        with pytest.raises(ValidationError):
            np.set(bad)


def test_new_commands_are_allowlisted_and_unknown_refused() -> None:
    for name in (
        "scroll_to",
        "idle_timeout",
        "update_notification",
        "hide_notification",
        "clean_notifications",
        "navigation_progress",
    ):
        assert name in COMMANDS
    _, s = make_app()
    with pytest.raises(ValidationError):
        s.command_nowait(None, "eval", {})


# ---------------------------------------------------------- window / native
def test_scroll_to_and_scroll_into_view(
    mounted: tuple[ui.Window, WindowSession, Commands], monkeypatch: pytest.MonkeyPatch
) -> None:
    w, s, cmds = mounted
    w.scroll_to(0, 500, smooth=True)
    assert cmds.sent[-1] == ("scroll_to", {"x": 0, "y": 500, "smooth": True})
    for args in ((-1, 0), (0, float("inf")), (True, 0), ("1", 0)):
        with pytest.raises(ValidationError):
            w.scroll_to(*args)  # type: ignore[arg-type]
    t = ui.Text("x")
    s.current_page().add(t)
    sent: list[Any] = []
    monkeypatch.setattr(s, "command_nowait", lambda c, n, a: sent.append((c, n, a)))
    t.scroll_into_view(smooth=True, align="center")
    assert sent == [(t, "scroll_into_view", {"smooth": True, "align": "center"})]
    with pytest.raises(ValidationError):
        t.scroll_into_view(align="middle")  # type: ignore[arg-type]


def test_set_title_before_running_keeps_title_and_queues_op_when_live(
    mounted: tuple[ui.Window, WindowSession, Commands],
) -> None:
    app, s = make_app()
    p = app.main_window.set_title("New")
    assert p.done() and p.result() is None and s.title == "New"
    with pytest.raises(ValidationError):
        app.main_window.set_title("bad\nline")
    with pytest.raises(ValidationError):
        app.main_window.set_title(3)  # type: ignore[arg-type]
    w, ms, _ = mounted
    ms._take_ops()  # pyright: ignore[reportPrivateUsage]
    with pytest.raises(ValidationError):
        w.set_title("Live")  # the mounted test app has no running runtime
    assert ms.title == "Live"
    assert {"op": "title", "title": "Live"} in ms._take_ops()  # pyright: ignore[reportPrivateUsage]


def test_fullscreen_and_icon_need_a_running_window(tmp_path: Path) -> None:
    app, _ = make_app()
    with pytest.raises(ValidationError):
        app.main_window.set_fullscreen(True)
    with pytest.raises(ValidationError):
        app.main_window.set_fullscreen("yes")  # type: ignore[arg-type]
    png = tmp_path / "i.png"
    png.write_bytes(make_png(1))
    with pytest.raises(ValidationError):
        app.main_window.set_icon(png)


def test_read_icon_validates_local_files(tmp_path: Path) -> None:
    png = tmp_path / "i.png"
    png.write_bytes(make_png(1))
    data, ext = read_icon(png)
    assert ext == ".png" and data == png.read_bytes()
    fake = tmp_path / "f.png"
    fake.write_bytes(b"GIF89a....")
    no_ihdr = tmp_path / "n.png"
    no_ihdr.write_bytes(b"\x89PNG\r\n\x1a\n" + b"\0" * 16)
    big = tmp_path / "big.png"
    big.write_bytes(b"\x89PNG\r\n\x1a\n" + b"\0" * (4 * 1024 * 1024))
    svg = tmp_path / "i.svg"
    svg.write_text("<svg/>")
    for bad in (fake, no_ihdr, big, svg, tmp_path / "missing.png", tmp_path, "https://x/y.png", 5):
        with pytest.raises(ValidationError):
            read_icon(bad)


def test_read_icon_refuses_small_non_png_files_the_runtime_would_ignore(tmp_path: Path) -> None:
    # The pinned runtime ignores icon files under 4096 bytes on Linux (spec 24
    # I4); only a PNG can be padded without changing the image.
    gif = tmp_path / "i.gif"
    gif.write_bytes(b"GIF89a" + b"\0" * 100)
    with pytest.raises(ValidationError, match=r"4096 bytes.*PNG"):
        read_icon(gif)
    big_gif = tmp_path / "big.gif"
    big_gif.write_bytes(b"GIF89a" + b"\0" * RUNTIME_MIN_BYTES)
    assert read_icon(big_gif)[1] == ".gif"


def test_stage_icon_writes_private_padded_copy(tmp_path: Path) -> None:
    small = make_png(1)
    name = stage_icon(tmp_path, small, ".png")
    assert name.startswith("/icons/") and name.endswith(".png")
    f = tmp_path / name.lstrip("/")
    staged = f.read_bytes()
    assert len(staged) == RUNTIME_MIN_BYTES and png_size(staged) == (1, 1)
    if os.name == "posix":
        assert f.stat().st_mode & 0o777 == 0o600
    assert stage_icon(tmp_path, small, ".png") == name
    gif = b"GIF89a" + b"\0" * RUNTIME_MIN_BYTES
    assert (tmp_path / stage_icon(tmp_path, gif, ".gif").lstrip("/")).read_bytes() == gif


def test_desktop_routes_for_window_behaviours() -> None:
    assert ui.desktop_routes("set_title") == ["window.setTitle"]
    assert ui.desktop_routes("set_fullscreen") == ["window.exitFullScreen", "window.setFullScreen"]
    assert ui.desktop_routes("set_icon") == ["window.setIcon"]


def test_state_covers_counter_toggle_set_map_list_history_previous() -> None:
    """Hooks rows whose Python equivalent is ui.State plus plain operations
    (use-counter, use-toggle, use-set, use-map, use-set-state, use-list-state,
    use-state-history, use-previous): each change notifies once, equal values
    do not, and bound components follow."""
    with ui.detached():
        out = ui.Text("")
    counter = ui.State(0)
    counter.bind(out, "text", lambda v: f"count {v}")
    counter.set(min(counter.value + 1, 3))
    assert out.text == "count 1"
    toggle = ui.State(False)
    toggle.set(not toggle.value)
    assert toggle.value is True
    tags: ui.State[frozenset[str]] = ui.State(frozenset({"a"}))
    seen: list[Any] = []
    tags.subscribe(seen.append)
    tags.set(tags.value | {"b"})
    tags.set(frozenset({"a", "b"}))  # equal: no notification
    assert seen == [frozenset({"a", "b"})]
    cache: ui.State[dict[str, int]] = ui.State({})
    cache.set({**cache.value, "u1": 1})  # use-map / use-set-state: merge into a new dict
    assert cache.value == {"u1": 1}
    items = ui.State(["x", "y", "z"])
    items.set([items.value[2], *items.value[:2]])  # reorder (use-list-state)
    assert items.value == ["z", "x", "y"]
    history: list[str] = []
    previous: list[str | None] = [None]
    text = ui.State("")

    def remember(v: str) -> None:
        previous.append(history[-1] if history else None)
        history.append(v)

    text.subscribe(remember)
    for v in ("a", "ab", "abc"):
        text.set(v)
    assert history == ["a", "ab", "abc"] and previous[-1] == "ab"
    text.set(history[-2])  # undo
    assert text.value == "ab"


def test_hooks_evidence_maps_every_hooks_row_to_existing_tests() -> None:
    repo = Path(__file__).resolve().parents[3]
    cov = json.loads((repo / "contracts/ui/showcase-coverage.json").read_text())
    hooks = {r["id"]: r for r in cov["entries"] if r["group"] == "hooks"}
    ev_rows = json.loads((repo / "reports/consolidation/p03/hooks-evidence.json").read_text())[
        "rows"
    ]
    assert set(ev_rows) == set(hooks)
    for rid, e in ev_rows.items():
        assert e["api"] and e["targets"] == hooks[rid]["targets"], rid
        if hooks[rid]["disposition"] != "excluded" and "covered by" not in e["notes"]:
            assert e["tests"] or e["api"] == "renderer-internal", rid
        for t in e["tests"]:
            path, _, name = t.partition("::")
            src = (repo / path).read_text()
            assert f"def {name.split('[')[0]}(" in src, (rid, t)
