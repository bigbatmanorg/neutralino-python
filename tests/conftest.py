"""Shared pytest configuration.

Native tests (marker ``native``) run the pinned runtime under a private Xvfb
display started once per session. They are skipped, and reported as skipped,
when the binary or Xvfb is unavailable. After the session the harness checks
that no process of this session (descendants of this pytest process, or
processes carrying this session's sandbox paths) is still alive.

SIGTERM is turned into KeyboardInterrupt so fixture finalizers still stop the
runtimes and remove the sandboxes; Xvfb and harness runtimes also die with
this process on SIGKILL (PR_SET_PDEATHSIG). Stale harness directories of
earlier, killed sessions are removed at session start, only with proof of
ownership (tests/support/native.py ``sweep_stale_dirs``).

``NEUTRALINO_RECORD_RESULTS=<file>`` records every test with the worst outcome
of its setup/call/teardown phases (passed, failed, error, skipped, xfailed,
xpassed, incomplete) plus the command line, git commit, interpreter and
platform of the run (spec 09: record actual commands, versions, OS/arch).
"""

from __future__ import annotations

import contextlib
import json
import os
import platform
import shutil
import signal
import subprocess
import sys
import threading
import time
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import pytest

from tests.support import native

REPO = Path(__file__).resolve().parents[1]


SESSION_DISPLAY_VARS = ("DISPLAY", "WAYLAND_DISPLAY", "XAUTHORITY")


@pytest.fixture(scope="session", autouse=True)
def _no_session_display(tmp_path_factory: pytest.TempPathFactory) -> Iterator[None]:
    """No test, and nothing a test starts, reaches the desktop session the run
    was started from: its display variables are removed, the session bus is
    disabled, and XDG_RUNTIME_DIR is a private empty folder (libwayland and
    GDBus fall back to $XDG_RUNTIME_DIR/wayland-0 and /bus). Native tests use
    their private Xvfb. The opt-in live Wayland smoke keeps the session."""
    if os.environ.get("NEUTRALINO_TEST_WAYLAND") == "1":
        yield
        return
    runtime = tmp_path_factory.mktemp("xdg-runtime")
    runtime.chmod(0o700)
    with pytest.MonkeyPatch.context() as mp:
        for name in SESSION_DISPLAY_VARS:
            mp.delenv(name, raising=False)
        mp.setenv("DBUS_SESSION_BUS_ADDRESS", "disabled:")
        mp.setenv("XDG_RUNTIME_DIR", str(runtime))
        yield


@pytest.fixture(scope="session", autouse=True)
def _private_icon_cache(tmp_path_factory: pytest.TempPathFactory) -> Iterator[None]:
    """Nothing a test starts writes to the user's cache: generated icons of
    applications in this process go to a test directory, and every process
    (this one and its subprocesses) gets a private package cache through
    NEUTRALINO_PYTHON_CACHE. Tests that need another cache set their own."""
    cache = tmp_path_factory.mktemp("icon-cache")
    with pytest.MonkeyPatch.context() as mp:
        mp.setattr("neutralino.application.icon_cache_dir", lambda: cache)
        mp.setenv("NEUTRALINO_PYTHON_CACHE", str(tmp_path_factory.mktemp("package-cache")))
        yield


def _native_unavailable() -> str | None:
    if os.environ.get("NEUTRALINO_SKIP_NATIVE") == "1":
        return "NEUTRALINO_SKIP_NATIVE=1"
    if shutil.which("Xvfb") is None:
        return "Xvfb not installed"
    if native.binary_path() is None:
        return "pinned runtime binary missing (run tools/fetch_upstream.py)"
    return None


def pytest_collection_modifyitems(config: pytest.Config, items: list[pytest.Item]) -> None:
    reason = _native_unavailable()
    wayland = os.environ.get("NEUTRALINO_TEST_WAYLAND") == "1"
    for item in items:
        if reason and "native" in item.keywords:
            item.add_marker(pytest.mark.skip(reason=f"native: {reason}"))
        if "wayland" in item.keywords and not wayland:
            item.add_marker(
                pytest.mark.skip(reason="live Wayland smoke is opt-in (NEUTRALINO_TEST_WAYLAND=1)")
            )


@pytest.fixture(scope="session")
def sandbox() -> Iterator[native.Sandbox]:
    with native.sandbox() as sb:
        yield sb


@pytest.fixture(scope="session")
def runtime_bin(sandbox: native.Sandbox) -> Path:
    """An executable copy of the pinned binary inside the sandbox."""
    src = native.binary_path()
    assert src is not None
    target = sandbox.home / "bin" / native.binary_member()
    if not target.exists():
        target.parent.mkdir(exist_ok=True)
        shutil.copy(src, target)
        target.chmod(0o700)
    return target


def _sigterm_to_interrupt(signum: int, frame: Any) -> None:
    raise KeyboardInterrupt(f"signal {signum}")


_previous_sigterm: Any = None


def pytest_configure(config: pytest.Config) -> None:
    # Registered here as well as in pyproject so --strict-markers accepts it
    # in any invocation (EVIDENCE-5).
    config.addinivalue_line(
        "markers",
        "route_only(*ids, reason): the test only shows these inventory routes answer on the "
        "real runtime, not their behaviour (coverage verdict at most native-route-exercised)",
    )
    global _previous_sigterm
    if threading.current_thread() is threading.main_thread() and hasattr(signal, "SIGTERM"):
        # Default SIGTERM skips every finally block: Xvfb, runtimes and the
        # sandbox would survive (EVIDENCE-1). KeyboardInterrupt runs them.
        _previous_sigterm = signal.signal(signal.SIGTERM, _sigterm_to_interrupt)
    if not getattr(config, "workerinput", None):
        native.sweep_stale_dirs()
    # Children inherit this: a runtime crash never reaches the desktop's crash handler.
    try:
        import resource
    except ImportError:  # Windows
        return

    resource.setrlimit(resource.RLIMIT_CORE, (0, 0))


def pytest_unconfigure(config: pytest.Config) -> None:
    if (
        _previous_sigterm is not None
        and threading.current_thread() is threading.main_thread()
        and signal.getsignal(signal.SIGTERM) is _sigterm_to_interrupt
    ):
        signal.signal(signal.SIGTERM, _previous_sigterm)


def pytest_sessionfinish(session: pytest.Session, exitstatus: int) -> None:
    leaks = native.leaked_processes()
    if leaks:
        print("\nLEAKED PROCESSES:\n" + "\n".join(leaks))
        session.exitstatus = pytest.ExitCode.TESTS_FAILED
    if getattr(session.config, "workerinput", None) is None:  # xdist workers never write
        _write_results(int(session.exitstatus))


# ------------------------------------------------------------ result recorder
# Worst outcome first wins; only a passed *call* phase can make a test pass.
_RANK = {"passed": 0, "skipped": 1, "xfailed": 1, "xpassed": 2, "failed": 3, "error": 4}


def phase_outcome(when: str, outcome: str, wasxfail: bool) -> str | None:
    """The recorded outcome one report phase contributes (None: nothing yet)."""
    if outcome == "failed":
        return "failed" if when == "call" else "error"
    if outcome == "skipped":
        return "xfailed" if wasxfail else "skipped"
    if when != "call":
        return None  # setup/teardown passing proves nothing about the test
    return "xpassed" if wasxfail else "passed"


def fold_outcome(prev: str | None, new: str | None) -> str | None:
    if new is None:
        return prev
    if prev is None:
        return new
    return new if _RANK[new] > _RANK[prev] else prev


def final_outcome(outcome: str | None) -> str:
    """A test whose call phase never reported (interrupted) is ``incomplete``."""
    return outcome if outcome is not None else "incomplete"


_RESULTS: dict[str, dict[str, Any]] = {}


def _category(item: pytest.Item) -> str:
    category = "unit"
    parts = Path(str(item.fspath)).parts
    for c in ("unit", "protocol", "integration", "e2e", "frontend"):
        if c in parts:
            category = c
    if "native" in item.keywords:
        category = "native"
    if "wayland" in item.keywords:
        category = "wayland"
    if "frontend" in item.keywords:
        category = "frontend"
    return category


@pytest.hookimpl(hookwrapper=True)
def pytest_runtest_makereport(item: pytest.Item, call: pytest.CallInfo[None]) -> Iterator[None]:
    outcome = yield
    report = outcome.get_result()  # type: ignore[attr-defined]
    entry = _RESULTS.get(item.nodeid)
    if entry is None:
        covers: list[str] = []
        for m in item.iter_markers("covers"):
            covers.extend(m.args)
        entry = {
            "nodeid": item.nodeid,
            "category": _category(item),
            "outcome": None,
            "skip_reason": None,
            "covers": covers,
            "route_only": {},
            "duration": 0.0,
        }
        _RESULTS[item.nodeid] = entry
    wasxfail = hasattr(report, "wasxfail")
    entry["outcome"] = fold_outcome(
        entry["outcome"], phase_outcome(report.when, report.outcome, wasxfail)
    )
    if report.skipped and not wasxfail and isinstance(report.longrepr, tuple):
        entry["skip_reason"] = report.longrepr[2]
    if wasxfail:
        entry["xfail_reason"] = str(report.wasxfail) or None
    # Markers added at runtime (request.node.add_marker) are seen here too.
    for m in item.iter_markers("route_only"):
        reason = str(m.kwargs.get("reason", "")) or "route only"
        for cid in m.args:
            entry["route_only"][cid] = reason
    entry["duration"] = round(entry["duration"] + report.duration, 3)
    # Under pytest-xdist this hook runs in the worker: the entry travels to the
    # controller on the report (user_properties are serialised) and is recorded
    # there by pytest_runtest_logreport.
    report.user_properties.append(("neutralino_result", dict(entry)))


def pytest_runtest_logreport(report: pytest.TestReport) -> None:
    for key, value in report.user_properties:
        if key == "neutralino_result":
            _RESULTS[report.nodeid] = dict(value)


def _git(*args: str) -> str | None:
    try:
        r = subprocess.run(
            ["git", *args], cwd=REPO, capture_output=True, text=True, timeout=10, check=False
        )
    except (OSError, subprocess.SubprocessError):
        return None
    return r.stdout.strip() if r.returncode == 0 else None


def run_metadata() -> dict[str, Any]:
    """How and where this run was made (read-only git queries)."""
    dirty = None
    try:
        r = subprocess.run(
            ["git", "diff", "--quiet", "HEAD", "--"], cwd=REPO, capture_output=True, timeout=10
        )
        dirty = {0: False, 1: True}.get(r.returncode)
    except (OSError, subprocess.SubprocessError):
        pass
    webkit = None
    if shutil.which("dpkg-query"):
        with contextlib.suppress(OSError, subprocess.SubprocessError):
            webkit = (
                subprocess.run(
                    ["dpkg-query", "-W", "-f", "${Version}", "libwebkit2gtk-4.1-0"],
                    capture_output=True,
                    text=True,
                    timeout=10,
                    check=False,
                ).stdout.strip()
                or None
            )
    return {
        "command": [redact_path(a) for a in sys.argv],
        "cwd": redact_path(os.getcwd()),
        "git_commit": _git("rev-parse", "HEAD"),
        "git_dirty": dirty,
        "python": {
            "version": platform.python_version(),
            "implementation": platform.python_implementation(),
            "executable": redact_path(sys.executable),
        },
        "platform": {
            "system": platform.system(),
            "release": platform.release(),
            "machine": platform.machine(),
            "platform": platform.platform(),
        },
        "webkitgtk": webkit,
        "mode": {
            "native": _native_unavailable() is None,
            "native_skip_reason": _native_unavailable(),
            "wayland": os.environ.get("NEUTRALINO_TEST_WAYLAND") == "1",
        },
    }


REPO_ROOT = Path(__file__).resolve().parents[1]


def redact_path(value: str, repo: Path = REPO_ROOT, home: str | None = None) -> str:
    """Record paths without the developer's user name: repository paths are
    made relative (``./...``), other paths under the home directory start
    with ``~``. Committed reports carry no user or host names."""
    home = home if home is not None else os.path.expanduser("~")
    root = str(repo)
    if value == root or value.startswith(root + os.sep):
        return "." + value[len(root) :]
    if home and home != os.sep and (value == home or value.startswith(home + os.sep)):
        return "~" + value[len(home) :]
    user = os.path.basename(home.rstrip(os.sep)) if home else ""
    if len(user) > 2 and user in value:  # e.g. a private venv under /tmp/<...user...>/
        return value.replace(user, "<user>")
    return value


def _write_results(exitstatus: int) -> None:
    target = os.environ.get("NEUTRALINO_RECORD_RESULTS")
    if not target:
        return
    results = []
    for entry in _RESULTS.values():
        row = dict(entry)
        row["outcome"] = final_outcome(entry["outcome"])
        results.append(row)
    out = Path(target)
    out.parent.mkdir(parents=True, exist_ok=True)
    run = {
        "recorded_at": time.strftime("%Y-%m-%dT%H:%M:%S%z"),
        "exit_status": int(exitstatus),
        **run_metadata(),
    }
    runs = [run]
    if os.environ.get("NEUTRALINO_RECORD_MERGE") == "1" and out.exists():
        # The gate's second (serial) pass: add to the first pass's record.
        prev = json.loads(out.read_text())
        runs = [*prev.get("runs", [{k: v for k, v in prev.items() if k != "results"}]), run]
        mine = {r["nodeid"] for r in results}
        results = [r for r in prev["results"] if r["nodeid"] not in mine] + results
    out.write_text(
        json.dumps(
            {
                **run,
                "exit_status": max(int(r["exit_status"]) for r in runs),
                "runs": runs,
                "results": results,
            },
            indent=1,
        )
        + "\n"
    )
