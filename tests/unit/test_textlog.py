"""TextLog: the lossless, bounded text behind ui.StreamingText/StreamingMarkdown (F02C wire v1)."""

from __future__ import annotations

import threading

import pytest

from neutralino.errors import StreamLimitError, ValidationError
from neutralino.ui._textlog import ITEM_CHARS, TextLog


def drain(log: TextLog, epoch: int = 0, position: int = 0) -> tuple[str, list[dict[str, object]]]:
    got: list[str] = []
    items: list[dict[str, object]] = []
    while True:
        item, position = log.next_item(epoch, position, 0)
        if item is None:
            return "".join(got), items
        items.append(item)
        if "t" in item:
            got.append(str(item["t"]))
        if "finish" in item:
            return "".join(got), items


def test_appends_have_offsets_and_coalesce() -> None:
    log = TextLog(max_chars=100)
    for part in ("Hel", "lo ", "wörld 😀"):
        log.append(part)
    item, pos = log.next_item(0, 0, 0)
    assert item == {"o": 0, "n": 13, "t": "Hello wörld 😀"} and pos == 13
    assert log.next_item(0, 13, 0) == (None, 13)
    item, pos = log.next_item(0, 6, 0)  # a reader resuming mid-text
    assert item == {"o": 6, "n": 7, "t": "wörld 😀"} and pos == 13
    assert log.text == "Hello wörld 😀" and log.length == 13


def test_items_are_bounded() -> None:
    log = TextLog(max_chars=100_000)
    log.append("x" * (ITEM_CHARS * 2 + 5))
    text, items = drain(log)
    assert [item["n"] for item in items] == [ITEM_CHARS, ITEM_CHARS, 5]
    assert len(text) == ITEM_CHARS * 2 + 5
    assert all(len(str(i["t"]).encode()) <= 32 * 1024 for i in items)


def test_limit_fails_the_stream_and_appends_nothing() -> None:
    log = TextLog(max_chars=10)
    log.append("0123456789")
    with pytest.raises(StreamLimitError, match="limit of 10 characters"):
        log.append("x")
    assert log.text == "0123456789" and log.status == "failed"
    text, items = drain(log)
    assert text == "0123456789"
    assert items[-1] == {
        "finish": {"status": "failed", "message": "limit of 10 characters reached"}
    }
    assert isinstance(StreamLimitError("x"), ValidationError)


def test_finish_and_fail_end_the_stream() -> None:
    log = TextLog(max_chars=100)
    log.append("done")
    log.finish()
    assert log.status == "finished"
    assert drain(log) == (
        "done",
        [{"o": 0, "n": 4, "t": "done"}, {"finish": {"status": "finished", "message": ""}}],
    )
    with pytest.raises(ValidationError, match="call reset"):
        log.append("more")
    log.finish()  # idempotent
    other = TextLog(max_chars=100)
    other.fail("upstream broke")
    assert other.status == "failed"
    assert drain(other)[1] == [{"finish": {"status": "failed", "message": "upstream broke"}}]


def test_reset_starts_a_new_epoch() -> None:
    log = TextLog(max_chars=100)
    log.append("old text")
    log.finish()
    epoch = log.reset("new")
    assert epoch == 1 and log.text == "new" and log.status == "streaming"
    item, pos = log.next_item(0, 8, 0)  # a reader of epoch 0
    assert item == {"reset": True, "epoch": 1} and pos == 0
    log.append(" start")
    assert drain(log, 1) == ("new start", [{"o": 0, "n": 9, "t": "new start"}])
    with pytest.raises(StreamLimitError):
        log.reset("y" * 101)


def test_waiting_reader_wakes_on_append_and_on_close() -> None:
    log = TextLog(max_chars=100)
    got: list[object] = []

    def reader() -> None:
        got.append(log.next_item(0, 0, 10)[0])
        got.append(log.next_item(0, 1, 10)[0])

    t = threading.Thread(target=reader)
    t.start()
    log.append("a")
    t.join(0.05)
    log.close()
    t.join(10)
    assert not t.is_alive()
    assert got == [{"o": 0, "n": 1, "t": "a"}, None]
    assert log.closed


def test_bad_positions_and_sizes() -> None:
    log = TextLog(max_chars=5)
    log.append("abc")
    with pytest.raises(ValidationError):
        log.next_item(0, 4, 0)  # beyond the end
    with pytest.raises(ValidationError):
        TextLog(max_chars=0)
    with pytest.raises(ValidationError):
        log.append(b"bytes")  # type: ignore[arg-type]


def test_concurrent_writers_lose_nothing() -> None:
    log = TextLog(max_chars=1_000_000)

    def writer(c: str) -> None:
        for _ in range(2000):
            log.append(c)

    threads = [threading.Thread(target=writer, args=(c,)) for c in "abcd"]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    text, _ = drain(log)
    assert len(text) == 8000 and sorted(set(text)) == ["a", "b", "c", "d"]
    assert all(text.count(c) == 2000 for c in "abcd") and text == log.text
