"""Real OS input and screenshots for the F00 probes, Linux (X11) and Windows.

Linux: xdotool (XTEST, i.e. real input events) and ImageMagick ``import`` on the
private Xvfb display. Windows: Win32 ``SendInput`` (real input through the
system input queue, the same path as a physical device) and a GDI screen copy
through PowerShell/System.Drawing; must run in the interactive desktop session.
Coordinates passed in are CSS pixels relative to the window's client area.
"""

from __future__ import annotations

import subprocess
import sys
import time
from pathlib import Path

WIN = sys.platform == "win32"

if WIN:
    import ctypes
    from ctypes import wintypes

    user32 = ctypes.WinDLL("user32", use_last_error=True)
    user32.SetProcessDpiAwarenessContext.restype = wintypes.BOOL
    user32.SetProcessDpiAwarenessContext(ctypes.c_void_p(-4))  # per-monitor v2
    user32.FindWindowW.restype = wintypes.HWND
    user32.FindWindowW.argtypes = [wintypes.LPCWSTR, wintypes.LPCWSTR]
    user32.GetDpiForWindow.argtypes = [wintypes.HWND]
    user32.GetDpiForWindow.restype = wintypes.UINT
    user32.GetForegroundWindow.restype = wintypes.HWND
    user32.WindowFromPoint.argtypes = [wintypes.POINT]
    user32.WindowFromPoint.restype = wintypes.HWND
    user32.GetAncestor.argtypes = [wintypes.HWND, wintypes.UINT]
    user32.GetAncestor.restype = wintypes.HWND
    user32.SetWindowPos.argtypes = (
        [wintypes.HWND, wintypes.HWND] + [ctypes.c_int] * 4 + [wintypes.UINT]
    )

    ULONG_PTR = ctypes.c_size_t

    class MOUSEINPUT(ctypes.Structure):
        _fields_ = [
            ("dx", wintypes.LONG),
            ("dy", wintypes.LONG),
            ("mouseData", wintypes.DWORD),
            ("dwFlags", wintypes.DWORD),
            ("time", wintypes.DWORD),
            ("dwExtraInfo", ULONG_PTR),
        ]

    class KEYBDINPUT(ctypes.Structure):
        _fields_ = [
            ("wVk", wintypes.WORD),
            ("wScan", wintypes.WORD),
            ("dwFlags", wintypes.DWORD),
            ("time", wintypes.DWORD),
            ("dwExtraInfo", ULONG_PTR),
        ]

    class _U(ctypes.Union):
        _fields_ = [("mi", MOUSEINPUT), ("ki", KEYBDINPUT), ("pad", ctypes.c_byte * 32)]

    class INPUT(ctypes.Structure):
        _fields_ = [("type", wintypes.DWORD), ("u", _U)]

    def _send(*inputs: INPUT) -> None:
        arr = (INPUT * len(inputs))(*inputs)
        n = user32.SendInput(len(inputs), arr, ctypes.sizeof(INPUT))
        if n != len(inputs):
            raise OSError(f"SendInput sent {n}/{len(inputs)}: {ctypes.get_last_error()}")

    def _mouse(flags: int) -> INPUT:
        i = INPUT(type=0)
        i.u.mi = MOUSEINPUT(0, 0, 0, flags, 0, 0)
        return i

    def _key(vk: int = 0, scan: int = 0, flags: int = 0) -> INPUT:
        i = INPUT(type=1)
        i.u.ki = KEYBDINPUT(vk, scan, flags, 0, 0)
        return i

    VK = {"space": 0x20, "Down": 0x28, "Up": 0x26, "Return": 0x0D, "Escape": 0x1B, "ctrl": 0x11}


class Window:
    def __init__(self, title: str, timeout: float = 30.0) -> None:
        end = time.monotonic() + timeout
        while True:
            self.handle = self._find(title)
            if self.handle:
                break
            if time.monotonic() > end:
                raise TimeoutError(f"window {title!r} not found")
            time.sleep(0.1)

    @staticmethod
    def _find(title: str) -> str | int | None:
        if WIN:
            return user32.FindWindowW(None, title) or None
        out = subprocess.run(
            ["xdotool", "search", "--name", f"^{title}$"], capture_output=True, text=True
        ).stdout.split()
        return out[-1] if out else None

    def scale(self) -> float:
        return user32.GetDpiForWindow(self.handle) / 96 if WIN else 1.0

    def move(self, x: int, y: int, w: int | None = None, h: int | None = None) -> None:
        if WIN:
            flags = 0x0004 | 0x0010 | (0x0001 if w is None else 0)  # NOZORDER|NOACTIVATE|NOSIZE
            user32.SetWindowPos(self.handle, None, x, y, w or 0, h or 0, flags)
        else:
            _xdo("windowmove", str(self.handle), str(x), str(y))
            if w is not None:
                _xdo("windowsize", str(self.handle), str(w), str(h))

    def fit_css(self, w: int, h: int) -> None:
        """Windows: size the client area to w x h CSS pixels at the window's DPI and move
        it to 0,0 (the runtime takes the configured size as physical pixels)."""
        if not WIN:
            return
        s = self.scale()
        outer, inner = wintypes.RECT(), wintypes.RECT()
        user32.GetWindowRect(self.handle, ctypes.byref(outer))
        user32.GetClientRect(self.handle, ctypes.byref(inner))
        dw = (outer.right - outer.left) - inner.right
        dh = (outer.bottom - outer.top) - inner.bottom
        user32.SetWindowPos(self.handle, None, 0, 0, round(w * s) + dw, round(h * s) + dh, 0x0004)

    # Windows safety: the desktop session may hold other people's windows. The probe
    # window is made topmost, and every input first checks that it can only reach
    # this window (pointer: the window under the cursor; keys: the foreground
    # window). Otherwise the run aborts and nothing is sent.
    def _own_at_cursor(self) -> None:
        pt = wintypes.POINT()
        user32.GetCursorPos(ctypes.byref(pt))
        hit = user32.WindowFromPoint(pt)
        root = user32.GetAncestor(hit, 2) if hit else None  # GA_ROOT
        if root != self.handle:
            raise RuntimeError(f"input guard: cursor at {pt.x},{pt.y} is over another window")

    def _own_foreground(self) -> None:
        if user32.GetForegroundWindow() != self.handle:
            raise RuntimeError("input guard: the probe window is not in the foreground")

    def activate(self) -> None:
        if not WIN:
            return
        # HWND_TOPMOST, SWP_NOMOVE|SWP_NOSIZE|SWP_SHOWWINDOW: allowed without focus rights
        user32.SetWindowPos(self.handle, wintypes.HWND(-1), 0, 0, 0, 0, 0x0001 | 0x0002 | 0x0040)
        if user32.GetForegroundWindow() == self.handle:
            return
        # a real click on our own title bar gives the window the foreground
        rect = wintypes.RECT()
        user32.GetWindowRect(self.handle, ctypes.byref(rect))
        user32.SetCursorPos(rect.left + 200, rect.top + round(12 * self.scale()))
        self._own_at_cursor()
        _send(_mouse(0x0002), _mouse(0x0004))
        end = time.monotonic() + 3
        while user32.GetForegroundWindow() != self.handle:
            if time.monotonic() > end:
                self._own_foreground()
            time.sleep(0.05)

    def _screen(self, x: float, y: float) -> tuple[int, int]:
        if not WIN:
            return int(x), int(y)
        s = self.scale()
        pt = wintypes.POINT(round(x * s), round(y * s))
        user32.ClientToScreen(self.handle, ctypes.byref(pt))
        return pt.x, pt.y

    def mouse_move(self, x: float, y: float) -> None:
        if WIN:
            sx, sy = self._screen(x, y)
            user32.SetCursorPos(sx, sy)
            self._own_at_cursor()
            _send(_mouse(0x0001))  # a real move event at the new position
        else:
            _xdo("mousemove", "--window", str(self.handle), str(int(x)), str(int(y)))

    def mouse_down(self) -> None:
        if WIN:
            self._own_at_cursor()
            _send(_mouse(0x0002))
        else:
            _xdo("mousedown", "1")

    def mouse_up(self) -> None:
        if WIN:
            self._own_at_cursor()
            _send(_mouse(0x0004))
        else:
            _xdo("mouseup", "1")

    def click(self, x: float, y: float) -> None:
        self.mouse_move(x, y)
        if WIN:
            self._own_at_cursor()
            _send(_mouse(0x0002), _mouse(0x0004))
        else:
            _xdo("click", "1")

    def type(self, text: str) -> None:
        if WIN:
            self.activate()
            self._own_foreground()
            for ch in text:
                self._own_foreground()
                if ch.isascii() and ch.isalnum() and ch == ch.lower():
                    self.key(ch)  # a virtual key with its scan code, like a keyboard
                    time.sleep(0.03)
                    continue
                raw = ch.encode("utf-16-le")
                for i in range(0, len(raw), 2):  # one UTF-16 unit per KEYEVENTF_UNICODE event
                    code = int.from_bytes(raw[i : i + 2], "little")
                    _send(_key(scan=code, flags=4), _key(scan=code, flags=4 | 2))
                time.sleep(0.03)
        else:
            _xdo("type", "--delay", "30", text)

    def key(self, name: str) -> None:
        """'space', 'Down', 'ctrl+c' ..."""
        if WIN:
            self.activate()
            self._own_foreground()
            parts = name.split("+")
            vks = [VK[p] if p in VK else ord(p.upper()) for p in parts]

            # with the scan code (Chromium derives KeyboardEvent.code from it) and
            # KEYEVENTF_EXTENDEDKEY for the arrow keys, as a physical keyboard sends
            def ev(v: int, up: bool) -> INPUT:
                ext = 1 if v in (0x25, 0x26, 0x27, 0x28) else 0
                return _key(v, user32.MapVirtualKeyW(v, 0), ext | (2 if up else 0))

            _send(*[ev(v, False) for v in vks], *[ev(v, True) for v in reversed(vks)])
        else:
            _xdo("key", name)

    def screenshot(self, out: Path) -> None:
        if not WIN:
            subprocess.run(["import", "-window", "root", str(out)], check=True)
            return
        rect = wintypes.RECT()
        user32.GetWindowRect(self.handle, ctypes.byref(rect))
        w, h = rect.right - rect.left, rect.bottom - rect.top
        ps = (
            "Add-Type -AssemblyName System.Drawing;"
            f"$b=New-Object System.Drawing.Bitmap {w},{h};"
            "$g=[System.Drawing.Graphics]::FromImage($b);"
            f"$g.CopyFromScreen({rect.left},{rect.top},0,0,$b.Size);"
            f"$b.Save('{out}',[System.Drawing.Imaging.ImageFormat]::Png)"
        )
        subprocess.run(["powershell", "-NoProfile", "-Command", ps], check=True)


def _xdo(*args: str) -> str:
    return subprocess.run(
        ["xdotool", *args], capture_output=True, text=True, check=True
    ).stdout.strip()
