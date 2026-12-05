"""F00-01 baseline inventory: writes reports/final-cycle/F00/inventory.json.

Run from the repository root: uv run python reports/final-cycle/F00/prototypes/inventory.py
Read-only except for the output file.
"""

from __future__ import annotations

import collections
import hashlib
import json
import platform
import subprocess
import sys
import tomllib
from pathlib import Path

ROOT = Path.cwd()
OUT = ROOT / "reports/final-cycle/F00/inventory.json"


def run(*argv: str) -> str:
    return subprocess.run(argv, capture_output=True, text=True, check=False).stdout.strip()


def sha(p: Path) -> str:
    return hashlib.sha256(p.read_bytes()).hexdigest()


contracts = json.loads((ROOT / "src/neutralino/_data/ui/contracts.json").read_text("utf-8"))
comps = contracts["components"]
kinds: collections.Counter[str] = collections.Counter()
for c in comps:
    for p in c.get("props") or []:
        kinds[p.get("kind", "?")] += 1
with_slots = [c["name"] for c in comps if c.get("slots")]
categories = collections.Counter(c.get("family", "?") for c in comps)

lock = tomllib.loads((ROOT / "uv.lock").read_text("utf-8"))
py_pkgs = {p["name"]: p.get("version") for p in lock["package"]}
pkg = json.loads((ROOT / "package.json").read_text("utf-8"))
pyproject = tomllib.loads((ROOT / "pyproject.toml").read_text("utf-8"))

from neutralino import cli  # noqa: E402

parser = cli.build_parser() if hasattr(cli, "build_parser") else None
commands: dict[str, list[str]] = {}
if parser is not None:
    for act in parser._subparsers._group_actions:  # type: ignore[union-attr]
        for name, sub in act.choices.items():
            opts = sorted({o for a in sub._actions for o in a.option_strings})
            commands[name] = opts

skills = sorted(p.name for p in (ROOT / "skills").iterdir() if p.is_dir())
examples = sorted(p.name for p in (ROOT / "examples").iterdir() if p.is_dir())
native = (
    json.loads((ROOT / "contracts/api-inventory.json").read_text("utf-8"))
    if (ROOT / "contracts/api-inventory.json").exists()
    else None
)

data = {
    "git": {
        "head": run("git", "rev-parse", "HEAD"),
        "describe": run("git", "describe", "--tags", "--always"),
        "status_porcelain": run("git", "status", "--porcelain").splitlines(),
    },
    "version": pyproject["project"]["version"],
    "requires_python": pyproject["project"]["requires-python"],
    "runtime_dependencies": pyproject["project"]["dependencies"],
    "host": {
        "python": sys.version.split()[0],
        "platform": platform.platform(),
        "uv": run("uv", "--version"),
        "node": run("node", "--version"),
        "npm": run("npm", "--version"),
    },
    "upstream_lock": json.loads(
        (ROOT / "src/neutralino/_data/upstream-lock.json").read_text("utf-8")
    ),
    "ui_contracts": {
        "sha256": sha(ROOT / "src/neutralino/_data/ui/contracts.json"),
        "count": len(comps),
        "with_slots": len(with_slots),
        "prop_kinds": dict(sorted(kinds.items())),
        "distinct_prop_kinds": len(kinds),
        "categories": dict(sorted(categories.items())),
        "names": sorted(c["name"] for c in comps),
        "terminal_stream_log_names": sorted(
            c["name"]
            for c in comps
            if any(
                k in c["name"].lower() for k in ("terminal", "stream", "log", "markdown", "output")
            )
        ),
    },
    "skills": skills,
    "examples": examples,
    "cli_commands": commands,
    "native_inventory_entries": (
        len(native)
        if isinstance(native, list)
        else len(native.get("entries", []))
        if native
        else None
    ),
    "python_lock_packages": dict(sorted(py_pkgs.items())),
    "npm_dependencies": pkg["dependencies"],
    "npm_dev_dependencies": pkg["devDependencies"],
    "renderer_manifest_build": json.loads(
        (ROOT / "src/neutralino/_data/renderer/manifest.json").read_text("utf-8")
    ).get("build"),
    "absent_dependencies": [
        n for n in ("httpx", "httpx-sse", "mcp", "pywinpty") if n not in py_pkgs
    ]
    + [n for n in ("@xterm/xterm",) if n not in pkg["dependencies"]],
}
OUT.write_text(json.dumps(data, indent=1, sort_keys=False) + "\n", "utf-8")
print(
    f"wrote {OUT.relative_to(ROOT)}: {len(comps)} contracts, {len(kinds)} prop kinds, "
    f"{len(with_slots)} with slots, {len(skills)} skills, {len(commands)} commands"
)
