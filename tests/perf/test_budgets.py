"""F09-03 resource and performance budgets that need no window: SDK import set
and time, SSE decoding, PTY throughput, the terminal/text/log buffers behind
Terminal, StreamingMarkdown and LogViewer, and the package payload sizes.

Each bound is the measured baseline with headroom; the baseline, machine and
method are in reports/final-cycle/F09/README-platform.md. Timing tests take the
best of N runs and are ``serial`` (the gate runs them without parallel load).
A budget is a regression guard: raising one needs a new measurement and a note
in that README.
"""

from __future__ import annotations

import hashlib
import json
import os
import random
import re
import subprocess
import sys
import time
import zipfile
from collections.abc import Callable
from pathlib import Path

import pytest

from neutralino.streaming._decoders import SSEDecoder
from neutralino.ui._assets import renderer_dir, renderer_manifest
from neutralino.ui._logstore import LogStore
from neutralino.ui._termlog import TermLog
from neutralino.ui._textlog import TextLog
from tests.unit.streaming.corpus import make_sse_corpus

REPO = Path(__file__).resolve().parents[2]
MIB = 1024 * 1024


def best_of(n: int, fn: Callable[[], object]) -> float:
    """The fastest of ``n`` runs of ``fn`` in seconds (the cost, not the noise)."""
    times: list[float] = []
    for _ in range(n):
        t0 = time.perf_counter()
        fn()
        times.append(time.perf_counter() - t0)
    return min(times)


# ------------------------------------------------------------------ import set
IMPORT_PROBE = """
import importlib, json, sys
before = set(sys.modules)
importlib.import_module({module!r})
print(json.dumps(sorted(set(sys.modules) - before)))
"""

# Never loaded by ``import neutralino``: the UI, the process/PTY and streaming
# layers, the development side and the optional HTTP/MCP/ConPTY packages.
NOT_BY_SDK = (
    "neutralino.ui",
    "neutralino.process",
    "neutralino.streaming",
    "neutralino.designer",
    "neutralino.development",
    "neutralino.mcp",
    "neutralino.cli",
    "neutralino.devtools",
    "pty",
    "httpx2",
    "httpx",
    "mcp",
    "winpty",
)
# ``import neutralino.ui`` (an ordinary UI app) loads no PTY, HTTP or MCP layer:
# a Terminal or a stream imports them when the app uses one.
NOT_BY_UI = (
    "neutralino.process",
    "neutralino.streaming",
    "neutralino.designer",
    "neutralino.development",
    "neutralino.mcp",
    "pty",
    "httpx2",
    "httpx",
    "mcp",
    "winpty",
)


def loaded_by(module: str) -> list[str]:
    out = subprocess.run(
        [sys.executable, "-c", IMPORT_PROBE.format(module=module)],
        check=True,
        capture_output=True,
        text=True,
        encoding="utf-8",
        timeout=120,
    )
    return json.loads(out.stdout.strip().splitlines()[-1])


def matching(names: list[str], banned: tuple[str, ...]) -> list[str]:
    return [m for m in names if any(m == b or m.startswith(b + ".") for b in banned)]


@pytest.mark.parametrize(
    ("module", "banned"), [("neutralino", NOT_BY_SDK), ("neutralino.ui", NOT_BY_UI)]
)
def test_import_set_has_no_eager_heavy_layer(module: str, banned: tuple[str, ...]) -> None:
    names = loaded_by(module)
    assert module in names  # the probe really imported it in a fresh interpreter
    assert matching(names, banned) == []


# ----------------------------------------------------------------- import time
# Wall time of a fresh interpreter importing the module, minus one that imports
# nothing, best of 5. Baseline: 87-98 ms (neutralino), 146-148 ms (neutralino.ui).
IMPORT_BUDGET_S = {"neutralino": 0.35, "neutralino.ui": 0.5}


@pytest.mark.serial
@pytest.mark.parametrize("module", sorted(IMPORT_BUDGET_S))
def test_import_time_budget(module: str) -> None:
    def run(code: str) -> Callable[[], object]:
        return lambda: subprocess.run([sys.executable, "-c", code], check=True, timeout=60)

    empty = best_of(5, run("pass"))
    cost = best_of(5, run(f"import {module}")) - empty
    print(f"import {module}: {cost * 1000:.0f} ms (interpreter alone {empty * 1000:.0f} ms)")
    assert cost < IMPORT_BUDGET_S[module], cost


# ------------------------------------------------------------------ import RSS
# Peak resident memory (VmHWM, KiB) of a fresh interpreter after the import
# (and, for the UI, after building a 1,000-node page without a window).
# Baseline: interpreter alone 10,176; neutralino 30,140; neutralino.ui with
# 1,000 nodes 39,064.
RSS_PROBE = """
import re
{code}
print(re.search(r"VmHWM:\\s+(\\d+)", open("/proc/self/status", encoding="ascii").read()).group(1))
"""
RSS_BUDGET_KIB = {
    "import neutralino": 45_000,
    "from neutralino import ui\n"
    "app = ui.AsyncApplication(title='probe')\n"
    "with app.page('/'):\n"
    "    for i in range(1000): ui.Text(f'x{i}')": 60_000,
}


@pytest.mark.skipif(not Path("/proc/self/status").exists(), reason="Linux /proc (VmHWM)")
@pytest.mark.parametrize("code", list(RSS_BUDGET_KIB), ids=["neutralino", "ui-1000-nodes"])
def test_import_peak_rss_budget(code: str) -> None:
    out = subprocess.run(
        [sys.executable, "-c", RSS_PROBE.format(code=code)],
        check=True,
        capture_output=True,
        text=True,
        encoding="utf-8",
        timeout=120,
    )
    kib = int(out.stdout.strip().splitlines()[-1])
    print(f"peak RSS {kib} KiB: {code.splitlines()[0]}")
    assert kib < RSS_BUDGET_KIB[code], kib


# ------------------------------------------------------------------------ SSE
# 10,000 events (576 KB) in random 1-97 byte fragments. Baseline 57 ms.
SSE_BUDGET_S = 0.5


@pytest.mark.serial
def test_sse_decoding_10k_fragmented_events_budget() -> None:
    data, expected = make_sse_corpus(10_000, seed=20261205)
    rng = random.Random(7)
    chunks: list[bytes] = []
    i = 0
    while i < len(data):
        n = rng.randint(1, 97)
        chunks.append(data[i : i + n])
        i += n
    got: list[tuple[str, str, str]] = []

    def decode() -> None:
        got.clear()
        decoder = SSEDecoder()
        for chunk in chunks:
            got.extend((e.event, e.data, e.id) for e in decoder.feed(chunk))
        got.extend((e.event, e.data, e.id) for e in decoder.close())

    cost = best_of(5, decode)
    assert got == expected  # the timed decode is also the correct one
    print(f"SSE 10k events, {len(chunks)} chunks: {cost * 1000:.0f} ms")
    assert cost < SSE_BUDGET_S, cost


# ------------------------------------------------------------------------ PTY
# 10 MiB through a real POSIX pseudo-terminal into TerminalSession.read, every
# byte checked. Baseline 114 ms (92 MiB/s); budget 2 s (5 MiB/s).
PTY_BUDGET_S = 2.0
PTY_WRITER = (
    "import sys\n"
    "w = sys.stdout.buffer\n"
    "for i in range({lines}):\n"
    "    w.write(b'%08d' % i + b'x' * 63 + b'\\n')\n"
    "w.flush()\n"
)


@pytest.mark.serial
@pytest.mark.skipif(sys.platform == "win32", reason="POSIX PTY (ConPTY is measured on Windows)")
def test_pty_ten_mib_throughput_and_integrity(tmp_path: Path) -> None:
    from neutralino.process import TerminalSession

    lines = 10 * MIB // 72
    # the terminal turns each "\n" into "\r\n" (onlcr)
    want = hashlib.sha256(b"".join(b"%08d" % i + b"x" * 63 + b"\r\n" for i in range(lines)))
    digests: list[str] = []

    def run() -> None:
        h, n = hashlib.sha256(), 0
        with TerminalSession(
            [sys.executable, "-c", PTY_WRITER.format(lines=lines)], cwd=tmp_path
        ) as s:
            s.start()
            while (chunk := s.read(timeout=30)) is not None:
                assert chunk, "no output for 30 s"
                h.update(chunk)
                n += len(chunk)
            s.wait(10)
        assert n == lines * 73, n
        digests.append(h.hexdigest())

    cost = best_of(3, run)
    assert digests == [want.hexdigest()] * 3  # no byte lost, added or reordered
    print(f"PTY 10 MiB: {cost * 1000:.0f} ms ({lines * 73 / MIB / cost:.0f} MiB/s)")
    assert cost < PTY_BUDGET_S, cost


# ------------------------------------------- Terminal, StreamingMarkdown, LogViewer
# The Python-side buffers: TermLog (Terminal), TextLog (StreamingText/Markdown)
# and LogStore (LogViewer). Baselines: 0.6 ms, 13 ms, 410 ms.
TERMLOG_BUDGET_S = 0.1
TEXTLOG_BUDGET_S = 0.25
LOGSTORE_BUDGET_S = 2.5


@pytest.mark.serial
def test_termlog_ten_mib_append_budget() -> None:
    piece = b"x" * (32 * 1024)

    def fill() -> None:
        log = TermLog(MIB)  # no reader: the ring keeps the newest MiB
        for _ in range(10 * MIB // len(piece)):
            assert log.append(piece, timeout=0)
        assert log.head == 10 * MIB

    cost = best_of(5, fill)
    print(f"TermLog 10 MiB: {cost * 1000:.1f} ms")
    assert cost < TERMLOG_BUDGET_S, cost


@pytest.mark.serial
def test_textlog_100k_chars_in_token_deltas_budget() -> None:
    text = "lorem ipsum *dolor* sit `amet`, été 中文 " * 2600
    assert len(text) >= 100_000
    deltas = [text[i : i + 5] for i in range(0, len(text), 5)]

    def stream() -> None:
        log = TextLog(1_000_000)
        for d in deltas:
            log.append(d)
        log.finish()
        assert log.text == text

    cost = best_of(5, stream)
    print(f"TextLog {len(text)} chars in {len(deltas)} deltas: {cost * 1000:.1f} ms")
    assert cost < TEXTLOG_BUDGET_S, cost


@pytest.mark.serial
def test_logstore_100k_records_budget() -> None:
    records = [{"message": f"record {i} " + "x" * 40, "level": "info"} for i in range(150_000)]
    stores: list[LogStore] = []

    def fill() -> None:
        s = LogStore(max_records=100_000, max_bytes=64 << 20)
        s.extend(records)
        stores.append(s)

    cost = best_of(3, fill)
    s = stores[-1]
    assert (s.total, s.dropped) == (100_000, 50_000)  # bounded, the drop counted
    print(f"LogStore 150k records (100k kept): {cost * 1000:.0f} ms")
    assert cost < LOGSTORE_BUDGET_S, cost


# -------------------------------------------------------------------- payload
# Bytes. Baselines (2026-12-06, renderer build 55c96b124eb3): renderer initial
# load 1,540,501; renderer total 5,554,384; runtime payload of a desktop build
# (vendored neutralino) 9,307,980; wheel 5,191,227; sdist 4,667,792.
RENDERER_INITIAL_BUDGET = 1_900_000
RENDERER_TOTAL_BUDGET = 7_000_000
RUNTIME_PAYLOAD_BUDGET = 11_500_000
WHEEL_BUDGET = 6_500_000
SDIST_BUDGET = 6_000_000


def test_renderer_initial_load_and_total_budget() -> None:
    root = renderer_dir()
    index = (root / "index.html").read_text("utf-8")
    eager = re.findall(r'(?:src|href)="\./(assets/[^"]+\.(?:js|css))"', index)
    assert any(e.endswith(".js") for e in eager), eager
    initial = sum((root / e).stat().st_size for e in eager)
    total = renderer_manifest()["total_bytes"]
    print(f"renderer: initial {initial}, total {total}")
    assert initial < RENDERER_INITIAL_BUDGET, (initial, eager)
    assert total < RENDERER_TOTAL_BUDGET, total


def test_runtime_payload_of_a_desktop_build_budget(tmp_path: Path) -> None:
    from neutralino.development import packaging

    names, left_out = packaging._vendor_packages(tmp_path)  # pyright: ignore[reportPrivateUsage]
    assert names == ["neutralino", "websockets"]
    assert {e["path"] for e in left_out} >= {"_data/designer", "mcp", "development"}
    size = sum(f.stat().st_size for f in (tmp_path / "neutralino").rglob("*") if f.is_file())
    print(f"runtime payload (vendored neutralino): {size}")
    assert size < RUNTIME_PAYLOAD_BUDGET, size


@pytest.mark.slow
def test_wheel_and_sdist_size_budget(tmp_path: Path) -> None:
    r = subprocess.run(
        [
            sys.executable,
            str(REPO / "tools" / "build_dist.py"),
            "--no-prepare",
            "--out",
            str(tmp_path),
        ],
        env={**os.environ, "UV_OFFLINE": "1"},  # the build backend from the uv cache only
        capture_output=True,
        text=True,
        encoding="utf-8",
        timeout=600,
        check=False,
    )
    if r.returncode != 0 and "offline" in r.stderr.lower():
        pytest.skip(f"BLOCKED: uv_build not in the uv cache ({r.stderr.strip()[-300:]})")
    assert r.returncode == 0, r.stdout[-3000:] + r.stderr[-3000:]
    wheel = next(tmp_path.glob("*.whl"))
    sdist = next(tmp_path.glob("*.tar.gz"))
    with zipfile.ZipFile(wheel) as z:
        assert any(n.startswith("neutralino/_data/renderer/") for n in z.namelist())
    print(f"wheel {wheel.stat().st_size}, sdist {sdist.stat().st_size}")
    assert wheel.stat().st_size < WHEEL_BUDGET
    assert sdist.stat().st_size < SDIST_BUDGET
