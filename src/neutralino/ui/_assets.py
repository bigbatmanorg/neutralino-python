"""Renderer assets and per-application resource staging.

The wheel ships the prebuilt renderer under ``neutralino/_data/renderer``
with ``manifest.json`` (SHA-256 of every file). Nothing is ever written into
the installed package: an application's resources are composed into a
content-addressed, read-only staging directory in the user cache (renderer
files + the app's own trusted CSS/JS/asset files), shared by identical apps
and rebuilt only when the content changes.
"""

from __future__ import annotations

import contextlib
import hashlib
import json
import os
import re
import secrets
import shutil
import stat
import time
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
from importlib import resources as ires
from pathlib import Path, PurePosixPath
from typing import Any, cast

from .._platform import user_cache_dir
from ..errors import RuntimeIntegrityError, ValidationError

__all__ = [
    "AppAssets",
    "check_app_path",
    "package_dir",
    "renderer_dir",
    "renderer_manifest",
    "stage",
]

_NAME_RE = re.compile(r"^[A-Za-z0-9_.\-]{1,100}$")
_MAX_ASSET = 64 * 1024 * 1024
_KEEP_STAGES = 8


def renderer_dir() -> Path:
    """Directory of the packaged renderer build (read-only)."""
    override = os.environ.get("NEUTRALINO_UI_RENDERER_DIR")
    if override:
        return Path(override)
    return Path(str(ires.files("neutralino") / "_data" / "renderer"))


def renderer_manifest(base: Path | None = None) -> dict[str, Any]:
    base = base or renderer_dir()
    mf = base / "manifest.json"
    if not mf.is_file():
        raise RuntimeIntegrityError(
            f"UI renderer assets are missing ({mf}); reinstall neutralino-python "
            "or, in a source checkout, run: uv run python tools/build_assets.py"
        )
    data = json.loads(mf.read_text("utf-8"))
    if not isinstance(data, dict) or "files" not in data:
        raise RuntimeIntegrityError("renderer manifest.json is invalid")
    return cast("dict[str, Any]", data)


def package_dir() -> Path:
    """The installed ``neutralino`` package (never a source of app assets)."""
    return Path(__file__).resolve().parents[1]


def check_app_path(path: str | os.PathLike[str], roots: Sequence[Path], what: str = "file") -> Path:
    """Resolve an application file and check that the application owns it.

    A relative path is taken from ``roots[0]`` (the application's directory,
    never the working directory) and may not contain ``..``. The real path
    (symlinks followed) must lie inside one of ``roots`` and outside the
    installed ``neutralino`` package. Returns the real path.
    """
    p = Path(path)
    if not p.is_absolute():
        if ".." in p.parts:
            raise ValidationError(
                f"{what} {str(path)!r}: '..' is not allowed in a relative path; "
                "use a path inside the application directory"
            )
        p = roots[0] / p
    try:
        real = p.resolve(strict=True)
    except (OSError, RuntimeError):
        raise ValidationError(f"{what} {str(path)!r} does not exist") from None
    if real.is_relative_to(package_dir()):
        raise ValidationError(
            f"{what} {str(path)!r} is inside the installed neutralino package; "
            "copy what you need into the application directory"
        )
    resolved = [r.resolve() for r in roots]
    if not any(real.is_relative_to(r) for r in resolved):
        where = ", ".join(str(r) for r in resolved)
        raise ValidationError(
            f"{what} {str(path)!r} resolves outside the application directory ({where}); "
            "copy it into the application or list its directory in asset_roots="
        )
    return real


def _sha256(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def _regular_file(path: Path, what: str) -> Path:
    try:
        st = path.lstat()
    except OSError as err:
        raise ValidationError(f"{what} {path}: {err.strerror}") from None
    if stat.S_ISLNK(st.st_mode):
        path = path.resolve(strict=True)
        st = path.stat()
    if not stat.S_ISREG(st.st_mode):
        raise ValidationError(f"{what} {path} is not a regular file")
    if st.st_size > _MAX_ASSET:
        raise ValidationError(f"{what} {path} is larger than {_MAX_ASSET} bytes")
    return path


@dataclass
class AppAssets:
    """Trusted, developer-supplied local files staged next to the renderer.

    ``roots`` are the directories the application owns (the first one is the
    base of relative paths); every file must resolve inside one of them and
    outside the installed package (see :func:`check_app_path`). ``None`` skips
    the containment check (internal use).
    """

    css: list[tuple[str, Path]] = field(default_factory=list[tuple[str, Path]])
    js: list[tuple[str, Path]] = field(default_factory=list[tuple[str, Path]])
    files: dict[str, Path] = field(default_factory=dict[str, Path])
    roots: tuple[Path, ...] | None = None

    def _checked(self, path: str | os.PathLike[str] | Path, what: str) -> Path:
        if self.roots is None:
            return Path(path)
        return check_app_path(path, self.roots, what)

    def _name(self, path: Path, used: set[str]) -> str:
        base = path.name if _NAME_RE.fullmatch(path.name) else "asset" + path.suffix[:10]
        name, n = base, 1
        while name in used:
            n += 1
            name = f"{n}-{base}"
        return name

    def add_css(self, path: str | os.PathLike[str]) -> str:
        p = _regular_file(self._checked(path, "CSS file"), "CSS file")
        if p.suffix.lower() != ".css":
            raise ValidationError(f"{path} is not a .css file")
        name = self._name(p, {n for n, _ in self.css})
        self.css.append((name, p))
        return f"custom/css/{name}"

    def add_js(self, path: str | os.PathLike[str]) -> str:
        p = _regular_file(self._checked(path, "JS module"), "JS module")
        if p.suffix.lower() not in (".js", ".mjs"):
            raise ValidationError(f"{path} is not a .js/.mjs module")
        name = self._name(p, {n for n, _ in self.js})
        self.js.append((name, p))
        return f"custom/js/{name}"

    def add_file(self, path: str | os.PathLike[str], as_name: str | None = None) -> str:
        p = _regular_file(self._checked(path, "asset"), "asset")
        rel = PurePosixPath(as_name or p.name)
        if (
            rel.is_absolute()
            or ".." in rel.parts
            or not all(_NAME_RE.fullmatch(x) for x in rel.parts)
        ):
            raise ValidationError(f"invalid asset name {str(rel)!r}")
        self.files[str(rel)] = p
        return f"custom/files/{rel}"

    def add_dir(self, directory: str | os.PathLike[str], prefix: str = "") -> list[str]:
        try:
            root = self._checked(directory, "asset directory").resolve(strict=True)
        except OSError:
            raise ValidationError(f"{directory} does not exist") from None
        if not root.is_dir():
            raise ValidationError(f"{directory} is not a directory")
        out: list[str] = []
        for dirpath, dirnames, filenames in os.walk(root, followlinks=False):
            dirnames[:] = [
                d
                for d in dirnames
                if not d.startswith(".") and not (Path(dirpath) / d).is_symlink()
            ]
            for fn in filenames:
                if fn.startswith("."):
                    continue
                full = Path(dirpath) / fn
                if full.is_symlink():
                    continue
                rel = full.relative_to(root).as_posix()
                out.append(self.add_file(full, f"{prefix}/{rel}" if prefix else rel))
        return out

    def manifest(self) -> dict[str, Any]:
        return {
            "css": [f"custom/css/{n}" for n, _ in self.css],
            "js": [f"custom/js/{n}" for n, _ in self.js],
        }

    def digest_items(self) -> list[tuple[str, Path]]:
        items = [(f"custom/css/{n}", p) for n, p in self.css]
        items += [(f"custom/js/{n}", p) for n, p in self.js]
        items += [(f"custom/files/{n}", p) for n, p in sorted(self.files.items())]
        return items


def stage(
    assets: AppAssets, extra: Mapping[str, bytes] | None = None, *, cache: Path | None = None
) -> Path:
    """Compose renderer + app assets into a content-addressed staging dir.

    A cached stage is reused only when every expected file is present with the
    expected SHA-256; a missing or damaged one is rebuilt and swapped in
    atomically. The calling process then holds an in-use lock on the stage for
    its lifetime, so pruning by other processes never removes it."""
    src = renderer_dir()
    mf = renderer_manifest(src)
    files = cast("dict[str, str]", mf["files"])
    h = hashlib.sha256()
    h.update(json.dumps(mf, sort_keys=True).encode())
    custom = [(rel, p, _sha256(p)) for rel, p in assets.digest_items()]
    for rel, _p, sha in custom:
        h.update(rel.encode() + b"\0" + sha.encode())
    for rel, data in sorted((extra or {}).items()):
        h.update(rel.encode() + b"\0" + hashlib.sha256(data).hexdigest().encode())
    digest = h.hexdigest()[:32]
    expected: dict[str, str] = {}
    for rel, sha in files.items():
        rp = PurePosixPath(rel)
        if rp.is_absolute() or ".." in rp.parts:
            raise RuntimeIntegrityError(f"renderer manifest has an unsafe path {rel!r}")
        if rp.parts[0] != "LICENSES":  # licence texts stay in the package
            expected[rel] = sha
    expected.update({rel: sha for rel, _p, sha in custom})
    expected.update({rel: hashlib.sha256(d).hexdigest() for rel, d in (extra or {}).items()})
    base = cache or user_cache_dir()
    root = base / "ui-stage"
    dest = root / digest
    # The SDK's own directories are private whatever the umask: the runtime
    # cache shares the root and refuses a group/world-writable one.
    base.parent.mkdir(parents=True, exist_ok=True)
    for d in (base, root, root / _INUSE):
        with contextlib.suppress(FileExistsError):
            d.mkdir(mode=0o700)
    # The root lock orders "take the in-use lock, then verify" against pruning.
    with _root_lock(root):
        _hold(root, digest)
        if _stage_ok(dest, expected):
            os.utime(dest / ".complete")
            return dest
    _build(src, dest, digest, files, custom, extra, expected)
    with _root_lock(root):
        _prune(root, keep=dest)
    return dest


_INUSE = ".inuse"
# Stages this process uses: digest -> open lock (released when the process exits).
_held: dict[tuple[str, str], Any] = {}


def _root_lock(root: Path) -> contextlib.AbstractContextManager[None]:
    from ..updates._layout import FileLock

    return FileLock(root / ".lock").held(timeout=30.0)


def _hold(root: Path, digest: str) -> None:
    """Mark ``digest`` as used by this process (an exclusive lock on a per-process file)."""
    from ..updates._layout import FileLock

    key = (str(root), digest)
    if key in _held:
        return
    _in_use(root, digest)  # sweeps the lock files of processes that have exited
    lock = FileLock(root / _INUSE / f"{digest}-{os.getpid()}")
    if lock.acquire(timeout=0):
        _held[key] = lock


def _in_use(root: Path, name: str) -> bool:
    """True while a live process (this one included) holds an in-use lock on
    stage ``name``; lock files of exited processes are removed. Called with
    the root lock held, so a lock file is never removed while being taken."""
    from ..updates._layout import FileLock

    used = False
    for f in (root / _INUSE).glob(f"{name}-*"):
        probe = FileLock(f)
        if probe.acquire(timeout=0):  # its process is gone
            probe.release()
            with contextlib.suppress(OSError):
                f.unlink()
        else:
            used = True
    return used


def _stage_ok(dest: Path, expected: Mapping[str, str]) -> bool:
    if not (dest / ".complete").is_file():
        return False
    for rel, sha in expected.items():
        p = dest / rel
        try:
            if p.is_symlink() or not p.is_file() or _sha256(p) != sha:
                return False
        except OSError:
            return False
    return True


def _build(
    src: Path,
    dest: Path,
    digest: str,
    files: Mapping[str, str],
    custom: Sequence[tuple[str, Path, str]],
    extra: Mapping[str, bytes] | None,
    expected: Mapping[str, str],
) -> None:
    root = dest.parent
    tmp = root / f".tmp-{digest}-{secrets.token_hex(4)}"
    tmp.mkdir(mode=0o700)
    try:
        for rel, sha in files.items():
            rp = PurePosixPath(rel)
            if rp.is_absolute() or ".." in rp.parts:
                raise RuntimeIntegrityError(f"renderer manifest has an unsafe path {rel!r}")
            if rp.parts[0] == "LICENSES":
                continue  # licence texts stay in the package; the page never loads them
            s = src / rel
            if not s.is_file() or _sha256(s) != sha:
                raise RuntimeIntegrityError(f"renderer asset {rel} is missing or modified")
            d = tmp / rel
            d.parent.mkdir(parents=True, exist_ok=True)
            shutil.copyfile(s, d)
        for rel, p, sha in custom:
            d = tmp / rel
            d.parent.mkdir(parents=True, exist_ok=True)
            shutil.copyfile(p, d)
            if _sha256(d) != sha:
                raise RuntimeIntegrityError(f"application asset {p} changed while staging")
        for rel, data in (extra or {}).items():
            d = tmp / rel
            d.parent.mkdir(parents=True, exist_ok=True)
            d.write_bytes(data)
        (tmp / ".complete").write_text(digest, encoding="utf-8")
        with _root_lock(root):
            if _stage_ok(dest, expected):
                # Another process published it while this one was copying; that
                # tree may be in use (and on Windows cannot be renamed): keep it.
                shutil.rmtree(tmp, ignore_errors=True)
                return
            # A damaged stage is moved aside first, so ``dest`` is always either
            # absent, the old tree or the complete new one (never half-written).
            old = root / f".tmp-old-{digest}-{secrets.token_hex(4)}"
            if dest.exists() or dest.is_symlink():
                dest.rename(old)
            tmp.rename(dest)
        shutil.rmtree(old, ignore_errors=True)
    except BaseException:
        shutil.rmtree(tmp, ignore_errors=True)
        raise


def _prune(root: Path, keep: Path) -> None:
    """Keep the newest stages; stale temp dirs older than an hour go too.

    Called with the root lock held. A stage a live process holds an in-use lock
    on is never removed; a removed stage is renamed away first, so a process
    looking it up sees it complete or absent."""
    now = time.time()
    stages: list[tuple[float, Path]] = []
    for p in root.iterdir():
        if p == keep or not p.is_dir() or p.is_symlink() or p.name == _INUSE:
            continue
        if p.name.startswith(".tmp-"):
            if now - p.stat().st_mtime > 3600:
                shutil.rmtree(p, ignore_errors=True)
            continue
        marker = p / ".complete"
        stages.append((marker.stat().st_mtime if marker.exists() else 0.0, p))
    stages.sort(reverse=True)
    for mtime, p in stages[_KEEP_STAGES - 1 :]:
        if now - mtime > 7 * 86400 and not _in_use(root, p.name):
            gone = root / f".tmp-del-{p.name}-{secrets.token_hex(4)}"
            try:
                p.rename(gone)
            except OSError:
                continue
            shutil.rmtree(gone, ignore_errors=True)
