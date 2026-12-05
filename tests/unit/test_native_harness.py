"""The native test harness picks the pinned runtime binary of the host platform
(F00 finding: it hard-coded the Linux binary, so a Windows run with
``.upstream`` present started the wrong executable)."""

from __future__ import annotations

from pathlib import Path

import pytest

from neutralino import runtime
from tests.support import native


@pytest.mark.parametrize(
    ("key", "member"),
    [
        ("linux-x86_64", "neutralino-linux_x64"),
        ("windows-amd64", "neutralino-win_x64.exe"),
    ],
)
def test_binary_member_follows_the_host_platform(
    monkeypatch: pytest.MonkeyPatch, key: str, member: str
) -> None:
    monkeypatch.setattr(runtime, "platform_key", lambda: key)
    assert native.binary_member() == member


def test_binary_path_looks_for_the_host_member(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    monkeypatch.delenv("NEUTRALINO_TEST_BINARY", raising=False)
    monkeypatch.setattr(runtime, "platform_key", lambda: "windows-amd64")
    monkeypatch.setattr(native, "REPO", tmp_path)
    # The Linux binary alone must not be picked on Windows.
    linux = tmp_path / ".upstream" / "core-bin" / "neutralino-linux_x64"
    linux.parent.mkdir(parents=True)
    linux.write_bytes(b"not the windows binary")
    assert native.binary_path() is None
