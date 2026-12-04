"""Small OS helpers: private directories, directory links, platform keys."""

from __future__ import annotations

import contextlib
import os
import platform
import shutil
import stat
import subprocess
import sys
import tempfile
from pathlib import Path

__all__ = [
    "is_windows",
    "link_directory",
    "make_private_dir",
    "platform_key",
    "secure_directory",
    "user_cache_dir",
]


def is_windows() -> bool:
    return sys.platform == "win32"


def platform_key() -> str:
    """``linux-x86_64``, ``linux-aarch64``, ``darwin-arm64``, ``windows-amd64``..."""
    system = {"linux": "linux", "darwin": "darwin", "win32": "windows"}.get(sys.platform)
    machine = platform.machine().lower()
    machine = {
        "amd64": "amd64" if system == "windows" else "x86_64",
        "x86_64": "amd64" if system == "windows" else "x86_64",
        "arm64": "arm64" if system in ("darwin", "windows") else "aarch64",
        "aarch64": "aarch64" if system == "linux" else "arm64",
        "armv7l": "armv7l",
    }.get(machine, machine)
    return f"{system or sys.platform}-{machine}"


def user_cache_dir(app: str = "neutralino-python") -> Path:
    """Platform-conventional per-user cache directory (no third-party lib)."""
    override = os.environ.get("NEUTRALINO_PYTHON_CACHE")
    if override:
        return Path(override)
    if sys.platform == "win32":
        base = os.environ.get("LOCALAPPDATA") or str(Path.home() / "AppData" / "Local")
        return Path(base) / app / "Cache"
    if sys.platform == "darwin":
        return Path.home() / "Library" / "Caches" / app
    base = os.environ.get("XDG_CACHE_HOME") or str(Path.home() / ".cache")
    return Path(base) / app


def _system_tool(name: str) -> str:
    """Absolute path of a Windows system tool (never resolved through the cwd or
    PATH, where a planted ``icacls.exe`` would run instead)."""
    root = os.environ.get("SYSTEMROOT") or os.environ.get("WINDIR") or r"C:\Windows"
    return str(Path(root) / "System32" / name)


def windows_user_sid() -> str:
    """SID of the current user (``whoami /user``); unambiguous for domain users,
    unlike the USERNAME environment variable."""
    out = subprocess.run(
        [_system_tool("whoami.exe"), "/user", "/fo", "csv", "/nh"],
        check=True,
        capture_output=True,
        encoding="utf-8",
        errors="replace",
    ).stdout
    sid = out.strip().rsplit(",", 1)[-1].strip().strip('"')
    if not sid.startswith("S-1-"):
        raise OSError("cannot determine the current user's SID for the ACL")
    return sid


def secure_directory(path: Path) -> None:
    """Restrict ``path`` to the current user (0700 on POSIX, user-only ACL on Windows)."""
    if is_windows():
        if path.is_symlink() or getattr(path, "is_junction", lambda: False)():
            raise OSError(f"{path} is a link, not a real directory")
        sid = windows_user_sid()
        # Remove inherited ACEs and grant full control to the current user only.
        subprocess.run(
            [
                _system_tool("icacls.exe"),
                str(path),
                "/inheritance:r",
                "/grant:r",
                f"*{sid}:(OI)(CI)F",
            ],
            check=True,
            capture_output=True,
        )
        return
    path.chmod(0o700)
    st = path.lstat()
    if stat.S_ISLNK(st.st_mode) or not stat.S_ISDIR(st.st_mode):
        raise OSError(f"{path} is not a real directory")
    if st.st_uid != os.getuid():
        raise OSError(f"{path} is not owned by the current user")


def make_private_dir(prefix: str, parent: Path | None = None) -> Path:
    """Create a fresh unpredictable directory readable only by this user."""
    d = Path(tempfile.mkdtemp(prefix=prefix, dir=parent))
    try:
        secure_directory(d)
    except BaseException:
        shutil.rmtree(d, ignore_errors=True)
        raise
    return d


def link_directory(target: Path, link: Path) -> str:
    """Expose ``target`` at ``link`` without copying when possible.

    POSIX: symlink. Windows: directory junction (no admin rights needed),
    falling back to a copy. Returns "symlink", "junction" or "copy".
    """
    target = target.resolve()
    if not is_windows():
        link.symlink_to(target, target_is_directory=target.is_dir())
        return "symlink"
    with contextlib.suppress(OSError, AttributeError, ImportError):
        import _winapi  # type: ignore[import-not-found]

        _winapi.CreateJunction(str(target), str(link))  # type: ignore[attr-defined]
        return "junction"
    if target.is_dir():
        shutil.copytree(target, link)
    else:
        shutil.copy2(target, link)
    return "copy"


# ``neutralino run --watch`` sets this to a file in a private temp directory;
# the application writes its pid there once SIGUSR1 (page reload) is handled.
DEV_RELOAD_READY_ENV = "NEUTRALINO_DEV_RELOAD_READY"


def announce_reload_ready() -> None:
    """Tell the watcher that this process now handles SIGUSR1 reloads."""
    path = os.environ.get(DEV_RELOAD_READY_ENV)
    if path:
        with contextlib.suppress(OSError):
            Path(path).write_text(str(os.getpid()), encoding="utf-8")
