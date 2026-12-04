"""Runtime cache integrity and acquisition bounds (audit A19, A10 runtime part).

Everything here runs on a self-contained fake lock and release archive: no real
network, no real runtime binary.
"""

from __future__ import annotations

import copy
import hashlib
import json
import os
import shutil
import stat
import sys
import threading
import time
import urllib.request
import zipfile
from pathlib import Path
from typing import Any

import pytest

from neutralino import cli, runtime
from neutralino.errors import RuntimeIntegrityError
from tests.support.http import Route, loopback_server

MEMBER = "neutralino-linux_x64"
BINARY = b"\x7fELF fake runtime for tests\n" * 64
KEY = "linux-x86_64"
posix_only = pytest.mark.skipif(sys.platform == "win32", reason="POSIX modes and ownership")


@pytest.fixture
def cache(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    d = tmp_path / "cache"
    monkeypatch.setenv("NEUTRALINO_PYTHON_CACHE", str(d))
    monkeypatch.delenv("NEUTRALINO_RUNTIME", raising=False)
    monkeypatch.setattr(runtime, "platform_key", lambda: KEY)
    return d


def _make_archive(path: Path, data: bytes = BINARY) -> Path:
    with zipfile.ZipFile(path, "w", zipfile.ZIP_DEFLATED) as z:
        z.writestr(MEMBER, data)
    return path


@pytest.fixture
def fake_lock(cache: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    archive = _make_archive(tmp_path / "fake-release.zip")
    lock = copy.deepcopy(runtime.LOCK)
    lock["core"]["archive"]["sha256"] = hashlib.sha256(archive.read_bytes()).hexdigest()
    lock["core"]["archive"]["url"] = "https://example.invalid/fake-release.zip"
    lock["core"]["binaries"] = {MEMBER: {"sha256": hashlib.sha256(BINARY).hexdigest()}}
    monkeypatch.setattr(runtime, "LOCK", lock)
    return archive


def _install(archive: Path) -> runtime.RuntimeInfo:
    return runtime.install(archive=archive, offline=True, platform=KEY)


def _leaf() -> Path:
    return runtime.cache_dir(platform=KEY)


def _chain(cache: Path) -> list[Path]:
    leaf = _leaf()
    return [cache, leaf.parent.parent, leaf.parent, leaf]


def _assert_complete(info: runtime.RuntimeInfo) -> None:
    assert info.path.read_bytes() == BINARY
    assert os.access(info.path, os.X_OK)
    meta = json.loads((info.path.parent / "runtime.json").read_text())
    assert meta["sha256"] == hashlib.sha256(BINARY).hexdigest()
    assert (info.path.parent / "LICENSE.neutralinojs").read_text().startswith("Neutralinojs core")
    assert runtime.resolve_binary().path == info.path


# ------------------------------------------------ directory chain (A19)
@posix_only
def test_install_creates_a_private_chain(fake_lock: Path, cache: Path) -> None:
    old = os.umask(0o002)  # a umask that would leave group-writable directories
    try:
        _install(fake_lock)
    finally:
        os.umask(old)
    for d in _chain(cache):
        assert stat.S_IMODE(d.stat().st_mode) & 0o022 == 0, d


@posix_only
@pytest.mark.parametrize("level", range(4))
@pytest.mark.parametrize("mode", [0o775, 0o757])
def test_writable_cache_dir_is_refused(fake_lock: Path, cache: Path, level: int, mode: int) -> None:
    _install(fake_lock)
    d = _chain(cache)[level]
    d.chmod(mode)
    with pytest.raises(RuntimeIntegrityError, match="writable") as e:
        runtime.resolve_binary()
    assert "chmod go-w" in str(e.value) and str(d) in str(e.value)
    with pytest.raises(RuntimeIntegrityError, match="writable"):
        _install(fake_lock)
    assert stat.S_IMODE(d.stat().st_mode) == mode  # never chmod-ed behind the user's back
    d.chmod(0o700)
    assert runtime.resolve_binary().source == "cache"


@posix_only
def test_writable_chain_refusal_names_every_directory(fake_lock: Path, cache: Path) -> None:
    """An older SDK under umask 002 left the whole chain 0775: one command fixes it."""
    _install(fake_lock)
    for d in _chain(cache):
        d.chmod(0o775)
    with pytest.raises(RuntimeIntegrityError) as e:
        runtime.resolve_binary()
    fix = str(e.value).split("`")[1]
    assert fix == "chmod go-w " + " ".join(str(d) for d in _chain(cache))


@posix_only
def test_cache_dir_owned_by_someone_else_is_refused(
    fake_lock: Path, cache: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _install(fake_lock)
    real = os.getuid()
    monkeypatch.setattr(os, "getuid", lambda: real + 1)
    with pytest.raises(RuntimeIntegrityError, match="not owned by the current user"):
        runtime.resolve_binary()


@posix_only
def test_symlinked_cache_dir_is_refused(fake_lock: Path, cache: Path, tmp_path: Path) -> None:
    _install(fake_lock)
    leaf = _leaf()
    elsewhere = tmp_path / "planted"
    shutil.copytree(leaf, elsewhere, symlinks=True)
    shutil.rmtree(leaf)
    leaf.symlink_to(elsewhere, target_is_directory=True)
    with pytest.raises(RuntimeIntegrityError, match="symlink"):
        runtime.resolve_binary()
    with pytest.raises(RuntimeIntegrityError, match="symlink"):
        _install(fake_lock)


@posix_only
def test_world_writable_parent_without_sticky_bit_is_refused(
    fake_lock: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    shared = tmp_path / "shared"
    shared.mkdir()
    shared.chmod(0o777)
    monkeypatch.setenv("NEUTRALINO_PYTHON_CACHE", str(shared / "cache"))
    with pytest.raises(RuntimeIntegrityError, match="writable"):
        _install(fake_lock)
    shared.chmod(0o1777)  # sticky, like /tmp: others cannot rename our directory
    _assert_complete(_install(fake_lock))


# --------------------------------------------------- binary checks (A19)
@posix_only
def test_missing_executable_bit_is_not_installed(fake_lock: Path) -> None:
    info = _install(fake_lock)
    info.path.chmod(0o644)
    with pytest.raises(RuntimeIntegrityError, match="not installed"):
        runtime.resolve_binary()
    _assert_complete(_install(fake_lock))  # install repairs it


def test_wrong_cached_bytes_are_not_installed(fake_lock: Path) -> None:
    info = _install(fake_lock)
    tmp = info.path.with_name("swap")
    tmp.write_bytes(b"\x7fELF something else")
    tmp.chmod(0o755)
    tmp.replace(info.path)
    with pytest.raises(RuntimeIntegrityError, match="not installed"):
        runtime.resolve_binary()
    _assert_complete(_install(fake_lock))


def test_invalid_binary_in_matching_archive_is_never_published(
    fake_lock: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    bad = _make_archive(tmp_path / "bad.zip", b"\x7fELF not the reviewed build")
    runtime.LOCK["core"]["archive"]["sha256"] = hashlib.sha256(bad.read_bytes()).hexdigest()
    with pytest.raises(RuntimeIntegrityError, match="does not match the lock"):
        _install(bad)
    leaf = _leaf()
    assert not leaf.exists() or sorted(p.name for p in leaf.iterdir()) == []


# ---------------------------------------------------- sidecars (A19)
def _corrupt_json(d: Path) -> None:
    (d / "runtime.json").write_text("{not json")


def _wrong_hash_json(d: Path) -> None:
    meta = json.loads((d / "runtime.json").read_text())
    meta["sha256"] = "0" * 64
    (d / "runtime.json").write_text(json.dumps(meta))


def _missing(name: str) -> Any:
    return lambda d: (d / name).unlink()


def _altered_license(d: Path) -> None:
    (d / "LICENSE.neutralinojs").write_text("anything goes\n")


def _symlinked(name: str) -> Any:
    def go(d: Path) -> None:
        real = d.parent / f"real-{name}"
        shutil.copyfile(d / name, real)  # the right bytes, reached through a link
        (d / name).unlink()
        (d / name).symlink_to(real)

    return go


@pytest.mark.parametrize(
    "damage",
    [
        _corrupt_json,
        _wrong_hash_json,
        _missing("runtime.json"),
        _missing("LICENSE.neutralinojs"),
        _altered_license,
        pytest.param(_symlinked("runtime.json"), marks=posix_only),
        pytest.param(_symlinked("LICENSE.neutralinojs"), marks=posix_only),
    ],
    ids=[
        "corrupt-json",
        "json-wrong-hash",
        "json-missing",
        "license-missing",
        "license-altered",
        "json-symlink",
        "license-symlink",
    ],
)
def test_damaged_sidecars_mean_not_installed(fake_lock: Path, damage: Any) -> None:
    info = _install(fake_lock)
    damage(info.path.parent)
    with pytest.raises(RuntimeIntegrityError, match="not installed"):
        runtime.resolve_binary()
    _assert_complete(_install(fake_lock))
    for name in ("runtime.json", "LICENSE.neutralinojs", MEMBER):
        assert stat.S_ISREG((info.path.parent / name).lstat().st_mode)


def test_interrupted_publish_is_not_installed(
    fake_lock: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A crash after the binary landed but before the sidecars never yields a
    fast cache hit on an incomplete set."""
    real_replace = os.replace

    def crash_after_binary(src: Any, dst: Any) -> None:
        if Path(dst).name != MEMBER:
            raise OSError("simulated crash")
        real_replace(src, dst)

    monkeypatch.setattr(runtime.os, "replace", crash_after_binary)
    with pytest.raises(OSError, match="simulated crash"):
        _install(fake_lock)
    monkeypatch.setattr(runtime.os, "replace", real_replace)
    assert (_leaf() / MEMBER).exists()
    with pytest.raises(RuntimeIntegrityError, match="not installed"):
        runtime.resolve_binary()
    _assert_complete(_install(fake_lock))


@posix_only
def test_symlinked_lock_file_is_refused(fake_lock: Path, cache: Path, tmp_path: Path) -> None:
    victim = tmp_path / "victim"
    lock = _leaf().parent / f".{KEY}.lock"
    lock.parent.mkdir(parents=True, mode=0o700)
    for d in _chain(cache)[:3]:
        d.chmod(0o700)
    lock.symlink_to(victim)
    with pytest.raises(RuntimeIntegrityError, match="lock"):
        _install(fake_lock)
    assert not victim.exists()


@posix_only
def test_predictable_temp_path_is_not_used(fake_lock: Path, cache: Path, tmp_path: Path) -> None:
    """A link planted at the old fixed temp name must not be written through."""
    victim = tmp_path / "victim"
    victim.write_bytes(b"precious")
    leaf = _leaf()
    leaf.mkdir(parents=True, mode=0o700)
    for d in _chain(cache):
        d.chmod(0o700)
    (leaf / f".{MEMBER}.tmp-{os.getpid()}").symlink_to(victim)
    _assert_complete(_install(fake_lock))
    assert victim.read_bytes() == b"precious"
    assert not (leaf / MEMBER).is_symlink()


# ------------------------------------------------ local archive bound (A10)
def test_oversized_local_archive_is_rejected_before_copy(
    fake_lock: Path, cache: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    size = fake_lock.stat().st_size
    monkeypatch.setattr(runtime, "MAX_ARCHIVE_BYTES", size - 1)
    with pytest.raises(RuntimeIntegrityError, match="size limit"):
        _install(fake_lock)
    assert not any(p.is_file() for p in cache.rglob("*") if not p.name.endswith(".lock"))
    monkeypatch.setattr(runtime, "MAX_ARCHIVE_BYTES", size)
    _assert_complete(_install(fake_lock))


@posix_only
def test_local_archive_must_be_a_regular_file(fake_lock: Path, tmp_path: Path) -> None:
    fifo = tmp_path / "fifo.zip"
    os.mkfifo(fifo)
    with pytest.raises(RuntimeIntegrityError, match="regular file"):
        _install(fifo)  # would block forever if it were opened for a blocking read
    with pytest.raises(RuntimeIntegrityError, match="regular file"):
        _install(tmp_path)


# ------------------------------------------------- download deadline (A10)
class _HttpsAlias:
    """A real loopback response that reports an https URL (the SDK refuses http)."""

    def __init__(self, resp: Any) -> None:
        self._resp = resp

    def __enter__(self) -> _HttpsAlias:
        return self

    def __exit__(self, *a: object) -> None:
        self._resp.close()

    def geturl(self) -> str:
        return "https://example.invalid/fake-release.zip"

    def __getattr__(self, name: str) -> Any:
        return getattr(self._resp, name)


def _serve(monkeypatch: pytest.MonkeyPatch, url: str) -> list[float]:
    real_urlopen = urllib.request.urlopen
    timeouts: list[float] = []

    def fake_urlopen(req: Any, timeout: float) -> _HttpsAlias:
        timeouts.append(timeout)
        return _HttpsAlias(real_urlopen(url, timeout=timeout))

    monkeypatch.setattr(runtime.urllib.request, "urlopen", fake_urlopen)
    return timeouts


def test_slow_trickle_hits_the_total_deadline(
    fake_lock: Path, cache: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    body = fake_lock.read_bytes()
    # every read completes quickly, but the whole body would take ~len(body) * 30 ms
    route = Route(body=body, chunk_size=1, chunk_delay=0.03)
    with loopback_server({"/rt.zip": route}) as srv:
        timeouts = _serve(monkeypatch, srv.url("/rt.zip"))
        start = time.monotonic()
        with pytest.raises(RuntimeIntegrityError, match="deadline"):
            runtime.install(platform=KEY, timeout=1.0)
        elapsed = time.monotonic() - start
    assert elapsed < 3.0, elapsed
    assert timeouts and max(timeouts) <= 1.0
    assert not (_leaf() / MEMBER).exists()
    assert [p for p in cache.rglob(".install-*")] == []


def test_stalled_transfer_hits_the_read_timeout(
    fake_lock: Path, cache: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    body = fake_lock.read_bytes()
    route = Route(body=body, chunk_size=len(body) // 2, chunk_delay=5.0)
    with loopback_server({"/rt.zip": route}) as srv:
        _serve(monkeypatch, srv.url("/rt.zip"))
        start = time.monotonic()
        with pytest.raises(RuntimeIntegrityError, match=r"timed out|deadline"):
            runtime.install(platform=KEY, timeout=30.0, read_timeout=0.5)
        assert time.monotonic() - start < 3.0


def test_download_streams_hashes_and_installs(
    fake_lock: Path, cache: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    body = fake_lock.read_bytes()
    with loopback_server({"/rt.zip": Route(body=body, chunk_size=1024)}) as srv:
        _serve(monkeypatch, srv.url("/rt.zip"))
        _assert_complete(runtime.install(platform=KEY, timeout=10.0))


# ------------------------------------------------------ concurrency (A19)
def test_concurrent_installers_and_readers_see_one_complete_install(fake_lock: Path) -> None:
    results: list[object] = []
    bad_reads: list[str] = []
    stop = threading.Event()

    def installer() -> None:
        try:
            results.append(_install(fake_lock))
        except BaseException as e:  # reported below
            results.append(e)

    def reader() -> None:
        while not stop.is_set():
            try:
                info = runtime.resolve_binary()
            except RuntimeIntegrityError:
                continue
            d = info.path.parent
            try:
                ok = (
                    info.path.read_bytes() == BINARY
                    and json.loads((d / "runtime.json").read_text())["binary"] == MEMBER
                    and (d / "LICENSE.neutralinojs").stat().st_size > 0
                )
            except (OSError, ValueError) as e:
                ok, _ = False, e
            if not ok:
                bad_reads.append(str(d))

    readers = [threading.Thread(target=reader) for _ in range(2)]
    for t in readers:
        t.start()
    installers = [threading.Thread(target=installer) for _ in range(6)]
    for t in installers:
        t.start()
    for t in installers:
        t.join(60)
    stop.set()
    for t in readers:
        t.join(10)
    assert all(isinstance(r, runtime.RuntimeInfo) for r in results), results
    assert len({r.path for r in results}) == 1  # type: ignore[union-attr]
    assert bad_reads == []
    leaf = _leaf()
    assert sorted(p.name for p in leaf.iterdir()) == sorted(
        ["LICENSE.neutralinojs", "runtime.json", MEMBER]
    )
    assert [p.name for p in leaf.parent.iterdir() if p.name.startswith(".install-")] == []


# ------------------------------------------- explicit override honesty (A19)
def test_explicit_override_reports_its_real_hash(fake_lock: Path, tmp_path: Path) -> None:
    other = tmp_path / "custom-runtime"
    other.write_bytes(b"\x7fELF my own build")
    other.chmod(0o755)
    info = runtime.resolve_binary(other)  # still allowed: the caller vouches for it
    assert info.source == "explicit"
    assert info.sha256 == hashlib.sha256(other.read_bytes()).hexdigest()
    assert info.pinned is False
    same = tmp_path / "pinned-copy"
    same.write_bytes(BINARY)
    same.chmod(0o755)
    assert runtime.resolve_binary(same).pinned is True
    assert _install(fake_lock).pinned is True
    assert runtime.resolve_binary().pinned is True


def test_cli_runtime_path_flags_an_unpinned_override(
    fake_lock: Path,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    other = tmp_path / "custom-runtime"
    other.write_bytes(b"\x7fELF my own build")
    other.chmod(0o755)
    monkeypatch.setenv("NEUTRALINO_RUNTIME", str(other))
    assert cli.main(["runtime", "path"]) == cli.EXIT_OK
    out = capsys.readouterr()
    assert out.out.strip() == str(other.resolve())  # stdout stays machine-readable
    digest = hashlib.sha256(other.read_bytes()).hexdigest()
    assert digest in out.err and "not the pinned" in out.err


# ------------------------------------------ re-verify after staging (A19)
def test_verify_binary_rechecks_a_staged_copy(fake_lock: Path, tmp_path: Path) -> None:
    info = _install(fake_lock)
    staged = tmp_path / "stage" / MEMBER
    staged.parent.mkdir()
    shutil.copy2(info.path, staged)
    runtime.verify_binary(staged, info.sha256)
    staged.write_bytes(b"\x7fELF swapped during the copy")
    with pytest.raises(RuntimeIntegrityError, match="SHA-256"):
        runtime.verify_binary(staged, info.sha256)
    staged.unlink()
    with pytest.raises(RuntimeIntegrityError):
        runtime.verify_binary(staged, info.sha256)
    if sys.platform != "win32":
        staged.symlink_to(info.path)
        with pytest.raises(RuntimeIntegrityError, match="regular file"):
            runtime.verify_binary(staged, info.sha256)
        staged.unlink()
        shutil.copyfile(info.path, staged)  # no executable bit
        with pytest.raises(RuntimeIntegrityError, match="executable"):
            runtime.verify_binary(staged, info.sha256)
