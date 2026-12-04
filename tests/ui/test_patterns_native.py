"""P05 communication patterns on the real runtime (WebKitGTK under private Xvfb).

Each example in ``examples/patterns/`` is imported from its file and its
``build(app)`` factory is driven against a real window: the page calls Python
like an application page would (``backend.invoke`` / ``backend.stream`` from the
test-only ``patterns_driver.mjs``), Python calls the page, and the components
the example builds are operated through the DOM. What each test proves is the
freeze note of its coverage row (contracts/ui/showcase-coverage.json).
"""

from __future__ import annotations

import asyncio
import contextlib
import importlib.util
import json
import sys
from collections.abc import AsyncIterator, Awaitable, Callable
from dataclasses import replace
from pathlib import Path
from types import ModuleType
from typing import Any

import pytest

from neutralino import NativeError, RpcError, ui
from tests.support import native
from tests.ui.support import DRIVER, drive, until, wait_driver

pytestmark = [pytest.mark.native, pytest.mark.e2e]

REPO = Path(__file__).resolve().parents[2]
PATTERNS = REPO / "examples" / "patterns"
PAT_DRIVER = Path(__file__).with_name("patterns_driver.mjs")


def load_example(name: str) -> ModuleType:
    """Import ``examples/patterns/<name>.py`` as written (nothing runs on import)."""
    spec = importlib.util.spec_from_file_location(
        f"pattern_example_{name}", PATTERNS / f"{name}.py"
    )
    assert spec is not None and spec.loader is not None
    mod = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = mod
    spec.loader.exec_module(mod)
    return mod


async def pat(s: Any, op: str, /, _timeout: float = 20.0, **params: Any) -> Any:
    """Call an operation of ``patterns_driver.mjs`` in the page."""
    return await s.endpoint.invoke(f"pat.{op}", params, peer=s.peer, timeout=_timeout)


async def wait_pat(s: Any) -> None:
    """The pattern driver registers after its module ran (METHOD_NOT_FOUND until then)."""

    async def ready() -> bool:
        try:
            await pat(s, "pageCalls", _timeout=2)
        except RpcError:
            return False
        return True

    await until(ready, timeout=20)


async def mounted(app: ui.AsyncApplication, window: ui.Window | None = None) -> Any:
    s = (await app.wait_for_window(window)).session
    await wait_driver(s)
    await wait_pat(s)
    await s.drain()
    return s


def new_app(
    sandbox: native.Sandbox,
    runtime_bin: Path,
    title: str,
    *,
    env: dict[str, str] | None = None,
    **kw: Any,
) -> ui.AsyncApplication:
    app = ui.AsyncApplication(
        title=title, width=700, height=600, runtime=runtime_bin, env=env or sandbox.env(), **kw
    )
    app.add_js_module(DRIVER)
    app.add_js_module(PAT_DRIVER)
    return app


def live_tasks() -> set[asyncio.Task[Any]]:
    me = asyncio.current_task()
    return {t for t in asyncio.all_tasks() if not t.done() and t is not me}


async def no_new_tasks(before: set[asyncio.Task[Any]], timeout: float = 5.0) -> None:
    """Nothing started since ``before`` is still running (no leaked task)."""
    try:
        await until(lambda: not (live_tasks() - before), timeout=timeout)
    except TimeoutError:
        raise AssertionError(f"leaked tasks: {live_tasks() - before!r}") from None


async def texts(s: Any, selector: str = "p") -> list[str]:
    return await drive(s, "selector", selector=selector)


@contextlib.asynccontextmanager
async def running(
    app: ui.AsyncApplication,
) -> AsyncIterator[Any]:
    await app.start()
    try:
        yield await mounted(app)
    finally:
        await app.shutdown()


# ------------------------------------------------------------------ streaming
async def test_streaming_first_item_before_completion_cancel_and_bounded(
    sandbox: native.Sandbox, runtime_bin: Path
) -> None:
    ex = load_example("streaming")
    app = new_app(sandbox, runtime_bin, "streaming")
    stats, _latest = ex.build(app)
    async with running(app) as s:
        before = live_tasks()
        # 100 items, 50 ms apart: the whole stream takes 5 s, the first item far less
        await pat(s, "streamStart", key="a", method="numbers", params={"count": 100, "delay": 0.05})
        first = await pat(s, "streamTake", key="a", n=1)
        assert first["count"] == 1 and not first["done"] and first["firstMs"] < 1500
        assert stats.produced < 100  # the producer is still running when the first item is read
        # abort the call: the generator stops at its next yield and its finally block runs
        await pat(s, "streamAbort", key="a")
        await until(lambda: stats.closed == 1, timeout=5)
        stopped_at = stats.produced
        await asyncio.sleep(0.3)
        assert stats.produced == stopped_at < 100
        await no_new_tasks(before)

        # backpressure and bounded memory: an endless producer, a page that reads 3 items
        # and stops reading: the producer is held back by credit (at most the window ahead)
        await pat(s, "streamStart", key="b", method="numbers", params={"count": 0})
        got = await pat(s, "streamTake", key="b", n=3)
        assert got["count"] == 3
        produced_before = stats.produced
        await asyncio.sleep(0.5)
        ahead = stats.produced - produced_before
        assert ahead == 0, f"producer kept running with no consumer ({ahead} items)"
        assert stats.produced <= produced_before <= 3 + 64
        assert await pat(s, "streamItems", key="b") == [{"n": 0}, {"n": 1}, {"n": 2}]
        await pat(s, "streamAbort", key="b")
        await until(lambda: stats.closed == 2, timeout=5)
        await no_new_tasks(before)

        # a finished stream delivers every item in order and closes the generator once
        await pat(s, "streamStart", key="c", method="numbers", params={"count": 5})
        done = await pat(s, "streamTake", key="c", n=10)
        assert done["done"] and await pat(s, "streamItems", key="c") == [{"n": i} for i in range(5)]
        await until(lambda: stats.closed == 3, timeout=5)

        # a stream whose Python generator raises makes the page's `for await` throw
        # the typed error (regression: it used to end quietly with no items)
        await pat(s, "streamStart", key="d", method="numbers", params={"count": -1})
        failed = await pat(s, "streamTake", key="d", n=3)
        assert failed["count"] == 0 and failed["done"]
        assert failed["error"] and failed["error"]["code"] == "INVALID_PARAMS", failed


async def test_streaming_into_ui_text_and_stop(sandbox: native.Sandbox, runtime_bin: Path) -> None:
    ex = load_example("streaming")
    app = new_app(sandbox, runtime_bin, "streaming ui")
    stats, latest = ex.build(app)
    async with running(app) as s:
        before = live_tasks()
        await pat(s, "observe", id=latest.id)
        await drive(s, "clickSelector", selector="button", index=0)  # Stream here
        await until(lambda: stats.produced >= 3, timeout=10)
        await drive(s, "clickSelector", selector="button", index=1)  # Stop
        await until(lambda: stats.closed == 1, timeout=5)
        await s.drain()
        seen = await pat(s, "observed", id=latest.id)
        assert seen[0] == "idle" and seen[-1] == "stopped"
        items = [t for t in seen if t.startswith("item ")]
        assert items[:3] == ["item 0", "item 1", "item 2"]  # incremental, in order
        n = stats.produced
        await asyncio.sleep(0.3)
        assert stats.produced == n and n < 30  # stopped before the end
        await no_new_tasks(before)


# ----------------------------------------------------------------- long tasks
async def test_long_task_progress_cancel_and_no_leak(
    sandbox: native.Sandbox, runtime_bin: Path
) -> None:
    ex = load_example("long_tasks")
    app = new_app(sandbox, runtime_bin, "long tasks")
    stats, _status = ex.build(app)
    async with running(app) as s:
        before = live_tasks()
        # completes: progress events, then the result
        await pat(s, "start", key="ok", method="crunch", params={"steps": 40})
        await until(lambda: pat(s, "job", key="ok", _timeout=5), timeout=1)
        job = await until(
            lambda: _done(s, "ok"),
            timeout=15,
        )
        assert job["value"] == {"steps": 40} and job["error"] is None
        assert job["progress"], "no progress events reached the page"
        assert all(p["total"] == 40 and 1 <= p["current"] <= 40 for p in job["progress"])
        currents = [p["current"] for p in job["progress"]]
        assert currents == sorted(currents) and job["progress"][0]["message"] == "crunching"
        assert stats.finished == 1 and stats.running == 0

        # cancelled before completion: the worker sees ctx.cancelled and stops
        await pat(s, "start", key="stop", method="crunch", params={"steps": 1000})  # ~20 s
        await until(lambda: _has_progress(s, "stop"), timeout=10)
        await pat(s, "abort", key="stop")
        job = await until(lambda: _done(s, "stop"), timeout=5)
        assert job["error"]["code"] == "CANCELLED" and job["ms"] < 5000
        await until(lambda: stats.cancelled == 1 and stats.running == 0, timeout=5)
        assert stats.finished == 1
        await no_new_tasks(before)

        # a bad request is typed; the engine stays responsive (another call works)
        await pat(s, "start", key="bad", method="crunch", params={"steps": 0})
        job = await until(lambda: _done(s, "bad"), timeout=5)
        assert job["error"]["code"] == "INVALID_PARAMS"
        await no_new_tasks(before)


async def _done(s: Any, key: str) -> Any:
    job = await pat(s, "job", key=key)
    return job if job["done"] else None


async def _has_progress(s: Any, key: str) -> bool:
    return bool((await pat(s, "job", key=key))["progress"])


async def test_long_task_ui_progress_cancel_and_notify(
    sandbox: native.Sandbox, runtime_bin: Path
) -> None:
    ex = load_example("long_tasks")
    app = new_app(sandbox, runtime_bin, "long tasks ui")
    stats, status = ex.build(app)
    async with running(app) as s:
        before = live_tasks()

        async def shown() -> str:
            return (await texts(s, f"[data-ui-id='{status.id}']"))[0]

        async def bar() -> float:
            v = await drive(s, "selAttr", selector="[aria-label=progress]", name="aria-valuenow")
            return float(v or 0)

        await drive(s, "clickSelector", selector="button", index=0)  # Start
        await until(lambda: _gt(bar, 5), timeout=10)  # progress moves while it works
        assert await shown() == "working"
        await drive(s, "clickSelector", selector="button", index=1)  # Cancel
        await until(lambda: _eq(shown, "cancelled"), timeout=10)
        await until(lambda: _in(pat(s, "notifications"), "Task cancelled"), timeout=10)
        assert stats.cancelled == 1 and stats.running == 0
        await drive(s, "clickSelector", selector="button", index=0)  # Start again, run to the end
        await until(lambda: _eq(shown, "done"), timeout=15)
        assert await bar() == 100
        await until(lambda: _in(pat(s, "notifications"), "Task finished"), timeout=10)
        assert stats.finished == 1
        await no_new_tasks(before)


async def _gt(fn: Callable[[], Awaitable[float]], n: float) -> bool:
    return await fn() > n


async def _eq(fn: Callable[[], Awaitable[Any]], v: Any) -> bool:
    return await fn() == v


async def _in(src: Awaitable[list[str]], needle: str) -> bool:
    return any(needle in t for t in await src)


# ---------------------------------------------------------- errors / timeouts
async def test_errors_and_timeouts_typed_and_sanitised(
    sandbox: native.Sandbox, runtime_bin: Path
) -> None:
    ex = load_example("errors_timeouts")
    app = new_app(sandbox, runtime_bin, "errors")
    shown = ex.build(app)
    async with running(app) as s:
        n_calls = 0

        async def call(method: str, params: dict[str, Any] | None = None, **kw: Any) -> Any:
            nonlocal n_calls
            n_calls += 1
            key = f"{method}-{n_calls}"
            await pat(s, "start", key=key, method=method, params=params, **kw)
            return await until(lambda: _done(s, key), timeout=10)

        ok = await call("lookup", {"key": "a"})
        assert ok["value"] == "Alpha" and ok["error"] is None
        # an application error keeps code, message and details
        nf = (await call("lookup", {"key": "zzz"}))["error"]
        assert nf["code"] == "NOT_FOUND" and nf["details"] == {"key": "zzz"}
        assert nf["message"] == "no item 'zzz'"
        # parameters are validated before the handler runs
        assert (await call("lookup", {}))["error"]["code"] == "INVALID_PARAMS"
        assert (await call("missing_method"))["error"]["code"] == "METHOD_NOT_FOUND"
        # anything else is an internal error; the page never sees the exception text
        boom = (await call("explode"))["error"]
        assert boom["code"] == "INTERNAL_ERROR" and boom["message"] == "internal error"
        assert "secret" not in json.dumps(boom)
        # the method's own timeout (0.3 s) and the page's per-call timeout both give TIMEOUT
        slow = await call("slow", {"seconds": 5})
        assert slow["error"]["code"] == "TIMEOUT" and slow["ms"] < 3000
        quick = await call("slow", {"seconds": 0.25}, timeoutMs=50)
        assert quick["error"]["code"] == "TIMEOUT" and quick["ms"] < 1500

        # Python as the client of a page function: typed errors and timeouts
        with pytest.raises(RpcError) as missing:
            await s.endpoint.invoke("pat.nope", {}, peer=s.peer, timeout=5)
        assert missing.value.code == "METHOD_NOT_FOUND"
        with pytest.raises(RpcError) as late:
            await s.endpoint.invoke("pat.sleep", {"ms": 3000}, peer=s.peer, timeout=0.3)
        assert late.value.code == "TIMEOUT"

        # failures inside UI callbacks reach app.on_error as user messages, nothing leaks
        await drive(s, "clickSelector", selector="button", index=0)  # RpcError NOT_FOUND
        await drive(s, "clickSelector", selector="button", index=1)  # RuntimeError("secret ...")
        await until(lambda: len(shown) >= 2, timeout=10)
        assert shown[:2] == [ex.MESSAGES["NOT_FOUND"], ex.MESSAGES["INTERNAL_ERROR"]]
        await until(lambda: _in(pat(s, "notifications"), ex.MESSAGES["INTERNAL_ERROR"]), timeout=10)
        page = " ".join(await pat(s, "notifications"))
        assert ex.MESSAGES["NOT_FOUND"] in page and "secret" not in page


async def test_error_mapping_and_retry_rules() -> None:
    ex = load_example("errors_timeouts")
    for code, text in ex.MESSAGES.items():
        assert ex.user_message(RpcError(code, "raw detail")) == text
    assert ex.user_message(RpcError("WEIRD", "raw")) == ex.MESSAGES["INTERNAL_ERROR"]
    assert ex.user_message(TimeoutError("x")) == ex.MESSAGES["TIMEOUT"]
    assert ex.user_message(ValueError("secret")) == ex.MESSAGES["INTERNAL_ERROR"]
    native_err = ex.user_message(NativeError("NE_FS_FILRDER", "path /secret"))
    assert "NE_FS_FILRDER" in native_err and "/secret" not in native_err

    calls: list[int] = []

    async def flaky() -> str:
        calls.append(1)
        if len(calls) < 3:
            raise RpcError("TIMEOUT", "slow")
        return "ok"

    assert await ex.retry(flaky, attempts=3, pause=0.001) == "ok" and len(calls) == 3
    calls.clear()

    async def permanent() -> str:
        calls.append(1)
        raise RpcError("NOT_FOUND", "gone")

    with pytest.raises(RpcError):
        await ex.retry(permanent, attempts=3, pause=0.001)
    assert len(calls) == 1  # not retried
    calls.clear()

    async def always_down() -> str:
        calls.append(1)
        raise RpcError("DISCONNECTED", "gone")

    with pytest.raises(RpcError):
        await ex.retry(always_down, attempts=3, pause=0.001)
    assert len(calls) == 3  # bounded


# ----------------------------------------------------------- multi-window sync
async def test_two_windows_converge_and_closing_one_disposes_it(
    sandbox: native.Sandbox, runtime_bin: Path
) -> None:
    ex = load_example("multi_window_sync")
    app = new_app(sandbox, runtime_bin, "multi window")
    count = ex.build(app)
    async with running(app) as s1:
        bound = len(count._subs)  # pyright: ignore[reportPrivateUsage]
        assert await texts(s1) == ["count = 0"]
        # the second window is opened from the page's button, by Python
        await drive(s1, "clickSelector", selector="button", index=1)  # Open viewer
        await until(lambda: len(app.windows) == 2, timeout=20)
        viewer = next(w for w in app.windows if w.route == "/viewer")
        s2 = await mounted(app, viewer)
        assert s2 is not s1 and await texts(s2) == ["count = 0"]
        assert len(count._subs) == bound + 1  # pyright: ignore[reportPrivateUsage]

        # Python state changes reach both real windows ...
        count.set(5)
        await until(lambda: _both(s1, s2, "count = 5"), timeout=10)
        # ... and so does a click in either (the button lives in the main window)
        await drive(s1, "clickSelector", selector="button", index=0)  # Increment
        await until(lambda: _both(s1, s2, "count = 6"), timeout=10)

        # close the viewer from Python: its session is disposed with its subscriptions
        sess2 = viewer.session
        comps = [c for c in sess2.pages["/viewer"].walk() if c.TYPE == "Text"]
        await ex.close_window(viewer)
        await until(lambda: sess2.closed and len(app.windows) == 1, timeout=15)
        assert all(c.disposed for c in comps)
        await until(lambda: len(count._subs) == bound, timeout=5)  # pyright: ignore[reportPrivateUsage]
        count.set(7)  # still works, and only the remaining window follows
        await until(lambda: _eq_texts(s1, ["count = 7"]), timeout=10)
        assert not viewer.closed or sess2.closed


async def _answers(comp: ui.CustomComponent) -> bool:
    try:
        await comp.request("echo" if comp.get_prop("component") == "slow-page" else "read_state")
    except RpcError:
        return False
    return True


async def _both(s1: Any, s2: Any, text: str) -> bool:
    return (await texts(s1))[-1] == text and (await texts(s2))[-1] == text


async def _eq_texts(s: Any, want: list[str]) -> bool:
    return await texts(s) == want


# ---------------------------------------------------------- optimistic updates
async def test_optimistic_update_shows_first_and_server_row_replaces_it(
    sandbox: native.Sandbox, runtime_bin: Path
) -> None:
    ex = load_example("optimistic_updates")
    app = new_app(sandbox, runtime_bin, "optimistic")
    store = ex.Store([ex.Row("wifi", "Wi-Fi", False), ex.Row("bt", "Bluetooth", True)], delay=0.6)
    _store, switches, message = ex.build(app, store)
    async with running(app) as s:
        assert await pat(s, "checks") == [False, True]

        # 1. the page shows the new value before Python has answered; then the server row
        #    (revision 1) is what Python keeps
        await drive(s, "clickSelector", selector="input[type=checkbox]", index=0)
        await until(lambda: _checks(s, [True, True]), timeout=5)
        assert store.rows["wifi"].revision == 0 and store.saves == []  # not saved yet
        await until(lambda: _msg(message, "saved (revision 1)"), timeout=10)
        assert store.rows["wifi"].enabled and store.rows["wifi"].revision == 1
        assert switches["wifi"].get_prop("checked") is True

        # 2. the server decides differently: its row (revision 1) replaces the optimistic value
        store.forced["bt"] = True
        await drive(s, "clickSelector", selector="input[type=checkbox]", index=1)  # wants False
        await until(lambda: _checks(s, [True, False]), timeout=5)  # optimistic
        await until(lambda: _msg(message, "Bluetooth saved (revision 1)"), timeout=10)
        await until(lambda: _checks(s, [True, True]), timeout=10)
        assert store.rows["bt"].enabled is True and store.rows["bt"].revision == 1
        assert switches["bt"].get_prop("checked") is True
        store.forced.clear()

        # 3. an injected failure rolls the switch back and keeps the stored row
        saved_before = dict(store.rows)
        store.fail_next = "disk full"
        await drive(
            s, "clickSelector", selector="input[type=checkbox]", index=1
        )  # bt: True -> False
        await until(lambda: _checks(s, [True, False]), timeout=5)  # optimistic
        await until(lambda: _msg(message, "disk full"), timeout=10)
        await until(lambda: _checks(s, [True, True]), timeout=10)  # rolled back
        assert store.rows == saved_before
        assert switches["bt"].get_prop("checked") is True

        # 4. a stale write (the row moved on during the save) is rejected, the page follows
        #    the current server row
        task_done = asyncio.Event()

        async def move_on() -> None:
            await asyncio.sleep(0.2)
            store.rows["bt"] = replace(store.rows["bt"], enabled=True, revision=9)
            task_done.set()

        mover = asyncio.ensure_future(move_on())
        await drive(s, "clickSelector", selector="input[type=checkbox]", index=1)  # wants False
        await task_done.wait()
        await until(lambda: _msg(message, "changed (now revision 9)"), timeout=10)
        await until(lambda: _checks(s, [True, True]), timeout=10)
        assert store.rows["bt"].revision == 9 and store.rows["bt"].enabled
        await mover


async def _checks(s: Any, want: list[bool]) -> bool:
    return await pat(s, "checks") == want


async def _msg(state: ui.State[str], needle: str) -> bool:
    return needle in state.value


# ---------------------------------------------------------------- persistence
async def test_persistence_restart_round_trip_in_isolated_profile(
    sandbox: native.Sandbox, runtime_bin: Path, tmp_path: Path
) -> None:
    ex = load_example("persistence")
    profile = {
        "XDG_CONFIG_HOME": str(tmp_path / "config"),
        "XDG_DATA_HOME": str(tmp_path / "data"),
        "XDG_STATE_HOME": str(tmp_path / "state"),
        "XDG_CACHE_HOME": str(tmp_path / "cache"),
    }
    for d in profile.values():
        Path(d).mkdir(parents=True)
    settings_file = tmp_path / "config" / "neutralino_persistence_test" / "settings.json"

    def make(title: str) -> ui.AsyncApplication:
        return new_app(
            sandbox,
            runtime_bin,
            title,
            env=sandbox.env(profile),
            app_id="neutralino_persistence_test",
            native_allow_list=ex.STORAGE_METHODS,
        )

    # run 1: fresh profile -> defaults; change; both stores written
    app = make("persist 1")
    prefs = ex.build(app)
    assert prefs.value == ex.DEFAULTS and not settings_file.exists()
    async with running(app) as s:
        assert await ex.restore(app, prefs) == "defaults"
        prefs.set({"theme": "dark", "volume": 8})
        await until(lambda: _stored(app, {"theme": "dark", "volume": 8}), timeout=10)
        assert json.loads(settings_file.read_text())["prefs"] == {"theme": "dark", "volume": 8}
        assert "dark / volume 8" in await texts(s)
        # browser localStorage is not where the data lives
        assert await pat(s, "localKeys") == []

    # run 2: a new process-like start, same profile: restored from the settings file
    app = make("persist 2")
    prefs = ex.build(app)
    assert prefs.value == {"theme": "dark", "volume": 8}
    async with running(app) as s:
        assert await ex.restore(app, prefs) == "file"
        assert "dark / volume 8" in await texts(s)

    # run 3: the file is gone (config dir cleaned): Neutralino storage restores it
    settings_file.unlink()
    app = make("persist 3")
    prefs = ex.build(app)
    assert prefs.value == ex.DEFAULTS
    async with running(app) as s:
        assert await ex.restore(app, prefs) == "storage"
        assert prefs.value == {"theme": "dark", "volume": 8}
        await until(lambda: _text_in(s, "dark / volume 8"), timeout=10)
        assert json.loads(settings_file.read_text())["prefs"] == {"theme": "dark", "volume": 8}

    # run 4: a damaged value is ignored, not trusted: defaults, with a warning logged
    settings_file.write_text(json.dumps({"prefs": {"theme": "neon", "volume": "loud"}}))
    app = make("persist 4")
    prefs = ex.build(app)
    assert prefs.value == ex.DEFAULTS
    async with running(app):
        assert await ex.restore(app, prefs) == "storage"  # the mirror still has a valid copy
        assert prefs.value == {"theme": "dark", "volume": 8}


async def _stored(app: ui.AsyncApplication, want: dict[str, Any]) -> bool:
    try:
        return json.loads(await app.storage.get_data("prefs")) == want
    except NativeError:
        return False


async def _text_in(s: Any, text: str) -> bool:
    return text in await texts(s)


# ------------------------------------------------------------ python calls page
async def test_python_calls_page_call_response_timeout_absent_and_cancel(
    sandbox: native.Sandbox, runtime_bin: Path
) -> None:
    ex = load_example("python_calls_page")
    app = new_app(
        sandbox,
        runtime_bin,
        "python calls page",
        ui_limits=ui.UiLimits(patch_timeout=1.0),
        asset_roots=[PATTERNS],
    )
    app.add_js_module(PATTERNS / ex.PAGE_MODULE)
    page, _result, draft = ex.build(app)
    hosted: list[ui.CustomComponent] = []

    @app.page("/slow")
    def slow_page() -> None:  # a builder: one component per window showing the route
        hosted.append(ui.CustomComponent("slow-page"))

    async with running(app) as s:
        # call / response: a confirm answered by the page, and the draft the user typed
        await drive(s, "waitExists", id=page.id)
        await until(lambda: _answers(page), timeout=10)  # the adapter has mounted
        assert await page.request("confirm", {"message": "Sure?"}) == {"ok": True}
        await pat(s, "setAnswer", confirm=False)
        assert await page.request("confirm", {"message": "Sure?"}) == {"ok": False}
        assert (await pat(s, "pageCalls")).count("confirm:Sure?") == 2
        await drive(s, "type", id=draft.id, text="my draft")
        await s.drain()
        assert await page.request("read_state") == {"draft": "my draft"}
        # the same through a button handler in Python
        await drive(s, "clickSelector", selector="button", index=0)
        await until(lambda: _text_in(s, "kept"), timeout=10)
        await pat(s, "setAnswer", confirm=True)
        await drive(s, "clickSelector", selector="button", index=0)
        await until(lambda: _text_in(s, "deleted"), timeout=10)
        # a function the page does not have is a typed error, not a hang
        with pytest.raises(RpcError):
            await page.request("no_such_function")

        # a second window hosts the slow page functions
        win = await app.window("/slow", title="slow")
        s2 = await mounted(app, win)
        slow = hosted[-1]
        await drive(s2, "waitExists", id=slow.id)
        await until(lambda: _answers(slow), timeout=10)
        before = live_tasks()
        assert await slow.request("echo", {"a": [1, None]}) == {"a": [1, None]}
        # timeout: the page never answers; Python gets TIMEOUT at the deadline (1 s)
        t0 = asyncio.get_running_loop().time()
        with pytest.raises(RpcError) as ei:
            await slow.request("hang")
        assert ei.value.code == "TIMEOUT" and 0.5 < asyncio.get_running_loop().time() - t0 < 5
        # ask() turns the same into "no answer" with its own, shorter deadline
        assert await ex.ask(slow, "hang", timeout=0.2) is None
        assert await ex.ask(slow, "echo", 7) == 7
        # cancellation: the awaiting task is cancelled; nothing is left behind and the
        # page keeps answering
        task = asyncio.ensure_future(slow.request("hang"))
        await asyncio.sleep(0.2)
        task.cancel()
        with pytest.raises(asyncio.CancelledError):
            await task
        assert await slow.request("echo", "still there") == "still there"
        await no_new_tasks(before)

        # page absent: once the window is gone the call fails at once, typed
        assert win.native is not None
        await win.native.close()
        await until(lambda: s2.closed, timeout=15)
        t0 = asyncio.get_running_loop().time()
        with pytest.raises(RpcError) as gone:
            await slow.request("echo", 1)
        assert gone.value.code == "DISCONNECTED"
        assert asyncio.get_running_loop().time() - t0 < 0.5
        assert await ex.ask(slow, "echo", 1) is None


# ---------------------------------------------------------------- python push
async def test_push_tree_updates_and_native_events_in_order_and_stop_on_dispose(
    sandbox: native.Sandbox, runtime_bin: Path
) -> None:
    ex = load_example("python_push")
    app = new_app(sandbox, runtime_bin, "python push", native_allow_list=["events.broadcast"])
    pusher, shown = ex.build(app)
    async with running(app) as s:
        before = live_tasks()
        await pat(s, "listen", names=[ex.EVENT])
        await pat(s, "observe", id=shown.id)
        # a complete run: 8 readings on both channels, no request from the page
        pusher.start(8, 0.08)
        assert pusher.task is not None
        await asyncio.wait_for(pusher.task, 20)
        await s.drain()
        await until(lambda: _n_events(s, 8), timeout=10)
        events = await pat(s, "events")
        assert [(e["name"], e["detail"]) for e in events] == [
            (ex.EVENT, {"n": n}) for n in range(1, 9)
        ]
        tree = await pat(s, "observed", id=shown.id)
        nums = [int(t.split()[1]) for t in tree]
        assert nums == sorted(nums) and nums[0] == 0 and nums[-1] == 8  # in order, ends on the last
        assert len(set(nums)) == len(nums)  # no repeats
        await until(lambda: _in(pat(s, "notifications"), "8 readings sent"), timeout=10)

        # stop on dispose: neither channel delivers anything afterwards
        pusher.start(10_000, 0.02)
        await until(lambda: _n_events(s, 14), timeout=10)
        await pusher.dispose()
        assert pusher.task is None
        sent, text = pusher.sent, (await texts(s))[-1]
        n_events = len(await pat(s, "events"))
        await asyncio.sleep(0.5)
        await s.drain()
        assert pusher.sent == sent and (await texts(s))[-1] == text
        assert len(await pat(s, "events")) == n_events
        # the Stop button does the same
        await drive(s, "clickSelector", selector="button", index=0)  # Start
        await until(lambda: _n_events(s, n_events + 3), timeout=10)
        await drive(s, "clickSelector", selector="button", index=1)  # Stop
        await until(lambda: _stopped(pusher), timeout=5)
        await no_new_tasks(before)


async def _n_events(s: Any, n: int) -> bool:
    return len(await pat(s, "events")) >= n


async def _stopped(pusher: Any) -> bool:
    return pusher.task is None
