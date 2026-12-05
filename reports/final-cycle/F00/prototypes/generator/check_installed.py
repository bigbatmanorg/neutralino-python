"""F00-03: check a generated app installed from its wheel (no checkout on sys.path).

Run with the CONSUMER venv's python, cwd an empty directory, inside a private
display env (see ../xdisplay.py) or in the Windows desktop session:
    python -I check_installed.py OUT_DIR TITLE CONSOLE_SCRIPT
A) the console script starts, its window has the packaged title and an icon;
B) the generated page from the installed package, driven by real clicks
   (osinput), calls the user's function through the generated binding.
"""

from __future__ import annotations

import asyncio
import json
import subprocess
import sys
import time
from pathlib import Path

OUT = Path(sys.argv[1])
OUT.mkdir(parents=True, exist_ok=True)
TITLE = sys.argv[2]
SCRIPT = sys.argv[3]
HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent))
from osinput import WIN, Window  # noqa: E402

res: dict[str, object] = {
    "sys_path_has_checkout": any(
        "neutralino-python/src" in p.replace("\\", "/") or p.endswith("repo\\src") for p in sys.path
    ),
    "platform": sys.platform,
}


def find_window(title: str, timeout: float = 40) -> Window | None:
    try:
        return Window(title, timeout)
    except TimeoutError:
        return None


def has_icon(win: Window) -> tuple[bool, str]:
    """Linux: _NET_WM_ICON on any X window with the title (GTK makes several; same
    approach as tests/support/apps.py:wait_x11_icon). Windows: WM_GETICON/class icon."""
    if WIN:
        import ctypes

        u = ctypes.WinDLL("user32")
        u.SendMessageW.restype = ctypes.c_void_p
        u.SendMessageW.argtypes = [
            ctypes.c_void_p,
            ctypes.c_uint,
            ctypes.c_size_t,
            ctypes.c_ssize_t,
        ]
        u.GetClassLongPtrW.restype = ctypes.c_void_p
        u.GetClassLongPtrW.argtypes = [ctypes.c_void_p, ctypes.c_int]
        big = u.SendMessageW(win.handle, 0x007F, 1, 0)  # WM_GETICON, ICON_BIG
        small = u.SendMessageW(win.handle, 0x007F, 0, 0)  # ICON_SMALL
        cls = u.GetClassLongPtrW(win.handle, -14)  # GCLP_HICON
        return bool(big or small or cls), f"big={big} small={small} class={cls}"
    ids = subprocess.run(
        ["xdotool", "search", "--name", f"^{TITLE}$"], capture_output=True, text=True
    ).stdout.split()
    for i in ids:
        icon = subprocess.run(
            ["xprop", "-id", i, "_NET_WM_ICON"], capture_output=True, text=True
        ).stdout
        if "not found" not in icon and "=" in icon:
            return True, icon[:80]
    return False, ""


# A) console script
proc = subprocess.Popen([SCRIPT], stdout=subprocess.PIPE, stderr=subprocess.STDOUT)
win = None
try:
    win = find_window(TITLE)
    res["console_window"] = bool(win)
    if win:
        end = time.monotonic() + 5
        res["icon_set"] = False
        while time.monotonic() < end and not res["icon_set"]:
            res["icon_set"], res["icon_detail"] = has_icon(win)
            time.sleep(0.1)
        win.activate()  # Windows: topmost, so the screenshot shows this window
        time.sleep(1.5)  # paint; evidence screenshot only
        win.screenshot(OUT / "installed-console.png")
finally:  # always stop the app, also when a step above fails
    proc.terminate()
    try:
        rc = proc.wait(timeout=20)
    except subprocess.TimeoutExpired:
        proc.kill()
        rc = proc.wait()
    res["console_exit"] = rc
end = time.monotonic() + 10
while Window._find(TITLE) and time.monotonic() < end:
    time.sleep(0.1)
res["window_gone_after_stop"] = not Window._find(TITLE)
if WIN and not res["window_gone_after_stop"]:  # cleanup: ask the leftover window to close
    import ctypes

    ctypes.WinDLL("user32").PostMessageW(win.handle if win else None, 0x0010, 0, 0)  # WM_CLOSE
res["console_output_tail"] = (proc.stdout.read() if proc.stdout else b"").decode(errors="replace")[
    -800:
]


# B) generated page + binding, real clicks
async def binding() -> None:
    import demo_app.ui.main as page

    from neutralino import ui

    res["page_module"] = page.__file__
    app = ui.AsyncApplication(title="F00 binding", width=700, height=500)
    app.page("/")(page.build_main)
    app.add_js_module("probe.mjs")
    await app.start()
    bwin = None
    try:
        w = await app.wait_for_window(timeout=60)
        s = w.session
        assert s is not None

        async def call(op: str, **kw: object) -> object:
            end = time.monotonic() + 20
            while True:
                try:
                    return await s.endpoint.invoke(f"f00.{op}", kw, peer=s.peer, timeout=10)
                except Exception:
                    if time.monotonic() > end:
                        raise
                    await asyncio.sleep(0.1)

        bwin = find_window("F00 binding")
        assert bwin
        bwin.activate()
        res["before"] = await call("text", match="Ready")

        async def click(label: str) -> None:
            r = await call("rect", label=label)
            bwin.click(r["x"], r["y"])  # type: ignore[index]

        await click("Run report")
        res["after_click"] = await call("waitText", prefix="Report:")
        await click("Include details")
        await click("Run report")
        res["after_details"] = await call("waitText", prefix="Report: all records (details")
    finally:
        if bwin:
            bwin.screenshot(OUT / "installed-binding.png")
        (OUT / "installed.json").write_text(json.dumps(res, indent=1), "utf-8")
        await app.shutdown()


asyncio.run(binding())
(OUT / "installed.json").write_text(json.dumps(res, indent=1), "utf-8")
print(json.dumps(res, indent=1))
