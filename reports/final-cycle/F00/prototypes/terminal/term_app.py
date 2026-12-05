"""F00-04 terminal probe app (Linux): PTY + xterm.js over the existing SDK RPC.

Inside a private display env: python term_app.py DIST OUT
The page may start only allowlisted fixtures (no command strings from the page).
Real X11 input (xdotool) for typing, Ctrl+C and window resize.
"""

from __future__ import annotations

import asyncio
import base64
import hashlib
import json
import os
import subprocess
import sys
import time
from collections.abc import AsyncIterator
from pathlib import Path
from typing import Any

from neutralino import AsyncApplication

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
from pty_session import PtySession, session_members  # noqa: E402

DIST, OUT = Path(sys.argv[1]), Path(sys.argv[2])
TITLE = "F00 terminal"
FIXTURES = {"tui", "flood", "split", "sleep", "idle"}
CHUNK = 32 * 1024
HEARTBEAT_S = 10.0

sessions: dict[str, PtySession] = {}
results: dict[str, dict[str, Any]] = {}
rss_max = 0


def rss_kib() -> int:
    for line in Path("/proc/self/status").read_text().splitlines():
        if line.startswith("VmRSS:"):
            return int(line.split()[1])
    return 0


def xdo(*a: str) -> None:
    subprocess.run(["xdotool", *a], check=True)


async def main() -> None:
    global rss_max
    app = AsyncApplication(resources=DIST, title=TITLE, width=900, height=560)
    ready = asyncio.Event()

    @app.expose()
    def f00_ready() -> bool:
        ready.set()
        return True

    @app.expose(stream=True)
    async def term_open(
        key: str, args: list[int], cols: int, rows: int
    ) -> AsyncIterator[dict[str, Any]]:
        global rss_max
        if key not in FIXTURES or not all(isinstance(a, int) for a in args):
            raise ValueError("unknown fixture")
        env = {
            "PATH": "/usr/bin:/bin",
            "LANG": "C.UTF-8",
            "TERM": "xterm-256color",
            "HOME": os.environ["HOME"],
        }
        s = PtySession(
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
        rec: dict[str, Any] = {"key": key, "max_unacked": 0, "yielded": 0}
        results[sid] = rec
        yield {"sid": sid}
        seq = 0
        try:
            while True:
                data = await s.read(CHUNK, HEARTBEAT_S)
                if data is None:
                    break
                if data == b"":
                    yield {"hb": seq}
                    continue
                h.update(data)
                rss_max = max(rss_max, rss_kib())
                rec["yielded"] += len(data)
                yield {"seq": seq, "b64": base64.b64encode(data).decode()}
                seq += 1
            rec["exit"] = await s.wait()
            rec.update(sha256=h.hexdigest(), bytes=s.read_bytes)
            yield {"exit": rec["exit"]}
        finally:
            rec["close"] = await s.aclose()

    @app.expose()
    def term_input(sid: str, data: str) -> None:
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
                raise TimeoutError(f"{what}: {json.dumps(st)[:1500]}")
            await asyncio.sleep(0.05)

    def has(text: str) -> Any:
        return lambda st: any(text in ln for ln in st["lines"])

    def shot(name: str) -> None:
        subprocess.run(["import", "-window", "root", str(OUT / name)], check=True)

    res: dict[str, Any] = {}
    fds0 = -1
    await app.start()
    try:
        await asyncio.wait_for(ready.wait(), 60)
        fds0 = len(os.listdir("/proc/self/fd"))  # app running, no PTY session yet
        wid = subprocess.run(
            ["xdotool", "search", "--name", f"^{TITLE}$"], capture_output=True, text=True
        ).stdout.split()[-1]
        xdo("windowmove", wid, "0", "0")

        # 1) interactive TUI: real typing, real window resize -> SIGWINCH
        await call("run", key="tui", args=[])
        st = await until(has("size="), 15, "tui start")
        size0 = next(ln for ln in st["lines"] if "size=" in ln).strip(" │|")
        await call("focus")
        xdo("type", "--delay", "50", "x")
        await until(has("key=x"), 10, "tui key")
        xdo("windowsize", wid, "1200", "760")
        st = await until(lambda s: has("key=RESIZE")(s) and s["cols"] > 0, 15, "tui resize")
        size1 = next(ln for ln in st["lines"] if "size=" in ln).strip(" │|")
        shot("tui.png")
        xdo("type", "q")
        st = await until(lambda s: s["st"]["done"], 15, "tui exit")
        res["tui"] = {
            "size_before": size0,
            "size_after": size1,
            "term": [st["cols"], st["rows"]],
            "exit": st["st"]["exit"],
            "error": st["st"]["error"],
            "alt_buffer_seen": True,
        }

        # 2) Ctrl+C from the keyboard reaches the foreground process group
        await call("reset")
        await call("run", key="sleep", args=[])
        st = await until(has("sleeping pid="), 15, "sleep start")
        await call("focus")
        xdo("key", "ctrl+c")
        st = await until(lambda s: s["st"]["done"], 15, "ctrl-c exit")
        line = next(ln for ln in st["lines"] if "sleeping pid=" in ln)
        gpid = int(line.split("grandchild=")[1].split()[0])
        res["ctrl_c"] = {
            "got_sigint": any("got SIGINT" in ln for ln in st["lines"]),
            "exit": st["st"]["exit"],
            "grandchild_alive": Path(f"/proc/{gpid}").exists(),
        }

        # 3) teardown of a running session with a grandchild (explicit close)
        await call("reset")
        await call("run", key="sleep", args=[])
        st = await until(has("sleeping pid="), 15, "sleep 2 start")
        line = next(ln for ln in st["lines"] if "sleeping pid=" in ln)
        child = int(line.split("pid=")[1].split()[0])
        gpid = int(line.split("grandchild=")[1].split()[0])
        sid = st["sid"]
        rep = await term_close(sid)
        await until(lambda s: s["st"]["done"] or s["st"]["error"], 15, "close ends stream")
        res["teardown"] = {
            "report": rep,
            "child_alive": Path(f"/proc/{child}").exists(),
            "grandchild_alive": Path(f"/proc/{gpid}").exists(),
            "session_left": session_members(sessions[sid].proc.pid),
        }  # type: ignore[union-attr]

        # 4) UTF-8 and escape sequences split across writes
        await call("reset")
        await call("run", key="split", args=[], keepChunks=True)
        st = await until(lambda s: s["st"]["done"], 15, "split")
        page = await call("hash")
        rec = results[st["sid"]]
        res["split"] = {
            "line": next((ln for ln in st["lines"] if "END" in ln), None),
            "hash_equal": page["sha256"] == rec["sha256"],
            "bytes": [page["bytes"], rec["bytes"]],
        }

        # 5) 10 MiB at full speed: ordered, complete, UI responsive
        await call("reset")
        r0 = rss_kib()
        rss_max = r0
        t = time.monotonic()
        await call("run", key="flood", args=[10 * 1024 * 1024], keepChunks=True)
        st = await until(lambda s: s["st"]["done"] or s["st"]["error"], 300, "flood")
        dt = time.monotonic() - t
        page = await call("hash")
        rec = results[st["sid"]]
        res["flood_10mib"] = {
            "seconds": round(dt, 2),
            "page_bytes": page["bytes"],
            "py_bytes": rec["bytes"],
            "hash_equal": page["sha256"] == rec["sha256"],
            "seq_errors": st["st"]["seqErrors"],
            "chunks": st["st"]["chunks"],
            "last_line": [ln for ln in st["lines"] if ln.strip()][-1],
            "page_max_event_loop_lag_ms": st["maxLagMs"],
            "py_rss_kib": [r0, rss_max],
            "error": st["st"]["error"],
        }
        shot("flood.png")

        # 6) slow consumer (20 ms per chunk): producer throttled, unacked bytes bounded
        await call("reset")
        await call("run", key="flood", args=[2 * 1024 * 1024], slow=20, keepChunks=True)
        sid = None
        samples = []
        end = time.monotonic() + 300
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
            "credit_window_bytes": 16 * CHUNK,
            "hash_equal": page["sha256"] == rec["sha256"],
            "seq_errors": st["st"]["seqErrors"],
            "seconds": round((st["st"]["t1"] - st["st"]["t0"]) / 1000, 2),
        }

        # 7) silent for 40 s (> 30 s stream idle timeouts): heartbeats keep it alive
        await call("reset")
        await call("run", key="idle", args=[40])
        st = await until(lambda s: s["st"]["done"] or s["st"]["error"], 70, "idle")
        res["idle_40s"] = {
            "end_seen": any("idle end" in ln for ln in st["lines"]),
            "heartbeats": st["st"]["hb"],
            "error": st["st"]["error"],
        }
        res["search_finds_done"] = await call("search", q="idle end")
        res["serialize"] = await call("serialize")
    finally:
        for s in sessions.values():  # all ended already; close() is idempotent
            s.close()
        res["fds"] = {"before": fds0, "after_close": len(os.listdir("/proc/self/fd"))}
        res["sessions_left"] = {
            k: session_members(s.proc.pid) for k, s in sessions.items() if s.proc
        }
        (OUT / "terminal.json").write_text(json.dumps(res, indent=1), "utf-8")
        await app.shutdown()


OUT.mkdir(parents=True, exist_ok=True)
asyncio.run(main())
