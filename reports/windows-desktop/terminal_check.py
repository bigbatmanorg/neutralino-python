"""F02A Windows terminal check: a consumer project with a ui.Terminal running
cmd.exe on ConPTY, built portable with the pywinpty payload (vendor-abi), run
from a clean folder with a Python that has no pywinpty, driven with real input.

    python terminal_check.py WORK PYDIR

WORK: an empty scratch folder. PYDIR: the folder of a CPython 3.13 that has no
pywinpty (the target interpreter). Run it with the repository's own environment
(``uv run python reports/windows-desktop/terminal_check.py ...``) in a desktop
session: it opens a window and types into it with SendInput. Prints one
``CHECK name: PASS|FAIL detail`` line per check and ``RESULT n/m``; screenshots
go to WORK/shots.
"""

from __future__ import annotations

import ctypes
import ctypes.wintypes as wt
import json
import os
import shutil
import subprocess
import sys
import time
from collections.abc import Callable
from pathlib import Path

APP = '''"""Terminal demo: cmd.exe in a ui.Terminal (F02A Windows check)."""

from __future__ import annotations

import os
import threading
import time
from pathlib import Path

from neutralino import app_metadata, ui
from neutralino.process import TerminalSession

META = app_metadata()
app = ui.Application(title=META.name, app_id=META.id, width=900, height=640, profile="restricted")
EXPORT = os.environ.get("TERMDEMO_EXPORT")
_started = False


@app.page("/")
def home() -> None:
    global _started
    term = ui.Terminal(height=560)
    session = TerminalSession(["cmd.exe"], cwd=Path.home())
    session.start()
    term.attach_session(session)
    term.focus()
    if EXPORT and not _started:
        _started = True
        Path(EXPORT + ".pid").write_text(str(session.pid), encoding="utf-8")

        def dump() -> None:
            while True:
                Path(EXPORT + ".tmp").write_bytes(term.export())
                os.replace(EXPORT + ".tmp", EXPORT)
                time.sleep(0.3)

        threading.Thread(target=dump, daemon=True).start()


def main() -> None:
    app.run()


if __name__ == "__main__":
    main()
'''

u = ctypes.windll.user32  # type: ignore[attr-defined]
k32 = ctypes.windll.kernel32  # type: ignore[attr-defined]
u.SetProcessDPIAware()
WNDENUMPROC = ctypes.WINFUNCTYPE(wt.BOOL, wt.HWND, wt.LPARAM)
results: list[tuple[str, bool, str]] = []


def check(name: str, ok: bool, detail: str = "") -> None:
    results.append((name, ok, detail))
    print(f"CHECK {name}: {'PASS' if ok else 'FAIL'} {detail}", flush=True)


def until(cond: Callable[[], object], what: str, timeout: float = 60.0) -> object:
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        got = cond()
        if got:
            return got
        time.sleep(0.2)
    raise TimeoutError(f"timed out waiting for {what}")


def neu_windows() -> list[int]:
    out: list[int] = []

    def cb(h: int, _: int) -> bool:
        c = ctypes.create_unicode_buffer(64)
        u.GetClassNameW(h, c, 64)
        if c.value == "Neutralinojs_webview" and u.IsWindowVisible(h):
            out.append(h)
        return True

    u.EnumWindows(WNDENUMPROC(cb), 0)
    return out


class KI(ctypes.Structure):
    _fields_ = [("wVk", wt.WORD), ("wScan", wt.WORD), ("dwFlags", wt.DWORD),
                ("time", wt.DWORD), ("dwExtraInfo", ctypes.c_size_t)]


class MI(ctypes.Structure):
    _fields_ = [("dx", wt.LONG), ("dy", wt.LONG), ("mouseData", wt.DWORD),
                ("dwFlags", wt.DWORD), ("time", wt.DWORD), ("dwExtraInfo", ctypes.c_size_t)]


class _U(ctypes.Union):
    _fields_ = [("ki", KI), ("mi", MI), ("pad", ctypes.c_byte * 32)]


class INPUT(ctypes.Structure):
    _fields_ = [("type", wt.DWORD), ("u", _U)]


def send(*inputs: INPUT) -> None:
    arr = (INPUT * len(inputs))(*inputs)
    assert u.SendInput(len(inputs), arr, ctypes.sizeof(INPUT)) == len(inputs)


def key(vk: int = 0, scan: int = 0, flags: int = 0) -> INPUT:
    i = INPUT(type=1)
    i.u.ki = KI(vk, scan, flags, 0, 0)
    return i


def type_text(text: str) -> None:
    for ch in text:
        send(key(scan=ord(ch), flags=0x4), key(scan=ord(ch), flags=0x4 | 0x2))  # UNICODE
        time.sleep(0.01)


def enter() -> None:
    send(key(0x0D), key(0x0D, flags=0x2))


def ctrl_c() -> None:
    send(key(0x11), key(0x43), key(0x43, flags=0x2), key(0x11, flags=0x2))


def click(x: int, y: int) -> None:
    u.SetCursorPos(x, y)
    i1, i2 = INPUT(type=0), INPUT(type=0)
    i1.u.mi = MI(0, 0, 0, 0x2, 0, 0)
    i2.u.mi = MI(0, 0, 0, 0x4, 0, 0)
    send(i1, i2)


def rect(h: int) -> wt.RECT:
    r = wt.RECT()
    u.GetWindowRect(h, ctypes.byref(r))
    return r


def shot(path: Path) -> None:
    subprocess.run(
        ["powershell", "-NoProfile", "-Command",
         "Add-Type -AssemblyName System.Windows.Forms,System.Drawing;"
         "Add-Type -Name D -Namespace W -MemberDefinition '[DllImport(\"user32.dll\")] public static extern bool SetProcessDPIAware();';[void][W.D]::SetProcessDPIAware();"
         "$b=[System.Windows.Forms.Screen]::PrimaryScreen.Bounds;$i=New-Object System.Drawing.Bitmap $b.Width,$b.Height;"
         f"$g=[System.Drawing.Graphics]::FromImage($i);$g.CopyFromScreen($b.Location,[System.Drawing.Point]::Empty,$b.Size);$i.Save('{path}')"],
        check=True,
    )


def pid_alive(pid: int) -> bool:
    h = k32.OpenProcess(0x1000, False, pid)  # PROCESS_QUERY_LIMITED_INFORMATION
    if not h:
        return False
    code = wt.DWORD()
    k32.GetExitCodeProcess(h, ctypes.byref(code))
    k32.CloseHandle(h)
    return code.value == 259  # STILL_ACTIVE


def main() -> int:
    work, pydir = Path(sys.argv[1]).resolve(), Path(sys.argv[2]).resolve()
    shots = work / "shots"
    shots.mkdir(parents=True, exist_ok=True)
    sdk = [str(Path(sys.executable).parent / "neutralino.exe")]

    # 1. Consumer project and portable build with the pywinpty payload.
    subprocess.run([*sdk, "init", "--template", "python-ui", "termdemo"], cwd=work, check=True)
    proj = work / "termdemo"
    (proj / "termdemo" / "app.py").write_text(APP, encoding="utf-8")
    subprocess.run([*sdk, "runtime", "install"], cwd=proj, check=True)  # pinned, hash-checked
    b = subprocess.run(
        [*sdk, "build", "--abi-payload", "pywinpty==3.1.2", "--abi-tag", "cp313-win_amd64"],
        cwd=proj, capture_output=True, text=True, encoding="utf-8", errors="replace",
    )
    print(b.stdout[-3000:], b.stderr[-3000:], sep="\n")
    check("build", b.returncode == 0, f"exit {b.returncode}")
    if b.returncode != 0:
        print(f"RESULT 0/{len(results)}", flush=True)
        return 1
    dist = proj / "dist" / "termdemo"
    manifest = json.loads((dist / "manifest.json").read_text(encoding="utf-8"))
    payload = manifest.get("abi_payloads", {}).get("cp313-win_amd64", [])
    check("manifest abi_payloads", any(p.get("name") == "pywinpty" and p.get("version") == "3.1.2"
                                       for p in payload), json.dumps(payload)[:300])
    check("vendor-abi folder", (dist / "vendor-abi" / "cp313-win_amd64" / "winpty").is_dir())

    # 2. Clean install: copy the folder; the target Python has no pywinpty.
    clean = work / "installed" / "termdemo"
    shutil.copytree(dist, clean)
    probe = subprocess.run([str(pydir / "python.exe"), "-c", "import winpty"], capture_output=True)
    check("target python has no pywinpty", probe.returncode != 0)
    export = work / "export.bin"
    env = {k: v for k, v in os.environ.items() if k not in {"VIRTUAL_ENV", "PYTHONPATH", "PYTHON"}}
    root = os.environ["SystemRoot"]  # os.environ is case-insensitive on Windows, a dict is not
    env = {k: v for k, v in env.items() if k.upper() != "PATH"}
    env["PATH"] = os.pathsep.join([str(pydir), str(Path(root) / "System32"), root])
    env["TERMDEMO_EXPORT"] = str(export)
    before = set(neu_windows())
    proc = subprocess.Popen([str(clean / "run.bat")], cwd=clean, env=env,
                            stdout=subprocess.PIPE, stderr=subprocess.STDOUT)
    log = lambda: export.read_bytes() if export.exists() else b""  # noqa: E731
    try:
        win = until(lambda: [h for h in neu_windows() if h not in before], "the app window")
        assert isinstance(win, list)
        h = win[0]
        until(lambda: b">" in log(), "the cmd.exe prompt")
        check("cmd prompt shown", True, repr(log()[-120:]))

        # 3. Real input: focus, type a command.
        u.keybd_event(0x12, 0, 0, 0)  # Alt lets SetForegroundWindow through
        u.SetForegroundWindow(h)
        u.keybd_event(0x12, 0, 2, 0)
        until(lambda: u.GetForegroundWindow() == h, "the app window in the foreground", 10)
        r = rect(h)
        click((r.left + r.right) // 2, (r.top + r.bottom) // 2)
        time.sleep(1.0)  # the click focuses xterm's textarea; no observable event to wait on
        type_text("echo HELLO-%COMPUTERNAME:~0,0%WIN")
        enter()
        # the typed line holds "HELLO-%...%WIN"; only cmd's output holds "HELLO-WIN"
        check("typing reaches cmd and output returns", bool(until(lambda: b"HELLO-WIN" in log(), "echo")))
        shot(shots / "01-echo.png")

        # 4. Ctrl+C interrupts a Python loop running on the ConPTY.
        type_text("python -c \"import time;print('LOOP',flush=True);time.sleep(120)\"")
        enter()
        until(lambda: log().count(b"LOOP") >= 2, "LOOP (command echo and output)")
        ctrl_c()
        until(lambda: b"KeyboardInterrupt" in log(), "KeyboardInterrupt", timeout=30)
        check("ctrl+c interrupts the program", True)
        shot(shots / "02-ctrl-c.png")

        # 5. Resize: the program sees the new width.
        type_text("mode con")
        enter()
        until(lambda: log().count(b"Columns:") >= 1, "mode con 1")
        cols1 = log().rsplit(b"Columns:", 1)[1].split()[0]
        u.MoveWindow(h, r.left, r.top, 1300, 760, True)
        time.sleep(1.5)
        type_text("mode con")
        enter()
        until(lambda: log().count(b"Columns:") >= 2, "mode con 2")
        cols2 = log().rsplit(b"Columns:", 1)[1].split()[0]
        check("resize reaches the program", cols2 != cols1 and int(cols2) > int(cols1),
              f"{cols1.decode()} -> {cols2.decode()}")
        shot(shots / "03-resized.png")

        # 6. Close the window: the app exits and cmd.exe is gone.
        cmd_pid = int((Path(str(export) + ".pid")).read_text(encoding="utf-8"))
        check("cmd.exe running before close", pid_alive(cmd_pid), f"pid {cmd_pid}")
        u.PostMessageW(h, 0x0010, 0, 0)
        out, _ = proc.communicate(timeout=60)
        check("run.bat exits 0", proc.returncode == 0, out.decode(errors="replace")[-500:])
        gone = until(lambda: not pid_alive(cmd_pid), "cmd.exe to end", timeout=30)
        check("cmd.exe ended with the app", bool(gone))
    except Exception as exc:  # noqa: BLE001 - reported as a failed check
        check("run", False, f"{type(exc).__name__}: {exc}")
        shot(shots / "99-failure.png")
        if proc.poll() is None:
            subprocess.run(["taskkill", "/T", "/F", "/PID", str(proc.pid)], capture_output=True)
    (work / "terminal-export.txt").write_bytes(log())
    passed = sum(ok for _, ok, _ in results)
    print(f"RESULT {passed}/{len(results)}", flush=True)
    return 0 if passed == len(results) else 1


if __name__ == "__main__":
    raise SystemExit(main())
