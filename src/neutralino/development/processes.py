"""Owned development processes: ``neutralino run`` and watch-and-restart."""

from __future__ import annotations

import contextlib
import logging
import os
import shutil
import signal
import stat
import subprocess
import sys
import tempfile
import threading
import time
import weakref
from collections.abc import Callable, Generator, Iterable, Mapping, Sequence
from pathlib import Path
from typing import TYPE_CHECKING, Any

from .. import config as config_mod
from .._platform import DEV_RELOAD_READY_ENV, is_windows

log = logging.getLogger("neutralino.devtools")


if TYPE_CHECKING:
    from ..process._windows import Job

# Windows: the Job object that owns each app started by ``spawn`` (WIN-PROC-001).
# A venv's python.exe and console-script .exe files are launchers: the app is
# their child, which Popen.terminate() does not reach. The Job does.
_JOBS: weakref.WeakKeyDictionary[subprocess.Popen[bytes], Job] = weakref.WeakKeyDictionary()


def _spawn_app(
    argv: Sequence[str], cwd: Path, env: Mapping[str, str] | None
) -> subprocess.Popen[bytes]:
    """Start the app in its own process group, so a terminal Ctrl-C reaches only
    this tool, which then interrupts the app exactly once. On Windows the app
    also runs in its own kill-on-close Job object (created suspended, resumed
    once inside), so stopping it reaches every process it started."""
    if is_windows():
        from ..process._windows import CREATE_NEW_PROCESS_GROUP, popen_in_job

        proc, job = popen_in_job(
            list(argv),
            cwd=cwd,
            env=dict(env) if env is not None else None,
            creationflags=CREATE_NEW_PROCESS_GROUP,
        )
        _JOBS[proc] = job
        return proc
    with _sigint_not_inherited_ignored():
        return subprocess.Popen(list(argv), cwd=cwd, env=env, start_new_session=True)


def _ignore(signum: int, frame: Any) -> None:
    pass


@contextlib.contextmanager
def _sigint_not_inherited_ignored() -> Generator[None]:
    """An ignored SIGINT is inherited across exec: started by a parent that
    ignores it (a background job of a non-interactive shell), the app would
    ignore the interrupt this tool sends it and never stop on one SIGTERM.
    While spawning, SIGINT is caught by a no-op instead, which exec resets to
    the default in the child (POSIX, main thread only)."""
    if (
        threading.current_thread() is not threading.main_thread()
        or signal.getsignal(signal.SIGINT) is not signal.SIG_IGN
    ):
        yield
        return
    signal.signal(signal.SIGINT, _ignore)
    try:
        yield
    finally:
        signal.signal(signal.SIGINT, signal.SIG_IGN)


spawn = _spawn_app
_SIGKILL: signal.Signals = getattr(signal, "SIGKILL", signal.SIGTERM)  # Windows has no SIGKILL


def _kill_job(proc: subprocess.Popen[bytes]) -> bool:
    """Windows: terminate the app's whole Job; False when it has none."""
    job = _JOBS.get(proc)
    if job is None:
        return False
    with contextlib.suppress(OSError):
        job.terminate(1)
    return True


def _close_job(proc: subprocess.Popen[bytes], *, kill: bool) -> None:
    """Windows: drop the app's Job. ``kill``: what is left in it dies (as the
    final SIGKILL to the group on POSIX); otherwise it keeps running (the app
    ended by itself and may have started something on purpose, e.g. an update)."""
    job = _JOBS.pop(proc, None)
    if job is not None:
        if kill:
            job.close()
        else:
            job.release()


def _signal_group(proc: subprocess.Popen[bytes], sig: signal.Signals) -> None:
    with contextlib.suppress(OSError):
        if hasattr(os, "killpg"):
            os.killpg(proc.pid, sig)
        elif _kill_job(proc):
            pass
        elif sig == signal.SIGTERM:
            proc.terminate()
        else:
            proc.kill()


def stop_group(proc: subprocess.Popen[bytes], grace: float = 5.0) -> int:
    """Stop a process started by ``spawn`` and its process group: SIGTERM,
    then SIGKILL after ``grace`` seconds, then SIGKILL to what is left of the
    group (e.g. the runtime it started). Returns the exit status. On Windows
    the app's Job object is terminated: the app and every process it started."""
    if proc.poll() is None:
        _signal_group(proc, signal.SIGTERM)
        try:
            proc.wait(grace)
        except subprocess.TimeoutExpired:
            _signal_group(proc, _SIGKILL)
            proc.wait()
    if hasattr(os, "killpg"):
        with contextlib.suppress(OSError):
            os.killpg(proc.pid, _SIGKILL)
    _close_job(proc, kill=True)
    return proc.returncode


def _interrupt(proc: subprocess.Popen[bytes]) -> None:
    """Ask the app to shut down as on Ctrl-C (KeyboardInterrupt in Python)."""
    with contextlib.suppress(OSError):
        if is_windows():
            proc.send_signal(signal.CTRL_BREAK_EVENT)  # type: ignore[attr-defined]
        else:
            proc.send_signal(signal.SIGINT)


def _terminate(proc: subprocess.Popen[bytes]) -> None:
    if _kill_job(proc):  # Windows: TerminateProcess on a launcher would miss the app
        return
    with contextlib.suppress(OSError):
        proc.terminate()


def _kill(proc: subprocess.Popen[bytes]) -> None:
    if _kill_job(proc):
        return
    with contextlib.suppress(OSError):
        proc.kill()


@contextlib.contextmanager
def _termination_as_interrupt() -> Generator[None]:
    """While active, SIGTERM/SIGHUP to this tool raise KeyboardInterrupt, so the
    app child is shut down instead of being left running."""
    if is_windows() or threading.current_thread() is not threading.main_thread():
        yield
        return

    def handler(signum: int, frame: Any) -> None:
        raise KeyboardInterrupt

    previous: dict[int, Any] = {}
    for name in ("SIGTERM", "SIGHUP"):
        signum = getattr(signal, name)
        previous[signum] = signal.signal(signum, handler)
    try:
        yield
    finally:
        for signum, prev in previous.items():
            signal.signal(signum, prev)


def run_app(argv: Sequence[str], cwd: Path, env: dict[str, str] | None = None) -> int:
    """``neutralino run``: run the app and wait; Ctrl-C (or SIGTERM) interrupts
    it once and waits for its own clean shutdown, a second one terminates it,
    a third kills it. Returns the app's exit status (128+N for signal N)."""
    proc = _spawn_app(argv, cwd, env)
    interrupts = 0
    with _termination_as_interrupt():
        while True:
            try:
                code = proc.wait()
                break
            except KeyboardInterrupt:
                interrupts += 1
                if interrupts == 1:
                    _interrupt(proc)
                elif interrupts == 2:
                    _terminate(proc)
                else:
                    _kill(proc)
    _close_job(proc, kill=False)
    return code if code >= 0 else 128 - code


# ---------------------------------------------------------------------- watch
def snapshot(
    roots: Iterable[Path], exclude: set[str], *, keep: Path | None = None
) -> dict[str, tuple[int, int]]:
    """mtime/size snapshot of watched files (polling, no dependency).

    ``exclude`` names are matched against path parts below each root, never
    against the root's own location. Below ``keep`` (the frontend directory)
    ``dist``/``build`` are watched, since that is where a compiled frontend lives.
    Excluded directories and virtual environments (any directory holding a
    ``pyvenv.cfg``) are pruned without being walked. Files and directories that
    vanish or cannot be read during the walk are skipped (next poll sees them).
    """
    keep_exclude = exclude - {"dist", "build"}
    state: dict[str, tuple[int, int]] = {}

    def excluded(p: Path, root: Path) -> bool:
        if keep is not None and keep in p.parents:
            return bool(set(p.relative_to(keep).parts) & keep_exclude)
        return bool(set(p.relative_to(root).parts) & exclude)

    def record(p: Path) -> None:
        try:
            st = p.stat()
        except OSError:  # vanished or unreadable since it was listed
            return
        if stat.S_ISREG(st.st_mode):
            state[str(p)] = (st.st_mtime_ns, st.st_size)

    for root in roots:
        if not root.is_dir():
            record(root)
            continue
        # os.walk skips directories whose scan fails (onerror=None).
        for dirpath, dirnames, filenames in os.walk(root):
            here = Path(dirpath)
            if here != root and "pyvenv.cfg" in filenames:
                dirnames[:] = []  # a virtualenv: never watched
                continue
            dirnames[:] = [
                d
                for d in dirnames
                # keep walking towards ``keep`` even through an excluded name
                if not excluded(here / d, root)
                or (keep is not None and (here / d == keep or here / d in keep.parents))
            ]
            for name in filenames:
                p = here / name
                if not excluded(p, root):
                    record(p)
    return state


def classify_changes(
    before: dict[str, tuple[int, int]], after: dict[str, tuple[int, int]], frontend: Path
) -> set[str]:
    """Return {"backend", "frontend", "config"} for what changed."""
    kinds: set[str] = set()
    for path in set(before) ^ set(after) | {p for p in before if before.get(p) != after.get(p)}:
        p = Path(path)
        if p.name == config_mod.CONFIG_FILE:
            kinds.add("config")
        elif frontend in p.parents:
            kinds.add("frontend")
        elif p.suffix == ".py":
            kinds.add("backend")
    return kinds


class Watcher:
    """``neutralino run --watch``: restart the app process on backend/config
    changes, reload pages on frontend changes (SIGUSR1 -> neuDev_reloadApp on
    POSIX; restart elsewhere). Debounced; generated/cache dirs excluded."""

    EXCLUDE = {
        "dist",
        ".venv",
        "venv",
        "node_modules",
        "__pycache__",
        ".git",
        ".pytest_cache",
        ".mypy_cache",
        ".ruff_cache",
        "build",
    }

    def __init__(
        self,
        project: Path,
        entry: str,
        *,
        frontend: str = "frontend",
        debounce: float = 0.25,
        interval: float = 0.2,
        python: str = sys.executable,
        env: dict[str, str] | None = None,
        log: Callable[[str], None] = print,
    ) -> None:
        self.project = project.resolve()
        self.entry = entry
        self.frontend = (self.project / frontend).resolve()
        self.debounce = debounce
        self.interval = interval
        self.python = python
        self.env = dict(env or os.environ)
        self.env["NEUTRALINO_DEV_RELOAD"] = "1"
        self.log = log
        self.proc: subprocess.Popen[bytes] | None = None
        self.restarts = 0
        self.reloads = 0
        self._ready_dir: Path | None = None
        self._pending_reload = False
        self._exit_reported = False
        self._stop_interrupted = False

    def start_app(self) -> None:
        if self._ready_dir is None:
            self._ready_dir = Path(tempfile.mkdtemp(prefix="neutralino-watch-"))
        ready = self._ready_dir / "reload-ready"
        with contextlib.suppress(FileNotFoundError):
            ready.unlink()
        self.env[DEV_RELOAD_READY_ENV] = str(ready)
        self._pending_reload = False
        self._exit_reported = False
        self.proc = _spawn_app([self.python, self.entry], self.project, self.env)

    def reload_ready(self) -> bool:
        """True once the running app has installed its SIGUSR1 reload handler.

        Before that, SIGUSR1 would kill it (default action), so reloads wait.
        """
        proc = self.proc
        if proc is None or proc.poll() is not None or self._ready_dir is None:
            return False
        try:
            return (self._ready_dir / "reload-ready").read_text(encoding="utf-8").strip() == str(
                proc.pid
            )
        except OSError:
            return False

    def stop_app(self, grace: float = 10.0) -> int | None:
        try:
            return self._stop_proc(grace)
        finally:
            if self.proc is not None:
                _close_job(self.proc, kill=False)
            if self._ready_dir is not None:
                shutil.rmtree(self._ready_dir, ignore_errors=True)
                self._ready_dir = None

    def _stop_proc(self, grace: float) -> int | None:
        """Interrupt the app, then terminate, then kill it, each after a bounded
        wait. A Ctrl-C (or SIGTERM, while translated) during a wait moves on to
        the next step at once, as in ``run_app``; it is remembered in
        ``_stop_interrupted`` so the caller can stop too."""
        proc = self.proc
        if proc is None:
            return None
        for step in (_interrupt, _terminate, _kill):
            try:
                if proc.poll() is not None:
                    return proc.returncode
                step(proc)
                return proc.wait(grace)
            except subprocess.TimeoutExpired:
                continue
            except KeyboardInterrupt:
                self._stop_interrupted = True
                continue
        return proc.poll()

    def reload_frontend(self) -> None:
        if self.proc is None or self.proc.poll() is not None:
            return
        if is_windows():
            self.restart()
            return
        if not self.reload_ready():
            if not self._pending_reload:
                self.log("app not ready for reloads yet; reload deferred")
            self._pending_reload = True
            return
        self._pending_reload = False
        self.proc.send_signal(signal.SIGUSR1)
        self.reloads += 1

    def restart(self) -> None:
        self._stop_interrupted = False
        self.stop_app()
        if self._stop_interrupted:  # Ctrl-C while the old app was stopping
            raise KeyboardInterrupt
        self.start_app()
        self.restarts += 1

    def _poll(self) -> None:
        """Per-tick housekeeping: deliver a deferred reload, report an exit once."""
        if self._pending_reload and self.reload_ready():
            self.reload_frontend()
        proc = self.proc
        if proc is not None and proc.poll() is not None and not self._exit_reported:
            self._exit_reported = True
            self.log(f"app exited with {proc.returncode}; waiting for changes")

    def _settle(
        self, roots: list[Path], current: dict[str, tuple[int, int]]
    ) -> dict[str, tuple[int, int]]:
        """Wait for a quiet period of ``debounce`` (bounded to 20 periods)."""
        for _ in range(20):
            time.sleep(self.debounce)
            later = snapshot(roots, self.EXCLUDE, keep=self.frontend)
            if later == current:
                return later
            current = later
        return current

    def run(self, *, max_seconds: float | None = None) -> int:
        roots = [self.project]
        state = snapshot(roots, self.EXCLUDE, keep=self.frontend)
        started = time.monotonic()
        # Signals stay translated until the app is gone: a second Ctrl-C or a
        # SIGTERM during the final stop escalates it instead of killing this tool.
        with _termination_as_interrupt():
            try:
                self.start_app()
                while max_seconds is None or time.monotonic() - started < max_seconds:
                    time.sleep(self.interval)
                    self._poll()
                    new = snapshot(roots, self.EXCLUDE, keep=self.frontend)
                    if new == state:
                        continue
                    new = self._settle(roots, new)  # let editors finish writing
                    kinds = classify_changes(state, new, self.frontend)
                    state = new
                    if kinds & {"backend", "config"}:
                        self.log(f"{', '.join(sorted(kinds))} changed: restarting")
                        self.restart()
                    elif "frontend" in kinds:
                        self.log("frontend changed: reloading")
                        self.reload_frontend()
            except KeyboardInterrupt:
                pass
            finally:
                self.stop_app()
        return 0
