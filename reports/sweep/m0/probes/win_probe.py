"""Spec 24 M0 probe (Windows): is the window icon set, by file size and mode?

Runs in the interactive session (WebView2 does not render from the SSH
service session). Starts the stock runtime directly and asks the window for
its icon handles with WM_GETICON. Stdlib + ctypes.

    python -I win_probe.py --runtime neutralino-win_x64.exe
"""

from __future__ import annotations

import argparse
import ctypes
import json
import shutil
import subprocess
import sys
import tempfile
import time
from ctypes import wintypes
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import icon_probe

user32 = ctypes.WinDLL("user32", use_last_error=True)
user32.FindWindowW.restype = wintypes.HWND
user32.FindWindowW.argtypes = [wintypes.LPCWSTR, wintypes.LPCWSTR]
user32.SendMessageW.restype = ctypes.c_ssize_t
user32.SendMessageW.argtypes = [wintypes.HWND, wintypes.UINT, wintypes.WPARAM, wintypes.LPARAM]
WM_GETICON, ICON_SMALL, ICON_BIG = 0x7F, 0, 1

CASES = [
    "dir-config-158",
    "dir-config-4090",
    "dir-config-4096",
    "dir-flag-158",
    "dir-flag-4096",
    "bundle-config",
    "bundle-flag-staged",
]


def run(name: str, runtime: str) -> dict:
    root = Path(tempfile.mkdtemp(prefix="icon-probe-"))
    out: dict = {"case": name}
    proc = None
    try:
        argv, size = icon_probe.build(icon_probe.CASES[name], root, runtime)
        out["icon_bytes"] = int(size)
        proc = subprocess.Popen(
            argv, cwd=root, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL
        )
        hwnd = None
        deadline = time.monotonic() + 30
        while time.monotonic() < deadline and not hwnd:
            hwnd = user32.FindWindowW(None, "probe")
            time.sleep(0.2)
        out["window"] = bool(hwnd)
        if hwnd:
            big = small = 0
            deadline = time.monotonic() + 5
            while time.monotonic() < deadline:
                big = user32.SendMessageW(hwnd, WM_GETICON, ICON_BIG, 0)
                small = user32.SendMessageW(hwnd, WM_GETICON, ICON_SMALL, 0)
                if big or small:
                    break
                time.sleep(0.2)
            out["icon_big"] = bool(big)
            out["icon_small"] = bool(small)
    finally:
        if proc is not None:
            proc.terminate()
            try:
                proc.wait(10)
            except subprocess.TimeoutExpired:
                proc.kill()
        shutil.rmtree(root, ignore_errors=True)
    return out


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--runtime", required=True)
    a = ap.parse_args()
    for name in CASES:
        print(json.dumps(run(name, a.runtime)), flush=True)
    print(json.dumps({"done": True}), flush=True)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
