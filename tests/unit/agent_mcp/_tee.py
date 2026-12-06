"""STDIO proxy for the tests: ``_tee.py RAW_OUT -- cmd ...``.

Passes the client's stdin to the server and the server's stdout back, keeping
the server's exact stdout bytes in RAW_OUT (to prove nothing but JSON-RPC was
written there). The server's stderr is inherited. Exits with the server's code.
"""

from __future__ import annotations

import os
import subprocess
import sys
import threading
from pathlib import Path


def main() -> int:
    raw_out = Path(sys.argv[1])
    if sys.argv[2] != "--":
        raise SystemExit("usage: _tee.py RAW_OUT -- cmd ...")
    with raw_out.open("wb") as raw:
        child = subprocess.Popen(sys.argv[3:], stdin=subprocess.PIPE, stdout=subprocess.PIPE)
        assert child.stdin is not None and child.stdout is not None
        sink = child.stdin

        def pump_in() -> None:
            for line in iter(sys.stdin.buffer.readline, b""):
                try:
                    sink.write(line)
                    sink.flush()
                except OSError:
                    break
            sink.close()

        threading.Thread(target=pump_in, daemon=True).start()
        for line in iter(child.stdout.readline, b""):
            raw.write(line)
            raw.flush()
            sys.stdout.buffer.write(line)
            sys.stdout.buffer.flush()
        return child.wait()


if __name__ == "__main__":
    code = main()
    sys.stdout.flush()
    os._exit(code)  # the stdin pump may still block in readline
