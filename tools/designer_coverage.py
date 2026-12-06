"""Designer coverage ledger (F04, spec 05 "Catalogue coverage").

Every UI contract type classified (visual, structural, behavior,
trusted_code_only, unsupported) with its palette category, and every prop
kind with the Designer editor that edits it, from
``neutralino.development.designer_meta``. Writes
``reports/final-cycle/F04/coverage.json``.

    uv run python tools/designer_coverage.py [--check]

Fails on a gap (an unknown family or prop kind, a reason missing, an override
naming no type); ``--check`` also fails when the ledger on disk is stale.
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]
LEDGER = REPO / "reports" / "final-cycle" / "F04" / "coverage.json"


def render() -> tuple[str, list[str]]:
    from neutralino.development.design import contract_digest, contracts
    from neutralino.development.designer_meta import coverage

    data = coverage(contracts(), contract_digest())
    return json.dumps(data, indent=2, ensure_ascii=False) + "\n", list(data["gaps"])


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="Designer coverage ledger (F04).")
    ap.add_argument("--check", action="store_true", help="fail when the ledger is stale")
    args = ap.parse_args(argv)
    text, gaps = render()
    for g in gaps:
        print(f"designer coverage gap: {g}", file=sys.stderr)
    if args.check:
        current = LEDGER.read_text("utf-8") if LEDGER.is_file() else ""
        if current != text:
            print(
                f"{LEDGER} is stale: run uv run python tools/designer_coverage.py",
                file=sys.stderr,
            )
            return 1
    else:
        LEDGER.parent.mkdir(parents=True, exist_ok=True)
        LEDGER.write_text(text, "utf-8", newline="\n")
        data = json.loads(text)
        print(f"{data['types']} types {data['classes']}; {len(data['kinds'])} prop kinds")
    return 1 if gaps else 0


if __name__ == "__main__":
    raise SystemExit(main())
