"""The portable build's ``run.bat`` under the real ``cmd.exe`` (Windows only).

``run.bat`` is fixed text (``development.packaging._LAUNCHER_BAT``); here it starts a stand-in
``boot.py`` that records which interpreter ran it, its arguments and then exits
with a chosen status. Python installed by uv, winget or the Microsoft Store has
no ``py`` launcher, so ``run.bat`` must also work with ``%PYTHON%`` or a plain
``python`` on PATH, like ``run.sh`` does with ``$PYTHON`` / ``python3``.
"""

from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

from neutralino.development.packaging import _LAUNCHER_BAT

pytestmark = pytest.mark.skipif(os.name != "nt", reason="cmd.exe launcher")

BOOT = """import json, os, sys
with open(os.environ["RESULT_FILE"], "w", encoding="utf-8") as f:
    json.dump({"argv": sys.argv[1:], "via": os.environ.get("VIA", "")}, f)
raise SystemExit(int(os.environ.get("EXIT_WITH", "0")))
"""


def _build(tmp: Path) -> Path:
    out = tmp / "dist dir"
    out.mkdir()
    (out / "run.bat").write_text(_LAUNCHER_BAT, encoding="utf-8")
    (out / "boot.py").write_text(BOOT, encoding="utf-8")
    return out


def _shim(directory: Path, name: str, via: str) -> None:
    directory.mkdir(parents=True, exist_ok=True)
    # A .bat stand-in for py.exe/python.exe: marks which one ran, drops "-3".
    body = f'@echo off\nset VIA={via}\nif "%~1"=="-3" shift\n"{sys.executable}" %1 %2 %3 %4 %5 %6\n'
    (directory / f"{name}.bat").write_text(body, encoding="utf-8")


def _run(out: Path, tmp: Path, path: list[Path], **extra: str) -> tuple[int, dict[str, object]]:
    result = tmp / "result.json"
    result.unlink(missing_ok=True)
    system32 = Path(os.environ["SYSTEMROOT"]) / "System32"  # where.exe; no py.exe there
    env = {
        "SystemRoot": os.environ["SYSTEMROOT"],
        "ComSpec": os.environ["COMSPEC"],
        "PATH": os.pathsep.join(str(p) for p in [*path, system32]),
        "PATHEXT": ".COM;.EXE;.BAT;.CMD",
        "RESULT_FILE": str(result),
        **extra,
    }
    r = subprocess.run(
        [str(out / "run.bat"), "one", "two words"],
        env=env, capture_output=True, text=True, timeout=60,
    )  # fmt: skip
    data = json.loads(result.read_text(encoding="utf-8")) if result.is_file() else {}
    assert result.is_file(), r.stdout + r.stderr
    return r.returncode, data


def test_run_bat_uses_PYTHON_when_set(tmp_path: Path) -> None:
    out = _build(tmp_path)
    _shim(tmp_path / "py", "py", "py")
    code, data = _run(out, tmp_path, [tmp_path / "py"], PYTHON=sys.executable, VIA="PYTHON")
    assert code == 0
    assert data == {"argv": ["one", "two words"], "via": "PYTHON"}


def test_run_bat_prefers_the_py_launcher(tmp_path: Path) -> None:
    out = _build(tmp_path)
    _shim(tmp_path / "py", "py", "py")
    _shim(tmp_path / "python", "python", "python")
    code, data = _run(out, tmp_path, [tmp_path / "py", tmp_path / "python"])
    assert (code, data["via"]) == (0, "py")


def test_run_bat_falls_back_to_python_without_the_py_launcher(tmp_path: Path) -> None:
    out = _build(tmp_path)
    _shim(tmp_path / "python", "python", "python")
    code, data = _run(out, tmp_path, [tmp_path / "python"])
    assert code == 0
    assert data == {"argv": ["one", "two words"], "via": "python"}


def test_run_bat_returns_the_app_exit_status(tmp_path: Path) -> None:
    out = _build(tmp_path)
    code, _ = _run(out, tmp_path, [], PYTHON=sys.executable, EXIT_WITH="7")
    assert code == 7


def test_run_bat_is_still_fixed_text() -> None:
    assert "%~dp0boot.py" in _LAUNCHER_BAT and "setlocal DisableDelayedExpansion" in _LAUNCHER_BAT
    assert shutil.which("cmd.exe") is not None


def test_run_bat_accepts_a_quoted_PYTHON(tmp_path: Path) -> None:
    # set PYTHON="C:\Program Files\Python\python.exe" keeps the quotes in the value.
    out = _build(tmp_path)
    code, data = _run(out, tmp_path, [], PYTHON=f'"{sys.executable}"', VIA="PYTHON")
    assert (code, data["via"]) == (0, "PYTHON")
