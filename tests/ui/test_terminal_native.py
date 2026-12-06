"""F02A ``ui.Terminal`` on the real runtime (private Xvfb, WebKitGTK, X11).

Acceptance A-F02A-04 and A-F02A-05: output rendering (colours, wide
characters, UTF-8 split across writes), an interactive bash on a PTY driven by
real X key events (typing, resize, Ctrl+C), read-only, untrusted output
(OSC 52, OSC 8, OSC 0/2), flow control with 10 MiB and a page-side SHA-256,
reload with replay and with an explicit gap, the exit of a pipe session, and
reset after an exit.

The page probes (``terminal_driver.mjs``) read xterm's DOM rows and tap the
terminal stream items the page receives. Screenshots and ``measurements.json``
go to ``reports/final-cycle/F02A/evidence/linux/`` when
``NEUTRALINO_TERMINAL_EVIDENCE=1``, otherwise to the test's temporary
directory (normal runs leave the repository unchanged).
"""

from __future__ import annotations

import asyncio
import contextlib
import hashlib
import json
import os
import random
import subprocess
import sys
import time
from collections.abc import AsyncIterator, Callable
from pathlib import Path
from typing import Any

import pytest

from neutralino import ui
from neutralino.errors import RpcError
from neutralino.process import ProcessSession, TerminalSession
from neutralino.ui._session import WindowSession
from neutralino.ui._termlog import TermLog
from tests.support import native
from tests.ui.support import DRIVER, drive, until, wait_driver

pytestmark = [pytest.mark.native, pytest.mark.e2e]

REPO = Path(__file__).resolve().parents[2]
PROBES = Path(__file__).with_name("terminal_driver.mjs")
EVIDENCE = REPO / "reports" / "final-cycle" / "F02A" / "evidence" / "linux"
MIB = 1024 * 1024


# ---------------------------------------------------------------- harness
def out_dir(tmp_path: Path) -> Path:
    if os.environ.get("NEUTRALINO_TERMINAL_EVIDENCE") == "1":
        EVIDENCE.mkdir(parents=True, exist_ok=True)
        return EVIDENCE
    return tmp_path


@contextlib.asynccontextmanager
async def terminal_app(
    sandbox: native.Sandbox,
    runtime_bin: Path,
    title: str,
    build: Callable[[], None],
    **kwargs: Any,
) -> AsyncIterator[tuple[ui.AsyncApplication, ui.Window]]:
    app = ui.AsyncApplication(
        title=title, width=900, height=620, runtime=runtime_bin, env=sandbox.env(), **kwargs
    )
    app.add_js_module(DRIVER)
    app.add_js_module(PROBES)
    app.page("/")(build)
    await app.start()
    try:
        w = await app.wait_for_window()
        await wait_driver(w.session)
        await w.session.drain()
        yield app, w
    finally:
        await app.shutdown()


def log_of(t: ui.Terminal) -> TermLog:
    return t._log  # pyright: ignore[reportPrivateUsage]


def acked(t: ui.Terminal) -> int:
    return log_of(t)._acked  # pyright: ignore[reportPrivateUsage]


async def rows(s: WindowSession, t: ui.Terminal) -> list[str]:
    return await drive(s, "term_rows", id=t.id)


async def wait_rows(
    s: WindowSession, t: ui.Terminal, ok: Callable[[list[str]], bool], timeout: float = 15
) -> list[str]:
    last: list[str] = []

    async def check() -> bool:
        nonlocal last
        last = await rows(s, t)
        return ok(last)

    try:
        await until(check, timeout=timeout, interval=0.05)
    except TimeoutError:
        raise AssertionError(f"terminal rows not as expected: {last!r}") from None
    return last


async def info(s: WindowSession, t: ui.Terminal) -> dict[str, Any]:
    return await drive(s, "term_info", id=t.id)


async def mounted(s: WindowSession, *terms: ui.Terminal) -> None:
    """xterm is a lazy chunk: wait until each terminal is in the DOM and has
    opened its stream (the probes raise until the element exists)."""

    async def ready(t: ui.Terminal) -> bool:
        try:
            return bool((await info(s, t))["hasXterm"]) and bool(
                (await drive(s, "term_tap", id=t.id))["streams"]
            )
        except RpcError:
            return False

    for t in terms:
        await until(lambda t=t: ready(t), timeout=20)


def xdo(sandbox: native.Sandbox, *args: str) -> str:
    return subprocess.run(
        ["xdotool", *args],
        env=sandbox.env(),
        check=True,
        capture_output=True,
        text=True,
        timeout=15,
    ).stdout


def xwin(sandbox: native.Sandbox, title: str) -> str:
    return xdo(sandbox, "search", "--name", f"^{title}$").split()[-1]


async def click(s: WindowSession, sandbox: native.Sandbox, title: str, comp: ui.Component) -> None:
    """A real X pointer click in the middle of ``comp`` (window-relative)."""
    r = await drive(s, "rect", id=comp.id)
    win = xwin(sandbox, title)
    xdo(sandbox, "windowfocus", "--sync", win)
    xdo(
        sandbox,
        "mousemove",
        "--window",
        win,
        str(int(r["x"] + r["w"] / 2)),
        str(int(r["y"] + r["h"] / 2)),
        "click",
        "1",
    )


async def focus_terminal(
    s: WindowSession, sandbox: native.Sandbox, title: str, t: ui.Terminal
) -> None:
    await click(s, sandbox, title, t)

    async def focused() -> bool:
        return bool((await info(s, t))["focused"])

    await until(focused, timeout=10)


def type_text(sandbox: native.Sandbox, title: str, text: str) -> None:
    xdo(sandbox, "windowfocus", "--sync", xwin(sandbox, title))
    xdo(sandbox, "type", "--delay", "20", text)


def key(sandbox: native.Sandbox, title: str, name: str) -> None:
    win = xwin(sandbox, title)
    xdo(sandbox, "windowfocus", "--sync", win)
    xdo(sandbox, "key", "--clearmodifiers", name)


async def screenshot(s: WindowSession, sandbox: native.Sandbox, path: Path) -> None:
    # two page frames, then the grab; WebKit presents within one grab (test_engine_native)
    await drive(s, "term_frames", n=3)
    subprocess.run(
        ["import", "-display", sandbox.display, "-window", "root", str(path)],
        check=True,
        timeout=30,
    )
    assert path.stat().st_size > 2000, path


def shell_env(home: Path) -> dict[str, str]:
    return {
        "PATH": os.environ.get("PATH", "/usr/bin:/bin"),
        "HOME": str(home),
        "TERM": "xterm-256color",
        "LANG": "C.UTF-8",
        "PS1": "$ ",
        "HISTFILE": "",
    }


def children(pid: int) -> list[tuple[int, str]]:
    out: list[tuple[int, str]] = []
    task = Path(f"/proc/{pid}/task")
    for t in task.iterdir() if task.exists() else []:
        with contextlib.suppress(OSError):
            for c in (t / "children").read_text().split():
                with contextlib.suppress(OSError):
                    out.append((int(c), Path(f"/proc/{c}/comm").read_text().strip()))
    return out


def printable_lines(total: int, width: int, seed: int) -> bytes:
    """``total`` bytes of deterministic printable ASCII in ``width``-char lines + CRLF."""
    alphabet = bytes(range(0x21, 0x7F))
    table = bytes(alphabet[i % len(alphabet)] for i in range(256))
    rng = random.Random(seed)
    line = width + 2
    n = total // line
    body = rng.randbytes(n * width).translate(table)
    out = b"".join(body[i * width : (i + 1) * width] + b"\r\n" for i in range(n))
    return out + b"x" * (total - len(out))


def numbered_lines(count: int, start: int = 0) -> bytes:
    return b"".join(b"L%06d %s\r\n" % (i, b"." * 40) for i in range(start, start + count))


class LogProbe:
    """Instruments one terminal's log: the most unacknowledged bytes while a
    page reads, and the gap items Python sends."""

    def __init__(self, t: ui.Terminal, monkeypatch: pytest.MonkeyPatch) -> None:
        log = log_of(t)
        self.max_unacked = 0
        self.gaps: list[dict[str, int]] = []
        put = log._put  # pyright: ignore[reportPrivateUsage]
        next_item = log.next_item

        def probe_put(data: bytes) -> None:
            put(data)
            if log._readers:  # pyright: ignore[reportPrivateUsage]
                unacked = log.head - log._acked  # pyright: ignore[reportPrivateUsage]
                self.max_unacked = max(self.max_unacked, unacked)

        def probe_next(
            generation: int, position: int, timeout: float | None
        ) -> tuple[dict[str, Any] | None, int]:
            item, pos = next_item(generation, position, timeout)
            if item is not None and "gap" in item:
                self.gaps.append(dict(item["gap"]))
            return item, pos

        monkeypatch.setattr(log, "_put", probe_put)
        monkeypatch.setattr(log, "next_item", probe_next)


async def wait_acked(t: ui.Terminal, timeout: float) -> None:
    try:
        await until(lambda: acked(t) == log_of(t).head, timeout=timeout, interval=0.05)
    except TimeoutError:
        raise AssertionError(f"acked {acked(t)} of head {log_of(t).head}") from None


# ------------------------------------------------------------------ 1. output
async def test_output_colours_wide_characters_and_split_utf8(
    sandbox: native.Sandbox, runtime_bin: Path, tmp_path: Path
) -> None:
    title = "term output"
    holder: dict[str, ui.Terminal] = {}

    def build() -> None:
        holder["t"] = ui.Terminal(height=300)

    async with terminal_app(sandbox, runtime_bin, title, build) as (_, w):
        s, t = w.session, holder["t"]
        await mounted(s, t)
        t.write("\x1b[31mred\x1b[0m \x1b[1;32mbold-green\x1b[0m \x1b[44mon-blue\x1b[0m\r\n")
        t.writeln("wide:中文😀|")
        t.writeln("1234567890123")
        # a 3-byte and a 4-byte UTF-8 sequence, each split across two writes that
        # reach the page as two stream items (the first is acknowledged first)
        assert t.write(b"split:\xe2\x82")
        await wait_acked(t, 15)
        assert t.write(b"\xac\xf0\x9f")
        await wait_acked(t, 15)
        assert t.write(b"\x8e\x89 end\r\n")
        got = await wait_rows(s, t, lambda r: "split:€🎉 end" in r)
        assert got[:4] == [
            "red bold-green on-blue",
            "wide:中文😀|",
            "1234567890123",
            "split:€🎉 end",
        ]
        assert "�" not in "".join(got)
        tap = await drive(s, "term_tap", id=t.id)
        assert tap["misordered"] == 0 and not tap["gaps"]
        red = await drive(s, "term_spans", id=t.id, text="red")
        assert any(sp["text"] == "red" and "xterm-fg-1" in sp["cls"] for sp in red), red
        bold = await drive(s, "term_spans", id=t.id, text="bold-green")
        # xterm.js draws bold text in the bright variant by default (green 2 -> 10)
        assert any("xterm-bold" in sp["cls"] and "xterm-fg-10" in sp["cls"] for sp in bold), bold
        blue = await drive(s, "term_spans", id=t.id, text="on-blue")
        assert any("xterm-bg-4" in sp["cls"] for sp in blue), blue
        # each wide character takes two cells: "wide:" 5 + 3 x 2 cells, then "|"
        # sits in column 11, as "2" (the 12th digit) does on the next row
        bar = await drive(s, "term_textRect", id=t.id, text="|")
        cell = (await drive(s, "term_spans", id=t.id, text="red"))[0]["w"] / 3
        start = (await drive(s, "rect", id=t.id))["x"]
        assert bar is not None
        col = round((bar["x"] - start - 5) / cell)  # 4 px padding + 1 px border
        assert col == 11, (bar, cell, start)
        st = await drive(s, "state")
        assert st["errors"] == [], st["errors"]
        await screenshot(s, sandbox, out_dir(tmp_path) / "01-output.png")


# --------------------------------------------------------- 2. interactive shell
async def test_interactive_bash_typing_resize_and_ctrl_c(
    sandbox: native.Sandbox, runtime_bin: Path, tmp_path: Path
) -> None:
    title = "term shell"
    holder: dict[str, ui.Terminal] = {}
    sizes: list[tuple[int, int]] = []

    def build() -> None:
        holder["t"] = ui.Terminal(
            height=300,
            on_resize=lambda e: sizes.append((e.payload["cols"], e.payload["rows"])),
        )

    async with terminal_app(sandbox, runtime_bin, title, build) as (_, w):
        s, t = w.session, holder["t"]
        await mounted(s, t)
        await until(lambda: sizes, timeout=10)
        session = TerminalSession(
            ["bash", "--norc", "--noprofile", "-i"], cwd=tmp_path, env=shell_env(tmp_path)
        )
        session.start()
        t.attach_session(session)
        await wait_rows(s, t, lambda r: any(x.startswith("$") for x in r))
        await focus_terminal(s, sandbox, title, t)

        type_text(sandbox, title, "echo hi-$((6*7))")
        key(sandbox, title, "Return")
        await wait_rows(s, t, lambda r: "hi-42" in r)

        # resize the X window: the page refits, Python resizes the PTY
        before = sizes[-1]
        xdo(sandbox, "windowsize", xwin(sandbox, title), "560", "620")
        await until(lambda: sizes[-1][0] < before[0], timeout=10)
        cols, nrows = sizes[-1]
        assert cols < 80  # neither the old width nor a PTY default
        await focus_terminal(s, sandbox, title, t)
        type_text(sandbox, title, "stty size")
        key(sandbox, title, "Return")
        await wait_rows(s, t, lambda r: f"{nrows} {cols}" in r)
        # resize the element (height prop): more rows, same columns
        t.update(height=400)
        await until(lambda: sizes[-1][1] > nrows, timeout=10)
        cols2, nrows2 = sizes[-1]
        assert cols2 == cols
        await focus_terminal(s, sandbox, title, t)
        type_text(sandbox, title, "stty size")
        key(sandbox, title, "Return")
        await wait_rows(s, t, lambda r: f"{nrows2} {cols2}" in r)

        # Ctrl+C interrupts a foreground sleep and the prompt comes back
        type_text(sandbox, title, "sleep 30")
        key(sandbox, title, "Return")
        assert session.pid is not None
        pid = session.pid
        await until(lambda: any(c == "sleep" for _, c in children(pid)), timeout=10)
        t0 = time.monotonic()
        key(sandbox, title, "ctrl+c")

        def prompt_back(r: list[str]) -> bool:
            if "$ sleep 30" not in r:
                return False
            after = r[len(r) - 1 - r[::-1].index("$ sleep 30") + 1 :]
            return "^C" in "".join(after) and "$" in after

        await wait_rows(s, t, prompt_back)
        assert time.monotonic() - t0 < 5
        await until(lambda: not any(c == "sleep" for _, c in children(pid)), timeout=5)
        type_text(sandbox, title, "echo back-$((1+1))")
        key(sandbox, title, "Return")
        await wait_rows(s, t, lambda r: "back-2" in r)
        st = await drive(s, "state")
        assert st["errors"] == [], st["errors"]
        await screenshot(s, sandbox, out_dir(tmp_path) / "02-shell.png")


async def test_shell_attached_after_mount_gets_the_page_size(
    sandbox: native.Sandbox, runtime_bin: Path, tmp_path: Path
) -> None:
    """A session attached after the page reported its size (the documented
    "Start a shell" flow) runs at the page's cols x rows, not at 80 x 24."""
    title = "term attach size"
    holder: dict[str, ui.Terminal] = {}
    sizes: list[tuple[int, int]] = []

    def build() -> None:
        holder["t"] = ui.Terminal(
            height=300,
            on_resize=lambda e: sizes.append((e.payload["cols"], e.payload["rows"])),
        )

    async with terminal_app(sandbox, runtime_bin, title, build) as (_, w):
        s, t = w.session, holder["t"]
        await mounted(s, t)
        await until(lambda: sizes, timeout=10)
        cols, nrows = sizes[-1]
        assert (cols, nrows) != (80, 24)
        session = TerminalSession(
            ["bash", "--norc", "--noprofile", "-i"], cwd=tmp_path, env=shell_env(tmp_path)
        )
        session.start()
        t.attach_session(session)
        await wait_rows(s, t, lambda r: any(x.startswith("$") for x in r))
        await focus_terminal(s, sandbox, title, t)
        type_text(sandbox, title, "stty size")
        key(sandbox, title, "Return")
        got = await wait_rows(s, t, lambda r: any(x and x[0].isdigit() for x in r))
        assert f"{nrows} {cols}" in got, (got, sizes)


# -------------------------------------------------------------- 3. read-only
async def test_read_only_terminal_ignores_typing(
    sandbox: native.Sandbox, runtime_bin: Path, tmp_path: Path
) -> None:
    title = "term readonly"
    holder: dict[str, ui.Terminal] = {}
    ro_input: list[str] = []
    rw_input: list[str] = []

    def build() -> None:
        holder["ro"] = ui.Terminal(
            height=200, read_only=True, on_input=lambda e: ro_input.append(e.payload["data"])
        )
        holder["rw"] = ui.Terminal(
            height=120, on_input=lambda e: rw_input.append(e.payload["data"])
        )

    async with terminal_app(sandbox, runtime_bin, title, build) as (_, w):
        s, ro, rw = w.session, holder["ro"], holder["rw"]
        await mounted(s, ro, rw)
        # `cat` on a PTY echoes whatever reaches it
        session = TerminalSession(["cat"], cwd=tmp_path, env=shell_env(tmp_path))
        session.start()
        ro.attach_session(session)
        ro.writeln("read-only view")
        await wait_rows(s, ro, lambda r: "read-only view" in r)
        await click(s, sandbox, title, ro)
        type_text(sandbox, title, "typed-xyz")
        key(sandbox, title, "Return")
        # barrier: real keys typed afterwards into the writable terminal arrive in
        # Python; input from the earlier keys would have been sent before them
        await focus_terminal(s, sandbox, title, rw)
        type_text(sandbox, title, "z")
        await until(lambda: "z" in "".join(rw_input), timeout=10)
        await drive(s, "flush")
        await s.drain()
        assert ro_input == []
        assert "typed-xyz" not in "\n".join(await rows(s, ro))
        assert b"typed" not in ro.export()  # cat would echo what reached it
        st = await drive(s, "state")
        assert st["errors"] == [], st["errors"]


# -------------------------------------------------------- 4. untrusted output
async def test_untrusted_osc_sequences_have_no_effect_outside_the_terminal(
    sandbox: native.Sandbox, runtime_bin: Path, tmp_path: Path
) -> None:
    title = "term untrusted"
    holder: dict[str, ui.Terminal] = {}
    inputs: list[str] = []

    def build() -> None:
        holder["t"] = ui.Terminal(height=300, on_input=lambda e: inputs.append(e.payload["data"]))

    async with terminal_app(
        sandbox,
        runtime_bin,
        title,
        build,
        native_allow_list=ui.desktop_routes("clipboard_text", "set_clipboard_text"),
    ) as (app, w):
        s, t = w.session, holder["t"]
        await mounted(s, t)
        sentinel = "clipboard-before-osc52"
        await app.set_clipboard_text(sentinel)
        sandbox.clear_stub_log()
        t.write("\x1b]52;c;cHduZWQtYnktb3NjNTI=\x07")  # base64("pwned-by-osc52")
        t.write("\x1b]52;c;?\x07")  # a clipboard read request: no reply goes out
        t.write("\x1b]0;evil-title-0\x07\x1b]2;evil-title-2\x1b\\")
        t.write("\x07")  # bell
        t.write("see \x1b]8;;https://evil.example/x\x1b\\click-me-link\x1b]8;;\x1b\\ here\r\n")
        t.writeln("https://evil.example/plain-url")
        t.writeln("after-osc")
        await wait_rows(s, t, lambda r: "after-osc" in r)
        got = await rows(s, t)
        assert got[0] == "see click-me-link here", got

        # click the hyperlink and the plain URL (real X clicks)
        win = xwin(sandbox, title)
        for text in ("click-me-link", "plain-url"):
            r = await drive(s, "term_textRect", id=t.id, text=text)
            assert r is not None, text
            xdo(sandbox, "windowfocus", "--sync", win)
            xdo(
                sandbox,
                "mousemove",
                "--window",
                win,
                str(int(r["x"] + 4)),
                str(int(r["y"] + r["h"] / 2)),
                "click",
                "1",
            )
        # Bounded observation window: an activated link would call window.open or
        # navigate synchronously in the click handler; 0.5 s covers the X event
        # delivery and a page round trip.
        await asyncio.sleep(0.5)
        await drive(s, "flush")
        await s.drain()

        page = await info(s, t)
        assert page["opened"] == [] and page["unloads"] == 0, page
        assert page["title"] == title
        assert xdo(sandbox, "getwindowname", win).strip() == title
        assert await app.clipboard_text() == sentinel
        assert inputs == []  # no OSC 52 reply (nor anything else) was sent as input
        opened = [c for c in sandbox.stub_calls() if "evil.example" in " ".join(c)]
        assert opened == [], opened
        st = await drive(s, "state")
        assert st["errors"] == [], st["errors"]
        await screenshot(s, sandbox, out_dir(tmp_path) / "04-untrusted.png")


# ------------------------------------------------------ 5. flow control, 10 MiB
async def test_ten_mib_flow_control_hash_and_responsiveness(
    sandbox: native.Sandbox, runtime_bin: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    title = "term flow"
    holder: dict[str, Any] = {}
    clicks: list[float] = []

    def build() -> None:
        holder["b"] = ui.Button("ping", on_click=lambda: clicks.append(time.monotonic()))
        holder["t"] = ui.Terminal(height=300)

    data = printable_lines(10 * MIB, 72, seed=20261205)
    digest = hashlib.sha256(data).hexdigest()
    async with terminal_app(sandbox, runtime_bin, title, build) as (_, w):
        s, t, button = w.session, holder["t"], holder["b"]
        await mounted(s, t)
        await until(lambda: log_of(t)._readers == 1, timeout=10)  # pyright: ignore[reportPrivateUsage]
        probe = LogProbe(t, monkeypatch)
        replay = log_of(t).capacity
        assert replay == MIB

        async def writer() -> None:
            for i in range(0, len(data), 256 * 1024):
                await t.write_async(data[i : i + 256 * 1024])

        t0 = time.monotonic()
        task = asyncio.create_task(writer())
        latencies: list[float] = []
        try:
            # real clicks while the stream runs: each must reach Python promptly
            while not task.done() and len(latencies) < 5:
                await until(lambda: log_of(t).head > (len(latencies) + 1) * MIB, timeout=60)
                if task.done():
                    break
                n = len(clicks)
                c0 = time.monotonic()
                await click(s, sandbox, title, button)
                await until(lambda n=n: len(clicks) > n, timeout=5)
                latencies.append(clicks[-1] - c0)
            await asyncio.wait_for(task, timeout=180)
        finally:
            task.cancel()
        await wait_acked(t, 60)
        duration = time.monotonic() - t0

        assert log_of(t).head == len(data)
        page = await drive(s, "term_tapDigest", id=t.id, _timeout=60)
        tap = await drive(s, "term_tap", id=t.id)
        assert page == {"bytes": len(data), "sha256": digest}
        assert tap["gaps"] == [] and probe.gaps == [] and tap["misordered"] == 0
        assert [x["from"] for x in tap["streams"]] == [0]  # one stream, never reconnected
        assert 0 < probe.max_unacked <= replay
        assert latencies, "no click happened during the stream"
        tail = data.split(b"\r\n")[-6:-1]
        got = await wait_rows(s, t, lambda r: r[-6:-1] == [x.decode() for x in tail], timeout=10)
        assert got
        st = await drive(s, "state")
        assert st["errors"] == [], st["errors"]
        await screenshot(s, sandbox, out_dir(tmp_path) / "05-flow-10mib.png")
        measurements = {
            "test": "test_ten_mib_flow_control_hash_and_responsiveness",
            "bytes": len(data),
            "sha256": digest,
            "page_sha256_matches": True,
            "duration_s": round(duration, 3),
            "throughput_mib_s": round(len(data) / MIB / duration, 2),
            "replay_bytes": replay,
            "max_unacked_bytes": probe.max_unacked,
            "gap_items": 0,
            "streams_opened": len(tap["streams"]),
            "click_latency_s": [round(x, 3) for x in latencies],
            "python": sys.version.split()[0],
        }
        (out_dir(tmp_path) / "measurements.json").write_text(
            json.dumps(measurements, indent=2) + "\n"
        )


# ----------------------------------------------------------------- 6. reload
async def _reload(s: WindowSession) -> None:
    gen = s.generation
    await drive(s, "reload")
    await until(lambda: s.generation == gen + 1, timeout=20)
    await wait_driver(s)
    await s.drain()


async def test_reload_mid_output_replays_without_loss_or_duplicates(
    sandbox: native.Sandbox, runtime_bin: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    title = "term reload"
    built: list[ui.Terminal] = []

    def build() -> None:
        built.append(ui.Terminal(height=300, replay_bytes=4 * MIB))

    data = numbered_lines(24000)  # about 1.2 MB, less than the ring
    async with terminal_app(sandbox, runtime_bin, title, build) as (_, w):
        s, t = w.session, built[0]
        await mounted(s, t)
        probe = LogProbe(t, monkeypatch)

        async def writer() -> None:
            # paced (about 400 KB/s) so the reload falls in the middle of the output
            for i in range(0, len(data), 8 * 1024):
                await t.write_async(data[i : i + 8 * 1024])
                await asyncio.sleep(0.02)

        task = asyncio.create_task(writer())
        try:
            await until(lambda: acked(t) > 200_000, timeout=30)
            assert not task.done(), "the reload must happen mid-output"
            await _reload(s)
            await asyncio.wait_for(task, timeout=60)
        finally:
            task.cancel()
        assert built == [t]  # the reloaded page shows the same terminal (not rebuilt)
        await wait_acked(t, 60)
        tap = await drive(s, "term_tap", id=t.id)
        page = await drive(s, "term_tapDigest", id=t.id, _timeout=30)
        assert [x["from"] for x in tap["streams"]] == [0]  # the new page replays from 0
        assert tap["gaps"] == [] and probe.gaps == [] and tap["misordered"] == 0
        assert page == {"bytes": len(data), "sha256": hashlib.sha256(data).hexdigest()}
        got = await wait_rows(s, t, lambda r: "L023999 " + "." * 40 in r)
        assert got[-2] == "L023999 " + "." * 40
        assert "bytes not available" not in "".join(got)
        st = await drive(s, "state")
        assert st["errors"] == [], st["errors"]


async def test_reload_beyond_the_ring_shows_a_gap_marker(
    sandbox: native.Sandbox, runtime_bin: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    title = "term gap"
    built: list[ui.Terminal] = []

    def build() -> None:
        built.append(ui.Terminal(height=300, replay_bytes=65536))

    first = numbered_lines(6000)  # about 300 KB through a 64 KiB ring
    more = numbered_lines(100, start=6000)
    async with terminal_app(sandbox, runtime_bin, title, build) as (_, w):
        s, t = w.session, built[0]
        await mounted(s, t)
        probe = LogProbe(t, monkeypatch)
        await t.write_async(first)
        await wait_acked(t, 30)
        assert probe.max_unacked <= 65536
        await _reload(s)
        assert built == [t]
        await mounted(s, t)  # the new page's stream is open; output continues
        await t.write_async(more)
        await wait_acked(t, 30)
        tap = await drive(s, "term_tap", id=t.id)
        start = len(first) - 65536
        assert tap["gaps"] == [{"from": 0, "to": start}] == probe.gaps
        page = await drive(s, "term_tapDigest", id=t.id)
        want = (first + more)[start:]
        assert page == {"bytes": len(want), "sha256": hashlib.sha256(want).hexdigest()}
        await wait_rows(s, t, lambda r: "L006099 " + "." * 40 in r)
        # the marker sits above the replayed bytes: search scrolls it into view
        t.search("bytes not available")
        marker = f"[… {start} bytes not available …]"
        await wait_rows(s, t, lambda r: marker in r)
        st = await drive(s, "state")
        assert st["errors"] == [], st["errors"]
        await screenshot(s, sandbox, out_dir(tmp_path) / "06-reload-gap.png")


# ------------------------------------------------------------------- 7. exit
PRINT_AND_EXIT = (
    "import sys; print('out-line', flush=True); print('out-two', flush=True); "
    "print('err-line', file=sys.stderr, flush=True); sys.exit(3)"
)


async def test_process_output_shows_stderr_and_exit_code(
    sandbox: native.Sandbox, runtime_bin: Path, tmp_path: Path
) -> None:
    title = "term exit"
    holder: dict[str, ui.blocks.ProcessOutput] = {}
    exits: list[dict[str, Any]] = []

    def build() -> None:
        holder["p"] = ui.blocks.ProcessOutput(
            "Job", height=200, on_exit=lambda e: exits.append(dict(e.payload))
        )

    async with terminal_app(sandbox, runtime_bin, title, build) as (_, w):
        s, out = w.session, holder["p"]
        t = out.terminal
        await mounted(s, t)
        session = ProcessSession(
            [sys.executable, "-u", "-c", PRINT_AND_EXIT], cwd=tmp_path, stdin=False
        )
        session.start()
        out.attach_session(session)
        await until(lambda: exits, timeout=15)
        assert exits == [{"reason": "exited", "returncode": 3}]

        async def exited() -> bool:
            return (await info(s, t))["exit"] == "exited:3"

        await until(exited, timeout=10)
        await wait_rows(s, t, lambda r: "err-line" in "".join(r))
        err = await drive(s, "term_spans", id=t.id, text="err-line")
        assert any("xterm-fg-1" in sp["cls"] for sp in err), err  # stderr in red
        await drive(s, "waitText", id=out.exit_text.id, text="exit code: 3", timeout=10000)
        await drive(s, "waitText", id=out.status_badge.id, text="exited (3)", timeout=10000)
        st = await drive(s, "state")
        assert st["errors"] == [], st["errors"]
        await screenshot(s, sandbox, out_dir(tmp_path) / "07-exit.png")
        # each line of the pipe output starts in column 0, as in the program's
        # own terminal (a pipe carries "\n" only; nothing adds the "\r")
        # stdout and stderr are separate pipes: each keeps its own order, but
        # the interleaving of the two is not defined (ProcessSession)
        got = await rows(s, t)
        assert sorted(got[:3]) == ["err-line", "out-line", "out-two"], got
        assert got.index("out-line") < got.index("out-two"), got


# --------------------------------------------------------- 8. reset after exit
async def test_reset_after_exit_shows_only_the_new_session(
    sandbox: native.Sandbox, runtime_bin: Path, tmp_path: Path
) -> None:
    title = "term reset"
    holder: dict[str, ui.Terminal] = {}
    exits: list[dict[str, Any]] = []

    def build() -> None:
        holder["t"] = ui.Terminal(height=200, on_exit=lambda e: exits.append(dict(e.payload)))

    def run(text: str, code: int) -> ProcessSession:
        session = ProcessSession(
            [sys.executable, "-u", "-c", f"print({text!r}); raise SystemExit({code})"],
            cwd=tmp_path,
            stdin=False,
        )
        session.start()
        return session

    async with terminal_app(sandbox, runtime_bin, title, build) as (_, w):
        s, t = w.session, holder["t"]
        await mounted(s, t)
        t.attach_session(run("first-run", 3))
        await until(lambda: len(exits) == 1, timeout=15)

        async def exit_attr(want: str | None) -> bool:
            return (await info(s, t))["exit"] == want

        await until(lambda: exit_attr("exited:3"), timeout=10)
        await wait_rows(s, t, lambda r: "first-run" in r)

        t.reset()
        t.detach_session()
        t.attach_session(run("second-run", 0))
        await until(lambda: len(exits) == 2, timeout=15)
        assert exits[1] == {"reason": "exited", "returncode": 0}
        await until(lambda: exit_attr("exited:0"), timeout=10)
        got = await wait_rows(s, t, lambda r: "second-run" in r)
        assert "first-run" not in got, got
        tap = await drive(s, "term_tap", id=t.id)
        # after the exit the stream had ended: the reset reopens one at epoch 1
        assert [x["epoch"] for x in tap["streams"]] == [0, 1], tap
        assert tap["exits"] == [
            {"reason": "exited", "returncode": 3},
            {"reason": "exited", "returncode": 0},
        ]
        st = await drive(s, "state")
        assert st["errors"] == [], st["errors"]
        await screenshot(s, sandbox, out_dir(tmp_path) / "08-reset-after-exit.png")
