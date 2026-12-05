"""Which window owns the tray icon, and does a menu click reach Python?"""
import asyncio, ctypes, ctypes.wintypes as wt, sys, time
from neutralino import AsyncApplication
u, sh = ctypes.windll.user32, ctypes.windll.shell32
class NII(ctypes.Structure):
    _fields_ = [("cbSize", wt.DWORD), ("hWnd", wt.HWND), ("uID", wt.UINT), ("guid", ctypes.c_byte * 16)]
sh.Shell_NotifyIconGetRect.argtypes = [ctypes.POINTER(NII), ctypes.POINTER(wt.RECT)]
for f, a in {"GetWindowThreadProcessId": [wt.HWND, ctypes.POINTER(wt.DWORD)], "GetClassNameW": [wt.HWND, wt.LPWSTR, ctypes.c_int],
             "PostMessageW": [wt.HWND, wt.UINT, wt.WPARAM, wt.LPARAM], "IsWindowVisible": [wt.HWND]}.items():
    getattr(u, f).argtypes = a
P = ctypes.WINFUNCTYPE(wt.BOOL, wt.HWND, wt.LPARAM)
def neu_windows():
    out = []
    def cb(h, _):
        c = ctypes.create_unicode_buffer(64); u.GetClassNameW(h, c, 64)
        p = wt.DWORD(); u.GetWindowThreadProcessId(h, ctypes.byref(p))
        if c.value in ("Neutralinojs_webview", "#32768"): out.append((h, c.value, p.value, bool(u.IsWindowVisible(h))))
        return True
    u.EnumWindows(P(cb), 0); return out
def has_icon(h):
    n = NII(); n.cbSize = ctypes.sizeof(NII); n.hWnd = h; n.uID = 1000; r = wt.RECT()
    return sh.Shell_NotifyIconGetRect(ctypes.byref(n), ctypes.byref(r)) == 0
def key(vk):
    u.keybd_event(vk, 0, 0, 0); u.keybd_event(vk, 0, 2, 0)
async def main():

    from pathlib import Path
    icon = Path(sys.argv[1]) / "work" / "tray.png"
    app = AsyncApplication(mode="window", title="NP tray", window_options={"width": 300, "height": 200}, native_allow_list=["os.*", "window.*"])
    await app.start(); pid = app.process.pid
    before = {h: has_icon(h) for h, c, p, v in neu_windows() if c == "Neutralinojs_webview"}
    clicks = []
    app.client.events.on("trayMenuItemClicked", lambda e: clicks.append(e.data))
    if "--focus" in sys.argv: await app.client.window.focus(); await asyncio.sleep(0.3)
    await app.client.os.set_tray(icon=str(icon), menu_items=[{"id": "a", "text": "Item A"}, {"id": "b", "text": "Item B"}])
    await asyncio.sleep(0.5)
    rows = [(h, p == pid, before.get(h), has_icon(h)) for h, c, p, v in neu_windows() if c == "Neutralinojs_webview"]
    print("windows (hwnd, ours, icon before, icon after):", rows)
    ours = next(h for h, c, p, v in neu_windows() if c == "Neutralinojs_webview" and p == pid)
    if has_icon(ours):
        u.PostMessageW(ours, 0x0400 + 2, 1000, 0x0202)  # the shell's left-click on our icon
        for _ in range(50):
            if any(c == "#32768" and v and p == pid for h, c, p, v in neu_windows()): break
            await asyncio.sleep(0.1)
        print("menu shown:", any(c == "#32768" and v and p == pid for h, c, p, v in neu_windows()))
        key(0x28); key(0x28); key(0x0D)  # Down, Down, Enter -> Item B
        for _ in range(30):
            if clicks: break
            await asyncio.sleep(0.1)
    print("trayMenuItemClicked:", clicks)
    await app.shutdown(); print("exit", app.process.exit_code)
asyncio.run(main())
