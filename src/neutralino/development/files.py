"""Validated paths and no-clobber file writes shared by every tool that writes
into a user project (scaffold, exports, generator, Designer, MCP)."""

from __future__ import annotations

import contextlib
import difflib
import os
import re
import stat
import tempfile
from collections.abc import Callable
from dataclasses import dataclass, field
from pathlib import Path, PurePosixPath, PureWindowsPath

from .._platform import is_windows
from ..errors import ValidationError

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
O_NOFOLLOW: int = getattr(os, "O_NOFOLLOW", 0)
O_NONBLOCK: int = getattr(os, "O_NONBLOCK", 0)  # a FIFO swapped in never blocks open()
O_BINARY: int = getattr(os, "O_BINARY", 0)
_CONTROL = re.compile(r"[\x00-\x1f\x7f]")


def is_link(st: os.stat_result, path: Path) -> bool:
    """True for a symlink, an NTFS junction or any other reparse point, judged
    from an ``os.lstat`` result (the link itself is never followed)."""
    if stat.S_ISLNK(st.st_mode):
        return True
    if getattr(st, "st_file_attributes", 0) & _REPARSE_POINT:
        return True
    is_junction: Callable[[], bool] | None = getattr(path, "is_junction", None)  # 3.12+
    return bool(is_junction is not None and is_junction())


def lstat_or_none(path: Path) -> os.stat_result | None:
    try:
        return os.lstat(path)
    except FileNotFoundError:
        return None


def relative_inside(option: str, value: str) -> PurePosixPath:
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


def check_inside(root: Path, rel: PurePosixPath) -> None:
    """Refuse a ``rel`` that does not name an entry below ``root``: empty,
    absolute, a ``..`` part, or (on Windows) a part with a drive, ``:`` or
    ``\\``. Callers validate their paths first; this is the last line."""
    bad = (
        not rel.parts
        or rel.is_absolute()
        or ".." in rel.parts
        or (is_windows() and any(":" in p or "\\" in p for p in rel.parts))
    )
    if bad:
        raise ValidationError(
            f"refusing path {str(rel)!r}: it must be a relative path inside {root} "
            "(not empty, not absolute, no '..')"
        )


def check_parents(root: Path, rel: PurePosixPath) -> None:
    """Refuse a link (symlink/junction) or a non-directory among the existing
    parents of ``rel`` below ``root`` (``root`` itself is the user's choice),
    and a ``rel`` that leaves ``root`` (:func:`check_inside`)."""
    check_inside(root, rel)
    here = root
    for part in rel.parts[:-1]:
        here = here / part
        st = lstat_or_none(here)
        if st is None:
            return
        if is_link(st, here):
            raise ValidationError(f"refusing to write below {here}: it is a symlink or junction")
        if not stat.S_ISDIR(st.st_mode):
            raise ValidationError(f"refusing to write below {here}: it is not a directory")


def check_target(root: Path, rel: PurePosixPath) -> os.stat_result | None:
    """The lstat of the file to write (None if absent) after refusing links
    (dangling or not, whatever ``--force`` says) and non-regular files."""
    check_parents(root, rel)
    target = root.joinpath(*rel.parts)
    st = lstat_or_none(target)
    if st is not None and is_link(st, target):
        raise ValidationError(
            f"refusing to write {rel}: it is a symlink or junction (never followed, even with "
            "--force); remove it first"
        )
    if st is not None and not stat.S_ISREG(st.st_mode):
        raise ValidationError(f"refusing to write {rel}: it exists and is not a regular file")
    return st


def read_regular(path: Path) -> bytes:
    fd = os.open(path, os.O_RDONLY | O_NOFOLLOW | O_NONBLOCK | O_BINARY)
    with os.fdopen(fd, "rb") as f:
        if not stat.S_ISREG(os.fstat(f.fileno()).st_mode):
            raise ValidationError(f"{path} is not a regular file")
        return f.read()


def read_inside(root: Path, rel: PurePosixPath) -> bytes:
    """Read the regular file ``root/rel`` without following a link, neither
    the file itself nor any existing parent below ``root`` (the read-side
    twin of :func:`safe_write`). Raises ``ValidationError`` for a link or
    non-directory parent, ``FileNotFoundError`` when it is absent and
    ``OSError`` (ELOOP) when the file is a link."""
    check_parents(root, rel)
    return read_regular(root.joinpath(*rel.parts))


def safe_write(root: Path, rel: PurePosixPath, data: bytes, *, replace: bool) -> None:
    """Write ``root/rel`` atomically without following links.

    The data goes to an exclusive temp file in the target's directory, which
    then replaces the target (``replace``) or is hard-linked to its name, which
    fails if anything (a file, a dangling link) appeared there meanwhile.
    """
    check_parents(root, rel)
    here = root
    for part in rel.parts[:-1]:  # create missing parents one level at a time
        here = here / part
        with contextlib.suppress(FileExistsError):
            here.mkdir()
    st = check_target(root, rel)  # parents again, now that they exist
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
            create_exclusive(tmp, target, data, mode)
    finally:
        with contextlib.suppress(FileNotFoundError):
            tmp.unlink()


def create_exclusive(tmp: Path, target: Path, data: bytes, mode: int) -> None:
    try:
        os.link(tmp, target)  # tmp is our own regular file
        return
    except FileExistsError:
        raise ValidationError(f"{target} appeared while writing; left untouched") from None
    except OSError:  # no hard links on this filesystem: exclusive no-follow create
        pass
    try:
        fd = os.open(target, os.O_WRONLY | os.O_CREAT | os.O_EXCL | O_NOFOLLOW | O_BINARY, mode)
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


def write_files(
    dest: Path,
    files: dict[str, str | bytes],
    force: bool,
    merge: frozenset[str] = frozenset(),
    *,
    strict: bool = False,
) -> WriteReport:
    """Write files without clobbering: existing different files are reported
    as conflicts (with a diff) unless ``force``. ``merge`` names files whose
    content already includes the existing file's (``init --uv``'s
    ``.gitignore``): they replace it.

    Two phases: every target is checked and every existing file read and
    compared first, then the writes happen. A symlink or junction (dangling
    or not), a symlinked parent folder or a non-regular file is refused even
    with ``force``, before anything is written. ``strict``: when any file
    conflicts, nothing is written at all (the report lists the conflicts).
    Each write is atomic (see ``safe_write``); a set of files is not (a crash
    between two writes leaves the first written); the project engine adds a
    journal for that (``neutralino.development.project``)."""
    report = WriteReport()
    existing = {rel: check_target(dest, PurePosixPath(rel)) for rel in sorted(files)}
    writes: list[tuple[str, bytes, bool]] = []
    for rel, content in sorted(files.items()):
        data = content.encode() if isinstance(content, str) else content
        if existing[rel] is not None:
            old = read_regular(dest / rel)
            if old == data:
                report.unchanged.append(rel)
                continue
            if not force and rel not in merge:
                report.conflicts[rel] = unified_diff(old, data, rel)
                continue
            report.overwritten.append(rel)
        else:
            report.created.append(rel)
        writes.append((rel, data, existing[rel] is not None))
    if strict and report.conflicts:
        report.created.clear()
        report.overwritten.clear()
        return report
    for rel, data, replace in writes:
        safe_write(dest, PurePosixPath(rel), data, replace=replace)
    return report


def create_files(dest: Path, files: dict[str, str | bytes]) -> WriteReport:
    """Create new files below ``dest`` (made if missing); refuses, writing
    nothing, when any of them exists already (``ValidationError``)."""
    dest.mkdir(parents=True, exist_ok=True)
    taken = [rel for rel in sorted(files) if check_target(dest, PurePosixPath(rel)) is not None]
    if taken:
        raise ValidationError(
            f"{dest / taken[0]} already exists; nothing was overwritten"
            + (f" ({len(taken) - 1} more)" if len(taken) > 1 else "")
        )
    return write_files(dest, files, force=False, strict=True)


def unified_diff(old: bytes, new: bytes, rel: str, new_label: str = "template") -> str:
    """A text diff of ``rel`` from its existing bytes to the bytes to write."""
    return "".join(
        difflib.unified_diff(
            old.decode("utf-8", "replace").splitlines(keepends=True),
            new.decode("utf-8", "replace").splitlines(keepends=True),
            f"{rel} (existing)",
            f"{rel} ({new_label})",
        )
    )
