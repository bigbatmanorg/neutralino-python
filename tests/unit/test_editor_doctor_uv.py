"""F06-03: open_in_editor (only inside the project, $VISUAL then $EDITOR) and
the doctor's uv check (found, version, lock, Python pin)."""

from __future__ import annotations

import stat
import subprocess
import sys
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest

from neutralino.development import editor
from neutralino.development.doctor import doctor, uv_check
from neutralino.errors import ValidationError


def test_editor_command_prefers_visual_then_editor(tmp_path: Path) -> None:
    f = tmp_path / "a.py"
    assert editor.editor_argv(f, 3, {"VISUAL": "code --wait", "EDITOR": "vim"}) == [
        "code",
        "--wait",
        "-g",
        f"{f}:3",
    ]
    assert editor.editor_argv(f, 3, {"EDITOR": "nvim"}) == ["nvim", "+3", str(f)]
    assert editor.editor_argv(f, None, {"EDITOR": "kate"}) == ["kate", str(f)]
    if sys.platform.startswith("linux"):
        assert editor.editor_argv(f, 2, {}) == ["xdg-open", str(f)]


@pytest.mark.skipif(sys.platform == "win32", reason="POSIX shell script as editor")
def test_open_in_editor_starts_the_editor_detached(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    import time

    project = tmp_path / "p"
    project.mkdir()
    (project / "app.py").write_text("x = 1\n", encoding="utf-8")
    out = tmp_path / "opened.txt"
    script = tmp_path / "fake-editor"
    script.write_text(f'#!/bin/sh\necho "$@" > "{out}"\n', encoding="utf-8")
    script.chmod(script.stat().st_mode | stat.S_IEXEC)
    monkeypatch.setenv("VISUAL", str(script))
    argv = editor.open_in_editor(project, "app.py", 1)
    assert argv == [str(script), str(project / "app.py")]
    deadline = time.monotonic() + 10
    while not out.exists() or not out.read_text("utf-8"):
        assert time.monotonic() < deadline, "the editor did not run"
        time.sleep(0.02)
    assert out.read_text("utf-8").strip() == str(project / "app.py")


def test_open_in_editor_refusals(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    project = tmp_path / "p"
    project.mkdir()
    (tmp_path / "outside.py").write_text("", encoding="utf-8")
    (project / "a.py").write_text("", encoding="utf-8")
    with pytest.raises(ValidationError):
        editor.open_in_editor(project, "../outside.py")
    with pytest.raises(ValidationError):
        editor.open_in_editor(project, str(tmp_path / "outside.py"))
    with pytest.raises(FileNotFoundError):
        editor.open_in_editor(project, "missing.py")
    with pytest.raises(ValidationError):
        editor.open_in_editor(project, "a.py", 0)
    monkeypatch.setenv("VISUAL", "no-such-editor-xyz")
    with pytest.raises(FileNotFoundError, match="VISUAL or EDITOR"):
        editor.open_in_editor(project, "a.py")


class _Started:
    """Records what open_in_editor starts; nothing runs (no display used)."""

    def __init__(self, monkeypatch: pytest.MonkeyPatch, platform: str, verbs: set[str]) -> None:
        self.startfile: list[tuple[str, str | None]] = []
        self.popen: list[list[str]] = []
        for var in ("VISUAL", "EDITOR"):
            monkeypatch.delenv(var, raising=False)
        monkeypatch.setattr(editor, "sys", SimpleNamespace(platform=platform))
        monkeypatch.setattr(editor.os, "startfile", self._startfile, raising=False)
        monkeypatch.setattr(editor, "shutil", SimpleNamespace(which=lambda name: f"/bin/{name}"))
        monkeypatch.setattr(
            editor,
            "subprocess",
            SimpleNamespace(Popen=self._popen, DEVNULL=subprocess.DEVNULL),
        )
        self.verbs = verbs

    def _startfile(self, path: object, operation: str | None = None) -> None:
        self.startfile.append((str(path), operation))
        if operation not in self.verbs:
            raise OSError(f"no {operation!r} verb")

    def _popen(self, argv: list[str], **_: Any) -> Any:
        self.popen.append(argv)
        return SimpleNamespace(wait=lambda: 0)


@pytest.mark.parametrize("name", ["app.py", "setup.bat", "tool.cmd", "prog.exe"])
def test_windows_default_editor_uses_the_edit_verb_never_open(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, name: str
) -> None:
    (tmp_path / name).write_text("x", encoding="utf-8")
    started = _Started(monkeypatch, "win32", {"edit"})
    assert editor.open_in_editor(tmp_path, name) == []
    assert started.startfile == [(str(tmp_path / name), "edit")] and not started.popen


def test_windows_without_an_edit_verb_falls_back_to_notepad(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    (tmp_path / "prog.exe").write_text("x", encoding="utf-8")
    started = _Started(monkeypatch, "win32", set())
    target = str(tmp_path / "prog.exe")
    assert editor.open_in_editor(tmp_path, "prog.exe") == ["notepad.exe", target]
    assert started.startfile == [(target, "edit")]  # never the default "open" verb
    assert started.popen == [["notepad.exe", target]]


def test_macos_default_editor_is_the_text_editor_not_open(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    (tmp_path / "run.command").write_text("x", encoding="utf-8")
    started = _Started(monkeypatch, "darwin", set())
    target = str(tmp_path / "run.command")
    assert editor.open_in_editor(tmp_path, "run.command") == ["open", "-t", target]
    assert started.popen == [["open", "-t", target]] and not started.startfile


def test_uv_check_missing_and_project_state(tmp_path: Path) -> None:
    missing = uv_check(None, uv=str(tmp_path / "no-uv"))
    assert missing["status"] == "fail" and "does not run" in missing["detail"]
    import shutil

    if shutil.which("uv") is None:
        pytest.skip("uv is not installed")
    plain = uv_check()
    assert plain["status"] == "ok" and plain["detail"].startswith("uv ")
    (tmp_path / "pyproject.toml").write_text("[project]\nname='x'\n", encoding="utf-8")
    bare = uv_check(tmp_path)
    assert bare["status"] == "warn" and "no uv.lock" in bare["detail"]
    assert "no .python-version" in bare["detail"]
    (tmp_path / "uv.lock").write_text("", encoding="utf-8")
    (tmp_path / ".python-version").write_text("3.13\n", encoding="utf-8")
    good = uv_check(tmp_path)
    assert good["status"] == "ok" and "Python pin 3.13" in good["detail"]


def test_uv_not_on_path_is_a_warning(monkeypatch: pytest.MonkeyPatch) -> None:
    import shutil

    monkeypatch.setattr(shutil, "which", lambda name: None)
    check = uv_check()
    assert check["status"] == "warn" and "not found" in check["detail"]
    assert any(c["check"] == "uv" for c in doctor()["checks"])


@pytest.mark.parametrize("case", ["not-utf8", "unreadable"])
def test_uv_check_survives_an_unreadable_python_pin(tmp_path: Path, case: str) -> None:
    import os
    import shutil

    if shutil.which("uv") is None:
        pytest.skip("uv is not installed")
    if case == "unreadable" and (sys.platform == "win32" or os.geteuid() == 0):
        pytest.skip("POSIX permissions as a normal user")
    (tmp_path / "pyproject.toml").write_text("[project]\nname='x'\n", encoding="utf-8")
    (tmp_path / "uv.lock").write_text("", encoding="utf-8")
    target = tmp_path / ".python-version"
    target.write_bytes(b"\xff\xfe3.13\n" if case == "not-utf8" else b"3.13\n")
    if case == "unreadable":
        target.chmod(0)
    check = uv_check(tmp_path)
    assert check["status"] == "warn"
    assert ".python-version is not readable" in check["detail"]


@pytest.mark.skipif(sys.platform == "win32", reason="POSIX shell script as editor")
def test_open_in_editor_reaps_the_editor(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    import subprocess
    import time

    project = tmp_path / "p"
    project.mkdir()
    (project / "app.py").write_text("x = 1\n", encoding="utf-8")
    script = tmp_path / "quick-editor"
    script.write_text("#!/bin/sh\nexit 0\n", encoding="utf-8")
    script.chmod(script.stat().st_mode | stat.S_IEXEC)
    monkeypatch.setenv("VISUAL", str(script))
    started: list[subprocess.Popen[Any]] = []
    real = subprocess.Popen

    def spy(*a: Any, **kw: Any) -> subprocess.Popen[Any]:
        p = real(*a, **kw)
        started.append(p)
        return p

    monkeypatch.setattr(subprocess, "Popen", spy)
    editor.open_in_editor(project, "app.py")
    deadline = time.monotonic() + 10
    while started[0].returncode is None:  # set only by the reaper's wait()
        assert time.monotonic() < deadline, "the editor was never reaped"
        time.sleep(0.02)
    assert started[0].returncode == 0
