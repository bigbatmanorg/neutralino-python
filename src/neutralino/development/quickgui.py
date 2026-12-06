"""Quick GUI: a working designer project from the functions of one file (F05).

* :func:`infer_output` picks the component that shows a return value.
* :func:`plan` turns the functions of a project module into design commands:
  a page per function with its form (``forms.form_fields``), a Run and a
  Cancel button, the output, and a binding with loading, error (a
  notification) and cancel. With several functions every page gets links to
  the others (``#/route`` anchors: the renderer navigates without code).
* :func:`create` writes a new uv designer project that calls the file: by
  default a small module in ``<package>/functions/`` loads the file from
  where it is (``QUICKGUI_SOURCE``, a path relative to that module); with
  ``copy=True`` the file is copied into the package instead.

Discovery is static (``discovery.discover``): nothing of the file runs while
the project is made. The generated application imports it when it starts.
"""

from __future__ import annotations

import ast
import os
import re
import shutil
import uuid
from collections.abc import Mapping, Sequence
from pathlib import Path, PurePosixPath
from typing import Any, cast

from ..errors import ValidationError
from .discovery import discover, discover_source
from .forms import form_fields, label_of, node_id

__all__ = ["create", "infer_output", "output_property", "plan"]

_KEY = re.compile(r"[A-Za-z_][A-Za-z0-9_.\-]{0,63}")
_MAX_COLUMNS = 20
_LONG_TEXT = 200
_ITERATORS = {
    "Iterator",
    "Iterable",
    "Generator",
    "AsyncIterator",
    "AsyncIterable",
    "AsyncGenerator",
}
_SCALARS = {
    "str",
    "int",
    "float",
    "bool",
    "bytes",
    "Path",
    "PurePath",
    "date",
    "datetime",
    "time",
    "Decimal",
}
_LISTS = {"list", "List", "Sequence", "tuple", "Tuple", "set", "frozenset"}
_MAPPINGS = {"dict", "Dict", "Mapping", "MutableMapping"}
_PROPERTY = {"Text": "text", "Code": "text", "DataTable": "rows", "JsonViewer": "value"}


def _name(n: ast.expr) -> str:
    if isinstance(n, ast.Name):
        return n.id
    if isinstance(n, ast.Attribute):
        return n.attr
    if isinstance(n, ast.Constant) and n.value is None:
        return "None"
    if isinstance(n, ast.Constant) and isinstance(n.value, str):
        return n.value  # a string annotation of a class
    return ""


def _shape(text: str) -> tuple[str, list[ast.expr]]:
    """(base name, type arguments) of an annotation text, ``None`` removed
    from unions; ("", []) when it cannot be read."""
    try:
        node = ast.parse(text, mode="eval").body
    except SyntaxError:
        return "", []
    parts: list[ast.expr] = []

    def split(n: ast.expr) -> None:
        if isinstance(n, ast.BinOp) and isinstance(n.op, ast.BitOr):
            split(n.left)
            split(n.right)
        else:
            parts.append(n)

    split(node)
    rest = [p for p in parts if _name(p) != "None"] or parts
    if len(rest) != 1:
        return "", []
    n = rest[0]
    if isinstance(n, ast.Subscript):
        base = _name(n.value)
        args = list(n.slice.elts) if isinstance(n.slice, ast.Tuple) else [n.slice]
        if base == "Optional" and args:
            return _shape(ast.unparse(args[0]))
        return base, args
    return _name(n), []


def _table(columns: Sequence[str]) -> dict[str, Any]:
    return {
        "id": "result",
        "type": "DataTable",
        "props": {
            "columns": [{"key": c, "title": label_of(c)} for c in columns[:_MAX_COLUMNS]],
            "rows": [],
            "striped": True,
        },
    }


def _sample_columns(sample: Any) -> list[str] | None:
    if not isinstance(sample, list) or not sample:
        return None
    rows = cast("list[Any]", sample)[:50]
    if not all(isinstance(r, Mapping) for r in rows):
        return None
    out: list[str] = []
    for r in cast("list[Mapping[Any, Any]]", rows):
        for k in r:
            if isinstance(k, str) and _KEY.fullmatch(k) and k not in out:
                out.append(k)
    return out or None


def _text(sample: Any) -> dict[str, Any]:
    if isinstance(sample, str) and ("\n" in sample or len(sample) > _LONG_TEXT):
        return {"id": "result", "type": "Code", "props": {"text": "", "block": True}}
    return {"id": "result", "type": "Text", "props": {"text": ""}}


def _json() -> dict[str, Any]:
    return {"id": "result", "type": "JsonViewer", "props": {"value": {}}}


def _from_sample(sample: Any) -> dict[str, Any]:
    if isinstance(sample, dict):
        return _json()
    columns = _sample_columns(sample)
    if columns:
        return _table(columns)
    if isinstance(sample, list):
        return _json()
    return _text(sample)


def infer_output(
    annotation: str | None,
    sample: Any = None,
    *,
    records: Mapping[str, Sequence[str]] | None = None,
) -> dict[str, Any] | None:
    """The node (id ``result``) that shows a value of ``annotation`` (the
    return annotation's text), or None for ``None`` (nothing to show).

    str / numbers / bool / Path / dates / bytes -> Text (a long or multi-line
    ``sample`` -> Code); ``list`` of a record class (``records``: dataclass
    name -> field names, as discovery gives them) or of dicts with a
    ``sample`` -> DataTable with those columns; a list of scalars ->
    DataTable with one ``value`` column; dict, other lists and anything not
    known -> JsonViewer; ``Iterator`` / ``AsyncIterator`` / generators ->
    LogViewer (one line per item)."""
    records = records or {}
    text = (annotation or "").strip()
    if not text:
        return _json() if sample is None else _from_sample(sample)
    base, args = _shape(text)
    if base == "None":
        return None
    if base in _ITERATORS:
        return {"id": "result", "type": "LogViewer", "props": {"height": 240}}
    if base in _SCALARS:
        return _text(sample if base == "str" else None)
    if base in _LISTS and args:
        inner, _ = _shape(ast.unparse(args[0]))
        if records.get(inner):
            return _table(list(records[inner]))
        if inner in _MAPPINGS or inner in ("Any", "object"):
            columns = _sample_columns(sample)
            return _table(columns) if columns else _json()
        if inner in _SCALARS:
            return _table(["value"])
    return _json()


def output_property(node: Mapping[str, Any]) -> str:
    """The property a binding output writes on an :func:`infer_output` node
    (``log`` appends to a LogViewer)."""
    return _PROPERTY.get(str(node.get("type")), "log")


# ---------------------------------------------------------------- planning
def _unique(base: str, taken: set[str]) -> str:
    out = base
    n = 2
    while out in taken:
        suffix = f"-{n}"
        out = f"{base[: 64 - len(suffix)]}{suffix}"
        n += 1
    taken.add(out)
    return out


def _empty_home(doc: Mapping[str, Any]) -> dict[str, Any] | None:
    """The page at route ``/`` when it holds nothing yet (a new project)."""
    for p in cast("list[dict[str, Any]]", doc.get("pages") or []):
        if p.get("route") == "/" and not p["root"].get("children"):
            return p
    return None


def plan(
    root: Path,
    file: str,
    functions: Sequence[str] | None = None,
    *,
    doc: Mapping[str, Any] | None = None,
) -> list[dict[str, Any]]:
    """Design commands that make a page for each function of ``file`` (a
    project-relative module path; every public top-level function when
    ``functions`` is empty) in ``doc`` (the project's design; ids, routes
    and existing descriptors are respected). The empty home page of a new
    project takes the first function."""
    found = discover(root, file, known=cast("list[Any]", (doc or {}).get("functions") or []))
    errors = [d for d in found["diagnostics"] if d["severity"] == "error"]
    if errors:
        raise ValidationError(f"{file}:{errors[0]['line']}: {errors[0]['message']}")
    available = {str(f["callable"]): f for f in found["functions"]}
    names = list(functions or available)
    if not names:
        raise ValidationError(f"{file} defines no public top-level function")
    missing = [n for n in names if n not in available]
    if missing:
        raise ValidationError(
            f"{file} has no top-level function {missing[0]!r}; found: "
            f"{', '.join(available) or 'none'}"
        )
    doc = doc or {}
    existing = {
        (f.get("module"), f.get("callable")): str(f["id"])
        for f in cast("list[Mapping[str, Any]]", doc.get("functions") or [])
    }
    fn_ids = set(existing.values())
    pages = cast("list[Mapping[str, Any]]", doc.get("pages") or [])
    page_ids = {str(p["id"]) for p in pages}
    routes = {str(p.get("route")) for p in pages}
    binding_ids = {str(b["id"]) for b in cast("list[Any]", doc.get("bindings") or [])}
    home = _empty_home(doc)

    targets: list[tuple[dict[str, Any], str, str, bool]] = []  # (fn, page id, route, new)
    for i, name in enumerate(dict.fromkeys(names)):
        desc = dict(available[name])
        key = (desc["module"], desc["callable"])
        desc["id"] = existing.get(key) or _unique(node_id("", name), fn_ids)
        if i == 0 and home is not None:
            targets.append((desc, str(home["id"]), "/", False))
            continue
        pid = _unique(node_id("", name), page_ids)
        route = "/" + pid
        while route in routes:
            route = f"{route}-2"
        routes.add(route)
        targets.append((desc, pid, route, True))

    commands: list[dict[str, Any]] = []
    for desc, pid, route, new in targets:
        title = label_of(str(desc["callable"]))
        commands.append({"op": "set_function", "function": desc})
        if new:
            commands.append(
                {
                    "op": "add_page",
                    "page": {
                        "id": pid,
                        "route": route,
                        "title": title,
                        "root": {"id": "root", "type": "Stack", "props": {"gap": "md", "p": "md"}},
                    },
                }
            )
        else:
            commands.append({"op": "update_page", "page": pid, "title": title})
        nodes, binding = _page(desc, pid, targets, found["records"], binding_ids)
        commands += [
            {
                "op": "insert_node",
                "page": pid,
                "parent": "root",
                "slot": "children",
                "index": i,
                "node": n,
            }
            for i, n in enumerate(nodes)
        ]
        commands.append({"op": "set_binding", "binding": binding})
    return commands


def _page(
    desc: Mapping[str, Any],
    pid: str,
    targets: Sequence[tuple[Mapping[str, Any], str, str, bool]],
    records: Mapping[str, Sequence[str]],
    binding_ids: set[str],
) -> tuple[list[dict[str, Any]], dict[str, Any]]:
    nodes: list[dict[str, Any]] = [
        {"id": "title", "type": "Title", "props": {"text": label_of(str(desc["callable"]))}}
    ]
    if len(targets) > 1:
        links: list[dict[str, Any]] = [
            {
                "id": node_id("nav-", other),
                "type": "Anchor",
                "props": {"text": label_of(str(f["callable"])), "href": f"#{route}"},
            }
            for f, other, route, _ in targets
            if other != pid
        ]
        nodes.append({"id": "nav", "type": "Group", "props": {"gap": "md"}, "children": links})
    if desc.get("description"):
        first = str(desc["description"]).strip().split("\n\n", 1)[0]
        nodes.append({"id": "about", "type": "Text", "props": {"text": first, "dimmed": True}})
    form = form_fields(desc)
    nodes += [f.node for f in form.fields]
    nodes.append(
        {
            "id": "actions",
            "type": "Group",
            "props": {"gap": "sm"},
            "children": [
                {"id": "run", "type": "Button", "props": {"label": "Run"}},
                {
                    "id": "cancel",
                    "type": "Button",
                    "props": {"label": "Cancel", "variant": "light"},
                },
            ],
        }
    )
    if desc.get("execution") in ("generator", "async_generator"):
        out = infer_output("Iterator[str]")
    else:
        out = infer_output(str(desc.get("returns") or ""), records=records)
    binding: dict[str, Any] = {
        "id": _unique(node_id("", f"{desc['id']}_run"), binding_ids),
        "page": pid,
        "trigger": {"node": "run", "event": "click"},
        "function": desc["id"],
        "arguments": {f.name: f.source for f in form.fields},
        "loading": {"node": "run"},
        "error": {"kind": "notify"},
        "cancel": {"node": "cancel", "event": "click"},
        "concurrency": "single_flight",
    }
    if out is not None:
        nodes.append(out)
        binding["outputs"] = [
            {"kind": "component", "node": out["id"], "property": output_property(out)}
        ]
    else:
        binding["outputs"] = [{"kind": "notify", "level": "success"}]
    return nodes, binding


# ---------------------------------------------------------------- projects
_SHIM = '''"""Quick GUI: the functions of {name}, which stays where it is.

The generated UI imports this module; it loads the file named by
``QUICKGUI_SOURCE`` (relative to this file) and exposes its public names.
Discovery reads that file too. This file is yours: edit the path if the file
moves.
"""

from __future__ import annotations

import importlib.util
import sys
from pathlib import Path

QUICKGUI_SOURCE = {source!r}


def _load() -> object:
    path = (Path(__file__).parent / QUICKGUI_SOURCE).resolve()
    spec = importlib.util.spec_from_file_location(__name__ + "._source", path)
    if spec is None or spec.loader is None:
        raise ImportError(f"cannot load {{path}}")
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    return module


globals().update({{k: v for k, v in vars(_load()).items() if not k.startswith("_")}})
'''


def _module_stem(file: Path) -> str:
    stem = re.sub(r"\W", "_", file.stem) or "functions"
    if not stem[0].isalpha():
        stem = f"m_{stem}"
    return "functions_" if stem == "__init__" else stem


def create(
    dest: Path,
    file: Path,
    functions: Sequence[str] | None = None,
    *,
    copy: bool = False,
    name: str | None = None,
) -> dict[str, Any]:
    """Write a new uv designer project in ``dest`` (missing or empty) whose
    pages call ``functions`` of ``file`` (all public top-level functions when
    empty). The file is checked before anything is written. Returns
    ``{root, package, module, functions, routes, copied, diagnostics}``.
    If a step fails after writing started, ``dest`` is emptied again."""
    file = Path(file).expanduser().resolve()
    dest = Path(dest).expanduser().resolve()
    if file.suffix != ".py" or not file.is_file():
        raise ValidationError(f"{file} is not a .py file")
    if dest.exists() and (not dest.is_dir() or any(dest.iterdir())):
        raise ValidationError(f"{dest} is not an empty folder; nothing was written")
    text = file.read_text("utf-8")
    check = discover_source(text, PurePosixPath(file.name), module="check")
    errors = [d for d in check["diagnostics"] if d["severity"] == "error"]
    if errors:
        raise ValidationError(f"{file}:{errors[0]['line']}: {errors[0]['message']}")
    available = [f["callable"] for f in check["functions"]]
    wanted = list(functions or available)
    unknown = [n for n in wanted if n not in available]
    if not wanted or unknown:
        what = f"no function {unknown[0]!r}" if unknown else "no public top-level function"
        raise ValidationError(f"{file} has {what}; found: {', '.join(available) or 'none'}")

    existed = dest.exists()
    try:
        return _create(dest, file, wanted, copy=copy, name=name)
    except BaseException:
        # Everything in dest was written here (it was missing or empty).
        shutil.rmtree(dest, ignore_errors=True)
        if existed:
            dest.mkdir(exist_ok=True)
        raise


def _create(
    dest: Path, file: Path, wanted: list[str], *, copy: bool, name: str | None
) -> dict[str, Any]:
    from .design_project import DesignProject
    from .templates import scaffold_template

    scaffold_template(dest, "designer", name=name)  # named after dest by default
    project = DesignProject(dest)
    folder = dest / project.package_dir / "functions"
    target = folder / f"{_module_stem(file)}.py"
    if copy:
        target.write_bytes(file.read_bytes())
    else:
        # Relative when the file sits beside the project (they move together),
        # else absolute.
        near = file.is_relative_to(dest.parent)
        source = Path(os.path.relpath(file, folder)).as_posix() if near else file.as_posix()
        target.write_text(_SHIM.format(name=file.name, source=source), "utf-8")
    rel = target.relative_to(dest).as_posix()
    doc = project.load()
    commands = plan(dest, rel, wanted, doc=doc)
    project.apply(
        {
            "project_id": doc["project_id"],
            "expected_revision": project.project.manifest()["revision"],
            "transaction_id": str(uuid.uuid4()),
            "commands": commands,
        }
    )
    final = project.load()
    return {
        "root": str(dest),
        "package": project.package,
        "module": rel,
        "functions": wanted,
        "routes": [str(p["route"]) for p in final["pages"]],
        "copied": copy,
        "diagnostics": discover(dest, rel)["diagnostics"],
    }
