"""Application-facing update API: check, download + stage, confirm, background checks."""

from __future__ import annotations

import contextlib
import enum
import hashlib
import http.client
import json
import logging
import os
import re
import shutil
import subprocess
import sys
import threading
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Any, cast

from .._paths import AppPaths
from . import _layout
from ._http import HttpCache, HttpClient
from ._layout import ENV_ROOT, ENV_VERSION, LAUNCHER, Layout, LayoutError
from .archive import ArchiveLimits, extract_archive
from .config import AppConfig, github_api_base, load_config
from .errors import (
    IntegrityError,
    InvalidManifestError,
    LockedError,
    NetworkError,
    NotFoundError,
    UnauthorizedError,
    UnsafeArchiveError,
    UpdateError,
    WrongApplicationError,
)
from .manifest import Asset, Manifest, current_platform
from .semver import parse_version
from .sources import GitHubSource, Source, UrlSource

log = logging.getLogger("neutralino.updates")

__all__ = [
    "BackgroundChecker",
    "InstallPaths",
    "UpdateManager",
    "UpdateResult",
    "UpdateStatus",
    "confirm_healthy",
    "start_background_checks",
]

RELEASE_INFO = "release.json"
BUILD_MANIFEST = "manifest.json"  # neutralino build's manifest inside a release archive
_CHUNK = 1 << 16
VENV_TIMEOUT = 900.0


@dataclass(frozen=True)
class InstallPaths:
    """Where an application's versions live and where the updater caches."""

    root: Path
    cache_dir: Path | None = None

    @classmethod
    def for_app(cls, app_id: str, *, env: Mapping[str, str] | None = None) -> InstallPaths:
        """The per-app data dir (``versions/``, ``current.json``, ``install.lock``,
        as the managed installer lays them out) and ``<cache dir>/updates``;
        the root the launcher exported (``NEUTRALINO_UPDATE_ROOT``) wins."""
        environ = os.environ if env is None else env
        paths = AppPaths(app_id, env=environ)
        root = environ.get(ENV_ROOT)
        return cls(
            Path(root) if root else paths.location("data"),
            paths.location("cache") / "updates",
        )

    @classmethod
    def from_app_paths(cls, paths: AppPaths) -> InstallPaths:
        return cls(paths.location("data"), paths.location("cache") / "updates")


class UpdateStatus(enum.Enum):
    DISABLED = "disabled"
    NO_UPDATE = "no-update"
    AVAILABLE = "available"
    STAGED = "staged"
    QUARANTINED = "quarantined"
    ERROR = "error"


@dataclass(frozen=True)
class UpdateResult:
    status: UpdateStatus
    current_version: str
    latest_version: str | None = None
    manifest: Manifest | None = None
    asset: Asset | None = None
    error: UpdateError | None = None
    detail: str = ""

    @property
    def available(self) -> bool:
        return self.status is UpdateStatus.AVAILABLE

    @property
    def message(self) -> str:
        if self.status is UpdateStatus.ERROR and self.error is not None:
            return f"update check failed: {self.error}"
        if self.status is UpdateStatus.AVAILABLE:
            return f"version {self.latest_version} is available (running {self.current_version})"
        if self.status is UpdateStatus.STAGED:
            return f"version {self.latest_version} is ready and starts at the next launch"
        if self.status is UpdateStatus.QUARANTINED:
            return f"version {self.latest_version} failed to start before and is skipped"
        if self.status is UpdateStatus.DISABLED:
            return "updates are disabled in app.toml"
        return f"{self.current_version} is up to date" + (
            f" ({self.detail})" if self.detail else ""
        )


class UpdateManager:
    """Check, download, verify and stage updates of one application.

    ``config`` is the application's ``app.toml``; ``paths`` defaults to
    :meth:`InstallPaths.for_app`. Nothing is activated while the app runs: a
    staged version starts at the next launch (``activation = "next-start"``)
    or after :meth:`activate_staged` (``"prompt"``).
    """

    def __init__(
        self,
        config: AppConfig,
        paths: InstallPaths | AppPaths | None = None,
        *,
        source: Source | None = None,
        platform: str | None = None,
        running_version: str | None = None,
        http: HttpClient | None = None,
        env: Mapping[str, str] | None = None,
        archive_limits: ArchiveLimits | None = None,
    ) -> None:
        self.config = config
        self._env = dict(os.environ if env is None else env)
        if paths is None:
            paths = InstallPaths.for_app(config.app.id, env=self._env)
        elif isinstance(paths, AppPaths):
            paths = InstallPaths.from_app_paths(paths)
        self.paths = paths
        self.layout = Layout(paths.root)
        self.running_version = running_version or config.app.version
        parse_version(self.running_version)
        self._platform = platform
        self.http = http or HttpClient()
        self.cache = HttpCache(paths.cache_dir / "http-cache.json" if paths.cache_dir else None)
        self.archive_limits = archive_limits or ArchiveLimits()
        self._source = source

    @classmethod
    def from_environment(
        cls, config_path: str | os.PathLike[str] | None = None, **kw: Any
    ) -> UpdateManager:
        """Load ``app.toml`` (given, else next to the entry script, else the cwd)."""
        if config_path is None:
            candidates = [Path(sys.argv[0]).resolve().parent / "app.toml", Path.cwd() / "app.toml"]
            config_path = next((c for c in candidates if c.is_file()), candidates[-1])
        return cls(load_config(config_path), **kw)

    @property
    def platform(self) -> str:
        if self._platform is None:
            self._platform = current_platform()
        return self._platform

    @property
    def enabled(self) -> bool:
        return self.config.updates.enabled

    @property
    def source(self) -> Source:
        if self._source is None:
            u = self.config.updates
            if u.provider == "github":
                assert u.repository is not None
                self._source = GitHubSource(
                    u.repository,
                    application_id=self.config.app.id,
                    auth=u.auth,
                    api=github_api_base(u.github_url),
                    http=self.http,
                    cache=self.cache,
                    env=self._env,
                )
            else:
                assert u.url is not None
                self._source = UrlSource(
                    u.url, application_id=self.config.app.id, http=self.http, cache=self.cache
                )
        return self._source

    # ----------------------------------------------------------------- check
    def _pointer(self) -> _layout.Pointer:
        try:
            return self.layout.read_pointer()
        except (LayoutError, OSError):
            return _layout.Pointer()

    def check(self) -> UpdateResult:
        """Ask the source for the latest release. Raises :class:`UpdateError`
        subclasses on failure (each with an actionable message)."""
        if not self.enabled:
            return UpdateResult(UpdateStatus.DISABLED, self.running_version)
        manifest = self.source.fetch_manifest(
            prerelease=self.config.updates.channel == "prerelease"
        )
        latest = manifest.parsed_version
        current = parse_version(self.running_version)
        if latest.is_prerelease and self.config.updates.channel != "prerelease":
            return UpdateResult(
                UpdateStatus.NO_UPDATE, self.running_version, manifest.version, manifest,
                detail="latest is a prerelease and the channel is stable",
            )  # fmt: skip
        if not latest > current:
            detail = "" if latest == current else f"never downgrading to {manifest.version}"
            return UpdateResult(
                UpdateStatus.NO_UPDATE,
                self.running_version,
                manifest.version,
                manifest,
                detail=detail,
            )
        asset = manifest.asset_for(self.platform)
        p = self._pointer()
        if manifest.version in p.quarantined:
            return UpdateResult(
                UpdateStatus.QUARANTINED, self.running_version, manifest.version, manifest, asset
            )
        if manifest.version in (p.pending, p.staged) and self.layout.usable(manifest.version):
            return UpdateResult(
                UpdateStatus.STAGED, self.running_version, manifest.version, manifest, asset,
                detail="already staged",
            )  # fmt: skip
        return UpdateResult(
            UpdateStatus.AVAILABLE, self.running_version, manifest.version, manifest, asset
        )

    def check_quietly(self) -> UpdateResult:
        """:meth:`check` that returns failures as ``UpdateStatus.ERROR`` results."""
        try:
            return self.check()
        except UpdateError as e:
            return UpdateResult(UpdateStatus.ERROR, self.running_version, error=e)
        except Exception as e:  # an update problem must never take the app down
            err = UpdateError(f"unexpected {type(e).__name__}")
            return UpdateResult(UpdateStatus.ERROR, self.running_version, error=err)

    # -------------------------------------------------------------- download
    def _download(self, manifest: Manifest, asset: Asset, _restarted: bool = False) -> Path:
        staging = self.layout.staging
        staging.mkdir(parents=True, exist_ok=True, mode=0o700)
        ext = ".zip" if asset.archive_format == "zip" else ".tar.gz"
        final = staging / f"{asset.sha256}{ext}"
        if final.is_file() and _digest(final) == (asset.sha256, asset.size):
            return final
        final.unlink(missing_ok=True)
        part = staging / f"{asset.sha256}{ext}.part"  # same name after an interruption: resumable
        offset = part.stat().st_size if part.is_file() else 0
        if offset > asset.size:
            part.unlink()
            offset = 0
        if offset == asset.size:
            # The app exited between the last fsync and the rename: a range request
            # at the end of the file is answered 416 by real hosts, so decide locally.
            if _digest(part) == (asset.sha256, asset.size):
                part.replace(final)
                return final
            part.unlink()
            offset = 0
        h = hashlib.sha256()
        if offset:
            with part.open("rb") as f:
                while chunk := f.read(_CHUNK):
                    h.update(chunk)
        with self.source.open_asset(manifest, asset, range_start=offset) as (
            status,
            headers,
            body,
            _,
        ):
            if (
                status == 206
                and offset
                and headers.get("content-range", "").startswith(f"bytes {offset}-")
            ):
                mode = "ab"
                log.debug("resuming download of %s at %d bytes", asset.name, offset)
            elif status == 200:
                mode, offset, h = "wb", 0, hashlib.sha256()
            elif status == 416 and offset and not _restarted:
                part.unlink(missing_ok=True)  # the host rejects the range: start over once
                return self._download(manifest, asset, _restarted=True)
            elif status == 404:
                raise NotFoundError(f"release asset {asset.name} not found")
            elif status in (401, 403):
                raise UnauthorizedError(f"download of {asset.name} refused (HTTP {status})")
            else:
                raise NetworkError(f"download of {asset.name} answered HTTP {status}")
            total = offset
            with part.open(mode) as out:
                try:
                    while chunk := body.read(_CHUNK):
                        total += len(chunk)
                        if total > asset.size:
                            break
                        h.update(chunk)
                        out.write(chunk)
                except (OSError, ValueError, http.client.HTTPException) as e:
                    out.flush()
                    raise NetworkError(
                        f"download of {asset.name} interrupted at {total} bytes "
                        f"({type(e).__name__}); "
                        "it resumes at the next attempt"
                    ) from None
                out.flush()
                os.fsync(out.fileno())
        if total > asset.size:
            part.unlink(missing_ok=True)
            raise IntegrityError(f"{asset.name} is larger than the manifest's {asset.size} bytes")
        if total < asset.size:
            raise NetworkError(
                f"download of {asset.name} ended at {total} of {asset.size} bytes; "
                "it resumes at the next attempt"
            )
        if h.hexdigest() != asset.sha256:
            part.unlink(missing_ok=True)
            raise IntegrityError(f"SHA-256 of {asset.name} does not match the manifest")
        part.replace(final)
        return final

    def _verify_release(self, tree: Path, manifest: Manifest) -> None:
        info_path = tree / RELEASE_INFO
        try:
            info = json.loads(info_path.read_bytes()[: 64 * 1024])
        except (OSError, ValueError):
            raise InvalidManifestError(f"the archive has no valid {RELEASE_INFO}") from None
        if not isinstance(info, dict):
            raise InvalidManifestError(f"{RELEASE_INFO} must be an object")
        rel: dict[str, Any] = info  # pyright: ignore[reportUnknownVariableType]
        if rel.get("applicationId") != self.config.app.id:
            raise WrongApplicationError("the archive belongs to another application")
        if rel.get("version") != manifest.version:
            raise InvalidManifestError("the archive's version differs from the manifest's")
        if rel.get("platform") != self.platform:
            raise InvalidManifestError("the archive is built for another platform")
        if not (tree / "boot.py").is_file():
            raise InvalidManifestError("the archive has no boot.py launcher entry")
        running = self._env.get(ENV_VERSION) or self.running_version
        installed_managed = (self.layout.versions / running / "venv").is_dir()
        if installed_managed and managed_build(tree) is None:
            raise InvalidManifestError(
                f"release {manifest.version} has no wheelhouse, but this installation is "
                "managed (its dependencies live in a venv per version)",
                hint="publish the release with neutralino release --mode managed",
            )

    def download_and_stage(self, result: UpdateResult | None = None) -> UpdateResult:
        """Download, verify (size + SHA-256), extract and stage the newer version.

        Returns the (possibly unchanged) result: ``STAGED`` on success. The
        running version's files are never touched; with ``activation =
        "next-start"`` the launcher activates the version at the next start.
        """
        result = result or self.check()
        if result.status is not UpdateStatus.AVAILABLE:
            return result
        manifest, asset = result.manifest, result.asset
        assert manifest is not None and asset is not None
        self.layout.ensure()
        archive: Path | None = None
        dl_lock = _layout.FileLock(self.layout.staging / ".download.lock")
        if not dl_lock.acquire(timeout=0):
            raise LockedError("another update download is in progress")
        try:
            archive = self._download(manifest, asset)
            version = manifest.version
            tmp = self.layout.staging / f"{version}.extract"
            shutil.rmtree(tmp, ignore_errors=True)
            extract_archive(archive, tmp, limits=self.archive_limits)
            try:
                self._verify_release(tmp, manifest)
                build = managed_build(tmp)
                if build is not None:
                    install_managed_venv(tmp, build, version=manifest.version)
                _layout.fsync_dir(tmp)
                with self.layout.update_lock().held(timeout=60):
                    p = self.layout.read_pointer()
                    if version in p.quarantined:
                        raise UpdateError(f"version {version} is quarantined")
                    if version in (p.current, p.previous):
                        raise UpdateError(f"version {version} is installed already")
                    dest = self.layout.version_dir(version)
                    if dest.exists() or dest.is_symlink():
                        if dest.is_symlink() or not dest.is_dir():
                            dest.unlink()
                        else:
                            shutil.rmtree(dest)  # an earlier, superseded staging of it
                    tmp.replace(dest)
                    _layout.fsync_dir(self.layout.versions)
                    if self.config.updates.activation == "next-start":
                        p.pending, p.staged = version, None
                    else:
                        p.staged, p.pending = version, None
                    self.layout.write_pointer(p)
                    self.layout.note(f"staged {version} ({self.config.updates.activation})")
                    self._prune_locked(p)
            finally:
                shutil.rmtree(tmp, ignore_errors=True)
            archive.unlink(missing_ok=True)
        except (LayoutError, OSError) as e:
            raise UpdateError(f"staging failed: {e}") from None
        except UnsafeArchiveError:
            if archive is not None:
                archive.unlink(missing_ok=True)
            raise
        finally:
            dl_lock.release()
        return UpdateResult(
            UpdateStatus.STAGED, self.running_version, manifest.version, manifest, asset
        )

    # ------------------------------------------------------------ lifecycle
    @property
    def pending_restart(self) -> bool:
        """A newer version is staged and starts when the app is next launched."""
        p = self._pointer()
        return p.pending is not None and p.pending != self.running_version

    @property
    def staged_version(self) -> str | None:
        p = self._pointer()
        return p.pending or p.staged

    def activate_staged(self) -> bool:
        """``activation = "prompt"``: after the user agreed, start the staged
        version at the next launch."""
        with self.layout.update_lock().held(timeout=60):
            p = self.layout.read_pointer()
            if p.staged is None:
                return False
            p.pending, p.staged = p.staged, None
            self.layout.write_pointer(p)
            return True

    def relaunch(self, argv: Sequence[str] | None = None) -> bool:
        """Restart into the staged version, on the user's explicit request only.

        Call it after the application has stopped (``app.run()`` returned):
        it replaces this process with the install's launcher (``launcher.py``),
        which activates the pending version as a trial (rolled back at the next
        launch unless it confirms). Returns False, without restarting, when no
        version is pending. Raises :class:`UpdateError` when the app was not
        started by the launcher or the platform has no ``exec``. Nothing in
        this package ever calls it on its own: the default policy is to
        activate at the next start.
        """
        if not self.pending_restart:
            return False
        root = os.environ.get(ENV_ROOT)
        launcher = Path(root) / LAUNCHER if root else None
        if launcher is None or not launcher.is_file():
            raise UpdateError(
                "this copy was not started by the update launcher, so it cannot restart into "
                "the new version",
                hint="the new version starts the next time the installed command is run",
            )
        if os.name != "posix":
            raise UpdateError("restarting in place needs exec (Linux/macOS)",
                              hint="the new version starts at the next launch")  # fmt: skip
        base = getattr(sys, "_base_executable", None) or sys.executable
        args = list(sys.argv[1:] if argv is None else argv)
        cmd = [base, "-I", str(launcher), "--app-dir", str(root), "--", *args]
        self.layout.note(f"restart requested by {self.running_version}")
        logging.shutdown()
        sys.stdout.flush()
        sys.stderr.flush()
        os.execv(cmd[0], cmd)  # noqa: S606 - fixed argv, no shell; keeps the launch lock fd
        raise AssertionError("unreachable")  # pragma: no cover

    def confirm_healthy(self) -> bool:
        """End this version's trial (call once the backend and page are ready)."""
        return confirm_healthy(
            root=self.paths.root,
            version=self._env.get(ENV_VERSION) or self.running_version,
            keep_versions=self.config.updates.keep_versions,
        )

    def prune(self) -> list[str]:
        with self.layout.update_lock().held(timeout=60):
            return self._prune_locked(self.layout.read_pointer())

    def _prune_locked(self, p: _layout.Pointer) -> list[str]:
        return prune(self.layout, p, self.config.updates.keep_versions)

    def start_background_checks(self, app: Any = None, **kw: Any) -> BackgroundChecker | None:
        return start_background_checks(app, self, **kw)


def managed_build(tree: Path) -> dict[str, Any] | None:
    """The build manifest of a managed release (``neutralino build --mode
    managed``: wheelhouse + ``requirements.lock.txt``), else None."""
    try:
        with (tree / BUILD_MANIFEST).open("rb") as f:
            doc = json.loads(f.read(4 * 1024 * 1024))
    except (OSError, ValueError):
        return None
    if not isinstance(doc, dict):
        return None
    build = cast("dict[str, Any]", doc)
    if build.get("mode") != "managed":
        return None
    return build


def _clean_env() -> dict[str, str]:
    env = {k: v for k, v in os.environ.items() if not k.startswith(("PIP_", "PYTHON"))}
    env.update(PIP_CONFIG_FILE=os.devnull, PIP_NO_INDEX="1", PIP_DISABLE_PIP_VERSION_CHECK="1")
    return env


def find_python(want: str, *, need_pip: bool) -> str | None:
    """A CPython ``want`` (``"3.12"``) able to create a venv (with pip when
    wheels must be installed): this interpreter, its base, or ``pythonX.Y``."""
    probe = "import sys, venv" + (", ensurepip" if need_pip else "")
    probe += "; print('%d.%d' % sys.version_info[:2])"
    base = getattr(sys, "_base_executable", None)
    found = (sys.executable, base, shutil.which(f"python{want}"))
    for cand in dict.fromkeys(c for c in found if c):
        try:
            r = subprocess.run(
                [cand, "-I", "-c", probe], capture_output=True, encoding="utf-8",
                errors="replace", timeout=60, env=_clean_env(), check=False,
            )  # fmt: skip
        except (OSError, subprocess.SubprocessError):
            continue
        if r.returncode == 0 and r.stdout.strip() == want:
            return cand
    return None


def install_managed_venv(tree: Path, build: Mapping[str, Any], *, version: str) -> None:
    """Create ``tree/venv`` and install the bundled wheels into it, offline
    (``pip --no-index --require-hashes`` from ``tree/wheelhouse``), as the
    managed installer does; the wheelhouse is removed afterwards."""
    target: object = build.get("target")
    want: object = (
        cast("dict[str, object]", target).get("python") if isinstance(target, dict) else None
    )
    wheels: object = build.get("wheels")
    if not isinstance(want, str) or not re.fullmatch(r"3\.\d{1,2}", want):
        raise InvalidManifestError(f"version {version}: the managed build names no CPython version")
    if not isinstance(wheels, list):
        raise InvalidManifestError(f"version {version}: the managed build lists no wheels")
    lock, house = tree / "requirements.lock.txt", tree / "wheelhouse"
    has_wheels = bool(cast("list[object]", wheels))
    if has_wheels and not (lock.is_file() and house.is_dir()):
        raise InvalidManifestError(f"version {version}: the wheelhouse or its lock file is missing")
    python = find_python(want, need_pip=has_wheels)
    if python is None:
        raise UpdateError(
            f"version {version} needs CPython {want} with venv"
            + (" and ensurepip" if has_wheels else ""),
            hint=f"install python{want} (Debian/Ubuntu: python{want}-venv) and check again",
        )
    venv = tree / "venv"
    steps = [[python, "-m", "venv", *([] if has_wheels else ["--without-pip"]), str(venv)]]
    if has_wheels:
        steps.append([str(venv / "bin" / "python"), "-m", "pip", "install", "--no-index",
                      "--find-links", str(house), "--require-hashes", "--only-binary=:all:",
                      "--no-input", "--disable-pip-version-check", "-r", str(lock)])  # fmt: skip
    for n, cmd in enumerate(steps):
        what = "creating the venv" if n == 0 else "installing the bundled wheels (offline)"
        try:
            r = subprocess.run(cmd, capture_output=True, encoding="utf-8", errors="replace",
                               env=_clean_env(), timeout=VENV_TIMEOUT, check=False)  # fmt: skip
        except (OSError, subprocess.SubprocessError) as e:
            raise UpdateError(f"{what} of version {version} failed: {type(e).__name__}") from None
        if r.returncode != 0:
            tail = (r.stderr or r.stdout).strip()[-600:]
            raise UpdateError(f"{what} of version {version} failed: {tail}")
    if _layout.venv_python(tree) is None:
        raise UpdateError(f"version {version}: the new venv has no interpreter")
    shutil.rmtree(house, ignore_errors=True)


def _digest(path: Path) -> tuple[str, int]:
    h = hashlib.sha256()
    n = 0
    with path.open("rb") as f:
        while chunk := f.read(_CHUNK):
            n += len(chunk)
            h.update(chunk)
    return h.hexdigest(), n


def prune(layout: Layout, p: _layout.Pointer, keep_versions: int = 2) -> list[str]:
    """Remove versions other than current, previous (if keep_versions >= 2),
    pending/staged/trial and the newest others up to ``keep_versions``; old
    quarantined builds and stale staging files. Never touches user data."""
    keep = {v for v in (p.current, p.pending, p.staged, p.trial) if v}
    if keep_versions >= 2 and p.previous:
        keep.add(p.previous)
    extra = keep_versions - (2 if p.previous else 1)
    for v in reversed(layout.installed()):
        if extra <= 0:
            break
        if v not in keep:
            keep.add(v)
            extra -= 1
    removed: list[str] = []
    for v in layout.installed():
        if v not in keep:
            d = layout.versions / v
            if d.is_symlink():
                d.unlink()
            else:
                shutil.rmtree(d, ignore_errors=True)
            removed.append(v)
    if layout.quarantine_dir.is_dir():
        newest = p.quarantined[-1:] if p.quarantined else []
        for d in layout.quarantine_dir.iterdir():
            if d.name not in newest:
                shutil.rmtree(d, ignore_errors=True)
    if removed:
        layout.note(f"pruned {', '.join(removed)}")
    return removed


def _refresh_launcher(layout: Layout) -> None:
    src = Path(_layout.__file__).read_bytes()
    target = layout.root / _layout.LAUNCHER
    with contextlib.suppress(OSError):
        if target.read_bytes() == src:
            return
    _layout.atomic_write(target, src, 0o644)


def confirm_healthy(
    *,
    root: str | os.PathLike[str] | None = None,
    version: str | None = None,
    keep_versions: int = 2,
) -> bool:
    """End the running version's trial after real backend/page readiness.

    Without arguments it uses what the launcher exported
    (``NEUTRALINO_UPDATE_ROOT``/``NEUTRALINO_UPDATE_VERSION``); outside a
    versioned install it does nothing and returns False. True if a trial ended.
    Also refreshes ``<root>/launcher.py`` and prunes old versions.
    """
    root = root or os.environ.get(ENV_ROOT)
    version = version or os.environ.get(ENV_VERSION)
    if not root or not version:
        return False
    layout = Layout(root)
    try:
        with layout.update_lock().held(timeout=30):
            p = layout.read_pointer()
            ended = p.trial == version and p.current == version
            if ended:
                p.trial = None
                layout.write_pointer(p)
                layout.note(f"version {version} confirmed healthy")
            if p.current == version and p.trial is None:
                prune(layout, p, keep_versions)
                _refresh_launcher(layout)
            return ended
    except (LayoutError, OSError) as e:
        log.debug("confirm_healthy failed: %s", type(e).__name__)
        return False


# ------------------------------------------------------------- background
def _app_stopped(app: Any) -> bool:
    if app is None:
        return False
    state = getattr(app, "state", None)
    if state is None and hasattr(app, "native"):
        state = getattr(app.native, "state", None)
    return getattr(state, "value", None) == "STOPPED"


class BackgroundChecker:
    """A daemon thread that checks (and stages) updates periodically.

    Failures never raise and never show UI: they are logged at debug level
    (warning if ``silent_on_failure = false``) without credentials. It ends
    with :meth:`stop` or when ``app`` reaches the STOPPED state.
    """

    def __init__(
        self,
        manager: UpdateManager,
        app: Any = None,
        *,
        interval: float | None = None,
        initial_delay: float = 3.0,
        stage: bool = True,
        on_result: Callable[[UpdateResult], Any] | None = None,
        poll: float = 1.0,
    ) -> None:
        u = manager.config.updates
        self.manager = manager
        self.app = app
        self.interval = u.check_interval_hours * 3600 if interval is None else interval
        self.initial_delay = initial_delay if u.check_on_startup else self.interval
        self.stage = stage
        self.on_result = on_result
        self.poll = poll
        self.last_result: UpdateResult | None = None
        self.checks = 0
        self._stop = threading.Event()
        self._thread = threading.Thread(target=self._run, name="neutralino-updates", daemon=True)

    def start(self) -> BackgroundChecker:
        self._thread.start()
        return self

    def stop(self, timeout: float | None = 5.0) -> None:
        self._stop.set()
        if self._thread.is_alive() and threading.current_thread() is not self._thread:
            self._thread.join(timeout)

    @property
    def running(self) -> bool:
        return self._thread.is_alive()

    def _wait(self, seconds: float) -> bool:
        """Sleep up to ``seconds``; False if stopped meanwhile."""
        remaining = seconds
        while remaining > 0:
            step = min(self.poll, remaining)
            if self._stop.wait(step) or _app_stopped(self.app):
                return False
            remaining -= step
        return not (self._stop.is_set() or _app_stopped(self.app))

    def _report(self, result: UpdateResult) -> None:
        self.last_result = result
        if result.status is UpdateStatus.ERROR and result.error is not None:
            level = (
                logging.DEBUG if self.manager.config.updates.silent_on_failure else logging.WARNING
            )
            log.log(level, "background update check failed: %s: %s",
                    type(result.error).__name__, result.error)  # fmt: skip
        else:
            log.debug("background update check: %s", result.status.value)
        if self.on_result is not None:
            try:
                self.on_result(result)
            except Exception as e:
                log.debug("update on_result callback raised %s", type(e).__name__)

    def run_once(self) -> UpdateResult:
        result = self.manager.check_quietly()
        if result.available and self.stage:
            try:
                result = self.manager.download_and_stage(result)
            except UpdateError as e:
                result = UpdateResult(UpdateStatus.ERROR, result.current_version, error=e)
            except Exception as e:
                err = UpdateError(f"unexpected {type(e).__name__} while staging")
                result = UpdateResult(UpdateStatus.ERROR, result.current_version, error=err)
        self.checks += 1
        self._report(result)
        return result

    def _run(self) -> None:
        if not self._wait(self.initial_delay):
            return
        while True:
            self.run_once()
            if self.interval <= 0 or not self._wait(self.interval):
                return


def start_background_checks(
    app: Any = None, manager: UpdateManager | None = None, **kw: Any
) -> BackgroundChecker | None:
    """Start periodic update checks for ``app`` (``ui.Application`` or core
    ``Application``); returns None if updates are disabled or no checks are
    configured. Never blocks the app's event loop and never raises for update
    failures (a missing/invalid ``app.toml`` is logged at debug level)."""
    if manager is None:
        try:
            manager = UpdateManager.from_environment()
        except UpdateError as e:
            log.debug("background update checks not started: %s", type(e).__name__)
            return None
    u = manager.config.updates
    if not u.enabled or (u.check_interval_hours <= 0 and not u.check_on_startup):
        return None
    if u.check_interval_hours <= 0:
        kw.setdefault("interval", 0)
    return BackgroundChecker(manager, app, **kw).start()
