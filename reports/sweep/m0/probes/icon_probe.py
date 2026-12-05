"""Spec 24 M0 probe: window icon and app identity of the stock runtime.

Starts the pinned runtime directly (no SDK) on an X11 display the caller
owns (a private Xvfb, never the user's session), then reads the window's
X properties. Stdlib only. Evidence for specs/24-app-icon.md, not a test.

    python3 -I icon_probe.py --runtime BIN --case NAME [--keep DIR]

Cases are listed in CASES. Every case prints one JSON line.
Needs: DISPLAY of a private X server, xdotool, xprop.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import shutil
import struct
import subprocess
import sys
import tempfile
import time
import zlib
from pathlib import Path

APP_ID = "org.example.probe"


def png(width: int, rgba=(30, 120, 220, 255), *, total: int | None = None) -> bytes:
    """A flat square PNG; with total, padded to exactly that many bytes
    with one tEXt chunk before IDAT (the workaround spec 24 D2 proposes)."""
    raw = b"".join(b"\0" + bytes(rgba) * width for _ in range(width))

    def chunk(t: bytes, d: bytes) -> bytes:
        return struct.pack(">I", len(d)) + t + d + struct.pack(">I", zlib.crc32(t + d))

    head = b"\x89PNG\r\n\x1a\n" + chunk(
        b"IHDR", struct.pack(">IIBBBBB", width, width, 8, 6, 0, 0, 0)
    )
    tail = chunk(b"IDAT", zlib.compress(raw, 9)) + chunk(b"IEND", b"")
    if total is None:
        return head + tail
    pad = total - len(head) - len(tail) - 12 - len(b"Comment\0")
    if pad < 0:
        raise SystemExit(f"cannot pad to {total} bytes")
    data = head + chunk(b"tEXt", b"Comment\0" + b"x" * pad) + tail
    assert len(data) == total
    return data


def pack_neu(files: dict[str, bytes]) -> bytes:
    """Minimal asar archive as read by resources.cpp (see neutralino/bundle.py)."""
    tree: dict = {"files": {}}
    blob = b""
    for name, data in sorted(files.items()):
        node = tree
        parts = name.strip("/").split("/")
        for seg in parts[:-1]:
            node = node["files"].setdefault(seg, {"files": {}})
        node["files"][parts[-1]] = {
            "size": len(data),
            "offset": str(len(blob)),
            "integrity": {"algorithm": "SHA256", "hash": hashlib.sha256(data).hexdigest()},
        }
        blob += data
    js = json.dumps(tree, separators=(",", ":")).encode()
    padded = js + b"\0" * (-len(js) % 4)
    return struct.pack("<4I", 4, len(padded) + 8, len(padded) + 4, len(js)) + padded + blob


INDEX = "<!doctype html><title>probe</title><body>probe</body>"
CHILD_INDEX = """<!doctype html><title>probe</title><body>probe
<script src="/neutralino.js"></script>
<script>
Neutralino.init();
Neutralino.events.on("ready", async () => {
  try {
    await Neutralino.window.create("/child.html", {title: "probe-child", width: 200, height: 150});
  }
  catch (e) { document.title = "create-failed " + JSON.stringify(e); }
});
</script></body>"""
CHILD = "<!doctype html><title>probe-child</title><body>child</body>"


def config(icon: str | None, *, native: bool) -> dict:
    window = {"title": "probe", "width": 300, "height": 200}
    if icon:
        window["icon"] = icon
    cfg = {
        "applicationId": APP_ID,
        "version": "0.1.0",
        "defaultMode": "window",
        "documentRoot": "/www/",
        "url": "/",
        "enableServer": True,
        "enableNativeAPI": native,
        "logging": {"enabled": True, "writeToLogFile": True},
        "modes": {"window": window},
        "cli": {"binaryName": "probe", "resourcesPath": "/www/"},
    }
    if native:
        cfg["nativeAllowList"] = ["window.*", "os.execCommand", "events.*", "app.*"]
        cfg["tokenSecurity"] = "one-time"
    return cfg


# icon: (kind, width px, padded total bytes or None); where: config, flag or
# flag-staged; mode: dir (default) or bundle; argv0: symlink; child: page
# calls window.create.
CASES = {
    # (a) size threshold, directory mode, icon from config
    "dir-config-158": dict(icon=("flat", 64, None), where="config"),
    "dir-config-4090": dict(icon=("flat", 64, 4090), where="config"),
    "dir-config-4096": dict(icon=("flat", 64, 4096), where="config"),
    # the icon given as a startup flag instead of the config (what the SDK would pass)
    "dir-flag-4096": dict(icon=("flat", 64, 4096), where="flag"),
    "dir-flag-158": dict(icon=("flat", 64, None), where="flag"),
    # (c) per-app symlink as argv[0]
    "symlink-argv0": dict(icon=("flat", 64, 4096), where="config", argv0="symlink"),
    "symlink-child": dict(icon=("flat", 64, 4096), where="config", argv0="symlink", child=True),
    "plain-child": dict(icon=("flat", 64, 4096), where="config", child=True),
    # (d) bundle mode
    "bundle-config": dict(icon=("flat", 64, 4096), where="config", mode="bundle"),
    "bundle-flag-staged": dict(icon=("flat", 64, 4096), where="flag-staged", mode="bundle"),
}


def build(case: dict, root: Path, runtime: str) -> tuple[list[str], str]:
    app = root / "app"
    (app / "www").mkdir(parents=True)
    _kind, width, total = case["icon"]
    icon = png(width, total=total)
    child = case.get("child", False)
    files = {
        "/www/index.html": (CHILD_INDEX if child else INDEX).encode(),
        "/www/icon.png": icon,
    }
    if child:
        files["/www/child.html"] = CHILD.encode()
        here = Path(__file__).resolve()
        client = here.parents[4] / "src/neutralino/templates/default/frontend/neutralino.js"
        files["/www/neutralino.js"] = client.read_bytes()
    where = case["where"]
    cfg = config("/www/icon.png" if where == "config" else None, native=child)
    files["/neutralino.config.json"] = json.dumps(cfg).encode()
    mode = case.get("mode", "dir")
    args: list[str] = []
    if mode == "bundle":
        (app / "resources.neu").write_bytes(pack_neu(files))
        args.append("--res-mode=bundle")
        if where == "flag-staged":
            # Staged next to the bundle the way stage_icon writes into the
            # instance root; the bundle does not contain /icons/.
            (app / "icons").mkdir()
            (app / "icons" / "staged.png").write_bytes(icon)
            args.append("--window-icon=/icons/staged.png")
    else:
        for name, data in files.items():
            p = app / name.lstrip("/")
            p.parent.mkdir(parents=True, exist_ok=True)
            p.write_bytes(data)
        args.append("--res-mode=directory")
        if where == "flag":
            args.append("--window-icon=/www/icon.png")
    argv0 = runtime
    if case.get("argv0") == "symlink":
        (root / "bin").mkdir()
        link = root / "bin" / APP_ID
        link.symlink_to(runtime)
        argv0 = str(link)
    return [argv0, f"--path={app}", *args], str(len(icon))


def xprop(win: str, prop: str) -> str:
    r = subprocess.run(["xprop", "-id", win, prop], capture_output=True, text=True, timeout=10)
    return (r.stdout + r.stderr).strip()


def find(name: str, deadline: float) -> list[str]:
    while time.monotonic() < deadline:
        r = subprocess.run(
            ["xdotool", "search", "--onlyvisible", "--name", f"^{name}$"],
            capture_output=True,
            text=True,
            timeout=10,
        )
        wins = r.stdout.split()
        if wins:
            return wins
        time.sleep(0.2)
    return []


def run(name: str, runtime: str, keep: Path | None) -> dict:
    case = CASES[name]
    root = Path(tempfile.mkdtemp(prefix="icon-probe-"))
    proc = None
    out: dict = {"case": name}
    try:
        argv, size = build(case, root, runtime)
        out["icon_bytes"] = int(size)
        out["argv0"] = Path(argv[0]).name
        env = {k: v for k, v in os.environ.items() if k != "WAYLAND_DISPLAY"}
        env.update(
            GDK_BACKEND="x11", HOME=str(root / "home"), XDG_CONFIG_HOME=str(root / "home/.config")
        )
        (root / "home").mkdir()
        # argv[0] is the path itself (symlink or binary); exec the real file
        # through it, as os.execv(path, [path, ...]) does in the supervisor.
        proc = subprocess.Popen(
            argv,
            executable=argv[0],
            env=env,
            cwd=root,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.PIPE,
        )
        deadline = time.monotonic() + 20
        wins = find("probe", deadline)
        out["window"] = bool(wins)
        if wins:
            w = wins[0]
            icon_deadline = time.monotonic() + 5
            while time.monotonic() < icon_deadline and "not found" in xprop(w, "_NET_WM_ICON"):
                time.sleep(0.2)
            out["net_wm_icon"] = "not found" not in xprop(w, "_NET_WM_ICON")
            out["wm_class"] = xprop(w, "WM_CLASS").split("=", 1)[-1].strip()
        if case.get("child"):
            kids = find("probe-child", time.monotonic() + 15)
            out["child_window"] = bool(kids)
            if kids:
                out["child_wm_class"] = xprop(kids[0], "WM_CLASS").split("=", 1)[-1].strip()
                out["child_net_wm_icon"] = "not found" not in xprop(kids[0], "_NET_WM_ICON")
            failed = find("create-failed.*", time.monotonic() + 0.5)
            if failed:
                out["create_error"] = subprocess.run(
                    ["xdotool", "getwindowname", failed[0]], capture_output=True, text=True
                ).stdout.strip()
        log = root / "app" / "neutralinojs.log"
        if log.exists():
            out["log_errors"] = [
                ln for ln in log.read_text("utf-8", "replace").splitlines() if "ERROR" in ln
            ][:3]
    finally:
        if proc is not None:
            # The child window (case *-child) is a separate runtime started by
            # the page; it shares the instance path, stop it by its window pid.
            for w in find("probe-child", time.monotonic() + 0.1):
                pid = xprop(w, "_NET_WM_PID").split("=")[-1].strip()
                if pid.isdigit():
                    os.kill(int(pid), 15)
            proc.terminate()
            try:
                proc.wait(10)
            except subprocess.TimeoutExpired:
                proc.kill()
        if keep:
            shutil.copytree(root, keep / name, symlinks=True, dirs_exist_ok=True)
        shutil.rmtree(root, ignore_errors=True)
    return out


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--runtime", required=True)
    ap.add_argument("--case", action="append", choices=sorted(CASES), default=None)
    ap.add_argument("--keep", type=Path)
    a = ap.parse_args()
    if "WAYLAND_DISPLAY" in os.environ and not os.environ.get("DISPLAY"):
        sys.exit("needs an X11 DISPLAY (a private Xvfb)")
    for name in a.case or sorted(CASES):
        print(json.dumps(run(name, a.runtime, a.keep)), flush=True)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
