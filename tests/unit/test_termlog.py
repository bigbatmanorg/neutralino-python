"""F02A-04: the terminal byte log (wire format v1): ordered offsets, bounded
room against acknowledgements, explicit gaps, generations, exit after the
last byte, and a slow reader that loses nothing."""

from __future__ import annotations

import base64
import hashlib
import os
import threading
from typing import Any

import pytest

from neutralino.ui._termlog import ITEM_BYTES, TerminalExit, TermLog


def drain(log: TermLog, gen: int, pos: int) -> tuple[bytes, list[dict[str, Any]], int]:
    out = bytearray()
    others: list[dict[str, Any]] = []
    while True:
        item, pos = log.next_item(gen, pos, timeout=0)
        if item is None:
            return bytes(out), others, pos
        if "b" in item:
            assert item["o"] == pos - len(base64.b64decode(item["b"]))
            out += base64.b64decode(item["b"])
        else:
            others.append(item)
            if "exit" in item or "reset" in item:
                return bytes(out), others, pos


def test_items_are_ordered_and_capped() -> None:
    log = TermLog(1 << 20)
    data = os.urandom(3 * ITEM_BYTES + 5)
    assert log.append(data)
    item, pos = log.next_item(0, 0, timeout=0)
    assert item is not None and item["o"] == 0 and pos == ITEM_BYTES
    got, others, end = drain(log, 0, 0)
    assert got == data and others == [] and end == len(data) == log.head


def test_without_a_reader_the_ring_keeps_the_newest_bytes_and_reports_a_gap() -> None:
    log = TermLog(100)
    assert log.append(b"a" * 70) and log.append(b"b" * 70)
    got, others, _ = drain(log, 0, 0)
    assert others[0] == {"gap": {"from": 0, "to": 40}}
    assert got == b"a" * 30 + b"b" * 70
    assert log.snapshot() == (40, b"a" * 30 + b"b" * 70)
    log.reset()
    assert log.snapshot() == (140, b"")


def test_a_reader_bounds_the_writer_until_it_acknowledges() -> None:
    log = TermLog(100)
    log.open_reader(0, 0)
    assert log.append(b"x" * 100)
    assert log.room() == 0 and not log.append(b"y")  # explicit overflow, nothing dropped
    assert not log.append(b"y", timeout=0.05)
    log.ack(0, 60)
    assert log.room() == 60 and log.append(b"y" * 60)
    log.ack(0, 10**9)  # clamped to head
    assert log.room() == 100
    log.ack(0, 0)  # never moves back
    assert log.room() == 100
    log.close_reader()


def test_blocking_append_writes_in_pieces_as_room_appears() -> None:
    log = TermLog(64)
    log.open_reader(0, 0)
    data = os.urandom(1000)
    done = threading.Event()

    def writer() -> None:
        assert log.append(data, timeout=30)
        done.set()

    t = threading.Thread(target=writer)
    t.start()
    got = bytearray()
    pos = 0
    while len(got) < len(data):
        item, pos = log.next_item(0, pos, timeout=30)
        assert item is not None and "b" in item
        got += base64.b64decode(item["b"])
        assert log.head - pos <= 64  # never more than capacity ahead of the reader
        log.ack(0, pos)
    t.join(30)
    assert done.is_set() and bytes(got) == data


def test_reset_starts_a_new_generation() -> None:
    log = TermLog(100)
    log.open_reader(0, 0)
    log.append(b"old")
    gen = log.reset()
    assert gen == 1 and log.room() == 100
    item, pos = log.next_item(0, 0, timeout=0)
    assert item == {"reset": True, "epoch": 1} and pos == 3
    log.ack(0, 3)  # stale generation: ignored
    log.append(b"new")
    got, _, _ = drain(log, 1, pos)
    assert got == b"new"


def test_exit_comes_after_the_last_byte() -> None:
    log = TermLog(100)
    log.append(b"bye")
    log.finish(TerminalExit("exited", 0))
    got, others, _ = drain(log, 0, 0)
    assert got == b"bye" and others == [{"exit": {"reason": "exited", "returncode": 0}}]


def test_close_wakes_waiters() -> None:
    log = TermLog(10)
    log.open_reader(0, 0)
    log.append(b"x" * 10)
    result: list[bool] = []
    t = threading.Thread(target=lambda: result.append(log.append(b"y", timeout=None)))
    t.start()
    log.close()
    t.join(10)
    assert result == [False]
    assert log.next_item(0, 10, timeout=None) == (None, 10)


def test_capacity_must_be_positive() -> None:
    with pytest.raises(ValueError):
        TermLog(0)


def test_slow_reader_stress_loses_nothing() -> None:
    """10 MiB through a 256 KiB window, the reader acknowledging late."""
    log = TermLog(256 * 1024)
    log.open_reader(0, 0)
    total = 10 * 1024 * 1024
    src = hashlib.sha256()
    dst = hashlib.sha256()
    max_ahead = 0

    def writer() -> None:
        rnd = os.urandom(65536)
        for i in range(total // 65536):
            block = rnd[i % 7 :] + rnd[: i % 7]
            src.update(block)
            assert log.append(block, timeout=60)
        log.finish(TerminalExit("exited", 0))

    t = threading.Thread(target=writer)
    t.start()
    pos = 0
    n = 0
    while True:
        item, pos = log.next_item(0, pos, timeout=60)
        assert item is not None
        if "exit" in item:
            break
        dst.update(base64.b64decode(item["b"]))
        max_ahead = max(max_ahead, log.head - pos)
        n += 1
        if n % 3 == 0:  # acknowledge in batches, like the page
            log.ack(0, pos)
    t.join(60)
    assert pos == total and src.hexdigest() == dst.hexdigest()
    assert max_ahead <= 256 * 1024
