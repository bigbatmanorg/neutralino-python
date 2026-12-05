"""Developer tooling behind the ``neutralino`` CLI: scaffold, frontend export,
doctor, staged build and watch-and-restart. Nothing here runs on import or on
the runtime call path."""

from __future__ import annotations

import ast
import base64
import contextlib
import ctypes.util
import difflib
import fnmatch
import hashlib
import hmac
import html
import json
import logging
import os
import platform
import re
import shutil
import signal
import socket
import stat
import subprocess
import sys
import tempfile
import threading
import time
from collections.abc import Callable, Generator, Iterable, Mapping, Sequence
from dataclasses import dataclass, field
from importlib import resources as importlib_resources
from pathlib import Path, PurePosixPath, PureWindowsPath
from typing import Any, cast

from . import config as config_mod
from ._platform import DEV_RELOAD_READY_ENV, is_windows, platform_key, user_cache_dir
from ._scaffold import AppConfig as _AppToml
from ._scaffold import exclude_match
from .bundle import read_bundle_config
from .errors import RuntimeIntegrityError, UnsupportedError, ValidationError
from .runtime import (
    CLIENT_VERSION,
    CORE_VERSION,
    LOCK,
    binary_spec,
    resolve_binary,
    sha256_file,
    verify_binary,
)

__all__ = [
    "BuildResult",
    "Watcher",
    "build",
    "doctor",
    "export_frontend",
    "scaffold",
]

_PKG = importlib_resources.files("neutralino")

log = logging.getLogger("neutralino.devtools")


def _template_root() -> Path:
    return Path(str(_PKG.joinpath("templates/default")))


def _companion_files() -> dict[str, str]:
    return {
        "python-bridge.mjs": _PKG.joinpath("frontend/python-bridge.mjs").read_text(
            encoding="utf-8"
        ),
        "python-bridge.d.ts": _PKG.joinpath("frontend/python-bridge.d.ts").read_text(
            encoding="utf-8"
        ),
    }


# ---------------------------------------------------------------- path safety
# One policy for every file the tools write (scaffold, frontend export) or
# ship (build): links are never followed when writing, sources must be
# regular files inside the project, and paths given on the command line stay
# inside the project.
#
# Limits (TOCTOU): the checks use os.lstat and then act on the path, so a
# process that can rename entries inside the project at the same moment can
# still race them. Writes are temp + rename in the checked directory and
# sources are opened with O_NOFOLLOW (where the OS has it) and compared with
# the checked inode, which narrows that window but does not close it; the
# project is assumed to be owned by the user running the tool. The goal is
# that a stray or planted link can never make a scaffold overwrite, or a
# build ship, something outside the project by accident.

_REPARSE_POINT = getattr(stat, "FILE_ATTRIBUTE_REPARSE_POINT", 0x400)
_O_NOFOLLOW: int = getattr(os, "O_NOFOLLOW", 0)
_O_NONBLOCK: int = getattr(os, "O_NONBLOCK", 0)  # a FIFO swapped in never blocks open()
_O_BINARY: int = getattr(os, "O_BINARY", 0)
_CONTROL = re.compile(r"[\x00-\x1f\x7f]")


def _is_link(st: os.stat_result, path: Path) -> bool:
    """True for a symlink, an NTFS junction or any other reparse point, judged
    from an ``os.lstat`` result (the link itself is never followed)."""
    if stat.S_ISLNK(st.st_mode):
        return True
    if getattr(st, "st_file_attributes", 0) & _REPARSE_POINT:
        return True
    is_junction: Callable[[], bool] | None = getattr(path, "is_junction", None)  # 3.12+
    return bool(is_junction is not None and is_junction())


def _lstat(path: Path) -> os.stat_result | None:
    try:
        return os.lstat(path)
    except FileNotFoundError:
        return None


def _relative_inside(option: str, value: str) -> PurePosixPath:
    """``value`` (a command-line path, ``option`` names the flag) as a plain
    relative path below the project: not absolute, no drive, no ``..``, no
    control characters. Any other character a file name may hold is fine:
    the path is never part of shell or batch code."""
    if not value or _CONTROL.search(value):
        raise ValidationError(f"{option} {value!r}: empty or contains control characters")
    if PureWindowsPath(value).anchor or PurePosixPath(value).is_absolute():
        raise ValidationError(f"{option} {value!r} must be a path relative to the project")
    parts = PureWindowsPath(value).parts if is_windows() else PurePosixPath(value).parts
    if ".." in parts:
        raise ValidationError(f"{option} {value!r} must stay inside the project (no '..')")
    rel = PurePosixPath(*[p for p in parts if p != "."]) if parts else PurePosixPath()
    if not rel.parts:
        raise ValidationError(f"{option} {value!r} must name a path below the project")
    return rel


def _check_parents(root: Path, rel: PurePosixPath) -> None:
    """Refuse a link (symlink/junction) or a non-directory among the existing
    parents of ``rel`` below ``root`` (``root`` itself is the user's choice)."""
    here = root
    for part in rel.parts[:-1]:
        here = here / part
        st = _lstat(here)
        if st is None:
            return
        if _is_link(st, here):
            raise ValidationError(f"refusing to write below {here}: it is a symlink or junction")
        if not stat.S_ISDIR(st.st_mode):
            raise ValidationError(f"refusing to write below {here}: it is not a directory")


def _check_target(root: Path, rel: PurePosixPath) -> os.stat_result | None:
    """The lstat of the file to write (None if absent) after refusing links
    (dangling or not, whatever ``--force`` says) and non-regular files."""
    _check_parents(root, rel)
    target = root.joinpath(*rel.parts)
    st = _lstat(target)
    if st is not None and _is_link(st, target):
        raise ValidationError(
            f"refusing to write {rel}: it is a symlink or junction (never followed, even with "
            "--force); remove it first"
        )
    if st is not None and not stat.S_ISREG(st.st_mode):
        raise ValidationError(f"refusing to write {rel}: it exists and is not a regular file")
    return st


def _read_regular(path: Path) -> bytes:
    fd = os.open(path, os.O_RDONLY | _O_NOFOLLOW | _O_NONBLOCK | _O_BINARY)
    with os.fdopen(fd, "rb") as f:
        if not stat.S_ISREG(os.fstat(f.fileno()).st_mode):
            raise ValidationError(f"{path} is not a regular file")
        return f.read()


def _safe_write(root: Path, rel: PurePosixPath, data: bytes, *, replace: bool) -> None:
    """Write ``root/rel`` atomically without following links.

    The data goes to an exclusive temp file in the target's directory, which
    then replaces the target (``replace``) or is hard-linked to its name, which
    fails if anything (a file, a dangling link) appeared there meanwhile.
    """
    _check_parents(root, rel)
    here = root
    for part in rel.parts[:-1]:  # create missing parents one level at a time
        here = here / part
        with contextlib.suppress(FileExistsError):
            here.mkdir()
    st = _check_target(root, rel)  # parents again, now that they exist
    target = root.joinpath(*rel.parts)
    mode = stat.S_IMODE(st.st_mode) if st is not None else 0o644
    fd, tmp_name = tempfile.mkstemp(dir=target.parent, prefix=f".{target.name}.", suffix=".tmp")
    tmp = Path(tmp_name)
    try:
        with os.fdopen(fd, "wb") as f:
            f.write(data)
        tmp.chmod(mode)
        if replace:
            tmp.replace(target)
        else:
            _create_exclusive(tmp, target, data, mode)
    finally:
        with contextlib.suppress(FileNotFoundError):
            tmp.unlink()


def _create_exclusive(tmp: Path, target: Path, data: bytes, mode: int) -> None:
    try:
        os.link(tmp, target)  # tmp is our own regular file
        return
    except FileExistsError:
        raise ValidationError(f"{target} appeared while writing; left untouched") from None
    except OSError:  # no hard links on this filesystem: exclusive no-follow create
        pass
    try:
        fd = os.open(target, os.O_WRONLY | os.O_CREAT | os.O_EXCL | _O_NOFOLLOW | _O_BINARY, mode)
    except FileExistsError:
        raise ValidationError(f"{target} appeared while writing; left untouched") from None
    with os.fdopen(fd, "wb") as f:
        f.write(data)


# ------------------------------------------------------------------- scaffold
@dataclass
class WriteReport:
    created: list[str] = field(default_factory=list[str])
    unchanged: list[str] = field(default_factory=list[str])
    conflicts: dict[str, str] = field(default_factory=dict[str, str])  # path -> unified diff
    overwritten: list[str] = field(default_factory=list[str])


def _write_files(
    dest: Path, files: dict[str, str | bytes], force: bool, merge: frozenset[str] = frozenset()
) -> WriteReport:
    """Write files without clobbering: existing different files are reported
    as conflicts (with a diff) unless ``force``. ``merge`` names files whose
    content already includes the existing file's (``init --uv``'s
    ``.gitignore``): they replace it.

    Every target is checked before anything is written: a symlink or junction
    (dangling or not), a symlinked parent folder or a non-regular file is
    refused even with ``force``. Each write is atomic (see ``_safe_write``)."""
    report = WriteReport()
    existing = {rel: _check_target(dest, PurePosixPath(rel)) for rel in sorted(files)}
    for rel, content in sorted(files.items()):
        target = dest / rel
        data = content.encode() if isinstance(content, str) else content
        if existing[rel] is not None:
            old = _read_regular(target)
            if old == data:
                report.unchanged.append(rel)
                continue
            if not force and rel not in merge:
                diff = "".join(
                    difflib.unified_diff(
                        old.decode("utf-8", "replace").splitlines(keepends=True),
                        data.decode("utf-8", "replace").splitlines(keepends=True),
                        f"{rel} (existing)",
                        f"{rel} (template)",
                    )
                )
                report.conflicts[rel] = diff
                continue
            report.overwritten.append(rel)
        else:
            report.created.append(rel)
        _safe_write(dest, PurePosixPath(rel), data, replace=existing[rel] is not None)
    return report


def slugify(name: str) -> str:
    slug = re.sub(r"[^a-z0-9]+", "-", name.lower()).strip("-")
    return slug or "app"


def scaffold(dest: Path, *, name: str | None = None, force: bool = False) -> WriteReport:
    """Create a minimal app (backend, frontend, config) in ``dest``."""
    dest = dest.resolve()
    title = name or dest.name.replace("-", " ").replace("_", " ").title() or "App"
    if len(title) > 200 or any(ord(c) < 32 or ord(c) == 127 for c in title):
        raise ValidationError("--name must be at most 200 characters without control characters")
    slug = slugify(name or dest.name)
    app_id = "org.example." + (re.sub(r"[^a-z0-9]", "", slug) or "app")
    plain = {"__APP_ID__": app_id, "__SLUG__": slug}  # [a-z0-9.-] only
    root = _template_root()
    files: dict[str, str | bytes] = {}
    for path in sorted(root.rglob("*")):
        if path.is_dir() or "__pycache__" in path.parts:
            continue
        rel = path.relative_to(root).as_posix()
        if rel == "gitignore.txt":
            rel = ".gitignore"
        if (
            path.suffix in (".py", ".json", ".html", ".js", ".css", ".txt")
            and rel != "frontend/neutralino.js"
        ):
            text = path.read_text(encoding="utf-8")
            for k, v in plain.items():
                text = text.replace(k, v)
            # The free-form name is escaped for the file it lands in.
            quoted = _escape_for(path.suffix, title)
            text = text.replace("__TITLE__", quoted).replace("__NAME__", quoted)
            files[rel] = text
        else:
            files[rel] = path.read_bytes()
    for fname, text in _companion_files().items():
        files[f"frontend/{fname}"] = text
    files["frontend/icon.png"] = legacy_icon(app_id, title)
    dest.mkdir(parents=True, exist_ok=True)
    return _write_files(dest, files, force)


def legacy_icon(app_id: str, title: str) -> bytes:
    """The icon of the original scaffold, named by its config
    (``modes.window.icon``): the generated default at window size, padded
    for the runtime (spec 24 D7, I4, I8)."""
    from ._icon import WINDOW_ICON_SIZE, generate_icon, pad_png

    return pad_png(generate_icon(app_id, title, WINDOW_ICON_SIZE))


def _escape_for(suffix: str, text: str) -> str:
    """``text`` safe inside a string literal / text node of a ``suffix`` file."""
    if suffix in (".py", ".json", ".js"):
        return json.dumps(text, ensure_ascii=False)[1:-1]  # also valid Python/JS escapes
    if suffix == ".html":
        return html.escape(text, quote=True)
    return text


def export_frontend(
    dest: Path, *, include_client: bool = False, force: bool = False
) -> WriteReport:
    """Copy python-bridge.mjs/.d.ts (and optionally the pinned neutralino.js).

    The declarations are also written as ``python-bridge.d.mts``: TypeScript
    looks for that name beside an ``import "./python-bridge.mjs"``."""
    files: dict[str, str | bytes] = dict(_companion_files())
    files["python-bridge.d.mts"] = files["python-bridge.d.ts"]
    if include_client:
        files["neutralino.js"] = (_template_root() / "frontend" / "neutralino.js").read_bytes()
    dest.mkdir(parents=True, exist_ok=True)
    return _write_files(dest, files, force)


# --------------------------------------------------------------------- doctor
def _check(ok: bool | None, name: str, detail: str, fix: str = "") -> dict[str, Any]:
    status = "ok" if ok else ("warn" if ok is None else "fail")
    return {"check": name, "status": status, "detail": detail, "fix": fix}


def _linux_webview() -> dict[str, Any]:
    for lib in ("webkit2gtk-4.1", "webkit2gtk-4.0"):
        if ctypes.util.find_library(lib):
            return _check(True, "webview", f"lib{lib} found")
    return _check(
        False,
        "webview",
        "WebKitGTK not found",
        "Debian/Ubuntu: sudo apt install libwebkit2gtk-4.1-0; Fedora: sudo dnf install "
        "webkit2gtk4.1",
    )


def _icon_check(project: Path) -> dict[str, Any] | None:
    """The icon the app in ``project`` starts with (spec 24 D7), in the
    order the application uses: named by neutralino.config.json, declared in
    app.toml, or the generated default. Other app.toml problems are left to
    the commands that read the whole file."""
    from ._icon import check_app_icon, png_size
    from ._scaffold import declared_icon

    toml = project / "app.toml"
    config = project / config_mod.CONFIG_FILE
    if config.is_file():
        try:
            modes = config_mod.load_config(config).get("modes")
        except (OSError, ValidationError) as e:
            return _check(False, "icon", f"{config}: {e}")
        window = cast("dict[str, Any]", modes).get("window") if isinstance(modes, dict) else None
        named = cast("dict[str, Any]", window).get("icon") if isinstance(window, dict) else None
        if isinstance(named, str) and named:
            path = project.joinpath(*named.strip("/").split("/"))
            return _check(
                path.is_file(),
                "icon",
                f"{path} (modes.window.icon of {config.name})"
                + ("" if path.is_file() else ": missing"),
                f"put the PNG at {path} or fix modes.window.icon",
            )
    if toml.is_file():
        fix = "a square PNG of 256 to 1024 pixels; 512 x 512 is a good size"
        try:
            declared, _ = declared_icon(toml)
            if declared:
                path = project.joinpath(*declared.split("/"))
                w, h = png_size(check_app_icon(path))
                return _check(True, "icon", f"{path} ({w} x {h}, [app].icon of app.toml)")
        except ValidationError as e:
            return _check(False, "icon", str(e), fix)
        return _check(True, "icon", "the generated default (no [app].icon in app.toml)")
    return None


def doctor(
    *, config_path: Path | None = None, smoke: bool = False, project: Path | None = None
) -> dict[str, Any]:
    """Inspect the environment. Never modifies the host. No secrets in output.
    ``project``: also report the app's icon (an app.toml or config there)."""
    checks: list[dict[str, Any]] = []
    checks.append(
        _check(
            sys.version_info >= (3, 11),
            "python",
            f"{platform.python_implementation()} {platform.python_version()} ({sys.executable})",
            "Python 3.11+ is required",
        )
    )
    key = platform_key()
    try:
        member, expected = binary_spec(CORE_VERSION)
        checks.append(_check(True, "platform", f"{key} -> {member}"))
    except Exception as e:
        checks.append(_check(False, "platform", str(e)))
        expected = ""
    runtime_path = None
    try:
        info = resolve_binary()
        runtime_path = info.path
        pinned = info.sha256 == expected
        checks.append(
            _check(
                True if pinned else None,
                "runtime",
                f"{info.path} ({info.source}, sha256 "
                f"{'matches the lock' if pinned else 'NOT the pinned build'})",
            )
        )
    except UnsupportedError as e:  # no official binary for this platform
        checks.append(_check(False, "runtime", str(e)))
    except RuntimeIntegrityError as e:
        checks.append(_check(False, "runtime", str(e), "neutralino runtime install"))
    if sys.platform.startswith("linux"):
        checks.append(_linux_webview())
        wl, x = os.environ.get("WAYLAND_DISPLAY"), os.environ.get("DISPLAY")
        checks.append(
            _check(
                bool(wl or x),
                "display",
                f"WAYLAND_DISPLAY={wl or '-'} DISPLAY={x or '-'}",
                "run inside a desktop session or under xvfb-run",
            )
        )
        found = ctypes.util.find_library("ayatana-appindicator3")
        checks.append(
            _check(
                True if found else None,
                "libayatana-appindicator3",
                "found" if found else "not found (tray icon)",
                "install libayatana-appindicator3-1",
            )
        )
        # Upstream shows dialogs and notifications through portable-file-dialogs,
        # which runs one of these desktop helpers (pfd: check_program).
        helpers = [h for h in ("zenity", "kdialog", "qarma", "matedialog") if shutil.which(h)]
        checks.append(
            _check(
                True if helpers else None,
                "dialog-helper",
                f"found {', '.join(helpers)}"
                if helpers
                else "none of zenity/kdialog/qarma/matedialog (dialogs and notifications)",
                "install zenity (GNOME and most desktops) or kdialog (KDE)",
            )
        )
    elif sys.platform == "win32":
        checks.append(_check(None, "webview", "WebView2 runtime is required (Windows 11 ships it)"))
    elif sys.platform == "darwin":
        checks.append(_check(True, "webview", "WKWebView (system)"))
    checks.append(_ui_assets_check())
    import importlib.util

    has_ensurepip = importlib.util.find_spec("ensurepip") is not None
    checks.append(
        _check(
            True if has_ensurepip else None,
            "venv",
            "venv + ensurepip available (managed installs)"
            if has_ensurepip
            else "ensurepip missing: managed installs (neutralino build --mode managed) cannot "
            "create their virtual environment with this interpreter",
            "Debian/Ubuntu: sudo apt install python3-venv, or put a user-level CPython of the "
            "target version that has ensurepip (uv, pyenv) on PATH as pythonX.Y "
            "(see packaging.md, managed builds)",
        )
    )
    for tool in ("node", "npm"):
        found = shutil.which(tool)
        checks.append(
            _check(
                True if found else None,
                tool,
                found or "not installed (only needed for bundling/React builds)",
            )
        )
    cache = user_cache_dir()
    checks.append(_check(True, "cache", str(cache)))
    if config_path is not None:
        try:
            cfg = config_mod.load_config(config_path)
            built = config_mod.build_instance_config(
                cfg, extension_id="org.doctor.check", resources_mount="/app/"
            )
            blocked = config_mod.check_permissions(built, built["defaultMode"])
            checks.append(
                _check(
                    not blocked,
                    "config",
                    f"{config_path} valid" if not blocked else f"allow/block list blocks {blocked}",
                    "allow extensions.getStats and app.broadcast",
                )
            )
        except (OSError, ValidationError) as e:
            checks.append(_check(False, "config", str(e)))
    if project is not None and (icon := _icon_check(project)) is not None:
        checks.append(icon)
    if smoke and runtime_path is not None:
        checks.append(_smoke(runtime_path))
    failed = [f"{c['check']}: {c['detail']}" for c in checks if c["status"] == "fail"]
    result: dict[str, Any] = {
        "sdk": {"version": _sdk_version(), "core": CORE_VERSION, "client": CLIENT_VERSION},
        "platform": key,
        "ok": not failed,
        "checks": checks,
    }
    if failed:
        result["error"] = "; ".join(failed)
    return result


def _renderer_problems(base: Path) -> tuple[dict[str, Any], list[str]]:
    """The renderer manifest in ``base`` and the files that are missing,
    unsafe or do not match their SHA-256 (RuntimeIntegrityError without a manifest)."""
    from .ui._assets import renderer_manifest

    mf = renderer_manifest(base)
    files = cast("dict[str, Any]", mf.get("files") or {})
    bad: list[str] = []
    for rel, digest in sorted(files.items()):
        parts = PurePosixPath(rel).parts
        path = base.joinpath(*parts)
        if (
            PurePosixPath(rel).is_absolute()
            or ".." in parts
            or not path.is_file()
            or path.is_symlink()
            or sha256_file(path) != digest
        ):
            bad.append(rel)
    if not files:
        bad.append("manifest.json (lists no files)")
    return mf, bad


def _ui_assets_check() -> dict[str, Any]:
    """The packaged UI renderer: every file listed in its manifest present
    and matching its SHA-256 (what ``ui.Application`` verifies when staging)."""
    from .ui._assets import renderer_dir

    base = renderer_dir()
    try:
        mf, bad = _renderer_problems(base)
    except (RuntimeIntegrityError, OSError, ValueError) as e:
        return _check(False, "ui-renderer", str(e), "reinstall neutralino-python")
    n = len(cast("dict[str, Any]", mf.get("files") or {}))
    if bad:
        detail = f"{len(bad)} of {n} renderer files missing or modified: " + ", ".join(bad[:5])
        return _check(False, "ui-renderer", detail, "reinstall neutralino-python")
    return _check(
        True,
        "ui-renderer",
        f"{n} files match manifest.json (build {mf.get('build', '?')}, "
        f"protocol {mf.get('protocol', '?')}) in {base}",
    )


def _sdk_version() -> str:
    from . import __version__

    return __version__


def _smoke(runtime: Path) -> dict[str, Any]:
    """Start the runtime with a hidden window and make one call.

    Window mode binds 127.0.0.1 only (cloud mode would bind 0.0.0.0, and
    browser mode would open the user's browser)."""
    import asyncio

    from .application import AsyncApplication

    async def go() -> str:
        async with AsyncApplication(
            mode="window",
            runtime=runtime,
            window_options={"hidden": True},
            native_allow_list=["computer.getArch"],
        ) as app:
            return await app.computer.get_arch()

    try:
        t0 = time.monotonic()
        arch = asyncio.run(go())
        return _check(
            True,
            "smoke",
            f"runtime answered ({arch}) in {time.monotonic() - t0:.2f}s (hidden window, 127.0.0.1)",
        )
    except Exception as e:
        return _check(False, "smoke", f"{type(e).__name__}: {e}")


def port_available(port: int) -> bool:
    with socket.socket() as s:
        try:
            s.bind(("127.0.0.1", port))
            return True
        except OSError:
            return False


# ---------------------------------------------------------------------- build
def _built_at() -> str:
    """Build time; ``SOURCE_DATE_EPOCH`` (reproducible builds) wins, in UTC."""
    epoch = os.environ.get("SOURCE_DATE_EPOCH", "")
    if epoch.isdigit():
        return time.strftime("%Y-%m-%dT%H:%M:%S+0000", time.gmtime(int(epoch)))
    return time.strftime("%Y-%m-%dT%H:%M:%S%z")


@dataclass
class BuildResult:
    out: Path
    files: int
    manifest: dict[str, Any]


# The launchers are fixed text (identical in every build): they only start
# boot.py, which reads the entry, the runtime binary and the bundle flag from
# manifest.json. No file name is ever interpolated into shell or batch code.
_LAUNCHER_SH = """#!/bin/sh
# Launcher generated by neutralino-python. Requires Python 3.11+ on PATH (or
# $PYTHON). Fixed text: boot.py reads the entry from manifest.json.
HERE=$(CDPATH= cd -- "$(dirname -- "$0")" && pwd) || exit 1
export PYTHONPATH="$HERE/vendor${PYTHONPATH:+:$PYTHONPATH}"
exec "${PYTHON:-python3}" -I "$HERE/boot.py" "$@"
"""

_LAUNCHER_BAT = """@echo off
rem Launcher generated by neutralino-python. Requires Python 3.11+: %PYTHON% if
rem set, else the py launcher, else python on PATH.
rem Fixed text: boot.py reads the entry from manifest.json.
setlocal DisableDelayedExpansion
if defined PYTHON goto custom
where py >nul 2>nul
if errorlevel 1 goto plain
py -3 -I "%~dp0boot.py" %*
exit /b %errorlevel%
:custom
rem Quotes the user put into PYTHON are removed; the path is quoted once here.
"%PYTHON:"=%" -I "%~dp0boot.py" %*
exit /b %errorlevel%
:plain
python -I "%~dp0boot.py" %*
exit /b %errorlevel%
"""

_BOOT_PY = '''"""Bootstrap generated by neutralino-python (fixed text, same in every build).

Runs the entry recorded in manifest.json like ``python <entry>`` from app/:
vendor/ and the entry's folder first on sys.path, the pinned runtime (and, for
a bundled build, app/resources.neu) in the environment. Started with
``python -I``, so neither PYTHON* variables nor the current folder change what
is imported.
"""

import json
import os
import runpy
import sys


def _fail(message):
    sys.stderr.write("neutralino build: " + message + "\\n")
    raise SystemExit(2)


def main():
    here = os.path.dirname(os.path.abspath(__file__))
    try:
        with open(os.path.join(here, "manifest.json"), encoding="utf-8") as f:
            manifest = json.load(f)
        entry = manifest["entry"]
        binary = manifest["runtime"]["binary"]
    except (OSError, ValueError, KeyError, TypeError) as e:
        _fail("unreadable manifest.json: %s" % (e,))
    parts = entry.split("/") if isinstance(entry, str) else []
    app = os.path.join(here, "app")
    path = os.path.join(app, *parts) if parts else app
    if (
        not parts
        or any(p in ("", ".", "..") for p in parts)
        or any(ord(c) < 32 or ord(c) == 127 for c in entry)
        or not os.path.realpath(path).startswith(os.path.realpath(app) + os.sep)
        or not os.path.isfile(path)
    ):
        _fail("manifest.json names an invalid entry %r (a file below app/ is required)" % (entry,))
    if not isinstance(binary, str) or binary in ("", ".", ".."):
        _fail("manifest.json names an invalid runtime binary %r" % (binary,))
    if os.path.basename(binary) != binary:
        _fail("manifest.json names an invalid runtime binary %r" % (binary,))
    os.environ["NEUTRALINO_RUNTIME"] = os.path.join(here, "runtime", binary)
    if manifest.get("bundle") == "resources.neu":
        os.environ["NEUTRALINO_RESOURCES"] = os.path.join(app, "resources.neu")
    os.chdir(app)
    rel = os.path.join(*parts)
    sys.path[:0] = [os.path.join(here, "vendor"), os.path.dirname(os.path.abspath(rel))]
    sys.argv = [rel] + sys.argv[1:]
    runpy.run_path(rel, run_name="__main__")


if __name__ == "__main__":
    main()
'''

# Always vendored (distribution -> import names).
_SDK_DISTRIBUTIONS = {"neutralino-python": ["neutralino"], "websockets": ["websockets"]}
_SDK_MODULES = frozenset({"neutralino", "websockets"})


def _license_files(dist_name: str) -> dict[str, str]:
    """Licence/notice files of an installed distribution (wheel or source tree)."""
    from importlib import metadata

    found: dict[str, str] = {}
    try:
        dist = metadata.distribution(dist_name)
    except metadata.PackageNotFoundError:
        return found
    for f in dist.files or ():
        parts = Path(str(f)).parts
        name = parts[-1]
        # Only the distribution's own metadata (``*.dist-info/``, PEP 639
        # ``licenses/``): package data can hold other projects' licence files
        # (the renderer's third-party notices are named LICENSE*, too).
        if not any(p.endswith(".dist-info") for p in parts[:-1]):
            continue
        if name.upper().startswith(("LICENSE", "LICENCE", "COPYING", "THIRD_PARTY_NOTICES")):
            try:
                found.setdefault(name, f.read_text(encoding="utf-8") or "")
            except (OSError, UnicodeDecodeError):
                continue
    if dist_name == "neutralino-python":
        repo = Path(str(_PKG)).parent.parent  # editable/source checkout
        for name in ("LICENSE", "THIRD_PARTY_NOTICES.md"):
            if name not in found and (repo / name).is_file():
                found[name] = (repo / name).read_text(encoding="utf-8")
    return found


def _license_of(dist_name: str) -> str:
    """The declared licence (SPDX expression, License field or classifiers)."""
    from importlib import metadata

    try:
        meta = metadata.metadata(dist_name)
    except metadata.PackageNotFoundError:
        return "UNKNOWN"
    expression = meta.get_all("License-Expression") or []
    if expression:
        return str(expression[0])
    classifiers = [
        str(c).rsplit(" :: ", 1)[-1]
        for c in meta.get_all("Classifier") or []
        if str(c).startswith("License ::")
    ]
    if classifiers:
        return " AND ".join(classifiers)
    text = str((meta.get_all("License") or [""])[0]).strip().splitlines()
    return text[0][:200] if text else "UNKNOWN"


def _vendor_packages(dest: Path) -> list[str]:
    """Copy the installed packages the app needs (neutralino, websockets) as pure
    Python: compiled speedups are left out (websockets falls back to Python),
    so the build is not tied to this interpreter's ABI."""
    import websockets

    import neutralino

    names: list[str] = []
    for mod in (neutralino, websockets):
        src = Path(mod.__file__ or "").parent
        target = dest / src.name
        shutil.copytree(
            src, target, ignore=shutil.ignore_patterns("__pycache__", "*.pyc", "*.so", "*.pyd")
        )
        names.append(src.name)
    return names


# ------------------------------------------------------------- build sources
@dataclass(frozen=True)
class _Source:
    rel: PurePosixPath  # where it goes (relative to app/ or vendor/)
    path: Path  # the file read (an in-project link's target)
    st: os.stat_result  # its lstat, compared again when it is copied


_BUILD_SKIP = frozenset({"dist", "build", "venv", "node_modules", "__pycache__"})
# Inside the frontend directory a compiled bundle usually lives in dist/ or build/.
_FRONTEND_SKIP = _BUILD_SKIP - {"dist", "build"}
_SKIP_REASON = {"node_modules": "dependency", "venv": "virtualenv"}  # others: "generated"
_NEVER_COPY = (".pyc", ".pyo")
# Key material that is never shipped by accident (dotfiles such as .env, .npmrc
# or .pypirc are already excluded as hidden).
_SECRET_NAMES = (
    "*.pem",
    "*.key",
    "*.p12",
    "*.pfx",
    "*.jks",
    "*.keystore",
    "id_rsa",
    "id_dsa",
    "id_ecdsa",
    "id_ed25519",
)


def _under(rel: PurePosixPath, base: PurePosixPath) -> bool:
    return rel.parts[: len(base.parts)] == base.parts


def _exclusion(
    rel: PurePosixPath, frontend: PurePosixPath, *, is_dir: bool, patterns: Sequence[str] = ()
) -> str | None:
    """Why ``rel`` (a project path) is left out of a build, or None to ship it.

    The one place that decides what a build ships: the portable build, the
    managed build (``--mode managed``) and release archives all collect their
    files through it. The same rules apply to a directory build and to the
    files handed to neu for ``--bundle``: hidden files and folders (``.env``,
    ``.git``, ``.venv``), compiled bytecode, key files, dependency/generated
    folders (``node_modules``, ``venv``, ``__pycache__``; ``dist``/``build``
    too, except inside the frontend directory, where a compiled frontend
    lives), and what the project's ``[package].exclude`` patterns name.
    """
    parts = rel.parts
    if any(p.startswith(".") for p in parts):
        return "hidden"
    if is_dir and frontend.parts[: len(parts)] == parts:
        return None  # the way to (or the) frontend directory is always walked
    if patterns and exclude_match(rel.as_posix(), patterns):
        return "app.toml exclude"
    inside = _under(rel, frontend)
    names = set(parts[len(frontend.parts) :] if inside else parts)
    hit = names & (_FRONTEND_SKIP if inside else _BUILD_SKIP)
    if hit:
        return _SKIP_REASON.get(min(hit), "generated")
    if not is_dir:
        if rel.suffix in _NEVER_COPY:
            return "bytecode"
        if any(fnmatch.fnmatchcase(rel.name.lower(), pat) for pat in _SECRET_NAMES):
            return "secret"
    return None


def _collect_sources(
    project: Path, frontend: PurePosixPath, skip: Sequence[Path], patterns: Sequence[str] = ()
) -> tuple[list[_Source], list[dict[str, str]]]:
    """Walk ``project`` without following links: the files a build ships and
    the paths it leaves out (with the reason, for the manifest).

    Excluded folders are not walked. Policy for links and junctions: a link
    to a regular file inside the project that the build would ship anyway is
    copied as a file; a link to a directory, a dangling link and a link
    leaving the project are refused, as are FIFOs, sockets and devices.
    """
    sources: list[_Source] = []
    excluded: list[dict[str, str]] = []
    problems: list[str] = []

    def leave_out(rel: PurePosixPath, reason: str) -> None:
        excluded.append({"path": rel.as_posix(), "reason": reason})

    def link_source(path: Path, rel: PurePosixPath) -> _Source | None:
        target = Path(os.path.realpath(path))
        st = _lstat(target)
        if st is None:
            problems.append(f"{rel}: dangling symlink")
            return None
        try:
            target_rel = PurePosixPath(target.relative_to(project).as_posix())
        except ValueError:
            problems.append(f"{rel}: links to {target}, outside the project")
            return None
        if stat.S_ISDIR(st.st_mode):
            problems.append(
                f"{rel}: symlinked directory (-> {target_rel}) is not followed; "
                "copy the folder or point the build at it"
            )
            return None
        if _is_link(st, target) or not stat.S_ISREG(st.st_mode):
            problems.append(f"{rel}: links to {target_rel}, which is not a regular file")
            return None
        reason = _exclusion(target_rel, frontend, is_dir=False, patterns=patterns)
        if reason is None and any(target == s or s in target.parents for s in skip):
            reason = "output"
        if reason is not None:
            problems.append(
                f"{rel}: links to {target_rel}, which is excluded from builds ({reason})"
            )
            return None
        return _Source(rel, target, st)

    def walk(directory: Path, rel_dir: PurePosixPath) -> None:
        with os.scandir(directory) as it:
            names = sorted(e.name for e in it)
        for name in names:
            path, rel = directory / name, rel_dir / name
            if path in skip:
                leave_out(rel, "output")
                continue
            st = _lstat(path)
            if st is None:  # vanished during the walk
                continue
            link = _is_link(st, path)
            is_dir = stat.S_ISDIR(st.st_mode) and not link
            reason = _exclusion(rel, frontend, is_dir=is_dir, patterns=patterns)
            if reason is None and is_dir and _lstat(path / "pyvenv.cfg") is not None:
                reason = "virtualenv"
            if reason is not None:
                leave_out(rel, reason)
            elif link:
                found = link_source(path, rel)
                if found is not None:
                    sources.append(found)
            elif is_dir:
                walk(path, rel)
            elif stat.S_ISREG(st.st_mode):
                sources.append(_Source(rel, path, st))
            else:
                problems.append(f"{rel}: special file (FIFO, socket or device)")

    walk(project, PurePosixPath())
    if problems:
        more = f"\n  ... and {len(problems) - 20} more" if len(problems) > 20 else ""
        raise ValidationError(
            "refusing to build: unsafe files in the project\n  " + "\n  ".join(problems[:20]) + more
        )
    return sources, excluded


def _same_file(a: os.stat_result, b: os.stat_result) -> bool:
    if not (a.st_ino and b.st_ino):  # no inode numbers on this filesystem
        return True
    return (a.st_dev, a.st_ino) == (b.st_dev, b.st_ino)


def _copy_source(src: _Source, dest: Path) -> None:
    """Copy one checked source to ``dest`` (in the private staging directory):
    opened without following links, and only if it is still the same regular
    file the walk checked."""
    fd = os.open(src.path, os.O_RDONLY | _O_NOFOLLOW | _O_NONBLOCK | _O_BINARY)
    with os.fdopen(fd, "rb") as f_in:
        st = os.fstat(f_in.fileno())
        if not stat.S_ISREG(st.st_mode) or not _same_file(st, src.st):
            raise ValidationError(f"{src.rel} changed while the build was reading it")
        dest.parent.mkdir(parents=True, exist_ok=True)
        with dest.open("xb") as f_out:
            shutil.copyfileobj(f_in, f_out)
    dest.chmod(stat.S_IMODE(st.st_mode))
    os.utime(dest, ns=(st.st_atime_ns, st.st_mtime_ns))


def _check_entry(
    entry: PurePosixPath,
    frontend: PurePosixPath,
    bundle: bool,
    sources: Sequence[_Source],
    excluded: Sequence[dict[str, str]],
) -> None:
    if bundle and _under(entry, frontend):
        raise ValidationError(
            f"--app {entry}: inside the frontend folder, packed into resources.neu"
        )
    if any(s.rel == entry for s in sources):
        return
    for e in excluded:
        if _under(entry, PurePosixPath(e["path"])):
            raise ValidationError(
                f"--app {entry} is excluded from builds ({e['reason']}: {e['path']})"
            )
    raise ValidationError(f"--app {entry}: not a regular file in the project")


# ------------------------------------------------------------ import checks
_PLATFORM_TESTS = frozenset({("sys", "version_info"), ("sys", "platform"), ("os", "name")})
_IMPORT_GUARDS = frozenset({"ImportError", "ModuleNotFoundError", "Exception", "BaseException"})


def _catches_import_error(handler: ast.ExceptHandler) -> bool:
    kinds = handler.type
    if kinds is None:
        return True
    nodes = kinds.elts if isinstance(kinds, ast.Tuple) else [kinds]
    return any(
        (isinstance(n, ast.Name) and n.id in _IMPORT_GUARDS)
        or (isinstance(n, ast.Attribute) and n.attr in _IMPORT_GUARDS)
        for n in nodes
    )


def _condition_kind(test: ast.expr) -> str | None:
    """ "typing" for ``if TYPE_CHECKING``, "platform" for tests on
    ``sys.version_info``/``sys.platform``/``os.name`` (not evaluated here)."""
    nodes = list(ast.walk(test))
    if any(
        (isinstance(n, ast.Name) and n.id == "TYPE_CHECKING")
        or (isinstance(n, ast.Attribute) and n.attr == "TYPE_CHECKING")
        for n in nodes
    ):
        return "typing"
    if any(
        isinstance(n, ast.Attribute)
        and isinstance(n.value, ast.Name)
        and (n.value.id, n.attr) in _PLATFORM_TESTS
        for n in nodes
    ):
        return "platform"
    return None


def _imports(tree: ast.AST, *, module_level: bool) -> list[tuple[str, int]]:
    """Absolute imports that must succeed: (top-level module, line).

    Not counted: imports guarded by ``try/except ImportError`` (optional),
    under ``if TYPE_CHECKING`` or under version/platform conditions, relative
    imports, and with ``module_level`` imports inside functions (lazy).
    ``importlib.import_module``/``__import__`` are not seen (dynamic)."""
    found: list[tuple[str, int]] = []

    def visit(node: ast.AST, guarded: bool) -> None:
        if module_level and isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.Lambda)):
            return
        if isinstance(node, ast.Import):
            if not guarded:
                found.extend((a.name.partition(".")[0], node.lineno) for a in node.names)
            return
        if isinstance(node, ast.ImportFrom):
            if not guarded and node.level == 0 and node.module:
                found.append((node.module.partition(".")[0], node.lineno))
            return
        if isinstance(node, (ast.Try, ast.TryStar)):
            optional = guarded or any(_catches_import_error(h) for h in node.handlers)
            for stmt in node.body:
                visit(stmt, optional)
            for part in (*node.handlers, *node.orelse, *node.finalbody):
                visit(part, guarded)
            return
        if isinstance(node, ast.If):
            kind = _condition_kind(node.test)
            if kind is not None:
                for stmt in node.body:
                    visit(stmt, True)
                for stmt in node.orelse:
                    visit(stmt, guarded or kind == "platform")
                return
        for child in ast.iter_child_nodes(node):
            visit(child, guarded)

    visit(tree, False)
    return found


def _parse(path: Path, rel: PurePosixPath | str) -> ast.AST:
    try:
        return ast.parse(_read_regular(path), filename=str(rel))
    except (SyntaxError, ValueError) as e:
        raise ValidationError(f"{rel}: cannot be parsed to check its imports ({e})") from None


def _check_app_imports(
    entry: PurePosixPath, sources: Sequence[_Source], vendored: Iterable[str]
) -> None:
    """Fail unless every import reachable from the entry is the standard
    library, the app's own module (next to the entry: the bootstrap puts that
    folder on sys.path), neutralino/websockets or a ``--vendor``ed module."""
    base = entry.parent
    own: dict[str, list[_Source]] = {}
    for s in sources:
        if s.rel.suffix != ".py" or not _under(s.rel, base):
            continue
        rest = s.rel.parts[len(base.parts) :]
        name = rest[0][:-3] if len(rest) == 1 else rest[0]
        if name.isidentifier():
            own.setdefault(name, []).append(s)
    allowed = set(sys.stdlib_module_names) | _SDK_MODULES | set(vendored)
    by_rel = {s.rel: s for s in sources}
    queue, seen = [by_rel[entry]], {entry}
    missing: dict[tuple[str, PurePosixPath], int] = {}
    while queue:
        src = queue.pop()
        for name, line in _imports(_parse(src.path, src.rel), module_level=False):
            if name in own:
                for dep in own[name]:
                    if dep.rel not in seen:
                        seen.add(dep.rel)
                        queue.append(dep)
            elif name not in allowed:
                missing.setdefault((name, src.rel), line)
    if missing:
        found = ", ".join(f"{n} ({rel}:{line})" for (n, rel), line in sorted(missing.items()))
        raise ValidationError(
            f"the app imports modules the portable build does not provide: {found}. A build "
            f"ships the standard library, the app's own modules (next to {entry}), neutralino "
            "and websockets. Vendor a pure-Python distribution installed here with --vendor "
            "NAME, guard an optional import with try/except ImportError, or remove it."
        )


# --------------------------------------------------------------- --vendor
@dataclass
class _Distribution:
    name: str
    version: str
    license: str
    modules: list[str]
    files: list[_Source]


_COMPILED = (".so", ".pyd", ".dylib", ".dll")


def _inspect_distribution(name: str) -> _Distribution:
    """An installed distribution to vendor: pure Python only, every file a
    regular file matching its RECORD hash, licence files present. No
    dependency resolution: its own imports are checked, not installed."""
    from importlib import metadata

    try:
        dist = metadata.distribution(name)
    except metadata.PackageNotFoundError:
        raise ValidationError(
            f"--vendor {name}: not installed in this environment ({sys.executable})"
        ) from None
    canonical = str(dist.metadata["Name"] or name)
    if re.sub(r"[-_.]+", "-", canonical).lower() in _SDK_DISTRIBUTIONS:
        raise ValidationError(f"--vendor {name}: always vendored by the build")
    files = dist.files
    if files is None:
        raise ValidationError(f"--vendor {name}: no RECORD file, its files are unknown")
    compiled = [str(f) for f in files if f.suffix in _COMPILED or ".so." in f.name]
    if compiled:
        raise ValidationError(
            f"--vendor {name}: {canonical} contains compiled extensions "
            f"({', '.join(compiled[:5])}); the portable build ships pure Python only"
        )
    if any(f.suffix == ".pth" for f in files):
        raise ValidationError(
            f"--vendor {name}: {canonical} installs a .pth path hook (an editable or "
            "path-hook install); install it normally to vendor it"
        )
    payload: list[_Source] = []
    for f in files:
        rel = PurePosixPath(str(f))
        if (
            rel.is_absolute()
            or ".." in rel.parts
            or rel.parts[0].endswith((".dist-info", ".egg-info", ".data"))
            or "__pycache__" in rel.parts
            or rel.suffix in _NEVER_COPY
        ):
            continue
        if rel.parts[0] in _SDK_MODULES:
            raise ValidationError(f"--vendor {name}: it ships {rel}, which clashes with the SDK")
        src = Path(str(dist.locate_file(f)))
        st = _lstat(src)
        if st is None or _is_link(st, src) or not stat.S_ISREG(st.st_mode):
            raise ValidationError(f"--vendor {name}: {rel} is missing or not a regular file")
        if f.hash is not None and f.hash.mode == "sha256":
            digest = base64.urlsafe_b64encode(hashlib.sha256(_read_regular(src)).digest())
            if digest.decode().rstrip("=") != f.hash.value:
                raise ValidationError(
                    f"--vendor {name}: {rel} differs from the distribution's RECORD hash "
                    "(modified after installation); reinstall it"
                )
        payload.append(_Source(rel, src, st))
    if not _license_files(canonical):
        raise ValidationError(
            f"--vendor {name}: no licence file in {canonical}'s installed metadata; "
            "it cannot be redistributed with its licence"
        )
    top = (dist.read_text("top_level.txt") or "").split()
    modules = sorted(
        set(top)
        or {
            s.rel.parts[0][:-3] if len(s.rel.parts) == 1 else s.rel.parts[0]
            for s in payload
            if s.rel.suffix == ".py" or len(s.rel.parts) > 1
        }
    )
    return _Distribution(canonical, dist.version, _license_of(canonical), modules, payload)


def _check_vendored_imports(dists: Sequence[_Distribution]) -> None:
    """A vendored distribution's module-level imports must be provided too
    (lazy imports inside functions are not checked: optional features)."""
    allowed = set(sys.stdlib_module_names) | _SDK_MODULES
    for d in dists:
        allowed.update(d.modules)
    for d in dists:
        missing = sorted(
            {
                f"{n} ({s.rel}:{line})"
                for s in d.files
                if s.rel.suffix == ".py"
                for n, line in _imports(_parse(s.path, s.rel), module_level=True)
                if n not in allowed
            }
        )
        if missing:
            raise ValidationError(
                f"--vendor {d.name}: it imports {', '.join(missing)}, which the build does not "
                "provide; vendor those distributions too (--vendor NAME)"
            )


# ------------------------------------------------------------- neu (bundle)
@dataclass
class _NodeTools:
    npm: str
    npx: str
    node: str | None


@dataclass
class _VerifiedNeu:
    tarball: Path
    integrity: str
    npm_version: str
    node_version: str


def _require_node_tools() -> _NodeTools:
    npm, npx = shutil.which("npm"), shutil.which("npx")
    if npm is None or npx is None:
        raise UnsupportedError(
            "--bundle needs Node (npm and npx) at build time to run the official neu tool"
        )
    return _NodeTools(npm, npx, shutil.which("node"))


def _npm_env() -> dict[str, str]:
    return dict(
        os.environ,
        npm_config_update_notifier="false",
        npm_config_fund="false",
        npm_config_audit="false",
    )


def _tool_version(program: str | None) -> str:
    if program is None:
        return "unknown"
    try:
        r = subprocess.run(
            [program, "--version"],
            capture_output=True,
            encoding="utf-8",
            errors="replace",
            timeout=60,
            env=_npm_env(),
        )
    except (OSError, subprocess.TimeoutExpired):
        return "unknown"
    return r.stdout.strip() or "unknown"


def _sri_sha512(path: Path) -> str:
    h = hashlib.sha512()
    with path.open("rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return "sha512-" + base64.b64encode(h.digest()).decode()


def _fetch_verified_neu(tools: _NodeTools, where: Path, offline: bool) -> _VerifiedNeu:
    """Fetch the pinned neu package tarball with ``npm pack`` (from the npm
    cache when ``offline``) and check its SHA-512 against the integrity in
    the lock before anything of it runs. neu then runs from that verified
    file, so what was checked is what is installed. Its own dependencies are
    resolved by npm from version ranges (registry integrity, not pinned)."""
    neu = LOCK["build_tools"]["neu"]
    spec = f"{neu['npm_package']}@{neu['version']}"
    cmd = [tools.npm, "pack", spec, "--json", "--pack-destination", str(where)]
    if offline:
        cmd.append("--offline")
    r = subprocess.run(
        cmd,
        cwd=where,
        capture_output=True,
        encoding="utf-8",
        errors="replace",
        env=_npm_env(),
        timeout=600,
    )
    if r.returncode != 0:
        tail = (r.stdout + r.stderr)[-600:]
        raise ValidationError(f"npm pack {spec} failed (exit {r.returncode}): {tail}")
    tarballs = [p for p in where.iterdir() if p.suffix == ".tgz"]
    if len(tarballs) != 1 or _is_link(os.lstat(tarballs[0]), tarballs[0]):
        raise ValidationError(f"npm pack {spec} did not produce exactly one package tarball")
    actual = _sri_sha512(tarballs[0])
    if not hmac.compare_digest(actual, str(neu["integrity"])):
        raise RuntimeIntegrityError(
            f"{spec}: package integrity {actual} does not match the lock "
            f"({neu['integrity']}, contracts/upstream-lock.json); refusing to run it"
        )
    return _VerifiedNeu(tarballs[0], actual, _tool_version(tools.npm), _tool_version(tools.node))


def build(
    project: Path,
    *,
    entry: str = "app.py",
    out: Path | None = None,
    frontend_dir: str = "frontend",
    frontend_cmd: Sequence[str] | None = None,
    bundle: bool = False,
    offline: bool = False,
    runtime_path: Path | None = None,
    vendor: Sequence[str] = (),
    extra_modules: Iterable[str] = (),
    extend: Callable[[Path, dict[str, Any]], None] | None = None,
    out_name: str | None = None,
) -> BuildResult:
    """Stage a portable application directory (no installer, not a single file).

    Layout: ``runtime/`` (pinned binary + licence), ``app/`` (entry, Python
    sources, config, frontend or resources.neu), ``vendor/`` (neutralino,
    websockets and each ``vendor`` distribution), ``boot.py``, fixed
    launchers, ``licenses/``, ``manifest.json`` and ``checksums.txt``. Needs
    the target machine's Python 3.11+; needs no Node and no network at run time.

    The app's imports are checked statically (``_check_app_imports``): an
    import the build cannot provide fails the build instead of the app on the
    target machine. ``vendor`` names installed pure-Python distributions to
    ship (no resolver: their dependencies must be named too).

    UI apps: the vendored ``neutralino`` carries the prebuilt renderer
    (``_data/renderer``), checked against its manifest digests while staging;
    the app's own CSS/JS/asset files are project files and ship in ``app/``.
    A valid ``app.toml`` (if present) is recorded in the manifest.

    ``extra_modules``, ``extend`` and ``out_name`` serve ``--mode managed``:
    import names its wheelhouse provides, a hook that adds files and manifest
    keys before the manifest and checksums are written, and the default
    output folder name.

    Every precondition (pinned runtime, build tools, neu integrity, output
    location, source safety, imports) is checked before anything is written.
    The build is staged in a temporary sibling of ``out`` and swapped into
    place only when complete, so a failed build keeps the previous one and
    leaves no half-built directory.
    """
    project = project.resolve()
    try:
        home: Path | None = Path.home().resolve()
    except RuntimeError:  # no home directory known
        home = None
    if project == Path(project.anchor) or project == home:
        raise ValidationError(
            f"refusing to build {project}: point --project at the application folder, "
            "not the home directory or filesystem root"
        )
    app_cfg = _read_app_toml(project)
    app_meta = (
        None
        if app_cfg is None
        else {"id": app_cfg.id, "name": app_cfg.name, "version": app_cfg.version,
              "entry": app_cfg.entry}
    )  # fmt: skip
    excludes: list[str] = list(app_cfg.package.get("exclude", ())) if app_cfg else []
    entry_rel = _relative_inside("--app", entry)
    fe_rel = _relative_inside("--frontend", frontend_dir)
    for what, rel in (("--app", entry_rel), ("--frontend", fe_rel)):
        if pattern := exclude_match(rel.as_posix(), excludes):
            raise ValidationError(
                f"{what} {rel} is excluded by the [package].exclude pattern {pattern!r} "
                "of app.toml; narrow the pattern"
            )
    entry_path = project.joinpath(*entry_rel.parts)
    if not entry_path.is_file():
        raise ValidationError(f"entry point {entry_path} not found")
    info = resolve_binary(runtime_path)
    member, expected = binary_spec(CORE_VERSION)
    if info.source != "cache" and info.sha256 != expected:
        raise RuntimeIntegrityError(f"{info.path} is not the pinned {member}")
    dists = [_inspect_distribution(name) for name in dict.fromkeys(vendor)]
    _check_vendored_imports(dists)
    tools = _require_node_tools() if bundle else None
    if frontend_cmd:
        _require_executable(frontend_cmd[0], project)
    slug = slugify(project.name)
    out = (out or project / "dist" / (out_name or slug)).resolve()
    fe_root = project.joinpath(*fe_rel.parts)
    sources_dirs = [fe_root.resolve()]
    if entry_path.parent != project:
        sources_dirs.append(entry_path.parent.resolve())
    if (
        out == project
        or out in project.parents
        or any(out == d or d in out.parents or out in d.parents for d in sources_dirs)
    ):
        raise ValidationError(f"refusing to build into {out}: it overlaps the project sources")
    if out.exists() and not _is_previous_build(out):
        raise ValidationError(
            f"{out} exists and is not a previous neutralino build; "
            "refusing to delete it (choose another --out)"
        )
    with tempfile.TemporaryDirectory(prefix="neutralino-neu-") as tmp:
        neu = _fetch_verified_neu(tools, Path(tmp), offline) if tools is not None else None
        if frontend_cmd:
            subprocess.run(list(frontend_cmd), cwd=project, check=True)
        sources, excluded = _collect_sources(project, fe_rel, skip=(out,), patterns=excludes)
        _check_entry(entry_rel, fe_rel, bundle, sources, excluded)
        frontend_files = [s for s in sources if _under(s.rel, fe_rel)] if bundle else []
        app_files = [s for s in sources if not (bundle and _under(s.rel, fe_rel))]
        _check_app_imports(
            entry_rel, app_files, [*(m for d in dists for m in d.modules), *extra_modules]
        )
        out.parent.mkdir(parents=True, exist_ok=True)
        stage = Path(tempfile.mkdtemp(prefix=f".{out.name}.building-", dir=out.parent))
        try:
            files, manifest = _stage_build(
                stage,
                project,
                entry=entry_rel,
                fe_rel=fe_rel,
                app_files=app_files,
                frontend_files=frontend_files,
                excluded=excluded,
                dists=dists,
                runtime_bin=info.path,
                member=member,
                expected=expected,
                slug=slug,
                offline=offline,
                tools=tools,
                neu=neu,
                app_meta=app_meta,
                app_cfg=app_cfg,
                extend=extend,
            )
            _swap_into_place(stage, out)
        except BaseException:
            shutil.rmtree(stage, ignore_errors=True)
            raise
    return BuildResult(out, files, manifest)


def _require_executable(program: str, cwd: Path) -> None:
    """Fail early (environment error) when the frontend build command is missing."""
    # A relative path with a separator runs relative to ``cwd`` (POSIX Popen).
    found = shutil.which(str(cwd / program) if os.sep in program else program)
    if found is None:
        raise UnsupportedError(f"--frontend-cmd: {program!r} not found or not executable")


def _swap_into_place(stage: Path, out: Path) -> None:
    """Replace ``out`` (absent or a previous build) by the complete ``stage``."""
    if not out.exists():
        stage.rename(out)
        return
    old = Path(tempfile.mkdtemp(prefix=f".{out.name}.previous-", dir=out.parent))
    out.rename(old / out.name)
    try:
        stage.rename(out)
    except BaseException:
        (old / out.name).rename(out)  # put the previous build back
        old.rmdir()
        raise
    shutil.rmtree(old, ignore_errors=True)


def _stage_build(
    out: Path,
    project: Path,
    *,
    entry: PurePosixPath,
    fe_rel: PurePosixPath,
    app_files: Sequence[_Source],
    frontend_files: Sequence[_Source],
    excluded: Sequence[dict[str, str]],
    dists: Sequence[_Distribution],
    runtime_bin: Path,
    member: str,
    expected: str,
    slug: str,
    offline: bool,
    tools: _NodeTools | None,
    neu: _VerifiedNeu | None,
    app_meta: dict[str, str] | None = None,
    app_cfg: _AppToml | None = None,
    extend: Callable[[Path, dict[str, Any]], None] | None = None,
) -> tuple[int, dict[str, Any]]:
    """Write a complete build into the empty directory ``out``."""
    (out / "runtime").mkdir(parents=True)
    shutil.copy2(runtime_bin, out / "runtime" / member)
    (out / "runtime" / member).chmod(0o755)
    verify_binary(out / "runtime" / member, expected)  # the copy is the pinned binary (A19)
    out.chmod(0o755)  # mkdtemp made it 0700
    licenses = out / "licenses"
    licenses.mkdir()
    for lic in ("LICENSE.neutralinojs", "LICENSE.neutralino-js-client"):
        (licenses / lic).write_text(
            _PKG.joinpath(f"_data/{lic}").read_text(encoding="utf-8"), encoding="utf-8"
        )
    from importlib import metadata

    inventory: list[dict[str, Any]] = []
    for dist_name, version, modules in [
        *((n, metadata.version(n), mods) for n, mods in _SDK_DISTRIBUTIONS.items()),
        *((d.name, d.version, d.modules) for d in dists),
    ]:
        written: list[str] = []
        for name, text in sorted(_license_files(dist_name).items()):
            (licenses / f"{dist_name}.{name}").write_text(text, encoding="utf-8")
            written.append(f"licenses/{dist_name}.{name}")
        inventory.append(
            {
                "name": dist_name,
                "version": version,
                "license": _license_of(dist_name),
                "modules": modules,
                "license_files": written,
            }
        )
    app_dir = out / "app"
    app_dir.mkdir()
    for src in app_files:
        _copy_source(src, app_dir.joinpath(*src.rel.parts))
    if tools is not None and neu is not None:
        _bundle_with_neu(project, frontend_files, app_dir, offline, tools, neu, app_cfg)
    vendor = out / "vendor"
    vendor.mkdir()
    vendored = _vendor_packages(vendor)
    for d in dists:
        for src in d.files:
            _copy_source(src, vendor.joinpath(*src.rel.parts))
        vendored.extend(d.modules)
    ui_info = _verify_vendored_renderer(vendor / "neutralino")
    (out / "boot.py").write_text(_BOOT_PY, encoding="utf-8")
    (out / "run.sh").write_text(_LAUNCHER_SH, encoding="utf-8")
    (out / "run.sh").chmod(0o755)
    (out / "run.bat").write_text(_LAUNCHER_BAT, encoding="utf-8")
    manifest: dict[str, Any] = {
        "name": slug,
        "sdk": _sdk_version(),
        "runtime": {"version": CORE_VERSION, "binary": member, "sha256": expected},
        "client": CLIENT_VERSION,
        "platform": platform_key(),
        "entry": entry.as_posix(),
        "bundle": "resources.neu" if neu is not None else "directory",
        "vendored": vendored,
        "distributions": inventory,
        "excluded": list(excluded),
        "requires": "Python >= 3.11 on the target machine; no Node, no network",
        "built_at": _built_at(),
        "mode": "portable",
        "app": app_meta,
        "ui": ui_info,
    }
    if neu is not None:
        lock_neu = LOCK["build_tools"]["neu"]
        manifest["build_tools"] = {
            "neu": {
                "package": lock_neu["npm_package"],
                "version": lock_neu["version"],
                "integrity": neu.integrity,
                "verified_against": "contracts/upstream-lock.json",
            },
            "npm": neu.npm_version,
            "node": neu.node_version,
        }
    if extend is not None:
        extend(out, manifest)
    (out / "manifest.json").write_text(
        json.dumps(manifest, indent=2, ensure_ascii=False) + "\n", encoding="utf-8"
    )
    files = sorted(p for p in out.rglob("*") if p.is_file() and p.name != "checksums.txt")
    checksums = {p.relative_to(out).as_posix(): sha256_file(p) for p in files}
    (out / "checksums.txt").write_text(
        "".join(f"{d}  {n}\n" for n, d in sorted(checksums.items())), encoding="utf-8"
    )
    return len(files) + 1, manifest


def _read_app_toml(project: Path) -> _AppToml | None:
    """``app.toml`` of the project, validated (a broken one fails the build)."""
    path = project / "app.toml"
    st = _lstat(path)
    if st is None:
        return None
    if _is_link(st, path) or not stat.S_ISREG(st.st_mode):
        raise ValidationError(f"{path} must be a regular file (not a link)")
    from ._scaffold import load_app_toml

    return load_app_toml(path)


def _verify_vendored_renderer(package: Path) -> dict[str, Any] | None:
    """Check the vendored UI renderer against its manifest (None if the
    package has no renderer: a build of a non-UI SDK checkout)."""
    base = package / "_data" / "renderer"
    if not (base / "manifest.json").is_file():
        log.warning("no UI renderer in the vendored neutralino package (%s)", base)
        return None
    mf, bad = _renderer_problems(base)
    if bad:
        raise RuntimeIntegrityError(
            f"UI renderer assets missing or modified ({', '.join(bad[:5])}); "
            "reinstall neutralino-python"
        )
    return {
        "renderer": "vendor/neutralino/_data/renderer",
        "build": mf.get("build"),
        "source_digest": mf.get("source_digest"),
        "protocol": mf.get("protocol"),
        "files": len(cast("dict[str, Any]", mf.get("files") or {})),
        "verified": "sha256 of every file matches the renderer manifest.json",
    }


def _is_previous_build(out: Path) -> bool:
    """True only for a directory this tool produced (manifest keys + checksums)."""
    try:
        manifest: Any = json.loads((out / "manifest.json").read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return False
    keys: set[str] = set(cast("dict[str, Any]", manifest)) if isinstance(manifest, dict) else set()
    return (
        {"sdk", "runtime", "entry", "vendored"} <= keys
        and (out / "checksums.txt").is_file()
        and (out / "runtime").is_dir()
    )


def _bundle_with_neu(
    project: Path,
    frontend_files: Sequence[_Source],
    app_dir: Path,
    offline: bool,
    tools: _NodeTools,
    neu: _VerifiedNeu,
    app_cfg: _AppToml | None = None,
) -> None:
    """Pack resources.neu with the verified official neu (build-time Node only).

    neu sees only a private staging folder holding the frontend files the
    directory build would ship (same rules) and the SDK-compatible config.
    In bundle mode the runtime reads the window icon only from the bundle
    (spec 24 I7): unless the config names one, the app's icon is packed as
    ``<resourcesPath>/app-icon.png`` and named in the packed config."""
    staging = app_dir.parent / ".neu-staging"
    for src in frontend_files:
        _copy_source(src, staging.joinpath(*src.rel.parts))
    # In bundle mode the runtime reads this packed config, not the SDK's
    # per-instance one: pack an SDK-compatible copy (ADR-015).
    base = config_mod.load_config(project / config_mod.CONFIG_FILE)
    if "nativeAllowList" not in base and "nativeBlockList" not in base:
        log.warning(
            "the packed config gets the SDK's least-privilege nativeAllowList (ADR-017): add the "
            "routes your app uses to nativeAllowList in neutralino.config.json"
        )
    packed = config_mod.bundle_config(
        base, default_application_id=config_mod.derive_application_id(project)
    )
    _pack_icon(project, staging, packed, frontend_files, app_cfg)
    staging.mkdir(exist_ok=True)
    (staging / config_mod.CONFIG_FILE).write_text(
        json.dumps(packed, indent=2) + "\n", encoding="utf-8"
    )
    # --ignore-scripts: no install script of neu's dependency tree runs.
    cmd = [tools.npx, *(["--offline"] if offline else []), "--yes", "--ignore-scripts"]
    cmd += ["--package", str(neu.tarball), "--", "neu", "build"]
    try:
        subprocess.run(
            cmd,
            cwd=staging,
            check=True,
            capture_output=True,
            encoding="utf-8",
            errors="replace",
            env=_npm_env(),
        )
    except subprocess.CalledProcessError as e:
        tail = ((e.stdout or "") + (e.stderr or ""))[-600:]
        raise ValidationError(f"neu build failed (exit {e.returncode}): {tail}") from None
    produced = list((staging / "dist").rglob("resources.neu"))
    if not produced:
        raise ValidationError("neu did not produce resources.neu")
    # What neu packed is what the runtime will load: check it like a launch does.
    config_mod.check_bundle_config(read_bundle_config(produced[0]), config_mod.BUNDLE_EXTENSION_ID)
    shutil.copy2(produced[0], app_dir / "resources.neu")
    shutil.rmtree(staging)


def _pack_icon(
    project: Path,
    staging: Path,
    packed: dict[str, Any],
    frontend_files: Sequence[_Source],
    app_cfg: _AppToml | None,
) -> None:
    from ._icon import WINDOW_ICON_SIZE, generate_icon, pad_png, project_icon, window_icon

    modes = packed.setdefault("modes", {})
    if not isinstance(modes, dict):
        return  # check_bundle_config reports a malformed config
    window = cast("dict[str, Any]", modes).setdefault("window", {})
    if not isinstance(window, dict) or cast("dict[str, Any]", window).get("icon"):
        return
    cli = packed.get("cli")
    res = cast("dict[str, Any]", cli).get("resourcesPath") if isinstance(cli, dict) else None
    rel = PurePosixPath(str(res or "/resources/").strip("/"), "app-icon.png")
    if any(s.rel == rel for s in frontend_files):
        raise ValidationError(
            f"{rel} exists in the frontend; the build packs the app icon under that name. "
            "Rename the file, or name your icon in modes.window.icon of neutralino.config.json"
        )
    if app_cfg is not None:
        png = window_icon(project_icon(project, app_cfg), None)
    else:
        app_id = str(packed.get("applicationId") or project.name)
        title = cast("dict[str, Any]", window).get("title")
        png = generate_icon(app_id, str(title or app_id), WINDOW_ICON_SIZE)
    target = staging.joinpath(*rel.parts)
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_bytes(pad_png(png))
    cast("dict[str, Any]", window)["icon"] = "/" + rel.as_posix()


# ------------------------------------------------------------------ run app
def _spawn_app(
    argv: Sequence[str], cwd: Path, env: Mapping[str, str] | None
) -> subprocess.Popen[bytes]:
    """Start the app in its own process group, so a terminal Ctrl-C reaches only
    this tool, which then interrupts the app exactly once."""
    windows = is_windows()
    return subprocess.Popen(
        list(argv),
        cwd=cwd,
        env=env,
        start_new_session=not windows,
        creationflags=getattr(subprocess, "CREATE_NEW_PROCESS_GROUP", 0x200) if windows else 0,
    )


def _interrupt(proc: subprocess.Popen[bytes]) -> None:
    """Ask the app to shut down as on Ctrl-C (KeyboardInterrupt in Python)."""
    with contextlib.suppress(OSError):
        if is_windows():
            proc.send_signal(signal.CTRL_BREAK_EVENT)  # type: ignore[attr-defined]
        else:
            proc.send_signal(signal.SIGINT)


def _terminate(proc: subprocess.Popen[bytes]) -> None:
    with contextlib.suppress(OSError):
        proc.terminate()


def _kill(proc: subprocess.Popen[bytes]) -> None:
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
                    with contextlib.suppress(OSError):
                        proc.terminate()
                else:
                    with contextlib.suppress(OSError):
                        proc.kill()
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


def file_digest(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()
