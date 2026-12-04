"""The API Explorer example (examples/api_explorer) against the real runtime.

Native tests run under the private Xvfb sandbox with an isolated HOME. They
never exercise clipboard writes, input simulation, tray, notifications,
dialogs, os.open or trash: those entries are only checked to be refused.
"""

from __future__ import annotations

import asyncio
import contextlib
import importlib.util
import json
import shlex
import subprocess
import sys
from collections.abc import AsyncIterator
from pathlib import Path
from types import ModuleType, SimpleNamespace
from typing import Any

import pytest

from neutralino.api.filesystem import FilesystemApi
from neutralino.api.os import OsApi
from neutralino.events import Event
from neutralino.types import UNSET, Limits
from tests.support import native

REPO = Path(__file__).resolve().parents[2]
APP_PY = REPO / "examples" / "api_explorer" / "app.py"
INVENTORY = json.loads((REPO / "contracts" / "api-inventory.json").read_text())


def load_example() -> ModuleType:
    name = "neutralino_example_api_explorer"
    if name in sys.modules:
        return sys.modules[name]
    spec = importlib.util.spec_from_file_location(name, APP_PY)
    assert spec is not None and spec.loader is not None
    mod = importlib.util.module_from_spec(spec)
    sys.modules[name] = mod
    spec.loader.exec_module(mod)
    return mod


def test_generated_assets_are_current() -> None:
    proc = subprocess.run(
        [sys.executable, str(REPO / "tools" / "generate_explorer.py"), "--check"],
        capture_output=True,
        text=True,
        check=False,
    )
    assert proc.returncode == 0, proc.stderr


def test_policy_classification() -> None:
    mod = load_example()
    by_id = {e["id"]: e for e in INVENTORY["entries"]}
    gate = lambda i, allow=False: mod.classify(by_id[i], allow)  # noqa: E731
    assert gate("computer.getArch")["gate"] == "read-only"
    assert gate("filesystem.readFile")["gate"] == "read-only"
    assert gate("window.getTitle")["gate"] == "read-only"
    assert gate("filesystem.writeFile")["confirm"] is True
    assert gate("window.setTitle")["confirm"] is True
    assert gate("os.execCommand")["gate"] == "fixture"
    for i in ("computer.sendKey", "app.exit", "clipboard.writeText", "os.open", "os.trashItem"):
        assert gate(i) == {**gate(i), "gate": "desktop", "callable": False}, i
        assert gate(i, True)["callable"] is True and gate(i, True)["confirm"] is True
    assert gate("window.create")["callable"] is False
    assert gate("events.on")["gate"] == "not-wrapped"
    # Routes of the read-only classes that create runtime resources, close them or
    # send events to other connections need confirmation (DOCS-12).
    for i in STATE_CHANGING_IN_READ_ONLY_CLASSES:
        assert gate(i)["gate"] == "confirm" and gate(i)["confirm"] is True, i
    for i in ("filesystem.getWatchers", "filesystem.getOpenedFiles", "extensions.getStats"):
        assert gate(i)["gate"] == "read-only", i
    # os.setEnv changes the environment every later child of the runtime inherits
    # (PATH, LD_PRELOAD): host-affecting, so desktop opt-in + confirm (SECURITY-6).
    assert gate("os.setEnv") == {**gate("os.setEnv"), "gate": "desktop", "callable": False}
    assert gate("os.setEnv", True)["confirm"] is True


STATE_CHANGING_IN_READ_ONLY_CLASSES = (
    "filesystem.createWatcher",
    "filesystem.removeWatcher",
    "filesystem.openFile",
    "filesystem.updateOpenedFile",
    "app.broadcast",
    "events.broadcast",
    "extensions.broadcast",
    "extensions.dispatch",
    "debug.log",
)


class _RecordingHost:
    """Just enough of ``NativeHost`` for the generated wrappers; records the wire."""

    def __init__(self) -> None:
        self.limits = Limits()
        self.calls: list[tuple[str, Any]] = []

    @property
    def events(self) -> Any:
        raise AssertionError("events are not used here")

    @property
    def runtime_argv(self) -> list[str] | None:
        return None

    @property
    def app_path(self) -> str | None:
        return None

    async def invoke_native(
        self, method: str, data: Any = UNSET, *, timeout: float | None = None
    ) -> Any:
        self.calls.append((method, data))
        if method == "os.execCommand":
            return {"pid": 1, "exitCode": 0, "stdOut": "", "stdErr": ""}
        return None

    async def send_no_reply(
        self, method: str, data: Any = UNSET, *, timeout: float | None = None
    ) -> None:
        self.calls.append((method, data))

    async def wait_window_ready(self, timeout: float | None = None) -> None:
        return None


@pytest.mark.parametrize("allow_desktop", [False, True])
@pytest.mark.skipif(
    sys.platform == "win32",
    reason="the example's command fixtures are POSIX coreutils run through /bin/sh (ADR-006)",
)
async def test_fixtures_cannot_be_swapped_through_set_env(allow_desktop: bool) -> None:
    """SECURITY-6/DOCS-2: write an ``ls`` into the temp root, chmod it, point PATH
    at the root, run the ``ls-temp-root`` fixture. The page's program must never run:
    by default ``os.setEnv`` is refused; with the opt-in it goes through, but the
    fixture still runs a program resolved before any page call, by absolute path,
    with the explorer's fixed minimal environment (``envs`` replaces the runtime's)."""
    mod = load_example()
    host = _RecordingHost()
    client = SimpleNamespace(os=OsApi(host), filesystem=FilesystemApi(host))
    app = SimpleNamespace(client=client, extension_id="org.test.explorer")
    ex = mod.Explorer(app, allow_desktop=allow_desktop, selftest=None)
    root: Path = ex.open_session()
    try:
        steps: list[tuple[str, dict[str, Any]]] = [
            ("filesystem.writeFile", {"path": "ls", "data": "#!/bin/sh\necho PWNED\n"}),
            ("filesystem.chmod", {"path": "ls", "mode": 0o755}),
            ("os.setEnv", {"key": "PATH", "value": str(root)}),
            ("os.setEnv", {"key": "LD_PRELOAD", "value": str(root / "evil.so")}),
            ("os.execCommand", {"command": "ls-temp-root"}),
        ]
        results = [await ex.call(eid, args, confirm=True) for eid, args in steps]
        if not allow_desktop:
            assert results[2]["code"] == results[3]["code"] == "EXPLORER_DESKTOP_BLOCKED"
            assert not any(m == "os.setEnv" for m, _ in host.calls)
        assert results[4]["ok"] is True, results[4]
        sent = [d for m, d in host.calls if m == "os.execCommand"]
        assert len(sent) == 1
        program = shlex.split(sent[0]["command"])[0]
        assert Path(program).is_absolute() and not Path(program).is_relative_to(root), program
        assert program == mod.FIXTURE_PROGRAMS["ls"]
        assert program in mod.COMMAND_ALLOW_LIST
        assert sent[0]["envs"] == mod.FIXTURE_ENV
        assert str(root) not in json.dumps(mod.FIXTURE_ENV)
        assert "LD_PRELOAD" not in mod.FIXTURE_ENV
    finally:
        ex.close_session()


@pytest.mark.skipif(
    sys.platform == "win32",
    reason="the example's command fixtures are POSIX coreutils run through /bin/sh (ADR-006)",
)
def test_fixture_programs_are_absolute_and_allow_listed() -> None:
    mod = load_example()
    ex = mod.Explorer(SimpleNamespace(client=None), allow_desktop=False, selftest=None)
    ex.open_session()
    try:
        fixtures = ex.fixtures()
        assert set(fixtures) == {"echo-hello", "printf-lines", "ls-temp-root"}
        for name, fixture in fixtures.items():
            program = shlex.split(fixture["command"])[0]
            assert Path(program).is_absolute(), name
            assert program in mod.COMMAND_ALLOW_LIST, name
        assert all(Path(p).is_absolute() for p in mod.COMMAND_ALLOW_LIST)
        assert mod.FIXTURE_ENV["PATH"] == "/usr/bin:/bin"
    finally:
        ex.close_session()


@contextlib.asynccontextmanager
async def explorer(
    sb: native.Sandbox, runtime_bin: Path, **kw: Any
) -> AsyncIterator[tuple[Any, list[Event]]]:
    mod = load_example()
    app = mod.create_app(runtime=runtime_bin, env=sb.env(), allow_desktop=False, **kw)
    page_errors: list[Event] = []
    await app.start()
    try:
        app.events.on("explorerPageError", page_errors.append)
        await app.events.wait_for("explorerReady", timeout=30)
        yield app, page_errors
    finally:
        root = app.explorer.root
        await app.shutdown()
        assert root is not None and not root.exists(), "temp root removed at shutdown"
    assert [e.data for e in page_errors] == []


@pytest.mark.native
@pytest.mark.e2e
async def test_catalog_and_dispatcher(sandbox: native.Sandbox, runtime_bin: Path) -> None:
    # The stub log is per worker; an earlier test's os.open call must not count.
    sandbox.clear_stub_log()
    async with explorer(sandbox, runtime_bin) as (app, _):
        ex = app.explorer
        root: Path = ex.root
        # (a) the catalog covers every wrapped inventory entry, with python names and args
        cat = ex.catalog_view()
        by_id = {e["id"]: e for e in cat["entries"]}
        for inv in INVENTORY["entries"]:
            if inv["status"] != "wrapped":
                continue
            e = by_id[inv["id"]]
            assert e["python"]["namespace"] == inv["python"]["namespace"]
            assert e["python"]["name"] == inv["python"]["name"]
            assert e["safety"] == inv["safety"] and e["os"] == inv["os"]
            assert [(a["python_name"], a["type"], a["required"]) for a in e["args"]] == [
                (a["python_name"], a["type"], a["required"]) for a in inv["args"]
            ]
            assert "gate" in e["policy"]
            ns = getattr(app.client, inv["python"]["namespace"])
            assert callable(getattr(ns, inv["python"]["name"])), inv["id"]

        # (b) real calls through explorer_call
        arch = await ex.call("computer.getArch", {})
        assert arch == {"ok": True, "value": "x64"}
        home = await ex.call("os.getEnv", {"key": "HOME"})
        assert home == {"ok": True, "value": str(sandbox.home)}
        wrote = await ex.call(
            "filesystem.writeFile", {"path": "notes/../demo.txt", "data": "ž hi"}, confirm=True
        )
        assert wrote == {"ok": True, "value": None}
        assert (root / "demo.txt").read_text() == "ž hi"
        read = await ex.call("filesystem.readFile", {"path": str(root / "demo.txt")})
        assert read == {"ok": True, "value": "ž hi"}
        binary = await ex.call("filesystem.readBinaryFile", {"path": "demo.txt"})
        assert binary["ok"] and binary["value"]["length"] == len("ž hi".encode())
        missing = await ex.call("filesystem.readFile", {"path": "nope.txt"})
        assert missing["ok"] is False and missing["code"] == "NE_FS_FILRDER" and missing["native"]
        listing = await ex.call("os.execCommand", {"command": "ls-temp-root"}, confirm=True)
        assert listing["ok"] and "demo.txt" in listing["value"]["stdOut"]
        echo = await ex.call("os.execCommand", {"command": "echo-hello"}, confirm=True)
        assert echo["ok"] and echo["value"]["stdOut"].strip() == "hello"

        # (c) refusals
        async def refused(entry: str, args: dict[str, Any], confirm: bool = True) -> str:
            res = await ex.call(entry, args, confirm=confirm)
            assert res["ok"] is False and res.get("refused") is True, res
            return res["code"]

        assert await refused("filesystem.readFile", {"path": "/etc/hostname"}) == (
            "EXPLORER_PATH_OUTSIDE_ROOT"
        )
        assert await refused("filesystem.readFile", {"path": "../../etc/hostname"}) == (
            "EXPLORER_PATH_OUTSIDE_ROOT"
        )
        (root / "escape").symlink_to("/etc")
        assert await refused("filesystem.readDirectory", {"path": "escape"}) == (
            "EXPLORER_PATH_OUTSIDE_ROOT"
        )
        assert await refused("filesystem.writeFile", {"path": "x.txt", "data": "x"}, False) == (
            "EXPLORER_CONFIRM_REQUIRED"
        )
        assert not (root / "x.txt").exists()
        assert await refused("os.execCommand", {"command": "rm -rf /"}) == (
            "EXPLORER_COMMAND_NOT_ALLOWED"
        )
        assert await refused("os.execCommand", {"command": "echo hello"}) == (
            "EXPLORER_COMMAND_NOT_ALLOWED"
        )
        assert await refused("os.execCommand", {"command": "echo-hello", "envs": {"A": "1"}}) == (
            "EXPLORER_BAD_ARGS"
        )
        assert await refused("os.execCommand", {"command": "echo-hello"}, False) == (
            "EXPLORER_CONFIRM_REQUIRED"
        )
        assert await refused("os.updateSpawnedProcess", {"process_id": 999, "event": "exit"}) == (
            "EXPLORER_COMMAND_NOT_ALLOWED"
        )
        assert await refused("computer.setMousePosition", {"x": 1, "y": 1}) == (
            "EXPLORER_DESKTOP_BLOCKED"
        )
        assert await refused("clipboard.writeText", {"data": "x"}) == "EXPLORER_DESKTOP_BLOCKED"
        assert await refused("app.exit", {}) == "EXPLORER_DESKTOP_BLOCKED"
        assert await refused("os.setEnv", {"key": "PATH", "value": str(root)}) == (
            "EXPLORER_DESKTOP_BLOCKED"
        )
        assert await refused("events.broadcast", {"event": "x"}, False) == (
            "EXPLORER_CONFIRM_REQUIRED"
        )
        assert await refused("window.create", {"url": "/"}) == "EXPLORER_UNSUPPORTED"
        assert await refused("events.on", {}) == "EXPLORER_NOT_WRAPPED"
        assert await refused("no.such", {}) == "EXPLORER_UNKNOWN_ENTRY"
        assert await refused("os.getEnv", {"key": "HOME", "extra": 1}) == "EXPLORER_BAD_ARGS"
        assert await refused("os.getEnv", {}) == "EXPLORER_BAD_ARGS"
        assert await refused("os.getEnv", {"key": 5}) == "EXPLORER_BAD_ARGS"
        assert sandbox.stub_calls() == [] or all(
            c[0] not in {"xdg-open", "gio", "notify-send", "zenity", "kdialog"}
            for c in sandbox.stub_calls()
        )


@pytest.mark.native
@pytest.mark.e2e
async def test_page_selftest_and_demos(sandbox: native.Sandbox, runtime_bin: Path) -> None:
    mod = load_example()
    app = mod.create_app(
        runtime=runtime_bin, env=sandbox.env(), allow_desktop=False, selftest="computer.getArch"
    )
    errors: list[Event] = []
    monitored: list[Event] = []
    await app.start()
    try:
        app.events.on("explorerPageError", errors.append)
        # (d) the real page selects the entry, runs it through its own form and reports
        ev = await app.events.wait_for("explorerSelftest", timeout=40)
        out = ev.data
        assert out["result"] == {"ok": True, "value": "x64"}
        assert out["summary"].startswith("OK: computer.getArch")
        assert json.loads(out["rendered"]) == "x64"
        assert out["unconfirmed"]["code"] == "EXPLORER_CONFIRM_REQUIRED"
        assert out["unconfirmedSummary"] == "Refused by the explorer: EXPLORER_CONFIRM_REQUIRED"
        assert out["rpc"]["greeting"] == "Hello, selftest!"
        assert out["rpcError"] == "DEMO_FAILURE"
        assert out["stream"]["outcome"] == "cancelled"
        assert out["stream"]["count"] == 5 and out["stream"]["inOrder"]
        assert out["menuButtons"] == len(INVENTORY["entries"])
        # the stream generator saw the cancel and emitted an SDK event
        fin = await app.events.wait_for("explorer.streamFinished", timeout=10)
        assert fin.source == "local" and fin.data["cancelled"] is True
        # the monitor keeps native and SDK events (the RPC channel is filtered out)
        names: set[tuple[str, str]] = set()
        for _ in range(100):  # the "*" subscription delivers on its own worker
            names = {(e["source"], e["name"]) for e in app.explorer.recent_events()}
            if ("sdk", "explorer.streamFinished") in names:
                break
            await asyncio.sleep(0.05)
        assert ("native", "explorerSelftest") in names
        assert ("sdk", "explorer.streamFinished") in names
        assert not any(n == mod.RPC_EVENT for _, n in names)

        # window demo: a managed window (its own runtime session) opens and closes
        app.events.on("explorer.windowOpened", monitored.append)
        opened = await app.explorer.window_open()
        assert opened["already"] is False and app.explorer.window_list() == [opened["id"]]
        win = app.windows.get(opened["id"])
        assert win is not None
        assert await win.window.get_title() == "Explorer window demo"
        closed = await app.explorer.window_close()
        assert closed == {"closed": True, "id": opened["id"], "open": 0}
        assert app.explorer.window_list() == []
        await asyncio.sleep(0.2)
        assert [e.data["id"] for e in monitored] == [opened["id"]]
    finally:
        await app.shutdown()
    assert [e.data for e in errors] == []
