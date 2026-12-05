"""F00-04 terminal probe app (Windows): ConPTY (pywinpty) + xterm.js over the SDK RPC.

In the interactive desktop session: python -I term_app_win.py DIST OUT
Same page and stream protocol as term_app.py (Linux). Real input through
osinput (SendInput, guarded to this window only). The page may start only
allowlisted fixtures.
"""

from __future__ import annotations

import asyncio
import base64
import hashlib
import json
import os
import sys
import time
from collections.abc import AsyncIterator
from pathlib import Path
from typing import Any

from neutralino import AsyncApplication

HERE = Path(__file__).resolve().parent
sys.path[:0] = [str(HERE), str(HERE.parent)]
from winpty_session import WinPtySession, job_members, pid_alive  # noqa: E402

import osinput  # noqa: E402
from osinput import Window  # noqa: E402

DIST, OUT = Path(sys.argv[1]), Path(sys.argv[2])
TITLE = "F00 terminal"
FIXTURES = {"winsize", "flood", "split", "sleep", "idle"}
CHUNK = 32 * 1024
HEARTBEAT_S = 10.0
KEEP_ENV = ("SYSTEMROOT", "WINDIR", "PATH", "TEMP", "TMP", "USERPROFILE", "COMSPEC", "PATHEXT")

sessions: dict[str, WinPtySession] = {}
results: dict[str, dict[str, Any]] = {}
inputs: list[list[str]] = []  # what term_input received (evidence)


def rss_kib() -> int:
    import ctypes
    from ctypes import wintypes

    class PMC(ctypes.Structure):
        _fields_ = [("cb", wintypes.DWORD), ("PageFaultCount", wintypes.DWORD)] + [
            (n, ctypes.c_size_t)
            for n in (
                "PeakWorkingSetSize",
                "WorkingSetSize",
                "QuotaPeakPagedPoolUsage",
                "QuotaPagedPoolUsage",
                "QuotaPeakNonPagedPoolUsage",
                "QuotaNonPagedPoolUsage",
                "PagefileUsage",
                "PeakPagefileUsage",
            )
        ]

    pmc = PMC(cb=ctypes.sizeof(PMC))
    psapi = ctypes.WinDLL("psapi")
    k32 = ctypes.WinDLL("kernel32")
    k32.GetCurrentProcess.restype = wintypes.HANDLE
    psapi.GetProcessMemoryInfo.argtypes = [wintypes.HANDLE, ctypes.c_void_p, wintypes.DWORD]
    psapi.GetProcessMemoryInfo(k32.GetCurrentProcess(), ctypes.byref(pmc), pmc.cb)
    return pmc.WorkingSetSize // 1024


async def main() -> None:
    app = AsyncApplication(resources=DIST, title=TITLE, width=900, height=560)
    ready = asyncio.Event()
    rss = {"max": 0}

    @app.expose()
    def f00_ready() -> bool:
        ready.set()
        return True

    @app.expose(stream=True)
    async def term_open(
        key: str, args: list[int], cols: int, rows: int
    ) -> AsyncIterator[dict[str, Any]]:
        if key not in FIXTURES or not all(isinstance(a, int) for a in args):
            raise ValueError("unknown fixture")
        env = {k: os.environ[k] for k in KEEP_ENV if k in os.environ}
        env.update(PYTHONUTF8="1", PYTHONIOENCODING="utf-8")
        s = WinPtySession(
            [sys.executable, "-I", str(HERE / "fixtures.py"), key, *map(str, args)],
            cwd=str(HERE),
            env=env,
            cols=cols,
            rows=rows,
        )
        s.start()
        sid = f"s{len(sessions) + 1}"
        sessions[sid] = s
        h = hashlib.sha256()
        rec: dict[str, Any] = {"key": key, "yielded": 0, "pid": s.pid}
        results[sid] = rec
        yield {"sid": sid}
        seq = 0
        try:
            while True:
                data = await s.read(CHUNK, HEARTBEAT_S)
                if data is None:
                    break
                if data == b"":
                    if s.pty is None:
                        break
                    if not s.pty.isalive():
                        tail = await s.read(CHUNK, 0.5)  # drain what ConPTY still holds
                        if tail:
                            h.update(tail)
                            rec["yielded"] += len(tail)
                            yield {"seq": seq, "b64": base64.b64encode(tail).decode()}
                            seq += 1
                        break
                    yield {"hb": seq}
                    continue
                h.update(data)
                rss["max"] = max(rss["max"], rss_kib())
                rec["yielded"] += len(data)
                yield {"seq": seq, "b64": base64.b64encode(data).decode()}
                seq += 1
            if s.pty is not None:
                rec["exit"] = await s.wait()
            rec.update(sha256=h.hexdigest(), bytes=rec["yielded"])
            yield {"exit": rec.get("exit")}
        finally:
            rec["close"] = await s.aclose()

    @app.expose()
    def term_input(sid: str, data: str) -> None:
        inputs.append([sid, data])
        sessions[sid].write(data.encode())

    @app.expose()
    def term_resize(sid: str, cols: int, rows: int) -> None:
        sessions[sid].resize(cols, rows)

    @app.expose()
    async def term_close(sid: str) -> dict[str, Any]:
        return await sessions[sid].aclose()

    async def call(op: str, **kw: Any) -> Any:
        return await app.frontend.invoke(f"f00t.{op}", kw)

    async def until(pred: Any, timeout: float, what: str) -> Any:
        end = time.monotonic() + timeout
        while True:
            st = await call("state", n=60)
            if pred(st):
                return st
            if time.monotonic() > end:
                if holder:
                    w = holder[0]
                    w.screenshot(OUT / "timeout.png")
                    fg = osinput.user32.GetForegroundWindow()
                    what += f" (foreground ours: {fg == w.handle}, fg={fg}, ours={w.handle})"
                raise TimeoutError(f"{what}: inputs={inputs[-10:]!r} {json.dumps(st)[:1500]}")
            await asyncio.sleep(0.05)

    def has(text: str) -> Any:
        return lambda st: any(text in ln for ln in st["lines"])

    holder: list[Window] = []
    res: dict[str, Any] = {"python": sys.version, "executable": sys.executable}
    import winpty

    res["pywinpty"] = {"version": winpty.__version__, "file": winpty.__file__}
    await app.start()
    try:
        await asyncio.wait_for(ready.wait(), 60)
        win = Window(TITLE)
        holder.append(win)
        win.fit_css(900, 560)
        win.activate()

        # 1) console app: real typing, real window resize -> ConPTY resize
        await call("run", key="winsize", args=[])
        st = await until(has("size="), 15, "winsize start")
        size0 = [ln for ln in st["lines"] if "size=" in ln][-1].strip()
        win.activate()  # foreground first: activation would blur the terminal
        win.click(400, 250)  # a real click in the terminal gives WebView2 keyboard focus
        await call("focus")
        win.type("x")
        await until(has("key=x"), 10, "winsize key")
        win.fit_css(1200, 760)
        st = await until(has("key=RESIZE"), 15, "winsize resize")
        await asyncio.sleep(0.3)
        st = await call("state", n=60)
        size1 = [ln for ln in st["lines"] if "size=" in ln][-1].strip()
        win.screenshot(OUT / "winsize.png")
        win.type("q")
        st = await until(lambda s: s["st"]["done"], 15, "winsize exit")
        res["winsize"] = {
            "size_before": size0,
            "size_after": size1,
            "term": [st["cols"], st["rows"]],
            "unicode_line": any("äöü 漢字 ok" in ln for ln in st["lines"]),
            "exit": st["st"]["exit"],
            "error": st["st"]["error"],
        }

        # 2) Ctrl+C from the keyboard reaches the console process group
        await call("reset")
        await call("run", key="sleep", args=[])
        st = await until(has("sleeping pid="), 15, "sleep start")
        line = next(ln for ln in st["lines"] if "sleeping pid=" in ln)
        gpid = int(line.split("grandchild=")[1].split()[0])
        win.activate()  # foreground first: activation would blur the terminal
        win.click(400, 250)  # a real click in the terminal gives WebView2 keyboard focus
        await call("focus")
        win.key("ctrl+c")
        st = await until(lambda s: s["st"]["done"], 15, "ctrl-c exit")
        res["ctrl_c"] = {
            "got_sigint": any("got SIGINT" in ln for ln in st["lines"]),
            "exit": st["st"]["exit"],
            "grandchild_alive": pid_alive(gpid),
        }

        # 3) teardown of a running session with a grandchild (explicit close)
        await call("reset")
        await call("run", key="sleep", args=[])
        st = await until(has("sleeping pid="), 15, "sleep 2 start")
        line = next(ln for ln in st["lines"] if "sleeping pid=" in ln)
        child = int(line.split("pid=")[1].split()[0])
        gpid = int(line.split("grandchild=")[1].split()[0])
        sid = st["sid"]
        members_before = job_members(sessions[sid].job)
        rep = await term_close(sid)
        await until(lambda s: s["st"]["done"] or s["st"]["error"], 15, "close ends stream")
        res["teardown"] = {
            "job_members_before": members_before,
            "report": rep,
            "child_alive": pid_alive(child),
            "grandchild_alive": pid_alive(gpid),
        }

        # 4) UTF-8 and escapes split across writes: what xterm shows, transport hash
        await call("reset")
        await call("run", key="split", args=[], keepChunks=True)
        st = await until(lambda s: s["st"]["done"], 15, "split")
        page = await call("hash")
        rec = results[st["sid"]]
        res["split"] = {
            "line": next((ln for ln in st["lines"] if "END" in ln), None),
            "transport_hash_equal": page["sha256"] == rec["sha256"],
            "bytes": [page["bytes"], rec["bytes"]],
        }

        # 5) 10 MiB at full speed through ConPTY
        await call("reset")
        r0 = rss_kib()
        rss["max"] = r0
        t = time.monotonic()
        await call("run", key="flood", args=[10 * 1024 * 1024], keepChunks=True)
        st = await until(lambda s: s["st"]["done"] or s["st"]["error"], 600, "flood")
        dt = time.monotonic() - t
        page = await call("hash")
        rec = results[st["sid"]]
        res["flood_10mib"] = {
            "seconds": round(dt, 2),
            "page_bytes": page["bytes"],
            "py_bytes": rec["bytes"],
            "transport_hash_equal": page["sha256"] == rec["sha256"],
            "seq_errors": st["st"]["seqErrors"],
            "chunks": st["st"]["chunks"],
            "done_line": next((ln for ln in st["lines"] if ln.startswith("DONE ")), None),
            "page_max_event_loop_lag_ms": st["maxLagMs"],
            "py_working_set_kib": [r0, rss["max"]],
            "error": st["st"]["error"],
        }
        win.screenshot(OUT / "flood.png")

        # 6) slow consumer: unacked bytes stay bounded by the credit window
        await call("reset")
        await call("run", key="flood", args=[2 * 1024 * 1024], slow=20, keepChunks=True)
        sid = None
        samples = []
        end = time.monotonic() + 600
        while time.monotonic() < end:
            st = await call("state", n=5)
            sid = st["sid"]
            if sid and sid in sessions:
                samples.append(sessions[sid].read_bytes - st["st"]["bytes"])
            if st["st"]["done"] or st["st"]["error"]:
                break
            await asyncio.sleep(0.1)
        page = await call("hash")
        rec = results[sid]  # type: ignore[index]
        res["slow_consumer"] = {
            "max_unacked_bytes": max(samples),
            "credit_window_items": 16,
            "max_item_bytes_hint": CHUNK,
            "transport_hash_equal": page["sha256"] == rec["sha256"],
            "seq_errors": st["st"]["seqErrors"],
            "seconds": round((st["st"]["t1"] - st["st"]["t0"]) / 1000, 2),
        }

        # 7) silent for 40 s (> 30 s stream idle timeouts): heartbeats keep it alive
        await call("reset")
        await call("run", key="idle", args=[40])
        st = await until(lambda s: s["st"]["done"] or s["st"]["error"], 90, "idle")
        res["idle_40s"] = {
            "end_seen": any("idle end" in ln for ln in st["lines"]),
            "heartbeats": st["st"]["hb"],
            "error": st["st"]["error"],
        }
    finally:
        for s in sessions.values():
            s.close()
        res["results"] = results
        res["inputs_received"] = len(inputs)
        (OUT / "terminal.json").write_text(json.dumps(res, indent=1, default=str), "utf-8")
        await app.shutdown()


OUT.mkdir(parents=True, exist_ok=True)
asyncio.run(main())
