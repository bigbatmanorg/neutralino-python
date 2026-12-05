# ruff: noqa: E501 - long result lines are the report output
"""Decoder tests for the F00-05 prototype (standard library only).

Run: uv run --no-project python run_decoder_tests.py   (Linux)
     python -I run_decoder_tests.py                     (Windows)
Prints one line per check and a summary; exit status 1 on any failure.
"""

from __future__ import annotations

import hashlib
import json
import random
import sys
import time
import tracemalloc
from collections.abc import Callable
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

from corpus import make_sse_corpus
from decoders import (
    DecodeError,
    FrameTooLarge,
    NDJSONDecoder,
    SSEDecoder,
    SSEEvent,
    TextDecoder,
)
from sse_cases import CASES
from sse_reference import reference_events

RESULTS: list[tuple[str, bool, str]] = []


def check(name: str, fn: Callable[[], str | None]) -> None:
    t0 = time.perf_counter()
    try:
        info = fn() or ""
        ok = True
    except Exception as e:  # report and continue
        ok, info = False, f"{type(e).__name__}: {e}"
    dt = (time.perf_counter() - t0) * 1000
    RESULTS.append((name, ok, info))
    print(f"{'PASS' if ok else 'FAIL'} {name} ({dt:.0f} ms) {info}", flush=True)


def sse_all(chunks: list[bytes], **kw: int) -> tuple[list[tuple[str, str, str]], SSEDecoder]:
    d = SSEDecoder(**kw)
    out: list[SSEEvent] = []
    for c in chunks:
        out += d.feed(c)
    out += d.close()
    return [(e.event, e.data, e.id) for e in out], d


def fragments(data: bytes, rng: random.Random, max_len: int = 64) -> list[bytes]:
    out, i = [], 0
    while i < len(data):
        n = rng.randint(1, max_len)
        out.append(data[i : i + n])
        i += n
    return out


def digest(obj: object) -> str:
    return hashlib.sha256(json.dumps(obj, ensure_ascii=False).encode()).hexdigest()


# ------------------------------------------------------------ conformance
def conformance() -> str:
    bad = []
    for name, chunks, events, last_id, retry in CASES:
        got, d = sse_all(chunks)
        ref = reference_events(b"".join(chunks))
        if got != events or d.last_event_id != last_id or d.retry != retry:
            bad.append(f"{name}: got {got} id={d.last_event_id!r} retry={d.retry}")
        if ref != (events, last_id, retry):
            bad.append(f"{name}: oracle disagrees with the hand-written expectation: {ref}")
        # also byte-by-byte
        got1, _ = sse_all([bytes([b]) for b in b"".join(chunks)])
        if got1 != events:
            bad.append(f"{name}: byte-by-byte {got1}")
    if bad:
        raise AssertionError("; ".join(bad))
    return f"{len(CASES)} cases x (as given, byte-by-byte, oracle)"


# ------------------------------------------------------ 10k fragmentation


def fragmentation_10k() -> str:
    data, expected = make_sse_corpus(10_000, seed=20261205)
    want = digest(expected)
    rng = random.Random(7)  # noqa: S311
    t0 = time.perf_counter()
    whole, _ = sse_all([data])
    t_whole = time.perf_counter() - t0
    t0 = time.perf_counter()
    frag, _ = sse_all(fragments(data, rng, 97))
    t_frag = time.perf_counter() - t0
    t0 = time.perf_counter()
    one, _ = sse_all([data[i : i + 1] for i in range(len(data))])
    t_one = time.perf_counter() - t0
    ref, _, _ = reference_events(data)
    hashes = {digest(x) for x in (whole, frag, one, ref)}
    assert hashes == {want}, hashes
    return (
        f"{len(expected)} events, {len(data)} bytes, sha256 {want[:16]}; whole {t_whole * 1000:.0f} ms, "
        f"random 1..97-byte fragments {t_frag * 1000:.0f} ms, byte-by-byte {t_one * 1000:.0f} ms"
    )


# ----------------------------------------------------------------- limits
def line_limit() -> str:
    d = SSEDecoder(max_line_bytes=1024)
    d.feed(b"data: " + b"x" * 1000)
    try:
        d.feed(b"x" * 100)
    except FrameTooLarge as e:
        assert len(d._pending) <= 1024, len(d._pending)
        assert e.limit == 1024
    else:
        raise AssertionError("no FrameTooLarge")
    try:
        d.feed(b"\n\n")
    except FrameTooLarge:
        pass
    else:
        raise AssertionError("decoder not failed after error")
    # a complete line exactly at the limit is accepted
    ok, _ = sse_all([b"data:" + b"y" * 1019 + b"\n\n"], max_line_bytes=1024)
    assert ok == [("message", "y" * 1019, "")]
    return (
        "1024-byte line accepted, 1100-byte line refused before accumulation, decoder stays failed"
    )


def event_limit() -> str:
    d = SSEDecoder(max_line_bytes=100, max_event_bytes=250)
    for _ in range(2):
        d.feed(b"data: " + b"z" * 90 + b"\n")
    try:
        d.feed(b"data: " + b"z" * 90 + b"\n")
    except FrameTooLarge as e:
        assert e.what == "SSE event data"
    else:
        raise AssertionError("no FrameTooLarge for event")
    ok, _ = sse_all(
        [b"data: " + b"z" * 125 + b"\ndata: " + b"z" * 124 + b"\n\n"], max_event_bytes=250
    )
    assert len(ok[0][1]) == 250
    total = SSEDecoder(max_total_bytes=10)
    total.feed(b"data: 1\n")
    try:
        total.feed(b"\n\n\n")
    except FrameTooLarge as e:
        assert e.what == "stream total"
    else:
        raise AssertionError("no total quota error")
    return "event data limit 250 bytes exact; total quota enforced"


def huge_line_memory() -> str:
    """64 MiB without a newline, fed in 64 KiB chunks: refused at 1 MiB."""
    chunk = b"a" * 65536
    tracemalloc.start()
    d = SSEDecoder()  # defaults: 1 MiB line
    fed = 0
    try:
        d.feed(b"data: ")
        for _ in range(1024):  # 1024 * 64 KiB = 64 MiB
            d.feed(chunk)
            fed += len(chunk)
        raise AssertionError("64 MiB line accepted")
    except FrameTooLarge:
        pass
    _, peak = tracemalloc.get_traced_memory()
    tracemalloc.stop()
    assert peak < 3 << 20, peak
    return f"refused after {fed / 1048576:.2f} MiB fed; tracemalloc peak {peak / 1048576:.2f} MiB"


# ---------------------------------------------------------------- fuzzing
def fuzz(iterations: int = 3000) -> str:
    rng = random.Random(424242)  # noqa: S311
    atoms = [
        b"data",
        b"id",
        b"event",
        b"retry",
        b":",
        b" ",
        b"\r",
        b"\n",
        b"\r\n",
        b"x",
        b"12",
        b"\x00",
        b"\xff",
        b"\xe2\x82",
        b"\xac",
        b"\xef\xbb\xbf",
        "é".encode(),
        b"5",
    ]
    limit_errors = 0
    for _ in range(iterations):
        data = b"".join(rng.choice(atoms) for _ in range(rng.randint(0, 200)))
        if rng.random() < 0.3:
            data = bytes(rng.randrange(256) for _ in range(rng.randint(0, 300)))
        ref = reference_events(data)
        whole, d = sse_all([data])
        assert (whole, d.last_event_id, d.retry) == ref, (data, whole, ref)
        frag, _ = sse_all(fragments(data, rng, 7))
        one, _ = sse_all([data[i : i + 1] for i in range(len(data))])
        assert frag == whole == one, data
        # small limits: either the same output or FrameTooLarge, never anything else
        try:
            small, _ = sse_all(fragments(data, rng, 5), max_line_bytes=48, max_event_bytes=96)
            assert small == whole, (data, small, whole)
        except FrameTooLarge:
            limit_errors += 1
    return f"{iterations} random streams: oracle == whole == fragmented == byte-by-byte; {limit_errors} hit the small limits"


# ----------------------------------------------------------------- NDJSON
def nd_all(chunks: list[bytes], **kw: object) -> tuple[list[object], NDJSONDecoder]:
    d = NDJSONDecoder(**kw)  # type: ignore[arg-type]
    out: list[object] = []
    for c in chunks:
        out += d.feed(c)
    out += d.close()
    return out, d


def ndjson_rules() -> str:
    assert nd_all([b'{"a":1}\n{"b":2}\r\n\n  \n[3]\n'])[0] == [{"a": 1}, {"b": 2}, [3]]
    assert nd_all([b'{"a":', b"1}\r", b"\n"])[0] == [{"a": 1}]
    assert nd_all([b'{"a":1}\n{"b":2}'])[0] == [{"a": 1}, {"b": 2}]  # final line parsed
    try:
        nd_all([b'{"a":1}\n{"b":2}'], final_line="error")
        raise AssertionError("final line accepted")
    except DecodeError as e:
        assert e.line == 2
    try:
        nd_all([b'{"a":1}\n{bad\n{"c":3}\n'])
        raise AssertionError("malformed accepted")
    except DecodeError as e:
        assert e.line == 2
    out, d = nd_all([b'{"a":1}\n{bad\n\xff\n{"c":3}\n'], on_malformed="skip")
    assert (
        out == [{"a": 1}, {"c": 3}]
        and d.malformed_count == 2
        and [n for n, _ in d.malformed] == [2, 3]
    )
    try:
        nd_all([b'"' + b"x" * 2000 + b'"\n'], max_line_bytes=1024)
        raise AssertionError("long line accepted")
    except FrameTooLarge:
        pass
    d2 = NDJSONDecoder(max_line_bytes=1024)
    d2.feed(b"x" * 1000)
    try:
        d2.feed(b"x" * 100)
        raise AssertionError("long partial accepted")
    except FrameTooLarge:
        assert len(d2._pending) <= 1024
    return "LF/CRLF/blank lines, split CRLF, final-line parse/error, malformed raise/skip (counted), line limit"


def ndjson_fragmentation() -> str:
    rng = random.Random(99)  # noqa: S311
    recs = [{"i": i, "t": "中" * rng.randint(0, 5), "x": [rng.random()]} for i in range(10_000)]
    data = b"".join(
        json.dumps(r, ensure_ascii=False).encode() + rng.choice([b"\n", b"\r\n"]) for r in recs
    )
    want = digest(recs)
    a = nd_all([data])[0]
    b = nd_all(fragments(data, rng, 50))[0]
    c = nd_all([data[i : i + 1] for i in range(len(data))])[0]
    assert {digest(a), digest(b), digest(c)} == {want}
    return f"10000 records {len(data)} bytes identical whole/fragmented/byte-by-byte, sha256 {want[:16]}"


# ------------------------------------------------------------------- text
def text_rules() -> str:
    s = "héllo 中文 \U0001f600 end"
    raw = s.encode()
    d = TextDecoder()
    assert "".join(d.feed(raw[i : i + 1]) for i in range(len(raw))) + d.close() == s
    d = TextDecoder()
    assert d.feed(b"a\xffb") == "a�b"
    d = TextDecoder(errors="strict")
    try:
        d.feed(b"a\xffb")
        raise AssertionError("strict accepted")
    except DecodeError:
        pass
    d = TextDecoder(errors="strict")
    d.feed(b"\xe2\x82")
    try:
        d.close()
        raise AssertionError("truncated accepted")
    except DecodeError:
        pass
    q = TextDecoder(max_total_bytes=4)
    q.feed(b"abcd")
    try:
        q.feed(b"e")
        raise AssertionError("quota")
    except FrameTooLarge:
        pass
    return "incremental UTF-8 byte-by-byte, replace/strict, truncated end, quota"


def main() -> int:
    print(f"python {sys.version.split()[0]} on {sys.platform}")
    check("sse conformance", conformance)
    check("sse 10k fragmentation", fragmentation_10k)
    check("sse line limit", line_limit)
    check("sse event/total limit", event_limit)
    check("sse 64 MiB line memory", huge_line_memory)
    check("sse differential fuzz", fuzz)
    check("ndjson rules", ndjson_rules)
    check("ndjson 10k fragmentation", ndjson_fragmentation)
    check("text decoder", text_rules)
    failed = [n for n, ok, _ in RESULTS if not ok]
    print(f"SUMMARY {len(RESULTS) - len(failed)} passed, {len(failed)} failed")
    return 1 if failed else 0


if __name__ == "__main__":
    raise SystemExit(main())
