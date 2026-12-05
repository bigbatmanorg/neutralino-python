"""Local release builder: archive + ``manifest.json`` + ``SHA256SUMS`` + installer.

``build_release(project_dir, out_dir, platform, version)`` builds the project
with the existing portable ``neutralino build`` (frontend/renderer assets,
backend sources, ``vendor/`` with neutralino + websockets + ``--vendor``
distributions, the pinned runtime, ``boot.py``), adds ``release.json`` and the
release version's ``app.toml``, and writes into ``out_dir``::

    <app id>-<version>-<platform>.tar.gz   (.zip for windows-x86_64)
    manifest.json                           schema_version 1
    install.sh                              first-time installer (Linux)
    SHA256SUMS                              of the three files above

``mode="managed"`` builds the archive with ``neutralino build --mode managed``
instead (wheelhouse, ``requirements.lock.txt``, ``install.sh``): the updater
then creates the new version's own venv from the bundled wheels (offline,
``pip --no-index --require-hashes``), so compiled dependencies survive an
update, and the archive itself is an offline installer.

It only writes local files. It never uploads, tags or publishes anything:
publishing the assets (e.g. ``gh release create``) is the owner's decision.
"""

from __future__ import annotations

import gzip
import hashlib
import json
import os
import re
import shlex
import shutil
import tarfile
import tempfile
import zipfile
from collections.abc import Sequence
from dataclasses import dataclass
from importlib import resources
from pathlib import Path

from ..development import packaging
from ..errors import ValidationError
from .config import AppConfig, load_config
from .manifest import PLATFORMS, Asset, Manifest, current_platform
from .semver import parse_version

__all__ = ["ReleaseResult", "build_release", "render_installer"]

RELEASE_INFO = "release.json"


@dataclass(frozen=True)
class ReleaseResult:
    out_dir: Path
    archive: Path
    manifest_path: Path
    installer: Path
    checksums: Path
    manifest: Manifest

    @property
    def files(self) -> list[Path]:
        return [self.archive, self.manifest_path, self.installer, self.checksums]


def _sha256(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as f:
        while chunk := f.read(1 << 16):
            h.update(chunk)
    return h.hexdigest()


def _rewrite_version(path: Path, table: str, version: str) -> bool:
    """Rewrite the ``version`` line of ``[table]`` in ``path`` (only that
    line); False when there is none."""
    text = path.read_text(encoding="utf-8")
    out: list[str] = []
    section = ""
    done = False
    for line in text.splitlines(keepends=True):
        stripped = line.strip()
        if stripped.startswith("[") and not stripped.startswith("[["):
            section = stripped.strip("[] \t\r\n")
        if section == table and not done and re.match(r"\s*version\s*=", line):
            line = f'version = "{version}"\n'
            done = True
        out.append(line)
    if done:
        path.write_text("".join(out), encoding="utf-8")
    return done


def _set_version(app_toml: Path, version: str) -> None:
    """Set the version of the built copy and re-validate: ``[app] version``
    of ``app.toml`` and ``[project] version`` of the ``pyproject.toml`` next
    to it, each where it is set (spec 23 D2 allows both when they agree)."""
    pyproject = app_toml.parent / "pyproject.toml"
    in_app = _rewrite_version(app_toml, "app", version)
    in_project = pyproject.is_file() and _rewrite_version(pyproject, "project", version)
    if not (in_app or in_project):
        raise ValidationError(
            "app.toml has no [app] version line to set (and no pyproject.toml "
            "[project] version next to it)"
        )
    if load_config(app_toml).app.version != version:
        raise ValidationError("could not set the version in app.toml")


def _norm(info: tarfile.TarInfo) -> tarfile.TarInfo:
    info.uid = info.gid = 0
    info.uname = info.gname = ""
    info.mtime = 0
    info.mode = 0o755 if info.isdir() or info.mode & 0o111 else 0o644
    return info


def _make_tar_gz(src: Path, dest: Path) -> None:
    """Reproducible .tar.gz of the contents of ``src`` (no top folder)."""
    with dest.open("wb") as raw:
        with gzip.GzipFile(filename="", mode="wb", fileobj=raw, mtime=0, compresslevel=9) as gz:
            with tarfile.open(fileobj=gz, mode="w", format=tarfile.PAX_FORMAT) as tar:
                for p in sorted(src.rglob("*")):
                    if p.is_symlink():
                        raise ValidationError(f"refusing to archive the link {p}")
                    tar.add(p, arcname=p.relative_to(src).as_posix(), recursive=False, filter=_norm)


def _make_zip(src: Path, dest: Path) -> None:
    with zipfile.ZipFile(dest, "w", zipfile.ZIP_DEFLATED) as zf:
        for p in sorted(src.rglob("*")):
            if p.is_symlink():
                raise ValidationError(f"refusing to archive the link {p}")
            rel = p.relative_to(src).as_posix()
            info = zipfile.ZipInfo(rel + ("/" if p.is_dir() else ""), (1980, 1, 1, 0, 0, 0))
            mode = 0o755 if p.is_dir() or os.access(p, os.X_OK) else 0o644
            info.external_attr = ((0o040000 if p.is_dir() else 0o100000) | mode) << 16
            info.compress_type = zipfile.ZIP_DEFLATED
            zf.writestr(info, b"" if p.is_dir() else p.read_bytes())


def render_installer(config: AppConfig, *, manifest_url: str | None = None) -> str:
    """The Linux installer for this application (identity from ``app.toml``)."""
    template = resources.files("neutralino.updates").joinpath("install.sh.in").read_text("utf-8")
    u = config.updates
    repo = u.repository if (u.enabled and u.provider == "github") else ""
    url = manifest_url or (u.url if u.enabled and u.provider == "url" else "") or ""
    name = " ".join(config.app.name.split())
    values = {
        "@APP_ID@": shlex.quote(config.app.id),
        "@APP_NAME@": shlex.quote(name),
        "@APP_CMD@": shlex.quote(config.app.id),  # ~/.local/bin/<app id>, as P07.03
        "@REPO@": shlex.quote(repo or ""),
        "@GITHUB_URL@": shlex.quote(u.github_url),
        "@MANIFEST_URL@": shlex.quote(url),
    }
    for k, v in values.items():
        template = template.replace(k, v)
    return template


def build_release(
    project_dir: str | os.PathLike[str],
    out_dir: str | os.PathLike[str],
    platform: str | None = None,
    version: str | None = None,
    *,
    base_url: str | None = None,
    runtime_path: Path | None = None,
    vendor: Sequence[str] = (),
    frontend_dir: str = "frontend",
    mode: str = "portable",
    requirements: str | None = None,
    wheelhouse: Path | None = None,
    python_version: str | None = None,
    platforms: Sequence[str] | None = None,
) -> ReleaseResult:
    """Build the release assets of ``project_dir`` into ``out_dir`` (local only).

    ``platform`` defaults to this machine's and must be it (the pinned runtime
    binary of the build machine is shipped; cross builds are not supported).
    ``version`` defaults to ``[app] version`` of ``app.toml``; a different one
    is written into the built copy only, never into the project.
    ``base_url`` makes asset URLs absolute (default: relative to the manifest,
    which works for GitHub release assets and any static host).
    ``mode="managed"`` (with ``requirements``/``wheelhouse``/``python_version``/
    ``platforms`` as for ``neutralino build --mode managed``) ships a wheelhouse
    the updater installs into the version's own venv; its version is the one in
    ``app.toml`` (the managed manifest records it).
    """
    project = Path(project_dir).resolve()
    out = Path(out_dir).resolve()
    config = load_config(project / "app.toml")
    if mode not in ("portable", "managed"):
        raise ValidationError(f"unknown release mode {mode!r} (portable or managed)")
    if mode == "portable" and (requirements or wheelhouse or python_version or platforms):
        raise ValidationError("requirements, wheelhouse, python version and wheel platforms "
                              "need mode managed")  # fmt: skip
    if mode == "managed" and version is not None and version != config.app.version:
        raise ValidationError(
            f"a managed release is built at the [app] version of app.toml "
            f"({config.app.version}); set it to {version} there"
        )
    version = version or config.app.version
    try:
        parse_version(version)
    except ValueError as e:
        raise ValidationError(str(e)) from None
    host = current_platform()
    platform = platform or host
    if platform not in PLATFORMS:
        raise ValidationError(f"unknown platform {platform!r}; one of {', '.join(PLATFORMS)}")
    if platform != host:
        raise ValidationError(
            f"cannot build {platform} on {host}: release archives ship the build machine's "
            "pinned runtime; build each platform on that platform"
        )
    if out == project or (project in out.parents and (out.relative_to(project).parts[0] != "dist")):
        raise ValidationError(
            f"{out} is inside the project; use a folder outside it or under dist/"
        )
    if base_url is not None:
        from ._http import check_url

        check_url(base_url)

    with tempfile.TemporaryDirectory(prefix="neutralino-release-") as tmp:
        build = Path(tmp) / "build"
        if mode == "managed":
            from ..development.managed import build_managed

            build_managed(
                project,
                out=build,
                frontend_dir=frontend_dir,
                vendor=vendor,
                requirements=requirements,
                wheelhouse=wheelhouse,
                python_version=python_version,
                platforms=platforms,
                runtime_path=runtime_path,
            )
        else:
            packaging.build(
                project,
                entry=config.app.entry,
                out=build,
                frontend_dir=frontend_dir,
                runtime_path=runtime_path,
                vendor=vendor,
            )
        app_toml = build / "app" / "app.toml"
        if mode == "managed":
            # checksums.txt already covers app/app.toml and the version equals
            # the file's (checked above): any rewrite would break the installer.
            if not app_toml.is_file():
                raise ValidationError("the managed build has no app/app.toml")
        else:
            if not app_toml.is_file():
                shutil.copy2(project / "app.toml", app_toml)
            _set_version(app_toml, version)
        (build / RELEASE_INFO).write_text(
            json.dumps(
                {
                    "applicationId": config.app.id,
                    "name": config.app.name,
                    "version": version,
                    "platform": platform,
                    "entry": config.app.entry,
                    "mode": mode,
                },
                indent=2,
            )
            + "\n",
            encoding="utf-8",
        )
        if not (build / "vendor" / "neutralino" / "updates" / "_layout.py").is_file():
            raise ValidationError("the build does not contain neutralino.updates (launcher)")

        out.mkdir(parents=True, exist_ok=True)
        ext = ".zip" if platform.startswith("windows") else ".tar.gz"
        archive = out / f"{config.app.id}-{version}-{platform}{ext}"
        partial = archive.with_name(archive.name + ".tmp")
        (_make_zip if ext == ".zip" else _make_tar_gz)(build, partial)
        partial.replace(archive)

    base = base_url.rstrip("/") + "/" if base_url else ""
    asset = Asset(
        platform, archive.name, base + archive.name, _sha256(archive), archive.stat().st_size
    )
    manifest = Manifest(config.app.id, version, {platform: asset})
    manifest_path = out / "manifest.json"
    manifest_path.write_text(json.dumps(manifest.to_json(), indent=2) + "\n", encoding="utf-8")
    installer = out / "install.sh"
    installer.write_text(
        render_installer(config, manifest_url=(base + "manifest.json") if base else None),
        encoding="utf-8",
    )
    installer.chmod(0o755)
    checksums = out / "SHA256SUMS"
    lines = [f"{_sha256(p)}  {p.name}\n" for p in (archive, manifest_path, installer)]
    checksums.write_text("".join(lines), encoding="utf-8")
    return ReleaseResult(out, archive, manifest_path, installer, checksums, manifest)


def _main(argv: Sequence[str] | None = None) -> int:
    import argparse

    ap = argparse.ArgumentParser(
        prog="python -m neutralino.updates.release",
        description="build local release assets (never publishes)",
    )
    ap.add_argument("project", type=Path)
    ap.add_argument("--out", type=Path, required=True)
    ap.add_argument("--platform")
    ap.add_argument("--version")
    ap.add_argument("--base-url")
    ap.add_argument("--vendor", action="append", default=[])
    a = ap.parse_args(argv)
    r = build_release(a.project, a.out, a.platform, a.version, base_url=a.base_url, vendor=a.vendor)
    for p in r.files:
        print(f"{p}  ({p.stat().st_size} bytes)")
    return 0


if __name__ == "__main__":
    import sys

    sys.exit(_main())
