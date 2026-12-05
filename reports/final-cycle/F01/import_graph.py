"""Static import graph of the ``neutralino`` package (evidence for A-F01-03).

Reads the sources with ``ast`` (nothing is imported), records every
``neutralino.*`` import per module (module level and function level apart),
and reports cycles among module-level imports and which runtime modules
import development modules.

    python3 -I reports/final-cycle/F01/import_graph.py <src-dir> > graph.json
"""

from __future__ import annotations

import ast
import json
import sys
from pathlib import Path

DEV = ("neutralino.development", "neutralino.devtools", "neutralino.cli", "neutralino._managed",
       "neutralino._scaffold", "neutralino._catalog")  # fmt: skip


def _dev(name: str) -> bool:
    return any(name == p or name.startswith(p + ".") for p in DEV)


def module_name(src: Path, path: Path) -> str:
    rel = path.relative_to(src.parent).with_suffix("")
    parts = list(rel.parts)
    if parts[-1] == "__init__":
        parts.pop()
    return ".".join(parts)


def resolve(mod: str, is_pkg: bool, node: ast.ImportFrom) -> list[str]:
    if node.level == 0:
        base = node.module or ""
    else:
        pkg = mod.split(".") if is_pkg else mod.split(".")[:-1]
        pkg = pkg[: len(pkg) - (node.level - 1)]
        base = ".".join([*pkg, *([node.module] if node.module else [])])
    if node.module is None:  # from . import a, b
        return [f"{base}.{a.name}" for a in node.names]
    return [base]


def graph(src: Path) -> dict[str, dict[str, list[str]]]:
    out: dict[str, dict[str, list[str]]] = {}
    for path in sorted(src.rglob("*.py")):
        if "_data" in path.parts or "templates" in path.parts:
            continue
        mod = module_name(src, path)
        tree = ast.parse(path.read_text("utf-8"))
        top: set[str] = set()
        local: set[str] = set()
        for node in ast.walk(tree):
            names: list[str] = []
            if isinstance(node, ast.Import):
                names = [a.name for a in node.names]
            elif isinstance(node, ast.ImportFrom):
                names = resolve(mod, path.name == "__init__.py", node)
            names = [n for n in names if n.startswith("neutralino")]
            if not names:
                continue
            (top if node in tree.body else local).update(names)
        out[mod] = {"module_level": sorted(top), "function_level": sorted(local - top)}
    return out


def cycles(g: dict[str, dict[str, list[str]]]) -> list[list[str]]:
    edges = {m: [d for d in v["module_level"] if d in g and d != m] for m, v in g.items()}
    found: list[list[str]] = []
    state: dict[str, int] = {}
    stack: list[str] = []

    def visit(m: str) -> None:
        state[m] = 1
        stack.append(m)
        for d in edges[m]:
            if state.get(d) == 1:
                found.append([*stack[stack.index(d) :], d])
            elif d not in state:
                visit(d)
        stack.pop()
        state[m] = 2

    for m in sorted(edges):
        if m not in state:
            visit(m)
    return found


def main() -> None:
    src = Path(sys.argv[1])
    g = graph(src)
    runtime_to_dev = {
        m: [d for d in v["module_level"] + v["function_level"] if _dev(d)]
        for m, v in g.items()
        if not _dev(m)
    }
    print(
        json.dumps(
            {
                "modules": len(g),
                "module_level_cycles": cycles(g),
                "runtime_modules_importing_development": {
                    k: v for k, v in runtime_to_dev.items() if v
                },
                "graph": g,
            },
            indent=1,
        )
    )


if __name__ == "__main__":
    main()
