"""Generate the Explorer catalogue from the coverage rows and the UI contracts.

Inputs (never edited here):
  contracts/ui/showcase-coverage.json   the 449 rows (status, API, tests, evidence)
  contracts/ui/blocks.json              block name, purpose and the variant of each row
  src/neutralino/_data/ui/contracts.json props/events/slots/examples per component
  contracts/ui/upstream-exports.json    the Mantine package exporting each renderer component
  contracts/api-inventory.json          neutralino.js export and arguments of each native call
  examples/**                           example files the rows reference

Outputs (committed, never edited by hand):
  src/neutralino/_data/explorer/catalogue.json
  src/neutralino/_data/explorer/sources/<path below examples/>

Statuses are copied as they are. An example a row names that does not exist
is listed as missing (and nothing is copied for it). Paths in the output are
relative; nothing points into the development checkout.

Run:  uv run python tools/generate_catalogue.py          (write)
      uv run python tools/generate_catalogue.py --check  (exit 1 if output differs)
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path
from typing import Any

REPO = Path(__file__).resolve().parents[1]
COVERAGE = REPO / "contracts" / "ui" / "showcase-coverage.json"
BLOCKS = REPO / "contracts" / "ui" / "blocks.json"
ADDED_BLOCKS = REPO / "contracts" / "ui" / "blocks-added.json"  # after the P01 freeze
CONTRACTS = REPO / "src" / "neutralino" / "_data" / "ui" / "contracts.json"
UPSTREAM = REPO / "contracts" / "ui" / "upstream-exports.json"
INVENTORY = REPO / "contracts" / "api-inventory.json"
# Python namespaces whose native calls have another name in the inventory
PY_ALIASES = {"resources_api": "resources", "windows": "window"}
EXAMPLES = REPO / "examples"
OUT = REPO / "src" / "neutralino" / "_data" / "explorer"

GROUP_TITLES = {
    "core": "Core components",
    "extensions": "Extensions",
    "hooks": "Hooks",
    "ui": "Application blocks",
    "native": "Native API",
    "patterns": "Patterns",
    "workspace": "Workspace applications",
    "additions": "Additions",
}
ADDITIONS = "additions"  # components and blocks that no catalogue row names
ROW_KEYS = (
    "id",
    "title",
    "group",
    "subcategory",
    "classification",
    "disposition",
    "implementation_phase",
    "public_api",
    "tests",
    "evidence",
)
SKIP_PARTS = {"__pycache__", "node_modules", ".venv", "dist", "build"}
MAX_FILE = 512 * 1024
MAX_RELATED = 8


def _example_path(row: dict[str, Any]) -> str | None:
    ex = row.get("example")
    if isinstance(ex, dict):
        ex = ex.get("path")  # pyright: ignore[reportUnknownMemberType]
    if isinstance(ex, str) and ex:
        return ex
    for ref in [*row.get("public_api", []), *row.get("targets", [])]:
        if isinstance(ref, str) and ref.startswith("examples/"):
            return ref
    return None


def _is_runnable(text: str) -> bool:
    return 'if __name__ == "__main__":' in text


def _example_files(path: str) -> tuple[list[Path], Path | None]:
    """(files to copy, main script) for an ``examples/...`` path; ([], None) if missing."""
    src = REPO / path
    if not src.resolve().is_relative_to(EXAMPLES.resolve()):
        raise SystemExit(f"example path outside examples/: {path}")
    if path.endswith("/") or src.is_dir():
        if not src.is_dir():
            return [], None
        files = sorted(
            (
                p
                for p in src.rglob("*")
                if p.is_file()
                and not SKIP_PARTS & set(p.relative_to(src).parts)
                and p.suffix != ".pyc"
            ),
            key=lambda p: p.parts,  # WindowsPath sorts case-insensitively
        )
        main = src / "app.py"
        return files, main if main.is_file() else None
    if not src.is_file():
        return [], None
    # the script plus same-named companions it loads (e.g. x.py + x.mjs)
    files = sorted(
        (p for p in src.parent.iterdir() if p.is_file() and p.stem == src.stem),
        key=lambda p: p.parts,
    )
    return files, src if src.suffix == ".py" else None


def _rel(p: Path) -> str:
    return "sources/" + p.relative_to(EXAMPLES).as_posix()


def _component(c: dict[str, Any]) -> dict[str, Any]:
    props: list[dict[str, Any]] = []
    for p in c.get("props", []):
        d: dict[str, Any] = {"name": p["name"], "kind": p.get("kind", "")}
        if p.get("wire", p["name"]) != p["name"]:
            d["wire"] = p["wire"]  # the renderer's (React) prop name
        if p.get("values"):
            d["values"] = list(p["values"])
        if p.get("nullable"):
            d["nullable"] = True
        if p.get("doc"):
            d["doc"] = p["doc"]
        props.append(d)
    return {
        "name": c["name"],
        "family": c.get("family", ""),
        "description": c.get("description", ""),
        "children": bool(c.get("children")),
        "props": props,
        "events": [
            {"name": e["name"], **({"doc": e["doc"]} if e.get("doc") else {})}
            for e in c.get("events", [])
        ],
        "slots": [s["name"] for s in c.get("slots", [])],
        "examples": list(c.get("examples", [])),
    }


def _renderers(contracts: list[dict[str, Any]]) -> dict[str, dict[str, Any] | None]:
    """Per component: the Mantine component the renderer draws, its package, the
    prop rendered as its text child and its icon props (wire names); None when
    the renderer draws it with its own adapter (no single Mantine export)."""
    packages: dict[str, str] = {}
    for e in json.loads(UPSTREAM.read_text("utf-8"))["exports"]:
        packages.setdefault(e["name"], e["package"])
    out: dict[str, dict[str, Any] | None] = {}
    for c in contracts:
        r = c.get("renderer") or {}
        comp = r.get("component")
        if not comp or comp not in packages:
            out[c["name"]] = None
            continue
        d: dict[str, Any] = {"component": comp, "package": packages[comp]}
        if r.get("text"):
            d["text"] = r["text"]
        icons = [p.get("wire", p["name"]) for p in c.get("props", []) if p.get("kind") == "icon"]
        if icons:
            d["icons"] = icons
        out[c["name"]] = d
    return out


def _native_calls(public_api: list[str], inventory: dict[str, dict[str, Any]]) -> dict[str, Any]:
    """neutralino.js equivalents of a native row's Python calls (from the inventory)."""
    calls: list[dict[str, Any]] = []
    events: list[str] = []
    for a in public_api:
        if a.startswith("event:"):
            events.append(a.removeprefix("event:"))
            continue
        if not a.startswith("app."):
            continue
        ns, _, name = a.removeprefix("app.").removeprefix("native.").partition(".")
        e = inventory.get(f"{PY_ALIASES.get(ns, ns)}.{name}")
        if e is None:
            raise SystemExit(f"{a}: not in contracts/api-inventory.json")
        calls.append(
            {
                "python": a,
                "client": e["client_export"],
                "positional": [x["name"] for x in e["args"] if x["positional"]],
                "options": [x["name"] for x in e["args"] if not x["positional"]],
                "routes": list(e["wire_methods"]),
            }
        )
    return {"calls": calls, "events": events}


def _related(rows: list[dict[str, Any]]) -> dict[str, list[str]]:
    by_api: dict[str, list[str]] = {}
    by_sub: dict[tuple[str, str | None], list[str]] = {}
    for r in rows:
        for a in r["public_api"]:
            by_api.setdefault(a, []).append(r["id"])
        by_sub.setdefault((r["group"], r["subcategory"]), []).append(r["id"])
    out: dict[str, list[str]] = {}
    for r in rows:
        seen: list[str] = []
        for a in r["public_api"]:
            seen += by_api[a]
        if r["subcategory"] is not None:
            seen += by_sub[(r["group"], r["subcategory"])]
        out[r["id"]] = list(dict.fromkeys(i for i in seen if i != r["id"]))[:MAX_RELATED]
    return out


def _kebab(name: str) -> str:
    return "".join(f"-{c.lower()}" if c.isupper() else c for c in name).lstrip("-")


def _addition(kind: str, name: str, api: str, phase: str, purpose: str) -> dict[str, Any]:
    return {
        "id": f"{ADDITIONS}.{kind}.{_kebab(name)}",
        "title": name,
        "group": ADDITIONS,
        "subcategory": kind,
        "classification": "python-component" if kind == "components" else "block",
        "disposition": "implemented",
        "implementation_phase": phase,
        "public_api": [api],
        "tests": [],
        "evidence": [],
        "components": [name] if kind == "components" else [],
        "block": {"name": name, "variant": None} if kind == "blocks" else None,
        "example": None,
        "limitations": [purpose] if purpose else [],
        "related": [],
    }


def _additions(contracts: list[dict[str, Any]], used: set[str]) -> list[dict[str, Any]]:
    """Entries for what no catalogue row names: contracts (seed-only components,
    later additions such as Terminal) and blocks without a row (frozen ones and
    those in blocks-added.json). The rows stay exactly the frozen catalogue."""
    seed_only: dict[str, str] = json.loads(COVERAGE.read_text("utf-8"))["frozen"]["seed_only"]
    out = [
        _addition("components", c["name"], f"ui.{c['name']}", seed_only.get(c["name"], ""), "")
        for c in sorted(contracts, key=lambda c: c["name"])
        if c["name"] not in used
    ]
    blocks: dict[str, dict[str, Any]] = {
        n: b for n, b in json.loads(BLOCKS.read_text("utf-8"))["blocks"].items() if not b["rows"]
    }
    for n, b in json.loads(ADDED_BLOCKS.read_text("utf-8"))["blocks"].items():
        if n in blocks:
            raise SystemExit(f"blocks-added.json: {n} is already in blocks.json")
        blocks[n] = b
    for n in sorted(blocks):
        b = blocks[n]
        out.append(
            _addition("blocks", n, b["name"], b.get("phase", seed_only.get(n, "")), b["purpose"])
        )
    return out


def build() -> tuple[dict[str, Any], dict[str, bytes]]:
    """The catalogue and the source files (relative path -> bytes)."""
    rows: list[dict[str, Any]] = json.loads(COVERAGE.read_text("utf-8"))["entries"]
    contracts: list[dict[str, Any]] = json.loads(CONTRACTS.read_text("utf-8"))["components"]
    block_rows: dict[str, dict[str, str]] = {}
    for name, b in json.loads(BLOCKS.read_text("utf-8"))["blocks"].items():
        for rid, variant in zip(b["rows"], b["variants"], strict=True):
            block_rows[rid] = {"name": name, "variant": variant, "purpose": b["purpose"]}
    by_name = {c["name"]: c for c in contracts}
    by_source: dict[str, list[str]] = {}
    for c in contracts:
        for rid in c.get("sources", []):
            by_source.setdefault(rid, []).append(c["name"])

    inventory = {
        f"{e['python']['namespace']}.{e['python']['name']}": e
        for e in json.loads(INVENTORY.read_text("utf-8"))["entries"]
        if (e.get("python") or {}).get("name")
    }
    ids = [r["id"] for r in rows]
    if len(ids) != len(set(ids)):
        raise SystemExit("duplicate row ids in showcase-coverage.json")
    related = _related(rows)
    files: dict[str, bytes] = {}
    entries: list[dict[str, Any]] = []
    used: set[str] = set()
    for r in rows:
        e: dict[str, Any] = {k: r.get(k) for k in ROW_KEYS}
        named = [
            a.removeprefix("ui.")
            for a in r["public_api"]
            if a.startswith("ui.") and a.removeprefix("ui.") in by_name
        ]
        e["components"] = list(dict.fromkeys([*named, *by_source.get(r["id"], [])]))
        used.update(e["components"])
        block = block_rows.get(r["id"])
        if block is None:
            api_blocks = [a for a in r["public_api"] if a.startswith("ui.blocks.")]
            if api_blocks:
                block = {"name": api_blocks[0].removeprefix("ui.blocks."), "variant": None}
        e["block"] = block
        path = _example_path(r)
        if path is None:
            e["example"] = None
        else:
            copied, main = _example_files(path)
            for p in copied:
                if p.stat().st_size > MAX_FILE:
                    raise SystemExit(f"{p.relative_to(REPO)}: larger than {MAX_FILE} bytes")
                files[_rel(p)] = p.read_bytes()
            main_text = main.read_text("utf-8") if main is not None else ""
            e["example"] = {
                "path": path,
                "missing": not copied,
                "source": _rel(main) if main is not None else None,
                "files": [_rel(p) for p in copied],
                "runnable": main is not None and _is_runnable(main_text),
            }
        e["limitations"] = [
            t
            for t in (r.get("exclusion_reason"), r.get("freeze_notes"))
            if isinstance(t, str) and t
        ]
        e["related"] = related[r["id"]]
        if r["classification"] == "native-example":
            e["native"] = _native_calls(r["public_api"], inventory)
        entries.append(e)

    added = _additions(contracts, used)
    used.update(n for e in added for n in e["components"])
    entries += added
    groups: list[dict[str, Any]] = []
    for g in dict.fromkeys(e["group"] for e in entries):
        groups.append(
            {
                "id": g,
                "title": GROUP_TITLES.get(g, g.capitalize()),
                "count": sum(1 for e in entries if e["group"] == g),
            }
        )
    catalogue = {
        "generated_by": "tools/generate_catalogue.py",
        "schema_version": 1,
        "count": len(entries),
        "groups": groups,
        "entries": entries,
        "components": {n: _component(by_name[n]) for n in sorted(used)},
        "renderers": _renderers(contracts),
    }
    return catalogue, files


def render(catalogue: dict[str, Any]) -> bytes:
    return (json.dumps(catalogue, indent=1, sort_keys=True, ensure_ascii=False) + "\n").encode()


def _existing_sources(out: Path) -> dict[str, bytes]:
    root = out / "sources"
    if not root.is_dir():
        return {}
    return {
        "sources/" + p.relative_to(root).as_posix(): p.read_bytes()
        for p in sorted(root.rglob("*"))
        if p.is_file() and "__pycache__" not in p.parts
    }


def drift(out: Path = OUT) -> list[str]:
    """Paths (relative to ``out``) whose content differs from a fresh build."""
    catalogue, files = build()
    problems: list[str] = []
    cat = out / "catalogue.json"
    if not cat.is_file() or cat.read_bytes() != render(catalogue):
        problems.append("catalogue.json")
    have = _existing_sources(out)
    for rel in sorted(set(have) | set(files)):
        if have.get(rel) != files.get(rel):
            problems.append(rel)
    return problems


def write(out: Path = OUT) -> None:
    catalogue, files = build()
    out.mkdir(parents=True, exist_ok=True)
    (out / "catalogue.json").write_bytes(render(catalogue))
    for rel in _existing_sources(out):
        if rel not in files:
            (out / rel).unlink()
    for rel, data in files.items():
        dest = out / rel
        dest.parent.mkdir(parents=True, exist_ok=True)
        if not dest.is_file() or dest.read_bytes() != data:
            dest.write_bytes(data)
    root = out / "sources"
    for d in sorted((p for p in root.rglob("*") if p.is_dir()), reverse=True):
        if not any(d.iterdir()):
            d.rmdir()


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="Generate the Explorer catalogue.")
    ap.add_argument("--check", action="store_true", help="exit 1 if the output is stale")
    a = ap.parse_args(argv)
    if a.check:
        bad = drift()
        if bad:
            print(
                "Explorer catalogue is stale; run: uv run python tools/generate_catalogue.py\n"
                + "\n".join(f"  {p}" for p in bad[:50]),
                file=sys.stderr,
            )
            return 1
        print("Explorer catalogue up to date")
        return 0
    write()
    print(f"wrote {OUT.relative_to(REPO)}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
