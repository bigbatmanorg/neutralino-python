"""P05.04 native permission profiles of the UI facade (no runtime): profile
contents, validation, the effective instance config, legacy defaults kept,
and the static parts of the page policy (CSP, one-time token, staging names)."""

from __future__ import annotations

from pathlib import Path
from typing import Any

import pytest

from neutralino import config as config_mod
from neutralino import ui
from neutralino.errors import ValidationError
from neutralino.ui import _desktop as d
from neutralino.ui import _security as sec
from neutralino.ui._assets import AppAssets, renderer_dir

ENV = {"HOME": "/nonexistent-home"}


def _cfg(app: ui.AsyncApplication | ui.Application) -> dict[str, Any]:
    core = app.native if isinstance(app, ui.AsyncApplication) else app.native.async_app
    core.base_config = core._load_base_config()  # pyright: ignore[reportPrivateUsage]
    return core.build_config("ext")


# ------------------------------------------------------------ profile contents
def test_restricted_is_the_sdk_minimum_plus_set_title() -> None:
    assert ui.profile_routes("restricted") == [
        "app.broadcast",
        "app.exit",
        "extensions.dispatch",
        "extensions.getStats",
        "window.setTitle",
    ]
    assert set(config_mod.SDK_NATIVE_ALLOW_LIST) < set(ui.profile_routes("restricted"))
    assert set(config_mod.REQUIRED_NATIVE_METHODS) <= set(ui.profile_routes("restricted"))


def test_trusted_adds_typed_desktop_helpers_only() -> None:
    trusted = set(ui.profile_routes("trusted"))
    assert set(ui.profile_routes("restricted")) < trusted
    assert set(ui.desktop_routes()) <= trusted
    assert trusted == set(ui.profile_routes("restricted")) | set(ui.desktop_routes())
    # never process, file, storage or wildcard routes
    for route in trusted:
        assert not route.endswith(".*")
        assert route.split(".")[0] in {"app", "extensions", "window", "os", "clipboard"}
    for danger in ("os.execCommand", "os.spawnProcess", "os.getEnv", "os.setTray"):
        assert danger not in trusted
    assert not any(r.startswith(("filesystem.", "storage.", "computer.")) for r in trusted)


def test_profile_routes_returns_a_copy_and_refuses_custom() -> None:
    a = ui.profile_routes("restricted")
    a.append("os.execCommand")
    assert "os.execCommand" not in ui.profile_routes("restricted")
    with pytest.raises(ValidationError, match="native_allow_list"):
        ui.profile_routes("custom")
    with pytest.raises(ValidationError):
        ui.profile_routes("open")  # type: ignore[arg-type]


# ------------------------------------------------------------ effective config
@pytest.mark.parametrize("cls", [ui.AsyncApplication, ui.Application])
@pytest.mark.parametrize("profile", ["restricted", "trusted"])
def test_profile_sets_exactly_its_allow_list(cls: Any, profile: Any) -> None:
    app = cls(title="P", env=ENV, profile=profile)
    assert app.native_profile == profile
    cfg = _cfg(app)
    assert cfg["nativeAllowList"] == ui.profile_routes(profile)
    assert "nativeBlockList" not in cfg
    assert cfg["tokenSecurity"] == "one-time"
    assert cfg["defaultMode"] == "window"


def test_custom_profile_uses_the_explicit_list() -> None:
    app = ui.AsyncApplication(
        title="C",
        env=ENV,
        profile="custom",
        native_allow_list=[*ui.profile_routes("restricted"), "os.open"],
    )
    assert _cfg(app)["nativeAllowList"] == sorted({*ui.profile_routes("restricted"), "os.open"})
    star = ui.AsyncApplication(title="C", env=ENV, profile="custom", native_allow_list="*")
    assert "nativeAllowList" not in _cfg(star)


def test_custom_profile_without_list_is_refused() -> None:
    with pytest.raises(ValidationError, match="profile='custom' needs native_allow_list"):
        ui.AsyncApplication(title="C", env=ENV, profile="custom")


@pytest.mark.parametrize("profile", ["restricted", "trusted"])
def test_fixed_profile_with_explicit_list_is_refused(profile: Any) -> None:
    with pytest.raises(ValidationError, match="profile='custom'"):
        ui.AsyncApplication(title="C", env=ENV, profile=profile, native_allow_list=["os.open"])


def test_fixed_profile_with_config_lists_is_refused() -> None:
    with pytest.raises(ValidationError, match="one place"):
        ui.AsyncApplication(
            title="C", env=ENV, profile="restricted", config={"nativeAllowList": ["app.*"]}
        )
    with pytest.raises(ValidationError, match="one place"):
        ui.AsyncApplication(
            title="C",
            env=ENV,
            profile="trusted",
            config={"modes": {"window": {"nativeBlockList": ["os.*"]}}},
        )


@pytest.mark.parametrize("bad", ["Restricted", "none", "*", 1])
def test_unknown_profile_is_refused(bad: Any) -> None:
    with pytest.raises(ValidationError, match="profile must be one of"):
        ui.AsyncApplication(title="C", env=ENV, profile=bad)


def test_remember_geometry_adds_its_routes_to_a_profile() -> None:
    app = ui.AsyncApplication(title="G", env=ENV, profile="restricted", remember_geometry=True)
    allow = _cfg(app)["nativeAllowList"]
    assert set(ui.profile_routes("restricted")) | set(d.GEOMETRY_ROUTES) == set(allow)


# ------------------------------------------------------------ legacy behaviour kept
def test_no_profile_keeps_core_defaults_and_explicit_lists() -> None:
    plain = ui.AsyncApplication(title="L", env=ENV)
    assert plain.native_profile is None
    assert _cfg(plain)["nativeAllowList"] == sorted(config_mod.SDK_NATIVE_ALLOW_LIST)
    explicit = ui.AsyncApplication(
        title="L", env=ENV, native_allow_list=ui.desktop_routes("set_title")
    )
    assert _cfg(explicit)["nativeAllowList"] == sorted(
        {*config_mod.SDK_NATIVE_ALLOW_LIST, "window.setTitle"}
    )
    own = ui.AsyncApplication(
        title="L", env=ENV, config={"nativeAllowList": ["app.*", "extensions.*"]}
    )
    assert _cfg(own)["nativeAllowList"] == ["app.*", "extensions.*"]
    star = ui.AsyncApplication(title="L", env=ENV, native_allow_list="*")
    assert "nativeAllowList" not in _cfg(star)


def test_resolver_is_pure() -> None:
    assert sec.resolve_native_profile(None, None, None) is None
    assert sec.resolve_native_profile(None, ["os.open"], None) == ["os.open"]
    assert sec.resolve_native_profile("restricted", None, {"applicationId": "x"}) == list(
        sec.RESTRICTED_ROUTES
    )


# ------------------------------------------------------------ page policy (static)
def _index_html() -> str:
    return (renderer_dir() / "index.html").read_text("utf-8")


def _csp() -> dict[str, list[str]]:
    html = _index_html()
    start = html.index('http-equiv="Content-Security-Policy"')
    content = html[start:].split('content="', 1)[1].split('"', 1)[0]
    out: dict[str, list[str]] = {}
    for part in content.split(";"):
        bits = part.split()
        if bits:
            out[bits[0]] = bits[1:]
    return out


def test_packaged_page_csp_is_restrictive() -> None:
    if not (renderer_dir() / "index.html").is_file():
        pytest.skip("renderer assets not built")  # the native gate builds them
    csp = _csp()
    assert csp["default-src"] == ["'self'"]
    scripts = csp["script-src"]
    assert scripts[0] == "'self'"
    assert all(s.startswith("'sha256-") for s in scripts[1:])  # the import map only
    assert "'unsafe-inline'" not in scripts and "'unsafe-eval'" not in scripts
    assert csp["object-src"] == ["'none'"] and csp["frame-src"] == ["'none'"]
    assert csp["base-uri"] == ["'self'"] and csp["form-action"] == ["'none'"]
    assert set(csp["connect-src"]) == {"'self'", "ws://127.0.0.1:*", "ws://localhost:*"}
    assert "'unsafe-eval'" not in " ".join(v for vs in csp.values() for v in vs)


@pytest.mark.parametrize(
    "name",
    ["%2e%2e/x", "..%2fx", "%2e%2e%2fetc", "a/%2e%2e/b", "C:\\x", "\x00x", ".."],
)
def test_staging_refuses_encoded_and_odd_traversal_names(tmp_path: Path, name: str) -> None:
    p = tmp_path / "f.bin"
    p.write_bytes(b"x")
    a = AppAssets()
    with pytest.raises(ValidationError, match="invalid asset name"):
        a.add_file(p, name)
    assert not a.files


# ------------------------------------------------------------ init templates
@pytest.mark.parametrize("template", ["python-ui", "hybrid", "react", "designer"])
def test_ui_templates_use_the_restricted_profile(template: str, tmp_path: Path) -> None:
    import ast

    from neutralino import cli

    dest = tmp_path / template
    assert cli.main(["init", str(dest), "--template", template, "--name", "Sec App"]) == 0
    tree = ast.parse((dest / "sec_app" / "app.py").read_text("utf-8"))
    calls = [
        n
        for n in ast.walk(tree)
        if isinstance(n, ast.Call)
        and isinstance(n.func, ast.Attribute)
        and n.func.attr == "Application"
    ]
    assert len(calls) == 1
    kw = {k.arg: k.value for k in calls[0].keywords}
    assert isinstance(kw["profile"], ast.Constant) and kw["profile"].value == "restricted"
    assert "native_allow_list" not in kw


# ------------------------------------------------------------ log redaction
def test_rejected_event_reasons_do_not_log_payload_keys_or_values(
    caplog: pytest.LogCaptureFixture,
) -> None:
    import asyncio

    caplog.set_level("DEBUG")
    secret = "ZZSECRETZZ"
    app = ui.AsyncApplication(title="t", env=ENV)
    with app.page("/"):
        slider = ui.AlphaSlider(value=0.5, color="#ff0000")
        seg = ui.SegmentedControl(data=["a", "b"], value="a")
    s = app._core.main  # pyright: ignore[reportPrivateUsage]
    loop = asyncio.new_event_loop()
    try:
        s._kick = lambda: None  # type: ignore[method-assign]  # pyright: ignore[reportPrivateUsage]
        s.mount(object(), "p", loop)  # type: ignore[arg-type]
        bad = [
            {"eid": "e1", "id": slider.id, "name": "change_end", "payload": {secret: 1}},
            {"eid": "e2", "id": seg.id, "name": "change", "payload": {"value": secret}},
            {"eid": "e3", "id": seg.id, "name": "change", "payload": {"value": [secret]}},
            {"eid": "e4", "id": seg.id, "name": "change", "payload": {"value": secret, secret: 2}},
        ]
        res = s.handle_events(bad)
    finally:
        loop.close()
    assert res["rejected"] >= 2
    logged = "\n".join(r.getMessage() for r in caplog.records)
    assert "rejected UI event" in logged
    assert secret not in logged


@pytest.mark.parametrize(
    ("raw", "expected"),
    [
        ("x: unexpected payload keys ['SECRET']", "x: unexpected payload keys ['…']"),
        ("v: \"SECRET\" is not one of ['a']", "v: '…' is not one of ['…']"),
        ("plain reason", "plain reason"),
        ("a 'b' c 'd'", "a '…' c '…'"),
    ],
)
def test_redact_reason(raw: str, expected: str) -> None:
    from neutralino.protocol import redact_reason

    assert redact_reason(raw) == expected
    assert len(redact_reason("x" * 1000)) <= 200
