"""Versioned install layout, durable pointer, process locks and the launcher.

Standard library only and free of package-relative imports: the installer
copies this file next to the versions as ``<root>/launcher.py`` and runs it
with ``python3 -I``, before any version (and so before ``neutralino``) is
importable. ``python -m neutralino.updates.launcher`` runs the same code.

Layout of an install root (the per-app data dir, ``<data>/<app id>``, shared
with the managed installer of P07.03, which writes ``versions/``,
``current.json`` as ``{"current", "previous", "pending"}`` and takes
``install.lock``)::

    current.json        pointer: current, previous, pending, staged, trial, quarantined
    current.json.bak    the pointer before its last change (recovery)
    versions/<semver>/  complete builds (boot.py, app/, vendor/, runtime/, venv/?)
    staging/            downloads (*.part) and extraction in progress
    quarantine/<v>/     versions whose trial failed (never installed again)
    launcher.py         copy of this file (written by the installer / updater)
    launcher.log(.1)    launcher decisions (no secrets)
    install.json        the managed installer's record (launcher, desktop entry)
    uninstall.py        the managed installer's uninstaller
    .launch.lock        held by the running app (one copy at a time)
    install.lock        held briefly by whoever changes the pointer or versions/
    <anything else>     the application's own data: never touched

Trial: activating a pending version sets ``trial``; the app clears it with
``confirm_healthy()`` once its backend and page are ready. A launch that finds
``trial == current`` knows the previous start never confirmed: it rolls back to
``previous`` and quarantines the failed version.
"""

from __future__ import annotations

import contextlib
import json
import os
import re
import shutil
import subprocess
import sys
import time
from collections.abc import Generator
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, cast

POINTER = "current.json"
POINTER_BACKUP = "current.json.bak"
VERSIONS = "versions"
STAGING = "staging"
QUARANTINE = "quarantine"
LAUNCH_LOCK = ".launch.lock"
UPDATE_LOCK = "install.lock"  # shared with the managed installer (P07.03)
LOG = "launcher.log"
ENV_ROOT = "NEUTRALINO_UPDATE_ROOT"
ENV_VERSION = "NEUTRALINO_UPDATE_VERSION"
ENV_LAUNCH_FD = "NEUTRALINO_UPDATE_LAUNCH_FD"
POINTER_SCHEMA = 1
MAX_POINTER_BYTES = 64 * 1024
MAX_LOG_BYTES = 256 * 1024
MAX_QUARANTINED = 64
LAUNCHER = "launcher.py"
# Written into every command (~/.local/bin/<id>) and menu entry the installers
# create: an uninstall or reinstall touches only files that carry them.
LAUNCHER_MARKER = "# neutralino-python managed launcher"
DESKTOP_MARKER = "X-Neutralino-Python-App="
# The managed installer's own files in the install root (P07.03).
INSTALL_RECORD = "install.json"
UNINSTALLER = "uninstall.py"
# The menu entry's icon (spec 24 D5), written by the installer.
MENU_ICON = "menu-icon.png"
# Every name the installers, the updater and the launcher write in an install
# root: the only names an uninstall removes (without --purge). Anything else in
# the root is the application's own data. ``install.lock`` comes last: an
# uninstaller holds it while it removes the rest.
MANAGED_NAMES = (
    VERSIONS,
    STAGING,
    QUARANTINE,
    POINTER,
    POINTER_BACKUP,
    LAUNCHER,
    LOG,
    LOG + ".1",
    LAUNCH_LOCK,
    INSTALL_RECORD,
    UNINSTALLER,
    MENU_ICON,
    UPDATE_LOCK,
)

_NUM = r"0|[1-9]\d{0,17}"
_PRE = r"0|[1-9]\d{0,17}|\d*[A-Za-z-][0-9A-Za-z-]*"
SEMVER_RE = re.compile(
    rf"(?:{_NUM})\.(?:{_NUM})\.(?:{_NUM})(?:-(?:{_PRE})(?:\.(?:{_PRE}))*)?"
    r"(?:\+[0-9A-Za-z-]+(?:\.[0-9A-Za-z-]+)*)?"
)


class LayoutError(Exception):
    """Problems with the install root (corrupt pointer, nothing usable, lock)."""


def valid_version(v: object) -> bool:
    return isinstance(v, str) and len(v) <= 128 and SEMVER_RE.fullmatch(v) is not None


def _version_key(v: str) -> tuple[Any, ...]:
    core, _, rest = v.partition("+")[0].partition("-")
    nums = tuple(int(x) for x in core.split("."))
    pre = tuple((0, int(p)) if p.isdigit() else (1, p) for p in rest.split(".")) if rest else ()
    return (*nums, 0 if pre else 1, pre)


# ------------------------------------------------------------------ durable io
def fsync_dir(path: Path) -> None:
    if os.name != "posix":
        return
    fd = os.open(path, os.O_RDONLY)
    try:
        os.fsync(fd)
    finally:
        os.close(fd)


def atomic_write(path: Path, data: bytes, mode: int = 0o600) -> None:
    """temp file in the same directory + fsync + rename + fsync(dir)."""
    tmp = path.with_name(f".{path.name}.{os.getpid()}.tmp")
    fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC | getattr(os, "O_BINARY", 0), mode)
    try:
        with os.fdopen(fd, "wb") as f:
            f.write(data)
            f.flush()
            os.fsync(f.fileno())
        tmp.replace(path)
    except BaseException:
        with contextlib.suppress(OSError):
            tmp.unlink()
        raise
    fsync_dir(path.parent)


# ---------------------------------------------------------------------- locks
class FileLock:
    """Exclusive advisory lock on a file (``fcntl.flock`` / ``msvcrt.locking``)."""

    def __init__(self, path: Path) -> None:
        self.path = path
        self.fd: int | None = None

    def acquire(self, *, timeout: float | None = None) -> bool:
        """Take the lock; ``timeout=0`` tries once, ``None`` waits forever."""
        if self.fd is not None:
            return True
        fd = os.open(self.path, os.O_RDWR | os.O_CREAT, 0o600)
        deadline = None if timeout is None else time.monotonic() + timeout
        while True:
            if _try_lock(fd):
                if _same_file(fd, self.path):
                    self.fd = fd
                    return True
                # The holder unlinked the file (uninstall) before releasing it:
                # this lock guards nothing; lock the file now at the path.
                _unlock(fd)
                os.close(fd)
                fd = os.open(self.path, os.O_RDWR | os.O_CREAT, 0o600)
                continue
            if deadline is not None and time.monotonic() >= deadline:
                os.close(fd)
                return False
            time.sleep(0.05)

    def release(self) -> None:
        if self.fd is not None:
            fd, self.fd = self.fd, None
            with contextlib.suppress(OSError):
                _unlock(fd)
            os.close(fd)

    @contextlib.contextmanager
    def held(self, timeout: float | None = 30.0) -> Generator[None]:
        if not self.acquire(timeout=timeout):
            raise LayoutError(f"{self.path.name} is held by another process")
        try:
            yield
        finally:
            self.release()


def _same_file(fd: int, path: Path) -> bool:
    """``fd`` is still the file at ``path`` (POSIX allows unlinking a locked file;
    Windows does not, so there this always holds)."""
    if os.name == "nt":  # pragma: no cover
        return True
    try:
        a, b = os.fstat(fd), path.stat()
    except OSError:
        return False
    return (a.st_dev, a.st_ino) == (b.st_dev, b.st_ino)


if os.name == "nt":  # pragma: no cover - exercised on Windows only
    import msvcrt

    def _try_lock(fd: int) -> bool:
        try:
            os.lseek(fd, 0, os.SEEK_SET)
            msvcrt.locking(fd, msvcrt.LK_NBLCK, 1)  # pyright: ignore[reportAttributeAccessIssue,reportUnknownMemberType]
            return True
        except OSError:
            return False

    def _unlock(fd: int) -> None:
        os.lseek(fd, 0, os.SEEK_SET)
        msvcrt.locking(fd, msvcrt.LK_UNLCK, 1)  # pyright: ignore[reportAttributeAccessIssue,reportUnknownMemberType]

else:
    import fcntl

    def _try_lock(fd: int) -> bool:
        try:
            fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
            return True
        except OSError:
            return False

    def _unlock(fd: int) -> None:
        fcntl.flock(fd, fcntl.LOCK_UN)


# -------------------------------------------------------------------- pointer
@dataclass
class Pointer:
    current: str | None = None
    previous: str | None = None
    pending: str | None = None  # activates at next start
    staged: str | None = None  # downloaded, waits for activate_staged() (activation = prompt)
    trial: str | None = None  # started but not yet confirmed healthy
    quarantined: list[str] = field(default_factory=list[str])

    def to_json(self) -> bytes:
        doc = {
            "schema": POINTER_SCHEMA,
            "current": self.current,
            "previous": self.previous,
            "pending": self.pending,
            "staged": self.staged,
            "trial": self.trial,
            "quarantined": self.quarantined[-MAX_QUARANTINED:],
        }
        return (json.dumps(doc, indent=2) + "\n").encode()

    @classmethod
    def from_json(cls, raw: bytes) -> Pointer:
        try:
            d = json.loads(raw)
        except (ValueError, RecursionError):
            raise LayoutError("pointer is not JSON") from None
        if not isinstance(d, dict):
            raise LayoutError("pointer has an unknown schema")
        doc = cast("dict[str, Any]", d)
        # The managed installer writes {"current", "previous", "pending"} without "schema".
        if doc.get("schema", POINTER_SCHEMA) != POINTER_SCHEMA:
            raise LayoutError("pointer has an unknown schema")
        out = cls()
        for key in ("current", "previous", "pending", "staged", "trial"):
            v = doc.get(key)
            if v is not None and not valid_version(v):
                raise LayoutError(f"pointer field {key} is not a version")
            setattr(out, key, v)
        q: object = doc.get("quarantined", [])
        if not isinstance(q, list):
            raise LayoutError("pointer field quarantined is invalid")
        items = cast("list[object]", q)
        if not all(valid_version(v) for v in items):
            raise LayoutError("pointer field quarantined is invalid")
        out.quarantined = [str(v) for v in items]
        return out


class Layout:
    def __init__(self, root: str | os.PathLike[str]) -> None:
        self.root = Path(root)
        self.versions = self.root / VERSIONS
        self.staging = self.root / STAGING
        self.quarantine_dir = self.root / QUARANTINE
        self.pointer_path = self.root / POINTER
        self.backup_path = self.root / POINTER_BACKUP
        self.log_path = self.root / LOG

    def ensure(self) -> None:
        for d in (self.root, self.versions, self.staging):
            d.mkdir(parents=True, exist_ok=True, mode=0o700)

    def update_lock(self) -> FileLock:
        self.root.mkdir(parents=True, exist_ok=True, mode=0o700)
        return FileLock(self.root / UPDATE_LOCK)

    def launch_lock(self) -> FileLock:
        self.root.mkdir(parents=True, exist_ok=True, mode=0o700)
        return FileLock(self.root / LAUNCH_LOCK)

    def version_dir(self, version: str) -> Path:
        if not valid_version(version):
            raise LayoutError(f"not a version: {version[:64]!r}")
        return self.versions / version

    # ------------------------------------------------------------- logging
    def note(self, message: str) -> None:
        line = f"{time.strftime('%Y-%m-%d %H:%M:%S')} {message}\n"
        with contextlib.suppress(OSError):
            if self.log_path.exists() and self.log_path.stat().st_size > MAX_LOG_BYTES:
                self.log_path.replace(self.log_path.with_name(LOG + ".1"))
            fd = os.open(self.log_path, os.O_WRONLY | os.O_CREAT | os.O_APPEND, 0o600)
            with os.fdopen(fd, "a", encoding="utf-8") as f:
                f.write(line)

    # ------------------------------------------------------------- pointer
    def read_pointer(self) -> Pointer:
        """The pointer; an empty one if none exists; ``LayoutError`` if corrupt."""
        try:
            with self.pointer_path.open("rb") as f:
                raw = f.read(MAX_POINTER_BYTES + 1)
        except FileNotFoundError:
            return Pointer()
        if len(raw) > MAX_POINTER_BYTES:
            raise LayoutError("pointer is too large")
        return Pointer.from_json(raw)

    def write_pointer(self, p: Pointer) -> None:
        """Durably replace the pointer, keeping the old one as the backup."""
        self.root.mkdir(parents=True, exist_ok=True, mode=0o700)
        with contextlib.suppress(OSError, LayoutError):
            old = self.pointer_path.read_bytes()
            Pointer.from_json(old)  # only a valid pointer becomes the backup
            atomic_write(self.backup_path, old)
        atomic_write(self.pointer_path, p.to_json())

    def recover_pointer(self) -> tuple[Pointer, list[str]]:
        """The pointer, else its backup, else one rebuilt from versions/."""
        notes: list[str] = []
        try:
            return self.read_pointer(), notes
        except (LayoutError, OSError) as e:
            notes.append(f"pointer unreadable ({e}); trying the backup")
        try:
            with self.backup_path.open("rb") as f:
                p = Pointer.from_json(f.read(MAX_POINTER_BYTES + 1))
            notes.append("restored the pointer from current.json.bak")
            return p, notes
        except (LayoutError, OSError):
            pass
        best = self.best_installed(set())
        notes.append(f"rebuilt the pointer from versions/ (current: {best})")
        return Pointer(current=best), notes

    # ------------------------------------------------------------- versions
    def usable(self, version: str | None) -> bool:
        """A complete version: ``boot.py`` (or a ``release.json``-named entry)
        exists, and if it has a managed venv its interpreter exists."""
        if not version or not valid_version(version):
            return False
        d = self.versions / version
        try:
            if d.is_symlink() or not d.is_dir():
                return False
            if not (d / "boot.py").is_file():
                return False
            if (d / "venv").exists() and venv_python(d) is None:
                return False
        except OSError:
            return False
        return True

    def installed(self) -> list[str]:
        try:
            names = [p.name for p in self.versions.iterdir() if valid_version(p.name)]
        except OSError:
            return []
        return sorted(names, key=_version_key)

    def best_installed(self, exclude: set[str]) -> str | None:
        for v in reversed(self.installed()):
            if v not in exclude and self.usable(v):
                return v
        return None

    def quarantine(self, p: Pointer, version: str) -> None:
        """Move a failed version out of versions/ and never install it again."""
        src = self.versions / version
        if src.is_dir() and not src.is_symlink():
            self.quarantine_dir.mkdir(exist_ok=True, mode=0o700)
            dest = self.quarantine_dir / version
            if dest.exists():
                shutil.rmtree(dest, ignore_errors=True)
            src.replace(dest)
            fsync_dir(self.versions)
        if version not in p.quarantined:
            p.quarantined.append(version)


def venv_python(version_dir: Path) -> Path | None:
    for rel in (("venv", "bin", "python"), ("venv", "Scripts", "python.exe")):
        cand = version_dir.joinpath(*rel)
        if cand.is_file() and os.access(cand, os.X_OK):
            return cand
    return None


def resolve_launch(layout: Layout) -> str:
    """Pick the version to start and apply trial/rollback/activation.

    Must be called with the update lock held (the launch lock too)."""
    p, notes = layout.recover_pointer()
    for n in notes:
        layout.note(n)
    before = p.to_json()
    quarantined = set(p.quarantined)

    if p.trial is not None and p.trial == p.current:
        failed = p.trial
        if p.previous and layout.usable(p.previous) and p.previous not in quarantined:
            layout.note(
                f"version {failed} never confirmed a healthy start; rolling back to {p.previous}"
            )
            p.current, p.previous, p.trial = p.previous, None, None
            layout.quarantine(p, failed)
            if p.pending == failed:
                p.pending = None
        else:
            layout.note(f"version {failed} never confirmed, but there is nothing to roll back to")
            p.trial = None
    elif p.trial is not None:
        p.trial = None  # stale (pointer was changed since)

    if p.pending is not None:
        pend = p.pending
        p.pending = None
        if pend in quarantined or pend in p.quarantined:
            layout.note(f"pending version {pend} is quarantined; ignoring it")
        elif not layout.usable(pend):
            layout.note(f"pending version {pend} is incomplete; ignoring it")
        elif pend != p.current:
            layout.note(f"activating {pend} (trial; previous {p.current})")
            p.previous, p.current, p.trial = p.current, pend, pend

    if not layout.usable(p.current):
        if p.previous and layout.usable(p.previous) and p.previous not in p.quarantined:
            layout.note(f"version {p.current} is not usable; starting {p.previous}")
            p.current, p.previous, p.trial = p.previous, None, None
        else:
            best = layout.best_installed(set(p.quarantined) | ({p.current} if p.current else set()))
            if best is None:
                raise LayoutError(
                    f"no usable version installed in {layout.versions} (reinstall the application)"
                )
            layout.note(f"version {p.current} is not usable; starting {best}")
            p.current, p.previous, p.trial = best, None, None

    if p.to_json() != before or notes:
        layout.write_pointer(p)
    assert p.current is not None
    return p.current


def set_initial(layout: Layout, version: str) -> None:
    """A fresh install of ``version``: trusted, no trial, no rollback target."""
    if not layout.usable(version):
        raise LayoutError(f"version {version} is not completely installed")
    try:
        old = layout.read_pointer()
    except LayoutError:
        old = Pointer()
    q = [v for v in old.quarantined if v != version]
    layout.write_pointer(Pointer(current=version, quarantined=q))
    layout.note(f"installed {version}")


# ------------------------------------------------- install / uninstall (install.sh)
@contextlib.contextmanager
def exclusive(layout: Layout) -> Generator[None]:
    """Both locks, without waiting: the app is not running (``.launch.lock``)
    and no other installer or updater changes the root (``install.lock``)."""
    launch = layout.launch_lock()
    if not launch.acquire(timeout=0):
        raise LayoutError("the application is running; close it, then try again")
    try:
        update = layout.update_lock()
        if not update.acquire(timeout=0):
            raise LayoutError(
                "another installation or update of this application is in progress "
                f"({UPDATE_LOCK} is held); try again when it has finished"
            )
        try:
            yield
        finally:
            update.release()
    finally:
        launch.release()


def owned_file(path: Path, marker: str) -> bool:
    """A regular file (never a link) whose first 4 KiB contain ``marker``."""
    try:
        if path.is_symlink() or not path.is_file():
            return False
        with path.open("rb") as f:
            return marker.encode() in f.read(4096)
    except OSError:
        return False


def _remove(path: Path) -> bool:
    """Remove a file, a link (never followed) or a directory tree."""
    if path.is_symlink() or path.is_file():
        path.unlink()
        return True
    if path.is_dir():
        shutil.rmtree(path)
        return True
    return False


def _desktop_escape(text: str) -> str:
    for a, b in (("\\", "\\\\"), ("\n", "\\n"), ("\t", "\\t"), ("\r", "\\r")):
        text = text.replace(a, b)
    return text


def _slots(layout: Layout, command: Path | None, desktop: Path | None) -> list[tuple[Path, str]]:
    out = [(command, LAUNCHER_MARKER), (desktop, DESKTOP_MARKER + layout.root.name)]
    return [(p, m) for p, m in out if p is not None]


def install_unpacked(
    layout: Layout,
    version: str,
    source: Path,
    *,
    command: Path | None = None,
    desktop: Path | None = None,
    name: str = "",
) -> None:
    """Install the unpacked build ``source`` (a directory beside ``versions/``)
    as ``version``, make it current and write ``launcher.py``, the command and
    the menu entry. Call it inside :func:`exclusive`.

    A complete ``versions/<version>`` stays as it is (``source`` is left for
    the caller to delete); an incomplete one is replaced whole by renames.
    The command and the menu entry are written only over files this
    package's installers wrote (refused before anything changes)."""
    for path, marker in _slots(layout, command, desktop):
        if (path.exists() or path.is_symlink()) and not owned_file(path, marker):
            raise LayoutError(
                f"{path} exists and was not written by this installer; remove or rename it first"
            )
    dest = layout.version_dir(version)
    layout.ensure()
    if not layout.usable(version):
        if source.is_symlink() or not (source / "boot.py").is_file():
            raise LayoutError(f"{source} is not a complete build (no boot.py)")
        aside: Path | None = None
        if dest.exists() or dest.is_symlink():
            aside = layout.staging / f".{version}.replaced.{os.getpid()}"
            dest.replace(aside)
        try:
            source.replace(dest)
        except OSError:
            if aside is not None:
                aside.replace(dest)
            raise
        fsync_dir(layout.versions)
        if aside is not None:
            _remove(aside)
    set_initial(layout, version)
    code = dest.joinpath("vendor", "neutralino", "updates", "_layout.py").read_bytes()
    atomic_write(layout.root / LAUNCHER, code, 0o644)
    if command is not None:

        def quote(path: Path) -> str:  # always single-quoted (as the shell installer wrote it)
            return "'" + str(path).replace("'", "'\\''") + "'"

        command.parent.mkdir(parents=True, exist_ok=True)
        launcher, root = quote(layout.root / LAUNCHER), quote(layout.root)
        text = (
            f"#!/bin/sh\n{LAUNCHER_MARKER}\n"
            f"# {layout.root.name} command (written by its installer).\n"
            f'exec python3 -I {launcher} --app-dir {root} -- "$@"\n'
        )
        atomic_write(command, text.encode(), 0o755)
        command.chmod(0o755)
    if desktop is not None:
        desktop.parent.mkdir(parents=True, exist_ok=True)
        exec_ = '"' + re.sub(r'(["`$\\])', r"\\\1", str(command or "")) + '"'
        text = (
            f"[Desktop Entry]\nType=Application\nName={_desktop_escape(name)}\n"
            f"Exec={_desktop_escape(exec_).replace('%', '%%')}\nTerminal=false\n"
            f"Categories=Utility;\n{DESKTOP_MARKER}{layout.root.name}\n"
        )
        atomic_write(desktop, text.encode(), 0o644)
    layout.note(f"installed {version} from {source.name}")


def uninstall(
    layout: Layout, *, command: Path | None = None, desktop: Path | None = None
) -> list[Path]:
    """Remove the names in :data:`MANAGED_NAMES` (never the app's own data) and
    the command / menu entry if this package's installers wrote them. Call it
    inside :func:`exclusive`; ``install.lock`` is left for the caller to
    remove after releasing it."""
    removed: list[Path] = []
    for path, marker in _slots(layout, command, desktop):
        if owned_file(path, marker):
            path.unlink()
            removed.append(path)
    for name in MANAGED_NAMES:
        path = layout.root / name
        if name != UPDATE_LOCK and _remove(path):
            removed.append(path)
    return removed


def _install_main(
    layout: Layout, op: str, version: str | None, source: str | None, opts: dict[str, str]
) -> int:
    command = Path(opts["--command"]) if "--command" in opts else None
    desktop = Path(opts["--desktop"]) if "--desktop" in opts else None
    try:
        with exclusive(layout):
            if op == "install":
                if not version or not source:
                    sys.stderr.write(_usage())
                    return 2
                install_unpacked(
                    layout,
                    version,
                    Path(source).absolute(),
                    command=command,
                    desktop=desktop,
                    name=opts.get("--name", layout.root.name),
                )
            else:
                for path in uninstall(layout, command=command, desktop=desktop):
                    print(f"removed  {path}")
        if op == "uninstall" and _remove(layout.root / UPDATE_LOCK):
            print(f"removed  {layout.root / UPDATE_LOCK}")
    except (LayoutError, OSError) as e:
        sys.stderr.write(f"launcher: {e}\n")
        return 1
    return 0


def _release_inherited_lock(layout: Layout) -> None:
    """A restarting app execs the launcher with its launch lock still open:
    close that descriptor (only if it really is this root's lock file)."""
    raw = os.environ.pop(ENV_LAUNCH_FD, "")
    if not raw.isdigit():
        return
    fd = int(raw)
    try:
        st = os.fstat(fd)
        lock = (layout.root / LAUNCH_LOCK).stat()
    except OSError:
        return
    if (st.st_dev, st.st_ino) == (lock.st_dev, lock.st_ino):
        os.close(fd)


def _usage() -> str:
    return (
        "usage: launcher.py --app-dir DIR [--print | --set-initial VERSION] [-- APP ARGS...]\n"
        "       launcher.py --app-dir DIR --install VERSION --from DIR [--command FILE]"
        " [--desktop FILE] [--name NAME]\n"
        "       launcher.py --app-dir DIR --uninstall [--command FILE] [--desktop FILE]\n"
    )


def main(argv: list[str] | None = None) -> int:
    args = list(sys.argv[1:] if argv is None else argv)
    app_args: list[str] = []
    if "--" in args:
        i = args.index("--")
        args, app_args = args[:i], args[i + 1 :]
    root: str | None = None
    show = False
    initial: str | None = None
    op: str | None = None
    version: str | None = None
    source: str | None = None
    opts: dict[str, str] = {}
    it = iter(args)
    for a in it:
        if a == "--app-dir":
            root = next(it, None)
        elif a.startswith("--app-dir="):
            root = a.split("=", 1)[1]
        elif a == "--print":
            show = True
        elif a == "--set-initial":
            initial = next(it, None)
        elif a == "--install":
            op, version = "install", next(it, None)
        elif a == "--uninstall":
            op = "uninstall"
        elif a == "--from":
            source = next(it, None)
        elif a in ("--command", "--desktop", "--name") and (value := next(it, None)) is not None:
            opts[a] = value
        elif a in ("-h", "--help"):
            sys.stdout.write(_usage())
            return 0
        else:
            sys.stderr.write(f"launcher: unknown argument {a!r}\n" + _usage())
            return 2
    if not root:
        sys.stderr.write(_usage())
        return 2
    layout = Layout(Path(root).absolute())
    if not layout.root.is_dir():
        sys.stderr.write(f"launcher: {layout.root} is not an install directory\n")
        return 4
    if op is not None:
        return _install_main(layout, op, version, source, opts)
    _release_inherited_lock(layout)
    launch = layout.launch_lock()
    if not launch.acquire(timeout=0):
        layout.note("already running; not starting a second copy")
        sys.stderr.write("launcher: the application is already running\n")
        return 0 if initial is None else 1
    try:
        with layout.update_lock().held(timeout=60):
            if initial is not None:
                set_initial(layout, initial)
                return 0
            version = resolve_launch(layout)
    except LayoutError as e:
        layout.note(f"error: {e}")
        sys.stderr.write(f"launcher: {e}\n")
        launch.release()
        return 1
    vdir = layout.versions / version
    python = venv_python(vdir) or Path(sys.executable)
    cmd = [str(python), "-I", str(vdir / "boot.py"), *app_args]
    if show:
        print(json.dumps({"version": version, "dir": str(vdir), "python": str(python)}))
        launch.release()
        return 0
    env = dict(os.environ)
    env[ENV_ROOT] = str(layout.root)
    env[ENV_VERSION] = version
    layout.note(f"starting {version}")
    if os.name == "posix":
        assert launch.fd is not None
        os.set_inheritable(launch.fd, True)  # the app holds the launch lock while it runs
        env[ENV_LAUNCH_FD] = str(launch.fd)
        os.chdir(vdir)
        os.execve(cmd[0], cmd, env)  # noqa: S606 - fixed argv, no shell
    try:  # pragma: no cover - Windows: no exec; wait while holding the lock
        return subprocess.run(cmd, env=env, cwd=vdir, check=False).returncode
    finally:
        launch.release()


if __name__ == "__main__":
    sys.exit(main())
