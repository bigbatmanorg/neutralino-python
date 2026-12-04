"""Every example runs on the real runtime and its page's calls succeed (T15, T06).

Examples are imported from their files as written; the test only points the
process environment at the private Xvfb sandbox and the pinned runtime (an
allowlisted environment: nothing of the developer's session leaks in).

What the page asks and what Python answers is observed on the RPC wire: every
message an endpoint receives and every message it sends (result, error,
chunk, progress, notify) is logged, so a handler that raises shows up as an
``error`` reply instead of passing silently. Buttons are pressed with real X11
key events on the private display (``computer.sendKey``: Tab to move focus,
Return to activate); nothing is injected into the pages.
"""

from __future__ import annotations

import asyncio
import contextlib
import importlib.util
import json
import os
import shutil
import signal
import subprocess
import sys
import threading
import time
from collections.abc import Callable, Iterator
from pathlib import Path
from types import ModuleType
from typing import Any

import pytest

from neutralino import RPC_EVENT, Application, AppState, AsyncClient
from neutralino.rpc import RpcEndpoint
from tests.support import native

pytestmark = [pytest.mark.native, pytest.mark.e2e]

REPO = Path(__file__).resolve().parents[2]
EXAMPLES = REPO / "examples"

# X11 keycodes of the Xvfb default (evdev) keymap.
TAB, RETURN, SHIFT, RIGHT = 23, 36, 50, 114
LETTERS = {"a": 38, "e": 26, "n": 57, "w": 25}


@pytest.fixture
def sandbox_environ(
    sandbox: native.Sandbox, runtime_bin: Path, monkeypatch: pytest.MonkeyPatch
) -> Iterator[None]:
    """Examples construct Application at import time and inherit os.environ:
    replace it by the sandbox environment (allowlist, not a denylist)."""
    allowed = sandbox.env({"NEUTRALINO_RUNTIME": str(runtime_bin)})
    for key in list(os.environ):
        if key not in allowed and key != "PYTEST_CURRENT_TEST":  # pytest's own
            monkeypatch.delenv(key)
    for key, value in allowed.items():
        monkeypatch.setenv(key, value)
    yield


def load(path: Path, name: str) -> ModuleType:
    spec = importlib.util.spec_from_file_location(name, path)
    assert spec and spec.loader
    mod = importlib.util.module_from_spec(spec)
    sys.modules[name] = mod
    spec.loader.exec_module(mod)
    return mod


def wait_until(pred: Callable[[], Any], timeout: float = 30, what: str = "condition") -> None:
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if pred():
            return
        time.sleep(0.05)
    raise AssertionError(f"{what} not met within {timeout:g}s")


async def await_until(
    pred: Callable[[], Any], timeout: float = 30, what: str = "condition"
) -> None:
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if pred():
            return
        await asyncio.sleep(0.05)
    raise AssertionError(f"{what} not met within {timeout:g}s")


# ---------------------------------------------------------------- RPC wire log
class RpcLog:
    """Every RPC message received and sent by any endpoint of this process."""

    def __init__(self) -> None:
        self.incoming: list[dict[str, Any]] = []
        self.outgoing: list[dict[str, Any]] = []

    def install(self, monkeypatch: pytest.MonkeyPatch) -> None:
        log = self
        orig_enqueue = RpcEndpoint._enqueue  # pyright: ignore[reportPrivateUsage]
        orig_on_event = RpcEndpoint._on_event  # pyright: ignore[reportPrivateUsage]

        def enqueue(
            ep: RpcEndpoint, peer: Any, kind: str, rid: str, fields: dict[str, Any], **kw: Any
        ) -> None:
            log.outgoing.append(
                {"t": time.monotonic(), "window": ep.client.extension_id, "kind": kind,
                 "id": rid, **fields}
            )  # fmt: skip
            orig_enqueue(ep, peer, kind, rid, fields, **kw)

        async def on_event(ep: RpcEndpoint, ev: Any) -> None:
            if ev.name == RPC_EVENT and isinstance(ev.data, dict):
                log.incoming.append(
                    {"t": time.monotonic(), "window": ep.client.extension_id, **ev.data}
                )
            await orig_on_event(ep, ev)

        monkeypatch.setattr(RpcEndpoint, "_enqueue", enqueue)
        monkeypatch.setattr(RpcEndpoint, "_on_event", on_event)

    def requests(self, method: str, window: str | None = None) -> list[dict[str, Any]]:
        return [
            m
            for m in list(self.incoming)
            if m.get("kind") in ("request", "notify")
            and m.get("method") == method
            and (window is None or m["window"] == window)
        ]

    def terminal(self, rid: str) -> dict[str, Any] | None:
        for m in list(self.outgoing):
            if m["id"] == rid and m["kind"] in ("result", "error"):
                return m
        return None

    def sent(self, rid: str, kind: str) -> list[dict[str, Any]]:
        return [m for m in list(self.outgoing) if m["id"] == rid and m["kind"] == kind]

    def cancelled(self, rid: str) -> bool:
        return any(m.get("kind") == "cancel" and m.get("id") == rid for m in list(self.incoming))

    def answered(self, method: str, window: str | None = None) -> list[dict[str, Any]]:
        return [r for r in self.requests(method, window) if self.terminal(r["id"])]

    def wait_call(
        self, method: str, timeout: float = 30, what: str | None = None, skip: int = 0
    ) -> tuple[dict[str, Any], dict[str, Any]]:
        """The (skip+1)-th answered request for ``method`` and its terminal reply."""
        wait_until(
            lambda: len(self.answered(method)) > skip, timeout, what or f"answered {method!r}"
        )
        req = self.answered(method)[skip]
        reply = self.terminal(req["id"])
        assert reply is not None
        return req, reply


def ok(reply: dict[str, Any]) -> Any:
    """The value of a successful reply; fails with the error a handler raised."""
    assert reply["kind"] == "result", reply.get("error")
    return reply["value"]


@pytest.fixture
def rpc_log(monkeypatch: pytest.MonkeyPatch) -> RpcLog:
    log = RpcLog()
    log.install(monkeypatch)
    return log


class Keys:
    """Real key presses on the private Xvfb, sent to the focused window."""

    def __init__(self, app: Application) -> None:
        self.app = app

    def focus(self) -> None:
        self.app.window.focus()
        time.sleep(0.5)

    def press(self, code: int, times: int = 1) -> None:
        for _ in range(times):
            self.app.computer.send_key(code, "press")
            time.sleep(0.15)

    def shift_tab(self, times: int = 1) -> None:
        for _ in range(times):
            self.app.computer.send_key(SHIFT, "down")
            self.app.computer.send_key(TAB, "press")
            self.app.computer.send_key(SHIFT, "up")
            time.sleep(0.15)

    def type(self, text: str) -> None:
        for ch in text:
            self.press(LETTERS[ch])


# ------------------------------------------------------------- on-load calls
@pytest.mark.parametrize(
    "example,expected",
    [
        ("hello_world", {"get_users"}),
        ("monitor", {"snapshot", "watch"}),
        ("file_manager", {"list_dir"}),
        ("long_task", {"ping"}),
    ],
)
def test_sync_examples_start_and_page_calls_python(
    sandbox_environ: None,
    rpc_log: RpcLog,
    example: str,
    expected: set[str],
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    if example == "file_manager":
        root = tmp_path / "fm-root"
        root.mkdir()
        (root / "hello.txt").write_text("hi")
        monkeypatch.setenv("FILE_MANAGER_ROOT", str(root))
    mod = load(EXAMPLES / example / "app.py", f"example_{example}")
    app = mod.app
    app.start()
    try:
        for method in expected:
            # a stream (watch) answers with chunks first: its first chunk counts
            wait_until(
                lambda m=method: any(
                    rpc_log.terminal(r["id"]) or rpc_log.sent(r["id"], "chunk")
                    for r in rpc_log.requests(m)
                ),
                30,
                f"{example}: the page's {method!r} call answered",
            )
            for r in rpc_log.requests(method):
                reply = rpc_log.terminal(r["id"])
                if reply is not None:
                    ok(reply)
        assert app.async_app.frontend.peers, "page completed the RPC handshake"
    finally:
        assert app.shutdown() == 143


# --------------------------------------------------------------- hello_world
def test_hello_world_functions_as_written(sandbox_environ: None) -> None:
    mod = load(EXAMPLES / "hello_world" / "app.py", "example_hello_direct")
    assert mod.get_users("IT") == [{"department": "IT", "name": "Alice"}]

    async def collect() -> list[int]:
        return [i async for i in mod.count(5)]

    assert asyncio.run(collect()) == [0, 1, 2, 3, 4]


def test_hello_world_page_users_and_count_stream(sandbox_environ: None, rpc_log: RpcLog) -> None:
    mod = load(EXAMPLES / "hello_world" / "app.py", "example_hello_page")
    app: Application = mod.app
    app.start()
    try:
        req, reply = rpc_log.wait_call("get_users", what="get_users on page load")
        assert req["params"] == {"department": "IT"}
        assert ok(reply) == [{"department": "IT", "name": "Alice"}]
        keys = Keys(app)
        keys.focus()
        keys.press(TAB, 3)  # Department input, "Load users", "Count to 10"
        keys.press(RETURN)
        req, reply = rpc_log.wait_call("count", 20, "the page's 'Count to 10' stream")
        assert req["params"] == {"n": 10} and req.get("stream") is True
        ok(reply)
        assert [c["value"] for c in rpc_log.sent(req["id"], "chunk")] == list(range(10))
    finally:
        assert app.shutdown() == 143


# ----------------------------------------------------------------- long_task
def test_long_task_crunch_progress_cancel(sandbox_environ: None, rpc_log: RpcLog) -> None:
    mod = load(EXAMPLES / "long_task" / "app.py", "example_long_task_page")
    app: Application = mod.app
    app.start()
    try:
        _, reply = rpc_log.wait_call("ping", what="the page's periodic ping")
        assert ok(reply) == "pong"
        keys = Keys(app)
        keys.focus()
        keys.press(TAB)  # "Start 10 s job"
        keys.press(RETURN)
        wait_until(lambda: rpc_log.requests("crunch"), 15, "the page's crunch call")
        crunch = rpc_log.requests("crunch")[0]
        assert crunch["params"] == {"seconds": 10}
        wait_until(lambda: len(rpc_log.sent(crunch["id"], "progress")) >= 2, 15, "progress")
        values = [p["value"] for p in rpc_log.sent(crunch["id"], "progress")]
        assert all(
            v["total"] == 10 and v["unit"] == "s" and v["message"] == "hashing" for v in values
        ), values
        assert [v["current"] for v in values] == sorted(v["current"] for v in values)

        def pong_during_crunch() -> bool:
            return any(
                r["t"] > crunch["t"] and (rpc_log.terminal(r["id"]) or {}).get("value") == "pong"
                for r in rpc_log.answered("ping")
            )

        # The page pings once a second: wait for one answered while the job
        # runs before cancelling (cancelling sooner left none in the window).
        wait_until(pong_during_crunch, 10, "a ping answered while crunch runs")
        # Cancel: Tab to the (now enabled) Cancel button and press it.
        for _ in range(4):
            keys.press(TAB)
            keys.press(RETURN)
            with contextlib.suppress(AssertionError):
                wait_until(lambda: rpc_log.cancelled(crunch["id"]), 1.5)
            if rpc_log.cancelled(crunch["id"]):
                break
        assert rpc_log.cancelled(crunch["id"]), "the page's Cancel button did not cancel"
        wait_until(lambda: rpc_log.terminal(crunch["id"]), 10, "crunch ends after cancel")
        end = rpc_log.terminal(crunch["id"])
        assert end is not None and end["kind"] == "error", end
        assert end["error"]["code"] == "CANCELLED"
        # Other calls stayed responsive while the job ran.
        during = [
            r
            for r in rpc_log.answered("ping")
            if crunch["t"] < r["t"] < end["t"]
            and (rpc_log.terminal(r["id"]) or {}).get("value") == "pong"
        ]
        assert during, "ping answered while crunch was running"
    finally:
        assert app.shutdown() == 143


# ------------------------------------------------------------------- monitor
def test_monitor_snapshot_watch_pause_resume(sandbox_environ: None, rpc_log: RpcLog) -> None:
    mod = load(EXAMPLES / "monitor" / "app.py", "example_monitor_page")
    app: Application = mod.app
    app.start()
    try:
        _, reply = rpc_log.wait_call("snapshot", what="snapshot on page load")
        snap = ok(reply)
        total = app.computer.get_memory_info()["physical"]["total"]
        assert snap["memory"]["physical"]["total"] == total
        assert snap["displays"] == 1  # the private Xvfb screen
        assert snap["cpu"]["logicalThreads"] >= 1 and snap["os"]["name"]
        wait_until(lambda: rpc_log.requests("watch"), 15, "watch stream on page load")
        watch = rpc_log.requests("watch")[0]
        assert watch["params"] == {"interval_ms": 1000} and watch.get("stream") is True
        wait_until(lambda: len(rpc_log.sent(watch["id"], "chunk")) >= 2, 15, "two readings")
        for c in rpc_log.sent(watch["id"], "chunk"):
            v = c["value"]
            assert v["total"] == total and 0 <= v["percent"] <= 100 and v["used"] <= total
        # Pause (the only button): the page leaves the loop -> cancel.
        keys = Keys(app)
        keys.focus()
        keys.press(TAB)
        keys.press(RETURN)
        wait_until(lambda: rpc_log.cancelled(watch["id"]), 10, "Pause cancels the stream")
        wait_until(lambda: rpc_log.terminal(watch["id"]), 10, "stream ended")
        n = len(rpc_log.sent(watch["id"], "chunk"))
        time.sleep(2.5)
        assert len(rpc_log.sent(watch["id"], "chunk")) == n, "the generator stopped"
        # Resume: same button (focus stays on it) -> a new watch stream.
        for _ in range(4):
            keys.press(RETURN)
            with contextlib.suppress(AssertionError):
                wait_until(lambda: len(rpc_log.requests("watch")) >= 2, 2)
            if len(rpc_log.requests("watch")) >= 2:
                break
        assert len(rpc_log.requests("watch")) >= 2, "Resume started no new stream"
        again = rpc_log.requests("watch")[1]
        wait_until(lambda: rpc_log.sent(again["id"], "chunk"), 10, "readings after resume")
    finally:
        assert app.shutdown() == 143


# -------------------------------------------------------------- file_manager
def test_file_manager_page_edits_inside_root(
    sandbox_environ: None, rpc_log: RpcLog, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    """list, open (read_text), edit + Save (write_text), New folder (make_dir,
    through the page's prompt()) and Delete (delete, through confirm())."""
    root = tmp_path / "fm-root"
    root.mkdir()
    (root / "hello.txt").write_text("hi")
    outside = tmp_path / "outside.txt"
    outside.write_text("untouched")
    monkeypatch.setenv("FILE_MANAGER_ROOT", str(root))
    mod = load(EXAMPLES / "file_manager" / "app.py", "example_file_manager_page")
    app: Application = mod.app
    app.start()
    try:
        _, reply = rpc_log.wait_call("list_dir", what="list_dir on page load")
        listing = ok(reply)
        assert listing["root"] == str(root) and listing["path"] == "."
        assert [(e["name"], e["type"], e["size"]) for e in listing["entries"]] == [
            ("hello.txt", "FILE", 2)
        ]
        keys = Keys(app)
        keys.focus()
        # Focus order: Up, New folder, hello.txt, Delete, editor, Save.
        keys.press(TAB, 3)
        keys.press(RETURN)
        req, reply = rpc_log.wait_call("read_text", 15, "open hello.txt (Tab x3, Return)")
        assert req["params"] == {"path": "hello.txt"} and ok(reply) == "hi"
        keys.press(TAB, 2)  # Delete, editor
        keys.type("a")
        keys.press(TAB)  # Save (enabled once a file is open)
        keys.press(RETURN)
        req, reply = rpc_log.wait_call("write_text", 15, "Save (write_text)")
        assert req["params"]["path"] == "hello.txt"
        assert req["params"]["text"] in ("ahi", "hia"), req["params"]
        assert ok(reply) is None
        assert (root / "hello.txt").read_text() == req["params"]["text"]
        # Save re-lists; focus stays on Save. Back to "New folder": editor,
        # Delete, hello.txt, New folder.
        rpc_log.wait_call("list_dir", 15, "re-list after save", skip=1)
        keys.shift_tab(4)
        keys.press(RETURN)
        time.sleep(1.0)  # the page's prompt() opens
        keys.type("new")
        keys.press(RETURN)
        req, reply = rpc_log.wait_call("make_dir", 15, "New folder via prompt()")
        assert req["params"] == {"path": "new"} and ok(reply) is None
        assert (root / "new").is_dir()
        # Re-listed: new (dir first), Delete, hello.txt, Delete. From New folder
        # (focus returns there after the dialog) Tab x2 is new's Delete.
        rpc_log.wait_call("list_dir", 15, "re-list after make_dir", skip=2)
        time.sleep(0.5)  # the page renders the list, then focuses New folder
        keys.press(TAB, 2)
        # Return on Delete opens the page's confirm(); Return again accepts it.
        # On a slow host the second Return can arrive before the dialog is up
        # (it then re-opens it), so keep pressing until the call arrives.
        keys.press(RETURN)
        for _ in range(6):
            time.sleep(1.0)
            if rpc_log.requests("delete"):
                break
            keys.press(RETURN)
        req, reply = rpc_log.wait_call("delete", 15, "Delete via confirm()")
        assert req["params"] == {"path": "new"} and ok(reply) is None
        assert not (root / "new").exists()
        assert (root / "hello.txt").exists() and outside.read_text() == "untouched"
    finally:
        assert app.shutdown() == 143


# -------------------------------------------------------------- multi_window
async def test_multi_window_example(sandbox_environ: None, rpc_log: RpcLog) -> None:
    mod = load(EXAMPLES / "multi_window" / "app.py", "example_multi_window")
    cwd = os.getcwd()
    os.chdir(EXAMPLES / "multi_window")  # spec example 2 uses a cwd-relative path
    try:
        await mod.spec_example()
        app = mod.AsyncApplication(
            resources="./frontend/dist",
            title="Main window",
            native_allow_list=mod.NATIVE_ALLOW_LIST,
        )
        mod.register(app)
        async with app:
            settings = await app.windows.create(url="/settings.html", title="Settings")
            for wid in (app.extension_id, settings.id):
                await await_until(
                    lambda w=wid: rpc_log.answered("get_settings", w), 20, f"get_settings {wid}"
                )
                (req,) = rpc_log.answered("get_settings", wid)
                reply = rpc_log.terminal(req["id"])
                assert reply is not None
                assert ok(reply) == {"theme": "light", "window": wid}
            assert await settings.window.get_title() == "Settings"
            # Pick "Dark" in the settings window: Tab to the checked radio, Right.
            await settings.focus()
            await asyncio.sleep(0.5)
            await app.computer.send_key(TAB, "press")
            await asyncio.sleep(0.2)
            await app.computer.send_key(RIGHT, "press")
            await await_until(lambda: rpc_log.answered("set_theme"), 15, "set_theme from page")
            (req,) = rpc_log.answered("set_theme")
            assert req["window"] == settings.id and req["params"] == {"theme": "dark"}
            reply = rpc_log.terminal(req["id"])
            assert reply is not None and ok(reply) is None
            assert mod.SETTINGS["theme"] == "dark"
            notified = {
                m["window"]
                for m in rpc_log.outgoing
                if m["kind"] == "notify"
                and m["method"] == "theme_changed"
                and m["params"] == {"theme": "dark"}
            }
            assert notified == {app.extension_id, settings.id}, "every page was told"
            await settings.close()
            assert await app.window.get_title() == "Main window"
    finally:
        os.chdir(cwd)


# --------------------------------------------------------------------- react
def test_react_main_as_written(
    sandbox_environ: None, rpc_log: RpcLog, monkeypatch: pytest.MonkeyPatch
) -> None:
    """examples/react/app.py main() itself (Application(resources=DIST)), run
    on a thread; the page's on-load ``memory`` call must succeed."""
    mod = load(EXAMPLES / "react" / "app.py", "example_react_main")
    if not (mod.DIST / "index.html").exists():
        pytest.skip("examples/react/frontend/dist not built (npm ci && npm run build)")
    made: list[Application] = []

    class Recording(Application):
        def __init__(self, *args: Any, **kwargs: Any) -> None:
            super().__init__(*args, **kwargs)
            made.append(self)

    monkeypatch.setattr(mod, "Application", Recording)
    errors: list[BaseException] = []

    def target() -> None:
        try:
            mod.main()
        except BaseException as e:
            errors.append(e)

    th = threading.Thread(target=target, name="react-main", daemon=True)
    th.start()
    try:
        wait_until(
            lambda: errors or (made and made[0].async_app.state is AppState.RUNNING),
            60,
            "main() started the app",
        )
        assert not errors, errors
        app = made[0]
        assert app.async_app.resources is not None
        assert app.async_app.resources.resolve() == mod.DIST.resolve()
        assert app.window.get_title() == "React + Python"
        _, reply = rpc_log.wait_call("memory", 30, "the page's memory call")
        mem = ok(reply)
        assert mem["total"] == app.computer.get_memory_info()["physical"]["total"] > 0
    finally:
        if made:
            made[0].request_stop()
        th.join(60)
    assert not th.is_alive(), "main() returned after the app stopped"
    assert not errors, errors
    assert made[0].exit_code == 143


# ------------------------------------------------------------ extension_mode
SITECUSTOMIZE = '''
"""Test-only observation hook: log the RPC messages of this process."""
import json, os, time
_log = os.environ.get("NEU_TEST_RPC_LOG")
if _log:
    from neutralino import rpc as _rpc
    _enqueue = _rpc.RpcEndpoint._enqueue
    _on_event = _rpc.RpcEndpoint._on_event

    def _write(entry):
        with open(_log, "a") as f:
            f.write(json.dumps(entry) + "\\n")

    def enqueue(self, peer, kind, rid, fields, **kw):
        _write({"dir": "out", "kind": kind, "id": rid, **fields})
        return _enqueue(self, peer, kind, rid, fields, **kw)

    async def on_event(self, ev):
        if isinstance(ev.data, dict):
            _write({"dir": "in", **ev.data})
        await _on_event(self, ev)

    _rpc.RpcEndpoint._enqueue = enqueue
    _rpc.RpcEndpoint._on_event = on_event
'''


def _procs_with(marker: str, home: Path) -> list[int]:
    """Our processes (sandbox HOME) whose command line contains ``marker``."""
    out = []
    for d in Path("/proc").iterdir():
        if not d.name.isdigit():
            continue
        try:
            cmd = (d / "cmdline").read_bytes().replace(b"\0", b" ").decode(errors="replace")
            env = (d / "environ").read_bytes().split(b"\0")
        except OSError:
            continue
        if marker in cmd and f"HOME={home}".encode() in env:
            out.append(int(d.name))
    return out


def _stop_group(proc: subprocess.Popen[bytes]) -> None:
    with contextlib.suppress(ProcessLookupError):
        os.killpg(proc.pid, signal.SIGTERM)
    try:
        proc.wait(10)
    except subprocess.TimeoutExpired:
        with contextlib.suppress(ProcessLookupError):
            os.killpg(proc.pid, signal.SIGKILL)
        proc.wait(10)


def test_extension_mode_readme_command_as_written(
    sandbox: native.Sandbox, runtime_bin: Path, tmp_path: Path
) -> None:
    """examples/extension_mode/README.md, from the repo root, config unmodified:

        uv run sh -c '"$(neutralino runtime path)" --path=examples/extension_mode --res-mode=directory'

    ``uv run`` only puts the project's virtualenv first on PATH here (running
    uv itself could re-sync the shared environment); ``neutralino runtime
    path`` resolves the pinned binary through the documented
    NEUTRALINO_RUNTIME override instead of a user-cache install. The backend's
    RPC traffic is observed through a sitecustomize hook on PYTHONPATH.
    """
    readme = (EXAMPLES / "extension_mode" / "README.md").read_text()
    inner = '"$(neutralino runtime path)" --path=examples/extension_mode --res-mode=directory'
    assert f"uv run sh -c '{inner}'" in readme, "README command changed; update this test"
    example = EXAMPLES / "extension_mode"
    before = sorted(str(p.relative_to(example)) for p in example.rglob("*"))
    hook = tmp_path / "hook"
    hook.mkdir()
    (hook / "sitecustomize.py").write_text(SITECUSTOMIZE)
    log = tmp_path / "rpc.jsonl"
    venv_bin = str(Path(sys.executable).parent)
    assert shutil.which("neutralino", path=venv_bin), "neutralino CLI not in the venv"
    env = sandbox.env(
        {
            "PATH": f"{venv_bin}:{sandbox.env()['PATH']}",
            "NEUTRALINO_RUNTIME": str(runtime_bin),
            "PYTHONPATH": str(hook),
            "NEU_TEST_RPC_LOG": str(log),
        }
    )
    proc = subprocess.Popen(
        ["sh", "-c", inner],
        cwd=REPO,
        env=env,
        stdin=subprocess.DEVNULL,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
        start_new_session=True,
        preexec_fn=native.child_preexec(),
    )
    backend = "examples/extension_mode/backend/main.py"
    try:

        def entries() -> list[dict[str, Any]]:
            if not log.exists():
                return []
            return [json.loads(line) for line in log.read_text().splitlines() if line]

        def answered() -> tuple[dict[str, Any], dict[str, Any]] | None:
            got = entries()
            for req in got:
                if req["dir"] == "in" and req.get("method") == "calculate":
                    for m in got:
                        if m["dir"] == "out" and m["id"] == req["id"] and m["kind"] != "progress":
                            return req, m
            return None

        wait_until(lambda: answered() or proc.poll() is not None, 60, "calculate answered")
        assert proc.poll() is None, f"runtime exited with {proc.returncode}"
        assert _procs_with(backend, sandbox.home), "the runtime started the Python backend"
        found = answered()
        assert found is not None
        req, reply = found
        assert req["params"] == {"a": 2, "b": 40}
        assert reply["kind"] == "result" and reply["value"] == 42, reply
    finally:
        _stop_group(proc)
        # The backend exits when the runtime closes its connection.
        with contextlib.suppress(AssertionError):
            wait_until(lambda: not _procs_with(backend, sandbox.home), 10)
        leftover = _procs_with(backend, sandbox.home)
        for pid in leftover:
            with contextlib.suppress(ProcessLookupError):
                os.kill(pid, signal.SIGKILL)
        created = sorted(set(str(p.relative_to(example)) for p in example.rglob("*")) - set(before))
        for rel in reversed(created):  # only what this run added to the example
            target = example / rel
            if target.is_dir() and not target.is_symlink():
                shutil.rmtree(target, ignore_errors=True)
            else:
                target.unlink(missing_ok=True)
    assert leftover == [], "the backend did not exit with the runtime"
    assert created == [], f"running the example wrote into the repo: {created}"


async def test_extension_mode_example(
    sandbox: native.Sandbox, runtime_bin: Path, tmp_path: Path
) -> None:
    """A copy with an observer extension: the backend is connected and the
    page's result event arrives."""
    example = tmp_path / "extension_mode"
    shutil.copytree(EXAMPLES / "extension_mode", example)
    cfg = json.loads((example / "neutralino.config.json").read_text())
    cfg["extensions"].append({"id": native.EXT_ID})  # test observer only
    cfg["exportAuthInfo"] = True
    (example / "neutralino.config.json").write_text(json.dumps(cfg))
    venv_bin = str(Path(sys.executable).parent)
    env = sandbox.env({"PATH": f"{venv_bin}:{sandbox.env()['PATH']}"})
    (example / ".tmp").mkdir(mode=0o700)
    proc = subprocess.Popen(
        [str(runtime_bin), f"--path={example}", "--res-mode=directory"],
        env=env,
        stdin=subprocess.DEVNULL,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
        start_new_session=True,
        preexec_fn=native.child_preexec(),
    )
    try:
        auth = example / ".tmp" / "auth_info.json"
        for _ in range(200):
            if auth.exists() and auth.stat().st_size:
                break
            await asyncio.sleep(0.05)
        client = await AsyncClient.from_auth_file(auth, native.EXT_ID)
        try:
            ev = await client.events.wait_for("calculated", timeout=30)
            assert ev.data == 42
            stats = await client.extensions.get_stats()
            assert "org.example.backend" in stats["connected"]
        finally:
            await client.close()
    finally:
        await asyncio.to_thread(_stop_group, proc)
        backend = f"{example}/backend/main.py"
        for _ in range(100):
            if not _procs_with(backend, sandbox.home):
                break
            await asyncio.sleep(0.05)
        for pid in _procs_with(backend, sandbox.home):
            with contextlib.suppress(ProcessLookupError):
                os.kill(pid, signal.SIGKILL)


def test_portable_build_example(sandbox_environ: None) -> None:
    out = subprocess.run(
        [sys.executable, str(EXAMPLES / "portable" / "build_and_check.py")],
        capture_output=True,
        text=True,
        timeout=120,
        check=False,
    )
    assert out.returncode == 0, out.stdout + out.stderr
    assert "checksums OK" in out.stdout
