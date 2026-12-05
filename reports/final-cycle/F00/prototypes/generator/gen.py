"""F00-03 prototype: ApplicationSpec + design -> deterministic file plan -> native Python.

Not the production generator. It proves: one plan for a standard uv package
(flat layout), package-local metadata and assets (correct in an installed
wheel), generated readable Python validated against the SDK contracts and
compiled (never executed during generation), user-owned modules created once.

Usage: python gen.py DESIGN.json USER_FUNCTIONS.py ICON.png OUT_DIR [--sdk REQ]
Prints the plan (path, owner, sha256) as JSON; writes the files into OUT_DIR,
which must not exist (new-project mode; updates/conflicts are spec 04 work).
"""

from __future__ import annotations

import hashlib
import json
import keyword
import re
import sys
from dataclasses import dataclass
from pathlib import Path
from typing import Any

REPO = Path(__file__).resolve().parents[5]
CONTRACTS = {
    c["name"]: c
    for c in json.loads((REPO / "src/neutralino/_data/ui/contracts.json").read_text("utf-8"))[
        "components"
    ]
}


@dataclass(frozen=True)
class AppSpec:
    display_name: str
    dist_name: str
    package: str
    app_id: str
    version: str
    requires_python: str = ">=3.11"
    sdk_requirement: str = "neutralino-python>=0.3.0"

    def validate(self) -> list[str]:
        errs = []
        if not re.fullmatch(r"[a-z0-9]+(-[a-z0-9]+)*", self.dist_name):
            errs.append(f"dist_name {self.dist_name!r}: lowercase letters, digits, single hyphens")
        if not self.package.isidentifier() or keyword.iskeyword(self.package):
            errs.append(f"package {self.package!r} is not a Python identifier")
        if not re.fullmatch(r"\d+\.\d+\.\d+", self.version):
            errs.append(f"version {self.version!r} is not X.Y.Z")
        if not re.fullmatch(r"[A-Za-z][\w-]*(\.[A-Za-z][\w-]*)+", self.app_id):
            errs.append(f"app_id {self.app_id!r} is not a reverse-DNS id")
        return errs


@dataclass(frozen=True)
class Entry:
    path: str
    data: bytes
    owner: str  # generated | starter | user-copy

    @property
    def sha256(self) -> str:
        return hashlib.sha256(self.data).hexdigest()


# ------------------------------------------------------------------ emitter
def lit(v: Any) -> str:
    """JSON value -> Python literal source (no eval anywhere)."""
    if v is None or isinstance(v, bool):
        return repr(v)
    if isinstance(v, int | float):
        if isinstance(v, float) and (v != v or v in (float("inf"), float("-inf"))):
            raise ValueError("non-finite number")
        return repr(v)
    if isinstance(v, str):
        return repr(v)
    if isinstance(v, list):
        return "[" + ", ".join(lit(x) for x in v) + "]"
    if isinstance(v, dict):
        if not all(isinstance(k, str) for k in v):
            raise ValueError("dict keys must be strings")
        return "{" + ", ".join(f"{lit(k)}: {lit(x)}" for k, x in v.items()) + "}"
    raise TypeError(f"not a JSON value: {type(v).__name__}")


def ident(node_id: str, used: set[str]) -> str:
    base = re.sub(r"\W", "_", node_id).strip("_") or "node"
    if base[0].isdigit() or keyword.iskeyword(base):
        base = f"n_{base}"
    name, i = base, 2
    while name in used:
        name, i = f"{base}_{i}", i + 1
    used.add(name)
    return name


class Src:
    def __init__(self) -> None:
        self.lines: list[str] = []
        self.depth = 0

    def line(self, s: str = "") -> None:
        self.lines.append(("    " * self.depth + s) if s else "")

    def text(self) -> str:
        return "\n".join(self.lines).rstrip() + "\n"


def check_node(n: dict[str, Any], path: str, diags: list[str]) -> None:
    c = CONTRACTS.get(n["type"])
    if c is None:
        diags.append(f"{path}: unknown component {n['type']!r}")
        return
    names = {p["name"] for p in c["props"]}
    for k in n.get("props", {}):
        if k not in names:
            diags.append(f"{path}.props.{k}: {n['type']} has no prop {k!r}")
    if n.get("children") and not c["children"]:
        diags.append(f"{path}: {n['type']} takes no children")
    for i, ch in enumerate(n.get("children", [])):
        check_node(ch, f"{path}.children[{i}]", diags)


def emit_page(page: dict[str, Any], design: dict[str, Any], package: str) -> str:
    funcs = {f["id"]: f for f in design.get("functions", [])}
    binds = [b for b in design.get("bindings", []) if b["page"] == page["id"]]
    used: set[str] = set()
    names: dict[str, str] = {}
    s = Src()
    s.line(f'"""Page {page["route"]!s} ({page["id"]}): generated from design/project.json.')
    s.line("")
    s.line("Owned by the generator: edits here are detected and never overwritten silently.")
    s.line('Put logic in the functions package; it is yours."""')
    s.line("")
    s.line("from __future__ import annotations")
    s.line("")
    s.line("from neutralino import ui")
    imports = sorted(
        {(funcs[b["function"]]["module"], funcs[b["function"]]["callable"]) for b in binds}
    )
    for mod, fn in imports:
        if not mod.startswith(f"{package}.") or not all(x.isidentifier() for x in mod.split(".")):
            raise ValueError(f"function module {mod!r} is not inside package {package!r}")
        s.line(f"from {mod} import {fn}")
    s.line("")
    s.line("")
    s.line(f"def build_{ident(page['id'], set())}() -> None:")
    s.depth += 1
    s.line(f'"""Build page {page["route"]!s} into the current window."""')

    def node(n: dict[str, Any]) -> None:
        var = ident(n["id"], used)
        names[n["id"]] = var
        args = ", ".join(f"{k}={lit(v)}" for k, v in n.get("props", {}).items())
        call = f"ui.{n['type']}({args})"
        if n.get("children"):
            s.line(f"with {call} as {var}:")
            s.depth += 1
            for ch in n["children"]:
                node(ch)
            s.depth -= 1
        else:
            s.line(f"{var} = {call}")

    node(page["root"])
    for b in binds:
        f = funcs[b["function"]]
        params = {p["name"]: p for p in f["parameters"]}
        pos, kw = [], []
        for name, src in b["arguments"].items():
            if src["kind"] != "component":
                raise ValueError(
                    f"binding {b['id']}: source kind {src['kind']!r} not in this prototype"
                )
            expr = f"{names[src['node']]}.{src['property']}"
            (kw if params[name]["kind"] == "keyword_only" else pos).append(
                expr if params[name]["kind"] != "keyword_only" else f"{name}={expr}"
            )
        call = f"{f['callable']}({', '.join(pos + kw)})"
        handler = f"_{ident(b['id'], used)}"
        s.line("")
        s.line(f"def {handler}() -> None:")
        s.depth += 1
        trig = b["trigger"]
        s.line(f'"""Binding {b["id"]}: {trig["node"]}.{trig["event"]} -> {f["callable"]}."""')
        res = b.get("result")
        if res:
            s.line(f"{names[res['node']]}.{res['property']} = {call}")
        else:
            s.line(call)
        s.depth -= 1
        s.line("")
        s.line(f"{names[b['trigger']['node']]}.on({lit(b['trigger']['event'])}, {handler})")
    s.depth -= 1
    return s.text()


# -------------------------------------------------------------------- plan
def plan(
    spec: AppSpec, design: dict[str, Any], user_files: dict[str, bytes], icon: bytes
) -> list[Entry]:
    p = spec.package
    meta = {"id": spec.app_id, "name": spec.display_name, "version": spec.version}
    pages = design["pages"]
    files: list[Entry] = []

    def add(path: str, text: str | bytes, owner: str = "generated") -> None:
        files.append(Entry(path, text.encode("utf-8") if isinstance(text, str) else text, owner))

    add(
        "pyproject.toml",
        f"""[project]
name = {lit(spec.dist_name).replace("'", '"')}
version = "{spec.version}"
description = {lit(spec.display_name).replace("'", '"')}
readme = "README.md"
requires-python = "{spec.requires_python}"
dependencies = ["{spec.sdk_requirement}"]

[project.scripts]
{spec.dist_name} = "{p}.app:main"

[build-system]
requires = ["uv_build>=0.13,<0.14"]
build-backend = "uv_build"

[tool.uv.build-backend]
module-name = "{p}"
module-root = ""
""",
    )
    add(
        "app.toml",
        f"""# Desktop identity; version and Python range live in pyproject.toml.
[app]
id = "{spec.app_id}"
name = {lit(spec.display_name).replace("'", '"')}
entry = "app.py"
icon = "{p}/assets/icon.png"
""",
    )
    add(
        "app.py",
        f'"""Entry point of neutralino run/build; the app is {p}/app.py."""\n\n'
        f'from {p}.app import main\n\nif __name__ == "__main__":\n    main()\n',
    )
    add(f"{p}/__init__.py", '"""The application package."""\n')
    add(f"{p}/__main__.py", f"from {p}.app import main\n\nmain()\n")
    # Package-local runtime metadata, materialized from pyproject.toml + app.toml.
    add(f"{p}/_app_metadata.json", json.dumps(meta, indent=1, sort_keys=True) + "\n")
    add(f"{p}/assets/icon.png", icon)
    page_imports = "\n".join(f"from .ui.{pg['id']} import build_{pg['id']}" for pg in pages)
    page_regs = "\n".join(f"app.page({lit(pg['route'])})(build_{pg['id']})" for pg in pages)
    add(
        f"{p}/app.py",
        f'''"""Application factory and main(); console script, python -m and app.py call main()."""

from __future__ import annotations

import json
from importlib import resources

from neutralino import ui

{page_imports}

_PKG = resources.files(__package__)
META = json.loads(_PKG.joinpath("_app_metadata.json").read_text("utf-8"))


def create_app() -> ui.Application:
    with resources.as_file(_PKG.joinpath("assets", "icon.png")) as icon:
        app = ui.Application(
            title=META["name"],
            app_id=META["id"],
            icon=icon,
            width=900,
            height=640,
            profile="restricted",
        )
{_indent(page_regs, 4)}
    return app


def main() -> None:
    create_app().run()


if __name__ == "__main__":
    main()
''',
    )
    add(f"{p}/ui/__init__.py", '"""Generated pages."""\n')
    for pg in pages:
        add(f"{p}/ui/{pg['id']}.py", emit_page(pg, design, p))
    add(
        f"{p}/functions/__init__.py",
        '"""Your functions: never overwritten by the generator."""\n',
        "starter",
    )
    for rel, data in sorted(user_files.items()):
        add(f"{p}/functions/{rel}", data, "starter")
    d = dict(design)
    add("design/project.json", json.dumps(d, indent=1, sort_keys=True) + "\n")
    add(".gitignore", ".venv/\n__pycache__/\ndist/\nbuild/\n.neutralino/\n")
    add(
        "README.md",
        f"# {spec.display_name}\n\n`uv run {spec.dist_name}` or `uv run python app.py`.\n",
    )
    files.sort(key=lambda e: e.path)
    return files


def _indent(text: str, n: int) -> str:
    return "\n".join((" " * n + ln) if ln else ln for ln in text.splitlines())


def main(argv: list[str]) -> int:
    design_p, user_p, icon_p, out_p = map(Path, argv[1:5])
    spec = AppSpec("Demo App", "demo-app", "demo_app", "org.example.demoapp", "0.1.0")
    design = json.loads(design_p.read_text("utf-8"))
    diags = spec.validate()
    for pg in design["pages"]:
        check_node(pg["root"], f"pages[{pg['id']}].root", diags)
    if diags:
        print(json.dumps({"ok": False, "diagnostics": diags}, indent=1))
        return 2
    entries = plan(spec, design, {"reports.py": user_p.read_bytes()}, icon_p.read_bytes())
    for e in entries:  # generated Python must compile; it is never executed here
        if e.path.endswith(".py"):
            compile(e.data, e.path, "exec", dont_inherit=True)
    if out_p.exists():
        print(json.dumps({"ok": False, "diagnostics": [f"{out_p} exists"]}))
        return 2
    for e in entries:
        dest = out_p / e.path
        dest.parent.mkdir(parents=True, exist_ok=True)
        dest.write_bytes(e.data)
    print(
        json.dumps(
            {
                "ok": True,
                "plan": [{"path": e.path, "owner": e.owner, "sha256": e.sha256} for e in entries],
            },
            indent=1,
        )
    )
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv))
