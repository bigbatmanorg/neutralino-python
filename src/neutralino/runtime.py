"""Pinned Neutralino runtime: lookup, verified install, cache.

* Only the versions in the shipped lock (``_data/upstream-lock.json``) are
  supported; nothing newer is adopted automatically and nothing is downloaded
  on import.
* Installs verify the archive SHA-256 (hashed while it streams to an
  exclusively created temporary file, with a byte cap and an absolute
  deadline) and the extracted binary SHA-256 against the lock, and reject
  unsafe archives (absolute paths, ``..``, symlinks, unknown members,
  oversized or over-compressed entries). A local ``archive`` is size-checked
  before a byte of it is read.
* The cache directory chain (cache root, ``runtime``, version, platform) must
  be real directories owned by the current user and not group/world-writable
  (POSIX); the SDK creates them ``0700`` and refuses, with the ``chmod`` to
  run, rather than silently repairing them.
* Binary, licence and ``runtime.json`` are each published by an atomic rename
  of an exclusively created temporary file, ``runtime.json`` last, under a
  per-cache file lock. A cache hit verifies all three by content (binary hash
  and executable bit, metadata matching the lock, licence text), read without
  following symlinks, so an interrupted or tampered install is "not
  installed", never verified.
* A hash proves the bytes match the reviewed release; upstream publishes no
  signatures, so it does not prove authenticity beyond that review.
"""

from __future__ import annotations

import contextlib
import hashlib
import json
import os
import shlex
import socket
import stat
import sys
import tempfile
import time
import urllib.error
import urllib.request
import zipfile
from collections.abc import Callable, Generator
from dataclasses import dataclass
from importlib import resources as importlib_resources
from pathlib import Path
from typing import IO, Any, cast

from ._platform import platform_key, user_cache_dir
from .errors import RuntimeIntegrityError, UnsupportedError

__all__ = [
    "CLIENT_VERSION",
    "CORE_VERSION",
    "RuntimeInfo",
    "binary_spec",
    "cache_dir",
    "install",
    "load_lock",
    "resolve_binary",
    "sha256_file",
    "validate_archive",
    "verify_binary",
]

MAX_ARCHIVE_BYTES = 64 * 1024 * 1024
MAX_MEMBER_BYTES = 64 * 1024 * 1024
MAX_RATIO = 50
READ_TIMEOUT = 30.0  # seconds without any data before a download is abandoned
_CHUNK = 1 << 16
_LICENSE = "LICENSE.neutralinojs"
_META = "runtime.json"
_MAX_META_BYTES = 64 * 1024
_POSIX = sys.platform != "win32"
_O_NOFOLLOW: int = getattr(os, "O_NOFOLLOW", 0)
_O_NONBLOCK: int = getattr(os, "O_NONBLOCK", 0)
_O_BINARY: int = getattr(os, "O_BINARY", 0)


def load_lock() -> dict[str, Any]:
    text = (
        importlib_resources.files("neutralino")
        .joinpath("_data/upstream-lock.json")
        .read_text(encoding="utf-8")
    )
    return cast(dict[str, Any], json.loads(text))


LOCK = load_lock()
CORE_VERSION: str = LOCK["core"]["tag"].lstrip("v")
CLIENT_VERSION: str = LOCK["client"]["tag"].lstrip("v")


@dataclass(frozen=True)
class RuntimeInfo:
    """A located runtime binary.

    ``sha256`` is always the hash of the actual file. ``pinned`` says whether
    it equals the lock's hash for ``version``: cache hits always are; an
    explicit or environment override is used as given (the caller vouches for
    it) and may not be, in which case ``version`` is only what was requested.
    """

    path: Path
    version: str
    platform: str
    sha256: str
    source: str  # "explicit", "env", "cache"
    pinned: bool = False


def _hash_stream(f: IO[bytes]) -> str:
    h = hashlib.sha256()
    for chunk in iter(lambda: f.read(1 << 20), b""):
        h.update(chunk)
    return h.hexdigest()


def sha256_file(path: Path) -> str:
    with path.open("rb") as f:
        return _hash_stream(f)


def _open_regular(path: Path, *, follow: bool = False) -> IO[bytes]:
    """Open ``path`` for reading; refuse anything but a regular file.

    Without ``follow`` a final symlink is refused (``O_NOFOLLOW``; an lstat
    check where the flag does not exist). Opening never blocks on a FIFO.
    """
    if not follow and not _O_NOFOLLOW and path.is_symlink():
        raise OSError(f"{path} is a symlink")
    fd = os.open(path, os.O_RDONLY | _O_BINARY | _O_NONBLOCK | (0 if follow else _O_NOFOLLOW))
    try:
        if not stat.S_ISREG(os.fstat(fd).st_mode):
            raise OSError(f"{path} is not a regular file")
        if _O_NONBLOCK:
            os.set_blocking(fd, True)
        return os.fdopen(fd, "rb")
    except BaseException:
        os.close(fd)
        raise


def binary_spec(version: str = CORE_VERSION, platform: str | None = None) -> tuple[str, str]:
    """(archive member name, sha256) of the runtime binary for a platform."""
    if version != CORE_VERSION:
        raise UnsupportedError(
            f"runtime {version} is not pinned by this SDK release (supported: {CORE_VERSION})"
        )
    key = platform or platform_key()
    member = LOCK["core"]["platforms"].get(key)
    if member is None:
        reason = LOCK["core"].get("unavailable_platforms", {}).get(key, "no official binary")
        raise UnsupportedError(f"platform {key} is not supported: {reason}")
    return member, LOCK["core"]["binaries"][member]["sha256"]


def cache_dir(version: str = CORE_VERSION, platform: str | None = None) -> Path:
    return user_cache_dir() / "runtime" / version / (platform or platform_key())


# ------------------------------------------------------------ cache checks
def _chain(version: str, key: str) -> list[Path]:
    """The directories the SDK creates: root, ``runtime``, version, platform."""
    root = user_cache_dir()
    return [root, root / "runtime", root / "runtime" / version, root / "runtime" / version / key]


def _check_root_parent(root: Path) -> None:
    """A world-writable parent without the sticky bit lets another user swap
    the whole cache directory; refuse it (the parent is not ours to change)."""
    if not _POSIX:
        return
    try:
        st = root.parent.stat()
    except FileNotFoundError:
        return
    if st.st_mode & stat.S_IWOTH and not st.st_mode & stat.S_ISVTX:
        raise RuntimeIntegrityError(
            f"{root.parent} is world-writable without the sticky bit, so another user "
            f"could replace the runtime cache {root}; set NEUTRALINO_PYTHON_CACHE to a "
            "private directory"
        )


def _group_world_writable(path: Path) -> bool:
    try:
        return bool(path.lstat().st_mode & (stat.S_IWGRP | stat.S_IWOTH))
    except OSError:
        return False


def _check_dir(path: Path, chain: list[Path]) -> bool:
    """True for a safe cache directory, False if missing; raise if unsafe."""
    try:
        st = os.lstat(path)
    except FileNotFoundError:
        return False
    if stat.S_ISLNK(st.st_mode) or getattr(path, "is_junction", lambda: False)():
        raise RuntimeIntegrityError(
            f"runtime cache directory {path} is a symlink; remove it (the SDK recreates it) "
            "or set NEUTRALINO_PYTHON_CACHE to a private directory"
        )
    if not stat.S_ISDIR(st.st_mode):
        raise RuntimeIntegrityError(f"runtime cache path {path} is not a directory; remove it")
    if _POSIX:
        if st.st_uid != os.getuid():
            raise RuntimeIntegrityError(
                f"runtime cache directory {path} is not owned by the current user "
                f"(uid {st.st_uid}); remove it or set NEUTRALINO_PYTHON_CACHE to a "
                "private directory"
            )
        if st.st_mode & (stat.S_IWGRP | stat.S_IWOTH):
            # name every offending SDK directory at once (an older SDK created
            # them with the umask, e.g. 0775 under umask 002)
            fix = " ".join(shlex.quote(str(d)) for d in chain if _group_world_writable(d))
            raise RuntimeIntegrityError(
                f"runtime cache directory {path} is group/world-writable "
                f"(mode {stat.S_IMODE(st.st_mode):04o}), so another user could swap the "
                f"runtime; run `chmod go-w {fix}` and retry"
            )
    return True


def _ensure_chain(version: str, key: str) -> Path:
    chain = _chain(version, key)
    chain[0].parent.mkdir(parents=True, exist_ok=True)
    _check_root_parent(chain[0])
    for d in chain:
        with contextlib.suppress(FileExistsError):
            d.mkdir(mode=0o700)
        _check_dir(d, chain)
    return chain[-1]


def _license_bytes() -> bytes:
    return importlib_resources.files("neutralino").joinpath(f"_data/{_LICENSE}").read_bytes()


def _metadata(version: str, key: str, member: str, expected: str) -> dict[str, str]:
    return {
        "version": version,
        "platform": key,
        "binary": member,
        "sha256": expected,
        "archive_sha256": LOCK["core"]["archive"]["sha256"],
    }


def _binary_ok(path: Path, expected: str) -> bool:
    try:
        with _open_regular(path) as f:
            if _POSIX and not os.fstat(f.fileno()).st_mode & stat.S_IXUSR:
                return False
            return _hash_stream(f) == expected
    except OSError:
        return False


def _sidecars_ok(leaf: Path, want: dict[str, str]) -> bool:
    try:
        with _open_regular(leaf / _META) as f:
            raw = f.read(_MAX_META_BYTES + 1)
        meta = json.loads(raw) if len(raw) <= _MAX_META_BYTES else None
        if not isinstance(meta, dict):
            return False
        fields = cast(dict[str, Any], meta)
        if any(fields.get(k) != v for k, v in want.items()):
            return False
        lic = _license_bytes()
        with _open_regular(leaf / _LICENSE) as f:
            return f.read(len(lic) + 1) == lic
    except (OSError, ValueError):
        return False


def _installed(version: str, key: str, member: str, expected: str) -> Path | None:
    """The verified cached binary, None when absent or incomplete; raises when
    the cache directories themselves are unsafe."""
    chain = _chain(version, key)
    _check_root_parent(chain[0])
    for d in chain:
        if not _check_dir(d, chain):
            return None
    leaf = chain[-1]
    target = leaf / member
    want = _metadata(version, key, member, expected)
    if _binary_ok(target, expected) and _sidecars_ok(leaf, want):
        return target
    return None


def verify_binary(path: str | os.PathLike[str], expected_sha256: str) -> None:
    """Re-verify a runtime binary, e.g. right after copying it into a staged build.

    Raises :class:`RuntimeIntegrityError` unless ``path`` is a regular file (a
    final symlink is refused), executable on POSIX, whose SHA-256 is
    ``expected_sha256`` (``RuntimeInfo.sha256`` of the source).
    """
    p = Path(path)
    try:
        with _open_regular(p) as f:
            mode = os.fstat(f.fileno()).st_mode
            got = _hash_stream(f)
    except OSError as e:
        raise RuntimeIntegrityError(
            f"runtime binary {p} is not a readable regular file ({e})"
        ) from None
    if _POSIX and not mode & stat.S_IXUSR:
        raise RuntimeIntegrityError(f"runtime binary {p} is not executable")
    if got != expected_sha256:
        raise RuntimeIntegrityError(
            f"runtime binary {p} SHA-256 mismatch: expected {expected_sha256}, got {got}"
        )


def resolve_binary(
    path: str | os.PathLike[str] | None = None, *, version: str = CORE_VERSION
) -> RuntimeInfo:
    """Find the runtime: explicit ``path``, ``$NEUTRALINO_RUNTIME``, then the cache.

    Explicit and environment paths are used as given (the caller vouches for
    them) but reported with their actual hash, and ``pinned=False`` unless it
    matches the lock; cached binaries (and their sidecars) must match the lock.
    """
    member, expected = binary_spec(version)
    if path is not None or os.environ.get("NEUTRALINO_RUNTIME"):
        source = "explicit" if path is not None else "env"
        p = Path(path if path is not None else os.environ["NEUTRALINO_RUNTIME"]).expanduser()
        if not p.is_file():
            raise RuntimeIntegrityError(f"runtime binary not found at {p}")
        if not os.access(p, os.X_OK):
            raise RuntimeIntegrityError(f"runtime binary at {p} is not executable")
        digest = sha256_file(p)
        return RuntimeInfo(p.resolve(), version, platform_key(), digest, source, digest == expected)
    cached = _installed(version, platform_key(), member, expected)
    if cached is not None:
        return RuntimeInfo(cached, version, platform_key(), expected, "cache", True)
    raise RuntimeIntegrityError(
        f"Neutralino runtime {version} is not installed for {platform_key()}. Run "
        "`neutralino runtime install` (or set NEUTRALINO_RUNTIME to a binary)."
    )


# ------------------------------------------------------------------ install
@contextlib.contextmanager
def _file_lock(path: Path, timeout: float = 120.0) -> Generator[None]:
    """Exclusive lock on ``path`` (in an already checked cache directory); a
    symlink or non-regular file there is refused, never followed."""
    try:
        if not _O_NOFOLLOW and path.is_symlink():
            raise OSError(f"{path} is a symlink")
        fd = os.open(path, os.O_RDWR | os.O_CREAT | _O_NOFOLLOW | _O_BINARY, 0o600)
    except OSError as e:
        raise RuntimeIntegrityError(
            f"cannot open the runtime install lock {path} ({e}); if it is a symlink, remove it"
        ) from None
    with os.fdopen(fd, "r+b") as fh:
        if not stat.S_ISREG(os.fstat(fd).st_mode):
            raise RuntimeIntegrityError(f"runtime install lock {path} is not a regular file")
        deadline = time.monotonic() + timeout
        while True:
            try:
                if sys.platform == "win32":
                    import msvcrt

                    fh.seek(0)
                    msvcrt.locking(fh.fileno(), msvcrt.LK_NBLCK, 1)  # type: ignore[attr-defined]
                else:
                    import fcntl

                    fcntl.flock(fh.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
                break
            except OSError:
                if time.monotonic() > deadline:
                    raise TimeoutError(f"timed out waiting for {path}") from None
                time.sleep(0.1)
        try:
            yield
        finally:
            if sys.platform == "win32":
                import msvcrt

                fh.seek(0)
                with contextlib.suppress(OSError):
                    msvcrt.locking(fh.fileno(), msvcrt.LK_UNLCK, 1)  # type: ignore[attr-defined]
            else:
                import fcntl

                fcntl.flock(fh.fileno(), fcntl.LOCK_UN)


def validate_archive(zf: zipfile.ZipFile, expected_members: set[str]) -> None:
    """Reject anything but the known flat list of runtime binaries."""
    names: set[str] = set()
    total = 0
    for info in zf.infolist():
        name = info.filename
        if name.startswith(("/", "\\")) or ":" in name or ".." in Path(name).parts or "\\" in name:
            raise RuntimeIntegrityError(f"unsafe path in runtime archive: {name!r}")
        mode = info.external_attr >> 16
        if stat.S_ISLNK(mode):
            raise RuntimeIntegrityError(f"symlink in runtime archive: {name!r}")
        if info.is_dir():
            raise RuntimeIntegrityError(f"unexpected directory in runtime archive: {name!r}")
        if name not in expected_members:
            raise RuntimeIntegrityError(f"unexpected member in runtime archive: {name!r}")
        if info.file_size > MAX_MEMBER_BYTES:
            raise RuntimeIntegrityError(f"archive member too large: {name!r}")
        if info.compress_size and info.file_size / info.compress_size > MAX_RATIO:
            raise RuntimeIntegrityError(f"suspicious compression ratio: {name!r}")
        if name in names:
            raise RuntimeIntegrityError(f"duplicate member in runtime archive: {name!r}")
        names.add(name)
        total += info.file_size
    if total > 8 * MAX_MEMBER_BYTES:
        raise RuntimeIntegrityError("runtime archive expands too much")


def _response_socket(resp: Any) -> socket.socket | None:
    """The socket under an ``http.client`` response, to tighten per-read timeouts."""
    sock = getattr(getattr(getattr(resp, "fp", None), "raw", None), "_sock", None)
    return sock if isinstance(sock, socket.socket) else None


def _download(
    url: str, dest: IO[bytes], limit: int, timeout: float, read_timeout: float = READ_TIMEOUT
) -> str:
    """Stream ``url`` into ``dest`` and return its SHA-256.

    ``timeout`` is an absolute deadline for the whole transfer (connect
    included); each read also fails after ``read_timeout`` seconds without
    data. The body is capped at ``limit`` bytes while streaming, never buffered.
    """
    if not url.startswith("https://"):
        raise RuntimeIntegrityError("runtime downloads must use https")
    deadline = time.monotonic() + timeout

    def remaining() -> float:
        left = deadline - time.monotonic()
        if left <= 0:
            raise RuntimeIntegrityError(f"runtime download exceeded its {timeout:g} s deadline")
        return min(read_timeout, left)

    h = hashlib.sha256()
    req = urllib.request.Request(url, headers={"User-Agent": "neutralino-python"})  # noqa: S310
    try:
        with urllib.request.urlopen(req, timeout=remaining()) as resp:  # noqa: S310
            if not resp.geturl().startswith("https://"):  # redirected away from https
                raise RuntimeIntegrityError("runtime downloads must use https")
            headers = getattr(resp, "headers", None)
            declared = headers.get("Content-Length") if headers is not None else None
            if declared and declared.isdigit() and int(declared) > limit:
                raise RuntimeIntegrityError("runtime download exceeds the size limit")
            read: Callable[[int], bytes] = getattr(resp, "read1", None) or resp.read
            received = 0
            while True:
                left = remaining()
                sock = _response_socket(resp)  # None once the body is complete
                if sock is not None:
                    with contextlib.suppress(OSError):
                        sock.settimeout(left)
                chunk = read(_CHUNK)
                if not chunk:
                    break
                received += len(chunk)
                if received > limit:
                    raise RuntimeIntegrityError("runtime download exceeds the size limit")
                h.update(chunk)
                dest.write(chunk)
    except TimeoutError:
        raise RuntimeIntegrityError(
            f"runtime download timed out (no data for {read_timeout:g} s, or past the "
            f"{timeout:g} s deadline)"
        ) from None
    except urllib.error.URLError as e:
        if isinstance(e.reason, TimeoutError):
            raise RuntimeIntegrityError(
                f"runtime download timed out connecting (within the {timeout:g} s deadline)"
            ) from None
        raise
    return h.hexdigest()


def _copy_local_archive(src: str | os.PathLike[str], dest: IO[bytes], limit: int) -> str:
    """Copy a local release archive into ``dest`` and return its SHA-256; its
    size is checked (fstat) before any byte is read."""
    try:
        f = _open_regular(Path(src), follow=True)
    except OSError as e:
        raise RuntimeIntegrityError(
            f"runtime archive {src} is not a readable regular file ({e})"
        ) from None
    with f:
        size = os.fstat(f.fileno()).st_size
        if size > limit:
            raise RuntimeIntegrityError(
                f"runtime archive {src} is {size} bytes, over the {limit}-byte size limit"
            )
        h = hashlib.sha256()
        copied = 0
        while chunk := f.read(_CHUNK):
            copied += len(chunk)
            if copied > limit:  # grew after the size check
                raise RuntimeIntegrityError(f"runtime archive {src} exceeds the size limit")
            h.update(chunk)
            dest.write(chunk)
    return h.hexdigest()


def _publish(leaf: Path, name: str, write: Callable[[IO[bytes]], object], mode: int) -> None:
    """Write ``leaf/name`` atomically from an exclusively created temp file."""
    fd, tmp_name = tempfile.mkstemp(dir=leaf, prefix=f".{name}.")
    tmp = Path(tmp_name)
    try:
        with os.fdopen(fd, "wb") as f:
            write(f)
            f.flush()
            os.fsync(f.fileno())
        tmp.chmod(mode)
        tmp.replace(leaf / name)
    except BaseException:
        with contextlib.suppress(OSError):
            tmp.unlink()
        raise


def install(
    version: str = CORE_VERSION,
    *,
    archive: str | os.PathLike[str] | None = None,
    offline: bool = False,
    platform: str | None = None,
    timeout: float = 120.0,
    read_timeout: float = READ_TIMEOUT,
) -> RuntimeInfo:
    """Install the pinned runtime into the per-user cache and return it.

    ``archive`` installs from a local copy of the official release zip (its
    hash must match the lock). ``offline=True`` never touches the network: it
    succeeds only from the cache or ``archive``. ``timeout`` is the absolute
    deadline of the whole download (and bounds the wait for a concurrent
    installer); ``read_timeout`` bounds each read.
    """
    member, expected = binary_spec(version, platform)
    key = platform or platform_key()
    info = RuntimeInfo(cache_dir(version, key) / member, version, key, expected, "cache", True)
    if _installed(version, key, member, expected) is not None:
        return info
    meta = LOCK["core"]["archive"]
    if archive is None and offline:
        raise RuntimeIntegrityError(
            f"runtime {version} is not cached and offline install needs --archive "
            f"(the official {meta['name']})"
        )
    target_dir = _ensure_chain(version, key)
    with _file_lock(target_dir.parent / f".{key}.lock", timeout):
        if _installed(version, key, member, expected) is not None:  # another installer won
            return info
        with tempfile.TemporaryDirectory(dir=target_dir.parent, prefix=".install-") as td:
            zpath = Path(td) / meta["name"]
            with zpath.open("xb") as f:
                if archive is not None:
                    got = _copy_local_archive(archive, f, MAX_ARCHIVE_BYTES)
                else:
                    got = _download(meta["url"], f, MAX_ARCHIVE_BYTES, timeout, read_timeout)
            if got != meta["sha256"]:
                raise RuntimeIntegrityError(
                    f"runtime archive SHA-256 mismatch: expected {meta['sha256']}, got {got}"
                )

            def extract(dst: IO[bytes]) -> None:
                h = hashlib.sha256()
                with zipfile.ZipFile(zpath) as zf:
                    validate_archive(zf, set(LOCK["core"]["binaries"]))
                    with zf.open(member) as src:
                        while chunk := src.read(_CHUNK):
                            h.update(chunk)
                            dst.write(chunk)
                if h.hexdigest() != expected:
                    raise RuntimeIntegrityError(f"extracted {member} does not match the lock")

            # Binary, licence, then metadata. A cache hit verifies each by
            # content, so no interleaving can expose an incomplete set.
            _publish(target_dir, member, extract, 0o755)
        _publish(target_dir, _LICENSE, lambda f: f.write(_license_bytes()), 0o644)
        record = _metadata(version, key, member, expected)
        record["source"] = str(archive) if archive is not None else meta["url"]
        body = (json.dumps(record, indent=2) + "\n").encode()
        _publish(target_dir, _META, lambda f: f.write(body), 0o644)
        if _installed(version, key, member, expected) is None:
            raise RuntimeIntegrityError(f"runtime install in {target_dir} did not verify")
    return info
