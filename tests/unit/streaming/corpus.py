"""Deterministic SSE corpus shared by the decoder tests, the HTTP fixture and the RPC relay.
Ported from the F00 prototype (reports/final-cycle/F00/prototypes/streaming/corpus.py)."""

from __future__ import annotations

import random


def make_sse_corpus(n: int, seed: int) -> tuple[bytes, list[tuple[str, str, str]]]:
    """Returns (stream bytes, expected [(event, data, id)]) for ``n`` events with mixed
    line ends, heartbeats, event types, ids, retry fields and non-ASCII data."""
    rng = random.Random(seed)
    eols = [b"\n", b"\r\n", b"\r"]
    words = ["alpha", "beta", "été", "中文", "\U0001f600", "a:b", " lead", ""]
    buf = bytearray()
    expected: list[tuple[str, str, str]] = []
    last_id = ""
    for i in range(n):
        eol = rng.choice(eols)
        if rng.random() < 0.1:
            buf += b": heartbeat" + eol + eol
        lines = [
            " ".join(rng.choice(words) for _ in range(rng.randint(0, 6)))
            for _ in range(rng.randint(1, 3))
        ]
        etype = rng.choice(["", "", "delta", "done"])
        if etype:
            buf += b"event: " + etype.encode() + eol
        if rng.random() < 0.5:
            last_id = str(i)
            buf += b"id: " + last_id.encode() + eol
        if rng.random() < 0.05:
            buf += b"retry: " + str(rng.randint(0, 5000)).encode() + eol
        for line in lines:
            buf += b"data: " + line.encode() + eol
        buf += eol
        expected.append((etype or "message", "\n".join(lines), last_id))
    return bytes(buf), expected
