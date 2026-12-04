"""Config merge rules for SDK-launched runtimes (ADR-004)."""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from neutralino import config as cfgmod
from neutralino.errors import ValidationError


def test_preserves_unknown_keys_and_user_values() -> None:
    base = {
        "applicationId": "org.me.app",
        "port": 1234,
        "futureKey": {"x": [1]},
        "modes": {"window": {"title": "Mine", "customOpt": True, "enableNativeAPI": False}},
        "nativeAllowList": ["app.*", "extensions.*", "computer.*"],
    }
    before = json.dumps(base, sort_keys=True)
    out = cfgmod.build_instance_config(
        base, extension_id="org.sdk.x", resources_mount="/app/", window={"width": 640}
    )
    assert json.dumps(base, sort_keys=True) == before  # input untouched
    assert out["futureKey"] == {"x": [1]} and out["port"] == 1234
    assert out["modes"]["window"]["customOpt"] is True and out["modes"]["window"]["title"] == "Mine"
    assert out["modes"]["window"]["width"] == 640
    for k in ("enableServer", "enableNativeAPI", "enableExtensions", "exportAuthInfo"):
        assert out[k] is True and out["modes"]["window"][k] is True
    assert out["extensions"] == [{"id": "org.sdk.x"}]
    assert out["documentRoot"] == "/app/" and out["cli"]["resourcesPath"] == "/app/"
    assert out["storageLocation"] == "system" and out["tokenSecurity"] == "one-time"
    assert cfgmod.check_permissions(out, "window") == []


def test_defaults_when_empty_and_existing_extensions_kept() -> None:
    out = cfgmod.build_instance_config(
        {"extensions": [{"id": "user.ext", "command": "x"}, {"id": "org.sdk.x"}]},
        extension_id="org.sdk.x",
        resources_mount=None,
        mode="cloud",
    )
    assert out["port"] == 0 and out["defaultMode"] == "cloud"
    assert out["extensions"] == [{"id": "user.ext", "command": "x"}, {"id": "org.sdk.x"}]
    assert out["logging"]["writeToLogFile"] is False


@pytest.mark.parametrize(
    "cfg,blocked",
    [
        ({"nativeAllowList": ["computer.*"]}, ["extensions.getStats", "app.broadcast"]),
        ({"nativeBlockList": ["app.broadcast"]}, ["app.broadcast"]),
        ({"nativeAllowList": ["extensions.getStats", "app.*"]}, []),
        ({"modes": {"window": {"nativeBlockList": ["extensions.*"]}}}, ["extensions.getStats"]),
    ],
)
def test_required_methods_check(cfg: dict, blocked: list[str]) -> None:
    if blocked:  # refused while building (independent audit A02: effective config)
        with pytest.raises(ValidationError, match="blocks native methods"):
            cfgmod.build_instance_config(cfg, extension_id="a.b", resources_mount=None)
        return
    out = cfgmod.build_instance_config(cfg, extension_id="a.b", resources_mount=None)
    assert cfgmod.check_permissions(out, out["defaultMode"]) == blocked


@pytest.mark.parametrize(
    "bad",
    [
        {"port": "80"},
        {"enableNativeAPI": "yes"},
        {"defaultMode": "tv"},
        {"modes": {"window": 3}},
        {"applicationId": "bad id!"},
        {"port": True},
    ],
)
def test_rejects_wrong_types(bad: dict) -> None:
    with pytest.raises(ValidationError):
        cfgmod.build_instance_config(bad, extension_id="a.b", resources_mount=None)


def test_load_config_strict(tmp_path: Path) -> None:
    p = tmp_path / "neutralino.config.json"
    p.write_text('{"a": 1}')
    assert cfgmod.load_config(p) == {"a": 1}
    p.write_text("[1]")
    with pytest.raises(ValidationError):
        cfgmod.load_config(p)
    p.write_text("{bad")
    with pytest.raises(ValidationError):
        cfgmod.load_config(p)
