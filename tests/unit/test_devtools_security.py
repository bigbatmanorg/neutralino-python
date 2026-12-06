"""Scaffold and portable build path safety, launchers, vendoring and the neu
pin (independent audit A06, A07, A18, A22)."""

from __future__ import annotations

import base64
import hashlib
import json
import os
import shutil
import subprocess
import sys
import textwrap
from collections.abc import Sequence
from pathlib import Path
from typing import Any

import pytest

from neutralino import devtools
from neutralino.development import files, packaging
from neutralino.devtools import build, export_frontend, scaffold
from neutralino.errors import RuntimeIntegrityError, ValidationError
from tests.support import native, sdk_bundle_bytes

POSIX = pytest.mark.skipif(os.name == "nt", reason="POSIX symlinks/FIFOs/sh")


@pytest.fixture
def rt(tmp_path: Path) -> Path:
    binary = native.binary_path()
    if binary is None:
        pytest.skip("pinned runtime binary missing")
    path = tmp_path / "rt" / "neutralino-linux_x64"
    path.parent.mkdir()
    path.write_bytes(binary.read_bytes())
    path.chmod(0o700)
    return path


def _project(root: Path, app: str = "print('hi')\n") -> Path:
    proj = root / "proj"
    (proj / "frontend").mkdir(parents=True)
    (proj / "app.py").write_text(app)
    (proj / "neutralino.config.json").write_text("{}")
    (proj / "frontend" / "index.html").write_text("<p>hi</p>")
    return proj


def _tree(d: Path) -> dict[str, bytes]:
    return {p.relative_to(d).as_posix(): p.read_bytes() for p in d.rglob("*") if p.is_file()}


# ===================================================================== A06
# ------------------------------------------------------------- scaffold writes
@POSIX
def test_scaffold_force_refuses_to_write_through_a_symlink(tmp_path: Path) -> None:
    outside = tmp_path / "outside.txt"
    outside.write_text("precious")
    proj = tmp_path / "proj"
    proj.mkdir()
    (proj / "app.py").symlink_to(outside)
    with pytest.raises(ValidationError, match="symlink"):
        scaffold(proj, force=True)
    assert outside.read_text() == "precious"
    assert (proj / "app.py").is_symlink()


@POSIX
def test_scaffold_refuses_a_dangling_symlink_without_force(tmp_path: Path) -> None:
    dest = tmp_path / "fe"
    dest.mkdir()
    created = tmp_path / "created-outside"
    (dest / "python-bridge.mjs").symlink_to(created)
    with pytest.raises(ValidationError, match="symlink"):
        export_frontend(dest)
    assert not created.exists()


@POSIX
def test_scaffold_refuses_a_symlinked_parent_directory(tmp_path: Path) -> None:
    outside = tmp_path / "outside-dir"
    outside.mkdir()
    proj = tmp_path / "proj"
    proj.mkdir()
    (proj / "frontend").symlink_to(outside, target_is_directory=True)
    with pytest.raises(ValidationError, match="symlink"):
        scaffold(proj, force=True)
    assert list(outside.iterdir()) == []


def test_scaffold_writes_are_atomic_replacements(tmp_path: Path) -> None:
    """--force replaces the file (temp + os.replace): a hard link to the old
    file elsewhere keeps the old content, and no temp file is left behind."""
    proj = tmp_path / "proj"
    assert not scaffold(proj).conflicts
    elsewhere = tmp_path / "hardlink.py"
    (proj / "app.py").write_text("mine\n")
    try:
        os.link(proj / "app.py", elsewhere)
    except OSError as e:  # pragma: no cover - filesystems without hard links
        pytest.skip(f"no hard links here: {e}")
    report = scaffold(proj, force=True)
    assert report.overwritten == ["app.py"]
    assert elsewhere.read_text() == "mine\n"
    assert (proj / "app.py").read_text() != "mine\n"
    assert not [p for p in proj.rglob("*") if p.name.endswith(".tmp")]
    # a refused or conflicting write leaves the existing file untouched
    (proj / "app.py").write_text("again\n")
    assert scaffold(proj).conflicts.keys() == {"app.py"}
    assert (proj / "app.py").read_text() == "again\n"


def test_scaffold_refuses_a_directory_where_a_file_goes(tmp_path: Path) -> None:
    proj = tmp_path / "proj"
    (proj / "app.py").mkdir(parents=True)
    with pytest.raises(ValidationError, match="not a regular file"):
        scaffold(proj, force=True)


# ------------------------------------------------------------ build sources
@POSIX
def test_build_refuses_an_outward_file_symlink(tmp_path: Path, rt: Path) -> None:
    secret = tmp_path / "id_secret"
    secret.write_text("SECRET")
    proj = _project(tmp_path)
    (proj / "data.txt").symlink_to(secret)
    with pytest.raises(ValidationError, match="outside the project"):
        build(proj, runtime_path=rt, out=tmp_path / "out")
    assert not (tmp_path / "out").exists()


@POSIX
def test_build_refuses_dangling_symlinks_and_symlinked_directories(
    tmp_path: Path, rt: Path
) -> None:
    proj = _project(tmp_path)
    (proj / "gone.txt").symlink_to(tmp_path / "nowhere")
    with pytest.raises(ValidationError, match="dangling"):
        build(proj, runtime_path=rt, out=tmp_path / "out")
    (proj / "gone.txt").unlink()
    (proj / "shared").mkdir()
    (proj / "shared" / "x.txt").write_text("x")
    (proj / "frontend" / "shared").symlink_to(proj / "shared", target_is_directory=True)
    with pytest.raises(ValidationError, match="directory"):
        build(proj, runtime_path=rt, out=tmp_path / "out")
    assert not (tmp_path / "out").exists()


@POSIX
def test_build_copies_in_project_file_symlinks_as_files(tmp_path: Path, rt: Path) -> None:
    proj = _project(tmp_path)
    (proj / "data").mkdir()
    (proj / "data" / "real.txt").write_text("real")
    (proj / "frontend" / "alias.txt").symlink_to(Path("..") / "data" / "real.txt")
    out = build(proj, runtime_path=rt, out=tmp_path / "out").out
    alias = out / "app" / "frontend" / "alias.txt"
    assert alias.read_text() == "real" and not alias.is_symlink()
    # ... but never one that points at something the build excludes
    (proj / ".env").write_text("SECRET=1")
    (proj / "frontend" / "config.txt").symlink_to(proj / ".env")
    with pytest.raises(ValidationError, match="excluded"):
        build(proj, runtime_path=rt, out=tmp_path / "out")
    assert "SECRET" not in json.dumps({k: v.decode() for k, v in _tree(out).items() if "app/" in k})


@POSIX
def test_build_refuses_special_files(tmp_path: Path, rt: Path) -> None:
    proj = _project(tmp_path)
    os.mkfifo(proj / "frontend" / "pipe")
    with pytest.raises(ValidationError, match="special file"):
        build(proj, runtime_path=rt, out=tmp_path / "out")
    # a FIFO inside an excluded folder is never looked at
    (proj / "node_modules").mkdir()
    (proj / "frontend" / "pipe").replace(proj / "node_modules" / "pipe")
    assert build(proj, runtime_path=rt, out=tmp_path / "out").out.is_dir()


@pytest.mark.parametrize("entry", ["../outside.py", "/abs/outside.py", "sub/../../outside.py"])
def test_build_confines_the_entry_to_the_project(tmp_path: Path, rt: Path, entry: str) -> None:
    proj = _project(tmp_path)
    (tmp_path / "outside.py").write_text("print('outside')\n")
    if entry.startswith("/"):
        entry = str(tmp_path / "outside.py")
    with pytest.raises(ValidationError, match="--app"):
        build(proj, entry=entry, runtime_path=rt, out=tmp_path / "out")
    assert not (tmp_path / "out").exists()


@pytest.mark.parametrize("frontend", ["../shared", "/abs", "frontend/../../shared"])
def test_build_confines_the_frontend_dir_to_the_project(
    tmp_path: Path, rt: Path, frontend: str
) -> None:
    proj = _project(tmp_path)
    (tmp_path / "shared").mkdir()
    (tmp_path / "shared" / "index.html").write_text("outside")
    if frontend == "/abs":
        frontend = str(tmp_path / "shared")
    with pytest.raises(ValidationError, match="--frontend"):
        build(proj, frontend_dir=frontend, runtime_path=rt, out=tmp_path / "out")


def test_build_refuses_an_entry_the_build_would_not_ship(tmp_path: Path, rt: Path) -> None:
    proj = _project(tmp_path)
    (proj / "node_modules").mkdir()
    (proj / "node_modules" / "x.py").write_text("print(1)\n")
    with pytest.raises(ValidationError, match="excluded"):
        build(proj, entry="node_modules/x.py", runtime_path=rt, out=tmp_path / "out")


def test_build_excludes_secrets_and_records_what_it_left_out(tmp_path: Path, rt: Path) -> None:
    proj = _project(tmp_path)
    (proj / "frontend" / ".env").write_text("SECRET=1")
    (proj / "frontend" / "server.pem").write_text("KEY")
    (proj / "frontend" / "node_modules" / "lib").mkdir(parents=True)
    (proj / "frontend" / "node_modules" / "lib" / "x.js").write_text("x")
    (proj / "frontend" / "dist").mkdir()
    (proj / "frontend" / "dist" / "bundle.js").write_text("ok")
    (proj / "env").mkdir()  # a virtualenv with an unusual name
    (proj / "env" / "pyvenv.cfg").write_text("home = /usr\n")
    (proj / "env" / "lib.py").write_text("x = 1\n")
    out = build(proj, runtime_path=rt, out=tmp_path / "out")
    files = set(_tree(out.out / "app"))
    assert "frontend/dist/bundle.js" in files and "frontend/index.html" in files
    assert not {"frontend/.env", "frontend/server.pem", "env/lib.py"} & files
    assert not any("node_modules" in f for f in files)
    excluded = {e["path"]: e["reason"] for e in out.manifest["excluded"]}
    assert excluded["frontend/.env"] == "hidden"
    assert excluded["frontend/server.pem"] == "secret"
    assert excluded["frontend/node_modules"] == "dependency"
    assert excluded["env"] == "virtualenv"


@POSIX
def test_failed_safety_check_keeps_the_previous_build(tmp_path: Path, rt: Path) -> None:
    proj = _project(tmp_path)
    out = tmp_path / "out" / "app"
    build(proj, runtime_path=rt, out=out)
    before = _tree(out)
    (proj / "leak.txt").symlink_to(tmp_path / "rt" / "neutralino-linux_x64")
    with pytest.raises(ValidationError):
        build(proj, runtime_path=rt, out=out)
    assert _tree(out) == before
    assert sorted(p.name for p in out.parent.iterdir()) == ["app"]


def test_reparse_points_count_as_links_without_following_them(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Windows junctions/reparse points are recognised from the lstat result
    (st_file_attributes), so the same no-follow rules apply there."""
    p = tmp_path / "j"
    p.mkdir()
    real = os.lstat(p)

    class FakeStat:
        st_mode = real.st_mode
        st_file_attributes = 0x400  # FILE_ATTRIBUTE_REPARSE_POINT

    assert files.is_link(FakeStat(), p) is True  # pyright: ignore[reportPrivateUsage, reportArgumentType]
    assert files.is_link(real, p) is False  # pyright: ignore[reportPrivateUsage]


@pytest.mark.skipif(os.name != "nt", reason="NTFS junctions exist on Windows only")
def test_build_refuses_a_windows_junction(tmp_path: Path, rt: Path) -> None:  # pragma: no cover
    import _winapi  # type: ignore[import-not-found]

    outside = tmp_path / "outside"
    outside.mkdir()
    proj = _project(tmp_path)
    _winapi.CreateJunction(str(outside), str(proj / "frontend" / "j"))  # type: ignore[attr-defined]
    with pytest.raises(ValidationError):
        build(proj, runtime_path=rt, out=tmp_path / "out")


# ===================================================================== A07
ENTRY_SCRIPT = textwrap.dedent("""
    import json, os, sys
    with open(os.environ["RESULT_FILE"], "w", encoding="utf-8") as f:
        json.dump({"argv": sys.argv, "cwd": os.getcwd(), "file": __file__}, f)
""")

LEGAL_NAMES = [
    "my app.py",
    "äpp ✓.py",
    "a$HOME.py",
    "a`b.py",
    'a"b.py',
    "a'b.py",
    "a%PATH%.py",
    "a!b.py",
    "a;b.py",
    "sub dir/$x 'y'.py",
]


@POSIX
@pytest.mark.parametrize("name", LEGAL_NAMES)
def test_posix_launcher_runs_entries_with_any_legal_name(
    tmp_path: Path, rt: Path, name: str
) -> None:
    proj = _project(tmp_path)
    (proj / "app.py").unlink()
    entry = proj / name
    entry.parent.mkdir(parents=True, exist_ok=True)
    entry.write_text(ENTRY_SCRIPT)
    out = build(proj, entry=name, runtime_path=rt, out=tmp_path / "out").out
    elsewhere = tmp_path / "elsewhere"
    elsewhere.mkdir()
    result = tmp_path / "result.json"
    env = dict(os.environ, PYTHON=sys.executable, RESULT_FILE=str(result))
    r = subprocess.run(
        ["sh", str(out / "run.sh"), "one", "two words", "$HOME"],
        cwd=elsewhere,
        env=env,
        capture_output=True,
        text=True,
        timeout=60,
    )
    assert r.returncode == 0, r.stderr
    data = json.loads(result.read_text(encoding="utf-8"))
    assert data["argv"] == [name, "one", "two words", "$HOME"]
    assert Path(data["cwd"]) == (out / "app").resolve()
    assert Path(data["file"]).name == Path(name).name
    assert name not in (out / "run.sh").read_text()  # fixed launcher text


def test_launchers_are_fixed_text_independent_of_the_entry(tmp_path: Path, rt: Path) -> None:
    """The Windows run.bat is verified by content only (no native Windows run):
    it carries no build-specific text, so no entry name can reach cmd.exe."""
    proj = _project(tmp_path)
    shutil.copy(proj / "app.py", proj / "a%PATH%!x&y.py")
    one = build(proj, runtime_path=rt, out=tmp_path / "one").out
    two = build(proj, entry="a%PATH%!x&y.py", runtime_path=rt, out=tmp_path / "two").out
    for name in ("run.sh", "run.bat", "boot.py"):
        assert (one / name).read_bytes() == (two / name).read_bytes(), name
    bat = (two / "run.bat").read_text()
    assert "a%PATH%" not in bat and "app.py" not in bat
    assert "setlocal DisableDelayedExpansion" in bat
    assert '"%~dp0boot.py" %*' in bat
    assert json.loads((two / "manifest.json").read_text())["entry"] == "a%PATH%!x&y.py"


@pytest.mark.parametrize("bad", ["a\nb.py", "a\x00b.py", "a\x1bb.py", "", "."])
def test_entry_with_control_characters_is_rejected(tmp_path: Path, rt: Path, bad: str) -> None:
    proj = _project(tmp_path)
    with pytest.raises(ValidationError, match="--app"):
        build(proj, entry=bad, runtime_path=rt, out=tmp_path / "out")


def test_bootstrap_refuses_a_tampered_manifest_entry(tmp_path: Path, rt: Path) -> None:
    proj = _project(tmp_path)
    out = build(proj, runtime_path=rt, out=tmp_path / "out").out
    (tmp_path / "evil.py").write_text("print('EVIL')\n")
    manifest = json.loads((out / "manifest.json").read_text())
    manifest["entry"] = "../../evil.py"
    (out / "manifest.json").write_text(json.dumps(manifest))
    r = subprocess.run(
        [sys.executable, "-I", str(out / "boot.py")],
        cwd=tmp_path,
        capture_output=True,
        text=True,
        timeout=30,
    )
    assert r.returncode != 0 and "EVIL" not in r.stdout
    assert "entry" in r.stderr


# ===================================================================== A18
def test_build_fails_on_an_import_the_build_cannot_provide(tmp_path: Path, rt: Path) -> None:
    proj = _project(tmp_path, "import json\nimport iniconfig\nimport no_such_pkg_xyz.sub\n")
    out = tmp_path / "out"
    with pytest.raises(ValidationError) as ei:
        build(proj, runtime_path=rt, out=out)
    msg = str(ei.value)
    assert "iniconfig (app.py:2)" in msg and "no_such_pkg_xyz (app.py:3)" in msg
    assert "--vendor" in msg and "json (" not in msg
    assert not out.exists()


def test_import_scan_follows_own_modules_and_skips_guarded_imports(
    tmp_path: Path, rt: Path
) -> None:
    proj = _project(tmp_path)
    (proj / "app.py").unlink()
    back = proj / "backend"
    (back / "pkg").mkdir(parents=True)
    (back / "main.py").write_text(
        "import helper\nfrom pkg import mod\nimport neutralino, websockets\n"
        "from typing import TYPE_CHECKING\nif TYPE_CHECKING:\n    import numpy\n"
        "try:\n    import ujson\nexcept ImportError:\n    ujson = None\n"
        "import sys\nif sys.version_info < (3, 11):\n    import tomli\n"
    )
    (back / "helper.py").write_text("def f():\n    import yaml\n")
    (back / "pkg" / "__init__.py").write_text("")
    (back / "pkg" / "mod.py").write_text("from . import other\n")
    (back / "pkg" / "other.py").write_text("")
    (proj / "tools").mkdir()  # not reachable from the entry: not scanned
    (proj / "tools" / "lint.py").write_text("import pytest_not_installed_xyz\n")
    with pytest.raises(ValidationError) as ei:
        build(proj, entry="backend/main.py", runtime_path=rt, out=tmp_path / "out")
    msg = str(ei.value)
    assert "yaml (backend/helper.py:2)" in msg  # lazy import in the app: checked
    for name in ("numpy", "ujson", "tomli", "pytest_not_installed_xyz", "helper", "pkg"):
        assert name + " (" not in msg, name
    # a project-root module is not importable by an entry in backend/
    (back / "helper.py").write_text("import util\n")
    (proj / "util.py").write_text("")
    with pytest.raises(ValidationError, match=r"util \(backend/helper.py:1\)"):
        build(proj, entry="backend/main.py", runtime_path=rt, out=tmp_path / "out")
    (back / "util.py").write_text("")
    assert build(proj, entry="backend/main.py", runtime_path=rt, out=tmp_path / "out")


def test_vendor_a_pure_python_distribution(tmp_path: Path, rt: Path) -> None:
    from importlib import metadata

    proj = _project(
        tmp_path,
        "import json, os, sys, iniconfig\n"
        "open(os.environ['RESULT_FILE'], 'w').write(json.dumps(iniconfig.__file__))\n",
    )
    result = build(proj, runtime_path=rt, out=tmp_path / "out", vendor=["iniconfig"])
    out = result.out
    assert (out / "vendor" / "iniconfig" / "__init__.py").is_file()
    # of the metadata only METADATA ships (importlib.metadata.version works)
    (info,) = (out / "vendor").glob("iniconfig-*.dist-info")
    assert sorted(p.name for p in info.iterdir()) == ["METADATA"]
    dists = {d["name"]: d for d in result.manifest["distributions"]}
    assert dists["iniconfig"]["version"] == metadata.version("iniconfig")
    assert dists["iniconfig"]["license"] == "MIT"
    assert "iniconfig" in result.manifest["vendored"]
    assert {"neutralino-python", "websockets"} <= dists.keys()
    lic = out / "licenses" / "iniconfig.LICENSE"
    assert lic.is_file() and dists["iniconfig"]["license_files"] == ["licenses/iniconfig.LICENSE"]
    if os.name != "nt":
        res = tmp_path / "res.json"
        env = dict(os.environ, PYTHON=sys.executable, RESULT_FILE=str(res))
        r = subprocess.run(
            ["sh", str(out / "run.sh")], cwd=tmp_path, env=env, capture_output=True, text=True
        )
        assert r.returncode == 0, r.stderr
        assert json.loads(res.read_text()).startswith(str(out / "vendor"))


def test_builds_of_the_same_sources_are_identical_without_source_date_epoch(
    tmp_path: Path, rt: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """F10 F6: ``built_at`` was the wall-clock time, so two builds differed
    unless SOURCE_DATE_EPOCH was set. It is now the newest source file's
    modification time (UTC); SOURCE_DATE_EPOCH still wins."""
    monkeypatch.delenv("SOURCE_DATE_EPOCH", raising=False)
    proj = _project(tmp_path)
    for p in proj.rglob("*"):
        if p.is_file():
            os.utime(p, (1_600_000_000, 1_600_000_000))
    os.utime(proj / "app.py", (1_700_000_000, 1_700_000_000))  # the newest source
    first = build(proj, runtime_path=rt, out=tmp_path / "one")
    assert first.manifest["built_at"] == "2023-11-14T22:13:20+0000"
    second = build(proj, runtime_path=rt, out=tmp_path / "two")
    assert _tree(first.out) == _tree(second.out)
    monkeypatch.setenv("SOURCE_DATE_EPOCH", "1500000000")
    third = build(proj, runtime_path=rt, out=tmp_path / "three")
    assert third.manifest["built_at"] == "2017-07-14T02:40:00+0000"


_STREAM_APP = """\
import json, os, sys
from neutralino.streaming import SyncSSEClient

with SyncSSEClient() as client:
    with client.connect(method="GET", url=os.environ["SSE_URL"]) as events:
        data = [e.data for e in events]
with open(os.environ["RESULT_FILE"], "w", encoding="utf-8") as f:
    json.dump({"data": data, "httpx2": sys.modules["httpx2"].__file__}, f)
"""


def _clean_python(tmp_path: Path) -> Path:
    """The base interpreter without any site-packages (-I -S): only the
    standard library, as on a machine without this environment."""
    base = Path(sys.base_prefix) / "bin" / f"python{sys.version_info[0]}.{sys.version_info[1]}"
    if not base.is_file():
        pytest.skip(f"base interpreter not found at {base}")
    probe = subprocess.run(
        [str(base), "-I", "-S", "-c", "import httpx2"], capture_output=True, text=True
    )
    assert probe.returncode != 0, "the base interpreter must not have httpx2"
    wrapper = tmp_path / "clean-python"
    wrapper.write_text(f'#!/bin/sh\nexec "{base}" -I -S "$@"\n', encoding="utf-8")
    wrapper.chmod(0o700)
    return wrapper


@POSIX
def test_built_app_using_neutralino_streaming_runs_on_a_clean_python(
    tmp_path: Path, rt: Path
) -> None:
    """F10 F1: a built app importing neutralino.streaming failed on a clean
    Python ("neutralino.streaming clients need httpx2"): the build did not ship
    httpx2, and --vendor httpx2 was refused for imports of its optional parts
    (click, rich, wsproto). The build now ships httpx2 and its required
    dependencies when the app imports neutralino.streaming."""
    import http.server
    import threading

    class SSE(http.server.BaseHTTPRequestHandler):
        def do_GET(self) -> None:
            body = b"data: one\n\ndata: two\n\n"
            self.send_response(200)
            self.send_header("Content-Type", "text/event-stream")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def log_message(self, format: str, *args: Any) -> None:
            pass

    server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), SSE)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        proj = _project(tmp_path, _STREAM_APP)
        result = build(proj, runtime_path=rt, out=tmp_path / "out")
        out = result.out
        vendored = set(result.manifest["vendored"])
        assert {"httpx2", "httpcore2", "anyio", "h11", "idna"} <= vendored, vendored
        assert (out / "licenses" / "httpx2.LICENSE.md").is_file()
        res = tmp_path / "res.json"
        env = {
            "PATH": os.environ.get("PATH", "/usr/bin:/bin"),
            "HOME": str(tmp_path),
            "NO_PROXY": "*",
            "PYTHON": str(_clean_python(tmp_path)),
            "RESULT_FILE": str(res),
            "SSE_URL": f"http://127.0.0.1:{server.server_address[1]}/events",
        }
        r = subprocess.run(
            ["sh", str(out / "run.sh")],
            cwd=tmp_path,
            env=env,
            capture_output=True,
            text=True,
            timeout=60,
        )
        assert r.returncode == 0, r.stderr
        got = json.loads(res.read_text(encoding="utf-8"))
        assert got["data"] == ["one", "two"]
        assert got["httpx2"].startswith(str(out / "vendor"))
    finally:
        server.shutdown()
        server.server_close()


def test_vendor_checks_only_the_reachable_modules_of_a_distribution(
    tmp_path: Path, rt: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """--vendor follows the modules the package itself imports (absolute and
    relative); a CLI module or an optional subpackage that nothing imports at
    module level may need extras the build does not ship."""
    site = tmp_path / "site"
    _fake_dist(
        site,
        "withcli",
        {
            "withcli/__init__.py": "from ._core import f\nfrom . import _sub\n",
            "withcli/_core.py": "import json\ndef f():\n    from ._cli import main\n",
            "withcli/_sub/__init__.py": "from .x import y\n",
            "withcli/_sub/x.py": "y = 1\n",
            "withcli/_cli.py": "import click_not_installed_xyz\n",
            "withcli/ws/__init__.py": "import wsproto_not_installed_xyz\n",
        },
    )
    monkeypatch.syspath_prepend(str(site))
    proj = _project(tmp_path, "import withcli\n")
    assert build(proj, runtime_path=rt, out=tmp_path / "out", vendor=["withcli"])
    # an optional part the app imports itself is checked
    (proj / "app.py").write_text("import withcli.ws\n")
    with pytest.raises(ValidationError, match=r"withcli.*wsproto_not_installed_xyz"):
        build(proj, runtime_path=rt, out=tmp_path / "out", vendor=["withcli"])
    # a missing module reached through a relative import is reported
    (proj / "app.py").write_text("import withcli\n")
    (site / "withcli" / "_sub" / "x.py").write_text("import missing_dep_xyz\ny = 1\n")
    digest = base64.urlsafe_b64encode(
        hashlib.sha256(b"import missing_dep_xyz\ny = 1\n").digest()
    ).decode()
    record = site / "withcli-1.0.dist-info" / "RECORD"
    lines = [
        f"withcli/_sub/x.py,sha256={digest.rstrip('=')},29" if ln.startswith("withcli/_sub/x.py")
        else ln
        for ln in record.read_text(encoding="utf-8").splitlines()
    ]  # fmt: skip
    record.write_text("\n".join(lines) + "\n", encoding="utf-8")
    with pytest.raises(ValidationError, match=r"withcli.*missing_dep_xyz \(withcli/_sub/x.py:1\)"):
        build(proj, runtime_path=rt, out=tmp_path / "out", vendor=["withcli"])


def test_vendor_ships_the_required_dependencies_of_a_distribution(
    tmp_path: Path, rt: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Requires-Dist without an extra is vendored when installed; extras are not."""
    site = tmp_path / "site"
    _fake_dist(
        site,
        "top",
        {"top/__init__.py": "import dep\n"},
        requires=["dep>=1", "fancy; extra == 'cli'", "absent-dist; python_version < '3.0'"],
    )
    _fake_dist(site, "dep", {"dep/__init__.py": ""})
    _fake_dist(site, "fancy", {"fancy/__init__.py": ""})
    monkeypatch.syspath_prepend(str(site))
    proj = _project(tmp_path, "import top\n")
    result = build(proj, runtime_path=rt, out=tmp_path / "out", vendor=["top"])
    assert {"top", "dep"} <= set(result.manifest["vendored"])
    assert "fancy" not in result.manifest["vendored"]
    assert (result.out / "vendor" / "dep" / "__init__.py").is_file()


def _fake_dist(
    root: Path,
    name: str,
    files: dict[str, str],
    *,
    license_file: bool = True,
    requires: Sequence[str] = (),
) -> None:
    """A minimal installed distribution (dist-info + RECORD) under ``root``."""
    info = root / f"{name}-1.0.dist-info"
    info.mkdir(parents=True)
    (info / "METADATA").write_text(
        f"Metadata-Version: 2.4\nName: {name}\nVersion: 1.0\nLicense-Expression: MIT\n"
        + "".join(f"Requires-Dist: {r}\n" for r in requires)
    )
    all_files = dict(files)
    if license_file:
        all_files[f"{info.name}/licenses/LICENSE"] = "MIT licence text\n"
    record = []
    for rel, text in all_files.items():
        p = root / rel
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(text)
        digest = base64.urlsafe_b64encode(hashlib.sha256(text.encode()).digest())
        record.append(f"{rel},sha256={digest.decode().rstrip('=')},{len(text.encode())}")
    record += [f"{info.name}/METADATA,,", f"{info.name}/RECORD,,"]
    (info / "RECORD").write_text("\n".join(record) + "\n")


def test_vendor_refuses_compiled_distributions(
    tmp_path: Path, rt: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    site = tmp_path / "site"
    _fake_dist(
        site,
        "fastthing",
        {"fastthing/__init__.py": "", "fastthing/_speed.cpython-313-x86_64-linux-gnu.so": "ELF"},
    )
    monkeypatch.syspath_prepend(str(site))
    proj = _project(tmp_path, "import fastthing\n")
    with pytest.raises(ValidationError, match=r"fastthing.*compiled.*_speed\.cpython"):
        build(proj, runtime_path=rt, out=tmp_path / "out", vendor=["fastthing"])
    assert not (tmp_path / "out").exists()


def test_vendor_checks_the_distribution_itself(
    tmp_path: Path, rt: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    site = tmp_path / "site"
    _fake_dist(site, "needsmore", {"needsmore/__init__.py": "import not_vendored_xyz\n"})
    _fake_dist(site, "nolicence", {"nolicence/__init__.py": ""}, license_file=False)
    _fake_dist(site, "tampered", {"tampered/__init__.py": "X = 1\n"})
    (site / "tampered" / "__init__.py").write_text("X = 2\n")
    monkeypatch.syspath_prepend(str(site))
    proj = _project(tmp_path, "import needsmore, nolicence, tampered\n")
    out = tmp_path / "out"
    with pytest.raises(ValidationError, match=r"needsmore.*not_vendored_xyz"):
        build(proj, runtime_path=rt, out=out, vendor=["needsmore"])
    with pytest.raises(ValidationError, match=r"nolicence.*licen[cs]e"):
        build(proj, runtime_path=rt, out=out, vendor=["nolicence"])
    with pytest.raises(ValidationError, match=r"tampered.*RECORD"):
        build(proj, runtime_path=rt, out=out, vendor=["tampered"])
    with pytest.raises(ValidationError, match="not installed"):
        build(proj, runtime_path=rt, out=out, vendor=["no-such-dist-xyz"])
    assert not out.exists()


def test_cli_vendor_flag_is_repeatable(monkeypatch: pytest.MonkeyPatch) -> None:
    from neutralino import cli

    seen: dict[str, Any] = {}

    def fake_build(project: Path, **kw: Any) -> devtools.BuildResult:
        seen.update(kw)
        return devtools.BuildResult(Path("x"), 0, {})

    monkeypatch.setattr(packaging, "build", fake_build)
    assert cli.main(["build", "--vendor", "iniconfig", "--vendor", "attrs"]) == 0
    assert seen["vendor"] == ["iniconfig", "attrs"]


# ===================================================================== A22
LOCK_NEU = packaging.LOCK["build_tools"]["neu"]


def _sri(data: bytes) -> str:
    return "sha512-" + base64.b64encode(hashlib.sha512(data).digest()).decode()


FAKE_NPM = """#!{python}
import json, os, sys
args = sys.argv[1:]
log = os.environ["FAKE_LOG"]
with open(log, "a") as f:
    f.write(json.dumps(["npm"] + args) + "\\n")
if args == ["--version"]:
    print("10.0.0-fake"); sys.exit(0)
if args[0] == "pack":
    if os.environ.get("FAKE_PACK_FAIL"):
        print("npm error code ENOTCACHED", file=sys.stderr); sys.exit(1)
    dest = args[args.index("--pack-destination") + 1]
    name = "neutralinojs-neu-{version}.tgz"
    with open(os.path.join(dest, name), "wb") as f:
        f.write(os.environ["FAKE_TARBALL"].encode())
    print(json.dumps([{{"filename": name, "integrity": "sha512-claimed-by-npm"}}]))
    sys.exit(0)
sys.exit(2)
"""

FAKE_NPX = """#!{python}
import json, os, sys
with open(os.environ["FAKE_LOG"], "a") as f:
    f.write(json.dumps(["npx"] + sys.argv[1:]) + "\\n")
tree = sorted(os.path.relpath(os.path.join(d, n)) for d, _, fs in os.walk(".") for n in fs)
with open(os.environ["FAKE_TREE"], "w") as f:
    json.dump(tree, f)
os.makedirs("dist/app", exist_ok=True)
# The SDK checks the packed config, so the fake neu emits a genuine bundle.
open("dist/app/resources.neu", "wb").write(open(os.environ["FAKE_BUNDLE"], "rb").read())
"""

FAKE_NODE = """#!{python}
print("v0.0.0-fake")
"""


@pytest.fixture
def fake_node(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> dict[str, Path]:
    if os.name == "nt":
        pytest.skip("fake npm/npx are POSIX scripts")
    bindir = tmp_path / "fakebin"
    bindir.mkdir()
    for name, text in (("npm", FAKE_NPM), ("npx", FAKE_NPX), ("node", FAKE_NODE)):
        p = bindir / name
        p.write_text(text.format(python=sys.executable, version=LOCK_NEU["version"]))
        p.chmod(0o755)
    log, tree = tmp_path / "tools.log", tmp_path / "tree.json"
    monkeypatch.setenv("PATH", str(bindir))
    monkeypatch.setenv("FAKE_LOG", str(log))
    monkeypatch.setenv("FAKE_TREE", str(tree))
    monkeypatch.setenv("FAKE_TARBALL", "fake neu tarball")
    monkeypatch.setenv("FAKE_BUNDLE", str(Path(__file__).parents[1] / "fixtures/bundles/sdk.neu"))
    return {"log": log, "tree": tree}


def _calls(log: Path) -> list[list[str]]:
    return [json.loads(x) for x in log.read_text().splitlines()] if log.exists() else []


def _trust_fake_tarball(monkeypatch: pytest.MonkeyPatch) -> None:
    lock = json.loads(json.dumps(packaging.LOCK))
    lock["build_tools"]["neu"]["integrity"] = _sri(b"fake neu tarball")
    monkeypatch.setattr(packaging, "LOCK", lock)


def test_bundle_stops_on_an_integrity_mismatch(
    tmp_path: Path, rt: Path, fake_node: dict[str, Path], monkeypatch: pytest.MonkeyPatch
) -> None:
    proj = _project(tmp_path)
    out = tmp_path / "out" / "app"
    build(proj, runtime_path=rt, out=out)  # a previous (directory) build
    before = _tree(out)
    with pytest.raises(RuntimeIntegrityError, match="integrity") as ei:
        build(proj, runtime_path=rt, out=out, bundle=True)
    assert LOCK_NEU["integrity"] in str(ei.value) and _sri(b"fake neu tarball") in str(ei.value)
    assert not any(c[0] == "npx" for c in _calls(fake_node["log"]))  # neu never ran
    assert _tree(out) == before
    assert sorted(p.name for p in out.parent.iterdir()) == ["app"]


def test_bundle_runs_neu_from_the_verified_tarball_and_records_it(
    tmp_path: Path, rt: Path, fake_node: dict[str, Path], monkeypatch: pytest.MonkeyPatch
) -> None:
    _trust_fake_tarball(monkeypatch)
    proj = _project(tmp_path)
    result = build(proj, runtime_path=rt, out=tmp_path / "out", bundle=True, offline=True)
    calls = _calls(fake_node["log"])
    pack = next(c for c in calls if c[:2] == ["npm", "pack"])
    assert f"{LOCK_NEU['npm_package']}@{LOCK_NEU['version']}" in pack and "--offline" in pack
    npx = next(c for c in calls if c[0] == "npx")
    tarball = npx[npx.index("--package") + 1]
    assert tarball.endswith(f"neutralinojs-neu-{LOCK_NEU['version']}.tgz")
    assert "--offline" in npx and "--ignore-scripts" in npx
    assert npx[-3:] == ["--", "neu", "build"]
    tools = result.manifest["build_tools"]
    assert tools["neu"] == {
        "package": LOCK_NEU["npm_package"],
        "version": LOCK_NEU["version"],
        "integrity": _sri(b"fake neu tarball"),
        "verified_against": "contracts/upstream-lock.json",
    }
    assert tools["npm"] == "10.0.0-fake" and tools["node"] == "v0.0.0-fake"
    assert (result.out / "app" / "resources.neu").read_bytes() == sdk_bundle_bytes()


def test_bundle_reports_a_failed_pack(
    tmp_path: Path, rt: Path, fake_node: dict[str, Path], monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("FAKE_PACK_FAIL", "1")
    proj = _project(tmp_path)
    with pytest.raises(ValidationError, match="ENOTCACHED"):
        build(proj, runtime_path=rt, out=tmp_path / "out", bundle=True, offline=True)
    assert not any(c[0] == "npx" for c in _calls(fake_node["log"]))


def test_bundle_stages_the_same_files_as_a_directory_build(
    tmp_path: Path, rt: Path, fake_node: dict[str, Path], monkeypatch: pytest.MonkeyPatch
) -> None:
    """A06: --bundle hands neu exactly the frontend files a directory build ships."""
    _trust_fake_tarball(monkeypatch)
    proj = _project(tmp_path)
    fe = proj / "frontend"
    (fe / ".env").write_text("SECRET=1")
    (fe / "key.pem").write_text("KEY")
    (fe / "node_modules" / "x").mkdir(parents=True)
    (fe / "node_modules" / "x" / "i.js").write_text("x")
    (fe / "dist").mkdir()
    (fe / "dist" / "app.js").write_text("ok")
    plain = build(proj, runtime_path=rt, out=tmp_path / "plain").out
    shipped = sorted(k for k in _tree(plain / "app") if k.startswith("frontend/"))
    build(proj, runtime_path=rt, out=tmp_path / "bundled", bundle=True)
    staged = json.loads(fake_node["tree"].read_text())
    assert sorted(x for x in staged if x.startswith("frontend/")) == shipped
    assert "neutralino.config.json" in staged
