"""Child process for tx_test.py: ``apply`` one request, or ``hold`` a lock until killed."""

from __future__ import annotations

import json
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))  # -I drops the script directory

import projlock
import service


def main() -> int:
    cmd = sys.argv[1]
    if cmd == "apply":
        workspace, project, request_file = Path(sys.argv[2]), sys.argv[3], Path(sys.argv[4])
        go = Path(sys.argv[5]) if len(sys.argv) > 5 else None
        request = json.loads(request_file.read_text("utf-8"))
        if go is not None:  # start barrier for the concurrency scenario
            print("READY", flush=True)
            deadline = time.monotonic() + 30
            while not go.exists():
                if time.monotonic() > deadline:
                    return 3
                time.sleep(0.001)
        result = service.apply_commands(workspace, project, request, allow_write=True)
        print("RESULT " + json.dumps(result, sort_keys=True), flush=True)
        return 0
    if cmd == "hold":
        kind, root = sys.argv[2], Path(sys.argv[3])
        lock = projlock.ProjectLock(root) if kind == "os" else projlock.ExclusiveFileLock(root)
        lock.acquire()
        print("HELD", flush=True)
        time.sleep(120)
        return 0
    return 2


if __name__ == "__main__":
    sys.exit(main())
