"""Safe archive extraction: traversal, links, devices, duplicates, bombs (P07.05)."""

from __future__ import annotations

import io
import os
import stat
import sys
import tarfile
import zipfile
from pathlib import Path

import pytest

from neutralino.updates import ArchiveLimits, UnsafeArchiveError, extract_archive
from tests.unit.updates.conftest import make_tar, make_zip


def put(tmp_path: Path, data: bytes, name: str = "a.tar.gz") -> Path:
    p = tmp_path / name
    p.write_bytes(data)
    return p


@pytest.mark.skipif(
    sys.platform == "win32", reason="POSIX permission bits; Windows files have none"
)
def test_tar_extracts_with_safe_modes(tmp_path: Path) -> None:
    arc = put(tmp_path, make_tar({"./": None, "boot.py": b"x", "app/": None, "app/data.txt": b"y"}))
    n = extract_archive(arc, tmp_path / "out")
    assert n == 2
    assert (tmp_path / "out" / "app" / "data.txt").read_bytes() == b"y"
    assert stat.S_IMODE((tmp_path / "out" / "boot.py").stat().st_mode) == 0o755
    assert stat.S_IMODE((tmp_path / "out" / "app" / "data.txt").stat().st_mode) == 0o644


def test_zip_extracts(tmp_path: Path) -> None:
    arc = put(tmp_path, make_zip({"boot.py": b"x", "app/a.txt": b"y"}), "a.zip")
    assert extract_archive(arc, tmp_path / "out") == 2
    assert (tmp_path / "out" / "app" / "a.txt").read_bytes() == b"y"


@pytest.mark.parametrize(
    "name", ["/etc/passwd", "../evil", "app/../../evil", "a\\b", "C:/x", "a/\x01b"]
)
@pytest.mark.parametrize("kind", ["tar", "zip"])
def test_escaping_names_refused(tmp_path: Path, name: str, kind: str) -> None:
    data = make_tar({name: b"x"}) if kind == "tar" else make_zip({name: b"x"})
    arc = put(tmp_path, data, "a.zip" if kind == "zip" else "a.tar.gz")
    with pytest.raises(UnsafeArchiveError):
        extract_archive(arc, tmp_path / "out")
    assert not (tmp_path / "out").exists()
    assert not (tmp_path / "evil").exists() and not (tmp_path.parent / "evil").exists()


def test_symlink_and_hardlink_refused(tmp_path: Path) -> None:
    arc = put(tmp_path, make_tar({"a": b"x"}, links={"link": "/etc/passwd"}))
    with pytest.raises(UnsafeArchiveError, match="link"):
        extract_archive(arc, tmp_path / "out")
    buf = io.BytesIO()
    with tarfile.open(fileobj=buf, mode="w:gz") as tar:
        info = tarfile.TarInfo("hard")
        info.type = tarfile.LNKTYPE
        info.linkname = "a"
        tar.addfile(info)
    with pytest.raises(UnsafeArchiveError, match="link"):
        extract_archive(put(tmp_path, buf.getvalue(), "h.tar.gz"), tmp_path / "out2")


def test_zip_symlink_refused(tmp_path: Path) -> None:
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as zf:
        info = zipfile.ZipInfo("link")
        info.external_attr = (stat.S_IFLNK | 0o777) << 16
        zf.writestr(info, "/etc/passwd")
    with pytest.raises(UnsafeArchiveError, match="link"):
        extract_archive(put(tmp_path, buf.getvalue(), "a.zip"), tmp_path / "out")


@pytest.mark.parametrize("kind", [tarfile.CHRTYPE, tarfile.BLKTYPE, tarfile.FIFOTYPE])
def test_devices_and_fifos_refused(tmp_path: Path, kind: bytes) -> None:
    buf = io.BytesIO()
    with tarfile.open(fileobj=buf, mode="w:gz") as tar:
        info = tarfile.TarInfo("dev")
        info.type = kind
        tar.addfile(info)
    with pytest.raises(UnsafeArchiveError, match="special"):
        extract_archive(put(tmp_path, buf.getvalue()), tmp_path / "out")


def test_duplicates_refused(tmp_path: Path) -> None:
    buf = io.BytesIO()
    with tarfile.open(fileobj=buf, mode="w:gz") as tar:
        for data in (b"first", b"second"):
            info = tarfile.TarInfo("boot.py")
            info.size = len(data)
            tar.addfile(info, io.BytesIO(data))
    with pytest.raises(UnsafeArchiveError, match="duplicate"):
        extract_archive(put(tmp_path, buf.getvalue()), tmp_path / "out")
    with pytest.raises(UnsafeArchiveError, match="duplicate"):  # differ only in case
        extract_archive(put(tmp_path, make_tar({"Boot.py": b"a", "boot.py": b"b"}), "c.tar.gz"),
                        tmp_path / "out2")  # fmt: skip


def test_file_used_as_directory_refused(tmp_path: Path) -> None:
    arc = put(tmp_path, make_tar({"app": b"file", "app/x": b"y"}))
    with pytest.raises(UnsafeArchiveError, match="below a file"):
        extract_archive(arc, tmp_path / "out")


def test_size_and_count_limits(tmp_path: Path) -> None:
    arc = put(tmp_path, make_tar({f"f{i}": b"x" * 100 for i in range(10)}))
    with pytest.raises(UnsafeArchiveError, match="more than 5 members"):
        extract_archive(arc, tmp_path / "o1", limits=ArchiveLimits(max_members=5))
    with pytest.raises(UnsafeArchiveError, match="expands to more than"):
        extract_archive(arc, tmp_path / "o2", limits=ArchiveLimits(max_total_bytes=500))
    with pytest.raises(UnsafeArchiveError, match="too large"):
        extract_archive(arc, tmp_path / "o3", limits=ArchiveLimits(max_member_bytes=50))


@pytest.mark.parametrize("kind", ["tar", "zip"])
def test_compression_bomb_refused(tmp_path: Path, kind: str) -> None:
    payload = {"bomb.bin": b"\0" * (8 << 20)}
    data = make_tar(payload) if kind == "tar" else make_zip(payload)
    arc = put(tmp_path, data, "b.zip" if kind == "zip" else "b.tar.gz")
    with pytest.raises(UnsafeArchiveError, match="compression ratio"):
        extract_archive(arc, tmp_path / "out")


def test_lying_header_size_refused(tmp_path: Path) -> None:
    # A zip whose central directory claims a smaller size than the data has.
    data = bytearray(make_zip({"a.txt": b"0123456789" * 10}))
    stored = data.rfind(b"PK\x01\x02")
    # uncompressed size field of the central directory entry (offset 24)
    data[stored + 24 : stored + 28] = (5).to_bytes(4, "little")
    with pytest.raises(UnsafeArchiveError):
        extract_archive(put(tmp_path, bytes(data), "l.zip"), tmp_path / "out")
    assert not (tmp_path / "out").exists()


def test_corrupt_and_existing_target(tmp_path: Path) -> None:
    with pytest.raises(UnsafeArchiveError, match=r"not a \.tar\.gz or \.zip"):
        extract_archive(put(tmp_path, b"garbage"), tmp_path / "out")
    good = put(tmp_path, make_tar({"a": b"x"}), "g.tar.gz")
    (tmp_path / "exists").mkdir()
    with pytest.raises(UnsafeArchiveError, match="already exists"):
        extract_archive(good, tmp_path / "exists")
    truncated = put(tmp_path, make_tar({"a": os.urandom(200_000)})[:5000], "t.tar.gz")
    with pytest.raises(UnsafeArchiveError):
        extract_archive(truncated, tmp_path / "out3")
    assert not (tmp_path / "out3").exists()
