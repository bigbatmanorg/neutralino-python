"""Launch dist/<slug>/run.bat as a user would, find its window, check the icon, close it."""
import ctypes, ctypes.wintypes as wt, os, subprocess, sys, time
from pathlib import Path
u = ctypes.windll.user32
for f, a in {"GetWindowThreadProcessId": [wt.HWND, ctypes.POINTER(wt.DWORD)], "IsWindowVisible": [wt.HWND],
             "GetWindowTextW": [wt.HWND, wt.LPWSTR, ctypes.c_int], "GetClassNameW": [wt.HWND, wt.LPWSTR, ctypes.c_int],
             "PostMessageW": [wt.HWND, wt.UINT, wt.WPARAM, wt.LPARAM], "SendMessageW": [wt.HWND, wt.UINT, wt.WPARAM, wt.LPARAM]}.items():
    getattr(u, f).argtypes = a
u.SendMessageW.restype = ctypes.c_ssize_t
P = ctypes.WINFUNCTYPE(wt.BOOL, wt.HWND, wt.LPARAM)
def neu():
    out = []
    def cb(h, _):
        c = ctypes.create_unicode_buffer(64); u.GetClassNameW(h, c, 64)
        if c.value == "Neutralinojs_webview" and u.IsWindowVisible(h):
            t = ctypes.create_unicode_buffer(256); u.GetWindowTextW(h, t, 256); out.append((h, t.value))
        return True
    u.EnumWindows(P(cb), 0); return out
bat, shot = Path(sys.argv[1]), sys.argv[2]
env = dict(os.environ); env.pop("VIRTUAL_ENV", None)
env["PATH"] = os.pathsep.join(sys.argv[3:] + [str(Path(os.environ["SystemRoot"]) / "System32"), os.environ["SystemRoot"]])
env.pop("PYTHON", None)
if os.environ.get("USE_PYTHON"): env["PYTHON"] = os.environ["USE_PYTHON"]
before = {h for h, _ in neu()}
p = subprocess.Popen([str(bat)], env=env, cwd=Path(os.environ["SystemRoot"]), stdout=subprocess.PIPE, stderr=subprocess.STDOUT)
win = None
for _ in range(600):
    new = [w for w in neu() if w[0] not in before]
    if new: win = new[0]; break
    if p.poll() is not None: break
    time.sleep(0.1)
print("window:", win and win[1], "big icon:", bool(win and u.SendMessageW(win[0], 0x7F, 1, 0)))
if win:
    time.sleep(3)
    subprocess.run(["powershell", "-NoProfile", "-Command",
        "Add-Type -AssemblyName System.Windows.Forms,System.Drawing;"
        "Add-Type -Name D -Namespace W -MemberDefinition '[DllImport(\"user32.dll\")] public static extern bool SetProcessDPIAware();';[void][W.D]::SetProcessDPIAware();"
        "$b=[System.Windows.Forms.Screen]::PrimaryScreen.Bounds;$i=New-Object System.Drawing.Bitmap $b.Width,$b.Height;"
        f"$g=[System.Drawing.Graphics]::FromImage($i);$g.CopyFromScreen($b.Location,[System.Drawing.Point]::Empty,$b.Size);$i.Save('{shot}')"], check=True)
    u.PostMessageW(win[0], 0x0010, 0, 0)  # the user closes the window
try:
    out, _ = p.communicate(timeout=30)
except subprocess.TimeoutExpired:
    p.kill(); out, _ = p.communicate(); print("did not exit")
print("run.bat exit:", p.returncode); print(out.decode(errors="replace")[-1500:])
