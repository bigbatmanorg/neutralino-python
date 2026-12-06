"""Owned development jobs (spec 10, F06): run, watch, test and build of a
project as separate processes with a bounded, redacted log.

Each job is a child in its own process group (POSIX session). ``cancel``
interrupts the group (SIGINT), then terminates it (SIGTERM), then kills it
(SIGKILL), each after a bounded wait. A job's pid is only signalled while the
job's own process has not been reaped: a waiter thread notices the exit with
``waitid(WNOWAIT)`` and leaves it unreaped (its pid, the group id, stays
reserved) while members of the group that outlived it still hold the output,
at most ``linger`` seconds; then it sweeps what is left of the group and only
then reaps the process, so a signal never reaches a pid that was handed to
someone else, and cancel and close still reach such members.

Commands are ``uv run --project ROOT ...`` (the project's Python pin and lock)
or, with ``interpreter="current"``, this interpreter. Nothing is installed by
the manager itself. Logs live in memory only; :func:`redact` removes token-like
values and the values of secret-named environment variables.
"""

from __future__ import annotations

import collections
import contextlib
import hashlib
import itertools
import os
import re
import shutil
import signal
import subprocess
import sys
import threading
import time
from collections.abc import Mapping
from dataclasses import dataclass, field
from pathlib import Path
from typing import IO, Any

from ..errors import RpcError

__all__ = [
    "INTERPRETERS",
    "KINDS",
    "LOG_KEEP_BYTES",
    "LOG_KEEP_LINES",
    "Job",
    "JobManager",
    "command",
    "redact",
]

KINDS = ("run", "watch", "test", "build")
INTERPRETERS = ("uv", "current")
LOG_KEEP_LINES = 5000
LOG_KEEP_BYTES = 64 * 1024
LINE_MAX = 4096  # longer lines are split (after redaction)
LINE_CAP = 16 * LINE_MAX  # unterminated output is cut near this size, never inside a secret
ENV_SECRET_MIN = 4  # shorter values would mask ordinary text
_NOT_SECRET = frozenset({"true", "false", "none", "null", "unset"})  # flag values
MAX_LOG_PAGE = 1000  # lines returned by one log() call
MAX_FINISHED = 32  # finished jobs kept for their logs
MAX_ARTIFACT_FILES = 10_000
GRACE = 3.0
LINGER = 10.0  # how long members that outlived the leader may hold the output

_SECRET_ENV = re.compile(
    r"TOKEN|SECRET|PASSWORD|PASSWD|API_?KEY|PRIVATE_?KEY|CREDENTIAL|_KEY$", re.IGNORECASE
)
_SECRET_NAMES = r"token|secret|password|passwd|api[_-]?key|private[_-]?key"  # noqa: S105 - a pattern
_SECRET_FLAG = re.compile(rf"(?i)--(?:[\w-]*-)?(?:{_SECRET_NAMES})")
_PATTERNS = (
    re.compile(r"(?i)\b(bearer|basic)(\s+)([A-Za-z0-9._~+/=-]{8,})"),
    # key=value / key: value / "key": "value" with a secret-looking key
    re.compile(
        rf"(?i)\b([\w.-]*(?:{_SECRET_NAMES}|authorization)[\w.-]*|[\w.-]*_key\b)"
        r"([\"']?\s*[=:]\s*)(\"[^\"]*\"|'[^']*'|\S+)"
    ),
    # --token VALUE / --api-key VALUE (the value as the next word)
    re.compile(rf"(?i)(--(?:[\w-]*-)?(?:{_SECRET_NAMES}))(?![\w-])(\s+)(?!-)(\S+)"),
)
_TOKENS = re.compile(
    r"\b(?:gh[pousr]_[A-Za-z0-9]{20,}|github_pat_[A-Za-z0-9_]{20,}|sk-[A-Za-z0-9_-]{20,}"
    r"|xox[abprs]-[A-Za-z0-9-]{10,}|AKIA[0-9A-Z]{16})\b"
)
MASK = "***"


def redact(text: str, secrets: tuple[str, ...] = ()) -> str:
    """``text`` without token-like values (``key=value``, ``key: value`` and
    ``"key": "value"`` with a secret key name, ``--token VALUE``, ``Bearer x``,
    GitHub/OpenAI/Slack/AWS key shapes) and without any of ``secrets``
    (literal values)."""
    for value in secrets:
        if value:
            text = text.replace(value, MASK)
    for pattern in _PATTERNS:
        text = pattern.sub(lambda m: f"{m.group(1)}{m.group(2)}{MASK}", text)
    return _TOKENS.sub(MASK, text)


def _redact_argv(argv: list[str], secrets: tuple[str, ...]) -> list[str]:
    """``argv`` redacted item by item; the item after a secret flag such as
    ``--token`` is masked whole."""
    out: list[str] = []
    for i, arg in enumerate(argv):
        if i and _SECRET_FLAG.fullmatch(argv[i - 1]) and not arg.startswith("-"):
            out.append(MASK)
        else:
            out.append(redact(arg, secrets))
    return out


def _env_secrets(env: Mapping[str, str]) -> tuple[str, ...]:
    """Values (:data:`ENV_SECRET_MIN`+ characters) of secret-named variables,
    longest first."""
    values = {
        v
        for k, v in env.items()
        if _SECRET_ENV.search(k) and len(v) >= ENV_SECRET_MIN and v.lower() not in _NOT_SECRET
    }
    return tuple(sorted(values, key=len, reverse=True))


def command(kind: str, root: Path, interpreter: str = "uv") -> list[str]:
    """The argv of a job ``kind`` for the project in ``root``."""
    if kind not in KINDS:
        raise ValueError(f"kind must be one of {', '.join(KINDS)}")
    if interpreter not in INTERPRETERS:
        raise ValueError(f"interpreter must be one of {', '.join(INTERPRETERS)}")
    tail = {
        "run": ["app.py"],
        "watch": ["neutralino", "run", "--watch"],
        "test": ["pytest", "-q"],
        "build": ["neutralino", "build"],
    }[kind]
    if interpreter == "current":
        if kind == "run":
            return [sys.executable, "app.py"]
        return [sys.executable, "-m", *tail]
    return ["uv", "run", "--project", str(root), *tail]


@dataclass
class Job:
    id: str
    kind: str
    root: Path
    argv: list[str]
    proc: subprocess.Popen[bytes]
    secrets: tuple[str, ...]
    started: float = field(default_factory=time.time)
    _t0: float = field(default_factory=time.monotonic)
    ended: float | None = None
    exit_code: int | None = None
    cancelled: bool = False
    exited: threading.Event = field(default_factory=threading.Event)
    lines: collections.deque[dict[str, Any]] = field(
        default_factory=lambda: collections.deque[dict[str, Any]]()
    )
    bytes: int = 0
    seq: int = 0
    artifacts: list[dict[str, Any]] | None = None
    _reaped: bool = False
    _zombie: bool = False
    _sweep: bool = False

    @property
    def pid(self) -> int:
        return self.proc.pid

    @property
    def running(self) -> bool:
        return self.exit_code is None

    @property
    def status(self) -> str:
        if self.exit_code is None:
            return "cancelling" if self.cancelled else "running"
        if self.cancelled:
            return "cancelled"
        return "succeeded" if self.exit_code == 0 else "failed"

    @property
    def duration(self) -> float:
        end = self.ended if self.ended is not None else time.time()
        return round(max(0.0, end - self.started), 3)

    def as_dict(self) -> dict[str, Any]:
        out: dict[str, Any] = {
            "id": self.id,
            "kind": self.kind,
            "root": str(self.root),
            "argv": _redact_argv(self.argv, self.secrets),
            "pid": self.pid,
            "status": self.status,
            "exit_code": self.exit_code,
            "started": self.started,
            "duration": self.duration,
            "next": self.seq,
        }
        if self.artifacts is not None:
            out["artifacts"] = self.artifacts
        return out


class JobManager:
    """The development jobs of one tool (the Designer, the Explorer, the CLI).
    Thread-safe; only processes it started are ever signalled."""

    def __init__(
        self,
        *,
        interpreter: str = "uv",
        keep_lines: int = LOG_KEEP_LINES,
        keep_bytes: int = LOG_KEEP_BYTES,
        grace: float = GRACE,
        linger: float = LINGER,
    ) -> None:
        if interpreter not in INTERPRETERS:
            raise ValueError(f"interpreter must be one of {INTERPRETERS}")
        self.interpreter = interpreter
        self.keep_lines = keep_lines
        self.keep_bytes = keep_bytes
        self.grace = grace
        self.linger = linger
        self._lock = threading.RLock()
        self._jobs: dict[str, Job] = {}
        self._ids = itertools.count(1)

    # ------------------------------------------------------------- starting
    def start(
        self,
        kind: str,
        root: Path,
        argv: list[str] | None = None,
        *,
        env: Mapping[str, str] | None = None,
    ) -> dict[str, Any]:
        if kind not in KINDS:
            raise RpcError("INVALID_PARAMS", f"kind must be one of {', '.join(KINDS)}")
        root = Path(root).resolve()
        if not root.is_dir():
            raise RpcError("NOT_FOUND", f"{root} is not a folder")
        argv = list(argv) if argv is not None else command(kind, root, self.interpreter)
        exe = argv[0]
        if os.sep not in exe and shutil.which(exe) is None:
            raise RpcError("NOT_FOUND", f"{exe} is not on PATH")
        full_env = {**os.environ, **(env or {}), "PYTHONUNBUFFERED": "1"}
        with self._lock:
            proc = _popen(argv, root, full_env)
            job = Job(
                id=f"j{next(self._ids)}",
                kind=kind,
                root=root,
                argv=argv,
                proc=proc,
                secrets=_env_secrets(full_env),
            )
            self._jobs[job.id] = job
            self._prune()
        drains = [
            threading.Thread(
                target=self._drain, args=(job, pipe, name), name=f"job-{job.id}-{name}", daemon=True
            )
            for pipe, name in ((proc.stdout, "stdout"), (proc.stderr, "stderr"))
            if pipe is not None
        ]
        for t in drains:
            t.start()
        threading.Thread(
            target=self._wait, args=(job, drains), name=f"job-{job.id}-wait", daemon=True
        ).start()
        return job.as_dict()

    def _prune(self) -> None:
        done = [j for j in self._jobs.values() if not j.running]
        for old in done[: max(0, len(done) - MAX_FINISHED)]:
            del self._jobs[old.id]

    # ---------------------------------------------------------------- output
    def _append(self, job: Job, stream: str, text: str) -> None:
        with self._lock:
            job.lines.append({"seq": job.seq, "stream": stream, "text": text})
            job.seq += 1
            job.bytes += len(text) + 1
            while job.lines and (len(job.lines) > self.keep_lines or job.bytes > self.keep_bytes):
                job.bytes -= len(job.lines.popleft()["text"]) + 1

    def _drain(self, job: Job, pipe: IO[bytes], stream: str) -> None:
        # An unterminated line is cut only once ``hold`` bytes follow the cut,
        # and never inside a secret (see _safe_cut): a secret still being
        # written is complete in the buffer before the cut is chosen.
        hold = max([LINE_MAX, *(len(s.encode("utf-8")) for s in job.secrets)])
        partial = b""
        with pipe:
            while chunk := os.read(pipe.fileno(), 65536):
                partial += chunk
                *done, partial = partial.split(b"\n")
                for raw in done:
                    self._emit(job, stream, raw)
                while len(partial) > LINE_CAP + hold:
                    cut = _safe_cut(partial, LINE_CAP, job.secrets)
                    self._emit(job, stream, partial[:cut])
                    partial = partial[cut:]
        if partial:
            self._emit(job, stream, partial)

    def _emit(self, job: Job, stream: str, raw: bytes) -> None:
        # Redact the whole piece first: a secret is never cut by the LINE_MAX split.
        text = redact(raw.decode("utf-8", "replace").rstrip("\r"), job.secrets)
        while len(text) > LINE_MAX:
            self._append(job, stream, text[:LINE_MAX])
            text = text[LINE_MAX:]
        self._append(job, stream, text)

    # ------------------------------------------------------------- lifecycle
    def _wait(self, job: Job, drains: list[threading.Thread]) -> None:
        proc = job.proc
        if hasattr(os, "waitid"):
            # Notice the exit without reaping: the pid stays ours meanwhile.
            while True:
                try:
                    os.waitid(os.P_PID, proc.pid, os.WEXITED | os.WNOWAIT)
                    break
                except InterruptedError:
                    continue
                except ChildProcessError:
                    break
            with self._lock:
                job._zombie = True  # pyright: ignore[reportPrivateUsage]
                if job._sweep:  # pyright: ignore[reportPrivateUsage]
                    _killpg(proc.pid, signal.SIGKILL)  # what is left of a cancelled group
            # The unreaped leader keeps its pid (the group id) reserved, so the
            # group can still be signalled (cancel, close) while members that
            # outlived the leader hold the output. After ``linger`` they are
            # swept: a job's processes never outlive it.
            _join(drains, self.linger)
            for sig in (signal.SIGTERM, signal.SIGKILL):
                if not any(t.is_alive() for t in drains):
                    break
                with self._lock:
                    _killpg(proc.pid, sig)
                _join(drains, self.grace)
            with self._lock:
                if job._sweep:  # pyright: ignore[reportPrivateUsage]
                    _killpg(proc.pid, signal.SIGKILL)
                code = proc.wait()
                job._reaped = True  # pyright: ignore[reportPrivateUsage]
        else:  # pragma: no cover - Windows
            code = proc.wait()
            with self._lock:
                job._reaped = True  # pyright: ignore[reportPrivateUsage]
        _join(drains, 10)  # a member that left the group may still hold a pipe
        artifacts: list[dict[str, Any]] | None = None
        try:
            if job.kind == "build" and code == 0:
                artifacts = _artifacts(job.root, job.started)
                for art in artifacts:
                    if "error" in art:
                        self._append(job, "stderr", f"artifact not hashed: {art['error']}")
        finally:  # the job always ends, whatever hashing ran into
            with self._lock:
                job.artifacts = artifacts
                job.exit_code = code
                job.ended = time.time()
            job.exited.set()

    def cancel(self, job_id: str) -> dict[str, Any]:
        """Interrupt, then terminate, then kill the job's process group. A job
        that already ended is returned as it is; nothing is signalled."""
        job = self._get(job_id)
        with self._lock:
            if job._reaped or job.exit_code is not None:  # pyright: ignore[reportPrivateUsage]
                return job.as_dict()
            job.cancelled = True
            job._sweep = True  # pyright: ignore[reportPrivateUsage]
        for sig in (signal.SIGINT, signal.SIGTERM, getattr(signal, "SIGKILL", signal.SIGTERM)):
            with self._lock:
                # An exited but unreaped leader still reserves the group id.
                if job._reaped:  # pyright: ignore[reportPrivateUsage]
                    break
                _signal(job.proc, sig)
            if job.exited.wait(self.grace):
                break
        job.exited.wait(self.grace)
        return job.as_dict()

    def wait(self, job_id: str, timeout: float | None = None) -> dict[str, Any]:
        job = self._get(job_id)
        job.exited.wait(timeout)
        return job.as_dict()

    def close(self) -> None:
        """Cancel every running job (the tool is closing)."""
        for job in self.list():
            if job["exit_code"] is None:
                self.cancel(job["id"])

    # --------------------------------------------------------------- reading
    def _get(self, job_id: Any) -> Job:
        with self._lock:
            job = self._jobs.get(job_id) if isinstance(job_id, str) else None
        if job is None:
            raise RpcError("NOT_FOUND", f"no job {job_id!r}")
        return job

    def get(self, job_id: str) -> dict[str, Any]:
        with self._lock:
            return self._get(job_id).as_dict()

    def list(self) -> list[dict[str, Any]]:
        with self._lock:
            return [j.as_dict() for j in self._jobs.values()]

    def log(self, job_id: str, since: Any = 0) -> dict[str, Any]:
        """Lines with ``seq >= since`` (at most :data:`MAX_LOG_PAGE`); ``next``
        is the ``since`` of the following call. Older lines may have been
        dropped (the log is bounded): ``dropped`` counts them."""
        if not isinstance(since, int) or isinstance(since, bool) or since < 0:
            raise RpcError("INVALID_PARAMS", "since must be a non-negative integer")
        with self._lock:
            job = self._get(job_id)
            lines = [dict(x) for x in job.lines if x["seq"] >= since][:MAX_LOG_PAGE]
            first = job.lines[0]["seq"] if job.lines else job.seq
            nxt = lines[-1]["seq"] + 1 if lines else max(since, first)
            return {
                "lines": lines,
                "next": min(nxt, job.seq),
                "dropped": max(0, first - since),
                "status": job.status,
                "exit_code": job.exit_code,
            }

    def tail(self, job_id: str, chars: int) -> str:
        with self._lock:
            job = self._get(job_id)
            out: list[str] = []
            size = 0
            for line in reversed(job.lines):
                out.append(line["text"])
                size += len(line["text"]) + 1
                if size >= chars:
                    break
        return "\n".join(reversed(out))[-chars:] if out else ""

    def buffered_bytes(self, job_id: str) -> int:
        with self._lock:
            return self._get(job_id).bytes

    def proc(self, job_id: str) -> subprocess.Popen[bytes]:
        return self._get(job_id).proc


# ---------------------------------------------------------------- helpers
def _popen(argv: list[str], cwd: Path, env: dict[str, str]) -> subprocess.Popen[bytes]:
    windows = sys.platform == "win32"  # Windows is not in the F06 scope
    try:
        return subprocess.Popen(
            argv,
            cwd=cwd,
            env=env,
            stdin=subprocess.DEVNULL,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            start_new_session=not windows,
            creationflags=getattr(subprocess, "CREATE_NEW_PROCESS_GROUP", 0) if windows else 0,
        )
    except OSError as e:
        raise RpcError("NOT_FOUND", f"could not start {argv[0]}: {e}") from None


def _join(threads: list[threading.Thread], timeout: float) -> None:
    deadline = time.monotonic() + timeout
    for t in threads:
        t.join(max(0.0, deadline - time.monotonic()))


def _killpg(pid: int, sig: signal.Signals) -> None:
    if hasattr(os, "killpg"):
        with contextlib.suppress(OSError):
            os.killpg(pid, sig)


def _signal(proc: subprocess.Popen[bytes], sig: signal.Signals) -> None:
    if hasattr(os, "killpg"):
        _killpg(proc.pid, sig)
        return
    with contextlib.suppress(OSError):  # pragma: no cover - Windows
        if sig == signal.SIGINT:
            proc.send_signal(signal.CTRL_BREAK_EVENT)  # type: ignore[attr-defined]
        else:
            proc.kill()


def _safe_cut(buf: bytes, at: int, secrets: tuple[str, ...]) -> int:
    """A byte offset near ``at`` where ``buf`` can be cut without splitting a
    character or anything :func:`redact` would mask: a cut inside a match moves
    to the start of the match (to its end when the match starts the buffer)."""
    text = buf.decode("utf-8", "surrogateescape")
    cut = len(buf[:at].decode("utf-8", "surrogateescape"))
    spans: list[tuple[int, int]] = []
    for value in secrets:
        if value:
            spans += [(m.start(), m.end()) for m in re.finditer(re.escape(value), text)]
    for pattern in (*_PATTERNS, _TOKENS):
        spans += [m.span() for m in pattern.finditer(text)]
    merged: list[list[int]] = []
    for start, end in sorted(spans):
        if merged and start <= merged[-1][1]:
            merged[-1][1] = max(merged[-1][1], end)
        else:
            merged.append([start, end])
    for start, end in merged:
        if start < cut < end:
            cut = start if start > 0 else end
            break
    return len(text[:cut].encode("utf-8", "surrogateescape"))


def _artifacts(root: Path, since: float) -> list[dict[str, Any]]:
    """Top-level entries of ``dist/`` written by the build: a file with its
    sha256, a directory with the sha256 of its sorted ``path sha256`` list.
    An entry that could not be read fully has ``sha256`` None and an ``error``
    naming the file and the reason."""
    dist = root / "dist"
    out: list[dict[str, Any]] = []
    try:
        entries = sorted(dist.iterdir()) if dist.is_dir() else []
    except OSError:
        return out  # dist/ itself vanished or is unreadable: nothing to report
    for entry in entries:
        try:
            if entry.is_symlink() or entry.stat().st_mtime < since - 2:
                continue
        except OSError:
            continue
        art: dict[str, Any] = {"path": str(entry)}
        try:
            if entry.is_file():
                art.update(sha256=_file_sha(entry), files=1)
            elif entry.is_dir():
                lines: list[str] = []
                for f in sorted(entry.rglob("*")):
                    if f.is_file() and not f.is_symlink():
                        lines.append(f"{f.relative_to(entry).as_posix()} {_file_sha(f)}\n")
                        if len(lines) >= MAX_ARTIFACT_FILES:
                            break
                digest = hashlib.sha256("".join(lines).encode("utf-8")).hexdigest()
                art.update(sha256=digest, files=len(lines))
            else:
                continue
        except OSError as e:
            where = e.filename if e.filename is not None else entry
            art.update(sha256=None, files=None, error=f"{where}: {e.strerror or e}")
        out.append(art)
    return out


def _file_sha(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as f:
        for block in iter(lambda: f.read(1 << 20), b""):
            h.update(block)
    return h.hexdigest()
