"""Generate the packaged offline docs, skills and examples, and check them (P08).

Canonical sources -> package data (``src/neutralino/_data``):

* ``docs/*.md``                -> ``docs/`` (copied)
* UI contracts, API inventory  -> ``docs/reference/{components,native}.md`` and
  ``docs/manifests/{components,native,examples}.json`` + ``schema.json``
* ``final-cycle/contracts/{commands,design}.schema.json`` -> ``docs/contracts/`` (copied)
* everything above             -> ``docs/llms.txt`` (index) and ``docs/llms-full.txt``
* ``skills/``                  -> ``skills/`` (copied identical)
* ``examples/<name>/`` listed in ``examples/packaged.txt`` -> ``examples/<name>/``

Checks (always run; ``--check`` also fails on drift):

* skills: ``SKILL.md`` frontmatter ``name`` equals the directory, ``description``
  present (at most 1024 characters); every relative link stays inside the skill;
* docs: every relative link resolves inside the docs tree;
* API: inline code ``ui.X`` / ``neutralino.X.y`` names something that exists;
  Python code blocks: ``neutralino`` imports exist, and calls of a ``neutralino``
  callable bind to its signature (no invented keyword); ``neutralino ...``
  command lines in shell blocks parse with the real CLI parser.

Usage: uv run python tools/generate_docs.py [--check]
"""

from __future__ import annotations

import argparse
import ast
import contextlib
import importlib
import inspect
import io
import json
import re
import shlex
import subprocess
import sys
from pathlib import Path
from typing import Any

REPO = Path(__file__).resolve().parents[1]
DATA = REPO / "src" / "neutralino" / "_data"
DOCS, SKILLS, EXAMPLES = REPO / "docs", REPO / "skills", REPO / "examples"
CONTRACTS = REPO / "final-cycle" / "contracts"
SKIP = {"__pycache__", "node_modules", ".venv", "dist", "build"}
NAME_RE = re.compile(r"^[a-z0-9]+(-[a-z0-9]+)*$")
LINK_RE = re.compile(r"\]\(([^)\s]+)\)")
CODE_RE = re.compile(r"`((?:ui|neutralino)\.[A-Za-z_][\w.]*)(?:\(\))?`")
FENCE_RE = re.compile(r"^```(\w*)\n(.*?)^```", re.M | re.S)


# ------------------------------------------------------------------ checks
def _neutralino() -> Any:
    sys.path.insert(0, str(REPO / "src"))
    return importlib.import_module("neutralino")


def _resolve(dotted: str) -> tuple[Any, str | None]:
    """(object, None) or (None, reason) for ``ui.X.y`` / ``neutralino.a.b``."""
    nl = _neutralino()
    parts = dotted.split(".")
    if parts[0] == "ui":
        obj: Any = importlib.import_module("neutralino.ui")
    else:
        obj = nl
    path = parts[0]
    for i, p in enumerate(parts[1:], 1):
        nxt = getattr(obj, p, None)
        if nxt is None and inspect.ismodule(obj):
            with contextlib.suppress(ImportError):
                nxt = importlib.import_module(f"{obj.__name__}.{p}")
        if nxt is None:
            last = i == len(parts) - 1
            # a component's declared prop or event handler (`ui.Button.label`)
            if last and inspect.isclass(obj) and _accepts(obj, p):
                return obj, None
            return None, f"{path}.{p} does not exist"
        obj, path = nxt, f"{path}.{p}"
    return obj, None


def _accepts(cls: type, name: str) -> bool:
    try:
        return name in inspect.signature(cls).parameters
    except (TypeError, ValueError):
        return False


FILE_SUFFIXES = {"js", "mjs", "json", "py", "toml", "md", "txt"}  # `neutralino.js` is a file


def check_inline(text: str) -> list[str]:
    names = {m for m in CODE_RE.findall(text) if m.rsplit(".", 1)[-1] not in FILE_SUFFIXES}
    return [f"`{m}`: {why}" for m in sorted(names) if (why := _resolve(m)[1])]


def _dotted(node: ast.expr) -> str | None:
    parts: list[str] = []
    while isinstance(node, ast.Attribute):
        parts.append(node.attr)
        node = node.value
    if isinstance(node, ast.Name):
        return ".".join([node.id, *reversed(parts)])
    return None


def check_python(code: str) -> list[str]:
    """Imports from neutralino exist; neutralino calls bind to their signature."""
    try:
        tree = compile(code, "<doc>", "exec", ast.PyCF_ONLY_AST | ast.PyCF_ALLOW_TOP_LEVEL_AWAIT)
    except SyntaxError as e:
        return [f"syntax error: {e.msg} (line {e.lineno})"]
    names: dict[str, str] = {}  # local name -> dotted neutralino path
    problems: list[str] = []
    for node in ast.walk(tree):
        if isinstance(node, ast.ImportFrom) and (node.module or "").split(".")[0] == "neutralino":
            base = "ui" if node.module == "neutralino.ui" else str(node.module)
            for a in node.names:
                dotted = f"{base}.{a.name}"
                if (why := _resolve(dotted)[1]) is not None:
                    problems.append(f"import {node.module}.{a.name}: {why}")
                else:
                    names[a.asname or a.name] = dotted
        elif isinstance(node, ast.Import):
            for a in node.names:
                if a.name.split(".")[0] == "neutralino":
                    if (why := _resolve(a.name)[1]) is not None:
                        problems.append(f"import {a.name}: {why}")
                    names[(a.asname or a.name).split(".")[0]] = a.name if a.asname else "neutralino"
    names.setdefault("ui", "ui")
    for node in ast.walk(tree):
        if not isinstance(node, ast.Call):
            continue
        dotted = _dotted(node.func)
        if not dotted or dotted.split(".")[0] not in names:
            continue
        head, _, rest = dotted.partition(".")
        target = names[head] + (f".{rest}" if rest else "")
        obj, why = _resolve(target)
        if why is not None:
            problems.append(f"{dotted}(...): {why}")
            continue
        if not callable(obj) or any(isinstance(a, ast.Starred) for a in node.args):
            continue
        if any(k.arg is None for k in node.keywords):
            continue
        try:
            sig = inspect.signature(obj)
        except (TypeError, ValueError):
            continue
        try:
            sig.bind(*node.args, **{k.arg: None for k in node.keywords if k.arg})
        except TypeError as e:
            problems.append(f"{dotted}(...): {e}")
    return problems


def check_cli(line: str) -> list[str]:
    sys.path.insert(0, str(REPO / "src"))
    from neutralino import cli

    argv = shlex.split(line, comments=True)[1:]
    if not argv:
        return []
    err = io.StringIO()
    try:
        with contextlib.redirect_stderr(err), contextlib.redirect_stdout(io.StringIO()):
            cli.build_parser().parse_args(argv)
    except SystemExit as e:
        if e.code not in (0, None):
            msg = err.getvalue().strip().splitlines()
            return [f"`{line}`: {msg[-1] if msg else 'rejected by the CLI parser'}"]
    return []


def check_markdown(path: Path, root: Path) -> list[str]:
    """Links resolve inside ``root``; API names and code blocks are real."""
    text = path.read_text("utf-8")
    problems: list[str] = []
    for target in LINK_RE.findall(text):
        if re.match(r"^[a-z]+:", target) or target.startswith("#"):
            continue
        dest = (path.parent / target.split("#", 1)[0]).resolve()
        if not dest.is_relative_to(root.resolve()):
            problems.append(f"link {target}: leaves {root.name}/")
        elif not dest.exists():
            problems.append(f"link {target}: missing")
    problems += check_inline(text)
    for lang, body in FENCE_RE.findall(text):
        if lang == "python":
            problems += check_python(body)
        elif lang in ("bash", "sh", "shell", "console"):
            for raw in body.splitlines():
                ln = raw.strip().removeprefix("$ ").strip()
                if ln.startswith("neutralino "):
                    problems += check_cli(ln)
    rel = path.relative_to(REPO) if path.is_relative_to(REPO) else path
    return [f"{rel}: {p}" for p in problems]


def frontmatter(path: Path) -> dict[str, str]:
    text = path.read_text("utf-8")
    if not text.startswith("---\n") or "\n---" not in text[4:]:
        return {}
    out: dict[str, str] = {}
    for ln in text[4 : text.index("\n---", 4)].splitlines():
        key, sep, value = ln.partition(":")
        if sep:
            out[key.strip()] = value.strip().strip("\"'")
    return out


def check_skill(skill: Path) -> list[str]:
    md = skill / "SKILL.md"
    if not md.is_file():
        return [f"{skill.name}: no SKILL.md"]
    meta = frontmatter(md)
    problems: list[str] = []
    if meta.get("name") != skill.name or not NAME_RE.fullmatch(skill.name):
        problems.append(f"{skill.name}: frontmatter name must equal the directory name")
    if not meta.get("description") or len(meta["description"]) > 1024:
        problems.append(f"{skill.name}: description missing or longer than 1024 characters")
    for p in sorted(skill.rglob("*.md")):
        problems += check_markdown(p, skill)
    return problems


# --------------------------------------------------------------- generation
def _git_visible(src: Path) -> set[str] | None:
    """Files below ``src`` git does not ignore (tracked or new), or None outside a
    git checkout. Build output an example ignores (``frontend/src/bridge``) is
    regenerated by its own build and must not be packaged."""
    try:
        r = subprocess.run(
            ["git", "-C", str(src), "ls-files", "-z", "--cached", "--others", "--exclude-standard"],
            capture_output=True,
            check=True,
            timeout=60,
        )
    except (OSError, subprocess.SubprocessError):
        return None
    return {p for p in r.stdout.decode().split("\0") if p}


def _gitignored(src: Path, rel: str) -> bool:
    """Outside a git checkout (a source archive): apply the ``.gitignore`` files in
    ``src`` and its subfolders (plain patterns, ``dir/``, anchored ``a/b``; no ``!``)."""
    import fnmatch

    parts = rel.split("/")
    for i in range(len(parts)):
        base = src.joinpath(*parts[:i])
        gi = base / ".gitignore"
        if not gi.is_file():
            continue
        sub = parts[i:]
        for raw in gi.read_text(encoding="utf-8").splitlines():
            pat = raw.strip()
            if not pat or pat.startswith(("#", "!")):
                continue
            pat = pat.rstrip("/")  # a dir pattern also matches the files below it
            anchored = "/" in pat
            pat = pat.lstrip("/")
            for j in range(1, len(sub) + 1):
                if anchored:
                    if fnmatch.fnmatchcase("/".join(sub[:j]), pat):
                        return True
                elif fnmatch.fnmatchcase(sub[j - 1], pat):
                    return True
    return False


def _tree(src: Path) -> dict[str, bytes]:
    visible = _git_visible(src)
    out: dict[str, bytes] = {}
    for p in sorted(src.rglob("*")):
        rel = p.relative_to(src).as_posix()
        if not p.is_file() or SKIP & set(p.relative_to(src).parts) or p.suffix == ".pyc":
            continue
        if visible is None:
            if not _gitignored(src, rel):
                out[rel] = p.read_bytes()
        elif rel in visible:
            out[rel] = p.read_bytes()
    return out


def _json(o: Any) -> bytes:
    return (json.dumps(o, indent=1, ensure_ascii=False, sort_keys=True) + "\n").encode()


def packaged_examples(listing: Path | None = None) -> list[tuple[str, str]]:
    """(installed name, source path below examples/) per line of examples/packaged.txt:
    ``<path>`` (name = path) or ``<path> <name>`` (``workspace/settings settings``)."""
    listing = listing or EXAMPLES / "packaged.txt"
    if not listing.is_file():
        return []
    out: list[tuple[str, str]] = []
    for raw in listing.read_text(encoding="utf-8").splitlines():
        words = raw.split("#", 1)[0].split()
        if not words:
            continue
        src, name = words[0], words[-1]
        root = (listing.parent / src).resolve()
        if (
            len(words) > 2
            or not NAME_RE.fullmatch(name.replace("_", "-"))
            or not root.is_relative_to(listing.parent.resolve())
            or not (root / "README.md").is_file()
        ):
            raise SystemExit(
                f"examples/packaged.txt: {raw.strip()!r} is not an example with a README.md"
            )
        if name in {n for n, _ in out}:
            raise SystemExit(f"examples/packaged.txt: {name!r} listed twice")
        out.append((name, src))
    return out


def _first_line(text: str) -> str:
    for ln in text.splitlines():
        ln = ln.strip().lstrip("#").strip()
        if ln:
            return ln
    return ""


def manifests() -> dict[str, Any]:
    comps = json.loads((DATA / "ui" / "contracts.json").read_text("utf-8"))["components"]
    inv = json.loads((REPO / "contracts" / "api-inventory.json").read_text("utf-8"))
    components = [
        {
            "name": c["name"],
            "family": c["family"],
            "description": c["description"],
            "since": c["since"],
            "props": [
                {k: p[k] for k in ("name", "kind", "nullable", "values") if k in p}
                for p in c["props"]
            ],
            "events": [e["name"] for e in c["events"]],
            "slots": [s["name"] for s in c["slots"]],
            "children": bool(c.get("children")),
        }
        for c in sorted(comps, key=lambda c: c["name"])
    ]
    native = [
        {
            "id": e["id"],
            "status": e["status"],
            "python": f"{e['python']['namespace']}.{e['python']['name']}"
            if e.get("python")
            else None,
            "args": [
                {"name": a["python_name"], "type": a["type"], "required": a["required"]}
                for a in e["args"]
            ],
            "returns": e.get("returns"),
            "modes": e.get("modes", []),
        }
        for e in inv["entries"]
    ]
    examples = [
        {
            "name": n,
            "description": _first_line((EXAMPLES / src / "README.md").read_text("utf-8")),
            "export": f"neutralino examples export {n} <dir>",
        }
        for n, src in packaged_examples()
    ]
    item = {"type": "object"}
    schema = {
        "$schema": "https://json-schema.org/draft/2020-12/schema",
        "title": "neutralino-python offline manifests",
        "$defs": {
            "components": {"type": "array", "items": {**item, "required": [
                "name", "family", "description", "props", "events", "slots"]}},
            "native": {"type": "array", "items": {**item, "required": [
                "id", "status", "python", "args"]}},
            "examples": {"type": "array", "items": {**item, "required": [
                "name", "description", "export"]}},
        },
    }  # fmt: skip
    return {"components": components, "native": native, "examples": examples, "schema": schema}


def reference_md(m: dict[str, Any]) -> dict[str, str]:
    comp = ["# UI component reference", "", "Generated from the UI contracts of this version.", ""]
    family = None
    for c in sorted(m["components"], key=lambda c: (c["family"], c["name"])):
        if c["family"] != family:
            family = c["family"]
            comp += [f"## {family}", ""]
        comp += [f"### ui.{c['name']}", "", c["description"], ""]
        if c["props"]:
            props = ", ".join(
                f"`{p['name']}`"
                + (f" ({'/'.join(map(str, p['values']))})" if "values" in p else "")
                for p in c["props"]
            )
            comp.append(f"- props: {props}")
        if c["events"]:
            comp.append("- events: " + ", ".join(f"`on_{e}`" for e in c["events"]))
        if c["slots"]:
            comp.append("- slots: " + ", ".join(f"`{s}`" for s in c["slots"]))
        comp.append("")
    nat = ["# Native API reference", "", "Generated from the API inventory of this version.", ""]
    for e in m["native"]:
        args = ", ".join(a["name"] + ("" if a["required"] else "=...") for a in e["args"])
        call = f"app.{e['python']}({args})" if e["python"] else "(no Python method)"
        nat.append(f"- `{e['id']}` ({e['status']}): `{call}` -> {e['returns']}")
    return {
        "reference/components.md": "\n".join(comp).rstrip() + "\n",
        "reference/native.md": "\n".join(nat) + "\n",
    }


def build() -> dict[str, bytes]:
    """Every generated file, keyed by its path below ``_data``."""
    out: dict[str, bytes] = {}
    docs = {n: b for n, b in _tree(DOCS).items() if n.endswith(".md")}
    m = manifests()
    refs = reference_md(m)
    for name, body in docs.items():
        out[f"docs/{name}"] = body
    for name, text in refs.items():
        out[f"docs/{name}"] = text.encode()
    for key in ("components", "native", "examples", "schema"):
        out[f"docs/manifests/{key}.json"] = _json(m[key])
    # the frozen design command language and document, byte for byte (MCP resources)
    for name in ("commands.schema.json", "design.schema.json"):
        out[f"docs/contracts/{name}"] = (CONTRACTS / name).read_bytes()
    skills = sorted(p.name for p in SKILLS.iterdir() if (p / "SKILL.md").is_file())
    index = ["# neutralino-python", "", "> Offline documentation of this installed version.", ""]
    index += ["## Docs", ""] + [f"- [{_first_line(docs[n].decode())}]({n})" for n in sorted(docs)]
    index += ["", "## Reference", ""] + [f"- [{n}]({n})" for n in sorted(refs)]
    index += ["", "## Manifests", ""] + [
        f"- [manifests/{k}.json](manifests/{k}.json)" for k in ("components", "native", "examples")
    ]
    index += ["", "## Skills", "", "Export with `neutralino skills export <dir>`:", ""]
    index += [f"- {s}: {frontmatter(SKILLS / s / 'SKILL.md')['description']}" for s in skills]
    out["docs/llms.txt"] = ("\n".join(index) + "\n").encode()
    full = [docs[n].decode() for n in sorted(docs)] + [refs[n] for n in sorted(refs)]
    out["docs/llms-full.txt"] = "\n\n".join(t.rstrip() for t in full).encode() + b"\n"
    for name, body in _tree(SKILLS).items():
        out[f"skills/{name}"] = body
    out["examples/README.md"] = (DATA / "examples" / "README.md").read_bytes()
    for n, src in packaged_examples():
        for name, body in _tree(EXAMPLES / src).items():
            out[f"examples/{n}/{name}"] = body
    return out


def validate() -> list[str]:
    problems: list[str] = []
    for p in sorted(DOCS.glob("*.md")):
        problems += check_markdown(p, DOCS)
    for skill in sorted(p for p in SKILLS.iterdir() if p.is_dir()):
        problems += check_skill(skill)
    return problems


def _current() -> dict[str, bytes]:
    out: dict[str, bytes] = {}
    for sub in ("docs", "skills", "examples"):
        root = DATA / sub
        if root.is_dir():
            out.update({f"{sub}/{n}": b for n, b in _tree(root).items()})
    return out


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(
        description="Generate and check the packaged docs, skills, examples."
    )
    ap.add_argument("--check", action="store_true", help="fail on drift; write nothing")
    args = ap.parse_args(argv)
    problems = validate()
    for p in problems:
        print(p, file=sys.stderr)
    want, have = build(), _current()
    if args.check:
        drift = sorted(k for k in want.keys() | have.keys() if want.get(k) != have.get(k))
        for k in drift[:20]:
            print(f"drift: _data/{k}", file=sys.stderr)
        if drift:
            print("run: uv run python tools/generate_docs.py", file=sys.stderr)
        ok = not drift and not problems
        print("docs, skills and examples up to date" if ok else "docs check failed")
        return 0 if ok else 1
    for k in have.keys() - want.keys():
        (DATA / k).unlink()
    for k, body in want.items():
        dest = DATA / k
        dest.parent.mkdir(parents=True, exist_ok=True)
        if not dest.is_file() or dest.read_bytes() != body:
            dest.write_bytes(body)
    for sub in ("docs", "skills", "examples"):
        for d in sorted((DATA / sub).rglob("*"), reverse=True):
            if d.is_dir() and not any(d.iterdir()):
                d.rmdir()
    print(f"wrote {len(want)} files under src/neutralino/_data/{{docs,skills,examples}}")
    return 1 if problems else 0


if __name__ == "__main__":
    raise SystemExit(main())
