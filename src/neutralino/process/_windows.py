"""Windows backends: Job objects, pipe sessions and ConPTY sessions (pywinpty).

Ownership: every program runs in its own Job object with
``JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE``; the processes it starts join the Job,
so teardown (``TerminateJobObject``) reaches the whole tree, and the tree dies
with this process even when it is killed. Pipe programs are created suspended
and resumed only after they joined the Job, so nothing they start escapes it.
pywinpty cannot start a program suspended: a process a ConPTY program starts
in its first instants, before the assignment, can escape (residual risk,
TERM-CONPTY-001). The ConPTY host (OpenConsole.exe or conhost.exe) is put in
the same Job, so it does not outlive the session.

ConPTY renders the console screen as VT sequences: the bytes a TerminalSession
reads on Windows are the terminal's view of the program, not its raw writes.

Only this module touches Windows APIs; every function that does starts with a
``sys.platform`` check, so the module imports (and type-checks) everywhere.
"""

from __future__ import annotations

import contextlib
import ctypes
import errno
import importlib
import os
import shutil
import subprocess
import sys
import threading
import time
from pathlib import Path
from typing import Any

from ._core import (
    Backend,
    OutputQueue,
    ProcessError,
    ReaderFn,
    StartFailure,
    Stream,
    oserror_message,
)

CREATE_SUSPENDED = 0x00000004
CREATE_NEW_PROCESS_GROUP = 0x00000200
CREATE_NEW_CONSOLE = 0x00000010
CREATE_NO_WINDOW = 0x08000000
CTRL_BREAK_EVENT = 1
_KILL_ON_JOB_CLOSE = 0x00002000
_JOB_BASIC_ACCOUNTING = 1
_JOB_BASIC_PROCESS_ID_LIST = 3
_JOB_EXTENDED_LIMIT = 9
_PROCESS_TERMINATE = 0x0001
_PROCESS_SET_QUOTA = 0x0100
_PROCESS_QUERY_LIMITED = 0x1000
_SYNCHRONIZE = 0x00100000
_THREAD_SUSPEND_RESUME = 0x0002
_TH32CS_SNAPPROCESS = 0x2
_TH32CS_SNAPTHREAD = 0x4
_INVALID_HANDLE = ctypes.c_void_p(-1).value
_STILL_ACTIVE = 259
_INFINITE = 0xFFFFFFFF
_WAIT_OBJECT_0 = 0
_PIPE_POLL = 0.01  # idle pipe: how often a reader looks for data (and for a stop)
_KILL_WAIT = 5.0
_CONPTY_HOSTS = {"openconsole.exe", "conhost.exe"}
_HOST_LOCK = threading.Lock()  # one ConPTY creation at a time: the host is found by diff

_DWORD = ctypes.c_uint32
_LARGE = ctypes.c_int64


class _BasicLimit(ctypes.Structure):
    _fields_ = [
        ("PerProcessUserTimeLimit", _LARGE),
        ("PerJobUserTimeLimit", _LARGE),
        ("LimitFlags", _DWORD),
        ("MinimumWorkingSetSize", ctypes.c_size_t),
        ("MaximumWorkingSetSize", ctypes.c_size_t),
        ("ActiveProcessLimit", _DWORD),
        ("Affinity", ctypes.c_size_t),
        ("PriorityClass", _DWORD),
        ("SchedulingClass", _DWORD),
    ]


class _ExtendedLimit(ctypes.Structure):  # JOBOBJECT_EXTENDED_LIMIT_INFORMATION
    _fields_ = [
        ("Basic", _BasicLimit),
        ("IoInfo", ctypes.c_uint64 * 6),
        ("ProcessMemoryLimit", ctypes.c_size_t),
        ("JobMemoryLimit", ctypes.c_size_t),
        ("PeakProcessMemoryUsed", ctypes.c_size_t),
        ("PeakJobMemoryUsed", ctypes.c_size_t),
    ]


class _Accounting(ctypes.Structure):  # JOBOBJECT_BASIC_ACCOUNTING_INFORMATION
    _fields_ = [
        ("TotalUserTime", _LARGE),
        ("TotalKernelTime", _LARGE),
        ("ThisPeriodTotalUserTime", _LARGE),
        ("ThisPeriodTotalKernelTime", _LARGE),
        ("TotalPageFaultCount", _DWORD),
        ("TotalProcesses", _DWORD),
        ("ActiveProcesses", _DWORD),
        ("TotalTerminatedProcesses", _DWORD),
    ]


class _PidList(ctypes.Structure):  # JOBOBJECT_BASIC_PROCESS_ID_LIST, room for 1024
    _fields_ = [
        ("NumberOfAssignedProcesses", _DWORD),
        ("NumberOfProcessIdsInList", _DWORD),
        ("ProcessIdList", ctypes.c_size_t * 1024),
    ]


class _ThreadEntry(ctypes.Structure):  # THREADENTRY32
    _fields_ = [
        ("dwSize", _DWORD),
        ("cntUsage", _DWORD),
        ("th32ThreadID", _DWORD),
        ("th32OwnerProcessID", _DWORD),
        ("tpBasePri", ctypes.c_int32),
        ("tpDeltaPri", ctypes.c_int32),
        ("dwFlags", _DWORD),
    ]


class _ProcessEntry(ctypes.Structure):  # PROCESSENTRY32W
    _fields_ = [
        ("dwSize", _DWORD),
        ("cntUsage", _DWORD),
        ("th32ProcessID", _DWORD),
        ("th32DefaultHeapID", ctypes.c_size_t),
        ("th32ModuleID", _DWORD),
        ("cntThreads", _DWORD),
        ("th32ParentProcessID", _DWORD),
        ("pcPriClassBase", ctypes.c_int32),
        ("dwFlags", _DWORD),
        ("szExeFile", ctypes.c_wchar * 260),
    ]


_api_cache: Any = None


class _ProcessBasicInformation(ctypes.Structure):
    _fields_ = [
        ("Reserved1", ctypes.c_void_p),
        ("PebBaseAddress", ctypes.c_void_p),
        ("Reserved2", ctypes.c_void_p * 2),
        ("UniqueProcessId", ctypes.c_void_p),
        ("Reserved3", ctypes.c_void_p),
    ]


# 64-bit layout: PEB.ProcessParameters at 0x20, RTL_USER_PROCESS_PARAMETERS.ConsoleFlags
# at 0x18 (bit 0: ignore Ctrl+C). Verified on Windows Server 2022 against
# SetConsoleCtrlHandler(NULL, TRUE/FALSE) and CREATE_NEW_PROCESS_GROUP (F02A lab run).
_PEB_PROCESS_PARAMETERS = 0x20
_PARAMS_CONSOLE_FLAGS = 0x18


def ctrl_c_ignored() -> bool | None:
    """Whether this process ignores Ctrl+C (``SetConsoleCtrlHandler(NULL, TRUE)``,
    or inherited: started with CREATE_NEW_PROCESS_GROUP as ``neutralino run``
    does, or under OpenSSH). Children inherit the flag, ConPTY ones too. None
    when it cannot be read (not 64-bit Windows)."""
    if sys.platform != "win32" or ctypes.sizeof(ctypes.c_void_p) != 8:
        return None
    from ctypes import wintypes

    try:
        ntdll = ctypes.WinDLL("ntdll")
        query = ntdll.NtQueryInformationProcess
        query.restype = ctypes.c_long
        query.argtypes = [
            wintypes.HANDLE,
            ctypes.c_int,
            ctypes.c_void_p,
            wintypes.ULONG,
            ctypes.POINTER(wintypes.ULONG),
        ]
        info = _ProcessBasicInformation()
        size = wintypes.ULONG()
        if query(ctypes.c_void_p(-1), 0, ctypes.byref(info), ctypes.sizeof(info), size) != 0:
            return None
        if not info.PebBaseAddress:
            return None
        params = ctypes.c_void_p.from_address(info.PebBaseAddress + _PEB_PROCESS_PARAMETERS)
        if not params.value:
            return None
        flags = ctypes.c_uint32.from_address(params.value + _PARAMS_CONSOLE_FLAGS).value
    except (OSError, AttributeError, ValueError):
        return None
    return bool(flags & 1)


@contextlib.contextmanager
def _children_get_ctrl_c() -> Any:
    """Create children with Ctrl+C enabled, then restore this process's flag.
    While the flag is cleared (the CreateProcess call), a console Ctrl+C would
    reach this process too; the window is the spawn itself."""
    ignored = ctrl_c_ignored()
    if ignored:
        _api().SetConsoleCtrlHandler(None, False)
    try:
        yield
    finally:
        if ignored:
            _api().SetConsoleCtrlHandler(None, True)


def _api() -> Any:
    """kernel32 with the signatures used here (Windows only)."""
    global _api_cache
    if sys.platform != "win32":
        raise OSError(errno.ENOSYS, "Windows API used on another platform")
    if _api_cache is not None:
        return _api_cache
    from ctypes import wintypes

    k = ctypes.WinDLL("kernel32", use_last_error=True)
    h, dw, b = wintypes.HANDLE, wintypes.DWORD, wintypes.BOOL
    sigs: dict[str, tuple[Any, list[Any]]] = {
        "CreateJobObjectW": (h, [ctypes.c_void_p, wintypes.LPCWSTR]),
        "SetInformationJobObject": (b, [h, ctypes.c_int, ctypes.c_void_p, dw]),
        "QueryInformationJobObject": (b, [h, ctypes.c_int, ctypes.c_void_p, dw, ctypes.c_void_p]),
        "AssignProcessToJobObject": (b, [h, h]),
        "TerminateJobObject": (b, [h, wintypes.UINT]),
        "OpenProcess": (h, [dw, b, dw]),
        "OpenThread": (h, [dw, b, dw]),
        "ResumeThread": (dw, [h]),
        "CloseHandle": (b, [h]),
        "GetExitCodeProcess": (b, [h, ctypes.POINTER(dw)]),
        "WaitForSingleObject": (dw, [h, dw]),
        "CreateToolhelp32Snapshot": (h, [dw, dw]),
        "Thread32First": (b, [h, ctypes.c_void_p]),
        "Thread32Next": (b, [h, ctypes.c_void_p]),
        "Process32FirstW": (b, [h, ctypes.c_void_p]),
        "Process32NextW": (b, [h, ctypes.c_void_p]),
        "SetConsoleCtrlHandler": (b, [ctypes.c_void_p, b]),
        "PeekNamedPipe": (
            b,
            [h, ctypes.c_void_p, dw, ctypes.c_void_p, ctypes.POINTER(dw), ctypes.c_void_p],
        ),
    }
    for name, (restype, argtypes) in sigs.items():
        fn = getattr(k, name)
        fn.restype = restype
        fn.argtypes = argtypes
    _api_cache = k
    return k


def _win_error(what: str) -> OSError:
    if sys.platform != "win32":
        return OSError(errno.ENOSYS, f"{what}: Windows only")
    code = ctypes.get_last_error()
    err = ctypes.WinError(code)
    return OSError(err.errno, f"{what} failed: {err.strerror}", None, code)


def _os_handle(fd: int) -> int:
    if sys.platform != "win32":
        raise OSError(errno.ENOSYS, "Windows only")
    import msvcrt

    return msvcrt.get_osfhandle(fd)


class Job:
    """A Job object that kills its processes when its last handle closes."""

    def __init__(self) -> None:
        api = _api()
        handle = api.CreateJobObjectW(None, None)
        if not handle:
            raise _win_error("CreateJobObjectW")
        self.handle: int | None = handle
        try:
            self._set_flags(_KILL_ON_JOB_CLOSE)
        except OSError:
            api.CloseHandle(handle)
            self.handle = None
            raise

    def _set_flags(self, flags: int) -> None:
        info = _ExtendedLimit()
        info.Basic.LimitFlags = flags
        if not _api().SetInformationJobObject(
            self.handle, _JOB_EXTENDED_LIMIT, ctypes.byref(info), ctypes.sizeof(info)
        ):
            raise _win_error("SetInformationJobObject")

    def assign(self, pid: int) -> None:
        api = _api()
        proc = api.OpenProcess(_PROCESS_SET_QUOTA | _PROCESS_TERMINATE, False, pid)
        if not proc:
            raise _win_error(f"OpenProcess({pid})")
        try:
            if not api.AssignProcessToJobObject(self.handle, proc):
                raise _win_error(f"AssignProcessToJobObject({pid})")
        finally:
            api.CloseHandle(proc)

    def pids(self) -> list[int]:
        """Process ids currently in the Job (at most 1024)."""
        if not self.handle:
            return []
        info = _PidList()
        if not _api().QueryInformationJobObject(
            self.handle, _JOB_BASIC_PROCESS_ID_LIST, ctypes.byref(info), ctypes.sizeof(info), None
        ):
            return []
        return [int(info.ProcessIdList[i]) for i in range(info.NumberOfProcessIdsInList)]

    def active(self) -> int:
        if not self.handle:
            return 0
        info = _Accounting()
        if not _api().QueryInformationJobObject(
            self.handle, _JOB_BASIC_ACCOUNTING, ctypes.byref(info), ctypes.sizeof(info), None
        ):
            return 0
        return int(info.ActiveProcesses)

    def terminate(self, code: int = 1) -> None:
        if self.handle:
            _api().TerminateJobObject(self.handle, code)

    def wait_empty(self, timeout: float) -> bool:
        deadline = time.monotonic() + timeout
        while self.active():
            if time.monotonic() >= deadline:
                return False
            time.sleep(0.01)
        return True

    def close(self) -> None:
        """Close the handle: processes still in the Job are killed."""
        if self.handle:
            _api().CloseHandle(self.handle)
            self.handle = None

    def release(self) -> None:
        """Close the handle without killing: what is left keeps running (as a
        POSIX process left in its group after the program ended by itself)."""
        if self.handle:
            with contextlib.suppress(OSError):
                self._set_flags(0)
            self.close()


def resume_process(pid: int) -> int:
    """Resume every thread of a process created suspended; how many."""
    api = _api()
    snap = api.CreateToolhelp32Snapshot(_TH32CS_SNAPTHREAD, 0)
    if not snap or snap == _INVALID_HANDLE:
        raise _win_error("CreateToolhelp32Snapshot")
    resumed = 0
    try:
        entry = _ThreadEntry()
        entry.dwSize = ctypes.sizeof(entry)
        ok = api.Thread32First(snap, ctypes.byref(entry))
        while ok:
            if entry.th32OwnerProcessID == pid:
                th = api.OpenThread(_THREAD_SUSPEND_RESUME, False, entry.th32ThreadID)
                if th:
                    if api.ResumeThread(th) != 0xFFFFFFFF:
                        resumed += 1
                    api.CloseHandle(th)
            ok = api.Thread32Next(snap, ctypes.byref(entry))
    finally:
        api.CloseHandle(snap)
    if not resumed:
        raise OSError(errno.ESRCH, f"no thread of process {pid} could be resumed")
    return resumed


def child_processes(parent: int) -> dict[int, str]:
    """{pid: executable name} of the processes whose parent is ``parent``."""
    api = _api()
    snap = api.CreateToolhelp32Snapshot(_TH32CS_SNAPPROCESS, 0)
    if not snap or snap == _INVALID_HANDLE:
        raise _win_error("CreateToolhelp32Snapshot")
    out: dict[int, str] = {}
    try:
        entry = _ProcessEntry()
        entry.dwSize = ctypes.sizeof(entry)
        ok = api.Process32FirstW(snap, ctypes.byref(entry))
        while ok:
            if entry.th32ParentProcessID == parent:
                out[int(entry.th32ProcessID)] = str(entry.szExeFile)
            ok = api.Process32NextW(snap, ctypes.byref(entry))
    finally:
        api.CloseHandle(snap)
    return out


def pid_alive(pid: int) -> bool:
    api = _api()
    h = api.OpenProcess(_PROCESS_QUERY_LIMITED, False, pid)
    if not h:
        return False
    try:
        code = ctypes.c_uint32()
        return bool(api.GetExitCodeProcess(h, ctypes.byref(code))) and code.value == _STILL_ACTIVE
    finally:
        api.CloseHandle(h)


def popen_in_job(
    argv: list[str],
    *,
    cwd: str | Path,
    env: dict[str, str] | None,
    stdin: Any = None,
    stdout: Any = None,
    stderr: Any = None,
    creationflags: int = 0,
    startupinfo: Any = None,
) -> tuple[subprocess.Popen[bytes], Job]:
    """Start ``argv`` suspended, put it in a new kill-on-close Job, resume it."""
    job = Job()
    try:
        proc = subprocess.Popen(
            argv,
            cwd=cwd,
            env=env,
            stdin=stdin,
            stdout=stdout,
            stderr=stderr,
            creationflags=creationflags | CREATE_SUSPENDED,
            startupinfo=startupinfo,
        )
    except BaseException:
        job.close()
        raise
    try:
        job.assign(proc.pid)
        resume_process(proc.pid)
    except BaseException:
        with contextlib.suppress(OSError):
            proc.kill()
        proc.wait()
        for f in (proc.stdin, proc.stdout, proc.stderr):
            if f is not None:
                f.close()
        job.close()
        raise
    return proc, job


def _hidden_window() -> Any:
    startupinfo: Any = vars(subprocess)["STARTUPINFO"]  # Windows only
    info: Any = startupinfo()
    info.dwFlags |= 1  # STARTF_USESHOWWINDOW
    info.wShowWindow = 0  # SW_HIDE
    return info


# Runs in a short-lived helper: attaching to another console would detach this
# process from its own, so the helper attaches to the program's console and
# raises Ctrl+C there (ignoring it itself). Measured in the F02A lab run: 8 of 8
# delivered as KeyboardInterrupt, where CTRL_BREAK to a process group sharing
# our console was lost in every trial.
_CTRL_C_HELPER = (
    "import ctypes,sys\n"
    "k=ctypes.WinDLL('kernel32',use_last_error=True)\n"
    "k.FreeConsole()\n"
    "if not k.AttachConsole(int(sys.argv[1])): sys.exit(10)\n"
    "k.SetConsoleCtrlHandler(None, True)\n"
    "sys.exit(0 if k.GenerateConsoleCtrlEvent(0, 0) else 11)\n"
)


def send_ctrl_c(pid: int) -> None:
    """Ctrl+C to every process on the console of ``pid`` (a program started
    with its own console, as pipe sessions are)."""
    if getattr(sys, "frozen", False):
        raise ProcessError(
            "interrupt(): unavailable in a frozen application on Windows (it needs a "
            "Python interpreter for its helper); use close() to stop the program"
        )
    try:
        done = subprocess.run(
            [sys.executable, "-I", "-c", _CTRL_C_HELPER, str(pid)],
            creationflags=CREATE_NO_WINDOW,
            stdin=subprocess.DEVNULL,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            timeout=10,
            check=False,
        )
    except (OSError, subprocess.TimeoutExpired) as e:
        raise ProcessError(f"interrupt(): the Ctrl+C helper failed: {e}") from None
    if done.returncode == 10:
        return  # the program's console is gone: it ended meanwhile
    if done.returncode != 0:
        raise ProcessError(
            f"interrupt(): Windows refused the Ctrl+C (helper exit {done.returncode})"
        )


def _peek(handle: int) -> int | None:
    """Bytes waiting in a pipe; None once every writer closed it."""
    avail = ctypes.c_uint32()
    if not _api().PeekNamedPipe(handle, None, 0, None, ctypes.byref(avail), None):
        return None  # ERROR_BROKEN_PIPE (end) or another failure: the stream ends
    return int(avail.value)


def _read_pipe(
    fd: int, stop: threading.Event, queue: OutputQueue, stream: Stream, chunk: int
) -> None:
    """Reader thread body for a pipe: a blocking read cannot be interrupted on
    Windows, so the reader reads only what PeekNamedPipe reports."""
    handle = _os_handle(fd)
    while queue.reserve(chunk):
        while True:
            if stop.is_set():
                queue.release(chunk)
                return
            avail = _peek(handle)
            if avail is None:
                queue.release(chunk)
                return
            if avail:
                break
            stop.wait(_PIPE_POLL)
        try:
            data = os.read(fd, min(avail, chunk))
        except BaseException:
            queue.release(chunk)
            raise
        queue.put(stream, data, chunk)
        if not data:
            return


class PipeBackend(Backend):
    def __init__(
        self, argv: list[str], cwd: Path, env: dict[str, str] | None, chunk: int, stdin: bool
    ) -> None:
        self.argv = argv
        self.cwd = cwd
        self.env = env
        self.chunk = chunk
        self.use_stdin = stdin
        self.proc: subprocess.Popen[bytes] | None = None
        self.job: Job | None = None
        self._stop = threading.Event()
        self._write_lock = threading.Lock()
        self._stdin_open = stdin

    def spawn(self, deadline: float) -> None:
        try:
            proc, job = popen_in_job(
                self.argv,
                cwd=self.cwd,
                env=self.env,
                stdin=subprocess.PIPE if self.use_stdin else subprocess.DEVNULL,
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,
                # its own hidden console: interrupt() sends a real Ctrl+C there
                creationflags=CREATE_NEW_CONSOLE,
                startupinfo=_hidden_window(),
            )
        except OSError as e:
            raise StartFailure("failed", oserror_message(self.argv[0], e)) from None
        self.proc, self.job, self.pid = proc, job, proc.pid

    def readers(self) -> list[tuple[str, ReaderFn]]:
        proc = self.proc
        assert proc is not None and proc.stdout is not None and proc.stderr is not None
        stop, chunk = self._stop, self.chunk
        out: list[tuple[str, ReaderFn]] = []
        for name, fd in (("stdout", proc.stdout.fileno()), ("stderr", proc.stderr.fileno())):
            stream: Stream = "stdout" if name == "stdout" else "stderr"

            def run(queue: OutputQueue, fd: int = fd, stream: Stream = stream) -> None:
                _read_pipe(fd, stop, queue, stream, chunk)

            out.append((name, run))
        return out

    def wait_child(self) -> int:
        assert self.proc is not None
        return self.proc.wait()

    def abort_readers(self) -> None:
        self._stop.set()

    def write(self, data: bytes) -> None:
        if not self.use_stdin:
            raise ProcessError("write(): this session was created with stdin=False")
        proc = self.proc
        with self._write_lock:
            if proc is None or proc.stdin is None or not self._stdin_open:
                raise ProcessError("write(): the standard input is closed")
            view = memoryview(data)
            try:
                fd = proc.stdin.fileno()
                while view:
                    view = view[os.write(fd, view) :]
            except (OSError, ValueError):
                raise ProcessError(
                    "write(): the program no longer reads its standard input "
                    "(it ended or closed it)"
                ) from None

    def close_input(self) -> None:
        proc = self.proc
        with self._write_lock:
            if proc is not None and proc.stdin is not None and self._stdin_open:
                self._stdin_open = False
                with contextlib.suppress(OSError):
                    proc.stdin.close()

    def interrupt(self) -> None:
        proc = self.proc
        if proc is not None and proc.poll() is None:
            send_ctrl_c(proc.pid)

    def resize(self, cols: int, rows: int) -> None:
        raise ProcessError("resize(): a pipe session has no terminal size")

    def terminate_tree(self, grace: float) -> int | None:
        self._stop.set()
        proc, job = self.proc, self.job
        if job is not None:
            job.terminate(1)
            job.wait_empty(max(grace, _KILL_WAIT))
        if proc is None:
            return None
        try:
            return proc.wait(_KILL_WAIT)
        except subprocess.TimeoutExpired:
            return None

    def release(self) -> None:
        proc = self.proc
        if proc is not None:
            for f in (proc.stdin, proc.stdout, proc.stderr):
                if f is not None:
                    with contextlib.suppress(OSError):
                        f.close()
            self._stdin_open = False
        if self.job is not None:
            self.job.close()


def _winpty() -> Any:
    try:
        return importlib.import_module("winpty")
    except ImportError as e:
        raise ProcessError(
            "TerminalSession on Windows needs pywinpty (ConPTY), which is not installed "
            f'({e}); install it with: pip install "neutralino-python[terminal]"'
        ) from None


def _find_key(env: dict[str, str], name: str) -> str | None:
    for k, v in env.items():
        if k.upper() == name:
            return v
    return None


class ConPtyBackend(Backend):
    """pywinpty 3.1.2 with the ConPTY backend. At most one blocking read is
    outstanding; ``cancel_io`` is used only to end it (F00: after cancel_io the
    pipe returns empty reads for good)."""

    def __init__(
        self,
        argv: list[str],
        cwd: Path,
        env: dict[str, str] | None,
        chunk: int,
        cols: int,
        rows: int,
    ) -> None:
        self.argv = argv
        self.cwd = cwd
        self.env = env
        self.chunk = chunk
        self.cols = cols
        self.rows = rows
        self.pty: Any = None
        self.job: Job | None = None
        self.hosts: list[int] = []
        self._handle: int | None = None
        self._stop = threading.Event()
        self._write_lock = threading.Lock()

    def spawn(self, deadline: float) -> None:
        winpty = _winpty()
        env = dict(os.environ if self.env is None else self.env)
        exe = shutil.which(self.argv[0], path=_find_key(env, "PATH"))
        if exe is None:
            raise StartFailure(
                "failed", oserror_message(self.argv[0], OSError(errno.ENOENT, "not found"))
            )
        block = "".join(f"{k}={v}\0" for k, v in env.items()) + "\0"
        cmdline = subprocess.list2cmdline(self.argv[1:]) if len(self.argv) > 1 else None
        try:
            job = Job()
        except OSError as e:
            raise StartFailure("failed", f"cannot start {self.argv[0]!r}: {e}") from None
        try:
            with _HOST_LOCK:
                before = child_processes(os.getpid())
                pty = winpty.PTY(self.cols, self.rows, backend=winpty.Backend.ConPTY)
                with _children_get_ctrl_c():  # else Ctrl+C (\x03) would be ignored
                    ok = pty.spawn(exe, cmdline=cmdline, cwd=str(self.cwd), env=block)
                after = child_processes(os.getpid())
            if not ok:
                raise OSError(errno.ENOEXEC, "ConPTY could not start the program")
            job.assign(int(pty.pid))
            for pid, name in after.items():
                if pid not in before and name.lower() in _CONPTY_HOSTS:
                    with contextlib.suppress(OSError):
                        job.assign(pid)
                        self.hosts.append(pid)
            handle = _api().OpenProcess(_SYNCHRONIZE | _PROCESS_QUERY_LIMITED, False, int(pty.pid))
            if not handle:
                raise _win_error("OpenProcess")
        except Exception as e:
            job.terminate(1)
            job.close()
            if isinstance(e, OSError):
                raise StartFailure("failed", oserror_message(self.argv[0], e)) from None
            raise StartFailure("failed", f"cannot start {self.argv[0]!r} in ConPTY: {e}") from None
        self.pty, self.job, self._handle, self.pid = pty, job, handle, int(pty.pid)

    def readers(self) -> list[tuple[str, ReaderFn]]:
        pty, stop, chunk = self.pty, self._stop, self.chunk

        def run(queue: OutputQueue) -> None:
            pending = b""
            while queue.reserve(chunk):
                if not pending:
                    try:
                        text: str = pty.read(blocking=True)
                    except Exception:
                        queue.release(chunk)
                        return  # the pipe ended or was cancelled
                    if not text:
                        queue.release(chunk)
                        if stop.is_set() or not pty.isalive() or stop.wait(_PIPE_POLL):
                            return
                        continue
                    pending = text.encode("utf-8", "replace")
                # one read can exceed chunk: it is split, each piece waits for room
                queue.put("pty", pending[:chunk], chunk)
                pending = pending[chunk:]

        return [("pty", run)]

    def wait_child(self) -> int:
        api = _api()
        api.WaitForSingleObject(self._handle, _INFINITE)  # the handle lives until release()
        code = ctypes.c_uint32()
        api.GetExitCodeProcess(self._handle, ctypes.byref(code))
        return int(code.value)

    def abort_readers(self) -> None:
        self._stop.set()
        if self.pty is not None:
            with contextlib.suppress(Exception):  # "Element not found": no read pending
                self.pty.cancel_io()

    def write(self, data: bytes) -> None:
        with self._write_lock:
            if self.pty is None or self._stop.is_set():
                raise ProcessError("write(): the terminal is closed")
            try:
                self.pty.write(data.decode("utf-8", "replace"))
            except Exception as e:
                raise ProcessError(f"write(): the terminal no longer accepts input ({e})") from None

    def interrupt(self) -> None:
        self.write(b"\x03")  # ConPTY turns it into CTRL_C_EVENT for the console

    def resize(self, cols: int, rows: int) -> None:
        self.cols, self.rows = cols, rows
        if self.pty is not None:
            self.pty.set_size(cols, rows)

    def close_input(self) -> None:
        raise ProcessError(
            "a terminal session has no separate input to close; send b'\\x04' or b'\\x1a'"
        )

    def terminate_tree(self, grace: float) -> int | None:
        self._stop.set()
        if self.job is not None:
            self.job.terminate(1)
            self.job.wait_empty(max(grace, _KILL_WAIT))
        if self._handle is None:
            return None
        if _api().WaitForSingleObject(self._handle, int(_KILL_WAIT * 1000)) != _WAIT_OBJECT_0:
            return None
        code = ctypes.c_uint32()
        _api().GetExitCodeProcess(self._handle, ctypes.byref(code))
        return int(code.value)

    def release(self) -> None:
        pty, self.pty = self.pty, None
        if pty is not None:
            with contextlib.suppress(Exception):
                pty.cancel_io()
            del pty  # pywinpty closes the pseudo console when the object goes
        if self._handle is not None:
            _api().CloseHandle(self._handle)
            self._handle = None
        if self.job is not None:
            self.job.close()
