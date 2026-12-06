"""Managed multi-window sessions and raw window.create (T08, P07)."""

from __future__ import annotations

import asyncio
import os
import signal
import time
from pathlib import Path
from typing import Any

import pytest

from neutralino import AsyncApplication, RpcContext
from tests.support import native
from tests.support.rpc_page import COMPANION

pytestmark = pytest.mark.native

PAGE = """<!doctype html><html><head><meta charset="utf-8"><title>w</title>
<script src="/neutralino.js"></script></head><body>window page
<script type="module">
import { PythonBackend } from '/python-bridge.mjs';
Neutralino.init();
const backend = new PythonBackend(NL_PYTHON_EXTENSION_ID);
backend.register('page.where', () => location.pathname);
document.addEventListener('keydown', (e) =>
  Neutralino.events.broadcast('pageKey', {page: location.pathname, key: e.key}));
backend.ready().then(async () => {
  const who = await backend.invoke('whoami', {page: location.pathname});
  await Neutralino.events.broadcast('pageWho', who);
});
</script></body></html>"""


def frontend(tmp: Path) -> Path:
    fe = tmp / "fe"
    fe.mkdir()
    for name in ("index.html", "settings.html", "help.html"):
        (fe / name).write_text(PAGE)
    (fe / "neutralino.js").write_text(native.client_js_path().read_text())
    (fe / "python-bridge.mjs").write_text(COMPANION.read_text())
    return fe


def alive(pid: int | None) -> bool:
    return pid is not None and Path(f"/proc/{pid}").exists()


@pytest.mark.covers("events.on")
async def test_managed_windows_are_independent(
    sandbox: native.Sandbox, runtime_bin: Path, tmp_path: Path
) -> None:
    app = AsyncApplication(
        frontend(tmp_path),
        title="Main",
        runtime=runtime_bin,
        env=sandbox.env(),
        native_allow_list="*",
    )
    seen: list[tuple[str, str]] = []

    @app.expose()
    def whoami(page: str, ctx: RpcContext) -> dict[str, str]:
        seen.append((ctx.window, page))
        return {"window": ctx.window, "page": page}

    async with app:
        main_who = await app.events.wait_for("pageWho", timeout=20)
        assert main_who.data == {"window": app.extension_id, "page": "/"}
        settings = await app.windows.create("/settings.html", title="Settings", width=400)
        help_win = await app.windows.create("/help.html", title="Help")
        for w, page in ((settings, "/settings.html"), (help_win, "/help.html")):
            ev = await w.events.wait_for("pageWho", timeout=20)
            assert ev.data == {"window": w.id, "page": page}
            assert await w.frontend.invoke("page.where") == page
        assert len({app.extension_id, settings.id, help_win.id}) == 3
        # Titles and focus are per window; calls never cross sessions.
        await settings.set_title("Settings ✓")
        await help_win.set_title("Help ✓")
        await app.window.set_title("Main ✓")
        assert await settings.window.get_title() == "Settings ✓"
        assert await help_win.window.get_title() == "Help ✓"
        assert await app.window.get_title() == "Main ✓"
        await settings.focus()
        await help_win.focus()
        for client, wid in (
            (app.client, app.extension_id),
            (settings.client, settings.id),
            (help_win.client, help_win.id),
        ):
            stats = await client.extensions.get_stats()
            assert stats["connected"] == [wid], "credentials/sessions are not mixed"
        pids = [app.process.pid, settings.process.pid, help_win.process.pid]  # type: ignore[union-attr]
        assert len(set(pids)) == 3 and all(alive(p) for p in pids)
        # Close one window; the others keep working.
        await settings.close()
        assert not alive(pids[1]) and settings.closed and len(app.windows) == 1
        assert await help_win.window.get_title() == "Help ✓"
        assert await app.window.get_title() == "Main ✓"
        # The user closing a window (its runtime exits) only removes that window.
        assert help_win.process.proc is not None
        help_win.process.proc.send_signal(signal.SIGTERM)
        await asyncio.wait_for(help_win.wait_closed(), 10)
        assert len(app.windows) == 0
        assert await app.window.get_title() == "Main ✓"
        last = await app.windows.create("/help.html", title="Last")
        last_pid = last.process.pid
    # Leaving the app closes every owned window: no orphans, one backend (this process).
    assert not alive(pids[0]) and not alive(last_pid)
    assert {p for _, p in seen} >= {"/", "/settings.html", "/help.html"}
    assert sum(1 for _ in Path("/proc").iterdir() if _.name == str(os.getpid())) == 1


@pytest.mark.covers("window.focus")
@pytest.mark.skip(
    reason="no window manager on the private Xvfb: GTK takes X input focus for the first "
    "focused window only (observed 2026-12-03), so per-window focus is not observable here; "
    "it stays in the manual checklist (MC-ICON)"
)
async def test_window_focus_is_per_window(
    sandbox: native.Sandbox, runtime_bin: Path, tmp_path: Path
) -> None:
    """T08: focusing one managed window sends keyboard input to it alone.

    X11 keys (XTest on the private Xvfb) go to the focused toplevel only. No
    window manager runs, so GTK focuses with XSetInputFocus; each window is
    focused once, before it has seen any input (GTK would otherwise reuse the
    time of its last input event, which the X server rejects as stale).
    """
    app = AsyncApplication(
        frontend(tmp_path),
        title="Main",
        runtime=runtime_bin,
        env=sandbox.env(),
        native_allow_list="*",
    )

    @app.expose()
    def whoami(page: str, ctx: RpcContext) -> dict[str, str]:
        return {"window": ctx.window, "page": page}

    async with app:
        await app.events.wait_for("pageWho", timeout=20)
        first = await app.windows.create("/settings.html", title="First", width=300, height=200)
        second = await app.windows.create("/help.html", title="Second", width=300, height=200)
        for w in (first, second):
            await w.events.wait_for("pageWho", timeout=20)
        keys: dict[str, list[str]] = {"/": [], "/settings.html": [], "/help.html": []}
        for events in (app.events, first.events, second.events):
            events.on("pageKey", lambda e: keys[e.data["page"]].append(e.data["key"]))

        async def focused_gets_keys(focus: Any, page: str) -> None:
            await focus()
            await asyncio.sleep(0.5)  # no key may arrive before the focus
            for _ in range(25):  # until focus has arrived
                await app.computer.send_key(38, "press")  # X11 keycode of "a"
                await asyncio.sleep(0.2)
                if keys[page]:
                    break
            assert keys[page], f"{page} never received a key"
            # Now that it has focus, exactly the next key goes to it alone.
            for got in keys.values():
                got.clear()
            await app.computer.send_key(38, "press")
            for _ in range(50):
                if keys[page]:
                    break
                await asyncio.sleep(0.05)
            await asyncio.sleep(0.3)
            assert {p: [k.lower() for k in v] for p, v in keys.items() if v} == {page: ["a"]}

        await focused_gets_keys(first.focus, "/settings.html")
        await focused_gets_keys(second.focus, "/help.html")
        await focused_gets_keys(app.window.focus, "/")


@pytest.mark.covers("window.create")
async def test_raw_window_create_spawns_independent_runtime(
    sandbox: native.Sandbox, runtime_bin: Path, tmp_path: Path
) -> None:
    async with AsyncApplication(
        frontend(tmp_path),
        title="Main",
        runtime=runtime_bin,
        env=sandbox.env(),
        native_allow_list="*",
    ) as app:
        assert app.process is not None and app.process.root is not None
        root = str(app.process.root)
        result = await app.window.create("/help.html", {"title": "Raw child", "width": 300})
        child = result["pid"]
        cmd = ""
        try:
            # background execCommand returns the shell's pid; find the runtime it started
            for _ in range(100):
                for d in Path("/proc").iterdir():
                    if d.name.isdigit() and d.name != str(app.process.pid):
                        try:
                            argv = (d / "cmdline").read_bytes().split(b"\0")
                        except OSError:
                            continue
                        c = b" ".join(argv).decode(errors="replace")
                        # the runtime itself, not the shell that started it (its
                        # command line has the same words; CI killed the shell and
                        # the raw child's window outlived the test)
                        is_runtime = Path(argv[0].decode(errors="replace")).name == runtime_bin.name
                        if is_runtime and "--window-title=" in c and f"--path={root}" in c:
                            cmd, child = c, int(d.name)
                if cmd:
                    break
                await asyncio.sleep(0.05)
            assert "--url=/help.html" in cmd and "--window-width=300" in cmd
            assert "--window-use-saved-state=false" in cmd
            assert await app.window.get_title() == "Main"  # parent socket is unaffected
        finally:
            if cmd and alive(child) and root in Path(f"/proc/{child}/cmdline").read_text():
                os.kill(child, signal.SIGTERM)  # the raw child is not SDK-owned
                deadline = time.monotonic() + 10
                while alive(child) and time.monotonic() < deadline:
                    await asyncio.sleep(0.05)
                if alive(child):
                    os.kill(child, signal.SIGKILL)
            assert not cmd or not alive(child), "the raw child runtime outlived the test"


@pytest.mark.covers("app.restartProcess")
async def test_raw_restart_process_browser_mode(
    sandbox: native.Sandbox, runtime_bin: Path, tmp_path: Path
) -> None:
    async with AsyncApplication(
        frontend(tmp_path),
        mode="browser",
        runtime=runtime_bin,
        env=sandbox.env(),
        native_allow_list="*",
    ) as app:
        assert app.process is not None and app.process.root is not None
        old_pid = app.process.pid
        root = str(app.process.root)
        await app.app.restart_process(args="--neu-test-marker", timeout=10)
        code = await asyncio.wait_for(app.process.wait_exit(), 10)
        assert code == 0
        new_pid = None
        for _ in range(400):  # the restarted runtime starts via a shell (slow CI hosts)
            for d in Path("/proc").iterdir():
                if d.name.isdigit():
                    try:
                        c = (d / "cmdline").read_bytes().replace(b"\0", b" ").decode()
                    except OSError:
                        continue
                    if (
                        "--neu-test-marker" in c
                        and f"--path={root}" in c
                        and "sh" not in c.split()[0]
                    ):
                        new_pid = int(d.name)
            if new_pid:
                break
            await asyncio.sleep(0.05)
        assert new_pid is not None and new_pid != old_pid
        os.kill(new_pid, signal.SIGTERM)  # the restarted runtime is outside SDK ownership
