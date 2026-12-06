"""F09-02: the Designer, Terminal and streaming/LogViewer flows on a private,
headless KDE Wayland compositor (opt-in, ``tools/wayland_gate.sh``).

The script starts ``kwin_wayland --virtual`` with its own socket in a private
XDG_RUNTIME_DIR and D-Bus session bus, then runs these tests inside it with
NEUTRALINO_TEST_WAYLAND_PRIVATE=1. Here every window gets that socket
(``GDK_BACKEND=wayland``, no DISPLAY): the module's ``sandbox`` fixture replaces
the X11 environment of the shared native harness for every test below, so the
reused tests run unchanged, only on Wayland. Without the variable the module is
skipped: it never connects to a desktop session.

Input: a headless compositor has no input device and the only injection tool on
a desktop (uinput) would reach the real session, so input is dispatched in the
page to the page's own handlers (``tests/perf/perf_probe.mjs``): a canvas
pointer press, a Ctrl+D key, a button click, text into xterm's input handler.
Real XTEST input runs in the same flows on Xvfb (tests/ui). No screenshots:
the virtual output has no capture client here.
"""

from __future__ import annotations

import hashlib
import json
import os
import sys
import time
from collections.abc import Awaitable
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import pytest

import tests.ui.test_designer_native as tdn
import tests.ui.test_terminal_native as ttn
from neutralino import ui
from neutralino.process import TerminalSession
from tests.perf.support import PROBE, perf_designer
from tests.support import native
from tests.ui.support import DRIVER, drive, until, wait_driver

# The streaming and terminal flows that need no X11 input, reused as they are.
from tests.ui.test_streaming_native import (
    test_hostile_model_text_is_sanitized_during_and_after_the_stream as test_wl_hostile_model_text_is_sanitized,
)
from tests.ui.test_streaming_native import (
    test_logviewer_scroll_while_an_answer_arrives_stays_where_the_user_put_it as test_wl_logviewer_scroll_while_streaming,
)
from tests.ui.test_streaming_native import (
    test_reload_mid_stream_shows_the_whole_text_once as test_wl_reload_mid_stream_shows_the_whole_text_once,
)
from tests.ui.test_streaming_native import (
    test_text_one_megabyte_multibyte_page_hash_equals_python as test_wl_text_one_megabyte_page_hash,
)
from tests.ui.test_streaming_native import (
    test_three_concurrent_markdown_streams_each_complete_and_in_order as test_wl_three_concurrent_markdown_streams,
)
from tests.ui.test_terminal_native import (
    test_reload_mid_output_replays_without_loss_or_duplicates as test_wl_terminal_reload_replays_without_loss,
)

PRIVATE = os.environ.get("NEUTRALINO_TEST_WAYLAND_PRIVATE") == "1"
pytestmark = [
    pytest.mark.native,
    pytest.mark.e2e,
    pytest.mark.wayland,
    pytest.mark.skipif(
        not PRIVATE, reason="private Wayland flows run under tools/wayland_gate.sh only"
    ),
]
REUSED = (
    test_wl_hostile_model_text_is_sanitized,
    test_wl_logviewer_scroll_while_streaming,
    test_wl_reload_mid_stream_shows_the_whole_text_once,
    test_wl_text_one_megabyte_page_hash,
    test_wl_three_concurrent_markdown_streams,
    test_wl_terminal_reload_replays_without_loss,
)
BUTTON1 = '[data-testid="canvas"] [data-ui-id="button1"]'
X11_TOPLEVEL = tdn.toplevel  # the real lookup, before perf_designer patches it


def private_socket() -> str:
    """The compositor socket as an absolute path (the test children get their
    own XDG_RUNTIME_DIR); refuses anything but the script's private directory."""
    run = Path(os.environ["XDG_RUNTIME_DIR"])
    sock = run / os.environ["WAYLAND_DISPLAY"]
    assert (run / ".neutralino-wayland-gate").is_file(), f"{run} is not the gate's directory"
    assert sock.is_socket(), sock
    return str(sock)


@dataclass
class WaylandSandbox(native.Sandbox):
    socket: str = ""

    def env(self, extra: dict[str, str] | None = None) -> dict[str, str]:
        env = super().env()
        env.pop("DISPLAY", None)  # GTK can only reach the Wayland socket
        env["GDK_BACKEND"] = "wayland"
        env["WAYLAND_DISPLAY"] = self.socket
        if extra:
            env.update(extra)
        return env


@pytest.fixture(scope="session")
def sandbox(sandbox: native.Sandbox) -> native.Sandbox:
    if not PRIVATE:
        return sandbox
    return WaylandSandbox(
        sandbox.display, sandbox.home, sandbox.stub_dir, sandbox.stub_log, socket=private_socket()
    )


def runtime_env(pid: int) -> dict[str, str]:
    raw = Path(f"/proc/{pid}/environ").read_bytes().split(b"\0")
    return dict(e.decode("utf-8", "replace").split("=", 1) for e in raw if b"=" in e)


def assert_on_wayland(sandbox: native.Sandbox, pid: int | None, title: str) -> None:
    """The window process talks to the private socket and has no X display;
    the private Xvfb of the harness has no window of that title."""
    assert isinstance(sandbox, WaylandSandbox)
    assert pid is not None
    env = runtime_env(pid)
    assert env.get("GDK_BACKEND") == "wayland" and "DISPLAY" not in env, env
    assert env.get("WAYLAND_DISPLAY") == sandbox.socket
    assert X11_TOPLEVEL(sandbox.display, title) is None


async def equals(v: Awaitable[Any], want: Any) -> bool:
    return await v == want


def record(tmp_path: Path, name: str, values: dict[str, Any]) -> None:
    print(json.dumps({name: values}, indent=1))
    evidence = os.environ.get("NEUTRALINO_WAYLAND_EVIDENCE")
    path = Path(evidence) / "wayland-flows.json" if evidence else tmp_path / "wayland-flows.json"
    data: dict[str, Any] = json.loads(path.read_text("utf-8")) if path.exists() else {}
    data[name] = values
    path.write_text(json.dumps(data, indent=1) + "\n", "utf-8")


# ------------------------------------------------------------------ Designer
async def test_wl_designer_open_select_duplicate_undo_save(
    sandbox: native.Sandbox, runtime_bin: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    project = tdn.seed_project(tmp_path / "proj")
    t0 = time.monotonic()
    async with perf_designer(
        sandbox, runtime_bin, project, tmp_path, monkeypatch, wayland=True
    ) as (d, p):
        open_s = time.monotonic() - t0
        proc = d.app.process
        assert_on_wayland(sandbox, proc.pid if proc else None, tdn.TITLE)
        st = await d.state()
        assert sorted(await d.op("canvasIds")) == sorted(tdn.design_ids(tdn.page_root(st["doc"])))
        vp = await d.op("viewport")
        assert vp["w"] > 600 and vp["h"] > 400, vp  # the window was mapped and sized

        # select: a pointer press on the canvas node; no Python call
        n = len(d.calls)
        assert await p.op("pointer", selector=BUTTON1)
        await tdn.until(lambda: equals(d.attr("inspector", "data-node"), "button1"), 10, "button1")
        assert (await d.state())["selected"] == "button1"
        await d.quiet()
        assert d.calls[n:] == []

        # Ctrl+D duplicates, Ctrl+Z undoes, Ctrl+D again: three Python edits
        # (the shortcuts are ignored while a text field has the focus; the undo
        # leaves no selection, so button1 is pressed again before each Ctrl+D)
        for key in ("d", "z", "d"):
            if key == "d":
                assert await p.op("pointer", selector=BUTTON1)
                await tdn.until(
                    lambda: equals(d.attr("inspector", "data-node"), "button1"), 10, "b1"
                )
            assert await p.op("blur")
            rev = (await d.state())["revision"]
            assert await p.op("key", key=key, ctrl=True)

            async def moved(rev: int = rev) -> bool:
                st = await d.state()
                return st["revision"] != rev and st["pending"] == 0

            await tdn.until(moved, 15, f"Ctrl+{key.upper()} confirmed")
        st = await d.idle()
        ids = tdn.design_ids(tdn.page_root(st["doc"]))
        assert len(ids) == 5 and st["dirty"] is True, ids
        copy = next(i for i in ids if i not in {"root", "title1", "button1", "textinput1"})
        assert copy in await d.op("canvasIds")

        # save: the button; the file on disk has the copy
        n = len(d.calls)
        assert await p.op("click", selector='[data-testid="btn-save"]')
        await tdn.until(lambda: equals(d.attr("status-dirty", "data-dirty"), "false"), 15, "saved")
        await d.quiet()
        assert [c.name for c in d.calls[n:]] == ["designer_save"]
        assert tdn.design_ids(tdn.page_root(tdn.disk_doc(project))) == ids
        assert await d.op("errors") == []
    record(
        tmp_path,
        "designer",
        {"open_s": round(open_s, 2), "nodes_after": len(ids), "viewport": vp, "saved": True},
    )


# ------------------------------------------------------------------ Terminal
async def test_wl_terminal_bash_typing_resize_ctrl_c_and_two_mib_hash(
    sandbox: native.Sandbox, runtime_bin: Path, tmp_path: Path
) -> None:
    title = "wl terminal"
    holder: dict[str, ui.Terminal] = {}
    sizes: list[tuple[int, int]] = []

    def build() -> None:
        holder["t"] = ui.Terminal(
            height=300, on_resize=lambda e: sizes.append((e.payload["cols"], e.payload["rows"]))
        )
        holder["flood"] = ui.Terminal(height=200)

    async def typed(data: str) -> None:
        assert await drive(s, "perf_termInput", id=t.id, data=data)

    app = ui.AsyncApplication(
        title=title,
        width=900,
        height=620,
        runtime=runtime_bin,
        env=sandbox.env(),
        asset_roots=[DRIVER.parent, PROBE.parent],
    )
    for module in (DRIVER, ttn.PROBES, PROBE):  # as ttn.terminal_app, plus the input probe
        app.add_js_module(module)
    app.page("/")(build)
    await app.start()
    try:
        w = await app.wait_for_window()
        await wait_driver(w.session)
        await w.session.drain()
        proc = app.native.process
        assert_on_wayland(sandbox, proc.pid if proc else None, title)
        s, t, flood = w.session, holder["t"], holder["flood"]
        await ttn.mounted(s, t, flood)
        await until(lambda: sizes, timeout=10)
        session = TerminalSession(
            ["bash", "--norc", "--noprofile", "-i"], cwd=tmp_path, env=ttn.shell_env(tmp_path)
        )
        session.start()
        t.attach_session(session)
        await ttn.wait_rows(s, t, lambda r: any(x.startswith("$") for x in r))

        await typed("echo hi-$((6*7))\r")
        await ttn.wait_rows(s, t, lambda r: "hi-42" in r)
        # a taller element: more rows, the PTY follows
        cols, nrows = sizes[-1]
        t.update(height=420)
        await until(lambda: sizes[-1][1] > nrows, timeout=10)
        cols2, nrows2 = sizes[-1]
        assert cols2 == cols
        await typed("stty size\r")
        await ttn.wait_rows(s, t, lambda r: f"{nrows2} {cols2}" in r)
        # Ctrl+C interrupts a foreground sleep
        await typed("sleep 30\r")
        assert session.pid is not None
        pid = session.pid
        await until(lambda: any(c == "sleep" for _, c in ttn.children(pid)), timeout=10)
        await typed("\x03")
        await until(lambda: not any(c == "sleep" for _, c in ttn.children(pid)), timeout=5)
        await typed("echo back-$((1+1))\r")
        await ttn.wait_rows(s, t, lambda r: "back-2" in r)

        # 2 MiB to the second terminal: the page hashes exactly what Python wrote
        data = ttn.printable_lines(2 * ttn.MIB, 72, seed=20261206)
        t0 = time.monotonic()
        for i in range(0, len(data), 256 * 1024):
            await flood.write_async(data[i : i + 256 * 1024])
        await until(lambda: ttn.acked(flood) == len(data), timeout=60)
        flood_s = time.monotonic() - t0
        page = await drive(s, "term_tapDigest", id=flood.id, _timeout=60)
        assert page == {"bytes": len(data), "sha256": hashlib.sha256(data).hexdigest()}
        st = await drive(s, "state")
        assert st["errors"] == [], st["errors"]
    finally:
        await app.shutdown()
    record(
        tmp_path,
        "terminal",
        {
            "size_after_resize": [cols2, nrows2],
            "flood_bytes": len(data),
            "flood_s": round(flood_s, 2),
            "python": sys.version.split()[0],
        },
    )


def test_reused_flows_are_the_tests_of_tests_ui() -> None:
    """The reused flows are the functions of tests/ui (no copy that could drift)."""
    for fn in REUSED:
        assert fn.__module__.startswith("tests.ui.test_"), fn
