"""PKG-INIT-UV-001: a uv project made by ``neutralino init`` works when it is
installed from its wheel, outside any checkout and from an unrelated working
directory. The installed layout is what uv_build puts in site-packages: the
package directory and its ``.dist-info`` (no ``app.toml``, no root files).

The real ``uv build`` + fresh venv run is in tests/e2e/test_uv_project_e2e.py.
"""

from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
from pathlib import Path

import neutralino
from neutralino import cli

SDK_ROOT = Path(neutralino.__file__).resolve().parents[1]


def _install(tmp_path: Path, version: str = "0.1.0") -> tuple[Path, Path]:
    """Init a project, then lay out its package as an installed wheel."""
    dest = tmp_path / "src" / "my-app"
    assert cli.main(["init", str(dest), "--template", "python-ui", "--name", "My App"]) == 0
    site = tmp_path / "site"
    site.mkdir()
    shutil.copytree(dest / "my_app", site / "my_app")
    info = site / f"my_app-{version}.dist-info"
    info.mkdir()
    (info / "METADATA").write_text(
        f"Metadata-Version: 2.4\nName: my-app\nVersion: {version}\n", encoding="utf-8"
    )
    return dest, site


def _run(site: Path, code: str, tmp_path: Path) -> subprocess.CompletedProcess[str]:
    cwd = tmp_path / "elsewhere"
    cwd.mkdir(exist_ok=True)
    env = {k: v for k, v in os.environ.items() if not k.startswith("NEUTRALINO")}
    env["PYTHONPATH"] = os.pathsep.join([str(site), str(SDK_ROOT)])
    return subprocess.run(
        [sys.executable, "-c", code],
        cwd=cwd,
        env=env,
        capture_output=True,
        text=True,
        encoding="utf-8",
        timeout=60,
        check=False,
    )


def test_installed_app_reads_its_metadata_without_app_toml(tmp_path: Path) -> None:
    _, site = _install(tmp_path)
    r = _run(
        site,
        "import my_app.app as a; print(a.META.id, a.META.name, a.META.version, sep='|')",
        tmp_path,
    )
    assert r.returncode == 0, r.stderr
    assert r.stdout.strip() == "org.example.myapp|My App|0.1.0"


def test_installed_version_comes_from_the_distribution(tmp_path: Path) -> None:
    # The package carries no version: a released 1.2.3 wheel reports 1.2.3.
    _, site = _install(tmp_path, version="1.2.3")
    meta = json.loads((site / "my_app" / "_app_metadata.json").read_text("utf-8"))
    assert "version" not in meta
    r = _run(site, "import my_app.app as a; print(a.META.version)", tmp_path)
    assert r.returncode == 0, r.stderr
    assert r.stdout.strip() == "1.2.3"


def test_installed_app_uses_its_own_icon(tmp_path: Path) -> None:
    dest, site = _install(tmp_path)
    code = (
        "from pathlib import Path; import my_app\n"
        "from neutralino._icon import resolve_app_icon, window_icon, check_app_icon\n"
        "pkg = Path(my_app.__file__).parent\n"
        "got = resolve_app_icon(None, origin=pkg, app_id='org.example.myapp', title=None,"
        " cache=None)\n"
        "want = window_icon(check_app_icon(pkg / 'assets' / 'icon.png'), None)\n"
        "print(got == want)\n"
    )
    r = _run(site, code, tmp_path)
    assert r.returncode == 0, r.stderr
    assert r.stdout.strip() == "True"
    # one icon file: app.toml points into the package
    assert "my_app/assets/icon.png" in (dest / "app.toml").read_text("utf-8")
    assert not (dest / "icon.png").exists()
