"""Extract the emoji id -> characters allowlist used by Python validation.

The renderer bundles ``@emoji-mart/data`` (set 15, native) for the emoji
pickers (offline, no CDN). Python validates every ``select``/value event
against the same ids and characters (default glyph plus skin variants), kept
in ``src/neutralino/_data/ui/emoji.json`` so no Node is needed at runtime.

Run: uv run python tools/emoji_data.py [--check]
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]
PKG = REPO / "node_modules" / "@emoji-mart" / "data"
SRC = PKG / "sets" / "15" / "native.json"
OUT = REPO / "src" / "neutralino" / "_data" / "ui" / "emoji.json"


def build() -> str:
    version = json.loads((PKG / "package.json").read_text("utf-8"))["version"]
    data = json.loads(SRC.read_text("utf-8"))
    emojis = {eid: [s["native"] for s in e["skins"]] for eid, e in sorted(data["emojis"].items())}
    categories = {c["id"]: c["emojis"] for c in data["categories"]}
    out = {
        "source": f"@emoji-mart/data {version} sets/15/native.json (MIT)",
        "categories": categories,
        "emojis": emojis,
    }
    return json.dumps(out, ensure_ascii=False, sort_keys=True, separators=(",", ":")) + "\n"


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--check", action="store_true")
    a = ap.parse_args()
    text = build()
    current = OUT.read_text("utf-8") if OUT.exists() else None
    if current == text:
        print("emoji data up to date")
        return 0
    if a.check:
        print(f"out of date: {OUT.relative_to(REPO)} (run tools/emoji_data.py)", file=sys.stderr)
        return 1
    OUT.write_text(text, "utf-8", newline="\n")
    print(f"wrote {OUT.relative_to(REPO)} ({len(text.encode())} bytes)")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
