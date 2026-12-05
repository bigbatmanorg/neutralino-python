"""P00 probe: exit semantics and command allow-list tokenisation.

Run: uv run python tools/probe/probe_exit.py  -> reports/p00-probe-exit.json

Headless trials use browser mode (127.0.0.1, xdg-open stubbed by
harness.child_env), never cloud mode: cloud binds 0.0.0.0, which upstream does
not let us restrict, and would offer the native API and exec to the network.
"""

from __future__ import annotations

import asyncio
import json
import subprocess
import sys
import time
import uuid
from pathlib import Path
from typing import Any

from websockets.asyncio.client import connect
from websockets.exceptions import ConnectionClosed

sys.path.insert(0, str(Path(__file__).parent))
from harness import (
    HEADLESS_MODE,
    REPO,
    App,
    base_config,
    child_env,
    crash_probes_allowed,
    temp_root,
    xvfb,
)

EXT_ID = "org.neutralinopython.probe.backend"
out: dict[str, Any] = {}


async def exit_trial(
    display: str, mode: str, code: int, frontend_exit: bool = False
) -> dict[str, Any]:
    with temp_root() as root:
        cfg = base_config(defaultMode=mode)
        if mode != "window":
            cfg["modes"] = {}
        app = App(root=root, config=cfg)
        app.write()
        if frontend_exit:
            (root / "resources" / "index.html").write_text(
                "<!doctype html><script src='/neutralino.js'></script><script>"
                "Neutralino.init();Neutralino.events.on('ready',()=>{"
                f"setTimeout(()=>Neutralino.app.exit({code}),1500)}});</script>",
                encoding="utf-8",
                newline="\n",
            )
        app.start(child_env(display))
        try:
            auth = app.wait_auth()
            u = (
                f"ws://127.0.0.1:{auth['nlPort']}?extensionId={EXT_ID}"
                f"&connectToken={auth['nlConnectToken']}"
            )
            ws = await connect(u, open_timeout=5)
            await asyncio.sleep(1.0)
            t0 = time.monotonic()
            got_response = False
            close_code: Any = None
            if not frontend_exit:
                await ws.send(
                    json.dumps(
                        {
                            "id": str(uuid.uuid4()),
                            "method": "app.exit",
                            "accessToken": auth["nlToken"],
                            "data": {"code": code},
                        }
                    )
                )
            try:
                while True:
                    msg = json.loads(await asyncio.wait_for(ws.recv(), 15))
                    if msg.get("method") == "app.exit":
                        got_response = True
            except ConnectionClosed as e:
                close_code = e.rcvd.code if e.rcvd else "no close frame"
            except TimeoutError:
                close_code = "timeout"
            assert app.proc is not None
            try:
                rc: Any = app.proc.wait(15)
            except subprocess.TimeoutExpired:
                rc = "still running"
            return {
                "response_received": got_response,
                "socket_close": close_code,
                "exit_code": rc,
                "seconds": round(time.monotonic() - t0, 2),
                "stderr_tail": app.stderr_path.read_text(encoding="utf-8")[-300:],
            }
        finally:
            app.stop()


async def command_allow_list(display: str) -> dict[str, Any]:
    with temp_root() as root:
        cfg = base_config(defaultMode=HEADLESS_MODE, commandAllowList=["echo"])
        cfg["modes"] = {}
        app = App(root=root, config=cfg)
        app.write()
        app.start(child_env(display))
        res: dict[str, Any] = {}
        try:
            auth = app.wait_auth()
            u = (
                f"ws://127.0.0.1:{auth['nlPort']}?extensionId={EXT_ID}"
                f"&connectToken={auth['nlConnectToken']}"
            )
            async with connect(u, open_timeout=5) as ws:
                for cmd in ["echo ok; echo chained", "echo $(echo subst)", "/bin/echo x", "ECHO x"]:
                    await ws.send(
                        json.dumps(
                            {
                                "id": "c",
                                "method": "os.execCommand",
                                "accessToken": auth["nlToken"],
                                "data": {"command": cmd},
                            }
                        )
                    )
                    while True:
                        m = json.loads(await ws.recv())
                        if m.get("id") == "c":
                            res[cmd] = m["data"]
                            break
        finally:
            app.stop()
        return res


async def main() -> None:
    with xvfb() as x:
        if crash_probes_allowed():
            out["window_mode_exit_from_extension"] = [
                await exit_trial(x.display, "window", 7) for _ in range(2)
            ]
            out["window_mode_exit_from_frontend"] = await exit_trial(
                x.display, "window", 5, frontend_exit=True
            )
        out[f"{HEADLESS_MODE}_mode_exit_from_extension"] = await exit_trial(
            x.display, HEADLESS_MODE, 7
        )
        out["command_allow_list_echo"] = await command_allow_list(x.display)
    target = REPO / "reports" / "p00-probe-exit.json"
    if target.exists() and not crash_probes_allowed():
        previous = json.loads(target.read_text(encoding="utf-8"))
        merged = {k: v for k, v in previous.items() if k.startswith("window_mode")}
        merged.update(out)
        out.clear()
        out.update(merged)
    target.write_text(json.dumps(out, indent=2) + "\n", encoding="utf-8", newline="\n")
    print(json.dumps(out, indent=2))


if __name__ == "__main__":
    asyncio.run(main())
