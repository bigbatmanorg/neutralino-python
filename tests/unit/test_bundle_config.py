"""Independent audit A03: the config inside resources.neu is checked before launch.

The fixtures in tests/fixtures/bundles are genuine archives packed by the
pinned official neu (@neutralinojs/neu@11.8.0, see the README there); each
has the config it was packed from next to it.
"""

from __future__ import annotations

import json
import shutil
import struct
from pathlib import Path
from typing import Any

import pytest

from neutralino import AsyncApplication, StartupError
from neutralino import config as cfgmod
from neutralino.bundle import read_bundle_config, read_bundle_file
from neutralino.errors import ValidationError
from neutralino.runtime import RuntimeInfo, platform_key

FIX = Path(__file__).parents[1] / "fixtures" / "bundles"
EXT = cfgmod.BUNDLE_EXTENSION_ID


def packed_config(name: str) -> dict[str, Any]:
    return json.loads((FIX / f"{name}.config.json").read_text())


@pytest.mark.parametrize("name", ["sdk", "foreign", "unsafe-token", "remote-url"])
def test_reads_exactly_the_packed_config(name: str) -> None:
    assert read_bundle_config(FIX / f"{name}.neu") == packed_config(name)


def test_reads_other_files_like_the_runtime() -> None:
    assert read_bundle_file(FIX / "sdk.neu", "/resources//data/a.txt", max_bytes=100) == (
        b"fixture\n"
    )
    with pytest.raises(ValidationError, match="does not contain"):
        read_bundle_file(FIX / "sdk.neu", "/missing.txt", max_bytes=100)
    with pytest.raises(ValidationError, match="larger"):
        read_bundle_file(FIX / "sdk.neu", "/resources/data/a.txt", max_bytes=3)


def test_sdk_bundle_passes() -> None:
    cfgmod.check_bundle_config(read_bundle_config(FIX / "sdk.neu"), EXT)


@pytest.mark.parametrize(
    "name,match",
    [
        ("foreign", "SDK backend"),
        ("unsafe-token", "tokenSecurity"),
        ("remote-url", "url"),
    ],
)
def test_unsafe_or_foreign_bundles_are_refused(name: str, match: str) -> None:
    with pytest.raises(ValidationError, match=match):
        cfgmod.check_bundle_config(read_bundle_config(FIX / f"{name}.neu"), EXT)


def test_remote_url_bundle_needs_the_explicit_opt_in() -> None:
    cfg = read_bundle_config(FIX / "remote-url.neu")
    cfgmod.check_bundle_config(cfg, EXT, allow_remote_url=True)


def _tamper(tmp_path: Path, edit: Any) -> Path:
    p = tmp_path / "x.neu"
    data = bytearray((FIX / "sdk.neu").read_bytes())
    edit(data)
    p.write_bytes(bytes(data))
    return p


def test_tampered_config_fails_its_integrity_hash(tmp_path: Path) -> None:
    def flip(data: bytearray) -> None:
        size = struct.unpack_from("<I", data, 4)[0] - 8
        start = 16 + size  # neutralino.config.json is packed first (offset 0)
        i = data.index(b'"one-time"', start)
        data[i + 1 : i + 9] = b"none-tim"

    with pytest.raises(ValidationError, match="integrity"):
        read_bundle_config(_tamper(tmp_path, flip))


@pytest.mark.parametrize(
    "edit",
    [
        lambda d: d.__delitem__(slice(20, None)),  # truncated header
        lambda d: struct.pack_into("<I", d, 4, 2**31),  # absurd header size
        lambda d: struct.pack_into("<I", d, 0, 7),  # not an asar pickle
        lambda d: d.__delitem__(slice(struct.unpack_from("<I", d, 4)[0] + 8 + 10, None)),
    ],
)
def test_malformed_bundles_are_refused(tmp_path: Path, edit: Any) -> None:
    with pytest.raises(ValidationError):
        read_bundle_config(_tamper(tmp_path, edit))


def test_not_a_bundle(tmp_path: Path) -> None:
    p = tmp_path / "x.neu"
    p.write_bytes(b"PK\x03\x04 a zip file")
    with pytest.raises(ValidationError, match=r"not a resources\.neu"):
        read_bundle_config(p)


@pytest.fixture
def fake_runtime(tmp_path: Path) -> RuntimeInfo:
    exe = tmp_path / "runtime"
    exe.write_text("#!/bin/sh\nexit 3\n")
    exe.chmod(0o755)
    return RuntimeInfo(exe, "6.11.0", platform_key(), "0" * 64, "explicit")


@pytest.mark.parametrize("name", ["foreign", "unsafe-token", "remote-url"])
async def test_application_refuses_unsafe_bundle_before_launch(
    tmp_path: Path, fake_runtime: RuntimeInfo, name: str
) -> None:
    bundle = tmp_path / "app.neu"
    shutil.copy(FIX / f"{name}.neu", bundle)
    app = AsyncApplication(bundle, runtime=fake_runtime)
    with pytest.raises(StartupError, match="neutralino build --bundle"):
        await app.start()
    assert app.process is None  # nothing was launched


def test_bundle_args_carry_window_options_and_check_the_url(
    tmp_path: Path, fake_runtime: RuntimeInfo
) -> None:
    app = AsyncApplication(FIX / "sdk.neu", runtime=fake_runtime, mode="window")
    args = app.bundle_args(
        url="/settings.html", window={"title": "T i", "width": 800, "fullScreen": False}
    )
    assert args == [
        "--mode=window",
        "--url=/settings.html",
        "--window-title=T i",
        "--window-width=800",
        "--window-full-screen=false",
    ]
    with pytest.raises(ValidationError, match="url"):
        app.bundle_args(url="https://example.test", window={})
    with pytest.raises(ValidationError, match="command-line"):
        app.bundle_args(url=None, window={"webviewArgs": "x"})


async def test_bundle_must_allow_the_declared_routes(fake_runtime: RuntimeInfo) -> None:
    # sdk.neu packs only the SDK minimum: a route the app declares is missing.
    app = AsyncApplication(FIX / "sdk.neu", runtime=fake_runtime, native_allow_list=["os.*"])
    with pytest.raises(ValidationError, match=r"os\.\*"):
        await app.start()
    assert app.process is None


def test_routes_not_allowed() -> None:
    cfg = {"nativeAllowList": ["computer.getArch", "app.*"]}
    assert cfgmod.routes_not_allowed(cfg, "window", ["computer.getArch", "app.exit"]) == []
    assert cfgmod.routes_not_allowed(cfg, "window", ["computer.*", "os.execCommand"]) == [
        "computer.*",
        "os.execCommand",
    ]
    assert cfgmod.routes_not_allowed(cfg, "window", "*") == ["*"]
    assert cfgmod.routes_not_allowed({}, "window", "*") == []
    blocked = {"nativeBlockList": ["os.execCommand"]}
    assert cfgmod.routes_not_allowed(blocked, "window", ["os.*", "os.getEnv"]) == ["os.*"]
