"""F02C Windows streaming check: StreamingMarkdown, StreamingText and LogViewer in
a real WebView2 window, fed by the streaming chat pattern's SSE client against
its local fake OpenAI-compatible endpoint.

    python streaming_check.py WORK

Run it from a repository checkout with the repository's own environment
(``uv run --extra streaming python reports/windows-desktop/streaming_check.py WORK``)
in a desktop session: it opens a window. Python checks the components' state
(text equal to the source, status, record counts); the screenshots in
WORK/shots show what the page rendered and are read by a person. Prints one
``CHECK name: PASS|FAIL detail`` line per check and ``RESULT n/m``.
"""

from __future__ import annotations

import json
import os
import subprocess
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from terminal_check import check, neu_windows, results, shot, u, until  # noqa: E402

REPO = Path(__file__).resolve().parents[2]

APP = r'''"""Streaming check app (F02C Windows check)."""

from __future__ import annotations

import asyncio
import json
import os
import sys
import threading
import time
from pathlib import Path

sys.path.insert(0, os.environ["STREAMCHECK_PATTERNS"])
import streaming_chat as ex  # noqa: E402

from neutralino import ui  # noqa: E402

OUT = Path(os.environ["STREAMCHECK_OUT"])
app = ui.Application(title="Streaming check", width=1000, height=820)
_started = False
TEXT = "".join(f"line {i:04d} é 中文 😀\n" for i in range(2000))


@app.page("/")
def home() -> None:
    global _started
    ui.Title("Streaming check", order=4)
    md = ui.StreamingMarkdown(height=330)
    text = ui.StreamingText(height=90, monospace=True)
    failed = ui.StreamingText(height=40)
    log = ui.LogViewer(height=200, max_records=5000)
    if _started:
        return
    _started = True

    def work() -> None:
        async def go() -> None:
            server = await asyncio.start_server(ex.fake_api, "127.0.0.1", 0)
            port = server.sockets[0].getsockname()[1]
            url = f"http://127.0.0.1:{port}/v1/chat/completions"
            await asyncio.sleep(2)  # let the page connect first: it then sees every frame
            t0 = time.monotonic()
            await ex.ask(url, "hi", md.append, delay=0.003)
            md.finish()
            seconds = time.monotonic() - t0
            for i in range(0, len(TEXT), 7):
                text.append(TEXT[i : i + 7])
            text.finish()
            failed.append("partial answer")
            failed.fail("upstream broke")
            log.extend(
                {"message": f"record {i}", "level": ("info", "warning", "error")[i % 3],
                 "source": f"s{i % 4}"}
                for i in range(20000)
            )
            server.close()
            OUT.write_text(json.dumps({
                "md_status": md.status, "md_equal": md.markdown == ex.ANSWER,
                "seconds": round(seconds, 3), "text_equal": text.text == TEXT,
                "failed_status": failed.status, "log_total": log.total,
                "log_dropped": log.dropped,
            }), encoding="utf-8")

        asyncio.run(go())

    threading.Thread(target=work, daemon=True).start()


app.run()
'''


def main() -> int:
    work = Path(sys.argv[1]).resolve()
    shots = work / "shots"
    shots.mkdir(parents=True, exist_ok=True)
    out = work / "state.json"
    out.unlink(missing_ok=True)
    (work / "app.py").write_text(APP, encoding="utf-8")
    env = {
        **os.environ,
        "STREAMCHECK_OUT": str(out),
        "STREAMCHECK_PATTERNS": str(REPO / "examples" / "patterns"),
    }
    proc = subprocess.Popen([sys.executable, str(work / "app.py")], cwd=work, env=env)
    try:
        h = until(lambda: (neu_windows() or [0])[0], "the app window", timeout=90)
        u.SetForegroundWindow(h)
        state = json.loads(
            str(until(lambda: out.is_file() and out.read_text("utf-8"), "state", 120))
        )
        check(
            "markdown answer complete",
            state["md_status"] == "finished" and state["md_equal"],
            f"{state['seconds']} s",
        )
        check("streaming text complete", state["text_equal"])
        check("fail() shown as failed", state["failed_status"] == "failed")
        check(
            "log retention counted",
            (state["log_total"], state["log_dropped"]) == (5000, 15000),
            f"{state['log_total']} kept, {state['log_dropped']} dropped",
        )
        time.sleep(2)  # the page's last frames and the log query
        shot(shots / "01-streaming.png")
        check("screenshot taken", (shots / "01-streaming.png").is_file())
        u.PostMessageW(h, 0x0010, 0, 0)  # WM_CLOSE
        code = proc.wait(timeout=30)
        check("app exits on close", code == 0, f"exit {code}")
    except Exception as exc:  # noqa: BLE001 - reported as a failed check
        check("run", False, f"{type(exc).__name__}: {exc}")
        shot(shots / "99-failure.png")
        if proc.poll() is None:
            subprocess.run(["taskkill", "/T", "/F", "/PID", str(proc.pid)], capture_output=True)
    passed = sum(ok for _, ok, _ in results)
    print(f"RESULT {passed}/{len(results)}", flush=True)
    return 0 if passed == len(results) else 1


if __name__ == "__main__":
    raise SystemExit(main())
