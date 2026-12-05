"""A-F02B-01: the incremental stream decoders (SSE, NDJSON, text, bytes).

Ported from the F00 prototype runner (reports/final-cycle/F00/prototypes/streaming/
run_decoder_tests.py) and extended with exact limits, offsets, sticky failure and
closed-decoder behaviour. The SSE decoder is checked against the WHATWG oracle in
``sse_reference`` for whole input, every 2-way split, byte by byte, a 10k-event corpus
and 3000 seeded fuzz streams.
"""

from __future__ import annotations

import hashlib
import json
import random
import tracemalloc
from collections.abc import Callable
from typing import Any

import pytest

from neutralino.streaming._decoders import (
    BytesChunker,
    NDJSONDecoder,
    SSEDecoder,
    SSEEvent,
    TextDecoder,
)
from neutralino.streaming._errors import StreamFrameTooLarge, StreamProtocolError
from tests.unit.streaming.corpus import make_sse_corpus
from tests.unit.streaming.sse_cases import CASES
from tests.unit.streaming.sse_reference import reference_events, reference_events_limited

Triples = list[tuple[str, str, str]]
KiB = 1024
MiB = 1024 * 1024


# --------------------------------------------------------------------------- helpers
def sse_all(chunks: list[bytes], **limits: Any) -> tuple[Triples, SSEDecoder]:
    decoder = SSEDecoder(**limits)
    out: list[SSEEvent] = []
    for chunk in chunks:
        out += decoder.feed(chunk)
    out += decoder.close()
    return [(e.event, e.data, e.id) for e in out], decoder


def sse_until_error(
    chunks: list[bytes], **limits: Any
) -> tuple[Triples, SSEDecoder, StreamFrameTooLarge | None]:
    """Feeds until the decoder raises; returns the events delivered before the error."""
    decoder = SSEDecoder(**limits)
    out: list[SSEEvent] = []
    try:
        for chunk in chunks:
            out += decoder.feed(chunk)
        out += decoder.close()
    except StreamFrameTooLarge as e:
        return [(ev.event, ev.data, ev.id) for ev in out], decoder, e
    return [(ev.event, ev.data, ev.id) for ev in out], decoder, None


def fragments(data: bytes, rng: random.Random, max_len: int) -> list[bytes]:
    out: list[bytes] = []
    i = 0
    while i < len(data):
        n = rng.randint(1, max_len)
        out.append(data[i : i + n])
        i += n
    return out


def bytewise(data: bytes) -> list[bytes]:
    return [data[i : i + 1] for i in range(len(data))]


def digest(obj: object) -> str:
    return hashlib.sha256(json.dumps(obj, ensure_ascii=False).encode()).hexdigest()


def nd_all(chunks: list[bytes], **kw: Any) -> tuple[list[Any], NDJSONDecoder]:
    decoder = NDJSONDecoder(**kw)
    out: list[Any] = []
    for chunk in chunks:
        out += decoder.feed(chunk)
    out += decoder.close()
    return out, decoder


# ------------------------------------------------------------ SSE conformance (34)
def test_case_count() -> None:
    assert len(CASES) == 34
    assert len({c[0] for c in CASES}) == 34


@pytest.mark.parametrize("case", CASES, ids=[c[0] for c in CASES])
def test_sse_conformance(case: Any) -> None:
    _, chunks, events, last_id, retry = case
    data = b"".join(chunks)
    assert reference_events(data) == (events, last_id, retry), "oracle disagrees with the case"
    splits = [[data[:i], data[i:]] for i in range(len(data) + 1)]
    for feed in [chunks, [data], bytewise(data), *splits]:
        got, decoder = sse_all(feed)
        assert (got, decoder.last_event_id, decoder.retry) == (events, last_id, retry), feed


# --------------------------------------------------------------- 10k-event corpus
def test_sse_corpus_10k_identical_for_any_fragmentation() -> None:
    data, expected = make_sse_corpus(10_000, seed=20261205)
    want = digest(expected)
    rng = random.Random(7)
    whole, _ = sse_all([data])
    frag, _ = sse_all(fragments(data, rng, 97))
    one, _ = sse_all(bytewise(data))
    ref, _, _ = reference_events(data)
    assert len(expected) == 10_000
    assert [digest(x) for x in (whole, frag, one, ref)] == [want] * 4


# ---------------------------------------------------------------- fuzz vs oracle
_ATOMS = [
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


def test_sse_fuzz_against_oracle() -> None:
    """3000 seeded streams: decoder == oracle for whole, fragmented and byte-by-byte
    input; with small limits the delivered events are exactly the oracle's events before
    the limit and the error names the same limit and offset."""
    rng = random.Random(424242)
    limit_hits: dict[str, int] = {}
    clean = 0
    for _ in range(3000):
        if rng.random() < 0.3:
            data = rng.randbytes(rng.randint(0, 300))
        else:
            data = b"".join(rng.choices(_ATOMS, k=rng.randint(0, 200)))
        ref = reference_events(data)
        big = 1 << 30
        assert reference_events_limited(
            data, max_line_bytes=big, max_event_bytes=big, max_event_lines=big
        ) == (*ref, None), data
        whole, decoder = sse_all([data])
        assert (whole, decoder.last_event_id, decoder.retry) == ref, data
        assert sse_all(fragments(data, rng, 7))[0] == whole, data
        assert sse_all(bytewise(data))[0] == whole, data

        limits: dict[str, Any] = {
            # >= 3: up to 2 bytes that may begin a BOM are held unchecked (documented)
            "max_line_bytes": rng.randint(3, 48),
            "max_event_bytes": rng.randint(1, 96),
            "max_event_lines": rng.randint(1, 6),
            "max_total_bytes": rng.choice([None, rng.randint(0, len(data) + 2)]),
        }
        events, last_id, retry, error = reference_events_limited(data, **limits)
        got, decoder, raised = sse_until_error(fragments(data, rng, 5), **limits)
        assert got == events, (data, limits)
        assert (decoder.last_event_id, decoder.retry) == (last_id, retry), (data, limits)
        if error is None:
            assert raised is None, (data, limits)
            assert got == whole
            clean += 1
        else:
            assert raised is not None, (data, limits, error)
            assert (raised.what, raised.offset) == error, (data, limits)
            limit_hits[error[0]] = limit_hits.get(error[0], 0) + 1
    # every kind of limit was exercised, and some streams stayed under all limits
    assert set(limit_hits) == {"line", "event data", "event lines", "stream total"}, limit_hits
    assert clean > 100, clean


# -------------------------------------------------------------------- exact limits
def test_sse_line_limit_exact() -> None:
    n = 64
    line = b"data:" + b"y" * (n - 5)
    for feed in ([line + b"\n\n"], bytewise(line + b"\n\n")):
        got, _ = sse_all(feed, max_line_bytes=n)
        assert got == [("message", "y" * (n - 5), "")]
    prefix = b"data: x\n\n"  # 9 bytes, one event
    over = prefix + line + b"y\n\n"
    for feed in ([over], bytewise(over)):
        got, _, err = sse_until_error(feed, max_line_bytes=n)
        assert got == [("message", "x", "")]
        assert err is not None
        assert (err.what, err.limit, err.offset) == ("line", n, len(prefix) + n)


def test_sse_line_limit_raises_before_the_line_end() -> None:
    decoder = SSEDecoder(max_line_bytes=1024)
    assert decoder.feed(b"data: " + b"x" * 1018) == []  # exactly 1024 bytes held
    with pytest.raises(StreamFrameTooLarge) as info:
        decoder.feed(b"x")
    assert info.value.offset == 1024
    assert len(decoder._pending) <= 1024


def test_sse_line_limit_crlf_and_bom_offsets() -> None:
    # a CRLF split across chunks is one line end, so the next line starts after the LF
    got, _, err = sse_until_error(
        [b"\xef\xbb\xbfdata: a\r", b"\ndata: 0123456789\n\n"], max_line_bytes=12
    )
    assert got == []
    assert err is not None
    assert err.offset == 3 + 9 + 12  # BOM, "data: a\r\n", limit


def test_sse_event_bytes_limit_exact() -> None:
    ok = b"data: " + b"z" * 125 + b"\ndata: " + b"z" * 124 + b"\n\n"  # 125 + LF + 124
    got, _ = sse_all([ok], max_event_bytes=250)
    assert len(got[0][1]) == 250
    over = b"data: " + b"z" * 125 + b"\ndata: " + b"z" * 125 + b"\n\n"
    got, _, err = sse_until_error(bytewise(over), max_event_bytes=250)
    assert got == []
    assert err is not None
    assert (err.what, err.limit, err.offset) == ("event data", 250, 6 + 125 + 1)


def test_sse_event_lines_limit_exact() -> None:
    ok = b"data: a\n" * 5 + b"\n"
    got, _ = sse_all([ok], max_event_lines=5)
    assert got == [("message", "a\na\na\na\na", "")]
    over = b"data: a\n" * 6 + b"\n"
    got, _, err = sse_until_error([over], max_event_lines=5)
    assert got == []
    assert err is not None
    assert (err.what, err.limit, err.offset) == ("event lines", 5, 5 * 8)
    assert "limit of 5 lines" in str(err) and "bytes" not in str(err)
    # the count is per event: a new event starts from zero
    got, _ = sse_all([ok * 3], max_event_lines=5)
    assert len(got) == 3


def test_sse_total_limit_exact_and_events_before_it_are_delivered() -> None:
    stream = b"data: 1\n\ndata: 2\n\n"  # 18 bytes
    got, _ = sse_all([stream], max_total_bytes=18)
    assert got == [("message", "1", ""), ("message", "2", "")]
    decoder = SSEDecoder(max_total_bytes=17)
    assert [e.data for e in decoder.feed(stream)] == ["1"]  # completed before the limit
    with pytest.raises(StreamFrameTooLarge) as info:
        decoder.feed(b"")
    assert (info.value.what, info.value.limit, info.value.offset) == ("stream total", 17, 17)
    with pytest.raises(StreamFrameTooLarge) as again:
        decoder.close()
    assert again.value is info.value


def test_sse_error_mid_chunk_delivers_earlier_events_then_raises() -> None:
    decoder = SSEDecoder(max_line_bytes=16)
    got = decoder.feed(b"data: a\n\ndata: b\n\n" + b"x" * 17 + b"\n")
    assert [e.data for e in got] == ["a", "b"]
    with pytest.raises(StreamFrameTooLarge) as info:
        decoder.close()
    assert info.value.offset == 18 + 16


def test_sse_64mib_line_refused_with_bounded_memory() -> None:
    """64 MiB without a line end, fed in 64 KiB chunks, is refused at 1 MiB."""
    chunk = b"a" * (64 * KiB)
    decoder = SSEDecoder()  # default max_line_bytes = 1 MiB
    fed = 0
    tracemalloc.start()
    try:
        decoder.feed(b"data: ")
        with pytest.raises(StreamFrameTooLarge) as info:
            for _ in range(1024):  # 1024 * 64 KiB = 64 MiB
                decoder.feed(chunk)
                fed += len(chunk)
        _, peak = tracemalloc.get_traced_memory()
    finally:
        tracemalloc.stop()
    assert info.value.what == "line"
    assert info.value.offset == MiB
    assert fed <= MiB
    assert peak < 2 * MiB, peak


def test_sse_limit_arguments_validated() -> None:
    for kw in (
        {"max_line_bytes": 0},
        {"max_event_bytes": -1},
        {"max_event_lines": 0},
        {"max_event_lines": True},
        {"max_total_bytes": -1},
        {"max_line_bytes": 1.5},
    ):
        with pytest.raises(ValueError):
            SSEDecoder(**kw)
    assert SSEDecoder(max_total_bytes=0).feed(b"") == []


# ------------------------------------------------------------ WHATWG details
def test_sse_bom_stripped_only_once_at_the_start() -> None:
    bom = b"\xef\xbb\xbf"
    stream = bom + b"data: a\n\n" + bom + b"data: b\n\n"
    for feed in ([stream], bytewise(stream), [bom[:2], bom[2:] + b"data: a\n\n"]):
        got, _ = sse_all(feed)
        assert got == [("message", "a", "")]  # "﻿data" is an unknown field


def test_sse_partial_bom_then_other_bytes() -> None:
    got, _ = sse_all([b"\xef\xbb", b"x\ndata: a\n\n"])
    assert got == [("message", "a", "")]
    got, _ = sse_all([b"\xef"])  # an unfinished BOM at EOF is an unfinished line
    assert got == []


def test_sse_line_ends_and_crlf_split() -> None:
    for stream in (b"data: a\ndata: b\n\n", b"data: a\r\ndata: b\r\n\r\n", b"data: a\rdata: b\r\r"):
        for i in range(len(stream) + 1):
            assert sse_all([stream[:i], stream[i:]])[0] == [("message", "a\nb", "")]
    # CR then a separate LF chunk is one line end, not a blank line
    assert sse_all([b"data: a\r", b"\n", b"data: b\r\n", b"\r\n"])[0] == [("message", "a\nb", "")]


def test_sse_nul_in_id_ignored_and_retry_ascii_only() -> None:
    _, decoder = sse_all([b"id: a\x00b\n\n"])
    assert decoder.last_event_id == ""
    for bad in (b"retry: 1e3", b"retry: \xd9\xa5", b"retry:", b"retry: 1 ", b"retry: 0x10"):
        _, decoder = sse_all([bad + b"\n\n"])
        assert decoder.retry is None, bad


def test_sse_event_retry_belongs_to_its_block() -> None:
    decoder = SSEDecoder()
    events = decoder.feed(b"retry: 250\ndata: a\n\ndata: b\n\nretry: 9\n\ndata: c\n\n")
    assert [(e.data, e.retry) for e in events] == [("a", 250), ("b", None), ("c", None)]
    assert decoder.retry == 9


def test_sse_eof_discards_unfinished_event() -> None:
    decoder = SSEDecoder()
    assert decoder.feed(b"event: x\nid: 3\ndata: a\ndata: b\n") == []
    assert decoder.close() == []
    assert decoder.last_event_id == "3"  # the id field is applied when its line completes


def test_sse_heartbeats_are_activity_not_events() -> None:
    decoder = SSEDecoder()
    for _ in range(5):
        assert decoder.feed(b": ping\n\n") == []
    assert decoder.comments == 5
    assert decoder.activity == 10  # comment line + blank line each time
    decoder.feed(b"data: a\n")
    assert decoder.activity == 11
    assert decoder.close() == []


def test_sse_event_json() -> None:
    assert SSEEvent("message", '{"a": [1, 2]}', "").json() == {"a": [1, 2]}
    with pytest.raises(StreamProtocolError):
        SSEEvent("message", "{bad", "").json()
    with pytest.raises(StreamProtocolError):
        SSEEvent("message", "", "").json()


def test_sse_accepts_bytearray_and_memoryview() -> None:
    decoder = SSEDecoder()
    got = decoder.feed(bytearray(b"data: a\n\n")) + decoder.feed(memoryview(b"data: b\n\n"))
    assert [e.data for e in got] == ["a", "b"]


# ------------------------------------------------------------------------- NDJSON
def test_ndjson_line_ends_and_blank_lines() -> None:
    assert nd_all([b'{"a":1}\n{"b":2}\r\n\n  \n\t\r\n[3]\n'])[0] == [{"a": 1}, {"b": 2}, [3]]
    assert nd_all([b'{"a":', b"1}\r", b"\n"])[0] == [{"a": 1}]


def test_ndjson_byte_by_byte_and_fragmented() -> None:
    rng = random.Random(99)
    recs = [{"i": i, "t": "中" * rng.randint(0, 5), "x": [rng.random()]} for i in range(10_000)]
    data = b"".join(
        json.dumps(r, ensure_ascii=False).encode() + rng.choice([b"\n", b"\r\n"]) for r in recs
    )
    want = digest(recs)
    whole = nd_all([data])[0]
    frag = nd_all(fragments(data, rng, 50))[0]
    one = nd_all(bytewise(data))[0]
    assert [digest(whole), digest(frag), digest(one)] == [want] * 3


def test_ndjson_malformed_raise() -> None:
    decoder = NDJSONDecoder()
    got = decoder.feed(b'{"a":1}\n{"b": x}\n{"c":3}\n')
    assert got == [{"a": 1}]  # completed before the bad line
    with pytest.raises(StreamProtocolError) as info:
        decoder.feed(b"")
    assert info.value.line == 2
    assert info.value.offset == 8 + 6  # line start + position of "x"
    assert "invalid JSON" in str(info.value)


def test_ndjson_malformed_skip_counts_exactly() -> None:
    out, decoder = nd_all([b'{"a":1}\n{bad\n\xff\n{"c":3}\n'], on_malformed="skip")
    assert out == [{"a": 1}, {"c": 3}]
    assert decoder.malformed_count == 2
    assert [n for n, _ in decoder.malformed] == [2, 3]
    assert decoder.malformed[1][1].startswith("invalid UTF-8")
    many = b"".join(b"{%d\n" % i for i in range(150)) + b"7\n"
    out, decoder = nd_all(bytewise(many), on_malformed="skip")
    assert out == [7]
    assert decoder.malformed_count == 150
    assert len(decoder.malformed) == 100
    assert decoder.malformed[-1][0] == 100


def test_ndjson_final_line_policy() -> None:
    assert nd_all([b'{"a":1}\n{"b":2}'])[0] == [{"a": 1}, {"b": 2}]
    decoder = NDJSONDecoder(final_line="error")
    assert decoder.feed(b'{"a":1}\n{"b":2}') == [{"a": 1}]
    with pytest.raises(StreamProtocolError) as info:
        decoder.close()
    assert (info.value.line, info.value.offset) == (2, 8)
    with pytest.raises(StreamProtocolError) as again:
        decoder.close()
    assert again.value is info.value
    # a last line of only whitespace is not a value and not an error
    assert nd_all([b"[1]\n  "], final_line="error")[0] == [[1]]
    # a malformed final line follows on_malformed
    with pytest.raises(StreamProtocolError):
        nd_all([b"[1]\n{"])
    assert nd_all([b"[1]\n{"], on_malformed="skip")[0] == [[1]]


def test_ndjson_strict_utf8_offset() -> None:
    with pytest.raises(StreamProtocolError) as info:
        nd_all([b'[1]\n"ab\xffc"\n'])
    assert (info.value.line, info.value.offset) == (2, 4 + 3)
    assert "invalid UTF-8" in str(info.value)


def test_ndjson_line_limit_exact() -> None:
    n = 32
    value = b'"' + b"x" * (n - 2) + b'"'  # exactly n bytes
    for end in (b"\n", b"\r\n"):
        for feed in ([value + end], bytewise(value + end)):
            assert nd_all(feed, max_line_bytes=n)[0] == ["x" * (n - 2)]
    over = b"[1]\n" + b'"' + b"x" * (n - 1) + b'"\n'
    for feed in ([over], bytewise(over)):
        decoder = NDJSONDecoder(max_line_bytes=n)
        got: list[Any] = []
        with pytest.raises(StreamFrameTooLarge) as info:
            for chunk in feed:
                got += decoder.feed(chunk)
            decoder.close()
        assert got == [[1]]
        assert (info.value.what, info.value.offset) == ("line", 4 + n)
        assert len(decoder._pending) <= n + 1


def test_ndjson_total_limit_and_policies_validated() -> None:
    decoder = NDJSONDecoder(max_total_bytes=8)
    assert decoder.feed(b"[1]\n[2]\n[3]\n") == [[1], [2]]
    with pytest.raises(StreamFrameTooLarge) as info:
        decoder.close()
    assert (info.value.what, info.value.offset) == ("stream total", 8)
    with pytest.raises(ValueError):
        NDJSONDecoder(on_malformed="ignore")  # type: ignore[arg-type]
    with pytest.raises(ValueError):
        NDJSONDecoder(final_line="drop")  # type: ignore[arg-type]
    with pytest.raises(ValueError):
        NDJSONDecoder(max_line_bytes=0)


def test_ndjson_deep_nesting_is_malformed_not_a_crash() -> None:
    deep = b"[" * 100_000 + b"]" * 100_000 + b"\n"
    out, decoder = nd_all([deep, b"1\n"], on_malformed="skip")
    assert out == [1]
    assert decoder.malformed_count == 1


# --------------------------------------------------------------------------- text
def test_text_multibyte_split_everywhere() -> None:
    s = "héllo 中文 \U0001f600 end"
    raw = s.encode()
    for i in range(len(raw) + 1):
        for j in range(i, len(raw) + 1):
            d = TextDecoder(errors="strict")
            assert d.feed(raw[:i]) + d.feed(raw[i:j]) + d.feed(raw[j:]) + d.close() == s
    d = TextDecoder()
    assert "".join(d.feed(c) for c in bytewise(raw)) + d.close() == s


def test_text_replace_and_strict() -> None:
    d = TextDecoder()
    assert d.feed(b"a\xffb") == "a�b"
    d = TextDecoder()
    assert d.feed(b"x\xe2\x82") == "x"
    assert d.close() == "�"  # a sequence cut by EOF is replaced
    d = TextDecoder(errors="strict")
    assert d.feed(b"ok ") == "ok "
    assert d.feed(b"a\xffb") == "a"  # the valid prefix first
    with pytest.raises(StreamProtocolError) as info:
        d.feed(b"more")
    assert info.value.offset == 4
    d = TextDecoder(errors="strict")
    assert d.feed(b"ab\xe2\x82") == "ab"
    with pytest.raises(StreamProtocolError) as info:
        d.feed(b"z")  # the held bytes started at offset 2
    assert info.value.offset == 2
    d = TextDecoder(errors="strict")
    d.feed(b"ab\xe2\x82")
    with pytest.raises(StreamProtocolError) as info:
        d.close()
    assert info.value.offset == 2
    with pytest.raises(ValueError):
        TextDecoder(errors="ignore")  # type: ignore[arg-type]


def test_text_total_limit() -> None:
    d = TextDecoder(max_total_bytes=4)
    assert d.feed(b"abcd") == "abcd"
    with pytest.raises(StreamFrameTooLarge) as info:
        d.feed(b"e")
    assert info.value.offset == 4
    d = TextDecoder(max_total_bytes=4)
    assert d.feed(b"abcdef") == "abcd"
    with pytest.raises(StreamFrameTooLarge):
        d.close()


# -------------------------------------------------------------------------- bytes
def test_bytes_chunker_sizes() -> None:
    c = BytesChunker(max_chunk_bytes=4)
    assert c.feed(b"") == []
    assert c.feed(b"abcdefghij") == [b"abcd", b"efgh", b"ij"]
    assert c.feed(b"abcd") == [b"abcd"]
    assert c.close() == []
    big = BytesChunker()
    parts = big.feed(b"x" * (200 * KiB))
    assert [len(p) for p in parts] == [64 * KiB] * 3 + [8 * KiB]
    with pytest.raises(ValueError):
        BytesChunker(max_chunk_bytes=0)


def test_bytes_chunker_total_limit() -> None:
    c = BytesChunker(max_chunk_bytes=4, max_total_bytes=6)
    assert c.feed(b"abcdefgh") == [b"abcd", b"ef"]
    with pytest.raises(StreamFrameTooLarge) as info:
        c.feed(b"x")
    assert (info.value.what, info.value.offset) == ("stream total", 6)


# -------------------------------------------------- sticky failure and closed state
Factory = Callable[[], Any]

_FAILING: list[tuple[str, Factory, bytes]] = [
    ("sse", lambda: SSEDecoder(max_line_bytes=4), b"data: x\n"),
    ("ndjson", NDJSONDecoder, b"{bad\n"),
    ("text", lambda: TextDecoder(errors="strict"), b"\xff"),
    ("bytes", lambda: BytesChunker(max_total_bytes=1), b"xy"),
]


@pytest.mark.parametrize(
    ("factory", "bad"), [f[1:] for f in _FAILING], ids=[f[0] for f in _FAILING]
)
def test_sticky_failure(factory: Factory, bad: bytes) -> None:
    decoder = factory()
    with pytest.raises(StreamProtocolError) as info:
        out = decoder.feed(bad)
        decoder.feed(b"")  # if the first call delivered items, the error comes next
        raise AssertionError(f"no error, got {out!r}")
    for call in (lambda: decoder.feed(b"ok\n"), decoder.close, decoder.close):
        with pytest.raises(StreamProtocolError) as again:
            call()
        assert again.value is info.value


_CLOSING: list[tuple[str, Factory, object]] = [
    ("sse", SSEDecoder, []),
    ("ndjson", NDJSONDecoder, []),
    ("text", TextDecoder, ""),
    ("bytes", BytesChunker, []),
]


@pytest.mark.parametrize(
    ("factory", "empty"), [f[1:] for f in _CLOSING], ids=[f[0] for f in _CLOSING]
)
def test_closed_decoder(factory: Factory, empty: object) -> None:
    decoder = factory()
    decoder.feed(b"1\n")
    decoder.close()
    with pytest.raises(ValueError, match="decoder is closed"):
        decoder.feed(b"x")
    assert decoder.close() == empty
    assert decoder.close() == empty


def test_dispatched_id_follows_dispatch_not_the_id_line() -> None:
    d = SSEDecoder()
    d.feed(b"id: 1\ndata: a\n\nid: 2\n")
    assert (d.last_event_id, d.dispatched_id) == ("2", "1")  # block 2 is unfinished
    d.feed(b"\n")  # an id-only block dispatches no event but sets the id (WHATWG step 1)
    assert d.dispatched_id == "2"
    d.feed(b"id\n\n")  # an empty id resets it
    assert d.dispatched_id == ""
