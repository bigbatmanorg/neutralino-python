"""Owned runtime process: private instance root, launch, readiness, shutdown.

Used by :class:`~neutralino.AsyncApplication` for the main window and by the
window manager for every managed window (one runtime process each).
"""

from __future__ import annotations

import asyncio
import atexit
import collections
import concurrent.futures
import contextlib
import ctypes
import errno
import json
import logging
import os
import queue
import re
import select
import shutil
import signal
import socket
import stat
import subprocess
import sys
import tempfile
import threading
import time
from collections.abc import Callable, Mapping, Sequence
from pathlib import Path
from typing import Any, cast

from . import protocol
from ._icon import pad_png
from ._platform import is_windows, link_directory, make_private_dir, secure_directory
from .config import CONFIG_FILE
from .errors import StartupError, ValidationError
from .runtime import RuntimeInfo
from .types import Credentials, Limits

__all__ = [
    "RuntimeProcess",
    "install_signal_cleanup",
    "restore_signal_handlers",
    "sweep_stale_roots",
]

log = logging.getLogger("neutralino.supervisor")

ROOT_PREFIX = "neutralino-py-"
OWNER_FILE = ".owner"

# Runtimes started by this process and still alive, and the private instance
# roots staged for them. At interpreter exit, or when SIGTERM/SIGHUP would end
# this process, every survivor is stopped through its own handle (SIGTERM,
# short wait, SIGKILL) and the roots (which may still hold an auth export) are
# removed. Only the process that started them does this: a forked child
# inherits these sets, the atexit hook and the signal handlers (see
# _after_fork_in_child), and must never stop its parent's runtimes.
_LIVE: set[subprocess.Popen[bytes]] = set()
_ROOTS: set[Path] = set()
_FATAL_SIGNALS = ("SIGTERM", "SIGHUP")
_signals_installed = False
_replaced: list[int] = []  # fatal signals whose (default) disposition we replaced
_relay: socket.socket | None = None  # write end of the wakeup socket pair
_fatal_running = False
_owner_pid = os.getpid()


def _after_fork_in_child() -> None:
    global _owner_pid, _signals_installed, _spawner, _relay
    _LIVE.clear()
    _ROOTS.clear()
    _spawner = None  # the spawner thread does not exist in the child
    if _signals_installed:
        for signum in _replaced:
            if signal.getsignal(signum) is _on_fatal_signal:
                with contextlib.suppress(ValueError, OSError):
                    signal.signal(signum, signal.SIG_DFL)
        _replaced.clear()
        _signals_installed = False
    if _relay is not None:
        # The wakeup socket is shared with the parent: a signal of the child
        # must never reach the parent's relay (it would signal the parent).
        _unset_wakeup_fd(_relay)
        _relay.close()
        _relay = None
    _owner_pid = os.getpid()


if hasattr(os, "register_at_fork"):
    os.register_at_fork(after_in_child=_after_fork_in_child)


@atexit.register
def _stop_survivors() -> None:
    if os.getpid() != _owner_pid:
        return  # inherited from a parent process: not ours to stop
    procs = [p for p in list(_LIVE) if p.poll() is None]
    for proc in procs:
        with contextlib.suppress(OSError):
            proc.terminate()
    deadline = time.monotonic() + 3.0
    for proc in procs:
        try:
            proc.wait(max(0.0, deadline - time.monotonic()))
        except subprocess.TimeoutExpired:
            with contextlib.suppress(OSError):
                proc.kill()
            with contextlib.suppress(subprocess.TimeoutExpired):
                proc.wait(1.0)
    _LIVE.clear()
    for root in list(_ROOTS):
        _remove_tree(root)
    _ROOTS.clear()


def _on_fatal_signal(signum: int, frame: Any) -> None:
    """SIGTERM/SIGHUP with no handler of the application's own: stop owned
    runtimes, then die from the same signal (atexit does not run on signals).
    A nested call (the relay may deliver the signal a second time) returns."""
    global _fatal_running
    if _fatal_running:
        return
    _fatal_running = True
    if os.getpid() == _owner_pid:
        _stop_survivors()
    signal.signal(signum, signal.SIG_DFL)
    os.kill(os.getpid(), signum)


def _relay_signals(sock: socket.socket) -> None:
    """Wake the main thread for a fatal signal another thread received.

    Python runs signal handlers only in the main thread, and the kernel may
    deliver a process-directed signal to any thread (spawner, pipe readers,
    executor workers...). A main thread blocked in a system call (an event
    loop's select, time.sleep) then never runs the handler. The C-level
    handler writes the signal number to the wakeup fd from whatever thread it
    ran on; this thread re-directs the signal at the main thread, whose
    blocking call is interrupted so that the handler runs."""
    main = threading.main_thread().ident
    try:
        while data := sock.recv(512):
            for signum in set(data):
                if (
                    main is not None
                    and signum in _replaced
                    and signal.getsignal(signum) is _on_fatal_signal
                ):
                    with contextlib.suppress(OSError, ValueError):
                        signal.pthread_kill(main, signum)
    except OSError:
        pass
    finally:
        sock.close()


def _start_relay() -> None:
    global _relay
    if _relay is not None or not hasattr(signal, "pthread_kill"):
        return
    r, w = socket.socketpair()
    w.setblocking(False)
    try:
        previous = signal.set_wakeup_fd(w.fileno(), warn_on_full_buffer=False)
    except (ValueError, OSError):
        r.close()
        w.close()
        return
    if previous != -1:
        # Someone (an asyncio loop with signal handlers on this thread) already
        # wakes the main thread: leave their wakeup fd alone.
        signal.set_wakeup_fd(previous)
        r.close()
        w.close()
        return
    _relay = w
    threading.Thread(
        target=_relay_signals, args=(r,), name="neutralino-signal-relay", daemon=True
    ).start()


def _unset_wakeup_fd(w: socket.socket) -> None:
    with contextlib.suppress(ValueError, OSError):
        current = signal.set_wakeup_fd(-1)
        if current != w.fileno():
            signal.set_wakeup_fd(current)  # replaced by someone else since: keep theirs


def install_signal_cleanup() -> None:
    """Stop owned runtimes when this process is ended by SIGTERM or SIGHUP.

    POSIX only and only from the main thread; installs a handler only for a
    signal still at its default action, so an application's own handler is
    never replaced (it then owns shutdown). Installed once: further calls do
    nothing until :func:`restore_signal_handlers` has undone it.
    """
    global _signals_installed
    if _signals_installed or is_windows():
        return
    if threading.current_thread() is not threading.main_thread():
        return
    _signals_installed = True
    for name in _FATAL_SIGNALS:
        signum = getattr(signal, name, None)
        if signum is not None and signal.getsignal(signum) is signal.SIG_DFL:
            signal.signal(signum, _on_fatal_signal)
            _replaced.append(signum)
    if _replaced:
        _start_relay()


def restore_signal_handlers() -> bool:
    """Undo :func:`install_signal_cleanup` once this process owns no runtime.

    Only from the main thread, and only while no runtime or instance root is
    owned (otherwise nothing changes). Every signal whose handler is still
    ours gets its default action back (a handler the application installed
    since is kept), and the wakeup fd is unset again. Returns True when the
    handlers are not (or no longer) installed.
    """
    global _signals_installed, _relay
    if not _signals_installed:
        return True
    if threading.current_thread() is not threading.main_thread() or _LIVE or _ROOTS:
        return False
    for signum in _replaced:
        if signal.getsignal(signum) is _on_fatal_signal:
            signal.signal(signum, signal.SIG_DFL)
    _replaced.clear()
    if _relay is not None:
        w, _relay = _relay, None
        _unset_wakeup_fd(w)
        w.close()  # the relay thread sees EOF, closes its end and ends
    _signals_installed = False
    return True


class _Spawner:
    """Starts runtimes from one thread that lives as long as this process.

    On Linux every runtime gets ``PR_SET_PDEATHSIG(SIGKILL)``, so it dies with
    this process even when the process is SIGKILLed (atexit and signal
    handlers cannot run then). The kernel sends that signal when the *thread*
    that forked the child exits, not the process, so the fork must never
    happen on a short-lived thread such as an executor worker: it happens
    here. Daemon: at interpreter exit the atexit hook has already stopped the
    runtimes gracefully.
    """

    def __init__(self) -> None:
        self._jobs: queue.SimpleQueue[
            tuple[concurrent.futures.Future[Any], Callable[..., Any], tuple[Any, ...]]
        ] = queue.SimpleQueue()
        self._thread = threading.Thread(target=self._run, name="neutralino-spawner", daemon=True)
        self._thread.start()

    def submit(self, fn: Callable[..., Any], *args: Any) -> concurrent.futures.Future[Any]:
        fut: concurrent.futures.Future[Any] = concurrent.futures.Future()
        self._jobs.put((fut, fn, args))
        return fut

    def _run(self) -> None:
        while True:
            fut, fn, args = self._jobs.get()
            if not fut.set_running_or_notify_cancel():
                continue
            try:
                fut.set_result(fn(*args))
            except BaseException as e:  # delivered to the waiting coroutine
                fut.set_exception(e)


_spawner: _Spawner | None = None
_spawner_lock = threading.Lock()


def _get_spawner() -> _Spawner:
    global _spawner
    with _spawner_lock:
        if _spawner is None:
            _spawner = _Spawner()
        return _spawner


_PR_SET_PDEATHSIG = 1
_TRAMPOLINE_EXIT = 125
_prctl: Any = None

# Runs in the child *after* exec, in a fresh single-threaded interpreter (no
# Python between fork and exec, unlike preexec_fn): sets PR_SET_PDEATHSIG,
# makes sure the owner has not died already, then execs the runtime (same pid;
# the death signal survives exec for a non-setuid binary).
_TRAMPOLINE = (
    "import ctypes,os,sys\n"
    "f=ctypes.CDLL(None,use_errno=True).prctl\n"
    "f.argtypes=[ctypes.c_int]+[ctypes.c_ulong]*4\n"
    "f.restype=ctypes.c_int\n"
    f"if f({_PR_SET_PDEATHSIG},9,0,0,0)!=0 or os.getppid()!=int(sys.argv[1]):"
    f"os._exit({_TRAMPOLINE_EXIT})\n"
    "try:os.execv(sys.argv[2],sys.argv[2:])\n"
    "except OSError as e:\n"
    " sys.stderr.write('cannot execute the runtime: %s\\n'%e.strerror);os._exit(127)\n"
)


def _trampoline_prefix(parent_pid: int) -> list[str]:
    """Command prefix that execs the runtime with PR_SET_PDEATHSIG(SIGKILL).

    Linux only, and only with a real interpreter (a frozen application's
    ``sys.executable`` is the application itself): [] otherwise.
    """
    if not sys.platform.startswith("linux") or getattr(sys, "frozen", False):
        return []
    if not sys.executable or not os.access(sys.executable, os.X_OK):
        return []
    return [sys.executable, "-I", "-S", "-c", _TRAMPOLINE, str(parent_pid)]


def _death_signal_preexec() -> Callable[[], None] | None:
    """Fallback ``preexec_fn`` where the trampoline cannot run (a frozen
    application on Linux): ties the child's life to this process.

    Everything is resolved before the fork: the function only calls prctl,
    getppid and _exit. CPython still runs at-fork hooks in the child before
    it, which is why the trampoline is preferred. A failed prctl, or this
    process dying between fork and prctl, makes the child exit at once.
    """
    global _prctl
    if not sys.platform.startswith("linux"):
        return None
    if _prctl is None:
        try:
            prctl = ctypes.CDLL(None, use_errno=True).prctl
        except (OSError, AttributeError):
            return None
        prctl.argtypes = [ctypes.c_int, ctypes.c_ulong, ctypes.c_ulong, ctypes.c_ulong]
        prctl.restype = ctypes.c_int
        _prctl = prctl
    prctl_fn = _prctl
    parent = os.getpid()
    sig = int(signal.SIGKILL)
    getppid = os.getppid
    exit_now = os._exit

    def preexec() -> None:
        if prctl_fn(_PR_SET_PDEATHSIG, sig, 0, 0) != 0 or getppid() != parent:
            exit_now(_TRAMPOLINE_EXIT)

    return preexec


def _process_start_time(pid: int) -> str | None:
    """Kernel start time of ``pid`` (clock ticks since boot), or None."""
    try:
        stat_line = Path(f"/proc/{pid}/stat").read_text(encoding="utf-8")
    except OSError:
        return None
    # comm (field 2) may contain spaces and parentheses: split after the last ")".
    fields = stat_line.rsplit(")", 1)[-1].split()
    return fields[19] if len(fields) > 19 else None


def _write_owner(root: Path, pid: int | None = None) -> None:
    """Record which process staged ``root`` (pid + start time), so a later
    process can prove the owner is gone before removing it."""
    pid = os.getpid() if pid is None else pid
    (root / OWNER_FILE).write_text(f"{pid} {_process_start_time(pid) or 0}\n", encoding="utf-8")


def sweep_stale_roots(parent: Path | None = None) -> list[Path]:
    """Remove instance roots left behind by SDK processes that no longer run
    (e.g. SIGKILLed before they could clean up; the root may still hold an
    auth export). Linux only. A directory is removed only if it has the SDK
    prefix, is a real directory owned by this user, and holds an owner file
    whose process (pid and start time) is gone. Returns the removed roots.
    """
    if not Path("/proc/self/stat").exists():
        return []
    removed: list[Path] = []
    base = parent or Path(tempfile.gettempdir())
    try:
        candidates = list(base.glob(ROOT_PREFIX + "*"))
    except OSError:
        return []
    for root in candidates:
        try:
            st = root.lstat()
            owner = root / OWNER_FILE
            ost = owner.lstat()
            if (
                not stat.S_ISDIR(st.st_mode)
                or st.st_uid != os.getuid()
                or not stat.S_ISREG(ost.st_mode)
                or ost.st_uid != os.getuid()
            ):
                continue
            pid_text, started = owner.read_text(encoding="utf-8").split()[:2]
            pid = int(pid_text)
        except (OSError, ValueError):
            continue
        if pid == os.getpid() or _process_start_time(pid) == started:
            continue  # owner still running
        _remove_tree(root)
        removed.append(root)
    if removed:
        log.info("removed %d stale instance root(s) of SDK processes that ended", len(removed))
    return removed


_swept = False


runtime_log = logging.getLogger("neutralino.runtime")

RESOURCES_MOUNT = "/app/"
LOG_LINES = 200


class RuntimeProcess:
    """One runtime process owned by this Python process."""

    def __init__(
        self,
        runtime: RuntimeInfo,
        config: Mapping[str, Any],
        *,
        extension_id: str,
        resources: Path | None,
        cwd: Path | None = None,
        env: Mapping[str, str] | None = None,
        args: Sequence[str] = (),
        limits: Limits | None = None,
        name: str = "main",
        icon: bytes | None = None,
        program_name: str | None = None,
    ) -> None:
        """``icon``: PNG bytes staged as the window icon (directory mode only;
        a bundle's own config decides there). ``program_name``: on Linux the
        runtime starts through a symlink of that name, so GTK reports it as
        WM_CLASS and Wayland app id (spec 24 D4); ``None`` keeps the binary's
        name."""
        self.runtime = runtime
        self.config = dict(config)
        self.icon = icon
        self.program_name = program_name
        self.extension_id = extension_id
        self.resources = resources
        self.cwd = cwd or Path.cwd()
        self.env = dict(env) if env is not None else None
        self.args = list(args)
        self.limits = limits or Limits()
        self.name = name
        self.root: Path | None = None
        self.proc: subprocess.Popen[bytes] | None = None
        self.argv: list[str] = []
        self.exit_code: int | None = None
        self.exit_reason: str | None = None
        self.stdout_tail: collections.deque[str] = collections.deque(maxlen=LOG_LINES)
        self.stderr_tail: collections.deque[str] = collections.deque(maxlen=LOG_LINES)
        self._readers: list[threading.Thread] = []
        self._exit_pipe: tuple[int, int] | None = None  # wakes the readers at exit (POSIX)
        self._exited = asyncio.Event()
        self._stopping = False

    # ------------------------------------------------------------ staging
    def _stage(self) -> Path:
        global _swept
        if not _swept and not is_windows():
            _swept = True
            with contextlib.suppress(OSError):
                sweep_stale_roots()
        root = make_private_dir(ROOT_PREFIX)
        _ROOTS.add(root)
        try:
            if not is_windows():
                _write_owner(root)
            tmp = root / ".tmp"
            tmp.mkdir(mode=0o700)
            secure_directory(tmp)
            if self.resources is not None:
                if self.resources.is_dir():
                    link_directory(self.resources, root / RESOURCES_MOUNT.strip("/"))
                else:
                    link_directory(self.resources, root / "resources.neu")
            bundle = self.resources is not None and not self.resources.is_dir()
            if self.icon is not None and not bundle:
                self._stage_icon(root)
            try:
                text = json.dumps(self.config, indent=2, ensure_ascii=False)
            except (TypeError, ValueError) as e:
                raise ValidationError(f"the runtime config is not JSON-serialisable: {e}") from None
            (root / CONFIG_FILE).write_text(text, encoding="utf-8")
        except BaseException:
            _ROOTS.discard(root)
            _remove_tree(root)
            raise
        return root

    def _stage_icon(self, root: Path) -> None:
        """Write the window icon into the instance root and point the
        instance config at it, unless the config names an icon already."""
        modes = self.config.get("modes")
        window = cast("dict[str, Any]", modes).get("window") if isinstance(modes, dict) else None
        if isinstance(window, dict) and cast("dict[str, Any]", window).get("icon"):
            return
        assert self.icon is not None
        icons = root / "icons"
        icons.mkdir(mode=0o700, exist_ok=True)
        (icons / "app.png").write_bytes(pad_png(self.icon))
        new_modes: dict[str, Any] = dict(cast("dict[str, Any]", modes or {}))
        new_modes["window"] = {**cast("dict[str, Any]", window or {}), "icon": "/icons/app.png"}
        self.config["modes"] = new_modes

    def _program_path(self, root: Path) -> str:
        """argv[0]: a symlink named program_name to the runtime on Linux."""
        binary = str(self.runtime.path)
        name = self.program_name
        if not name or not sys.platform.startswith(("linux", "freebsd")):
            return binary
        if not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9._-]{0,127}", name):
            return binary
        link = root / "bin" / name
        try:
            link.parent.mkdir(mode=0o700, exist_ok=True)
            link.symlink_to(Path(binary).resolve())
        except OSError as e:
            log.debug("runtime symlink %s not created (%s): keeping the binary name", link, e)
            return binary
        return str(link)

    @property
    def auth_file(self) -> Path:
        if self.root is None:
            raise StartupError("the runtime's instance root is gone (stopped during startup)")
        return self.root / ".tmp" / "auth_info.json"

    def log_tail(self, lines: int = 40) -> str:
        out = list(self.stdout_tail)[-lines:] + [
            f"[stderr] {x}" for x in list(self.stderr_tail)[-lines:]
        ]
        return "\n".join(out)

    # ------------------------------------------------------------- launch
    async def start(self) -> Credentials:
        """Launch and wait for the exported credentials (monotonic deadline)."""
        loop = asyncio.get_running_loop()
        deadline = loop.time() + self.limits.startup_timeout
        install_signal_cleanup()  # before anything is owned (see restore_signal_handlers)
        self.root = self._stage()
        bundle = self.resources is not None and not self.resources.is_dir()
        self.argv = [
            self._program_path(self.root),
            f"--path={self.root}",
            "--res-mode=bundle" if bundle else "--res-mode=directory",
            *self.args,
        ]
        kwargs: dict[str, Any] = {}
        if is_windows():
            kwargs["creationflags"] = 0x00000200  # CREATE_NEW_PROCESS_GROUP
        else:
            kwargs["start_new_session"] = True  # terminal Ctrl-C reaches Python only
            kwargs["umask"] = 0o077  # auth file and logs are created private
        launched_at = time.time()
        # Popen runs on the spawner thread (see _Spawner). The wait for it is
        # part of the startup deadline and ends on cancellation; a spawn that
        # completes after that is stopped (and its root removed) in the
        # background by _abandon_spawn, so the handle is never lost.
        job = _get_spawner().submit(_spawn, self.argv, str(self.cwd), self.env, kwargs)
        try:
            proc: subprocess.Popen[bytes] = await asyncio.wait_for(
                asyncio.shield(asyncio.wrap_future(job)),
                max(0.0, deadline - loop.time()),
            )
        except TimeoutError:  # (an OSError subclass: before OSError)
            self._abandon_spawn(job)
            raise StartupError(
                f"the runtime could not be started within {self.limits.startup_timeout:g}s "
                "(process creation did not complete); it is stopped if it still starts",
            ) from None
        except OSError as e:
            await self._cleanup_root()
            raise StartupError(f"cannot start the runtime {self.runtime.path}: {e}") from None
        except BaseException:  # cancelled: do not wait for the spawn
            self._abandon_spawn(job)
            raise
        self.proc = proc
        _LIVE.add(proc)
        assert proc.stdout is not None and proc.stderr is not None
        if not is_windows():
            self._exit_pipe = os.pipe()
        wake = self._exit_pipe[0] if self._exit_pipe is not None else None
        # Reader threads, not asyncio pipes: processes the runtime starts (raw
        # window.create, os.spawnProcess) inherit these pipes and may outlive it.
        self._readers = [
            threading.Thread(
                target=_pump,
                args=(proc.stdout, self.stdout_tail, logging.INFO, self.name, wake),
                daemon=True,
                name=f"neutralino-log-{self.name}",
            ),
            threading.Thread(
                target=_pump,
                args=(proc.stderr, self.stderr_tail, logging.WARNING, self.name, wake),
                daemon=True,
                name=f"neutralino-err-{self.name}",
            ),
        ]
        for t in self._readers:
            t.start()
        self._watch_exit(loop)
        try:
            while True:
                if self._stopping:
                    raise StartupError("the runtime was stopped during startup")
                if self._exited.is_set():
                    raise StartupError(
                        f"runtime exited during startup with code {self.exit_code}",
                        exit_code=self.exit_code,
                        log_tail=self.log_tail(),
                    )
                creds = self._read_auth(launched_at)
                if creds is not None:
                    return creds
                if loop.time() > deadline:
                    raise StartupError(
                        f"runtime did not export credentials within "
                        f"{self.limits.startup_timeout:g}s",
                        log_tail=self.log_tail(),
                    )
                await asyncio.sleep(0.02)
        except BaseException:
            await self.stop()
            raise

    def _abandon_spawn(self, job: concurrent.futures.Future[Any]) -> None:
        """Startup gave up while the spawner had not finished this launch.

        A launch still queued is cancelled (nothing is started). Otherwise the
        process, once Popen returns, is stopped through its own handle on a
        background thread and only then is its root removed. Ownership of the
        root moves there: start() does not wait for any of this.
        """
        root, self.root = self.root, None
        if job.cancel():
            if root is not None:
                _remove_tree(root)
                _ROOTS.discard(root)
            return
        grace = self.limits.shutdown_grace
        name = self.name

        def reap() -> None:
            proc: subprocess.Popen[bytes] | None = None
            with contextlib.suppress(BaseException):
                proc = job.result()
            if proc is not None:
                log.info("stopping runtime %s that started after its startup was abandoned", name)
                _terminate(proc, grace)
                for stream in (proc.stdout, proc.stderr):
                    if stream is not None:
                        with contextlib.suppress(OSError):
                            stream.close()
                _LIVE.discard(proc)
            if root is not None:
                _remove_tree(root)
                _ROOTS.discard(root)

        job.add_done_callback(
            lambda _: threading.Thread(
                target=reap, name=f"neutralino-reap-{name}", daemon=True
            ).start()
        )

    def _read_auth(self, launched_at: float) -> Credentials | None:
        path = self.auth_file
        try:
            st = path.lstat()
        except FileNotFoundError:
            return None
        if not stat.S_ISREG(st.st_mode):
            raise StartupError("auth export is not a regular file (symlink?)")
        if not is_windows() and st.st_uid != os.getuid():
            raise StartupError("auth export is owned by another user")
        if st.st_mtime < launched_at - 2:
            return None  # stale file: not from this launch
        try:
            raw = path.read_bytes()
            return protocol.parse_auth_file(raw, self.extension_id)
        except (OSError, ValueError):
            return None  # partially written; poll again

    def remove_auth_file(self) -> None:
        """Delete the exported credentials once connected (ADR-003)."""
        with contextlib.suppress(OSError):
            self.auth_file.unlink()

    def _watch_exit(self, loop: asyncio.AbstractEventLoop) -> None:
        """waitpid on our own child only, on a daemon thread: it returns when
        the runtime exits even if grandchildren still hold its output pipes,
        and (unlike an executor worker) never makes interpreter exit wait for
        the runtime, so the atexit cleanup can run."""
        proc = self.proc
        assert proc is not None

        exit_pipe = self._exit_pipe

        def wait() -> None:
            code = proc.wait()
            _LIVE.discard(proc)
            if exit_pipe is not None:
                with contextlib.suppress(OSError):
                    os.write(exit_pipe[1], b"x")  # readers drain, then end
            with contextlib.suppress(RuntimeError):  # the loop is already closed
                loop.call_soon_threadsafe(self._on_exit, code)

        threading.Thread(target=wait, name=f"neutralino-wait-{self.name}", daemon=True).start()

    def _on_exit(self, code: int) -> None:
        self.exit_code = code
        if self.exit_reason is None:
            self.exit_reason = "stopped by SDK" if self._stopping else "runtime exited"
        self._exited.set()

    @property
    def running(self) -> bool:
        return self.proc is not None and not self._exited.is_set()

    async def wait_exit(self) -> int | None:
        await self._exited.wait()
        return self.exit_code

    @property
    def pid(self) -> int | None:
        return self.proc.pid if self.proc is not None else None

    # --------------------------------------------------------------- stop
    async def stop(self, *, graceful: Any = None) -> int | None:
        """Stop the owned runtime: graceful -> bounded wait -> terminate -> kill.

        POSIX graceful = SIGTERM (upstream's own handler); Windows graceful =
        the ``graceful`` coroutine (app.exit) when given. Only the process handle
        held here is signalled. Idempotent.
        """
        self._stopping = True
        proc = self.proc
        if proc is not None and not self._exited.is_set():
            grace = self.limits.shutdown_grace
            if is_windows() and graceful is not None:
                # Windows: app.exit over the socket; TerminateProcess afterwards.
                with contextlib.suppress(Exception):
                    await asyncio.wait_for(graceful, grace)
            else:
                if asyncio.iscoroutine(graceful):
                    graceful.close()
                # POSIX: upstream's SIGTERM handler is the graceful path (ADR-005).
                with contextlib.suppress(ProcessLookupError):
                    proc.send_signal(signal.SIGTERM)
            try:
                await asyncio.wait_for(self._exited.wait(), grace)
            except TimeoutError:
                log.warning("runtime %s ignored the graceful stop; killing it", self.name)
                with contextlib.suppress(ProcessLookupError):
                    proc.kill()  # SIGKILL / TerminateProcess, through our own handle
                await self._exited.wait()
        elif graceful is not None and asyncio.iscoroutine(graceful):
            graceful.close()
        for t in self._readers:
            # Bounded; on POSIX the readers end once the runtime has exited even
            # when a process it started still holds the pipes.
            await asyncio.to_thread(t.join, 2.0)
        if self._exit_pipe is not None and not any(t.is_alive() for t in self._readers):
            for fd in self._exit_pipe:
                with contextlib.suppress(OSError):
                    os.close(fd)
            self._exit_pipe = None
        await self._cleanup_root()
        return self.exit_code

    async def _cleanup_root(self) -> None:
        root = self.root
        if root is None:
            return
        self.root = None
        await asyncio.to_thread(_remove_tree, root)
        _ROOTS.discard(root)
        restore_signal_handlers()  # only from the main thread, once nothing is owned


def _remove_tree(root: Path) -> None:
    """Remove our instance root without following the resource link."""
    for name in ("app", "resources.neu"):
        link = root / name
        with contextlib.suppress(OSError):
            if link.is_symlink():
                link.unlink()
            elif sys.platform == "win32" and getattr(link, "is_junction", lambda: False)():
                link.rmdir()
    shutil.rmtree(root, ignore_errors=True)


def _terminate(proc: subprocess.Popen[bytes], grace: float) -> None:
    """Blocking terminate -> bounded wait -> kill of our own child."""
    with contextlib.suppress(OSError):
        proc.terminate()
    try:
        proc.wait(grace)
    except subprocess.TimeoutExpired:
        with contextlib.suppress(OSError):
            proc.kill()
        with contextlib.suppress(subprocess.TimeoutExpired):
            proc.wait(5.0)


_DRAIN_SECONDS = 1.0  # after the runtime exited: read what is buffered, then stop


def _pump(
    stream: Any, tail: collections.deque[str], level: int, name: str, wake: int | None = None
) -> None:
    """Read one runtime output pipe line by line into a bounded tail.

    Processes the runtime starts (raw window.create, os.spawnProcess) inherit
    the pipe and may outlive it, so EOF may never come. With ``wake`` (POSIX:
    the read end of a pipe written when the runtime exits) the reader drains
    what is already buffered and then ends.
    """

    def emit(raw: bytes) -> None:
        text = raw[:4000].decode("utf-8", "replace").rstrip("\r\n")
        tail.append(text)
        if runtime_log.isEnabledFor(level):
            runtime_log.log(level, "[%s] %s", name, text)

    try:
        if wake is None:
            for raw in iter(stream.readline, b""):
                emit(raw)
            return
        fd = stream.fileno()
        buf = b""
        drain_until: float | None = None
        while True:
            timeout = None if drain_until is None else max(0.0, drain_until - time.monotonic())
            ready, _, _ = select.select(
                [fd] if drain_until is not None else [fd, wake], [], [], timeout
            )
            if fd not in ready:
                if drain_until is not None:
                    break  # runtime gone and nothing more arrived in time
                drain_until = time.monotonic() + _DRAIN_SECONDS
                continue
            chunk = os.read(fd, 65536)
            if not chunk:
                break
            buf += chunk
            *lines, buf = buf.split(b"\n")
            for line in lines:
                emit(line)
            if len(buf) > 65536:
                emit(buf)
                buf = b""
        if buf:
            emit(buf)
    except (OSError, ValueError):
        pass
    finally:
        with contextlib.suppress(OSError):
            stream.close()


def _spawn(
    argv: list[str], cwd: str, env: dict[str, str] | None, kwargs: dict[str, Any]
) -> subprocess.Popen[bytes]:
    proc = _popen(argv, cwd, env, kwargs)
    _LIVE.add(proc)
    return proc


def _popen(
    argv: list[str], cwd: str, env: dict[str, str] | None, kwargs: dict[str, Any]
) -> subprocess.Popen[bytes]:
    if is_windows():
        return subprocess.Popen(
            argv,
            cwd=cwd,
            env=env,
            stdin=subprocess.DEVNULL,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            creationflags=int(kwargs.get("creationflags", 0)),
        )
    prefix = _trampoline_prefix(os.getpid())
    if prefix and not os.access(argv[0], os.X_OK):
        # The error a direct Popen raises (the trampoline could only report an
        # exit code).
        code = errno.EACCES if Path(argv[0]).exists() else errno.ENOENT
        raise OSError(code, os.strerror(code), argv[0])
    return subprocess.Popen(
        prefix + argv,
        cwd=cwd,
        env=env,
        stdin=subprocess.DEVNULL,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        start_new_session=True,
        umask=int(kwargs.get("umask", 0o077)),
        preexec_fn=None if prefix else _death_signal_preexec(),
    )
