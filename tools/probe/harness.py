"""Shared helpers for the P00 runtime probes.

These probes run the real pinned Neutralino binary inside a private Xvfb
display and record what actually travels over the wire. They deliberately do
not use the SDK: the SDK is built on what these probes establish.
"""

from __future__ import annotations

import atexit
import contextlib
import json
import os
import re
import resource
import shutil
import signal
import subprocess
import tempfile
import time
from collections.abc import Iterator
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

REPO = Path(__file__).resolve().parents[2]
BINARY = REPO / ".upstream" / "core-bin" / "neutralino-linux_x64"
CLIENT_JS = REPO / ".upstream" / "dl" / "neutralino.js"


@dataclass
class Xvfb:
    display: str
    proc: subprocess.Popen[bytes]

    def stop(self) -> None:
        if self.proc.poll() is None:
            self.proc.terminate()
            try:
                self.proc.wait(5)
            except subprocess.TimeoutExpired:
                self.proc.kill()
                self.proc.wait(5)


@contextlib.contextmanager
def xvfb() -> Iterator[Xvfb]:
    r, w = os.pipe()
    proc = subprocess.Popen(
        ["Xvfb", "-displayfd", str(w), "-screen", "0", "1280x1024x24", "-nolisten", "tcp"],
        pass_fds=(w,),
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
    )
    os.close(w)
    with os.fdopen(r) as f:
        num = f.readline().strip()
    x = Xvfb(display=f":{num}", proc=proc)
    try:
        yield x
    finally:
        x.stop()


def no_core_dumps() -> None:
    """Child pre-exec hook: never hand a runtime crash to the desktop's crash handler."""
    resource.setrlimit(resource.RLIMIT_CORE, (0, 0))


def crash_probes_allowed() -> bool:
    return os.environ.get("NEU_PROBE_ALLOW_CRASH") == "1"


# Headless probes run in browser mode, which binds 127.0.0.1. Cloud mode binds
# 0.0.0.0 (upstream neuserver.cpp, not configurable) and would expose the
# native API and the unconsumed one-time token to the network (SECURITY-11):
# no probe uses it. Browser mode launches a browser through xdg-open, so
# children get no-op stubs for the desktop openers first on PATH.
HEADLESS_MODE = "browser"
_OPENERS = ("xdg-open", "gio", "kde-open", "kde-open5", "gnome-open", "sensible-browser")
_stub_dir: Path | None = None


def _opener_stubs() -> Path:
    global _stub_dir
    if _stub_dir is None:
        d = Path(tempfile.mkdtemp(prefix="neu-probe-stubs-"))
        d.chmod(0o700)
        for name in _OPENERS:
            f = d / name
            f.write_text(
                "#!/bin/sh\n# probe stub: never open the developer's browser\nexit 0\n",
                encoding="utf-8",
                newline="\n",
            )
            f.chmod(0o700)
        atexit.register(shutil.rmtree, d, True)
        _stub_dir = d
    return _stub_dir


def child_env(display: str, extra: dict[str, str] | None = None) -> dict[str, str]:
    env = {k: v for k, v in os.environ.items() if k not in {"WAYLAND_DISPLAY", "DISPLAY"}}
    env["PATH"] = f"{_opener_stubs()}:{env.get('PATH', '/usr/bin:/bin')}"
    env["DISPLAY"] = display
    env["GDK_BACKEND"] = "x11"
    env.pop("DBUS_SESSION_BUS_ADDRESS", None)
    if extra:
        env.update(extra)
    return env


@dataclass
class App:
    root: Path
    config: dict[str, Any]
    proc: subprocess.Popen[bytes] | None = None
    stdout_path: Path = field(default_factory=Path)
    stderr_path: Path = field(default_factory=Path)

    @property
    def auth_file(self) -> Path:
        return self.root / ".tmp" / "auth_info.json"

    def write(self) -> None:
        (self.root / "resources").mkdir(parents=True, exist_ok=True)
        (self.root / "neutralino.config.json").write_text(
            json.dumps(self.config, indent=2), encoding="utf-8", newline="\n"
        )
        (self.root / "resources" / "index.html").write_text(
            "<!doctype html><html><head><meta charset='utf-8'><title>probe</title>"
            "<script src='/neutralino.js'></script></head><body>probe"
            "<script>Neutralino.init();</script></body></html>",
            encoding="utf-8",
            newline="\n",
        )
        shutil.copy(CLIENT_JS, self.root / "resources" / "neutralino.js")
        shutil.copy(BINARY, self.root / "neutralino-linux_x64")
        (self.root / "neutralino-linux_x64").chmod(0o755)

    def start(self, env: dict[str, str], args: list[str] | None = None) -> None:
        self.stdout_path = self.root / "runtime.stdout"
        self.stderr_path = self.root / "runtime.stderr"
        out = self.stdout_path.open("wb")
        err = self.stderr_path.open("wb")
        self.proc = subprocess.Popen(
            [str(self.root / "neutralino-linux_x64"), f"--path={self.root}", *(args or [])],
            cwd=self.root,
            env=env,
            stdin=subprocess.DEVNULL,
            stdout=out,
            stderr=err,
            start_new_session=True,
            preexec_fn=no_core_dumps,
        )
        out.close()
        err.close()

    def wait_auth(self, timeout: float = 15.0) -> dict[str, Any]:
        deadline = time.monotonic() + timeout
        while time.monotonic() < deadline:
            assert self.proc is not None
            if self.proc.poll() is not None:
                raise RuntimeError(f"runtime exited early: {self.proc.returncode}")
            try:
                data = json.loads(self.auth_file.read_text(encoding="utf-8"))
                if isinstance(data, dict):
                    return data  # type: ignore[return-value]
            except (OSError, ValueError):
                pass
            time.sleep(0.05)
        raise TimeoutError("auth file not written")

    def stop(self) -> int | None:
        if self.proc is None:
            return None
        if self.proc.poll() is None:
            os.killpg(self.proc.pid, signal.SIGTERM)
            try:
                self.proc.wait(5)
            except subprocess.TimeoutExpired:
                os.killpg(self.proc.pid, signal.SIGKILL)
                self.proc.wait(5)
        return self.proc.returncode


def base_config(**overrides: Any) -> dict[str, Any]:
    cfg: dict[str, Any] = {
        "applicationId": "org.neutralinopython.probe",
        "version": "1.0.0",
        "defaultMode": "window",
        "port": 0,
        "documentRoot": "/resources/",
        "url": "/",
        "enableServer": True,
        "enableNativeAPI": True,
        "enableExtensions": True,
        "exportAuthInfo": True,
        "tokenSecurity": "one-time",
        "logging": {"enabled": True, "writeToLogFile": False},
        "extensions": [{"id": "org.neutralinopython.probe.backend"}],
        "modes": {"window": {"title": "probe", "width": 400, "height": 300}},
        "cli": {"binaryName": "neutralino", "resourcesPath": "/resources/"},
    }
    cfg.update(overrides)
    return cfg


@contextlib.contextmanager
def temp_root(prefix: str = "neu-probe-") -> Iterator[Path]:
    d = Path(tempfile.mkdtemp(prefix=prefix))
    d.chmod(0o700)
    try:
        yield d
    finally:
        shutil.rmtree(d, ignore_errors=True)


class Redactor:
    """Replaces secrets and machine-specific values in captured text."""

    def __init__(self) -> None:
        import getpass
        import socket

        self.subs: list[tuple[str, str]] = []
        self.add(getpass.getuser() + "@", "<USER>@")
        self.add("@" + socket.gethostname(), "@<HOST>")
        self.add(str(Path.home()), "<HOME>")

    def add(self, value: object, placeholder: str) -> None:
        s = str(value)
        if s and s not in {"0", "1"}:
            self.subs.append((s, placeholder))

    def text(self, s: str) -> str:
        for value, placeholder in sorted(self.subs, key=lambda p: -len(p[0])):
            s = s.replace(value, placeholder)
        s = re.sub(r"\b[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}\b", "<UUID>", s)
        return s

    def obj(self, o: Any) -> Any:
        numeric = {v: ph for v, ph in self.subs if v.isdigit()}
        if isinstance(o, dict):
            return {self.text(str(k)): self.obj(v) for k, v in o.items()}  # type: ignore[union-attr]
        if isinstance(o, list):
            return [self.obj(v) for v in o]  # type: ignore[union-attr]
        if isinstance(o, str):
            return self.text(o)
        if isinstance(o, int) and not isinstance(o, bool) and str(o) in numeric:
            return numeric[str(o)]
        return o
