"""Generate the API Explorer's static assets from contracts/api-inventory.json.

Outputs (committed, never edited by hand):
  examples/api_explorer/frontend/catalog.json      inventory subset the explorer shows
  examples/api_explorer/frontend/neutralino.js     pinned official client (copy)
  examples/api_explorer/frontend/python-bridge.mjs SDK RPC companion (copy)

The catalog is data only. Which entries may be called, and under which
conditions, is decided at run time by examples/api_explorer/app.py from the
``safety`` class carried here.

Run:  uv run python tools/generate_explorer.py          (write)
      uv run python tools/generate_explorer.py --check  (exit 1 if output differs)
"""

from __future__ import annotations

import argparse
import hashlib
import json
import sys
from pathlib import Path
from typing import Any

REPO = Path(__file__).resolve().parents[1]
INVENTORY = REPO / "contracts" / "api-inventory.json"
OUT_DIR = REPO / "examples" / "api_explorer" / "frontend"
CLIENT_JS = REPO / "src" / "neutralino" / "templates" / "default" / "frontend" / "neutralino.js"
BRIDGE = REPO / "src" / "neutralino" / "frontend" / "python-bridge.mjs"

ARG_KEYS = ("name", "python_name", "type", "required", "default", "positional", "doc")
ENTRY_KEYS = ("namespace", "upstream_name", "category", "status", "safety", "returns", "notes")


def build_catalog(inv: dict[str, Any], inv_bytes: bytes) -> dict[str, Any]:
    entries: list[dict[str, Any]] = []
    for e in sorted(inv["entries"], key=lambda x: x["id"]):
        out: dict[str, Any] = {"id": e["id"]}
        for k in ENTRY_KEYS:
            out[k] = e.get(k)
        py = e.get("python") or {}
        out["python"] = {
            "namespace": py.get("namespace"),
            "name": py.get("name"),
            "kind": py.get("kind"),
        }
        out["args"] = [{k: a.get(k) for k in ARG_KEYS} for a in e.get("args", [])]
        out["errors"] = list(e.get("errors", []))
        out["events"] = list(e.get("events", []))
        out["os"] = list(e.get("os", []))
        out["modes"] = list(e.get("modes", []))
        entries.append(out)
    namespaces = sorted({e["python"]["namespace"] or e["namespace"] for e in entries})
    return {
        "generated_by": "tools/generate_explorer.py",
        "source": "contracts/api-inventory.json",
        "source_sha256": hashlib.sha256(inv_bytes).hexdigest(),
        "schema_version": inv.get("schema_version"),
        "upstream": inv.get("upstream"),
        "statuses": inv.get("statuses", {}),
        "namespaces": namespaces,
        "entries": entries,
    }


def render() -> dict[Path, bytes]:
    inv_bytes = INVENTORY.read_bytes()
    catalog = build_catalog(json.loads(inv_bytes), inv_bytes)
    text = json.dumps(catalog, indent=1, ensure_ascii=False) + "\n"
    return {
        OUT_DIR / "catalog.json": text.encode(),
        OUT_DIR / "neutralino.js": CLIENT_JS.read_bytes(),
        OUT_DIR / "python-bridge.mjs": BRIDGE.read_bytes(),
    }


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0] if __doc__ else None)
    ap.add_argument("--check", action="store_true", help="fail if committed output differs")
    args = ap.parse_args(argv)
    rendered = render()
    if args.check:
        drift = [
            str(p.relative_to(REPO))
            for p, data in rendered.items()
            if not p.is_file() or p.read_bytes() != data
        ]
        if drift:
            print("explorer assets drifted: " + ", ".join(drift), file=sys.stderr)
            print("run: uv run python tools/generate_explorer.py", file=sys.stderr)
            return 1
        print("explorer assets match inventory")
        return 0
    OUT_DIR.mkdir(parents=True, exist_ok=True)
    for path, data in rendered.items():
        path.write_bytes(data)
    print(f"wrote {len(rendered)} files")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
