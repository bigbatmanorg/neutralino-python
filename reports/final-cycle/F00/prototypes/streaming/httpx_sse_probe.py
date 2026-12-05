# ruff: noqa: E501 - long result lines are the report output
"""Measures httpx-sse (the installed version) against the WHATWG rules.

Run: uv run --no-project --with httpx==0.29.0 --with httpx-sse==0.4.3 python httpx_sse_probe.py
     python -I httpx_sse_probe.py   (with httpx and httpx-sse installed)
Not a pass/fail test of our code: it prints what the library does.
"""

from __future__ import annotations

import random
import sys
import time
import tracemalloc
from collections.abc import Iterator
from importlib.metadata import version
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

import httpx
from httpx_sse import EventSource, SSEError
from sse_cases import CASES
from sse_reference import reference_events


def run(chunks: list[bytes], ctype: str = "text/event-stream") -> list[tuple[str, str, str]]:
    resp = httpx.Response(200, headers={"content-type": ctype}, content=iter(chunks))
    return [(e.event, e.data, e.id) for e in EventSource(resp).iter_sse()]


def conformance() -> int:
    bad = 0
    for name, chunks, expected, _, _ in CASES:
        got = run(chunks)
        ok = got == expected
        bad += not ok
        print(
            f"  {'ok  ' if ok else 'DIFF'} {name}" + ("" if ok else f": got {got} want {expected}")
        )
    return bad


def retry_values() -> None:
    for raw in (b"1500", b"+5", b" 5", b"-5", chr(0x0665).encode(), b"1_000", b"5 "):
        resp = httpx.Response(
            200,
            headers={"content-type": "text/event-stream"},
            content=iter([b"retry: " + raw + b"\ndata: x\n\n"]),
        )
        ev = next(iter(EventSource(resp).iter_sse()))
        print(
            f"  retry: {raw!r} -> event.retry={ev.retry!r} (WHATWG: {int(raw) if raw.isdigit() else None})"
        )


def charset_and_ctype() -> None:
    got = run(["data: é\n\n".encode()], "text/event-stream; charset=iso-8859-1")
    print(
        f"  UTF-8 'e-acute' with charset=iso-8859-1 header -> data={got[0][1]!r} (WHATWG: always UTF-8 -> 'é')"
    )
    for ct in (
        "text/event-streaming",
        "application/text/event-stream+x",
        "TEXT/EVENT-STREAM",
        "Text/Event-Stream; charset=utf-8",
    ):
        try:
            run([b"data: a\n\n"], ct)
            print(f"  content-type {ct!r}: accepted")
        except SSEError:
            print(f"  content-type {ct!r}: rejected (SSEError)")


def memory_line(total_mib: int) -> None:
    def gen() -> Iterator[bytes]:
        yield b"data: "
        for _ in range(total_mib * 16):
            yield b"a" * 65536

    resp = httpx.Response(200, headers={"content-type": "text/event-stream"}, content=gen())
    tracemalloc.start()
    t0 = time.perf_counter()
    n = sum(1 for _ in EventSource(resp).iter_sse())
    _, peak = tracemalloc.get_traced_memory()
    tracemalloc.stop()
    print(
        f"  {total_mib} MiB single line without newline: {n} events, no error, "
        f"tracemalloc peak {peak / 1048576:.1f} MiB, {time.perf_counter() - t0:.2f} s"
    )


def memory_event(total_mib: int) -> None:
    def gen() -> Iterator[bytes]:
        line = b"data: " + b"b" * 1018 + b"\n"  # 1 KiB per line, never a blank line
        for _ in range(total_mib * 1024 // 64):
            yield line * 64

    resp = httpx.Response(200, headers={"content-type": "text/event-stream"}, content=gen())
    tracemalloc.start()
    n = sum(1 for _ in EventSource(resp).iter_sse())
    _, peak = tracemalloc.get_traced_memory()
    tracemalloc.stop()
    print(
        f"  {total_mib} MiB of data lines in one unfinished event: {n} events, tracemalloc peak {peak / 1048576:.1f} MiB"
    )


def differential(iterations: int = 3000) -> None:
    rng = random.Random(424242)  # noqa: S311 - test data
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
    diff = 0
    first: list[str] = []
    for _ in range(iterations):
        data = b"".join(rng.choice(atoms) for _ in range(rng.randint(0, 200)))
        ref = reference_events(data)[0]
        got = run([data])
        if got != ref:
            diff += 1
            if len(first) < 3:
                first.append(f"{data[:60]!r}... got {got[:2]} want {ref[:2]}")
    print(f"  {diff} of {iterations} random streams differ from the WHATWG oracle")
    for f in first:
        print("   e.g.", f)


def main() -> None:
    print(
        f"httpx {version('httpx')}, httpx-sse {version('httpx-sse')}, python {sys.version.split()[0]} {sys.platform}"
    )
    print("conformance cases (sse_cases.py):")
    bad = conformance()
    print(f"  -> {bad} of {len(CASES)} cases differ")
    print("retry parsing:")
    retry_values()
    print("charset and content-type:")
    charset_and_ctype()
    print("memory bounds (no limit options exist in the API):")
    memory_line(64)
    memory_event(64)
    print("differential fuzz:")
    differential()


if __name__ == "__main__":
    main()
