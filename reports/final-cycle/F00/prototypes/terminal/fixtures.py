"""Child programs for the F00 terminal probe: python fixtures.py NAME [ARGS].

winsize  Windows: console size on change, keys read; q quits
tui    curses screen: border, "size=COLSxROWS", last key; resize-aware; q quits
flood  N bytes of numbered lines with UTF-8 and SGR, odd write sizes; ends "DONE n"
split  multibyte UTF-8 and escape sequences split across separate writes
sleep  prints "sleeping", spawns a grandchild, sleeps (Ctrl+C / teardown target)
idle   prints "idle start", sleeps S seconds silently, prints "idle end"
"""

from __future__ import annotations

import os
import subprocess
import sys
import time


def tui() -> None:
    import curses

    def main(scr: curses.window) -> None:
        curses.curs_set(0)
        key = "-"
        while True:
            scr.erase()
            rows, cols = scr.getmaxyx()
            scr.border()
            scr.addstr(1, 2, f"size={cols}x{rows}")
            scr.addstr(2, 2, f"key={key}")
            scr.addstr(3, 2, "äöü 漢字 ok")
            scr.refresh()
            ch = scr.get_wch()
            if ch == curses.KEY_RESIZE:
                curses.update_lines_cols()
                key = "RESIZE"
                continue
            key = ch if isinstance(ch, str) else str(ch)
            if key == "q":
                return

    curses.wrapper(main)


class _RawOut:
    """Raw bytes to fd 1. On Windows fd 1 is a console: Python's console writer
    cannot take part of a UTF-8 sequence, so write the bytes with WriteFile under
    console code page 65001 and let the console (ConPTY) join split sequences."""

    def __init__(self) -> None:
        if sys.platform == "win32":
            import ctypes

            ctypes.windll.kernel32.SetConsoleOutputCP(65001)

    def write(self, b: bytes) -> None:
        view = memoryview(b)
        while view:
            view = view[os.write(1, view) :]

    def flush(self) -> None:
        pass


def winsize() -> None:
    """Windows stand-in for tui (no curses there): prints the console size when it
    changes and each key read from the console; q quits."""
    import msvcrt

    print("äöü 漢字 ok", flush=True)
    last = None
    while True:
        sz = os.get_terminal_size()
        if sz != last:
            if last is not None:
                print("key=RESIZE", flush=True)
            print(f"size={sz.columns}x{sz.lines}", flush=True)
            last = sz
        if msvcrt.kbhit():
            ch = msvcrt.getwch()
            if ch == "q":
                return
            print(f"key={ch}", flush=True)
        time.sleep(0.05)


def flood(total: int) -> None:
    out = _RawOut()
    payload = "αβγ 漢字 \x1b[32mgreen\x1b[0m " + "x" * 40
    buf = bytearray()
    i = 0
    while len(buf) < total:
        buf += f"LINE {i:08d} {payload}\n".encode()
        i += 1
    del buf[total:]
    # cut back to a line end so the last line is whole
    buf = buf[: buf.rfind(b"\n") + 1]
    step, pos = 4093, 0  # odd size: splits UTF-8 and escapes across writes
    while pos < len(buf):
        out.write(buf[pos : pos + step])
        out.flush()
        pos += step
    out.write(f"DONE {i} {len(buf)}\n".encode())
    out.flush()


def split() -> None:
    out = _RawOut()
    parts = [
        b"A\xe6",
        b"\xbc",
        b"\xa2B ",
        b"\x1b",
        b"[31",
        b"mRED",
        b"\x1b[0",
        b"m ",
        b"\xf0\x9f",
        b"\x98\x80",
        b" END\r\n",
    ]
    for p in parts:
        out.write(p)
        out.flush()
        time.sleep(0.05)


def sleep() -> None:
    child = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(300)"])
    print(f"sleeping pid={os.getpid()} grandchild={child.pid}", flush=True)
    try:
        time.sleep(300)
    except KeyboardInterrupt:
        print("got SIGINT", flush=True)
        child.terminate()
        child.wait()
        sys.exit(130)


def idle(seconds: float) -> None:
    print("idle start", flush=True)
    time.sleep(seconds)
    print("idle end", flush=True)


if __name__ == "__main__":
    name = sys.argv[1]
    if name == "tui":
        tui()
    elif name == "winsize":
        winsize()
    elif name == "flood":
        flood(int(sys.argv[2]))
    elif name == "split":
        split()
    elif name == "sleep":
        sleep()
    elif name == "idle":
        idle(float(sys.argv[2]))
    else:
        sys.exit(f"unknown fixture {name}")
