"""SyncSSEClient: blocking iteration, close from another thread, no leftovers."""

from __future__ import annotations

import subprocess
import sys
import threading
import time
from collections.abc import Iterator

import pytest

from neutralino.streaming import (
    StreamCancelledError,
    StreamError,
    StreamStatusError,
    SyncSSEClient,
)
from tests.support.stream_server import StreamServer


@pytest.fixture
def server() -> Iterator[StreamServer]:
    with StreamServer() as s:
        yield s


def _stream_threads() -> list[threading.Thread]:
    return [t for t in threading.enumerate() if t.name == "neutralino-stream"]


def test_iterates_events_and_formats(server: StreamServer) -> None:
    with SyncSSEClient() as c:
        with c.connect(method="GET", url=server.url("/sse?n=3")) as events:
            assert [e.data for e in events] == [f"x:GET:{k}" for k in range(3)]
        with c.ndjson(method="GET", url=server.url("/ndjson?n=2")) as items:
            assert list(items) == [{"k": 0}, {"k": 1}]
        with c.text(method="GET", url=server.url("/text")) as chunks:
            assert "".join(chunks) == "größe €\n"
        with c.raw(method="GET", url=server.url("/text")) as raw:
            assert b"".join(raw) == "größe €\n".encode()


def test_errors_reach_the_caller(server: StreamServer) -> None:
    with SyncSSEClient() as c:
        with (
            pytest.raises(StreamStatusError) as info,
            c.connect(method="GET", url=server.url("/status?code=503")) as events,
        ):
            next(events)
    assert info.value.status == 503


def test_break_closes_the_connection(server: StreamServer) -> None:
    with SyncSSEClient() as c, c.connect(method="GET", url=server.url("/idle?label=s1")) as ev:
        for e in ev:
            assert e.data == "ready"
            break
    assert server.wait_closed("s1") is not None


def test_close_from_another_thread_cancels_a_waiting_next(server: StreamServer) -> None:
    with SyncSSEClient() as c:
        events = c.connect(method="GET", url=server.url("/idle?label=s2"))
        assert next(events).data == "ready"
        errors: list[BaseException] = []
        waiting = threading.Event()

        def reader() -> None:
            waiting.set()
            try:
                next(events)
            except BaseException as exc:
                errors.append(exc)

        t = threading.Thread(target=reader)
        t.start()
        waiting.wait(10)
        # the reader is (about to be) blocked in next(); the server sends nothing more
        time.sleep(0.2)
        t0 = time.monotonic()
        events.close()
        t.join(10)
        assert not t.is_alive() and time.monotonic() - t0 < 5
        assert len(errors) == 1 and isinstance(errors[0], StreamCancelledError)
        with pytest.raises(StopIteration):
            next(events)
    assert server.wait_closed("s2") is not None


def test_client_close_closes_open_streams_and_the_thread(server: StreamServer) -> None:
    before = len(_stream_threads())
    c = SyncSSEClient()
    assert len(_stream_threads()) == before + 1
    events = c.connect(method="GET", url=server.url("/idle?label=s3"))
    assert next(events).data == "ready"
    c.close()
    assert server.wait_closed("s3") is not None
    assert len(_stream_threads()) == before
    with pytest.raises(StreamError, match="closed"):
        c.connect(method="GET", url=server.url("/sse"))
    c.close()  # idempotent


def test_an_unclosed_client_does_not_hang_interpreter_exit(server: StreamServer) -> None:
    # The loop thread is a daemon and atexit closes the client: the open
    # connection must be closed and the process must exit.
    code = (
        "import sys\n"
        "from neutralino.streaming import SyncSSEClient\n"
        "c = SyncSSEClient()\n"
        "s = c.connect(method='GET', url=sys.argv[1])\n"
        "print(next(s).data, flush=True)\n"
    )
    url = server.url("/idle?label=at-exit")
    out = subprocess.run(
        [sys.executable, "-c", code, url], capture_output=True, text=True, timeout=30, check=False
    )
    assert out.returncode == 0 and out.stdout.strip() == "ready", out.stderr
    assert server.wait_closed("at-exit") is not None


def test_a_bad_option_leaves_no_thread() -> None:
    before = len(_stream_threads())
    with pytest.raises(TypeError):
        SyncSSEClient(no_such_option=1)
    assert len(_stream_threads()) == before
