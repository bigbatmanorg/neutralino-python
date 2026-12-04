"""Runtime acquisition: pinning, verification, unsafe archives, concurrency (T10)."""

from __future__ import annotations

import io
import json
import multiprocessing
import os
import stat
import sys
import zipfile
from pathlib import Path

import pytest

from neutralino import runtime
from neutralino.errors import RuntimeIntegrityError, UnsupportedError

REPO = Path(__file__).resolve().parents[2]
ARCHIVE = REPO / ".upstream" / "dl" / "neutralinojs-v6.11.0.zip"
needs_archive = pytest.mark.skipif(
    not ARCHIVE.exists(), reason="official archive not in .upstream (tools/fetch_upstream.py)"
)


@pytest.fixture
def cache(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    d = tmp_path / "cache"
    monkeypatch.setenv("NEUTRALINO_PYTHON_CACHE", str(d))
    monkeypatch.delenv("NEUTRALINO_RUNTIME", raising=False)
    return d


def test_shipped_lock_matches_contract() -> None:
    shipped = json.loads((REPO / "src" / "neutralino" / "_data" / "upstream-lock.json").read_text())
    assert shipped == json.loads((REPO / "contracts" / "upstream-lock.json").read_text())
    assert runtime.CORE_VERSION == "6.11.0" and runtime.CLIENT_VERSION == "6.11.0"


def test_unsupported_version_and_platform() -> None:
    with pytest.raises(UnsupportedError, match="not pinned"):
        runtime.binary_spec("6.12.0")
    with pytest.raises(UnsupportedError, match="no official binary"):
        runtime.binary_spec(platform="windows-arm64")
    assert runtime.binary_spec(platform="linux-x86_64")[0] == "neutralino-linux_x64"


def test_resolve_missing_points_to_install(cache: Path) -> None:
    with pytest.raises(RuntimeIntegrityError, match="neutralino runtime install"):
        runtime.resolve_binary()


@pytest.mark.skipif(sys.platform == "win32", reason="POSIX execute bit; Windows files have none")
def test_resolve_explicit_and_env(
    cache: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    fake = tmp_path / "rt"
    fake.write_bytes(b"#!/bin/sh\n")
    with pytest.raises(RuntimeIntegrityError, match="not executable"):
        runtime.resolve_binary(fake)
    fake.chmod(0o700)
    info = runtime.resolve_binary(fake)
    assert info.source == "explicit" and info.path == fake.resolve()
    monkeypatch.setenv("NEUTRALINO_RUNTIME", str(fake))
    assert runtime.resolve_binary().source == "env"


def test_offline_without_archive_fails(cache: Path) -> None:
    with pytest.raises(RuntimeIntegrityError, match="offline"):
        runtime.install(offline=True)


@needs_archive
def test_install_from_archive_offline_and_idempotent(cache: Path) -> None:
    info = runtime.install(archive=ARCHIVE, offline=True)
    assert info.path.is_file() and info.source == "cache"
    assert stat.S_IMODE(info.path.stat().st_mode) == 0o755
    assert runtime.sha256_file(info.path) == runtime.binary_spec()[1]
    assert (info.path.parent / "LICENSE.neutralinojs").read_text().startswith("Neutralinojs core")
    meta = json.loads((info.path.parent / "runtime.json").read_text())
    assert meta["archive_sha256"] == runtime.LOCK["core"]["archive"]["sha256"]
    assert runtime.resolve_binary().path == info.path
    mtime = info.path.stat().st_mtime_ns
    assert runtime.install(offline=True).path == info.path  # cached: no archive needed
    assert info.path.stat().st_mtime_ns == mtime
    # a tampered cached binary is not trusted
    info.path.write_bytes(b"tampered")
    with pytest.raises(RuntimeIntegrityError):
        runtime.resolve_binary()


def test_archive_hash_mismatch_rejected(cache: Path, tmp_path: Path) -> None:
    bad = tmp_path / "neutralinojs-v6.11.0.zip"
    with zipfile.ZipFile(bad, "w") as z:
        z.writestr("neutralino-linux_x64", b"not the real binary")
    with pytest.raises(RuntimeIntegrityError, match="SHA-256 mismatch"):
        runtime.install(archive=bad, offline=True)
    assert not any(cache.rglob("neutralino-linux_x64"))


def _zip(entries: list[tuple[zipfile.ZipInfo | str, bytes]]) -> zipfile.ZipFile:
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as z:
        for info, data in entries:
            z.writestr(info, data)
    buf.seek(0)
    return zipfile.ZipFile(buf)


def _symlink_info(name: str) -> zipfile.ZipInfo:
    info = zipfile.ZipInfo(name)
    info.external_attr = (stat.S_IFLNK | 0o777) << 16
    return info


@pytest.mark.parametrize(
    "entries,match",
    [
        ([("../evil", b"x")], "unsafe path"),
        ([("/etc/passwd", b"x")], "unsafe path"),
        ([("C:\\\\x", b"x")], "unsafe path"),
        ([(_symlink_info("neutralino-linux_x64"), b"/etc/passwd")], "symlink"),
        ([("unexpected.sh", b"#!/bin/sh")], "unexpected member"),
        ([("dir/", b"")], "unexpected directory|unsafe"),
        ([("neutralino-linux_x64", b"\0" * (10 * 1024 * 1024))], "compression ratio"),
        ([("neutralino-linux_x64", b"a"), ("neutralino-linux_x64", b"b")], "duplicate"),
    ],
)
def test_malicious_archives_rejected(entries: list, match: str) -> None:
    with pytest.warns(UserWarning) if "duplicate" in match else _nullctx():
        z = _zip(entries)
    with pytest.raises(RuntimeIntegrityError, match=match):
        runtime.validate_archive(z, set(runtime.LOCK["core"]["binaries"]))


class _nullctx:
    def __enter__(self) -> None:
        return None

    def __exit__(self, *a: object) -> None:
        return None


@needs_archive
def test_real_archive_passes_validation() -> None:
    with zipfile.ZipFile(ARCHIVE) as z:
        runtime.validate_archive(z, set(runtime.LOCK["core"]["binaries"]))


def _install_worker(cache_dir: str, q: multiprocessing.Queue) -> None:  # type: ignore[type-arg]
    os.environ["NEUTRALINO_PYTHON_CACHE"] = cache_dir
    try:
        q.put(str(runtime.install(archive=ARCHIVE, offline=True).path))
    except Exception as e:  # pragma: no cover - reported to the parent
        q.put(f"ERROR {e!r}")


@needs_archive
def test_concurrent_installers_share_one_result(cache: Path) -> None:
    ctx = multiprocessing.get_context("spawn")
    q = ctx.Queue()
    procs = [ctx.Process(target=_install_worker, args=(str(cache), q)) for _ in range(4)]
    for p in procs:
        p.start()
    results = [q.get(timeout=120) for _ in procs]
    for p in procs:
        p.join(30)
    assert len(set(results)) == 1 and not results[0].startswith("ERROR"), results
    binary = Path(results[0])
    assert runtime.sha256_file(binary) == runtime.binary_spec()[1]
    leftovers = [p.name for p in binary.parent.iterdir() if p.name.startswith(".")]
    assert leftovers == []


# ------------------------------------------- mutation survivors (TOOLING-6)
FAKE_MEMBER = "neutralino-linux_x64"
FAKE_BINARY = b"\x7fELF fake runtime for tests\n" * 64


@pytest.fixture
def fake_lock(cache: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    """A self-contained lock + official-looking archive (no network, no real binary)."""
    import copy
    import hashlib

    archive = tmp_path / "fake-release.zip"
    with zipfile.ZipFile(archive, "w", zipfile.ZIP_DEFLATED) as z:
        z.writestr(FAKE_MEMBER, FAKE_BINARY)
    lock = copy.deepcopy(runtime.LOCK)
    lock["core"]["archive"]["sha256"] = hashlib.sha256(archive.read_bytes()).hexdigest()
    lock["core"]["archive"]["url"] = "https://example.invalid/fake-release.zip"
    lock["core"]["binaries"] = {FAKE_MEMBER: {"sha256": hashlib.sha256(FAKE_BINARY).hexdigest()}}
    monkeypatch.setattr(runtime, "LOCK", lock)
    return archive


def test_install_lock_serialises_installers(
    fake_lock: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """While one installer holds the cache lock, a second one waits and then reuses
    its result: exactly one extraction, never two at the same time."""
    import threading

    entered, release = threading.Event(), threading.Event()
    calls: list[str] = []
    real_validate = runtime.validate_archive

    def gated_validate(zf: zipfile.ZipFile, expected: set[str]) -> None:
        calls.append(threading.current_thread().name)
        if len(calls) == 1:
            entered.set()
            assert release.wait(20)
        real_validate(zf, expected)

    monkeypatch.setattr(runtime, "validate_archive", gated_validate)
    results: dict[str, object] = {}

    def install(name: str) -> None:
        try:
            results[name] = runtime.install(
                archive=fake_lock, offline=True, platform="linux-x86_64"
            )
        except BaseException as e:  # reported below
            results[name] = e

    first = threading.Thread(target=install, args=("first",), name="first")
    first.start()
    assert entered.wait(20)
    second = threading.Thread(target=install, args=("second",), name="second")
    second.start()
    second.join(1.0)  # the lock is polled every 0.1 s: plenty of time to get in
    assert calls == ["first"] and second.is_alive(), "second installer did not wait"
    release.set()
    first.join(20)
    second.join(20)
    assert calls == ["first"], calls  # the second found the finished install
    a, b = results["first"], results["second"]
    assert isinstance(a, runtime.RuntimeInfo) and isinstance(b, runtime.RuntimeInfo), results
    assert a.path == b.path and a.path.read_bytes() == FAKE_BINARY


class _FakeResponse:
    def __init__(self, url: str, chunks: list[bytes]) -> None:
        self._url, self._chunks = url, list(chunks)

    def __enter__(self) -> _FakeResponse:
        return self

    def __exit__(self, *a: object) -> None:
        return None

    def geturl(self) -> str:
        return self._url

    def read(self, n: int = -1) -> bytes:
        return self._chunks.pop(0) if self._chunks else b""


def test_download_is_https_only_and_size_capped(monkeypatch: pytest.MonkeyPatch) -> None:
    opened: list[str] = []
    responses: list[_FakeResponse] = []

    def fake_urlopen(req: object, timeout: float) -> _FakeResponse:
        opened.append(req.full_url)  # type: ignore[attr-defined]
        return responses.pop(0)

    monkeypatch.setattr(runtime.urllib.request, "urlopen", fake_urlopen)
    buf = io.BytesIO()
    with pytest.raises(RuntimeIntegrityError, match="https"):
        runtime._download("http://example.invalid/x.zip", buf, 1000, 5)
    assert opened == []  # refused before any request
    # an https URL redirected to plain http is refused too
    responses.append(_FakeResponse("http://example.invalid/x.zip", [b"x" * 10]))
    with pytest.raises(RuntimeIntegrityError, match="https"):
        runtime._download("https://example.invalid/x.zip", buf, 1000, 5)
    assert buf.getvalue() == b""
    # the body is capped while streaming
    responses.append(_FakeResponse("https://example.invalid/x.zip", [b"a" * 600, b"b" * 600]))
    with pytest.raises(RuntimeIntegrityError, match="size limit"):
        runtime._download("https://example.invalid/x.zip", buf, 1000, 5)
    assert len(buf.getvalue()) <= 1000
    # within the limit it is written as received
    buf = io.BytesIO()
    responses.append(_FakeResponse("https://example.invalid/x.zip", [b"a" * 600, b"b" * 400]))
    runtime._download("https://example.invalid/x.zip", buf, 1000, 5)
    assert buf.getvalue() == b"a" * 600 + b"b" * 400


def test_install_downloads_verifies_and_caps(
    fake_lock: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    body = fake_lock.read_bytes()

    def fake_urlopen(req: object, timeout: float) -> _FakeResponse:
        url = req.full_url  # type: ignore[attr-defined]
        return _FakeResponse(url, [body[i : i + 4096] for i in range(0, len(body), 4096)])

    monkeypatch.setattr(runtime.urllib.request, "urlopen", fake_urlopen)
    monkeypatch.setattr(runtime, "MAX_ARCHIVE_BYTES", len(body) - 1)
    with pytest.raises(RuntimeIntegrityError, match="size limit"):
        runtime.install(platform="linux-x86_64")
    monkeypatch.setattr(runtime, "MAX_ARCHIVE_BYTES", len(body))
    info = runtime.install(platform="linux-x86_64")
    assert info.path.read_bytes() == FAKE_BINARY
    leftovers = [p.name for p in info.path.parent.parent.rglob(".install-*")]
    assert leftovers == []
    runtime.LOCK["core"]["archive"]["url"] = "http://example.invalid/fake-release.zip"
    info.path.unlink()
    with pytest.raises(RuntimeIntegrityError, match="https"):
        runtime.install(platform="linux-x86_64")


def test_cached_binary_must_be_a_regular_file(
    fake_lock: Path, cache: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(runtime, "platform_key", lambda: "linux-x86_64")
    elsewhere = tmp_path / "planted"
    elsewhere.write_bytes(FAKE_BINARY)  # right bytes, but reached through a symlink
    elsewhere.chmod(0o755)
    target = runtime.install(archive=fake_lock, offline=True, platform="linux-x86_64").path
    target.unlink()
    target.symlink_to(elsewhere)
    with pytest.raises(RuntimeIntegrityError, match="not installed"):
        runtime.resolve_binary()
    target.unlink()
    target.write_bytes(FAKE_BINARY)
    target.chmod(0o755)  # a cache hit also needs the executable bit (A19)
    assert runtime.resolve_binary().path == target


def test_archive_size_bounds(monkeypatch: pytest.MonkeyPatch) -> None:
    import random

    rnd = random.Random(0)
    monkeypatch.setattr(runtime, "MAX_MEMBER_BYTES", 1000)
    big = _zip([("a", rnd.randbytes(1001))])  # incompressible: the ratio check stays quiet
    with pytest.raises(RuntimeIntegrityError, match="too large"):
        runtime.validate_archive(big, {"a"})
    names = [f"m{i}" for i in range(9)]
    many = _zip([(n, rnd.randbytes(1000)) for n in names])  # 9000 > 8 * 1000
    with pytest.raises(RuntimeIntegrityError, match="expands too much"):
        runtime.validate_archive(many, set(names))
    runtime.validate_archive(_zip([(n, rnd.randbytes(1000)) for n in names[:8]]), set(names))
