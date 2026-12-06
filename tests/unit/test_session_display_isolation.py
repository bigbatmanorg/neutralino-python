"""No test reaches the desktop session it was started from: the session's
display variables are removed for the whole test run (native tests get their
private Xvfb through ``tests/support/native.py``). Found in F07: a child that
inherited ``DISPLAY`` opened a connection to the user's live display."""

from __future__ import annotations

import os
import subprocess
import sys

import pytest

SESSION_VARS = ("DISPLAY", "WAYLAND_DISPLAY", "XAUTHORITY")


@pytest.mark.skipif(os.environ.get("NEUTRALINO_TEST_WAYLAND") == "1", reason="Wayland opt-in run")
def test_tests_and_their_children_see_no_session_display() -> None:
    assert [v for v in SESSION_VARS if v in os.environ] == []
    out = subprocess.run(
        [
            sys.executable,
            "-c",
            f"import os; print([v for v in {SESSION_VARS!r} if v in os.environ])",
        ],
        capture_output=True,
        text=True,
        encoding="utf-8",
        check=True,
    ).stdout
    assert out.strip() == "[]"


@pytest.mark.skipif(os.environ.get("NEUTRALINO_TEST_WAYLAND") == "1", reason="Wayland opt-in run")
def test_no_session_socket_is_reachable_by_fallback() -> None:
    """libwayland falls back to $XDG_RUNTIME_DIR/wayland-0 and GDBus to
    $XDG_RUNTIME_DIR/bus when their variables are unset: the runtime dir is a
    private, empty one and the session bus is disabled outright."""
    runtime = os.environ.get("XDG_RUNTIME_DIR", "")
    assert runtime and not runtime.startswith("/run/user/"), runtime
    assert not [p for p in os.listdir(runtime) if p.startswith("wayland-") or p == "bus"]
    assert os.environ.get("DBUS_SESSION_BUS_ADDRESS") == "disabled:"
