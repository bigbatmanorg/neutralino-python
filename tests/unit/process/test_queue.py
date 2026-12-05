"""The bounded output queue between reader threads and the consumer."""

from __future__ import annotations

import threading

from neutralino.process._core import TIMEOUT, OutputQueue
from tests.unit.process.helpers import wait_until


def test_reserve_blocks_when_full_and_resumes_after_get() -> None:
    q = OutputQueue(max_bytes=8, max_items=10)
    q.add_producers(1)
    assert q.reserve(8)
    q.put("stdout", b"12345678", 8)
    reserved = threading.Event()

    def producer() -> None:
        assert q.reserve(4)
        reserved.set()
        q.put("stdout", b"abcd", 4)

    t = threading.Thread(target=producer, daemon=True)
    t.start()
    wait_until(lambda: q._waiting_room == 1, "the producer to wait for room")
    assert not reserved.is_set()
    assert q.get(0, 100) == ("stdout", b"12345678")
    t.join(5)
    assert q.get(0, 100) == ("stdout", b"abcd")
    assert q.peak_bytes <= q.max_bytes


def test_item_limit_bounds_reservations() -> None:
    q = OutputQueue(max_bytes=1000, max_items=2)
    assert q.reserve(1)
    assert q.reserve(1)
    done = threading.Event()
    t = threading.Thread(target=lambda: (q.reserve(1), done.set()), daemon=True)
    t.start()
    wait_until(lambda: q._waiting_room == 1, "the third reservation to wait")
    q.release(1)
    t.join(5)
    assert done.is_set()


def test_get_merges_same_stream_only_up_to_limit() -> None:
    q = OutputQueue(max_bytes=100, max_items=10)
    q.add_producers(1)
    for stream, data in [
        ("stdout", b"aa"),
        ("stdout", b"bb"),
        ("stderr", b"cc"),
        ("stdout", b"dd"),
    ]:
        assert q.reserve(len(data))
        q.put(stream, data, len(data))  # type: ignore[arg-type]
    assert q.get(0, 3) == ("stdout", b"aa")  # aa+bb would exceed the limit
    assert q.get(0, 100) == ("stdout", b"bb")
    assert q.get(0, 100) == ("stderr", b"cc")
    assert q.get(0, 100) == ("stdout", b"dd")
    assert q.get(0, 100) is TIMEOUT
    q.producer_done()
    assert q.get(0, 100) is None


def test_close_discards_and_wakes_waiters() -> None:
    q = OutputQueue(max_bytes=4, max_items=10)
    q.add_producers(1)
    assert q.reserve(4)
    q.put("pty", b"data", 4)
    results: list[object] = []
    t1 = threading.Thread(target=lambda: results.append(q.reserve(4)), daemon=True)
    t1.start()
    wait_until(lambda: q._waiting_room == 1, "a blocked reservation")
    q.close()
    t1.join(5)
    assert results == [False]
    assert q.get(None, 100) is None
    assert q.queued_bytes == 0


def test_idle_detection_ignores_a_reader_blocked_by_the_consumer() -> None:
    q = OutputQueue(max_bytes=4, max_items=10)
    q.add_producers(1)
    assert q.reserve(4)
    q.put("stdout", b"full", 4)
    t = threading.Thread(target=lambda: q.reserve(4), daemon=True)
    t.start()
    wait_until(lambda: q._waiting_room == 1, "the reader to wait for room")
    finished: list[bool] = []
    w = threading.Thread(target=lambda: finished.append(q.wait_finished_or_idle(0.01)), daemon=True)
    w.start()
    w.join(0.3)
    assert w.is_alive(), "a reader waiting for the consumer is not idle"
    assert q.get(0, 100) == ("stdout", b"full")  # the reader gets room, then stays idle
    t.join(5)
    w.join(5)
    assert finished == [False]


def test_idle_detection_sees_the_reader_stop_waiting_for_room() -> None:
    # Regression: the idle waiter woke on the consumer's notify while the reader
    # still counted as waiting, then slept with no timeout and no further notify.
    # Which thread takes the lock first is up to the scheduler: repeat.
    for _ in range(200):
        q = OutputQueue(max_bytes=4, max_items=10)
        q.add_producers(1)
        assert q.reserve(4)
        q.put("stdout", b"full", 4)
        t = threading.Thread(target=lambda q=q: q.reserve(4), daemon=True)
        t.start()
        wait_until(lambda q=q: q._waiting_room == 1, "the reader to wait for room")
        finished: list[bool] = []
        w = threading.Thread(
            target=lambda q=q, f=finished: f.append(q.wait_finished_or_idle(0.001)),
            daemon=True,
        )
        w.start()
        assert q.get(0, 100) == ("stdout", b"full")
        w.join(5)
        assert finished == [False], "the idle waiter missed that the reader got room"
        t.join(5)


def test_finished_when_every_producer_ended() -> None:
    q = OutputQueue(max_bytes=4, max_items=10)
    q.add_producers(2)
    q.producer_done()
    q.producer_done()
    assert q.wait_finished_or_idle(10.0) is True
