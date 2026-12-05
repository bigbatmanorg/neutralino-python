"""Windows 11 check of the native features the Linux harness cannot cover here.

Drives the stock runtime from the working tree: clipboard, notification, tray,
message box and file/folder dialogs (each dialog is found by title through
Win32 and answered programmatically), window icon. Screenshots go to argv[1].
"""
from __future__ import annotations

import asyncio
import ctypes
import ctypes.wintypes as wt
import json
import struct
import subprocess
import sys
import threading
import time
import zlib
from pathlib import Path

from neutralino import AsyncApplication

OUT = Path(sys.argv[1])
OUT.mkdir(parents=True, exist_ok=True)
user32 = ctypes.windll.user32
# 64-bit handles: without argtypes ctypes passes them as 32-bit ints.
user32.GetWindowThreadProcessId.argtypes = [wt.HWND, ctypes.POINTER(wt.DWORD)]
user32.IsWindowVisible.argtypes = [wt.HWND]
user32.GetWindowTextW.argtypes = [wt.HWND, wt.LPWSTR, ctypes.c_int]
user32.GetClassNameW.argtypes = [wt.HWND, wt.LPWSTR, ctypes.c_int]
user32.PostMessageW.argtypes = [wt.HWND, wt.UINT, wt.WPARAM, wt.LPARAM]
user32.SendMessageW.argtypes = [wt.HWND, wt.UINT, wt.WPARAM, wt.LPARAM]
user32.SendMessageW.restype = ctypes.c_ssize_t
user32.FindWindowExW.argtypes = [wt.HWND, wt.HWND, wt.LPCWSTR, wt.LPCWSTR]
user32.FindWindowExW.restype = wt.HWND
user32.EnumChildWindows.argtypes = [wt.HWND, ctypes.c_void_p, wt.LPARAM]
results: dict[str, object] = {}
WM_COMMAND, WM_CLOSE, WM_SETTEXT, WM_GETICON = 0x0111, 0x0010, 0x000C, 0x007F
IDOK, BM_CLICK = 1, 0x00F5
user32.GetDlgItem.argtypes = [wt.HWND, ctypes.c_int]
user32.GetDlgItem.restype = wt.HWND


def png(path: Path, rgb: tuple[int, int, int], size: int = 32) -> Path:
    def chunk(kind: bytes, data: bytes) -> bytes:
        body = kind + data
        return struct.pack(">I", len(data)) + body + struct.pack(">I", zlib.crc32(body))

    rows = (b"\x00" + bytes((*rgb, 255)) * size) * size
    path.write_bytes(b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", struct.pack(">IIBBBBB", size, size, 8, 6, 0, 0, 0))
                     + chunk(b"IDAT", zlib.compress(rows)) + chunk(b"IEND", b""))
    return path


def screenshot(name: str) -> None:
    ps = (
        "Add-Type -AssemblyName System.Windows.Forms,System.Drawing;"
        "Add-Type -Name D -Namespace W -MemberDefinition '[DllImport(\"user32.dll\")] public static extern bool SetProcessDPIAware();';[void][W.D]::SetProcessDPIAware();"
        "$b=[System.Windows.Forms.Screen]::PrimaryScreen.Bounds;"
        "$i=New-Object System.Drawing.Bitmap $b.Width,$b.Height;"
        "$g=[System.Drawing.Graphics]::FromImage($i);$g.CopyFromScreen($b.Location,[System.Drawing.Point]::Empty,$b.Size);"
        f"$i.Save('{OUT / name}')"
    )
    subprocess.run(["powershell", "-NoProfile", "-Command", ps], check=True)


def windows_of(pid: int) -> list[tuple[int, str, str]]:
    found: list[tuple[int, str, str]] = []
    proto = ctypes.WINFUNCTYPE(wt.BOOL, wt.HWND, wt.LPARAM)

    def cb(hwnd: int, _: int) -> bool:
        p = wt.DWORD()
        user32.GetWindowThreadProcessId(hwnd, ctypes.byref(p))
        if p.value == pid and user32.IsWindowVisible(hwnd):
            t = ctypes.create_unicode_buffer(256)
            c = ctypes.create_unicode_buffer(256)
            user32.GetWindowTextW(hwnd, t, 256)
            user32.GetClassNameW(hwnd, c, 256)
            found.append((hwnd, t.value, c.value))
        return True

    user32.EnumWindows(proto(cb), 0)
    return found


def answer(pid: int, title: str, action, deadline: float = 15.0) -> threading.Thread:
    """Wait for a visible window titled ``title`` of ``pid``, then run ``action(hwnd)``."""

    def run() -> None:
        end = time.monotonic() + deadline
        while time.monotonic() < end:
            for hwnd, t, cls in windows_of(pid):
                if t == title:
                    results[f"seen:{title}"] = cls
                    time.sleep(0.8)
                    screenshot(f"{title.replace(' ', '_')}.png")
                    action(hwnd)
                    return
            time.sleep(0.1)
        results[f"seen:{title}"] = None

    th = threading.Thread(target=run, daemon=True)
    th.start()
    return th


def press(label: str):
    """Click the descendant Button whose text (without &) is ``label``."""

    def act(hwnd: int) -> None:
        proto = ctypes.WINFUNCTYPE(wt.BOOL, wt.HWND, wt.LPARAM)
        found: list[int] = []

        def cb(h: int, _: int) -> bool:
            c = ctypes.create_unicode_buffer(64)
            t = ctypes.create_unicode_buffer(64)
            user32.GetClassNameW(h, c, 64)
            user32.GetWindowTextW(h, t, 64)
            if c.value == "Button" and t.value.replace("&", "") == label:
                found.append(h)
            return True

        cbp = proto(cb)
        user32.EnumChildWindows(hwnd, ctypes.cast(cbp, ctypes.c_void_p), 0)
        results[f"button {label}"] = bool(found)
        if found:
            user32.PostMessageW(found[0], BM_CLICK, 0, 0)

    return act


def type_name_and_ok(text: str, label: str):
    def act(hwnd: int) -> None:
        # The file name box of the common item dialog: the first Edit under a ComboBoxEx32.
        edit = 0
        combo = user32.FindWindowExW(hwnd, 0, "ComboBoxEx32", None)
        if combo:
            edit = user32.FindWindowExW(user32.FindWindowExW(combo, 0, "ComboBox", None), 0, "Edit", None)
        if not edit:
            proto = ctypes.WINFUNCTYPE(wt.BOOL, wt.HWND, wt.LPARAM)
            found: list[int] = []

            def cb(h: int, _: int) -> bool:
                c = ctypes.create_unicode_buffer(64)
                user32.GetClassNameW(h, c, 64)
                if c.value == "Edit" and user32.IsWindowVisible(h):
                    found.append(h)
                return True

            cbp = proto(cb)
            user32.EnumChildWindows(hwnd, ctypes.cast(cbp, ctypes.c_void_p), 0)
            edit = found[0] if found else 0
        results[f"edit:{text}"] = bool(edit)
        buf = ctypes.create_unicode_buffer(text)
        user32.SendMessageW(edit, WM_SETTEXT, 0, ctypes.addressof(buf))
        time.sleep(0.3)
        press(label)(hwnd)

    return act


async def step(name: str, coro) -> object:
    try:
        r = await asyncio.wait_for(coro, 30)
        results[name] = r
    except Exception as e:  # recorded, not hidden
        results[name] = f"ERROR {type(e).__name__}: {e}"
    return results[name]


async def main() -> None:
    work = OUT / "work"
    work.mkdir(exist_ok=True)
    existing = work / "pick-me.txt"
    existing.write_text("x")
    icon = png(work / "app.png", (220, 38, 38), 256)
    tray = png(work / "tray.png", (22, 163, 74))
    app = AsyncApplication(mode="window", title="NP Windows check", icon=str(icon),
                           window_options={"width": 640, "height": 400}, native_allow_list=["clipboard.*", "os.*", "window.*", "app.*", "events.*"])
    await app.start()
    n = app.client
    pid = app.process.pid  # type: ignore[union-attr]

    # Clipboard
    await step("clipboard.write_text", n.clipboard.write_text("neutralino ✓ Windows"))
    await step("clipboard.read_text", n.clipboard.read_text())
    await step("clipboard.get_format(text)", n.clipboard.get_format())
    await step("clipboard.write_html", n.clipboard.write_html("<b>bold</b>"))
    await step("clipboard.read_html", n.clipboard.read_html())
    await step("clipboard.clear", n.clipboard.clear())
    await step("clipboard.read_text(after clear)", n.clipboard.read_text())

    # Window icon (taskbar uses the window's big icon)
    await asyncio.sleep(1)
    hwnds = windows_of(pid)
    results["windows"] = [(t, c) for _, t, c in hwnds]
    main_hwnd = next((h for h, t, _ in hwnds if t == "NP Windows check"), 0)
    results["WM_GETICON big"] = bool(user32.SendMessageW(main_hwnd, WM_GETICON, 1, 0)) if main_hwnd else None
    results["WM_GETICON small"] = bool(user32.SendMessageW(main_hwnd, WM_GETICON, 0, 0)) if main_hwnd else None

    # Tray and notification
    tray_clicks: list[object] = []
    n.events.on("trayMenuItemClicked", lambda e: tray_clicks.append(e.data))
    await step("os.set_tray", n.os.set_tray(icon=str(tray), menu_items=[{"id": "a", "text": "Item A"}]))
    await step("os.show_notification", n.os.show_notification("NP check", "Notification from the Windows check"))
    await asyncio.sleep(1.5)
    screenshot("tray_and_notification.png")

    # Message boxes
    th = answer(pid, "NP box ok", press("OK"))
    await step("os.show_message_box OK", n.os.show_message_box("NP box ok", "Press OK", "OK"))
    th.join(1)
    th = answer(pid, "NP box yesno", press("No"))
    await step("os.show_message_box YES_NO pressed No", n.os.show_message_box("NP box yesno", "Closed", "YES_NO", "QUESTION"))
    th.join(1)

    # File dialogs
    th = answer(pid, "NP open", type_name_and_ok(str(existing), "Open"))
    await step("os.show_open_dialog pick", n.os.show_open_dialog("NP open", default_path=str(work)))
    th.join(1)
    th = answer(pid, "NP open cancel", press("Cancel"))
    await step("os.show_open_dialog cancel", n.os.show_open_dialog("NP open cancel", multi_selections=True,
                                                                   filters=[{"name": "Text", "extensions": ["txt"]}]))
    th.join(1)
    target = work / "saved.txt"
    th = answer(pid, "NP save", type_name_and_ok(str(target), "Save"))
    await step("os.show_save_dialog pick", n.os.show_save_dialog("NP save", default_path=str(work)))
    th.join(1)
    th = answer(pid, "NP folder", press("Cancel"))
    await step("os.show_folder_dialog cancel", n.os.show_folder_dialog("NP folder", default_path=str(work)))
    th.join(1)

    await step("tray clicks seen", asyncio.sleep(0, result=tray_clicks))
    t0 = time.monotonic()
    await app.shutdown()
    results["shutdown seconds"] = round(time.monotonic() - t0, 2)
    results["exit code"] = app.process.exit_code if app.process else None  # type: ignore[union-attr]
    results["expect"] = {"existing": str(existing), "target": str(target)}


asyncio.run(main())
(OUT / "results.json").write_text(json.dumps(results, indent=1, ensure_ascii=False, default=str), encoding="utf-8")
