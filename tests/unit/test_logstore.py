"""LogStore: the bounded, explicitly lossy record store behind ui.LogViewer (F02C)."""

from __future__ import annotations

import re
import threading
import time
from datetime import UTC, datetime
from typing import Any

import pytest

from neutralino.errors import ValidationError
from neutralino.ui._logstore import MAX_MESSAGE_BYTES, LogStore

T0 = datetime(2026, 12, 6, 10, 30, 0, 123456, tzinfo=UTC)


def test_records_have_seq_time_level_source_message() -> None:
    s = LogStore(max_records=100, max_bytes=1 << 20)
    s.add("started", level="info", source="build", time=T0)
    s.add("careful", level="warning")
    page = s.query(0, 10)
    assert page["total"] == 2 and page["dropped"] == 0 and page["first_seq"] == 1
    assert page["rows"][0] == {
        "seq": 1,
        "time": "2026-12-06T10:30:00.123Z",
        "level": "info",
        "source": "build",
        "message": "started",
    }
    assert page["rows"][1]["level"] == "warning" and page["rows"][1]["time"].endswith("Z")
    assert page["sources"] == ["", "build"]


def test_retention_by_count_counts_what_was_dropped() -> None:
    s = LogStore(max_records=100, max_bytes=1 << 20)
    for i in range(250):
        s.add(f"m{i}")
    page = s.query(0, 3)
    assert (s.total, s.dropped, page["first_seq"]) == (100, 150, 151)
    assert [r["message"] for r in page["rows"]] == ["m150", "m151", "m152"]
    s.clear()
    assert (s.total, s.dropped) == (0, 0)
    s.add("after clear")
    assert s.query(0, 1)["rows"][0]["seq"] == 251  # seq keeps growing


def test_retention_by_bytes() -> None:
    s = LogStore(max_records=1000, max_bytes=1000)
    for i in range(30):
        s.add(f"{i:02d}" + "x" * 98)  # 100 bytes each
    assert s.total == 10 and s.dropped == 20
    assert s.bytes <= 1000


def test_long_messages_are_cut_visibly() -> None:
    s = LogStore(max_records=100, max_bytes=1 << 20)
    s.add("é" * MAX_MESSAGE_BYTES)  # 2 bytes each
    msg = s.query(0, 1)["rows"][0]["message"]
    assert re.search(r"…\(cut \d+ bytes\)$", msg)
    assert len(msg.encode()) <= MAX_MESSAGE_BYTES + 32
    cut = int(re.findall(r"cut (\d+) bytes", msg)[0])
    assert len(msg.split("…(cut")[0].encode()) + cut == 2 * MAX_MESSAGE_BYTES


def test_redaction_happens_before_storing() -> None:
    s = LogStore(max_records=100, max_bytes=1 << 20)
    s.redact = [re.compile(r"Bearer \S+"), re.compile(r"sk-[A-Za-z0-9]+")]
    s.add("auth Bearer abc.def ok", source="sk-123")
    row = s.query(0, 1)["rows"][0]
    assert row["message"] == "auth [redacted] ok" and row["source"] == "[redacted]"
    assert "abc.def" not in s.export_text()


def test_query_filters_search_and_pages() -> None:
    s = LogStore(max_records=1000, max_bytes=1 << 20)
    for i in range(100):
        s.add(
            f"line {i} {'Disk' if i % 10 == 0 else 'net'}",
            level=("info", "error")[i % 2],
            source=f"s{i % 3}",
        )
    err = s.query(0, 500, levels=["error"])
    assert err["total"] == 50 and all(r["level"] == "error" for r in err["rows"])
    disk = s.query(0, 500, search="disk")  # case-insensitive substring
    assert [r["message"].split()[1] for r in disk["rows"]] == [str(i) for i in range(0, 100, 10)]
    both = s.query(1, 2, levels=["info"], sources=["s0"], search="line")
    assert both["total"] == 17 and [r["seq"] for r in both["rows"]] == [7, 13]
    assert s.query(5000, 10)["rows"] == [] and s.query(98, 10)["total"] == 100


def test_bad_input_is_refused() -> None:
    s = LogStore(max_records=100, max_bytes=1 << 20)
    for bad in (
        lambda: s.add("x", level="fatal"),
        lambda: s.add(123),  # type: ignore[arg-type]
        lambda: s.add("x", source=None),  # type: ignore[arg-type]
        lambda: s.query(-1, 10),
        lambda: s.query(0, 501),
        lambda: s.query(0, 10, levels=["nope"]),
        lambda: s.query(0, 10, search=3),  # type: ignore[arg-type]
        lambda: LogStore(max_records=0, max_bytes=10),
    ):
        with pytest.raises(ValidationError):
            bad()


def test_naive_times_are_refused_and_aware_ones_converted() -> None:
    s = LogStore(max_records=100, max_bytes=1 << 20)
    with pytest.raises(ValidationError, match="timezone"):
        s.add("x", time=datetime(2026, 1, 1))
    s.add("x", time=datetime.fromisoformat("2026-01-01T12:00:00+02:00"))
    assert s.query(0, 1)["rows"][0]["time"] == "2026-01-01T10:00:00.000Z"


def test_rev_changes_on_every_change() -> None:
    s = LogStore(max_records=100, max_bytes=1 << 20)
    revs = [s.rev]
    s.add("a")
    revs.append(s.rev)
    s.extend([{"message": "b"}, {"message": "c", "level": "error"}])
    revs.append(s.rev)
    s.clear()
    revs.append(s.rev)
    assert revs == sorted(set(revs)) and s.total == 0


def test_sources_follow_drops_and_clear() -> None:
    s = LogStore(max_records=100, max_bytes=1 << 20)
    s.extend({"message": "old", "source": "old"} for _ in range(60))
    s.extend({"message": "new", "source": "new"} for _ in range(60))
    assert s.query(0, 1)["sources"] == ["new", "old"]
    s.extend({"message": "x", "source": ""} for _ in range(40))  # the last "old" drops
    assert s.query(0, 1)["sources"] == ["", "new"]
    assert s.query(0, 1)["first_seq"] == 61
    s.clear()
    assert s.query(0, 1)["sources"] == [] and s.query(0, 1)["total"] == 0


def test_hundred_thousand_records_query_fast_and_memory_bounded() -> None:
    s = LogStore(max_records=100_000, max_bytes=64 << 20)
    s.extend({"message": f"record {i} " + "x" * 40, "level": "info"} for i in range(150_000))
    assert s.total == 100_000 and s.dropped == 50_000

    # Best of 5: the bound is on the query's cost, not on scheduler noise of a
    # loaded gate run (one sample once took 14 ms under 16 parallel workers).
    def best(fn: Any) -> tuple[Any, float]:
        times: list[float] = []
        out: Any = None
        for _ in range(5):
            t0 = time.perf_counter()
            out = fn()
            times.append(time.perf_counter() - t0)
        return out, min(times)

    tail, plain = best(lambda: s.query(s.total - 50, 50))
    found, searched = best(lambda: s.query(0, 50, search="record 14999"))
    assert tail["rows"][-1]["message"].startswith("record 149999")
    assert found["total"] == 10  # 149990..149999 (record 14999 was dropped)
    assert plain < 0.01, plain
    assert searched < 0.5, searched


def test_concurrent_writers() -> None:
    s = LogStore(max_records=10_000, max_bytes=1 << 24)

    def writer(src: str) -> None:
        for i in range(1000):
            s.add(str(i), source=src)

    threads = [threading.Thread(target=writer, args=(f"w{k}",)) for k in range(4)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    assert s.total == 4000
    seqs = [r["seq"] for start in range(0, 4000, 500) for r in s.query(start, 500)["rows"]]
    assert seqs == list(range(1, 4001))


def test_export_text_uses_the_filters() -> None:
    s = LogStore(max_records=100, max_bytes=1 << 20)
    s.add("one", level="info", source="a", time=T0)
    s.add("two", level="error", source="b", time=T0)
    assert s.export_text(levels=["error"]) == "2026-12-06T10:30:00.123Z error b: two\n"
