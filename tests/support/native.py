"""Real-runtime test harness (used by tests marked ``native``).

* Starts one private Xvfb per test session; children get DISPLAY=:N,
  GDK_BACKEND=x11, no WAYLAND_DISPLAY, no session D-Bus address.
* Launches the pinned binary (hash-checked against contracts/upstream-lock.json)
  in a fresh 0700 temp directory with umask 077 and RLIMIT_CORE=0.
* Tracks every process it starts and verifies at session end that no process
  of this session is alive: descendants of this pytest process, descendants of
  runtimes it launched, and processes of our uid that carry one of this
  session's unique sandbox paths in their environment or command line (every
  native child gets the sandbox HOME, so WebKit helpers, os.spawnProcess
  children and reparented runtimes are found; other sessions' are not).
* Xvfb and runtimes launched from the main thread get PR_SET_PDEATHSIG(SIGKILL),
  so a killed pytest does not leave them behind; every sandbox/root directory
  records its creator (pid + start time) and stale ones of dead sessions are
  swept at the next session start.
"""

from __future__ import annotations

import asyncio
import contextlib
import ctypes
import hashlib
import json
import os
import shutil
import signal
import stat
import subprocess
import sys
import tempfile
import threading
import time
from collections.abc import AsyncIterator, Callable, Iterable, Iterator, Sequence
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

try:
    import resource
except ImportError:  # Windows: this module is imported there too
    resource = None

REPO = Path(__file__).resolve().parents[2]
LOCK = json.loads((REPO / "contracts" / "upstream-lock.json").read_text())
TEMP_PREFIX = "neu-sdk-test-"
EXT_ID = "org.neutralinopython.test"

OWNER_FILE = ".neu-sdk-test-owner"
PROC = Path("/proc")

_spawned: list[subprocess.Popen[bytes]] = []
# Session-unique paths (sandbox HOME, runtime roots) that mark our processes.
_session_markers: list[str] = []


def binary_member() -> str:
    """The pinned runtime binary of this host (``neutralino-linux_x64``,
    ``neutralino-win_x64.exe`` ...), as the SDK itself picks it."""
    from neutralino import runtime

    return runtime.binary_spec()[0]


def binary_path() -> Path | None:
    env = os.environ.get("NEUTRALINO_TEST_BINARY")
    member = binary_member()
    p = Path(env) if env else REPO / ".upstream" / "core-bin" / member
    if not p.is_file():
        return None
    digest = hashlib.sha256(p.read_bytes()).hexdigest()
    if digest != LOCK["core"]["binaries"][member]["sha256"]:
        raise RuntimeError(f"{p} does not match the pinned SHA-256")
    return p


def disks_without_device_link(block: Path = Path("/sys/class/block")) -> list[str]:
    """Whole block devices that make the pinned runtime's ``computer.getDisks``
    throw (NE_RT_NATRTER): upstream hwinfo (``src/linux/disk.cpp``) lists
    ``/sys/class/block`` minus partitions, ``loop*`` and ``ram*``, and calls
    ``std::filesystem::canonical(<disk>/device)``, which throws for a device
    without that link: device-mapper (``dm-*``, LVM), ``zram*`` and other virtual
    disks. GitHub's ubuntu-24.04 runners on Xeon 6975P-C hosts have ``dm-0`` and
    ``zram0`` (VERIFY-CI-001)."""
    return sorted(
        e.name
        for e in block.iterdir()
        if not e.name.startswith(("loop", "ram"))
        and not (e / "partition").exists()
        and not (e / "device").exists()
    )


def client_js_path() -> Path:
    return REPO / "src" / "neutralino" / "templates" / "default" / "frontend" / "neutralino.js"


def _preexec() -> None:
    os.umask(0o077)
    if resource is not None:
        resource.setrlimit(resource.RLIMIT_CORE, (0, 0))


_PR_SET_PDEATHSIG = 1


def _resolve_prctl() -> Callable[..., int] | None:
    if not sys.platform.startswith("linux"):
        return None
    try:
        return ctypes.CDLL(None, use_errno=True).prctl
    except (OSError, AttributeError):
        return None


# Resolved once, before any fork: nothing is looked up in the forked child.
_PRCTL = _resolve_prctl()


def _preexec_parent_death() -> Callable[[], None]:
    """``_preexec`` plus PR_SET_PDEATHSIG(SIGKILL) for the child.

    The kernel delivers the signal when the *thread* that forked the child
    exits, so only use this from a thread that outlives the child (the main
    pytest thread), never from asyncio.to_thread workers. If the parent died
    between fork and prctl the child exits at once.
    """
    parent = os.getpid()
    prctl = _PRCTL

    def preexec() -> None:
        _preexec()
        if prctl is not None:
            prctl(_PR_SET_PDEATHSIG, int(signal.SIGKILL), 0, 0, 0)
            if os.getppid() != parent:
                os._exit(1)

    return preexec


def _preexec_for_current_thread() -> Callable[[], None]:
    if threading.current_thread() is threading.main_thread():
        return _preexec_parent_death()
    return _preexec


def child_preexec() -> Callable[[], None]:
    """preexec_fn for a test's own long-lived child (umask 077, no core dumps,
    killed with pytest when started from the main thread)."""
    return _preexec_for_current_thread()


# ------------------------------------------------------------ ownership
def proc_start_time(pid: int, proc_root: Path = PROC) -> int | None:
    """Start time (clock ticks since boot) of ``pid``, None if it does not exist."""
    try:
        fields = (proc_root / str(pid) / "stat").read_text().rsplit(")", 1)[1].split()
        return int(fields[19])
    except (OSError, IndexError, ValueError):
        return None


def write_owner(directory: Path) -> None:
    """Record which process created ``directory`` (pid + start time, so a reused
    pid is not mistaken for the creator)."""
    pid = os.getpid()
    (directory / OWNER_FILE).write_text(json.dumps({"pid": pid, "start": proc_start_time(pid)}))
    _session_markers.append(str(directory))


def _read_owner(directory: Path, uid: int) -> tuple[int, int] | None:
    f = directory / OWNER_FILE
    try:
        st = f.lstat()
        if not stat.S_ISREG(st.st_mode) or st.st_uid != uid:
            return None
        data = json.loads(f.read_text())
        return int(data["pid"]), int(data["start"])
    except (OSError, ValueError, KeyError, TypeError):
        return None


def sweep_stale_dirs(
    tmp_root: Path | None = None, *, proc_root: Path = PROC, uid: int | None = None
) -> list[Path]:
    """Remove harness directories left by killed sessions; return what was removed.

    Only real directories named ``neu-sdk-test-*`` directly in ``tmp_root``,
    owned by ``uid``, whose owner file (a regular file of ``uid``) names a
    process that no longer exists with that start time. Anything else (no or
    unreadable owner file, symlinks, other owners, the SDK's own
    ``neutralino-py-*`` directories) is left alone.
    """
    removed: list[Path] = []
    if uid is None and not hasattr(os, "getuid"):
        return removed  # Windows: no owner proof (uid, /proc) available
    root = Path(tmp_root) if tmp_root is not None else Path(tempfile.gettempdir())
    me = os.getuid() if uid is None else uid
    try:
        candidates = sorted(root.iterdir())
    except OSError:
        return removed
    for d in candidates:
        if not d.name.startswith(TEMP_PREFIX):
            continue
        try:
            st = d.lstat()
        except OSError:
            continue
        if not stat.S_ISDIR(st.st_mode) or st.st_uid != me:
            continue
        owner = _read_owner(d, me)
        if owner is None:
            continue
        pid, start = owner
        if proc_start_time(pid, proc_root) == start:
            continue  # the creating session is still running
        shutil.rmtree(d, ignore_errors=True)
        removed.append(d)
    return removed


@dataclass
class XServer:
    display: str
    proc: subprocess.Popen[bytes]


STUB_PROGRAMS = (
    "zenity",
    "kdialog",
    "qarma",
    "matedialog",
    "notify-send",
    "xdg-open",
    "gio",
    "kde-open",
    "kde-open5",
    "gnome-open",
)

STUB_SCRIPT = """#!/bin/sh
# Recording stub for a desktop helper (neutralino-python tests).
name=$(basename "$0")
printf '%s' "$name" >> "$NEU_STUB_LOG"
for a in "$@"; do printf '\\037%s' "$a" >> "$NEU_STUB_LOG"; done
printf '\\n' >> "$NEU_STUB_LOG"
eval "out=\\${NEU_STUB_OUT_$(echo "$name" | tr '-' '_')}"
[ -n "$out" ] && printf '%s\\n' "$out"
exit 0
"""


@dataclass
class Sandbox:
    """Everything a native test child sees instead of the developer's session."""

    display: str
    home: Path
    stub_dir: Path
    stub_log: Path

    def env(self, extra: dict[str, str] | None = None) -> dict[str, str]:
        keep = {"PATH", "LANG", "LC_ALL", "LC_CTYPE", "TZ", "USER", "LOGNAME", "SHELL", "TERM"}
        env = {k: v for k, v in os.environ.items() if k in keep}
        env.update(
            {
                "DISPLAY": self.display,
                "GDK_BACKEND": "x11",
                "NO_AT_BRIDGE": "1",
                "HOME": str(self.home),
                "XDG_CONFIG_HOME": str(self.home / ".config"),
                "XDG_DATA_HOME": str(self.home / ".local" / "share"),
                "XDG_CACHE_HOME": str(self.home / ".cache"),
                "XDG_STATE_HOME": str(self.home / ".local" / "state"),
                "XDG_RUNTIME_DIR": str(self.home / "run"),
                "DBUS_SESSION_BUS_ADDRESS": "disabled:",
                "PATH": f"{self.stub_dir}:{os.environ.get('PATH', '/usr/bin:/bin')}",
                "NEU_STUB_LOG": str(self.stub_log),
            }
        )
        if extra:
            env.update(extra)
        return env

    def stub_calls(self) -> list[list[str]]:
        if not self.stub_log.exists():
            return []
        return [line.split("\x1f") for line in self.stub_log.read_text().splitlines() if line]

    def clear_stub_log(self) -> None:
        self.stub_log.write_text("")


@contextlib.contextmanager
def sandbox() -> Iterator[Sandbox]:
    home = Path(tempfile.mkdtemp(prefix=TEMP_PREFIX + "home-"))
    home.chmod(0o700)
    write_owner(home)
    for sub in (".config", ".local/share", ".cache", ".local/state", "run"):
        (home / sub).mkdir(parents=True, mode=0o700, exist_ok=True)
    stub_dir = home / "stubs"
    stub_dir.mkdir()
    for prog in STUB_PROGRAMS:
        f = stub_dir / prog
        f.write_text(STUB_SCRIPT)
        f.chmod(0o700)
    log = home / "stub.log"
    log.write_text("")
    try:
        with private_xvfb() as x:
            yield Sandbox(x.display, home, stub_dir, log)
    finally:
        shutil.rmtree(home, ignore_errors=True)


@contextlib.contextmanager
def private_xvfb() -> Iterator[XServer]:
    r, w = os.pipe()
    proc = subprocess.Popen(
        [
            "Xvfb",
            "-displayfd",
            str(w),
            "-screen",
            "0",
            "1280x1024x24",
            "-nolisten",
            "tcp",
            "-noreset",
        ],
        pass_fds=(w,),
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
        preexec_fn=_preexec_for_current_thread(),
    )
    os.close(w)
    _spawned.append(proc)
    with os.fdopen(r) as f:
        num = f.readline().strip()
    try:
        yield XServer(f":{num}", proc)
    finally:
        proc.terminate()
        try:
            proc.wait(5)
        except subprocess.TimeoutExpired:
            proc.kill()
            proc.wait(5)


def default_config(mode: str = "window", **overrides: Any) -> dict[str, Any]:
    cfg: dict[str, Any] = {
        "applicationId": "org.neutralinopython.tests",
        "version": "1.0.0",
        "defaultMode": mode,
        "port": 0,
        "documentRoot": "/resources/",
        "url": "/",
        "enableServer": True,
        "enableNativeAPI": True,
        "enableExtensions": True,
        "exportAuthInfo": True,
        "logging": {"enabled": True, "writeToLogFile": False},
        "extensions": [{"id": EXT_ID}],
        "modes": {"window": {"title": "neutralino-python tests", "width": 640, "height": 480}},
        "cli": {"binaryName": "neutralino", "resourcesPath": "/resources/"},
    }
    cfg.update(overrides)
    return cfg


@dataclass
class RuntimeInstance:
    root: Path
    proc: subprocess.Popen[bytes]
    extension_id: str
    auth: dict[str, Any] = field(default_factory=dict)

    def credentials(self) -> Any:
        from neutralino.types import Credentials

        return Credentials(
            int(self.auth["nlPort"]),
            self.auth["nlToken"],
            self.auth["nlConnectToken"],
            self.extension_id,
        )

    def stop(self) -> int:
        if self.proc.poll() is None:
            with contextlib.suppress(ProcessLookupError):
                os.killpg(self.proc.pid, signal.SIGTERM)
            try:
                self.proc.wait(5)
            except subprocess.TimeoutExpired:
                with contextlib.suppress(ProcessLookupError):
                    os.killpg(self.proc.pid, signal.SIGKILL)
                self.proc.wait(5)
        return self.proc.returncode

    def log_text(self) -> str:
        parts = []
        for name in ("runtime.stdout", "runtime.stderr"):
            p = self.root / name
            if p.exists():
                parts.append(p.read_text(errors="replace"))
        return "\n".join(parts)


def make_root() -> Path:
    root = Path(tempfile.mkdtemp(prefix=TEMP_PREFIX))
    root.chmod(0o700)
    write_owner(root)
    return root


def write_app(
    root: Path,
    config: dict[str, Any],
    index_html: str | None = None,
    extra_files: dict[str, str | bytes] | None = None,
) -> None:
    res = root / "resources"
    res.mkdir(parents=True, exist_ok=True)
    (root / "neutralino.config.json").write_text(json.dumps(config, indent=2))
    (res / "index.html").write_text(
        index_html
        or (
            "<!doctype html><html><head><meta charset='utf-8'><title>t</title>"
            "<script src='/neutralino.js'></script></head><body>test"
            "<script>Neutralino.init();</script></body></html>"
        )
    )
    js = client_js_path()
    if js.exists():
        shutil.copy(js, res / "neutralino.js")
    for rel, content in (extra_files or {}).items():
        target = root / rel
        target.parent.mkdir(parents=True, exist_ok=True)
        if isinstance(content, bytes):
            target.write_bytes(content)
        else:
            target.write_text(content)
    (root / ".tmp").mkdir(mode=0o700, exist_ok=True)


def spawn(
    root: Path,
    sb: Sandbox,
    *,
    extension_id: str = EXT_ID,
    args: list[str] | None = None,
    env_extra: dict[str, str] | None = None,
    stdin: int | None = None,
) -> RuntimeInstance:
    """Start the pinned runtime on ``root`` (returns at once).

    Called from the main thread the runtime also dies with this process
    (PR_SET_PDEATHSIG); from another thread it does not (the signal would
    fire when that thread exits).
    """
    source = binary_path()
    assert source is not None
    binary = root / binary_member()
    if not binary.exists():
        shutil.copy(source, binary)
        binary.chmod(0o700)
    out = (root / "runtime.stdout").open("wb")
    err = (root / "runtime.stderr").open("wb")
    proc = subprocess.Popen(
        [str(binary), f"--path={root}", *(args or [])],
        cwd=root,
        env=sb.env(env_extra),
        stdin=subprocess.DEVNULL if stdin is None else stdin,
        stdout=out,
        stderr=err,
        start_new_session=True,
        preexec_fn=_preexec_for_current_thread(),
    )
    out.close()
    err.close()
    _spawned.append(proc)
    return RuntimeInstance(root, proc, extension_id)


def wait_auth(inst: RuntimeInstance, timeout: float = 20.0) -> RuntimeInstance:
    """Block until the runtime exported its auth info (stops it on timeout)."""
    auth_file = inst.root / ".tmp" / "auth_info.json"
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if inst.proc.poll() is not None:
            raise RuntimeError(f"runtime exited early ({inst.proc.returncode}): {inst.log_text()}")
        try:
            inst.auth = json.loads(auth_file.read_text())
            return inst
        except (OSError, ValueError):
            time.sleep(0.03)
    inst.stop()
    raise TimeoutError("runtime did not export auth info")


def launch(
    root: Path,
    sb: Sandbox,
    *,
    extension_id: str = EXT_ID,
    args: list[str] | None = None,
    env_extra: dict[str, str] | None = None,
    timeout: float = 20.0,
    stdin: int | None = None,
) -> RuntimeInstance:
    inst = spawn(root, sb, extension_id=extension_id, args=args, env_extra=env_extra, stdin=stdin)
    return wait_auth(inst, timeout)


@contextlib.asynccontextmanager
async def runtime(
    sb: Sandbox,
    *,
    mode: str = "window",
    config: dict[str, Any] | None = None,
    index_html: str | None = None,
    extra_files: dict[str, str | bytes] | None = None,
    args: list[str] | None = None,
    env_extra: dict[str, str] | None = None,
    stdin: int | None = None,
    extension_id: str = EXT_ID,
) -> AsyncIterator[RuntimeInstance]:
    root = make_root()
    try:
        cfg = config or default_config(mode)
        write_app(root, cfg, index_html, extra_files)
        # Spawn on this (main, event-loop) thread so the runtime gets the
        # parent-death signal; only the wait for the auth file is threaded.
        inst = spawn(
            root, sb, extension_id=extension_id, args=args, env_extra=env_extra, stdin=stdin
        )
        try:
            await asyncio.to_thread(wait_auth, inst)
        except BaseException:
            await asyncio.to_thread(inst.stop)
            raise
        try:
            yield inst
        finally:
            await asyncio.to_thread(inst.stop)
    finally:
        shutil.rmtree(root, ignore_errors=True)


def _proc_info(proc_root: Path, pid: int) -> tuple[int, str, int | None, str] | None:
    """(ppid, state, real uid, cmdline) of ``pid`` or None if it is gone."""
    d = proc_root / str(pid)
    try:
        fields = (d / "stat").read_text().rsplit(")", 1)[1].split()
        state, ppid = fields[0], int(fields[1])
        cmd = (d / "cmdline").read_bytes().replace(b"\0", b" ").decode(errors="replace").strip()
    except (OSError, IndexError, ValueError):
        return None
    uid: int | None = None
    try:
        for line in (d / "status").read_text().splitlines():
            if line.startswith("Uid:"):
                uid = int(line.split()[1])
                break
    except (OSError, IndexError, ValueError):
        pass
    return ppid, state, uid, cmd


# Helper processes the stdlib starts for this interpreter (multiprocessing
# spawn/forkserver contexts); they exit when the interpreter does.
_INTERPRETER_HELPERS = (
    "from multiprocessing.resource_tracker import main",
    "from multiprocessing.forkserver import main",
)


def _is_interpreter_helper(cmd: str) -> bool:
    argv = cmd.split(" ")
    if "-c" not in argv:
        return False
    code = " ".join(argv[argv.index("-c") + 1 :])
    return code.startswith(_INTERPRETER_HELPERS)


def scan_leaks(
    proc_root: Path,
    *,
    self_pid: int,
    uid: int,
    markers: Sequence[str],
    root_pids: Iterable[int] = (),
) -> list[tuple[int, str]]:
    """Live processes of this session in ``proc_root`` (a /proc-like tree).

    A process is ours if it descends (by PPID) from ``self_pid`` or from one
    of ``root_pids``, or if it belongs to ``uid`` and one of the
    session-unique ``markers`` appears in its environment or command line.
    ``self_pid`` itself, zombies (already dead) and the multiprocessing
    resource tracker / forkserver started directly by ``self_pid`` (they exit
    with it) are not reported; other Python processes are.
    """
    info: dict[int, tuple[int, str, int | None, str]] = {}
    try:
        entries = list(proc_root.iterdir())
    except OSError:
        return []
    for d in entries:
        if d.name.isdigit():
            got = _proc_info(proc_root, int(d.name))
            if got is not None:
                info[int(d.name)] = got
    anchors = {self_pid, *root_pids}
    leaks: list[tuple[int, str]] = []
    for pid, (ppid, state, puid, cmd) in sorted(info.items()):
        if pid == self_pid or state == "Z":
            continue
        if ppid == self_pid and _is_interpreter_helper(cmd):
            continue
        ours = pid in anchors
        seen: set[int] = set()
        cur = ppid
        while not ours and cur > 1 and cur not in seen:
            if cur in anchors:
                ours = True
                break
            seen.add(cur)
            parent = info.get(cur)
            if parent is None:
                break
            cur = parent[0]
        if not ours and markers and puid == uid:
            text = cmd
            with contextlib.suppress(OSError):
                text += "\n" + (proc_root / str(pid) / "environ").read_bytes().decode(
                    errors="replace"
                )
            ours = any(m in text for m in markers)
        if ours:
            leaks.append((pid, cmd))
    return leaks


def leaked_processes() -> list[str]:
    leaks: list[str] = []
    reported: set[int] = set()
    for p in _spawned:
        if p.poll() is None:
            leaks.append(f"pid {p.pid} {p.args!r}")
            reported.add(p.pid)
    if not hasattr(os, "getuid"):
        return leaks  # Windows: no /proc to scan; only our own handles are checked
    for pid, cmd in scan_leaks(
        PROC,
        self_pid=os.getpid(),
        uid=os.getuid(),
        markers=list(_session_markers),
        root_pids=[p.pid for p in _spawned],
    ):
        if pid not in reported:
            leaks.append(f"pid {pid} {cmd[:200]}")
    return leaks
