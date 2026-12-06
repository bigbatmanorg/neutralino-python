"""``neutralino doctor``: environment and project checks."""

from __future__ import annotations

import ctypes.util
import os
import platform
import shutil
import socket
import sys
import time
from pathlib import Path, PurePosixPath
from typing import Any, cast

from .. import config as config_mod
from .._platform import platform_key, user_cache_dir
from ..errors import RuntimeIntegrityError, UnsupportedError, ValidationError
from ..runtime import (
    CLIENT_VERSION,
    CORE_VERSION,
    binary_spec,
    resolve_binary,
    sha256_file,
)


def _check(ok: bool | None, name: str, detail: str, fix: str = "") -> dict[str, Any]:
    status = "ok" if ok else ("warn" if ok is None else "fail")
    return {"check": name, "status": status, "detail": detail, "fix": fix}


def uv_check(project: Path | None = None, uv: str | None = None) -> dict[str, Any]:
    """uv (F06): found, its version and, for a project, ``uv.lock`` and the
    ``.python-version`` pin. Missing uv is a warning (the CLI works without it;
    generated projects and Designer jobs use it)."""
    import subprocess

    exe = uv if uv is not None else shutil.which("uv")
    fix = "install uv (https://docs.astral.sh/uv/) and put it on PATH"
    if exe is None:
        return _check(None, "uv", "not found (generated projects and Designer jobs use it)", fix)
    try:
        out = subprocess.run(
            [exe, "--version"],
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=20,
            check=False,
        )
    except (OSError, subprocess.TimeoutExpired) as e:
        return _check(False, "uv", f"{exe} does not run: {e}", fix)
    if out.returncode != 0:
        return _check(False, "uv", f"{exe} --version failed: {out.stderr.strip()[:200]}", fix)
    parts = [out.stdout.strip() or exe]
    ok: bool | None = True
    if project is not None and (project / "pyproject.toml").is_file():
        if (project / "uv.lock").is_file():
            parts.append("uv.lock present")
        else:
            ok = None
            parts.append("no uv.lock (uv sync writes it)")
        pin = project / ".python-version"
        if pin.is_file():
            try:
                parts.append(f"Python pin {pin.read_text('utf-8').strip()}")
            except (OSError, UnicodeDecodeError) as e:
                ok = None
                parts.append(f".python-version is not readable ({e})")
        else:
            ok = None
            parts.append("no .python-version (uv picks any Python in the range)")
    return _check(ok, "uv", "; ".join(parts), "" if ok else "run uv sync in the project")


def _terminal_check(system: str | None = None) -> dict[str, Any]:
    """ui.Terminal sessions: the optional [terminal] extra (pywinpty) on Windows,
    the standard library's pty elsewhere. A warning, never a failure."""
    import importlib.util

    if (sys.platform if system is None else system) == "win32":
        if importlib.util.find_spec("winpty") is not None:
            return _check(True, "terminal", "pywinpty found: TerminalSession can use ConPTY")
        return _check(
            None,
            "terminal",
            "pywinpty missing: neutralino.process.TerminalSession is unavailable "
            "(ui.Terminal output and ProcessSession still work)",
            'pip install "neutralino-python[terminal]"',
        )
    if importlib.util.find_spec("pty") is not None and importlib.util.find_spec("termios"):
        return _check(True, "terminal", "pty + termios available")
    return _check(None, "terminal", "pty/termios missing: TerminalSession is unavailable", "")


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
    from .._appconfig import declared_icon
    from .._icon import check_app_icon, png_size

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
    checks.append(_terminal_check())
    checks.append(uv_check(project))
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
        "sdk": {"version": sdk_version(), "core": CORE_VERSION, "client": CLIENT_VERSION},
        "platform": key,
        "ok": not failed,
        "checks": checks,
    }
    if failed:
        result["error"] = "; ".join(failed)
    return result


def renderer_problems(base: Path) -> tuple[dict[str, Any], list[str]]:
    """The renderer manifest in ``base`` and the files that are missing,
    unsafe or do not match their SHA-256 (RuntimeIntegrityError without a manifest)."""
    from ..ui._assets import renderer_manifest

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
    from ..ui._assets import renderer_dir

    base = renderer_dir()
    try:
        mf, bad = renderer_problems(base)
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


def sdk_version() -> str:
    from .. import __version__

    return __version__


def _smoke(runtime: Path) -> dict[str, Any]:
    """Start the runtime with a hidden window and make one call.

    Window mode binds 127.0.0.1 only (cloud mode would bind 0.0.0.0, and
    browser mode would open the user's browser)."""
    import asyncio

    from ..application import AsyncApplication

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
