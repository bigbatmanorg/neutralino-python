"""Independent audit A02, A04, A17, A21: the effective instance config.

The SDK applies every override first and validates the *effective* settings
(upstream ``settings::getOptionForCurrentMode``: a mode-level value wins over
the top-level one unless it is null) for every mode.
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import pytest

from neutralino import config as cfgmod
from neutralino.errors import ValidationError

EXT = "org.sdk.test"


def build(base: dict[str, Any] | None = None, **kw: Any) -> dict[str, Any]:
    kw.setdefault("extension_id", EXT)
    kw.setdefault("resources_mount", None)
    return cfgmod.build_instance_config(base, **kw)


# ------------------------------------------------------------------- A02
@pytest.mark.parametrize(
    "window",
    [
        {"tokenSecurity": "none"},
        {"exportAuthInfo": False},
        {"dataLocation": "system"},
        {"storageLocation": "app"},
        {"enableNativeAPI": False},
        {"nativeAllowList": ["os.*"]},
        {"nativeBlockList": []},
        {"commandAllowList": ["sh"]},
        {"extensions": []},
        {"globalVariables": {"X": 1}},
        {"url": "https://example.test"},
        {"port": 80},
        {"documentRoot": "/"},
        {"filesystemScopes": {}},
        {"serverHeaders": {}},
    ],
)
def test_window_options_cannot_carry_non_window_settings(window: dict[str, Any]) -> None:
    with pytest.raises(ValidationError, match="window option"):
        build(window=window)


def test_window_options_still_set_window_settings() -> None:
    out = build(window={"title": "T", "width": 640, "hidden": True, "injectScript": "/x.js"})
    w = out["modes"]["window"]
    assert (w["title"], w["width"], w["hidden"], w["injectScript"]) == ("T", 640, True, "/x.js")


@pytest.mark.parametrize(
    "base",
    [
        {"tokenSecurity": None},
        {"dataLocation": None},
        {"enableServer": None},
        {"modes": {"window": {"tokenSecurity": None}}},
        {"nativeAllowList": None},
        {"url": None},
    ],
)
def test_null_for_known_keys_is_refused(base: dict[str, Any]) -> None:
    with pytest.raises(ValidationError, match="null"):
        build(base)


def test_effective_settings_are_safe_in_every_mode() -> None:
    out = build({"modes": {"browser": {"enableExtensions": False}, "chrome": {}}})
    for mode in cfgmod.MODES:
        eff = cfgmod.effective_settings(out, mode)
        for key in ("enableServer", "enableNativeAPI", "enableExtensions", "exportAuthInfo"):
            assert eff[key] is True, (mode, key)
        assert eff["tokenSecurity"] == "one-time"
        assert {"id": EXT} in eff["extensions"]


def test_managed_window_permissions_checked_for_window_mode() -> None:
    # The app runs in browser mode; a managed window always runs in window mode,
    # where this config blocks a route the SDK needs.
    base = {"defaultMode": "browser", "modes": {"window": {"nativeBlockList": ["app.*"]}}}
    build(base)  # browser mode: fine
    with pytest.raises(ValidationError, match=r"app\.broadcast"):
        build(base, mode="window")


# ------------------------------------------------------------------- A04
def test_code_only_default_is_least_privilege() -> None:
    out = build()
    assert out["nativeAllowList"] == sorted(cfgmod.SDK_NATIVE_ALLOW_LIST)
    assert "os.*" not in out["nativeAllowList"]
    assert cfgmod.check_permissions(out, "window") == []
    assert cfgmod.blocked_page_rpc_methods(out, "window") == []


def test_explicit_routes_are_added_to_the_sdk_minimum() -> None:
    out = build(native_allow_list=["computer.getMemoryInfo", "window.*"])
    assert set(out["nativeAllowList"]) == {
        *cfgmod.SDK_NATIVE_ALLOW_LIST,
        "computer.getMemoryInfo",
        "window.*",
    }


def test_unrestricted_native_api_is_an_explicit_opt_in() -> None:
    out = build(native_allow_list="*")
    assert "nativeAllowList" not in out and "nativeBlockList" not in out


@pytest.mark.parametrize(
    "base",
    [
        {"nativeAllowList": ["computer.*", "extensions.*", "app.*"]},
        {"nativeBlockList": ["os.*"]},
        {"modes": {"window": {"nativeAllowList": ["app.*", "extensions.*"]}}},
    ],
)
def test_user_lists_are_kept_as_written(base: dict[str, Any]) -> None:
    out = build(base)
    for key in ("nativeAllowList", "nativeBlockList"):
        assert out.get(key) == base.get(key)
    with pytest.raises(ValidationError, match="one place"):
        build(base, native_allow_list=["computer.getArch"])


@pytest.mark.parametrize("bad", ["os", "os.", ".x", "os.exec Command", "*", "os.**", 3])
def test_allow_list_entries_are_validated(bad: Any) -> None:
    with pytest.raises(ValidationError):
        build(native_allow_list=[bad])


@pytest.mark.parametrize(
    "url",
    [
        "https://example.test",
        "http://localhost:3000/",
        "//example.test/x",
        "file:///etc/passwd",
        "javascript:alert(1)",
        "data:text/html,x",
        "index.html",
        "\\\\host\\share",
        "/\\example.test",
    ],
)
def test_remote_or_odd_urls_are_refused_by_default(url: str) -> None:
    with pytest.raises(ValidationError, match="url"):
        build(url=url)
    with pytest.raises(ValidationError, match="url"):
        build({"url": url})
    with pytest.raises(ValidationError, match="url"):
        build({"modes": {"window": {"url": url}}})


def test_remote_url_needs_explicit_opt_in(caplog: pytest.LogCaptureFixture) -> None:
    with caplog.at_level("WARNING", logger="neutralino.config"):
        out = build(url="http://localhost:5173/", allow_remote_url=True)
    assert out["url"] == "http://localhost:5173/"
    assert "remote" in caplog.text


def test_local_urls_are_fine() -> None:
    out = build(url="/settings.html?tab=1#x")
    assert out["url"] == "/settings.html?tab=1#x"
    for m in out["modes"].values():
        if "url" in m:
            assert m["url"] == "/settings.html?tab=1#x"


# ------------------------------------------------------------------- A17
def test_default_application_ids_do_not_collide() -> None:
    a = build(default_application_id=cfgmod.derive_application_id("/home/u/app-one"))
    b = build(default_application_id=cfgmod.derive_application_id("/home/u/app-two"))
    assert a["applicationId"] != b["applicationId"]
    again = cfgmod.derive_application_id("/home/u/app-one")
    assert again == a["applicationId"]  # stable for the same project
    assert build({"applicationId": "org.me.app"})["applicationId"] == "org.me.app"


# ------------------------------------------------------------------- A21
def test_load_config_bounded_and_strict(tmp_path: Path) -> None:
    p = tmp_path / "neutralino.config.json"
    p.write_bytes(b"{" + b" " * cfgmod.MAX_CONFIG_BYTES + b"}")
    with pytest.raises(ValidationError, match="larger"):
        cfgmod.load_config(p)
    p.write_text('{"port": NaN}')
    with pytest.raises(ValidationError, match="NaN"):
        cfgmod.load_config(p)
    p.write_text('{"port": 1, "port": 2}')
    with pytest.raises(ValidationError, match="duplicate"):
        cfgmod.load_config(p)
    p.write_bytes(b'{"title": "\xff"}')
    with pytest.raises(ValidationError):
        cfgmod.load_config(p)
    p.write_text(json.dumps({"futureKey": {"keep": True}, "title": "Ünïcode"}))
    assert cfgmod.load_config(p)["title"] == "Ünïcode"


def test_load_config_refuses_non_regular_files(tmp_path: Path) -> None:
    with pytest.raises(ValidationError):
        cfgmod.load_config(tmp_path)
    with pytest.raises(ValidationError, match=r"not found"):
        cfgmod.load_config(tmp_path / "missing.json")


@pytest.mark.parametrize(
    "bad",
    [
        {"port": -1},
        {"port": 70000},
        {"nativeAllowList": "app.*"},
        {"nativeAllowList": [1]},
        {"commandAllowList": [None]},
        {"extensions": ["x"]},
        {"extensions": [{"command": "x"}]},
        {"extensions": [{"id": 3}]},
        {"modes": {"window": {"width": "800"}}},
        {"modes": {"window": {"hidden": "yes"}}},
        {"modes": {"window": {"title": 3}}},
        {"modes": {"cloud": {"port": "1"}}},
        {"globalVariables": []},
        {"logging": {"enabled": "yes"}},
        {"tokenSecurity": 1},
    ],
)
def test_known_settings_are_type_checked(bad: dict[str, Any]) -> None:
    with pytest.raises(ValidationError):
        build(bad)


def test_unknown_keys_and_modes_are_preserved() -> None:
    out = build({"futureKey": [1, {"a": None}], "modes": {"futureMode": {"x": 1}}})
    assert out["futureKey"] == [1, {"a": None}]
    assert out["modes"]["futureMode"]["x"] == 1


# P10 clean-room finding: upstream reads a scope's permission as exactly
# "read", "write" or "read-write" and ignores anything else, which denies
# every path; the SDK refuses other values instead of passing them on.
@pytest.mark.parametrize("perm", ["rw", "readwrite", "READ", "", "write-read"])
def test_filesystem_scope_permission_must_be_an_upstream_value(perm: str) -> None:
    with pytest.raises(ValidationError, match="read-write"):
        build({"filesystemScopes": {"${NL_PATH}": perm}})


def test_filesystem_scopes_accept_upstream_values() -> None:
    scopes = {"${NL_PATH}": "read-write", "/srv/in": "read", "/srv/out": "write"}
    out = build({"filesystemScopes": scopes})
    assert out["filesystemScopes"] == scopes
