"""Transparent STDIO proxy: ``stdio_tee.py RAW_OUT TRACE STDERR -- cmd ...``.

Copies the client's stdin to the child and the child's stdout back, keeping the
exact server stdout bytes in RAW_OUT, a timestamped two-way trace in TRACE and
the child's stderr in STDERR. Exits with the child's exit code.
"""

from __future__ import annotations

import subprocess
import sys
import threading
import time
from pathlib import Path


def main() -> int:
    raw_out, trace, err = (Path(p) for p in sys.argv[1:4])
    assert sys.argv[4] == "--"
    t0 = time.monotonic()
    lock = threading.Lock()
    with raw_out.open("wb") as raw, trace.open("wb") as tr, err.open("wb") as errf:
        child = subprocess.Popen(
            sys.argv[5:], stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=errf
        )
        assert child.stdin is not None and child.stdout is not None

        def note(direction: bytes, line: bytes) -> None:
            with lock:
                tr.write(
                    b"%8.3f %s " % (time.monotonic() - t0, direction) + line.rstrip(b"\r\n") + b"\n"
                )
                tr.flush()

        def pump_in() -> None:
            src = sys.stdin.buffer
            for line in iter(src.readline, b""):
                note(b"C>S", line)
                try:
                    child.stdin.write(line)  # type: ignore[union-attr]
                    child.stdin.flush()  # type: ignore[union-attr]
                except OSError:
                    break
            child.stdin.close()  # type: ignore[union-attr]

        threading.Thread(target=pump_in, daemon=True).start()
        out = sys.stdout.buffer
        for line in iter(child.stdout.readline, b""):
            raw.write(line)
            raw.flush()
            note(b"S>C", line)
            out.write(line)
            out.flush()
        return child.wait()


if __name__ == "__main__":
    sys.exit(main())
