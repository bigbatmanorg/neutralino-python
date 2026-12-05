"""ui.LogViewer: Python API, the logState prop and the log_query RPC (F02C wire v1)."""

from __future__ import annotations

import asyncio
import sys
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import pytest

from neutralino import ui
from neutralino.errors import RpcError, ValidationError
from neutralino.ui._session import WindowSession  # pyright: ignore[reportPrivateUsage]
from neutralino.ui.components._logviewer import LogViewerRuntime

ENDPOINT = object()
PY = sys.executable


def test_log_viewer_is_the_runtime_with_the_generated_contract() -> None:
    assert issubclass(ui.LogViewer, LogViewerRuntime) and "max_records" in ui.LogViewer.PROPS


def test_log_records_retention_and_clear() -> None:
    v = ui.LogViewer(max_records=100)
    for i in range(130):
        v.log(f"m{i}", level="warning" if i % 2 else "info", source="app")
    assert (v.total, v.dropped) == (100, 30)
    warnings = v.records(levels=["warning"])
    assert len(warnings) == 50 and warnings[0]["message"] == "m31"
    assert len(v.records()) == 100  # more than one 500-row page is not needed here
    v.clear_records()
    assert (v.total, v.dropped) == (0, 0)


def test_records_reads_past_one_page() -> None:
    v = ui.LogViewer(max_records=2000)
    v.extend({"message": str(i)} for i in range(1200))
    assert [r["message"] for r in v.records()] == [str(i) for i in range(1200)]


def test_redaction_and_bad_records() -> None:
    v = ui.LogViewer()
    v.redact(r"token=\w+")
    v.log("login token=abc123 ok")
    assert v.records()[0]["message"] == "login [redacted] ok"
    with pytest.raises(ValidationError):
        v.log("x", level="fatal")  # type: ignore[arg-type]
    with pytest.raises(ValidationError):
        v.extend([{"message": "ok"}, {"message": 3}])
    assert v.total == 1  # nothing of the refused batch was stored


def test_export_writes_the_filtered_records(tmp_path: Path) -> None:
    v = ui.LogViewer()
    v.log("one", source="a")
    v.log("two", level="error", source="b")
    target = tmp_path / "errors.log"
    assert v.export(target, levels=["error"]) == 1
    assert target.read_text("utf-8").endswith(" error b: two\n")
    assert [p.name for p in tmp_path.iterdir()] == ["errors.log"]  # no temp file left


def test_attach_reads_stdout_and_stderr_lines(tmp_path: Path) -> None:
    from neutralino.process import ProcessSession

    code = (
        "import sys\n"
        "print('out 1'); sys.stdout.flush()\n"
        "print('err 1', file=sys.stderr); sys.stderr.flush()\n"
        "sys.stdout.write('partial'); sys.stdout.flush()\n"
    )
    v = ui.LogViewer()
    with ProcessSession([PY, "-c", code], cwd=tmp_path) as s:
        s.start()
        thread = v.attach(s)
        thread.join(30)
        assert not thread.is_alive()
    got = {(r["source"], r["level"], r["message"]) for r in v.records()}
    assert got == {
        ("stdout", "info", "out 1"),
        ("stderr", "error", "err 1"),
        ("stdout", "info", "partial"),
    }
    assert [r["message"] for r in v.records(sources=["stderr"])] == ["err 1"]
    with pytest.raises(ValidationError):
        v.attach("not a session")  # type: ignore[arg-type]


class Mounted:
    def __init__(self, loop: asyncio.AbstractEventLoop, monkeypatch: pytest.MonkeyPatch) -> None:
        self.app = ui.AsyncApplication(title="t")
        self.core = self.app._core
        self.session: WindowSession = self.core.main
        with self.app.page("/"):
            self.viewer = ui.LogViewer(max_records=100)
            self.plain = ui.Text("not a log")
        monkeypatch.setattr(self.session, "_kick", lambda: None)
        self.session.mount(ENDPOINT, "p1", loop)  # type: ignore[arg-type]
        self.ctx: Any = type("Ctx", (), {"_endpoint": ENDPOINT, "peer": "p1"})()
        self.gen = self.session.generation


@pytest.fixture
def loop() -> Iterator[asyncio.AbstractEventLoop]:
    lp = asyncio.new_event_loop()
    yield lp
    lp.close()


@pytest.fixture
def m(loop: asyncio.AbstractEventLoop, monkeypatch: pytest.MonkeyPatch) -> Mounted:
    return Mounted(loop, monkeypatch)


def test_new_records_are_announced_by_one_merged_prop(m: Mounted) -> None:
    assert "logState" not in m.viewer.to_node()["props"]  # the page queries on mount
    for i in range(150):
        m.viewer.log(f"r{i}")
    pending = m.session._sets[m.viewer.id]  # pyright: ignore[reportPrivateUsage]
    assert pending == {"logState": {"rev": 150, "count": 100, "dropped": 50}}
    assert "r149" not in repr(m.viewer.to_node())  # records never travel in the tree


def test_log_query_rpc(m: Mounted, loop: asyncio.AbstractEventLoop) -> None:
    for i in range(10):
        m.viewer.log(f"line {i}", level="error" if i % 2 else "info", source=f"s{i % 2}")
    q = m.core._log_query
    page = loop.run_until_complete(q(m.ctx, m.gen, m.viewer.id, 0, 3, ["error"], [], ""))
    assert page["total"] == 5 and page["sources"] == ["s0", "s1"] and page["first_seq"] == 1
    assert [r["message"] for r in page["rows"]] == ["line 1", "line 3", "line 5"]
    for args, code in (
        ((m.gen, m.viewer.id, 0, 501), "INVALID_PARAMS"),
        ((m.gen, m.viewer.id, -1, 10), "INVALID_PARAMS"),
        ((m.gen, m.plain.id, 0, 10), "INVALID_PARAMS"),
        ((m.gen + 1, m.viewer.id, 0, 10), "UNSUPPORTED"),
    ):
        with pytest.raises(RpcError) as err:
            loop.run_until_complete(q(m.ctx, *args))
        assert err.value.code == code, args
