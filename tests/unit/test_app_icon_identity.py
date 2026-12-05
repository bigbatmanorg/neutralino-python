"""Spec 24 M2: which icon an app starts with, how the runtime gets it, and the
per-app program name (WM_CLASS / Wayland app id). Stand-in runtime; the real
window is covered by tests/ui/test_app_icon_native.py."""

from __future__ import annotations

import json
import sys
import textwrap
from pathlib import Path

import pytest

from neutralino._appconfig import load_app_toml_text
from neutralino._icon import (
    RUNTIME_MIN_BYTES,
    WINDOW_ICON_SIZE,
    check_icon_option,
    default_icon,
    generate_icon,
    pad_png,
    png_size,
    resolve_app_icon,
    scale_icon,
)
from neutralino.config import CONFIG_FILE
from neutralino.errors import ValidationError
from neutralino.runtime import RuntimeInfo
from neutralino.supervisor import RuntimeProcess
from tests.support.images import make_png

APP_TOML = """\
[app]
id = "org.example.iconapp"
name = "Zebra Notes"
version = "0.1.0"
{extra}
"""


# ---------------------------------------------------------------- the option
def test_icon_option_types() -> None:
    for ok in (None, False, "icon.png", Path("icon.png")):
        check_icon_option(ok)
    for bad in (True, 3, b"icon.png", ["icon.png"]):
        with pytest.raises(ValidationError, match="icon must be"):
            check_icon_option(bad)


def test_icon_false_means_no_icon(tmp_path: Path) -> None:
    assert resolve_app_icon(False, origin=tmp_path, app_id="a", title="t", cache=None) is None


def test_explicit_icon_path_is_relative_to_the_app(tmp_path: Path) -> None:
    (tmp_path / "art").mkdir()
    (tmp_path / "art" / "logo.png").write_bytes(make_png(256))
    got = resolve_app_icon("art/logo.png", origin=tmp_path, app_id="a", title=None, cache=None)
    assert got == (tmp_path / "art" / "logo.png").read_bytes()
    with pytest.raises(ValidationError, match="256 to 1024"):
        (tmp_path / "small.png").write_bytes(make_png(32))
        resolve_app_icon("small.png", origin=tmp_path, app_id="a", title=None, cache=None)


def test_app_toml_icon_is_used_at_window_size(tmp_path: Path) -> None:
    (tmp_path / "app.toml").write_text(APP_TOML.format(extra='icon = "icon.png"'), "utf-8")
    (tmp_path / "icon.png").write_bytes(make_png(256))
    got = resolve_app_icon(None, origin=tmp_path, app_id="x", title="T", cache=None)
    assert got == (tmp_path / "icon.png").read_bytes()


def test_large_declared_icons_are_scaled_once_for_the_window(tmp_path: Path) -> None:
    # GTK on X11 sets no window icon from 512 x 512 pixels on (spec 24).
    big = make_png(512, rgba=b"\x20\x80\x40\xff")
    (tmp_path / "icon.png").write_bytes(big)
    cache = tmp_path / "cache"
    got = resolve_app_icon("icon.png", origin=tmp_path, app_id="x", title=None, cache=cache)
    assert got is not None
    assert got == scale_icon(big, WINDOW_ICON_SIZE) and png_size(got) == (256, 256)
    (cached,) = cache.glob("*.png")
    assert cached.read_bytes() == got
    cached.write_bytes(got + b"marker")  # the next start reads the cache
    again = resolve_app_icon("icon.png", origin=tmp_path, app_id="x", title=None, cache=cache)
    assert again is not None and again.endswith(b"marker")


def test_app_toml_icon_that_is_missing_names_the_file(tmp_path: Path) -> None:
    (tmp_path / "app.toml").write_text(APP_TOML.format(extra='icon = "icon.png"'), "utf-8")
    with pytest.raises(ValidationError, match=r"icon\.png does not exist"):
        resolve_app_icon(None, origin=tmp_path, app_id="x", title="T", cache=None)


def test_generated_default_uses_the_app_toml_name_then_the_title(tmp_path: Path) -> None:
    (tmp_path / "app.toml").write_text(APP_TOML.format(extra=""), "utf-8")
    got = resolve_app_icon(
        None, origin=tmp_path, app_id="org.example.iconapp", title="Other", cache=None
    )
    assert got == generate_icon("org.example.iconapp", "Zebra Notes", 256)
    bare = tmp_path / "bare"
    bare.mkdir()
    got = resolve_app_icon(None, origin=bare, app_id="org.example.b", title="Kiwi", cache=None)
    assert got == generate_icon("org.example.b", "Kiwi", 256)
    got = resolve_app_icon(None, origin=None, app_id="org.example.b", title=None, cache=None)
    assert got == generate_icon("org.example.b", "org.example.b", 256)


def test_default_icon_cache_is_reused_and_optional(tmp_path: Path) -> None:
    cache = tmp_path / "cache"
    first = default_icon("org.example.c", "Cat", cache)
    files = list(cache.glob("*.png"))
    assert len(files) == 1 and files[0].read_bytes() == first
    files[0].write_bytes(first[:-1] + b"\0")  # a cached copy is read, not regenerated
    assert default_icon("org.example.c", "Cat", cache) == files[0].read_bytes()
    assert not list(cache.glob(".*.tmp"))
    blocked = tmp_path / "file"
    blocked.write_text("not a directory")
    assert default_icon("org.example.c", "Cat", blocked) == first  # unusable cache: generated


# ------------------------------------------------------------- app.toml key
def test_app_toml_icon_key_rules() -> None:
    cfg = load_app_toml_text(APP_TOML.format(extra='icon = "assets/icon.png"'))
    assert cfg.icon == "assets/icon.png"
    assert load_app_toml_text(APP_TOML.format(extra="")).icon is None
    for bad, msg in (
        ("icon = 3", "must be a path"),
        ('icon = ""', "must be a path"),
        ('icon = "/abs/icon.png"', "relative POSIX path"),
        ('icon = "../icon.png"', "relative POSIX path"),
        ('icon = "a\\\\icon.png"', "relative POSIX path"),
        ('icon = "icon.svg"', "must be a PNG"),
    ):
        with pytest.raises(ValidationError, match=msg):
            load_app_toml_text(APP_TOML.format(extra=bad))
    excluded = APP_TOML.format(extra='icon = "art/icon.png"') + '[package]\nexclude = ["art/*"]\n'
    with pytest.raises(ValidationError, match="excluded"):
        load_app_toml_text(excluded)


# -------------------------------------------------------- the runtime process
FAKE_RUNTIME = textwrap.dedent("""\
    #!/bin/sh
    for a in "$@"; do case "$a" in --path=*) P="${a#--path=}";; esac; done
    printf '%s' "$0" > "$P/argv0"
    printf '{"nlPort":4321,"nlToken":"t.c","nlConnectToken":"c"}' > "$P/.tmp/auth_info.json"
    exec sleep 60
""")

posix_only = pytest.mark.skipif(sys.platform == "win32", reason="POSIX stand-in runtime")


@pytest.fixture
def fake_runtime(tmp_path: Path) -> RuntimeInfo:
    path = tmp_path / "fake-runtime"
    path.write_text(FAKE_RUNTIME)
    path.chmod(0o700)
    return RuntimeInfo(path, "6.11.0", "test", "x", "explicit")


async def _started(proc: RuntimeProcess) -> tuple[Path, dict[str, object], str]:
    await proc.start()
    assert proc.root is not None
    root = proc.root
    cfg = json.loads((root / CONFIG_FILE).read_text("utf-8"))
    argv0 = (root / "argv0").read_text("utf-8")
    return root, cfg, argv0


@posix_only
async def test_runtime_gets_the_padded_icon_and_the_program_name(fake_runtime: RuntimeInfo) -> None:
    small = make_png(1)
    p = RuntimeProcess(
        fake_runtime,
        {"modes": {"window": {"title": "t"}}},
        extension_id="org.test.ext",
        resources=None,
        icon=small,
        program_name="org.example.iconapp",
    )
    try:
        root, cfg, argv0 = await _started(p)
        staged = (root / "icons" / "app.png").read_bytes()
        assert len(staged) == RUNTIME_MIN_BYTES and png_size(staged) == (1, 1)
        assert cfg["modes"] == {"window": {"title": "t", "icon": "/icons/app.png"}}
        if sys.platform.startswith("linux"):
            assert argv0 == str(root / "bin" / "org.example.iconapp")
            assert Path(argv0).resolve() == fake_runtime.path.resolve()
            assert p.argv[0] == argv0
        else:
            assert argv0 == str(fake_runtime.path)
    finally:
        await p.stop()


@posix_only
async def test_the_given_icon_replaces_a_configured_one_and_none_stages_nothing(
    fake_runtime: RuntimeInfo,
) -> None:
    """The application decides the icon (a configured one included, read from
    the project by Application._config_icon); the process only stages it."""
    p = RuntimeProcess(
        fake_runtime,
        {"modes": {"window": {"icon": "/resources/mine.png"}}},
        extension_id="org.test.ext",
        resources=None,
        icon=make_png(1),
    )
    q = RuntimeProcess(fake_runtime, {}, extension_id="org.test.ext2", resources=None)
    try:
        root, cfg, argv0 = await _started(p)
        assert cfg["modes"] == {"window": {"icon": "/icons/app.png"}}
        assert (root / "icons" / "app.png").read_bytes() == pad_png(make_png(1))
        assert argv0 == str(fake_runtime.path)  # no program_name: the binary's own name
        root2, cfg2, _ = await _started(q)
        assert "modes" not in cfg2 and not (root2 / "icons").exists()
    finally:
        await p.stop()
        await q.stop()


@posix_only
async def test_a_bundle_gets_no_staged_icon(fake_runtime: RuntimeInfo, tmp_path: Path) -> None:
    bundle = tmp_path / "resources.neu"
    bundle.write_bytes(b"not read by the stand-in")
    p = RuntimeProcess(
        fake_runtime, {}, extension_id="org.test.ext", resources=bundle, icon=make_png(1)
    )
    try:
        root, cfg, _ = await _started(p)
        assert "modes" not in cfg and not (root / "icons").exists()
    finally:
        await p.stop()


@posix_only
@pytest.mark.parametrize("name", ["bad/name", "..", "", "-x", "ü" * 3, "a" * 200])
async def test_unsafe_program_names_keep_the_binary_name(
    fake_runtime: RuntimeInfo, name: str
) -> None:
    p = RuntimeProcess(
        fake_runtime, {}, extension_id="org.test.ext", resources=None, program_name=name
    )
    try:
        root, _, argv0 = await _started(p)
        assert argv0 == str(fake_runtime.path)
        assert not (root / "bin").exists()
    finally:
        await p.stop()


# ------------------------------------------ an icon named by the app's config
def test_a_config_icon_is_read_from_the_project(tmp_path: Path) -> None:
    """modes.window.icon (the stock Neutralino way, the legacy template) names
    a project path; the instance root has the resources at /app/, so the
    application reads the file and stages it (scaled when large)."""
    from neutralino import AsyncApplication

    fe = tmp_path / "frontend"
    fe.mkdir()
    (fe / "index.html").write_text("<p>x</p>")
    big = make_png(512)
    (fe / "icon.png").write_bytes(big)
    cfg = {
        "applicationId": "org.example.cfgicon",
        "cli": {"resourcesPath": "/frontend/"},
        "modes": {"window": {"icon": "/frontend/icon.png"}},
    }
    (tmp_path / "neutralino.config.json").write_text(json.dumps(cfg))
    app = AsyncApplication(resources=fe, config=tmp_path / "neutralino.config.json")
    app.resources = fe
    app.base_config = cfg
    got = app._resolve_icon(cfg)  # pyright: ignore[reportPrivateUsage]
    assert got is not None and png_size(got) == (256, 256)
    # Through the resources folder when the config is not a file.
    app2 = AsyncApplication(resources=fe, config=cfg)
    app2.resources = fe
    app2.base_config = cfg
    assert app2._resolve_icon(cfg) == got  # pyright: ignore[reportPrivateUsage]
    # A path that exists nowhere: the config entry is passed on unchanged.
    missing = {**cfg, "modes": {"window": {"icon": "/frontend/none.png"}}}
    assert app2._resolve_icon(missing) is None  # pyright: ignore[reportPrivateUsage]
    # icon=False still means none.
    app3 = AsyncApplication(resources=fe, config=cfg, icon=False)
    assert app3._resolve_icon(cfg) is None  # pyright: ignore[reportPrivateUsage]
