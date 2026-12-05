"""Findings of the independent review of the packaging sweep (specs 23 and
24), each pinned by a test written before its fix."""

from __future__ import annotations

import json
import struct
import zlib
from pathlib import Path

import pytest

from neutralino import cli
from neutralino._appconfig import load_app_toml
from neutralino._icon import decode_png, resolve_app_icon
from neutralino._markers import evaluate_marker, linux_environment
from neutralino.errors import ValidationError
from tests.support.images import make_png, png_chunk

APP = '[app]\nid = "org.example.rev"\nname = "Rev"\nversion = "0.1.0"\nentry = "app.py"\n'


# 1: an app that declares no icon starts with the generated one even when its
# app.toml does not validate (0.1.0 apps did not validate it at start).
@pytest.mark.parametrize(
    ("toml", "pyproject"),
    [
        (
            APP + '\n[package]\npython = ">=3.11"\n',
            '[project]\nname = "r"\nrequires-python = ">=3.14"\n',
        ),
        (APP + "unknown = 1\n", None),
        ("[app\n", None),
    ],
)
def test_an_invalid_app_toml_does_not_stop_the_start(
    tmp_path: Path, toml: str, pyproject: str | None
) -> None:
    (tmp_path / "app.toml").write_text(toml)
    if pyproject:
        (tmp_path / "pyproject.toml").write_text(pyproject)
    got = resolve_app_icon(
        None, origin=tmp_path, app_id="org.example.rev", title="Rev", cache=tmp_path / "c"
    )
    assert got is not None and got.startswith(b"\x89PNG")


def test_a_declared_icon_is_used_even_if_other_keys_are_invalid(tmp_path: Path) -> None:
    (tmp_path / "app.toml").write_text(
        APP.replace('entry = "app.py"', 'entry = "app.py"\nicon = "i.png"\nbad = 1')
    )
    (tmp_path / "i.png").write_bytes(make_png(256, rgba=b"\x01\x02\x03\xff"))
    got = resolve_app_icon(None, origin=tmp_path, app_id="x", title=None, cache=None)
    assert got is not None and decode_png(got)[2][:4] == b"\x01\x02\x03\xff"
    (tmp_path / "i.png").unlink()  # a declared icon that is missing is still an error
    with pytest.raises(ValidationError, match=r"i\.png"):
        resolve_app_icon(None, origin=tmp_path, app_id="x", title=None, cache=None)


# 2: an icon a build would leave out is refused when app.toml is read.
@pytest.mark.parametrize(
    "icon", [".icons/app.png", "dist/icon.png", "build/icon.png", "venv/i.png"]
)
def test_an_icon_the_build_leaves_out_is_refused(tmp_path: Path, icon: str) -> None:
    (tmp_path / "app.toml").write_text(APP + f'icon = "{icon}"\n')
    with pytest.raises(ValidationError, match="left out of builds"):
        load_app_toml(tmp_path / "app.toml")
    (tmp_path / "app.toml").write_text(APP + 'icon = "assets/icon.png"\n')
    assert load_app_toml(tmp_path / "app.toml").icon == "assets/icon.png"


# 3: a config-named icon the SDK cannot stage is passed over, not fatal.
@pytest.mark.parametrize(
    ("data", "kept"),
    [
        (b"\xff\xd8\xff\xe0" + b"x" * 500, False),  # small JPEG: the runtime ignores it
        (make_png(256)[:40], False),  # broken PNG
        (b"\xff\xd8\xff\xe0" + b"x" * 5000, True),  # large JPEG: passed on as is
    ],
)
def test_a_config_icon_that_cannot_be_staged_does_not_stop_the_start(
    tmp_path: Path, data: bytes, kept: bool
) -> None:
    from neutralino import AsyncApplication

    res = tmp_path / "res"
    res.mkdir()
    (res / "icon.bin").write_bytes(data)
    cfg = {
        "applicationId": "org.example.cfg",
        "cli": {"resourcesPath": "/res/"},
        "modes": {"window": {"icon": "/res/icon.bin"}},
    }
    app = AsyncApplication(resources=res, config=cfg)
    app.resources = res
    app.base_config = cfg
    got = app._resolve_icon(cfg)  # pyright: ignore[reportPrivateUsage]
    assert got == (data if kept else None)


# 4: release sets the version in both files when both have it (spec 23 D2).
def test_release_sets_the_version_in_both_files(tmp_path: Path) -> None:
    from neutralino.updates.release import _set_version  # pyright: ignore[reportPrivateUsage]

    (tmp_path / "app.toml").write_text(APP)
    (tmp_path / "pyproject.toml").write_text('[project]\nname = "r"\nversion = "0.1.0"\n')
    _set_version(tmp_path / "app.toml", "0.2.0")
    assert load_app_toml(tmp_path / "app.toml").version == "0.2.0"
    assert 'version = "0.2.0"' in (tmp_path / "pyproject.toml").read_text()


# 5: without an app id the runtime keeps its own argv[0] (spec 24 D4).
def test_the_runtime_symlink_needs_an_explicit_app_id(tmp_path: Path) -> None:
    from neutralino import AsyncApplication

    plain = AsyncApplication(resources=tmp_path)
    named = AsyncApplication(resources=tmp_path, config={"applicationId": "org.example.n"})
    for app in (plain, named):  # as start() does
        app.base_config = app._load_base_config()  # pyright: ignore[reportPrivateUsage]
    assert plain.program_name(plain.build_config("e")) is None
    assert named.program_name(named.build_config("e")) == "org.example.n"


# 6: doctor reports the icon the app really starts with; app.toml problems
# that are not about the icon are not icon failures.
def test_doctor_icon_order_and_unrelated_app_toml_errors(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    from neutralino.development.doctor import _icon_check  # pyright: ignore[reportPrivateUsage]

    (tmp_path / "app.toml").write_text(APP + 'icon = "a.png"\n')
    (tmp_path / "a.png").write_bytes(make_png(256))
    (tmp_path / "f.png").write_bytes(make_png(256))
    (tmp_path / "neutralino.config.json").write_text(
        json.dumps({"modes": {"window": {"icon": "/f.png"}}})
    )
    check = _icon_check(tmp_path)
    assert check is not None and "f.png" in check["detail"] and check["status"] == "ok"
    (tmp_path / "neutralino.config.json").unlink()
    (tmp_path / "pyproject.toml").write_text('[project]\nname = "r"\nversion = "9.9.9"\n')
    check = _icon_check(tmp_path)  # version mismatch: not the icon's problem
    assert check is not None and check["status"] == "ok" and "a.png" in check["detail"]
    code = cli.main(["doctor", "--project", str(tmp_path)])
    assert code != cli.EXIT_VALIDATION
    capsys.readouterr()


# 7: the decoder inflates no more than the image needs.
def test_the_decoder_refuses_oversized_image_data() -> None:
    w = h = 300
    raw = b"\0" * ((w * 4 + 1) * h * 20)
    png = (
        b"\x89PNG\r\n\x1a\n"
        + png_chunk(b"IHDR", struct.pack(">IIBBBBB", w, h, 8, 6, 0, 0, 0))
        + png_chunk(b"IDAT", zlib.compress(raw, 9))
        + png_chunk(b"IEND", b"")
    )
    with pytest.raises(ValidationError, match="more image data"):
        decode_png(png)


# 8: an or/and whose result is decided does not need the undecidable side.
@pytest.mark.parametrize(
    ("marker", "result"),
    [
        ("sys_platform == 'linux' or python_full_version < '3.11.4'", True),
        ("python_full_version < '3.11.4' or sys_platform == 'linux'", True),
        ("sys_platform == 'win32' and python_full_version < '3.11.4'", False),
        (
            "(python_full_version >= '3.11.2' and sys_platform == 'win32') or sys_platform == 'darwin'",
            False,
        ),
    ],
)
def test_decided_markers_ignore_an_undecidable_side(marker: str, result: bool) -> None:
    assert evaluate_marker(marker, linux_environment("3.11", "x86_64")) is result


def test_an_undecided_marker_is_still_refused() -> None:
    with pytest.raises(ValidationError, match="depends on the patch version"):
        evaluate_marker(
            "sys_platform == 'linux' and python_full_version < '3.11.4'",
            linux_environment("3.11", "x86_64"),
        )


# 9: uv.lock is the requirements source only for a uv project.
def test_uv_lock_without_pyproject_is_not_a_requirements_source(tmp_path: Path) -> None:
    from neutralino.development.managed import _requirements_path  # pyright: ignore[reportPrivateUsage]

    (tmp_path / "app.toml").write_text(APP)
    (tmp_path / "uv.lock").write_text("version = 1\n")
    cfg = load_app_toml(tmp_path / "app.toml")
    notes: list[str] = []
    assert _requirements_path(tmp_path, cfg, None, tmp_path / "s", notes) is None
    assert notes == []
