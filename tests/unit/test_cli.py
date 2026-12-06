"""CLI: scaffold, export, doctor, build layout and exit codes (T10, T15 parts)."""

from __future__ import annotations

import contextlib
import json
import os
import time
from pathlib import Path

import pytest

from neutralino import cli
from neutralino.devtools import classify_changes, slugify, snapshot
from tests.support import native


def run(capsys: pytest.CaptureFixture[str], *argv: str) -> tuple[int, str]:
    code = cli.main(list(argv))
    out = capsys.readouterr()
    return code, out.out + out.err


def test_init_scaffold_and_no_clobber(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    dest = tmp_path / "my-app"
    code, out = run(capsys, "init", str(dest), "--name", "My App", "--template", "vanilla")
    assert code == 0 and "created" in out
    for rel in (
        "app.py",
        "neutralino.config.json",
        ".gitignore",
        "frontend/index.html",
        "frontend/app.js",
        "frontend/neutralino.js",
        "frontend/python-bridge.mjs",
        "frontend/python-bridge.d.ts",
        "frontend/styles.css",
    ):
        assert (dest / rel).is_file(), rel
    cfg = json.loads((dest / "neutralino.config.json").read_text())
    assert (
        cfg["applicationId"] == "org.example.myapp" and cfg["modes"]["window"]["title"] == "My App"
    )
    assert "__TITLE__" not in (dest / "frontend" / "index.html").read_text()
    compile((dest / "app.py").read_text(), "app.py", "exec")
    # re-running is a no-op; a user change is never overwritten without --force
    code, out = run(capsys, "init", str(dest), "--name", "My App", "--template", "vanilla")
    assert code == 0 and "unchanged" in out
    (dest / "app.py").write_text("# mine\n")
    code, out = run(capsys, "init", str(dest), "--name", "My App", "--template", "vanilla")
    assert code == cli.EXIT_VALIDATION and "conflict" in out and "+++" in out
    assert (dest / "app.py").read_text() == "# mine\n"
    code, out = run(
        capsys, "init", str(dest), "--name", "My App", "--template", "vanilla", "--force"
    )
    assert code == 0 and "replaced" in out and "Application" in (dest / "app.py").read_text()


def test_frontend_export(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    code, _ = run(capsys, "frontend", "export", str(tmp_path / "web"), "--with-client")
    assert code == 0
    names = sorted(p.name for p in (tmp_path / "web").iterdir())
    assert names == [
        "neutralino.js",
        "python-bridge.d.mts",
        "python-bridge.d.ts",
        "python-bridge.mjs",
    ]


def test_doctor_json_never_leaks_secrets(
    capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("NL_TOKEN", "SHOULD-NOT-APPEAR")
    code, out = run(capsys, "doctor", "--json")
    data = json.loads(out)
    assert {c["check"] for c in data["checks"]} >= {"python", "platform", "runtime", "cache"}
    assert code in (cli.EXIT_OK, cli.EXIT_ENVIRONMENT)
    assert "SHOULD-NOT-APPEAR" not in out


def test_doctor_reports_terminal_support_as_a_warning_only(
    capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    import importlib.util
    import sys

    from neutralino.development.doctor import _terminal_check

    real = importlib.util.find_spec
    monkeypatch.setattr(
        importlib.util, "find_spec", lambda n, *a: None if n == "winpty" else real(n, *a)
    )
    missing = _terminal_check("win32")
    assert missing["status"] == "warn" and "neutralino-python[terminal]" in missing["fix"]
    monkeypatch.setattr(importlib.util, "find_spec", real)
    if sys.platform != "win32":
        assert _terminal_check()["status"] == "ok"
    _code, out = run(capsys, "doctor", "--json")
    assert any(c["check"] == "terminal" for c in json.loads(out)["checks"])


def test_doctor_config_validation(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    cfg = tmp_path / "neutralino.config.json"
    cfg.write_text(json.dumps({"nativeAllowList": ["computer.*"]}))
    code, out = run(capsys, "doctor", "--config", str(cfg))
    assert "blocks native methods the SDK needs" in out
    assert code == cli.EXIT_VALIDATION


def test_runtime_path_missing_is_environment_error(
    tmp_path: Path, capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("NEUTRALINO_PYTHON_CACHE", str(tmp_path / "empty"))
    monkeypatch.delenv("NEUTRALINO_RUNTIME", raising=False)
    code, out = run(capsys, "runtime", "path")
    assert code == cli.EXIT_ENVIRONMENT and "neutralino runtime install" in out


def test_run_requires_explicit_entry(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    code, out = run(capsys, "run", "--project", str(tmp_path))
    assert code == cli.EXIT_VALIDATION and "entry point" in out


def test_usage_error_exit_code() -> None:
    with pytest.raises(SystemExit) as ei:
        cli.main(["nonsense"])
    assert ei.value.code == cli.EXIT_USAGE


def test_build_layout(
    tmp_path: Path, capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    binary = native.binary_path()
    if binary is None:
        pytest.skip("pinned runtime binary missing")
    rt = tmp_path / "rt" / "neutralino-linux_x64"
    rt.parent.mkdir()
    rt.write_bytes(binary.read_bytes())
    rt.chmod(0o700)
    monkeypatch.setenv("NEUTRALINO_RUNTIME", str(rt))
    proj = tmp_path / "proj"
    assert cli.main(["init", str(proj), "--name", "Demo", "--template", "vanilla"]) == 0
    (proj / "dist").mkdir()
    (proj / "dist" / "junk.txt").write_text("ignored")
    code, out = run(capsys, "build", "--project", str(proj))
    assert code == 0, out
    out_dir = proj / "dist" / "proj"
    manifest = json.loads((out_dir / "manifest.json").read_text())
    assert manifest["runtime"]["version"] == "6.11.0" and manifest["bundle"] == "directory"
    assert set(manifest["vendored"]) == {"neutralino", "websockets"}
    for rel in (
        "run.sh",
        "run.bat",
        "runtime/neutralino-linux_x64",
        "app/app.py",
        "app/frontend/index.html",
        "app/neutralino.config.json",
        "vendor/neutralino/__init__.py",
        "vendor/websockets/__init__.py",
        "licenses/LICENSE.neutralinojs",
        "licenses/LICENSE.neutralino-js-client",
        "checksums.txt",
    ):
        assert (out_dir / rel).exists(), rel
    assert os.access(out_dir / "run.sh", os.X_OK)
    sums = dict(
        line.split("  ")[::-1] for line in (out_dir / "checksums.txt").read_text().splitlines()
    )
    assert "runtime/neutralino-linux_x64" in sums and not any("dist/" in k for k in sums)
    # rebuilding replaces only a previous build
    assert cli.main(["build", "--project", str(proj)]) == 0
    (out_dir / "manifest.json").unlink()
    assert cli.main(["build", "--project", str(proj)]) == cli.EXIT_VALIDATION


def test_watch_classification(tmp_path: Path) -> None:
    (tmp_path / "frontend").mkdir()
    (tmp_path / "app.py").write_text("x")
    (tmp_path / "frontend" / "a.js").write_text("1")
    (tmp_path / "__pycache__").mkdir()
    before = snapshot([tmp_path], {"__pycache__"})
    (tmp_path / "frontend" / "a.js").write_text("22")
    (tmp_path / "__pycache__" / "x.pyc").write_text("ignored")
    after = snapshot([tmp_path], {"__pycache__"})
    assert classify_changes(before, after, tmp_path / "frontend") == {"frontend"}
    (tmp_path / "neutralino.config.json").write_text("{}")
    (tmp_path / "app.py").write_text("yy")
    later = snapshot([tmp_path], {"__pycache__"})
    assert classify_changes(after, later, tmp_path / "frontend") == {"config", "backend"}
    assert slugify("My Fancy App!") == "my-fancy-app"


def test_build_never_deletes_foreign_directories(
    tmp_path: Path, capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    binary = native.binary_path()
    if binary is None:
        pytest.skip("pinned runtime binary missing")
    rt = tmp_path / "rt"
    rt.write_bytes(binary.read_bytes())
    rt.chmod(0o700)
    monkeypatch.setenv("NEUTRALINO_RUNTIME", str(rt))
    proj = tmp_path / "proj"
    assert cli.main(["init", str(proj), "--template", "vanilla"]) == 0
    pwa = tmp_path / "pwa"
    pwa.mkdir()
    (pwa / "manifest.json").write_text('{"name": "my pwa"}')
    code, out = run(capsys, "build", "--project", str(proj), "--out", str(pwa))
    assert code == cli.EXIT_VALIDATION and "not a previous neutralino build" in out
    assert (pwa / "manifest.json").read_text() == '{"name": "my pwa"}'
    for bad in (str(proj), str(tmp_path), str(proj / "frontend" / "build")):
        code, out = run(capsys, "build", "--project", str(proj), "--out", bad)
        assert code == cli.EXIT_VALIDATION and "overlaps" in out, bad
    assert (proj / "app.py").exists() and (proj / "frontend" / "index.html").exists()


def test_build_keeps_a_compiled_frontend_in_dist(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """hello_world/react layout: resources="./frontend/dist" must reach the build."""
    binary = native.binary_path()
    if binary is None:
        pytest.skip("pinned runtime binary missing")
    rt = tmp_path / "rt"
    rt.write_bytes(binary.read_bytes())
    rt.chmod(0o700)
    proj = tmp_path / "build" / "proj"  # a parent folder named like an excluded one
    (proj / "frontend" / "dist" / "assets").mkdir(parents=True)
    (proj / "frontend" / "node_modules" / "dep").mkdir(parents=True)
    (proj / "app.py").write_text("print('hi')\n")
    (proj / "neutralino.config.json").write_text("{}")
    (proj / "frontend" / "dist" / "index.html").write_text("<p>hi</p>")
    (proj / "frontend" / "dist" / "assets" / "a.js").write_text("1")
    (proj / "frontend" / "node_modules" / "dep" / "x.js").write_text("1")
    (proj / "dist").mkdir()
    (proj / "dist" / "stale.py").write_text("x")
    from neutralino.devtools import build

    for frontend in ("frontend", "frontend/dist"):
        out = build(proj, frontend_dir=frontend, runtime_path=rt, out=tmp_path / "out").out
        app = out / "app"
        files = {p.relative_to(app).as_posix() for p in app.rglob("*") if p.is_file()}
        assert {
            "app.py",
            "neutralino.config.json",
            "frontend/dist/index.html",
            "frontend/dist/assets/a.js",
        } <= files, (frontend, files)
        assert not any("node_modules" in f or f.startswith("dist/") for f in files), files


def test_snapshot_excludes_relative_to_root_and_watches_frontend_dist(tmp_path: Path) -> None:
    proj = tmp_path / "build" / "proj"  # an excluded name above the project
    (proj / "frontend" / "dist").mkdir(parents=True)
    (proj / "dist").mkdir()
    (proj / "app.py").write_text("x")
    (proj / "frontend" / "dist" / "index.html").write_text("x")
    (proj / "dist" / "out.js").write_text("x")
    state = snapshot([proj], {"dist", "build"}, keep=proj / "frontend")
    names = {Path(p).relative_to(proj).as_posix() for p in state}
    assert names == {"app.py", "frontend/dist/index.html"}


@pytest.mark.skipif(os.name == "nt", reason="POSIX signals")
@pytest.mark.parametrize(
    ("sig", "ignore_sigint"), [("SIGINT", False), ("SIGTERM", False), ("SIGTERM", True)]
)
def test_run_interrupts_the_app_once_and_waits_for_clean_exit(
    tmp_path: Path, sig: str, ignore_sigint: bool
) -> None:
    """`neutralino run`: Ctrl-C/SIGTERM lets the app shut down; it is not killed.
    ``ignore_sigint``: started by a parent that ignores SIGINT (a background job
    of a non-interactive shell); the app must not inherit SIG_IGN and miss
    the interrupt a single SIGTERM is forwarded as (F10 F2)."""
    import signal
    import subprocess
    import sys
    import textwrap

    marker = tmp_path / "marker"
    pidfile = tmp_path / "pid"
    app = tmp_path / "app.py"
    app.write_text(
        textwrap.dedent(f"""
        import os, sys, time
        from pathlib import Path
        Path({str(pidfile)!r}).write_text(str(os.getpid()))
        m = Path({str(marker)!r})
        m.write_text("running")
        try:
            time.sleep(60)
        except KeyboardInterrupt:
            time.sleep(1.0)  # a shutdown that takes a while
            m.write_text("clean")
            sys.exit(0)
    """)
    )
    tool = subprocess.Popen(
        [
            sys.executable,
            "-c",
            "import sys; from pathlib import Path; from neutralino.devtools import run_app; "
            f"sys.exit(run_app([sys.executable, 'app.py'], Path({str(tmp_path)!r})))",
        ],
        start_new_session=True,
        preexec_fn=(lambda: signal.signal(signal.SIGINT, signal.SIG_IGN))
        if ignore_sigint
        else None,
    )
    app_pid: int | None = None
    try:
        deadline = time.monotonic() + 20
        while not (marker.exists() and marker.read_text() == "running"):
            assert time.monotonic() < deadline
            time.sleep(0.05)
        app_pid = int(pidfile.read_text())
        tool.send_signal(getattr(signal, sig))
        assert tool.wait(20) == 0
        assert marker.read_text() == "clean"
        with pytest.raises(ProcessLookupError):
            os.kill(app_pid, 0)  # no app left running
    finally:
        if tool.poll() is None:
            tool.kill()
            tool.wait(5)
        if app_pid is not None:
            with contextlib.suppress(ProcessLookupError):
                os.kill(app_pid, signal.SIGKILL)


@pytest.mark.skipif(os.name == "nt", reason="SIGUSR1 reloads are POSIX only")
def test_watch_defers_reload_until_the_app_handles_it(tmp_path: Path) -> None:
    """A frontend edit during app startup must not kill it with SIGUSR1."""
    import textwrap

    from neutralino.devtools import Watcher

    marker = tmp_path / "reloaded"
    (tmp_path / "app.py").write_text(
        textwrap.dedent(f"""
        import signal, time
        from pathlib import Path
        from neutralino._platform import announce_reload_ready
        time.sleep(1.0)  # still starting: no SIGUSR1 handler yet
        signal.signal(signal.SIGUSR1, lambda *a: Path({str(marker)!r}).write_text("yes"))
        announce_reload_ready()
        time.sleep(60)
    """)
    )
    w = Watcher(tmp_path, "app.py", log=lambda m: None)
    w.start_app()
    try:
        w.reload_frontend()  # immediately, as if a file were saved during startup
        assert w.reloads == 0
        deadline = time.monotonic() + 20
        while not marker.exists():
            assert time.monotonic() < deadline, "deferred reload never delivered"
            assert w.proc is not None and w.proc.poll() is None, "app killed by SIGUSR1"
            w._poll()
            time.sleep(0.05)
        assert w.reloads == 1
    finally:
        w.stop_app(grace=2)


# ------------------------------------------------------- low findings
def test_init_name_is_escaped_for_every_file(tmp_path: Path) -> None:
    import ast
    import html as html_mod

    from neutralino.devtools import scaffold

    name = 'Evil "app" \\ </title><script>x()</script> \'quote\' """'
    dest = tmp_path / "evil"
    scaffold(dest, name=name)
    cfg = json.loads((dest / "neutralino.config.json").read_text())
    assert cfg["modes"]["window"]["title"] == name
    tree = ast.parse((dest / "app.py").read_text())  # still valid Python
    titles = [
        kw.value.value
        for node in ast.walk(tree)
        if isinstance(node, ast.Call)
        for kw in node.keywords
        if kw.arg == "title" and isinstance(kw.value, ast.Constant)
    ]
    assert titles == [name]
    page = (dest / "frontend" / "index.html").read_text()
    assert "<script>x()</script>" not in page and html_mod.escape(name, quote=True) in page
    with pytest.raises(Exception, match="control characters"):
        scaffold(tmp_path / "bad", name="a\nb")


def test_runtime_install_bad_archive_is_a_validation_error(
    tmp_path: Path, capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("NEUTRALINO_PYTHON_CACHE", str(tmp_path / "cache"))
    missing = tmp_path / "nope.zip"
    code, out = run(capsys, "runtime", "install", "--archive", str(missing), "--offline")
    assert code == cli.EXIT_VALIDATION and "no such file" in out
    bad = tmp_path / "bad.zip"
    bad.write_bytes(b"not the official archive")
    code, out = run(capsys, "runtime", "install", "--archive", str(bad), "--offline")
    assert code == cli.EXIT_VALIDATION and "SHA-256" in out


def test_doctor_checks_the_dialog_helpers_upstream_uses(
    capsys: pytest.CaptureFixture[str],
) -> None:
    import sys

    _, out = run(capsys, "doctor", "--json")
    names = {c["check"] for c in json.loads(out)["checks"]}
    if sys.platform.startswith("linux"):
        assert "dialog-helper" in names and "libnotify" not in names


def test_build_ships_data_and_licences_but_no_secrets(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    import subprocess
    import sys

    from neutralino.devtools import build

    binary = native.binary_path()
    if binary is None:
        pytest.skip("pinned runtime binary missing")
    rt = tmp_path / "rt"
    rt.write_bytes(binary.read_bytes())
    rt.chmod(0o700)
    proj = tmp_path / "proj"
    (proj / "backend").mkdir(parents=True)
    (proj / "frontend").mkdir()
    (proj / "frontend" / "index.html").write_text("x")
    (proj / "backend" / "main.py").write_text(
        "import helper\nprint('OK', helper.VALUE, open('backend/schema.sql').read())\n"
    )
    (proj / "backend" / "helper.py").write_text("VALUE = 42\n")
    (proj / "backend" / "schema.sql").write_text("select 1;")
    (proj / ".env").write_text("SECRET=1")
    (proj / ".git").mkdir()
    (proj / ".git" / "config").write_text("x")
    out = build(proj, entry="backend/main.py", runtime_path=rt, out=tmp_path / "out").out
    app = out / "app"
    assert (app / "backend" / "schema.sql").is_file()
    assert not (app / ".env").exists() and not (app / ".git").exists()
    lic = {p.name for p in (out / "licenses").iterdir()}
    assert any(n.startswith("websockets.") for n in lic), lic
    assert any(n.startswith("neutralino-python.LICENSE") for n in lic), lic
    assert not list((out / "vendor").rglob("*.so"))
    # The launchers' bootstrap (boot.py, entry read from manifest.json) runs
    # the entry like `python backend/main.py` from app/, whatever the cwd:
    # sibling modules import, relative paths resolve from app/.
    r = subprocess.run(
        [sys.executable, "-I", str(out / "boot.py")],
        cwd=tmp_path,
        capture_output=True,
        text=True,
        timeout=30,
    )
    assert r.returncode == 0 and r.stdout.strip() == "OK 42 select 1;", r.stderr


# ------------------------------------------------- audit fixes (TOOLING-*, DOCS-3)
@pytest.fixture
def pinned_rt(tmp_path: Path) -> Path:
    binary = native.binary_path()
    if binary is None:
        pytest.skip("pinned runtime binary missing")
    rt = tmp_path / "rt" / "neutralino-linux_x64"
    rt.parent.mkdir()
    rt.write_bytes(binary.read_bytes())
    rt.chmod(0o700)
    return rt


def _mini_project(root: Path) -> Path:
    proj = root / "proj"
    (proj / "frontend").mkdir(parents=True)
    (proj / "app.py").write_text("print('hi')\n")
    (proj / "neutralino.config.json").write_text("{}")
    (proj / "frontend" / "index.html").write_text("<p>hi</p>")
    return proj


def _tree(d: Path) -> dict[str, bytes]:
    return {p.relative_to(d).as_posix(): p.read_bytes() for p in d.rglob("*") if p.is_file()}


def _alive(pid: int) -> bool:
    try:
        state = Path(f"/proc/{pid}/stat").read_text().rsplit(")", 1)[1].split()[0]
    except (OSError, IndexError):
        return False
    return state != "Z"


@pytest.mark.skipif(os.name == "nt", reason="POSIX signals")
@pytest.mark.parametrize(
    "ignored,signals",
    [
        (("SIGINT",), ("SIGINT", "SIGINT")),  # impatient double Ctrl-C
        (("SIGINT",), ("SIGINT", "SIGTERM")),  # Ctrl-C, then the session ends
        (("SIGINT", "SIGTERM"), ("SIGINT", "SIGINT", "SIGTERM")),  # needs SIGKILL
    ],
)
def test_watch_never_orphans_a_hung_app(
    tmp_path: Path, ignored: tuple[str, ...], signals: tuple[str, ...]
) -> None:
    """TOOLING-1: `run --watch` escalates like `run` and never leaves the app running."""
    import signal
    import subprocess
    import sys
    import textwrap

    pidfile = tmp_path / "app.pid"
    (tmp_path / "app.py").write_text(
        textwrap.dedent(f"""
        import os, signal, time
        from pathlib import Path
        for name in {list(ignored)!r}:
            signal.signal(getattr(signal, name), signal.SIG_IGN)  # a hung app
        Path({str(pidfile)!r}).write_text(str(os.getpid()))
        while True:
            time.sleep(1)
    """)
    )
    tool = subprocess.Popen(
        [
            sys.executable,
            "-c",
            "import sys; from pathlib import Path; from neutralino.devtools import Watcher; "
            f"sys.exit(Watcher(Path({str(tmp_path)!r}), 'app.py', log=lambda m: None).run())",
        ],
        start_new_session=True,
    )
    app_pid = 0
    try:
        deadline = time.monotonic() + 20
        while not (pidfile.exists() and pidfile.read_text()):
            assert time.monotonic() < deadline and tool.poll() is None
            time.sleep(0.05)
        app_pid = int(pidfile.read_text())
        time.sleep(0.3)
        for sig in signals:
            tool.send_signal(getattr(signal, sig))
            time.sleep(0.8)  # each signal lands while the watcher waits for the app
        tool.wait(20)
        deadline = time.monotonic() + 5
        while _alive(app_pid) and time.monotonic() < deadline:
            time.sleep(0.05)
        assert not _alive(app_pid), f"app {app_pid} outlived the watcher (exit {tool.returncode})"
    finally:
        if tool.poll() is None:
            tool.kill()
            tool.wait(5)
        if app_pid and _alive(app_pid):
            os.kill(app_pid, signal.SIGKILL)


@pytest.mark.skipif(os.name == "nt", reason="POSIX signals")
def test_watch_ctrl_c_during_a_restart_stops_without_restarting(tmp_path: Path) -> None:
    """TOOLING-1: Ctrl-C while a restart waits for a hung app ends the watcher
    promptly; the old app is terminated and no new one is started."""
    import signal
    import subprocess
    import sys
    import textwrap

    pids = tmp_path / "pids"
    app_src = textwrap.dedent(f"""
        import os, signal, time
        signal.signal(signal.SIGINT, signal.SIG_IGN)  # a hung app
        with open({str(pids)!r}, "a") as f:
            f.write(f"{{os.getpid()}}\\n")
        while True:
            time.sleep(1)
    """)
    (tmp_path / "app.py").write_text(app_src)
    tool = subprocess.Popen(
        [
            sys.executable,
            "-c",
            "import sys; from pathlib import Path; from neutralino.devtools import Watcher; "
            f"sys.exit(Watcher(Path({str(tmp_path)!r}), 'app.py', debounce=0.05, "
            "log=lambda m: None).run())",
        ],
        start_new_session=True,
    )
    started: list[int] = []
    try:
        deadline = time.monotonic() + 20
        while not (pids.exists() and pids.read_text().endswith("\n")):
            assert time.monotonic() < deadline and tool.poll() is None
            time.sleep(0.05)
        started = [int(x) for x in pids.read_text().split()]
        (tmp_path / "app.py").write_text(app_src + "# changed\n")  # backend change: restart
        time.sleep(1.5)  # the restart is now waiting for the app that ignores SIGINT
        t0 = time.monotonic()
        tool.send_signal(signal.SIGINT)
        tool.wait(20)
        assert time.monotonic() - t0 < 5, "the watcher kept waiting for the hung app"
        started = [int(x) for x in pids.read_text().split()]
        assert len(started) == 1, f"a new app was started after Ctrl-C: {started}"
        deadline = time.monotonic() + 5
        while _alive(started[0]) and time.monotonic() < deadline:
            time.sleep(0.05)
        assert not _alive(started[0])
    finally:
        if tool.poll() is None:
            tool.kill()
            tool.wait(5)
        for pid in started:
            if _alive(pid):
                os.kill(pid, signal.SIGKILL)


def test_watch_stop_removes_its_temp_dir(tmp_path: Path) -> None:
    """TOOLING-6 (M15): the neutralino-watch-* readiness directory is removed."""
    from neutralino.devtools import Watcher

    (tmp_path / "app.py").write_text("import time\ntime.sleep(30)\n")
    w = Watcher(tmp_path, "app.py", log=lambda m: None)
    w.start_app()
    ready_dir = w._ready_dir
    assert ready_dir is not None and ready_dir.name.startswith("neutralino-watch-")
    assert ready_dir.is_dir()
    w.stop_app(grace=5)
    assert not ready_dir.exists()
    assert w.proc is not None and w.proc.poll() is not None


def test_snapshot_prunes_excluded_trees_and_virtualenvs(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """TOOLING-2: excluded trees are never walked; venv/ and any virtualenv are excluded."""
    from neutralino.devtools import Watcher

    proj = tmp_path / "proj"
    files = {
        "app.py": "x",
        "frontend/index.html": "x",
        "node_modules/pkg/deep/x.js": "x",
        ".venv/lib/a.py": "x",
        ".git/objects/o": "x",
        "venv/lib/site/mod.py": "x",
        "env/pyvenv.cfg": "home = /usr/bin",
        "env/lib/site/m.py": "x",
    }
    for rel, text in files.items():
        (proj / rel).parent.mkdir(parents=True, exist_ok=True)
        (proj / rel).write_text(text)
    scanned: list[Path] = []
    real_scandir = os.scandir

    def spy(path: object = ".") -> object:
        if not isinstance(path, int):  # rmtree and fwalk scan by fd
            scanned.append(Path(os.fsdecode(path)))  # type: ignore[arg-type]
        return real_scandir(path)  # type: ignore[arg-type]

    with monkeypatch.context() as m:
        m.setattr(os, "scandir", spy)
        before = snapshot([proj], Watcher.EXCLUDE, keep=proj / "frontend")
    names = {Path(p).relative_to(proj).as_posix() for p in before}
    assert names == {"app.py", "frontend/index.html"}
    assert proj in scanned and proj / "frontend" in scanned  # the walk itself was observed
    pruned = {"node_modules", ".venv", ".git", "venv"}
    visited_excluded = [
        p.relative_to(proj).as_posix()
        for p in scanned
        if p != proj and (set(p.relative_to(proj).parts) & pruned or proj / "env" in p.parents)
    ]
    assert visited_excluded == []
    # `pip install -U` into ./venv (or any virtualenv) does not restart the app
    (proj / "venv/lib/site/mod.py").write_text("changed")
    (proj / "env/lib/site/m.py").write_text("changed")
    after = snapshot([proj], Watcher.EXCLUDE, keep=proj / "frontend")
    assert classify_changes(before, after, proj / "frontend") == set()


def test_snapshot_survives_directories_vanishing_mid_walk(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """TOOLING-3: npm install / vite rebuild remove directories while a poll runs."""
    import shutil

    proj = tmp_path / "proj"
    for rel in (
        "app.py",
        "frontend/keep.js",
        "frontend/gen/sub/a.js",
        "frontend/gone/b.js",
        "frontend/locked/c.js",
    ):
        (proj / rel).parent.mkdir(parents=True, exist_ok=True)
        (proj / rel).write_text("x")
    real_scandir = os.scandir
    hit: list[str] = []

    removing: list[bool] = []

    def remove(p: Path) -> None:
        removing.append(True)
        try:
            shutil.rmtree(p)
        finally:
            removing.pop()

    def racing(path: object = ".") -> object:
        # rmtree below scans by fd on Linux, by path (through os.walk) on Windows
        if isinstance(path, int) or removing:
            return real_scandir(path)
        p = Path(os.fsdecode(path))  # type: ignore[arg-type]
        if p.name == "gen" and p.is_dir():  # listed by its parent, deleted before the scan
            hit.append(p.name)
            remove(p)
        elif p.name == "gone" and p.is_dir():  # replaced by a file
            hit.append(p.name)
            remove(p)
            p.write_text("now a file")
        elif p.name == "locked":
            hit.append(p.name)
            raise PermissionError(13, "Permission denied", str(p))
        return real_scandir(path)  # type: ignore[arg-type]

    monkeypatch.setattr(os, "scandir", racing)
    state = snapshot([proj], {"node_modules"}, keep=proj / "frontend")
    assert sorted(hit) == ["gen", "gone", "locked"]  # every race really happened
    names = {Path(p).relative_to(proj).as_posix() for p in state}
    assert {"app.py", "frontend/keep.js"} <= names
    assert not any(n.startswith(("frontend/gen/", "frontend/locked/")) for n in names)


def test_failed_build_keeps_the_previous_build(
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
    monkeypatch: pytest.MonkeyPatch,
    pinned_rt: Path,
) -> None:
    """TOOLING-4: a failed build leaves the previous build intact and no half-built dir."""
    from neutralino.development import packaging

    monkeypatch.setenv("NEUTRALINO_RUNTIME", str(pinned_rt))
    proj = _mini_project(tmp_path)
    out = tmp_path / "out" / "app"
    code, msg = run(capsys, "build", "--project", str(proj), "--out", str(out))
    assert code == 0, msg
    before = _tree(out)
    # --bundle without Node: an environment error, found before the output is touched
    empty = tmp_path / "empty-path"
    empty.mkdir()
    with monkeypatch.context() as m:
        m.setenv("PATH", str(empty))
        code, msg = run(capsys, "build", "--project", str(proj), "--out", str(out), "--bundle")
    assert code == cli.EXIT_ENVIRONMENT and "npx" in msg, msg
    assert _tree(out) == before
    assert sorted(p.name for p in out.parent.iterdir()) == ["app"]
    # a failure (or Ctrl-C) while staging: previous build kept, nothing half-built left
    for exc, expected in (
        (OSError(28, "No space left on device"), cli.EXIT_FAILED),
        (KeyboardInterrupt(), cli.EXIT_FAILED),
    ):

        def boom(dest: Path, exc: BaseException = exc) -> list[str]:
            raise exc

        with monkeypatch.context() as m:
            m.setattr(packaging, "_vendor_packages", boom)
            code, msg = run(capsys, "build", "--project", str(proj), "--out", str(out))
        assert code == expected, msg
        assert _tree(out) == before
        assert sorted(p.name for p in out.parent.iterdir()) == ["app"]
    # the next build replaces the previous one
    (proj / "app.py").write_text("print('v2')\n")
    assert cli.main(["build", "--project", str(proj), "--out", str(out)]) == 0
    assert (out / "app" / "app.py").read_text() == "print('v2')\n"
    assert json.loads((out / "manifest.json").read_text())["entry"] == "app.py"
    assert sorted(p.name for p in out.parent.iterdir()) == ["app"]


def test_build_checks_tools_before_touching_the_output(
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
    monkeypatch: pytest.MonkeyPatch,
    pinned_rt: Path,
) -> None:
    """TOOLING-4/TOOLING-10a: a missing tool is an environment error (exit 4)."""
    monkeypatch.setenv("NEUTRALINO_RUNTIME", str(pinned_rt))
    proj = _mini_project(tmp_path)
    out = tmp_path / "out" / "app"
    code, msg = run(
        capsys,
        "build",
        "--project",
        str(proj),
        "--out",
        str(out),
        "--frontend-cmd",
        "no-such-frontend-tool-xyz build",
    )
    assert code == cli.EXIT_ENVIRONMENT and "no-such-frontend-tool-xyz" in msg, msg
    assert not out.exists()


def test_build_refuses_a_runtime_that_is_not_the_pinned_one(tmp_path: Path) -> None:
    """TOOLING-6 (M11)."""
    from neutralino.devtools import build
    from neutralino.errors import RuntimeIntegrityError

    fake = tmp_path / "rt"
    fake.write_text("#!/bin/sh\n")
    fake.chmod(0o700)
    proj = _mini_project(tmp_path)
    with pytest.raises(RuntimeIntegrityError, match="not the pinned"):
        build(proj, runtime_path=fake, out=tmp_path / "out" / "app")
    assert not (tmp_path / "out" / "app").exists()


def test_frontend_cmd_does_not_swallow_later_options(
    tmp_path: Path, capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    """TOOLING-9."""
    from neutralino import devtools
    from neutralino.development import packaging

    seen: dict[str, object] = {}

    def fake_build(project: Path, **kw: object) -> devtools.BuildResult:
        seen.clear()
        seen.update(kw)
        return devtools.BuildResult(tmp_path / "o", 0, {})

    monkeypatch.setattr(packaging, "build", fake_build)
    out = tmp_path / "x"
    argv = ["build", "--frontend-cmd", "npm", "run", "build", "--out", str(out), "--bundle"]
    assert cli.main([*argv, "--offline"]) == 0
    assert seen["frontend_cmd"] == ["npm", "run", "build"]
    assert seen["out"] == out and seen["bundle"] is True and seen["offline"] is True
    # one quoted string is split like a shell (no shell runs it); options inside stay
    assert cli.main(["build", "--frontend-cmd", "npm run build -- --mode 'a b'", "--bundle"]) == 0
    assert seen["frontend_cmd"] == ["npm", "run", "build", "--", "--mode", "a b"]
    assert seen["bundle"] is True
    with pytest.raises(SystemExit):
        cli.main(["build", "--help"])
    help_text = " ".join(capsys.readouterr().out.split())
    assert "--frontend-cmd" in help_text and "quote" in help_text


def test_doctor_smoke_help_describes_the_hidden_window(
    capsys: pytest.CaptureFixture[str],
) -> None:
    """TOOLING-10b."""
    with pytest.raises(SystemExit):
        cli.main(["doctor", "--help"])
    text = " ".join(capsys.readouterr().out.split())
    assert "hidden window" in text and "127.0.0.1" in text and "cloud" not in text


def test_doctor_json_on_an_unsupported_platform(
    capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    """TOOLING-10c: still JSON, with the error, and a non-zero exit."""
    from neutralino import runtime
    from neutralino.development import doctor

    monkeypatch.setattr(runtime, "platform_key", lambda: "linux-riscv64")
    monkeypatch.setattr(doctor, "platform_key", lambda: "linux-riscv64")
    monkeypatch.delenv("NEUTRALINO_RUNTIME", raising=False)
    code, out = run(capsys, "doctor", "--json")
    data = json.loads(out)
    assert code == cli.EXIT_ENVIRONMENT and data["ok"] is False
    assert "not supported" in data["error"]
    failed = {c["check"] for c in data["checks"] if c["status"] == "fail"}
    assert {"platform", "runtime"} <= failed


def test_negative_debounce_is_a_usage_error() -> None:
    """TOOLING-10d."""
    with pytest.raises(SystemExit) as ei:
        cli.main(["run", "--watch", "--debounce", "-250"])
    assert ei.value.code == cli.EXIT_USAGE


def test_frontend_export_writes_d_mts_for_the_mjs_import(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """DOCS-3: TypeScript resolves `./python-bridge.mjs` to `python-bridge.d.mts`."""
    dest = tmp_path / "src" / "bridge"
    code, _ = run(capsys, "frontend", "export", str(dest))
    assert code == 0
    assert sorted(p.name for p in dest.iterdir()) == [
        "python-bridge.d.mts",
        "python-bridge.d.ts",
        "python-bridge.mjs",
    ]
    assert (dest / "python-bridge.d.mts").read_bytes() == (dest / "python-bridge.d.ts").read_bytes()
    # no-clobber applies to the new file too
    (dest / "python-bridge.d.mts").write_text("// mine\n")
    code, out = run(capsys, "frontend", "export", str(dest))
    assert code == cli.EXIT_VALIDATION and "python-bridge.d.mts" in out and "conflict" in out
    assert (dest / "python-bridge.d.mts").read_text() == "// mine\n"
    code, _ = run(capsys, "frontend", "export", str(dest), "--force")
    assert code == 0
    assert (dest / "python-bridge.d.mts").read_bytes() == (dest / "python-bridge.d.ts").read_bytes()


REPO = Path(__file__).resolve().parents[2]


def test_portable_readme_points_at_the_real_build_dir() -> None:
    """TOOLING-7/DOCS-8."""
    import re

    text = (REPO / "examples" / "portable" / "README.md").read_text()
    paths = re.findall(r"examples/hello_world/dist/([^/\s]+)/run\.sh", text)
    assert paths == [slugify("hello_world")]


def test_portable_example_removes_its_temp_build(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, pinned_rt: Path
) -> None:
    """TOOLING-8: build_and_check.py leaves nothing in the temp dir."""
    import subprocess
    import sys

    tmp = tmp_path / "tmp"
    tmp.mkdir()
    env = dict(os.environ, TMPDIR=str(tmp), NEUTRALINO_RUNTIME=str(pinned_rt))
    r = subprocess.run(
        [sys.executable, str(REPO / "examples" / "portable" / "build_and_check.py")],
        env=env,
        capture_output=True,
        text=True,
        timeout=120,
    )
    assert r.returncode == 0 and "checksums OK" in r.stdout, r.stdout + r.stderr
    assert list(tmp.iterdir()) == []


def test_package_metadata_claims_only_what_is_tested() -> None:
    """TOOLING-5 and TOOLING-11."""
    import ast
    import inspect
    import re
    import tomllib

    from websockets.asyncio.client import connect

    project = tomllib.loads((REPO / "pyproject.toml").read_text())["project"]
    (dep,) = [d for d in project["dependencies"] if d.startswith("websockets")]
    m = re.fullmatch(r"websockets>=(\d+)\.(\d+)(?:,.*)?", dep)
    assert m and (int(m[1]), int(m[2])) >= (15, 0), dep  # `proxy=` arrived in 15.0
    # every keyword the transport passes exists in the installed websockets
    tree = ast.parse((REPO / "src" / "neutralino" / "transport.py").read_text())
    used = {
        kw.arg
        for node in ast.walk(tree)
        if isinstance(node, ast.Call) and isinstance(node.func, ast.Name)
        if node.func.id == "connect"
        for kw in node.keywords
    }
    assert {"proxy", "max_size", "compression"} <= used
    assert used <= set(inspect.signature(connect.__init__).parameters), used
    classifiers = project["classifiers"]
    # Supported platforms only: Linux and Windows (docs/platforms.md); macOS is not verified.
    oses = {c for c in classifiers if c.startswith("Operating System ::")}
    assert oses == {
        "Operating System :: POSIX :: Linux",
        "Operating System :: Microsoft :: Windows",
    }
    versions = {
        c.rsplit(" ", 1)[1]
        for c in classifiers
        if c.startswith("Programming Language :: Python :: 3.")
    }
    assert versions == {"3.11", "3.13"}  # the CI matrix


def test_doctor_reports_the_app_icon(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    """Spec 24 D7: doctor --project names the icon the app starts with, and
    an unusable declared icon is a validation failure with a fix."""
    from neutralino.development.doctor import _icon_check  # pyright: ignore[reportPrivateUsage]

    assert _icon_check(tmp_path) is None  # no app here: no icon line
    app = tmp_path / "app"
    assert cli.main(["init", str(app), "--template", "python-ui", "--name", "Doc"]) == 0
    capsys.readouterr()
    code, out = run(capsys, "doctor", "--json", "--project", str(app))
    icon = [c for c in json.loads(out)["checks"] if c["check"] == "icon"]
    assert icon[0]["status"] == "ok" and "512 x 512, [app].icon" in icon[0]["detail"]
    assert code in (cli.EXIT_OK, cli.EXIT_ENVIRONMENT)

    (app / "doc" / "assets" / "icon.png").write_bytes(b"not a png")
    code, out = run(capsys, "doctor", "--project", str(app))
    assert code == cli.EXIT_VALIDATION and "[FAIL] icon:" in out
    assert "512 x 512 is a good size" in out

    toml = (app / "app.toml").read_text("utf-8").replace('icon = "doc/assets/icon.png"\n', "")
    (app / "app.toml").write_text(toml, "utf-8")
    assert "generated default" in str(_icon_check(app))

    legacy = tmp_path / "legacy"
    assert cli.main(["init", str(legacy), "--name", "Old", "--template", "vanilla"]) == 0
    assert _icon_check(legacy)["status"] == "ok"  # type: ignore[index]
    (legacy / "frontend" / "icon.png").unlink()
    missing = _icon_check(legacy)
    assert missing is not None and missing["status"] == "fail" and "missing" in missing["detail"]
