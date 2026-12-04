"""P05.01: application files only. Relative paths start at the application's
directory (never the working directory), no ``..``, the real path (symlinks
followed) must be inside the application's directories and outside the
installed neutralino package."""

from __future__ import annotations

import os
from pathlib import Path

import pytest

from neutralino import ui
from neutralino.errors import ValidationError
from neutralino.ui._assets import AppAssets, check_app_path, package_dir  # pyright: ignore[reportPrivateUsage]

HERE = Path(__file__).resolve().parent


@pytest.fixture
def app_dir(tmp_path: Path) -> Path:
    root = tmp_path / "my app ✓"
    (root / "web" / "sub").mkdir(parents=True)
    (root / "web" / "a.css").write_text(".a{}")
    (root / "web" / "m.mjs").write_text("export {}")
    (root / "web" / "sub" / "p.html").write_text("<b>p</b>")
    return root


@pytest.fixture
def outside(tmp_path: Path) -> Path:
    d = tmp_path / "elsewhere"
    d.mkdir()
    (d / "x.css").write_text(".x{}")
    (d / "x.mjs").write_text("export {}")
    return d


def test_relative_paths_start_at_the_app_dir_not_the_cwd(
    app_dir: Path, outside: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    (outside / "web").mkdir()
    (outside / "web" / "a.css").write_text("decoy")
    monkeypatch.chdir(outside)
    a = AppAssets(roots=(app_dir,))
    assert a.add_css("web/a.css") == "custom/css/a.css"
    assert a.css[0][1] == (app_dir / "web" / "a.css").resolve()


@pytest.mark.parametrize(
    "rel", ["../elsewhere/x.css", "web/../../elsewhere/x.css", "web/../web/a.css"]
)
def test_dotdot_in_relative_paths_is_rejected(app_dir: Path, outside: Path, rel: str) -> None:
    with pytest.raises(ValidationError, match=r"'\.\.' is not allowed"):
        AppAssets(roots=(app_dir,)).add_css(rel)


def test_absolute_path_outside_the_app_dir_is_rejected(app_dir: Path, outside: Path) -> None:
    a = AppAssets(roots=(app_dir,))
    for call in (a.add_css, a.add_js, a.add_file):
        with pytest.raises(ValidationError, match="outside the application directory"):
            call(outside / ("x.mjs" if call == a.add_js else "x.css"))
    with pytest.raises(ValidationError, match="outside the application directory"):
        a.add_dir(outside)
    assert (a.css, a.js, a.files) == ([], [], {})


def test_absolute_path_inside_the_app_dir_is_accepted(app_dir: Path) -> None:
    a = AppAssets(roots=(app_dir,))
    assert a.add_js(app_dir / "web" / "m.mjs") == "custom/js/m.mjs"
    a.add_dir(app_dir / "web", "w")
    assert sorted(a.files) == ["w/a.css", "w/m.mjs", "w/sub/p.html"]


def test_symlink_escaping_the_app_dir_is_rejected(app_dir: Path, outside: Path) -> None:
    (app_dir / "web" / "evil.css").symlink_to(outside / "x.css")
    (app_dir / "linkdir").symlink_to(outside, target_is_directory=True)
    a = AppAssets(roots=(app_dir,))
    with pytest.raises(ValidationError, match="outside the application directory"):
        a.add_css("web/evil.css")
    with pytest.raises(ValidationError, match="outside the application directory"):
        a.add_css(app_dir / "linkdir" / "x.css")
    with pytest.raises(ValidationError, match="outside the application directory"):
        a.add_dir("linkdir")


def test_symlink_inside_the_app_dir_is_accepted(app_dir: Path) -> None:
    (app_dir / "alias.css").symlink_to(app_dir / "web" / "a.css")
    a = AppAssets(roots=(app_dir,))
    a.add_css("alias.css")
    assert a.css[0][1] == (app_dir / "web" / "a.css").resolve()


def test_files_of_the_installed_package_are_rejected(tmp_path: Path) -> None:
    pkg = package_dir()
    css = next(pkg.rglob("*.css"))
    mjs = pkg / "frontend" / "python-bridge.mjs"
    # even when the application directory contains the package
    a = AppAssets(roots=(pkg.parent, pkg))
    with pytest.raises(ValidationError, match="inside the installed neutralino package"):
        a.add_css(css)
    with pytest.raises(ValidationError, match="inside the installed neutralino package"):
        a.add_js(mjs)
    link = tmp_path / "bridge.mjs"
    link.symlink_to(mjs)
    with pytest.raises(ValidationError, match="inside the installed neutralino package"):
        AppAssets(roots=(tmp_path,)).add_js(link)


def test_missing_file_and_symlink_loop(app_dir: Path) -> None:
    (app_dir / "loop.css").symlink_to(app_dir / "loop.css")
    a = AppAssets(roots=(app_dir,))
    with pytest.raises(ValidationError, match="does not exist"):
        a.add_css("nope.css")
    with pytest.raises(ValidationError, match="does not exist"):
        a.add_css("loop.css")


def test_extra_roots_are_trusted(app_dir: Path, outside: Path) -> None:
    a = AppAssets(roots=(app_dir, outside))
    assert a.add_css(outside / "x.css") == "custom/css/x.css"
    assert check_app_path("web/a.css", (app_dir, outside)) == (app_dir / "web" / "a.css").resolve()


# -------------------------------------------------------------- ui.Application
def test_application_uses_its_own_directory(outside: Path) -> None:
    app = ui.AsyncApplication(title="paths")  # created in this file: HERE is the app dir
    assert app._core.asset_roots[0] == HERE  # pyright: ignore[reportPrivateUsage]
    with pytest.raises(ValidationError, match="outside the application directory"):
        app.add_css_file(outside / "x.css")
    with pytest.raises(ValidationError, match=r"'\.\.' is not allowed"):
        app.add_js_module("../../ui/driver.mjs")
    assert app.add_asset(Path(__file__).name) == f"custom/files/{Path(__file__).name}"


def test_application_asset_roots(outside: Path, tmp_path: Path) -> None:
    app = ui.AsyncApplication(title="paths", asset_roots=[outside])
    assert app.add_css_file(outside / "x.css") == "custom/css/x.css"
    with pytest.raises(ValidationError, match="not a directory"):
        ui.AsyncApplication(title="paths", asset_roots=[tmp_path / "missing"])
    with pytest.raises(ValidationError, match="sequence of directories"):
        ui.AsyncApplication(title="paths", asset_roots=str(outside))  # type: ignore[arg-type]
    sync = ui.Application(title="paths", asset_roots=(outside,))
    assert sync.add_js_module(outside / "x.mjs") == "custom/js/x.mjs"


# -------------------------------------------------------------------- HtmlFile
def test_html_file_follows_the_same_rules(app_dir: Path, outside: Path) -> None:
    (outside / "x.html").write_text("<i>x</i>")
    app = ui.AsyncApplication(title="html", asset_roots=[app_dir])
    with app.page("/"):
        ok = ui.HtmlFile(app_dir / "web" / "sub" / "p.html")
        with pytest.raises(ValidationError, match="outside the application directory"):
            ui.HtmlFile(outside / "x.html")
        with pytest.raises(ValidationError, match=r"'\.\.' is not allowed"):
            ui.HtmlFile("../x.html")
        with pytest.raises(ValidationError, match="inside the installed neutralino package"):
            ui.HtmlFile(next(package_dir().rglob("*.html")))
    assert ok.get_prop("html") == "<b>p</b>"


def test_html_file_without_a_window_uses_the_callers_directory(outside: Path) -> None:
    (outside / "x.html").write_text("<i>x</i>")
    with pytest.raises(ValidationError, match="outside the application directory"):
        ui.HtmlFile(outside / "x.html")
    snippet = HERE / "_p05_snippet.html"
    snippet.write_text("<u>here</u>")
    try:
        assert ui.HtmlFile(snippet.name).get_prop("html") == "<u>here</u>"
    finally:
        os.unlink(snippet)
