"""CLI adapter over service.py: prints the service result as JSON.

    python -I cli_adapter.py apply   --workspace W --project P --request FILE [--allow-write]
    python -I cli_adapter.py inspect --workspace W --project P

Exit codes follow neutralino.cli: 0 ok, 1 failed, 3 invalid input/conflict, 4 environment.
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))  # -I drops the script directory

import service

EXIT = {"IO_ERROR": 1, "TIMEOUT": 1, "EXECUTION_FAILED": 1, "CANCELLED": 1, "DEPENDENCY_MISSING": 4}


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(prog="neutralino project")
    sub = ap.add_subparsers(dest="cmd", required=True)
    for name in ("apply", "inspect"):
        s = sub.add_parser(name)
        s.add_argument("--workspace", type=Path, required=True)
        s.add_argument("--project", required=True)
        if name == "apply":
            s.add_argument("--request", type=Path, required=True)
            s.add_argument("--allow-write", action="store_true")
    a = ap.parse_args(argv)
    if a.cmd == "apply":
        request = json.loads(a.request.read_text("utf-8"))
        result = service.apply_commands(a.workspace, a.project, request, allow_write=a.allow_write)
    else:
        result = service.inspect_project(a.workspace, a.project)
    sys.stdout.write(json.dumps(result, sort_keys=True) + "\n")
    return 0 if result["ok"] else EXIT.get(result["error"]["code"], 3)


if __name__ == "__main__":
    sys.exit(main())
