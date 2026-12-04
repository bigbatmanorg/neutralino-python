"""Per-application identity and directories (shared, stdlib only).

:class:`AppPaths` and :func:`validate_app_id` live here so that code which must
start quickly (``neutralino.updates`` and its launcher) can use them without
importing the UI package; ``neutralino.ui._desktop`` re-exports them unchanged.
"""

from __future__ import annotations

import os
import re
import sys
import threading
import unicodedata
from collections.abc import Mapping
from pathlib import Path, PurePath, PurePosixPath, PureWindowsPath
from typing import Literal

from .errors import ValidationError

__all__ = ["AppPaths", "PathKind", "slug_app_id", "validate_app_id"]

# ------------------------------------------------------------------ app id
_APP_ID_RE = re.compile(r"[A-Za-z0-9][A-Za-z0-9_.]{0,127}")
_WINDOWS_RESERVED = frozenset(
    {"con", "prn", "aux", "nul"}
    | {f"com{i}" for i in range(1, 10)}
    | {f"lpt{i}" for i in range(1, 10)}
)


def validate_app_id(app_id: str) -> str:
    """Check an application id used as a directory name and as ``applicationId``.

    Letters, digits, ``_`` and ``.``; starts with a letter or digit; at most
    128 characters; no ``..`` and no trailing ``.``; not a reserved Windows
    device name. The same characters the runtime's ``applicationId`` accepts,
    so one id can serve both.
    """
    if not isinstance(app_id, str):  # pyright: ignore[reportUnnecessaryIsInstance]
        raise ValidationError("app_id must be a string")
    if (
        not _APP_ID_RE.fullmatch(app_id)
        or ".." in app_id
        or app_id.endswith(".")
        or app_id.split(".")[0].lower() in _WINDOWS_RESERVED
    ):
        raise ValidationError(
            f"invalid app_id {app_id!r}: use letters, digits, '_' and '.', start with a letter "
            "or digit, at most 128 characters, no '..' or trailing '.', no path separators"
        )
    return app_id


def slug_app_id(title: str) -> str | None:
    """``"My Inventory!"`` -> ``"my_inventory"`` (None if nothing usable is left)."""
    text = unicodedata.normalize("NFKD", title).encode("ascii", "ignore").decode()
    slug = re.sub(r"[^a-z0-9]+", "_", text.lower()).strip("_")[:64].strip("_")
    if not slug:
        return None
    try:
        return validate_app_id(slug)
    except ValidationError:
        return None


# -------------------------------------------------------------------- paths
PathKind = Literal["data", "config", "cache", "log", "state"]
_KINDS: tuple[PathKind, ...] = ("data", "config", "cache", "log", "state")


def _platform_family(platform: str) -> str:
    if platform.startswith("win"):
        return "windows"
    if platform == "darwin":
        return "macos"
    return "xdg"


class AppPaths:
    """Per-application directories (one application id).

    * Linux/BSD (XDG): data ``$XDG_DATA_HOME/<id>`` (``~/.local/share``),
      config ``$XDG_CONFIG_HOME/<id>`` (``~/.config``), cache
      ``$XDG_CACHE_HOME/<id>`` (``~/.cache``), state ``$XDG_STATE_HOME/<id>``
      (``~/.local/state``), log ``<state>/log``.
    * macOS: ``~/Library/Application Support/<id>/{data,config,state}``,
      cache ``~/Library/Caches/<id>``, log ``~/Library/Logs/<id>``.
    * Windows: ``%APPDATA%\\<id>\\{data,config}``,
      ``%LOCALAPPDATA%\\<id>\\{cache,state,log}``.

    Relative ``XDG_*`` values are ignored (XDG Base Directory spec). ``env``
    defaults to ``os.environ``; ``ui.Application`` passes the environment
    its runtime gets (``env=``), so an isolated environment isolates the
    directories too. The properties create the directory on first use
    (missing parents too, each ``0o700`` on POSIX); :meth:`location` only
    computes it.
    """

    def __init__(
        self,
        app_id: str,
        *,
        platform: str | None = None,
        env: Mapping[str, str] | None = None,
    ) -> None:
        self.app_id = validate_app_id(app_id)
        self.platform = platform or sys.platform
        self._env: dict[str, str] = dict(os.environ if env is None else env)
        self._lock = threading.Lock()
        self._dirs = self._compute()

    # ----------------------------------------------------------- computing
    def _home(self, pure: type[PurePath]) -> PurePath:
        for key in ("USERPROFILE", "HOME") if pure is PureWindowsPath else ("HOME",):
            value = self._env.get(key, "")
            if value and pure(value).is_absolute():
                return pure(value)
        return pure(str(Path.home()))

    def _base(self, pure: type[PurePath], key: str, *fallback: str) -> PurePath:
        value = self._env.get(key, "")
        if value and pure(value).is_absolute():
            return pure(value)
        return self._home(pure).joinpath(*fallback)

    def _compute(self) -> dict[PathKind, PurePath]:
        fam = _platform_family(self.platform)
        i = self.app_id
        if fam == "windows":
            roaming = self._base(PureWindowsPath, "APPDATA", "AppData", "Roaming") / i
            local = self._base(PureWindowsPath, "LOCALAPPDATA", "AppData", "Local") / i
            return {
                "data": roaming / "data",
                "config": roaming / "config",
                "cache": local / "cache",
                "state": local / "state",
                "log": local / "log",
            }
        home = self._home(PurePosixPath)
        if fam == "macos":
            support = home / "Library" / "Application Support" / i
            return {
                "data": support / "data",
                "config": support / "config",
                "cache": home / "Library" / "Caches" / i,
                "state": support / "state",
                "log": home / "Library" / "Logs" / i,
            }
        state = self._base(PurePosixPath, "XDG_STATE_HOME", ".local", "state") / i
        return {
            "data": self._base(PurePosixPath, "XDG_DATA_HOME", ".local", "share") / i,
            "config": self._base(PurePosixPath, "XDG_CONFIG_HOME", ".config") / i,
            "cache": self._base(PurePosixPath, "XDG_CACHE_HOME", ".cache") / i,
            "state": state,
            "log": state / "log",
        }

    # -------------------------------------------------------------- access
    def location(self, kind: PathKind) -> Path:
        """The directory for ``kind`` without creating it."""
        if kind not in self._dirs:
            raise ValidationError(f"unknown directory kind {kind!r}; one of {_KINDS}")
        return Path(str(self._dirs[kind]))

    def locations(self) -> dict[PathKind, Path]:
        return {k: self.location(k) for k in _KINDS}

    def ensure(self, kind: PathKind) -> Path:
        """The directory for ``kind``, created if missing (``0o700`` on POSIX)."""
        path = self.location(kind)
        with self._lock:
            _make_private_dirs(path)
        return path

    @property
    def data_dir(self) -> Path:
        return self.ensure("data")

    @property
    def config_dir(self) -> Path:
        return self.ensure("config")

    @property
    def cache_dir(self) -> Path:
        return self.ensure("cache")

    @property
    def log_dir(self) -> Path:
        return self.ensure("log")

    @property
    def state_dir(self) -> Path:
        return self.ensure("state")

    def __repr__(self) -> str:
        return f"<AppPaths {self.app_id!r} {self.platform}>"


def _make_private_dirs(path: Path) -> None:
    if path.is_dir():
        return
    if path.exists() or path.is_symlink():
        raise ValidationError(f"{path} exists and is not a directory")
    missing: list[Path] = []
    p = path
    while not p.exists():
        missing.append(p)
        if p.parent == p:
            break
        p = p.parent
    for d in reversed(missing):
        try:
            d.mkdir(mode=0o700)
        except FileExistsError:
            if not d.is_dir():
                raise ValidationError(f"{d} exists and is not a directory") from None
            continue
        if os.name == "posix":
            d.chmod(0o700)  # exact, whatever the umask
