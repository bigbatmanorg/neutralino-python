"""Dynamic inspection fixture: importing never finishes.

It records its pid and starts a child (same process group) that also
sleeps, then sleeps itself: the inspection must time out and kill both.
"""

from __future__ import annotations

import os
import pathlib
import subprocess
import sys
import time

_OUT = pathlib.Path(os.environ["F05_PID_FILE"])
_child = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(120)"])
_OUT.write_text(f"{os.getpid()} {_child.pid}\n", encoding="utf-8")
time.sleep(120)


def never() -> None:
    pass
