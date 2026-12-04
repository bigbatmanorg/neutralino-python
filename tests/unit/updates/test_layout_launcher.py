"""Install layout: durable pointer, recovery, locks, trial/rollback and the launcher (P07.05)."""

from __future__ import annotations

import json
import os
import subprocess
import sys
import textwrap
import time
from pathlib import Path

import pytest

from neutralino.updates import _layout
from neutralino.updates._layout import (
    FileLock,
    Layout,
    LayoutError,
    Pointer,
    resolve_launch,
    set_initial,
)
from tests.unit.updates.conftest import install_version

LAUNCHER = Path(_layout.__file__)


def layout_with(tmp_path: Path, *versions: str) -> Layout:
    root = tmp_path / "install"
    for v in versions:
        install_version(root, v)
    return Layout(root)


@pytest.mark.skipif(
    sys.platform == "win32", reason="POSIX permission bits; Windows files have none"
)
def test_pointer_roundtrip_and_backup(tmp_path: Path) -> None:
    lay = layout_with(tmp_path, "1.0.0", "1.1.0")
    lay.write_pointer(Pointer(current="1.0.0"))
    lay.write_pointer(Pointer(current="1.1.0", previous="1.0.0", trial="1.1.0"))
    assert lay.read_pointer() == Pointer(current="1.1.0", previous="1.0.0", trial="1.1.0")
    assert Pointer.from_json(lay.backup_path.read_bytes()).current == "1.0.0"
    assert not [p for p in lay.root.iterdir() if p.name.endswith(".tmp")]
    assert oct(lay.pointer_path.stat().st_mode & 0o777) == "0o600"


@pytest.mark.parametrize(
    "raw",
    [b"", b"{", b"[]", b'{"schema": 2}', b'{"schema": 1, "current": "../x"}',
     b'{"schema": 1, "current": "1.0.0", "quarantined": [1]}', b"\x00" * 10],
)  # fmt: skip
def test_corrupt_pointer_detected(raw: bytes) -> None:
    with pytest.raises(LayoutError):
        Pointer.from_json(raw)


def test_managed_installer_pointer_and_lock_are_shared(tmp_path: Path) -> None:
    """P07.03's installer writes {"current","previous","pending"} under <data>/install.lock."""
    lay = layout_with(tmp_path, "1.0.0", "1.1.0")
    lay.pointer_path.write_text('{"current": "1.1.0", "previous": "1.0.0", "pending": null}\n')
    assert lay.read_pointer() == Pointer(current="1.1.0", previous="1.0.0")
    assert lay.update_lock().path == lay.root / "install.lock"
    holder = FileLock(lay.root / "install.lock")
    assert holder.acquire(timeout=0)
    try:
        assert not lay.update_lock().acquire(timeout=0.2)
    finally:
        holder.release()
    lay.write_pointer(Pointer(current="1.1.0", previous="1.0.0", trial="1.1.0"))
    doc = json.loads(lay.pointer_path.read_text())
    assert (doc["current"], doc["previous"], doc["pending"]) == ("1.1.0", "1.0.0", None)


def test_corrupt_pointer_recovers_from_backup(tmp_path: Path) -> None:
    lay = layout_with(tmp_path, "1.0.0", "1.1.0")
    lay.write_pointer(Pointer(current="1.0.0"))
    lay.write_pointer(Pointer(current="1.1.0", previous="1.0.0"))
    lay.pointer_path.write_bytes(b'{"schema": 1, "curr')  # torn write / power loss
    assert resolve_launch(lay) == "1.0.0"
    assert lay.read_pointer().current == "1.0.0"
    assert "restored the pointer" in lay.log_path.read_text()


def test_corrupt_pointer_and_backup_rebuilds_from_versions(tmp_path: Path) -> None:
    lay = layout_with(tmp_path, "1.0.0", "1.2.0", "1.10.0")
    lay.pointer_path.write_bytes(b"garbage")
    lay.backup_path.write_bytes(b"garbage")
    assert resolve_launch(lay) == "1.10.0"  # semver order, not string order


def test_missing_pointer_picks_best_and_nothing_usable_errors(tmp_path: Path) -> None:
    lay = layout_with(tmp_path, "1.0.0")
    assert resolve_launch(lay) == "1.0.0"
    empty = Layout(tmp_path / "empty")
    empty.ensure()
    with pytest.raises(LayoutError, match="no usable version"):
        resolve_launch(empty)


def test_pending_activates_as_trial_then_rollback_quarantines(tmp_path: Path) -> None:
    lay = layout_with(tmp_path, "1.0.0", "1.1.0")
    lay.write_pointer(Pointer(current="1.0.0", pending="1.1.0"))
    assert resolve_launch(lay) == "1.1.0"
    p = lay.read_pointer()
    assert (p.current, p.previous, p.pending, p.trial) == ("1.1.0", "1.0.0", None, "1.1.0")
    # never confirmed -> the next launch rolls back
    assert resolve_launch(lay) == "1.0.0"
    p = lay.read_pointer()
    assert (p.current, p.previous, p.trial, p.quarantined) == ("1.0.0", None, None, ["1.1.0"])
    assert not (lay.versions / "1.1.0").exists() and (lay.quarantine_dir / "1.1.0").is_dir()
    # a quarantined version is never activated again
    install_version(lay.root, "1.1.0")
    p.pending = "1.1.0"
    lay.write_pointer(p)
    assert resolve_launch(lay) == "1.0.0"


def test_confirmed_trial_stays(tmp_path: Path) -> None:
    from neutralino.updates import confirm_healthy

    lay = layout_with(tmp_path, "1.0.0", "1.1.0", "0.9.0")
    lay.write_pointer(Pointer(current="1.0.0", pending="1.1.0"))
    assert resolve_launch(lay) == "1.1.0"
    assert not confirm_healthy(root=lay.root, version="1.0.0")  # not the trial version
    assert confirm_healthy(root=lay.root, version="1.1.0")
    assert not confirm_healthy(root=lay.root, version="1.1.0")  # already confirmed
    assert lay.read_pointer().trial is None
    assert resolve_launch(lay) == "1.1.0"
    # pruning kept current + previous only, refreshed the root launcher
    assert sorted(p.name for p in lay.versions.iterdir()) == ["1.0.0", "1.1.0"]
    assert (lay.root / "launcher.py").read_bytes() == LAUNCHER.read_bytes()


def test_unusable_current_falls_back(tmp_path: Path) -> None:
    lay = layout_with(tmp_path, "1.0.0", "1.1.0")
    (lay.versions / "1.1.0" / "boot.py").unlink()  # missing launcher entry
    lay.write_pointer(Pointer(current="1.1.0", previous="1.0.0"))
    assert resolve_launch(lay) == "1.0.0"
    # an incomplete pending version is ignored
    lay.write_pointer(Pointer(current="1.0.0", pending="1.1.0"))
    assert resolve_launch(lay) == "1.0.0" and lay.read_pointer().pending is None


def test_broken_managed_venv_is_unusable(tmp_path: Path) -> None:
    lay = layout_with(tmp_path, "1.0.0", "1.1.0")
    (lay.versions / "1.1.0" / "venv").mkdir()  # failed dependency install: no interpreter
    assert not lay.usable("1.1.0")
    lay.write_pointer(Pointer(current="1.0.0", pending="1.1.0"))
    assert resolve_launch(lay) == "1.0.0"


def test_rollback_without_previous_keeps_current(tmp_path: Path) -> None:
    lay = layout_with(tmp_path, "1.0.0")
    lay.write_pointer(Pointer(current="1.0.0", trial="1.0.0"))
    assert resolve_launch(lay) == "1.0.0"
    assert lay.read_pointer().trial is None


def test_set_initial(tmp_path: Path) -> None:
    lay = layout_with(tmp_path, "2.0.0")
    lay.write_pointer(
        Pointer(current="1.0.0", previous="0.9.0", trial="1.0.0", quarantined=["2.0.0", "1.5.0"])
    )
    set_initial(lay, "2.0.0")
    assert lay.read_pointer() == Pointer(current="2.0.0", quarantined=["1.5.0"])
    with pytest.raises(LayoutError):
        set_initial(lay, "3.0.0")
    with pytest.raises(LayoutError):
        lay.version_dir("../../etc")


def test_file_lock_is_exclusive_across_processes(tmp_path: Path) -> None:
    path = tmp_path / "lock"
    holder = subprocess.Popen(
        [sys.executable, "-c", textwrap.dedent(f"""
            import sys, time
            sys.path.insert(0, {str(LAUNCHER.parent)!r})
            from _layout import FileLock
            from pathlib import Path
            lock = FileLock(Path({str(path)!r}))
            assert lock.acquire(timeout=5)
            print("held", flush=True)
            time.sleep(30)
        """)],
        stdout=subprocess.PIPE, text=True,
    )  # fmt: skip
    try:
        assert holder.stdout is not None and holder.stdout.readline().strip() == "held"
        lock = FileLock(path)
        t0 = time.monotonic()
        assert not lock.acquire(timeout=0.3)
        assert time.monotonic() - t0 < 5
    finally:
        holder.kill()
        holder.wait()
    assert lock.acquire(timeout=5)  # released when the holder died
    lock.release()


# ------------------------------------------------------------------ launcher


def run_launcher(root: Path, *args: str, env: dict[str, str] | None = None, timeout: float = 60):
    return subprocess.run(
        [sys.executable, "-I", str(LAUNCHER), "--app-dir", str(root), *args],
        capture_output=True, text=True, timeout=timeout, env=env,
    )  # fmt: skip


def boot_recorder(out: Path, code: int = 0) -> str:
    return textwrap.dedent(f"""
        import json, os, sys
        open({str(out)!r}, "a").write(json.dumps({{
            "argv": sys.argv[1:], "cwd": os.getcwd(), "exe": sys.executable,
            "root": os.environ.get("NEUTRALINO_UPDATE_ROOT"),
            "version": os.environ.get("NEUTRALINO_UPDATE_VERSION"),
            "isolated": sys.flags.isolated,
        }}) + "\\n")
        sys.exit({code})
    """)


def test_launcher_runs_selected_version(tmp_path: Path) -> None:
    out = tmp_path / "runs.jsonl"
    root = tmp_path / "install"
    install_version(root, "1.0.0", boot=boot_recorder(out))
    set_initial(Layout(root), "1.0.0")
    r = run_launcher(root, "--", "--flag", "a b")
    assert r.returncode == 0, r.stderr
    run = json.loads(out.read_text())
    assert run["argv"] == ["--flag", "a b"] and run["version"] == "1.0.0"
    assert run["root"] == str(root) and Path(run["cwd"]) == root / "versions" / "1.0.0"
    assert run["isolated"] == 1
    shown = json.loads(run_launcher(root, "--print").stdout)
    assert shown["version"] == "1.0.0" and shown["python"] == sys.executable


def test_launcher_honours_managed_venv(tmp_path: Path) -> None:
    root = tmp_path / "install"
    vdir = install_version(root, "1.0.0")
    py = vdir / "venv" / "bin" / "python"
    py.parent.mkdir(parents=True)
    py.symlink_to(sys.executable)
    set_initial(Layout(root), "1.0.0")
    shown = json.loads(run_launcher(root, "--print").stdout)
    assert shown["python"] == str(py)


def test_launcher_broken_version_rolls_back_next_launch(tmp_path: Path) -> None:
    out = tmp_path / "runs.jsonl"
    root = tmp_path / "install"
    install_version(root, "1.0.0", boot=boot_recorder(out))
    install_version(root, "1.1.0", boot=boot_recorder(out, code=3))
    lay = Layout(root)
    lay.write_pointer(Pointer(current="1.0.0", pending="1.1.0"))
    assert run_launcher(root).returncode == 3  # the new version crashed, never confirmed
    assert run_launcher(root).returncode == 0  # rolled back
    versions = [json.loads(line)["version"] for line in out.read_text().splitlines()]
    assert versions == ["1.1.0", "1.0.0"]
    p = lay.read_pointer()
    assert p.current == "1.0.0" and p.quarantined == ["1.1.0"]
    assert "rolling back to 1.0.0" in lay.log_path.read_text()


def test_launcher_second_copy_refused_while_running(tmp_path: Path) -> None:
    root = tmp_path / "install"
    marker = tmp_path / "started"
    install_version(
        root,
        "1.0.0",
        boot=f"import time, pathlib\npathlib.Path({str(marker)!r}).touch()\ntime.sleep(30)\n",
    )
    set_initial(Layout(root), "1.0.0")
    first = subprocess.Popen([sys.executable, "-I", str(LAUNCHER), "--app-dir", str(root)])
    try:
        deadline = time.monotonic() + 20
        while not marker.exists() and time.monotonic() < deadline:
            time.sleep(0.05)
        assert marker.exists()
        second = run_launcher(root)  # the exec'd app still holds the launch lock
        assert second.returncode == 0 and "already running" in second.stderr
        assert run_launcher(root, "--set-initial", "1.0.0").returncode == 1
    finally:
        first.kill()
        first.wait()
    assert run_launcher(root, "--print").returncode == 0


def test_launcher_usage_errors(tmp_path: Path) -> None:
    assert run_launcher(tmp_path / "nope").returncode == 4
    assert (
        subprocess.run([sys.executable, "-I", str(LAUNCHER)], capture_output=True).returncode == 2
    )
    assert run_launcher(tmp_path, "--bogus").returncode == 2
    (tmp_path / "e").mkdir()
    r = run_launcher(tmp_path / "e")
    assert r.returncode == 1 and "no usable version" in r.stderr


def test_launcher_module_entry_point(tmp_path: Path) -> None:
    root = tmp_path / "install"
    install_version(root, "1.0.0")
    r = subprocess.run(
        [sys.executable, "-m", "neutralino.updates.launcher", "--app-dir", str(root), "--print"],
        capture_output=True, text=True, timeout=60, env={**os.environ},
    )  # fmt: skip
    assert r.returncode == 0, r.stderr
    assert json.loads(r.stdout)["version"] == "1.0.0"


@pytest.mark.skipif(os.name == "nt", reason="Windows cannot unlink an open lock file")
def test_file_lock_unlinked_while_waited_on_is_not_shared(tmp_path: Path) -> None:
    """Audit R1.12 #6: uninstall unlinks install.lock; a waiter that then locks
    the unlinked file must retry on the path, or a third process could take a
    new lock file at the same time."""
    import threading

    path = tmp_path / "install.lock"
    first = FileLock(path)
    assert first.acquire(timeout=0)
    waiter = FileLock(path)
    opened = threading.Event()
    real_open = os.open

    def open_and_signal(*a, **k):  # the waiter has its fd on the old file
        fd = real_open(*a, **k)
        opened.set()
        return fd

    got: list[bool] = []
    _layout.os.open = open_and_signal  # type: ignore[assignment]
    try:
        t = threading.Thread(target=lambda: got.append(waiter.acquire(timeout=5)))
        t.start()
        assert opened.wait(5)
    finally:
        _layout.os.open = real_open  # type: ignore[assignment]
    path.unlink()  # as uninstall does, then releases
    first.release()
    t.join(10)
    assert got == [True]
    third = FileLock(path)
    try:
        assert not third.acquire(timeout=0)  # the waiter holds the lock on the real path
    finally:
        third.release()
        waiter.release()
