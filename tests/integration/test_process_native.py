"""Process sessions with real programs under load (Linux): 10 MiB through a slow
consumer without loss and with a bounded queue, and no leaked descriptors,
threads or processes after concurrent sessions."""

from __future__ import annotations

import hashlib
import random
import sys
import threading
from pathlib import Path

import pytest

from neutralino.process import ExitInfo, ProcessSession, TerminalSession
from tests.unit.process.helpers import (
    PY,
    TREE,
    alive,
    children_of_self,
    open_fds,
    parse_pids,
    wait_until,
)

pytestmark = pytest.mark.skipif(
    not sys.platform.startswith("linux"), reason="observes processes and descriptors in /proc"
)

SIZE = 10 << 20
SEED = 20261205

# Writes SIZE pseudo-random bytes (raw mode on a terminal: no byte is changed),
# then creates the marker file: until the marker exists, the writer has not finished.
FLOOD = (
    "import os,random,sys,tty\n"
    "if os.isatty(1): tty.setraw(1)\n"
    f"data = random.Random({SEED}).randbytes({SIZE})\n"
    "view = memoryview(data)\n"
    "while view:\n"
    "    view = view[os.write(1, view[:65536]):]\n"
    "open(sys.argv[1], 'wb').close()\n"
)


def _expected() -> str:
    return hashlib.sha256(random.Random(SEED).randbytes(SIZE)).hexdigest()


def _reader_blocked(s: TerminalSession | ProcessSession) -> bool:
    return s._queue._waiting_room > 0


@pytest.mark.parametrize("kind", ["terminal", "pipes"])
def test_flood_to_a_slow_consumer_is_complete_and_bounded(kind: str, tmp_path: Path) -> None:
    marker = tmp_path / "written"
    argv = [PY, "-c", FLOOD, str(marker)]
    s: TerminalSession | ProcessSession
    s = (
        TerminalSession(argv, cwd=tmp_path)
        if kind == "terminal"
        else ProcessSession(argv, cwd=tmp_path)
    )
    digest = hashlib.sha256()
    total = 0
    reads = 0
    with s:
        s.start()
        # Nobody reads: the reader thread fills the queue and stops; the child blocks.
        wait_until(lambda: _reader_blocked(s), "the reader to wait for the consumer")
        assert s._queue.queued_bytes <= s._queue.max_bytes
        assert not marker.exists(), "the child finished although nothing was read"
        assert s.exit is None
        while True:
            got = s.read(timeout=30)
            assert got is not None or total == SIZE, f"stream ended after {total} bytes"
            if got is None:
                break
            data = got if isinstance(got, bytes) else got[1]
            if not isinstance(got, bytes):
                assert got[0] == "stdout" or not data, got[:1]
            digest.update(data)
            total += len(data)
            reads += 1
            assert len(data) <= s.read_chunk
            if reads % 16 == 0 and total < SIZE - s._queue.max_bytes:
                # slow consumer: let the queue fill up again before reading on
                wait_until(lambda: _reader_blocked(s), "the queue to fill again")
        assert s.wait(timeout=30) == ExitInfo("exited", 0)
        assert marker.exists()
    assert total == SIZE
    assert digest.hexdigest() == _expected()
    # the reader never held more than the queue's bound
    assert 0 < s._queue.peak_bytes <= s._queue.max_bytes == 4 * s.read_chunk


def _first_line(s: TerminalSession | ProcessSession) -> bytes:
    out = b""
    while b"PIDS" not in out or b"\n" not in out.split(b"PIDS", 1)[1]:
        got = s.read(timeout=30)
        assert got is not None, out
        out += got if isinstance(got, bytes) else got[1]
    return out


def test_concurrent_sessions_leave_no_descriptor_thread_or_process(tmp_path: Path) -> None:
    def session_threads() -> set[threading.Thread]:
        return {t for t in threading.enumerate() if t.name.startswith("neutralino-process")}

    # warm up lazy imports and caches that open descriptors once
    with ProcessSession([PY, "-c", "pass"], cwd=tmp_path) as w:
        w.start()
        w.wait(timeout=30)
    with TerminalSession([PY, "-c", "pass"], cwd=tmp_path) as w:
        w.start()
        w.wait(timeout=30)
    fds = open_fds()
    children = children_of_self()
    threads = session_threads()
    assert threads == set()

    sessions: list[TerminalSession | ProcessSession] = [
        TerminalSession([PY, "-c", TREE], cwd=tmp_path),
        TerminalSession([PY, "-c", TREE], cwd=tmp_path),
        ProcessSession([PY, "-c", TREE], cwd=tmp_path),
    ]
    pids: list[int] = []
    for s in sessions:
        s.start()
    for s in sessions:
        child, grandchild = parse_pids(_first_line(s))
        assert child == s.pid
        pids += [child, grandchild]
    assert all(alive(p) for p in pids)
    assert len(session_threads()) == 2 + 2 + 3  # one reader per stream + one waiter each

    results: list[ExitInfo] = []
    closers = [
        threading.Thread(target=lambda s=s: results.append(s.close()), daemon=True)
        for s in sessions
    ]
    for t in closers:
        t.start()
    for t in closers:
        t.join(30)
    assert [r.reason for r in results] == ["cancelled"] * 3

    assert not any(alive(p) for p in pids)
    assert session_threads() == set()
    assert children_of_self() <= children
    assert open_fds() == fds
