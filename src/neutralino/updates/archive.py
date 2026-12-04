"""Safe extraction of release archives (``.tar.gz`` and ``.zip``).

Every member is checked before anything is written: relative POSIX names only
(no absolute paths, drive letters, backslashes, ``..``, empty or control
characters), regular files and directories only (symlinks, hard links,
devices and FIFOs are refused), no duplicates (also case-insensitively), a
bounded member count, total size and per-archive compression ratio. Files are
then written by this module (never ``extractall``) with the byte count
enforced while streaming, modes reduced to 0o755/0o644.
"""

from __future__ import annotations

import os
import shutil
import stat
import tarfile
import zipfile
from dataclasses import dataclass
from pathlib import Path, PurePosixPath
from typing import IO

from .errors import UnsafeArchiveError

__all__ = ["ArchiveLimits", "extract_archive"]


@dataclass(frozen=True)
class ArchiveLimits:
    max_members: int = 50_000
    max_total_bytes: int = 2 << 30
    max_member_bytes: int = 1 << 30
    max_ratio: float = 200.0  # uncompressed / compressed, whole archive


@dataclass(frozen=True)
class _Member:
    name: PurePosixPath
    is_dir: bool
    size: int
    executable: bool


def _check_name(raw: str) -> PurePosixPath | None:
    """The member's safe relative path, or None for the archive root (``./``)."""
    if not raw or len(raw) > 4096 or "\\" in raw or "\x00" in raw:
        raise UnsafeArchiveError(f"unsafe member name {raw[:80]!r}")
    if any(ord(c) < 32 or ord(c) == 127 for c in raw):
        raise UnsafeArchiveError(f"member name with control characters {raw[:80]!r}")
    if raw.startswith("/") or (len(raw) > 1 and raw[1] == ":"):
        raise UnsafeArchiveError(f"absolute member path {raw[:80]!r}")
    parts = [p for p in raw.split("/") if p not in ("", ".")]
    if any(p == ".." for p in parts):
        raise UnsafeArchiveError(f"member path escapes the target {raw[:80]!r}")
    if not parts:
        return None
    return PurePosixPath(*parts)


def _scan_tar(tar: tarfile.TarFile, limits: ArchiveLimits) -> list[_Member]:
    out: list[_Member] = []
    for i, info in enumerate(tar):
        if i >= limits.max_members:
            raise UnsafeArchiveError(f"more than {limits.max_members} members")
        if info.issym() or info.islnk():
            raise UnsafeArchiveError(f"link member {info.name[:80]!r} refused")
        if not (info.isreg() or info.isdir()):
            raise UnsafeArchiveError(f"special member {info.name[:80]!r} (device/FIFO) refused")
        name = _check_name(info.name)
        if name is None:
            if info.isdir():
                continue
            raise UnsafeArchiveError("file member without a name")
        out.append(_Member(name, info.isdir(), info.size, bool(info.mode & 0o111)))
    return out


def _scan_zip(zf: zipfile.ZipFile, limits: ArchiveLimits) -> list[_Member]:
    infos = zf.infolist()
    if len(infos) > limits.max_members:
        raise UnsafeArchiveError(f"more than {limits.max_members} members")
    out: list[_Member] = []
    for info in infos:
        mode = info.external_attr >> 16
        if info.flag_bits & 0x1:
            raise UnsafeArchiveError("encrypted zip members are refused")
        if stat.S_ISLNK(mode):
            raise UnsafeArchiveError(f"link member {info.filename[:80]!r} refused")
        if mode and not (stat.S_ISREG(mode) or stat.S_ISDIR(mode)):
            raise UnsafeArchiveError(f"special member {info.filename[:80]!r} refused")
        # orig_filename: on Windows zipfile already turned "\\" into "/"
        name = _check_name(info.orig_filename)
        if name is None:
            if info.is_dir():
                continue
            raise UnsafeArchiveError("file member without a name")
        out.append(_Member(name, info.is_dir(), info.file_size, bool(mode & 0o111)))
    return out


def _validate(members: list[_Member], compressed: int, limits: ArchiveLimits) -> None:
    seen: dict[str, bool] = {}
    total = 0
    for m in members:
        key = m.name.as_posix().casefold()
        if key in seen:
            if m.is_dir and seen[key]:
                continue  # a directory listed twice is harmless
            raise UnsafeArchiveError(f"duplicate member {m.name.as_posix()[:80]!r}")
        seen[key] = m.is_dir
        if m.size < 0 or m.size > limits.max_member_bytes:
            raise UnsafeArchiveError(f"member {m.name.as_posix()[:80]!r} is too large")
        total += m.size
        if total > limits.max_total_bytes:
            raise UnsafeArchiveError(f"archive expands to more than {limits.max_total_bytes} bytes")
    # a file may not also be a parent directory of another member
    for m in members:
        for parent in m.name.parents:
            if seen.get(parent.as_posix().casefold()) is False:
                raise UnsafeArchiveError(f"member {m.name.as_posix()[:80]!r} is below a file")
    if compressed > 0 and total / compressed > limits.max_ratio and total > (1 << 20):
        raise UnsafeArchiveError(
            f"compression ratio {total / compressed:.0f}:1 exceeds {limits.max_ratio:.0f}:1"
        )


def _write(src: IO[bytes], dest: Path, size: int, executable: bool) -> None:
    dest.parent.mkdir(parents=True, exist_ok=True, mode=0o755)
    flags = os.O_WRONLY | os.O_CREAT | os.O_EXCL | getattr(os, "O_BINARY", 0)
    flags |= getattr(os, "O_NOFOLLOW", 0)
    fd = os.open(dest, flags, 0o755 if executable else 0o644)
    written = 0
    with os.fdopen(fd, "wb") as out:
        while True:
            chunk = src.read(1 << 16)
            if not chunk:
                break
            written += len(chunk)
            if written > size:
                raise UnsafeArchiveError(f"{dest.name} is larger than its header says")
            out.write(chunk)
        out.flush()
        os.fsync(out.fileno())
    if written != size:
        raise UnsafeArchiveError(f"{dest.name} is shorter than its header says")


def extract_archive(archive: Path, target: Path, *, limits: ArchiveLimits | None = None) -> int:
    """Extract ``archive`` into the new directory ``target`` (must not exist).

    On any failure ``target`` is removed. Returns the number of files written.
    """
    limits = limits or ArchiveLimits()
    compressed = archive.stat().st_size
    if target.exists() or target.is_symlink():
        raise UnsafeArchiveError(f"{target} already exists")
    target.mkdir(mode=0o755)
    files = 0
    try:
        if zipfile.is_zipfile(archive):
            with zipfile.ZipFile(archive) as zf:
                members = _scan_zip(zf, limits)
                _validate(members, compressed, limits)
                by_name = {i.filename: i for i in zf.infolist()}
                for info_name, info in by_name.items():
                    name = _check_name(info_name)
                    if name is None:
                        continue
                    dest = target.joinpath(*name.parts)
                    if info.is_dir():
                        dest.mkdir(parents=True, exist_ok=True, mode=0o755)
                        continue
                    mode = info.external_attr >> 16
                    with zf.open(info) as src:
                        _write(src, dest, info.file_size, bool(mode & 0o111))
                    files += 1
        else:
            try:
                tar = tarfile.open(archive, "r:gz")  # noqa: SIM115 - closed by `with tar` below
            except (tarfile.TarError, OSError) as e:
                raise UnsafeArchiveError(
                    f"not a .tar.gz or .zip archive ({type(e).__name__})"
                ) from None
            with tar:
                members = _scan_tar(tar, limits)
                _validate(members, compressed, limits)
            # Second pass streams the files (a .tar.gz is not seekable per member).
            with tarfile.open(archive, "r:gz") as tar:
                for info in tar:
                    if not (info.isreg() or info.isdir()):
                        raise UnsafeArchiveError(f"special member {info.name[:80]!r} refused")
                    name = _check_name(info.name)
                    if name is None:
                        continue
                    dest = target.joinpath(*name.parts)
                    if info.isdir():
                        dest.mkdir(parents=True, exist_ok=True, mode=0o755)
                        continue
                    src = tar.extractfile(info)
                    if src is None:
                        raise UnsafeArchiveError(f"unreadable member {info.name[:80]!r}")
                    with src:
                        _write(src, dest, info.size, bool(info.mode & 0o111))
                    files += 1
    except UnsafeArchiveError:
        shutil.rmtree(target, ignore_errors=True)
        raise
    except (OSError, EOFError, zipfile.BadZipFile, tarfile.TarError) as e:
        shutil.rmtree(target, ignore_errors=True)
        if isinstance(e, FileExistsError):
            raise UnsafeArchiveError("duplicate member") from None
        raise UnsafeArchiveError(f"archive is corrupt ({type(e).__name__})") from None
    except BaseException:
        shutil.rmtree(target, ignore_errors=True)
        raise
    return files
