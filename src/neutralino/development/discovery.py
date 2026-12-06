"""Function discovery for bindings and Quick GUI (spec 06, F05 DESIGN).

:func:`discover` reads one project module with ``ast.parse`` only: the code is
never imported, compiled to code or run, decorators are not applied,
annotations are kept as text (string annotations included, never
evaluated) and imports are not resolved. It describes every top-level
``def`` / ``async def`` as a function descriptor of the design document
(``bindings.py`` validates them):

* parameter kinds (positional-only, keyword-only, ``*args``, ``**kw``),
  annotations as text, literal defaults (``default_known`` false for any
  other default), ``required``;
* ``execution`` from ``async def`` and ``yield`` (sync, async, generator,
  async_generator);
* ``Literal[...]`` gives ``constraints.options``; an ``Enum`` of the same
  module with literal member values gives ``structure: "enum"`` and the
  values as options; a ``@dataclass`` of the same module gives
  ``structure: "dataclass"`` and its fields;
* ``origin``, ``source_digest`` (sha256 of the function's source text) and
  ``signature_fingerprint`` (sha256 of the normalised execution kind and
  parameter list), ``discovery: "static"``.

Static uncertainty is reported, not guessed: decorated functions are
discovered with a warning (a decorator may change the signature), methods,
functions below ``if``/``try`` and star imports are diagnosed, a syntax error
is an error with its line. :func:`stale` compares a design's descriptors with
the code. :func:`inspect_dynamic` (opt-in, approved) imports the module in a
separate process; see its docstring.
"""

from __future__ import annotations

import ast
import hashlib
import json
import math
import os
import stat
from collections.abc import Iterable, Mapping
from pathlib import Path, PurePosixPath
from typing import Any, cast

from ..errors import ValidationError
from .files import is_link, relative_inside

__all__ = [
    "MAX_SOURCE_BYTES",
    "REFERENCE",
    "annotation_class",
    "discover",
    "discover_source",
    "fingerprint",
    "inspect_dynamic",
    "merge_descriptor",
    "module_path",
    "reference_of",
    "stale",
]

MAX_SOURCE_BYTES = 2 * 1024 * 1024
MAX_FUNCTIONS = 500
_MAX_DOC = 4000
_MAX_FIELD_DEPTH = 3
_ENUM_BASES = {"Enum", "StrEnum", "IntEnum", "Flag", "IntFlag"}
# Parameter keys the user may edit; with ``override`` they survive rediscovery.
_USER_KEYS = ("type", "intent", "constraints", "widget", "secret", "structure", "fields")


def _diag(
    code: str, message: str, line: int = 0, severity: str = "warning", **extra: Any
) -> dict[str, Any]:
    out: dict[str, Any] = {"code": code, "message": message, "line": line, "severity": severity}
    out.update(extra)
    return out


# ------------------------------------------------------------------ files
def module_path(root: Path, target: str) -> tuple[Path, PurePosixPath]:
    """The file of ``target`` (a project-relative ``.py`` path) below
    ``root``: no absolute path, no ``..``, no link on the way, a regular file.
    Raises :class:`ValidationError`."""
    rel = relative_inside("target", target)
    if rel.suffix != ".py":
        raise ValidationError(f"target {target!r} is not a .py file")
    here = root
    for part in rel.parts:
        here = here / part
        try:
            st = os.lstat(here)
        except FileNotFoundError:
            raise ValidationError(f"{rel} does not exist in {root}") from None
        if is_link(st, here):
            raise ValidationError(f"{rel}: {here} is a symbolic link (not followed)")
    if not stat.S_ISREG(os.lstat(here).st_mode):
        raise ValidationError(f"{rel} is not a regular file")
    return here, rel


def _module_name(rel: PurePosixPath) -> str | None:
    parts = list(rel.with_suffix("").parts)
    if parts and parts[-1] == "__init__":
        parts.pop()
    if not parts or not all(p.isidentifier() for p in parts):
        return None
    return ".".join(parts)


# ---------------------------------------------------------------- literals
def _json_literal(node: ast.expr) -> tuple[bool, Any]:
    """(known, value): a default that ``ast.literal_eval`` accepts and JSON
    can hold (tuples become lists); anything else is not known."""
    try:
        value = ast.literal_eval(node)
    except (ValueError, TypeError, SyntaxError, MemoryError, RecursionError):
        return False, None

    def ok(v: Any, depth: int = 0) -> Any:
        if depth > 32:
            raise ValueError
        if v is None or isinstance(v, bool | int | str):
            return v
        if isinstance(v, float):
            if not math.isfinite(v):
                raise ValueError
            return v
        if isinstance(v, list | tuple):
            return [ok(x, depth + 1) for x in cast("Iterable[Any]", v)]
        if isinstance(v, dict):
            d = cast("dict[Any, Any]", v)
            if not all(isinstance(k, str) for k in d):
                raise ValueError
            return {k: ok(x, depth + 1) for k, x in d.items()}
        raise ValueError

    try:
        return True, ok(value)
    except ValueError:
        return False, None


def _annotation(node: ast.expr | None) -> str:
    """The annotation as text; a string annotation gives its text (never
    evaluated)."""
    if node is None:
        return ""
    if isinstance(node, ast.Constant) and isinstance(node.value, str):
        return node.value.strip()
    return ast.unparse(node)


def _dotted(n: ast.expr) -> str | None:
    if isinstance(n, ast.Name):
        return n.id
    if isinstance(n, ast.Attribute):
        base = _dotted(n.value)
        return None if base is None else f"{base}.{n.attr}"
    return None


def annotation_class(text: str) -> str | None:
    """The class name an annotation names, ``None``/``Optional`` aside
    (``Color | None`` -> ``Color``); None for anything else."""
    try:
        node = ast.parse(text, mode="eval").body
    except SyntaxError:
        return None
    if isinstance(node, ast.Subscript) and _dotted(node.value) in ("Optional", "typing.Optional"):
        node = node.slice
    parts: list[ast.expr] = []

    def split(n: ast.expr) -> None:
        if isinstance(n, ast.BinOp) and isinstance(n.op, ast.BitOr):
            split(n.left)
            split(n.right)
        elif not (isinstance(n, ast.Constant) and n.value is None):
            parts.append(n)

    split(node)
    if len(parts) == 1 and isinstance(parts[0], ast.Name):
        return parts[0].id
    return None


def _literal_options(text: str) -> list[Any] | None:
    try:
        node = ast.parse(text, mode="eval").body
    except SyntaxError:
        return None
    nodes: list[ast.expr] = []

    def split(n: ast.expr) -> None:
        if isinstance(n, ast.BinOp) and isinstance(n.op, ast.BitOr):
            split(n.left)
            split(n.right)
        elif not (isinstance(n, ast.Constant) and n.value is None):
            nodes.append(n)

    split(node)
    if len(nodes) != 1:
        return None
    n = nodes[0]
    if isinstance(n, ast.Subscript) and _dotted(n.value) in ("Optional", "typing.Optional"):
        return _literal_options(ast.unparse(n.slice))
    if not (isinstance(n, ast.Subscript) and _dotted(n.value) in ("Literal", "typing.Literal")):
        return None
    elts = n.slice.elts if isinstance(n.slice, ast.Tuple) else [n.slice]
    out: list[Any] = []
    for e in elts:
        if not isinstance(e, ast.Constant) or not isinstance(e.value, str | int | float | bool):
            return None
        out.append(e.value)
    return out


# ------------------------------------------------------------ the module
class _Module:
    """Enums and dataclasses of one module, for parameter structure."""

    def __init__(self, tree: ast.Module) -> None:
        self.enums: dict[str, list[Any] | None] = {}
        self.dataclasses: dict[str, ast.ClassDef] = {}
        for stmt in tree.body:
            if not isinstance(stmt, ast.ClassDef):
                continue
            bases = {(_dotted(b) or "").rsplit(".", 1)[-1] for b in stmt.bases}
            if bases & _ENUM_BASES:
                self.enums[stmt.name] = self._enum_values(stmt)
            elif any(
                (_dotted(d.func if isinstance(d, ast.Call) else d) or "").rsplit(".", 1)[-1]
                == "dataclass"
                for d in stmt.decorator_list
            ):
                self.dataclasses[stmt.name] = stmt

    @staticmethod
    def _enum_values(node: ast.ClassDef) -> list[Any] | None:
        values: list[Any] = []
        for s in node.body:
            if (
                isinstance(s, ast.Assign)
                and len(s.targets) == 1
                and isinstance(s.targets[0], ast.Name)
            ):
                if s.targets[0].id.startswith("_"):
                    continue
                known, v = _json_literal(s.value)
                if not known or isinstance(v, list | dict):
                    return None  # auto() or a computed value: not known statically
                values.append(v)
        return values or None

    def fields(self, name: str, depth: int, diags: list[dict[str, Any]]) -> list[dict[str, Any]]:
        cls = self.dataclasses[name]
        out: list[dict[str, Any]] = []
        for s in cls.body:
            if not isinstance(s, ast.AnnAssign) or not isinstance(s.target, ast.Name):
                continue
            ann = _annotation(s.annotation)
            if ann.startswith(("ClassVar", "typing.ClassVar")):
                continue
            f: dict[str, Any] = {"name": s.target.id, "type": ann, "required": s.value is None}
            if s.value is not None:
                known, v = _json_literal(s.value)
                f["default_known"] = known
                if known:
                    f["default"] = v
            self.describe_type(f, s.lineno, depth + 1, diags)
            out.append(f)
        return out

    def describe_type(
        self, p: dict[str, Any], line: int, depth: int, diags: list[dict[str, Any]]
    ) -> None:
        """Options / structure / fields from the annotation text."""
        text = str(p.get("type") or "")
        options = _literal_options(text)
        if options is not None:
            p["constraints"] = {"options": options}
            return
        name = annotation_class(text)
        if name in self.enums:
            values = self.enums[name]
            if values is None:
                diags.append(
                    _diag(
                        "UNRESOLVED_ENUM",
                        f"{name} has member values that are not literals (auto() or computed); "
                        f"set the options of {p['name']} by hand",
                        line,
                    )
                )
                return
            p["structure"] = "enum"
            p["constraints"] = {"options": values}
        elif name in self.dataclasses:
            if depth >= _MAX_FIELD_DEPTH:
                diags.append(_diag("LIMIT", f"{name} nests dataclasses too deeply", line))
                return
            p["structure"] = "dataclass"
            p["fields"] = self.fields(name, depth, diags)


def _has_yield(fn: ast.FunctionDef | ast.AsyncFunctionDef) -> bool:
    stack: list[ast.AST] = list(fn.body)
    while stack:
        n = stack.pop()
        if isinstance(n, ast.Yield | ast.YieldFrom):
            return True
        if isinstance(n, ast.FunctionDef | ast.AsyncFunctionDef | ast.Lambda | ast.ClassDef):
            continue
        stack.extend(ast.iter_child_nodes(n))
    return False


def _execution(fn: ast.FunctionDef | ast.AsyncFunctionDef) -> str:
    gen = _has_yield(fn)
    if isinstance(fn, ast.AsyncFunctionDef):
        return "async_generator" if gen else "async"
    return "generator" if gen else "sync"


def _parameters(
    fn: ast.FunctionDef | ast.AsyncFunctionDef, mod: _Module, diags: list[dict[str, Any]]
) -> list[dict[str, Any]]:
    a = fn.args
    positional = [(x, "positional_only") for x in a.posonlyargs] + [
        (x, "positional_or_keyword") for x in a.args
    ]
    defaults: list[ast.expr | None] = [None] * (len(positional) - len(a.defaults)) + list(
        a.defaults
    )
    out: list[dict[str, Any]] = []

    def add(arg: ast.arg, kind: str, default: ast.expr | None, variadic: bool = False) -> None:
        p: dict[str, Any] = {
            "name": arg.arg,
            "kind": kind,
            "type": _annotation(arg.annotation),
            "required": default is None and not variadic,
        }
        if default is not None:
            known, value = _json_literal(default)
            p["default_known"] = known
            if known:
                p["default"] = value
        if not variadic:
            mod.describe_type(p, arg.lineno, 0, diags)
        out.append(p)

    for (arg, kind), default in zip(positional, defaults, strict=True):
        add(arg, kind, default)
    if a.vararg is not None:
        add(a.vararg, "var_positional", None, variadic=True)
    for arg, default in zip(a.kwonlyargs, a.kw_defaults, strict=True):
        add(arg, "keyword_only", default)
    if a.kwarg is not None:
        add(a.kwarg, "var_keyword", None, variadic=True)
    return out


def fingerprint(descriptor: Mapping[str, Any]) -> str:
    """sha256 of the normalised execution kind and parameter list (name,
    kind, annotation, required, literal default)."""
    params = [
        [
            p.get("name"),
            p.get("kind"),
            p.get("type"),
            bool(p.get("required")),
            p.get("default_known", "default" in p),
            p.get("default"),
        ]
        for p in cast("list[Mapping[str, Any]]", descriptor.get("parameters") or [])
    ]
    body = json.dumps([descriptor.get("execution"), params], sort_keys=True, ensure_ascii=False)
    return hashlib.sha256(body.encode()).hexdigest()


def _describe(
    fn: ast.FunctionDef | ast.AsyncFunctionDef,
    text: str,
    module: str,
    rel: PurePosixPath,
    mod: _Module,
    diags: list[dict[str, Any]],
) -> dict[str, Any]:
    first = min([fn.lineno, *(d.lineno for d in fn.decorator_list)])
    lines = text.splitlines(keepends=True)
    source = "".join(lines[first - 1 : fn.end_lineno or fn.lineno])
    d: dict[str, Any] = {
        "id": fn.name,
        "module": module,
        "callable": fn.name,
        "execution": _execution(fn),
        "parameters": _parameters(fn, mod, diags),
        "returns": _annotation(fn.returns),
        "origin": {"path": rel.as_posix(), "line": fn.lineno},
        "source_digest": hashlib.sha256(source.encode()).hexdigest(),
        "discovery": "static",
    }
    doc = ast.get_docstring(fn)
    if doc:
        d["description"] = doc[:_MAX_DOC]
    d["signature_fingerprint"] = fingerprint(d)
    return d


def discover_source(text: str, rel: PurePosixPath, *, module: str | None = None) -> dict[str, Any]:
    """:func:`discover` on source text (``rel`` names it in origins)."""
    diags: list[dict[str, Any]] = []
    name = module or _module_name(rel)
    if name is None:
        stem = "".join(c if c.isalnum() or c == "_" else "_" for c in rel.stem) or "module"
        name = f"m_{stem}" if not stem[0].isalpha() and stem[0] != "_" else stem
        diags.append(
            _diag(
                "MODULE_NAME",
                f"{rel} is not an importable module path; the descriptors name it {name!r} "
                "(Quick GUI copies or wraps the file under the package)",
            )
        )
    try:
        tree = ast.parse(text, filename=rel.as_posix())
    except SyntaxError as e:
        return {
            "module": name,
            "path": rel.as_posix(),
            "functions": [],
            "records": {},
            "diagnostics": [
                _diag("SYNTAX_ERROR", f"{e.msg}", e.lineno or 0, "error"),
                *diags,
            ],
        }
    mod = _Module(tree)
    functions: dict[str, dict[str, Any]] = {}
    for stmt in tree.body:
        if isinstance(stmt, ast.ImportFrom) and any(a.name == "*" for a in stmt.names):
            diags.append(
                _diag(
                    "STAR_IMPORT",
                    f"from {stmt.module or '.'} import *: functions it brings in are not "
                    "discovered (import them by name, or point discovery at their module)",
                    stmt.lineno,
                )
            )
        elif isinstance(stmt, ast.ClassDef):
            for m in stmt.body:
                if isinstance(m, ast.FunctionDef | ast.AsyncFunctionDef) and not m.name.startswith(
                    "_"
                ):
                    diags.append(
                        _diag(
                            "METHOD",
                            f"{stmt.name}.{m.name} is a method: not discovered (methods need an "
                            "instance; call it from a top-level function)",
                            m.lineno,
                            "info",
                        )
                    )
        elif isinstance(stmt, ast.If | ast.Try | ast.With | ast.For | ast.While):
            for n in ast.walk(stmt):
                if isinstance(n, ast.FunctionDef | ast.AsyncFunctionDef):
                    diags.append(
                        _diag(
                            "NOT_TOP_LEVEL",
                            f"{n.name} is defined inside a block: not discovered "
                            "(it exists only when that code runs)",
                            n.lineno,
                            "info",
                        )
                    )
        elif isinstance(stmt, ast.FunctionDef | ast.AsyncFunctionDef):
            if stmt.name.startswith("_"):
                diags.append(
                    _diag(
                        "PRIVATE",
                        f"{stmt.name} is private (leading _): not discovered",
                        stmt.lineno,
                        "info",
                    )
                )
                continue
            if stmt.name in functions:
                diags.append(
                    _diag(
                        "REDEFINED",
                        f"{stmt.name} is defined again; the last definition wins",
                        stmt.lineno,
                    )
                )
            if len(functions) >= MAX_FUNCTIONS:
                diags.append(_diag("LIMIT", f"more than {MAX_FUNCTIONS} functions", stmt.lineno))
                break
            if stmt.decorator_list:
                decos = ", ".join(ast.unparse(d) for d in stmt.decorator_list)
                diags.append(
                    _diag(
                        "DECORATED",
                        f"{stmt.name} is decorated ({decos}); the decorator was not run and "
                        "may change the signature: review the parameters",
                        stmt.lineno,
                        function=stmt.name,
                    )
                )
            for p in _parameters(stmt, mod, []):
                if p["type"] in ("Path", "pathlib.Path", "Path | None", "pathlib.Path | None"):
                    diags.append(
                        _diag(
                            "PATH_INTENT",
                            f"{stmt.name}({p['name']}): a Path alone does not say file, folder or "
                            "save target; set the parameter's intent",
                            stmt.lineno,
                            "info",
                            function=stmt.name,
                        )
                    )
            functions[stmt.name] = _describe(stmt, text, name, rel, mod, diags)
    records = {
        cls: [f["name"] for f in mod.fields(cls, _MAX_FIELD_DEPTH, [])]
        for cls in sorted(mod.dataclasses)
    }
    return {
        "module": name,
        "path": rel.as_posix(),
        "functions": list(functions.values()),
        "records": records,
        "diagnostics": diags,
    }


REFERENCE = "QUICKGUI_SOURCE"


def reference_of(text: str) -> str | None:
    """The file a Quick GUI shim loads: the string literal assigned to a
    top-level ``QUICKGUI_SOURCE`` (a path relative to the shim, or
    absolute); None for any other module."""
    if REFERENCE not in text:
        return None
    try:
        tree = ast.parse(text)
    except SyntaxError:
        return None
    for stmt in tree.body:
        target = stmt.targets[0] if isinstance(stmt, ast.Assign) and stmt.targets else None
        if isinstance(stmt, ast.AnnAssign):
            target = stmt.target
        value = stmt.value if isinstance(stmt, ast.Assign | ast.AnnAssign) else None
        if (
            isinstance(target, ast.Name)
            and target.id == REFERENCE
            and isinstance(value, ast.Constant)
            and isinstance(value.value, str)
            and value.value
        ):
            return value.value
    return None


def _read_source(path: Path, label: str) -> str:
    data = path.read_bytes()
    if len(data) > MAX_SOURCE_BYTES:
        raise ValidationError(f"{label} is larger than {MAX_SOURCE_BYTES} bytes")
    try:
        return data.decode("utf-8")
    except UnicodeDecodeError as e:
        raise ValidationError(f"{label} is not UTF-8 text: {e}") from None


class ReferenceOutsideProject(ValidationError):
    """A Quick GUI shim names a file outside the project (or through a link)
    and the caller asked for containment (``discover(..., contain=True)``)."""


def _contained_reference(root: Path, shim: Path, ref: str) -> Path:
    """The file ``ref`` names, relative to ``shim``, only if it lies below
    ``root`` with no link on the way (lexical ``..`` inside the project is
    fine). Raises :class:`ReferenceOutsideProject` otherwise."""
    candidate = Path(os.path.normpath(shim.parent / ref))
    try:
        rel = candidate.relative_to(root)
    except ValueError:
        raise ReferenceOutsideProject(
            f"{shim.relative_to(root).as_posix()} refers to {ref!r}, which is outside the project"
        ) from None
    try:
        path, _ = module_path(root, rel.as_posix())
    except ValidationError as e:
        raise ReferenceOutsideProject(
            f"{shim.relative_to(root).as_posix()} refers to {ref!r}: {e}"
        ) from None
    return path


def discover(
    root: Path,
    target: str,
    *,
    known: Iterable[Mapping[str, Any]] = (),
    contain: bool = False,
) -> dict[str, Any]:
    """Describe the top-level functions of ``target`` (a project-relative
    ``.py`` path below ``root``): ``{module, path, functions: [descriptor],
    records: {dataclass: [field names]}, diagnostics: [{code, message, line,
    severity, function?}], reference?}``. Never imports or runs the module.
    A Quick GUI shim (:func:`reference_of`) is described as the file it
    loads (``reference``: that file's absolute path); origins name the shim,
    so :func:`stale` follows the reference too. ``known`` descriptors (the design's) with
    ``override: true`` keep the user's parameter metadata
    (:func:`merge_descriptor`). With ``contain`` (the MCP server), a shim's
    file must lie inside ``root`` with no link on the way
    (:class:`ReferenceOutsideProject`); local callers follow it where the
    shim's own loader would (Quick GUI leaves the user's file where it is)."""
    path, rel = module_path(Path(root), target)
    text = _read_source(path, str(rel))
    ref = reference_of(text)
    source: Path | None = None
    if ref is not None and contain:
        source = _contained_reference(Path(root), path, ref).resolve()
        text = _read_source(source, str(source))
    elif ref is not None:
        # A Quick GUI shim: describe the file it loads, under the shim's name.
        source = (path.parent / ref).resolve()
        if source.suffix != ".py" or not source.is_file():
            raise ValidationError(f"{rel} refers to {source}, which is not a .py file")
        text = _read_source(source, str(source))
    out = discover_source(text, rel)
    if source is not None:
        out["reference"] = str(source)
    mine = {(k.get("module"), k.get("callable")): k for k in known}
    out["functions"] = [
        merge_descriptor(mine[(f["module"], f["callable"])], f)
        if (f["module"], f["callable"]) in mine
        else f
        for f in out["functions"]
    ]
    return out


INTERPRETERS = ("uv", "current")
MAX_WORKER_STDOUT = 4 * 1024 * 1024
MAX_WORKER_STDERR = 16 * 1024


def _read_bounded(
    stream: Any, limit: int, keep_tail: bool, out: list[bytes], over: list[bool]
) -> None:
    """Drain ``stream``; keep at most ``limit`` bytes (the head, or the tail)."""
    kept = bytearray()
    while True:
        chunk = stream.read(65536)
        if not chunk:
            break
        kept += chunk
        if len(kept) > limit:
            over.append(True)
            if keep_tail:
                del kept[: len(kept) - limit]
            else:
                del kept[limit:]
    out.append(bytes(kept))


def inspect_dynamic(
    root: Path,
    target: str,
    *,
    approved: Any,
    timeout: float = 20,
    interpreter: str = "uv",
) -> dict[str, Any]:
    """Describe ``target``'s functions by importing it in a separate process
    (``uv run python -I -m neutralino.development._inspect_worker`` in the
    project, or this interpreter with ``interpreter="current"``).

    **Importing runs the module's code** with the user's rights; a separate
    process is not a sandbox. It runs only with the literal ``approved=True``.
    The worker gets its own process group (Windows: a kill-on-close job), its
    output is bounded, and it is killed with everything it started after
    ``timeout`` seconds. Returns :func:`discover`'s shape with
    ``discovery: "dynamic"`` descriptors (origin, digest and the static
    fingerprint kept from static discovery, so :func:`stale` still works);
    a timeout, a crash or bad output is an ``error`` diagnostic, never a
    partial result."""
    import subprocess
    import sys
    import threading
    import time

    from .processes import stop_group

    if approved is not True:
        raise ValidationError(
            "inspecting by running imports the module and runs its code: it needs the "
            "user's explicit approval (approved=True)"
        )
    if interpreter not in INTERPRETERS:
        raise ValidationError(f"interpreter must be one of {', '.join(INTERPRETERS)}")
    if isinstance(timeout, bool) or not 0 < timeout <= 600:
        raise ValidationError("timeout must be a number of seconds in (0, 600]")
    root = Path(root).resolve()
    static = discover(root, target)
    rel = static["path"]
    fns: list[dict[str, Any]] = []
    diags: list[dict[str, Any]] = []
    base: dict[str, Any] = {
        "module": static["module"],
        "path": rel,
        "functions": fns,
        "records": static["records"],
        "diagnostics": diags,
    }
    # A Quick GUI shim: import the file it names, under the shim's module name.
    load = static.get("reference") or rel
    if "reference" in static:
        base["reference"] = static["reference"]
    worker = "neutralino.development._inspect_worker"
    python = ["uv", "run", "python"] if interpreter == "uv" else [sys.executable]
    argv = [*python, "-I", "-m", worker, str(root), load, static["module"]]
    started = time.monotonic()
    try:
        proc = _spawn_piped(argv, root)
    except OSError as e:
        what = "uv" if interpreter == "uv" else sys.executable
        diags.append(_diag("WORKER_FAILED", f"could not start {what}: {e}", 0, "error"))
        return base
    out: list[bytes] = []
    err: list[bytes] = []
    out_over: list[bool] = []
    err_over: list[bool] = []
    jobs: list[tuple[Any, int, bool, list[bytes], list[bool]]] = [
        (proc.stdout, MAX_WORKER_STDOUT, False, out, out_over),
        (proc.stderr, MAX_WORKER_STDERR, True, err, err_over),
    ]
    readers = [threading.Thread(target=_read_bounded, args=a, daemon=True) for a in jobs]
    for t in readers:
        t.start()
    timed_out = False
    try:
        proc.wait(timeout)
    except subprocess.TimeoutExpired:
        timed_out = True
    finally:
        stop_group(proc, grace=1.0)  # the worker and anything it started
        for t in readers:
            t.join(5)
    tail = (err[0] if err else b"").decode("utf-8", "replace").strip()[-2000:]
    if timed_out:
        diags.append(
            _diag(
                "TIMEOUT",
                f"importing {rel} did not finish in {timeout:g} s; the worker and its "
                "processes were killed",
                0,
                "error",
            )
        )
        return base
    try:
        if out_over:
            raise ValueError(f"more than {MAX_WORKER_STDOUT} bytes of output")
        result = json.loads((out[0] if out else b"").decode("utf-8"))
        if not isinstance(result, dict):
            raise ValueError("not a JSON object")
    except ValueError as e:
        diags.append(
            _diag(
                "WORKER_FAILED",
                f"the inspection worker exited with status {proc.returncode} and no usable "
                f"result ({e}); its last output: {tail or '(none)'}",
                0,
                "error",
            )
        )
        return base
    result = cast("dict[str, Any]", result)
    if "error" in result:
        diags.append(_diag("IMPORT_FAILED", str(result["error"]), 0, "error"))
        return base
    known = {f["callable"]: f for f in cast("list[dict[str, Any]]", static["functions"])}
    for msg in cast("list[str]", result.get("errors") or []):
        diags.append(_diag("INSPECT_FAILED", str(msg)))
    for f in cast("list[dict[str, Any]]", result.get("functions") or []):
        mine = known.get(str(f.get("callable")))
        fns.append(_dynamic_descriptor(f, mine, static, rel))
    diags.append(
        _diag(
            "DYNAMIC",
            f"{rel} was imported in a separate process ({time.monotonic() - started:.1f} s); "
            "its code ran with your rights",
            0,
            "info",
        )
    )
    return base


def _spawn_piped(argv: list[str], cwd: Path) -> Any:
    """The worker in its own process group (Windows: its own job), piped."""
    import subprocess

    from .._platform import is_windows

    if is_windows():
        from ..process._windows import CREATE_NEW_PROCESS_GROUP, popen_in_job
        from .processes import _JOBS  # pyright: ignore[reportPrivateUsage]

        proc, job = popen_in_job(
            argv,
            cwd=cwd,
            env=None,
            stdin=subprocess.DEVNULL,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            creationflags=CREATE_NEW_PROCESS_GROUP,
        )
        _JOBS[proc] = job
        return proc
    return subprocess.Popen(
        argv,
        cwd=cwd,
        stdin=subprocess.DEVNULL,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        start_new_session=True,
    )


def _dynamic_descriptor(
    f: Mapping[str, Any],
    static_fn: Mapping[str, Any] | None,
    static: Mapping[str, Any],
    rel: str,
) -> dict[str, Any]:
    d: dict[str, Any] = {
        "id": str(f["callable"]),
        "module": static["module"],
        "callable": str(f["callable"]),
        "execution": f.get("execution", "sync"),
        "parameters": list(cast("list[Any]", f.get("parameters") or [])),
        "returns": str(f.get("returns") or ""),
        "discovery": "dynamic",
    }
    if f.get("description"):
        d["description"] = str(f["description"])
    if static_fn is not None:
        d["origin"] = static_fn["origin"]
        d["source_digest"] = static_fn["source_digest"]
        d["signature_fingerprint"] = static_fn["signature_fingerprint"]
    else:  # created at import time (a factory, an assignment): no static source
        line = f.get("line")
        d["origin"] = {"path": rel, "line": line if isinstance(line, int) and line >= 1 else 1}
        d["signature_fingerprint"] = fingerprint(d)
    return d


def merge_descriptor(old: Mapping[str, Any], new: Mapping[str, Any]) -> dict[str, Any]:
    """The rediscovered ``new`` descriptor; with ``old["override"]`` the
    user-edited metadata of parameters that still exist (``type``,
    ``intent``, ``constraints``, ``widget``, ``secret``, ``structure``,
    ``fields``) wins, and ``override`` stays set. The id stays the old one."""
    out = dict(new)
    out["id"] = old.get("id", new.get("id"))
    if not old.get("override"):
        return out
    by_name = {
        str(p.get("name")): p for p in cast("list[Mapping[str, Any]]", old.get("parameters") or [])
    }
    params: list[dict[str, Any]] = []
    for p in cast("list[Mapping[str, Any]]", new.get("parameters") or []):
        q = dict(p)
        mine = by_name.get(str(p.get("name")))
        if mine is not None:
            for k in _USER_KEYS:
                if k in mine:
                    q[k] = mine[k]
                else:
                    q.pop(k, None)
        params.append(q)
    out["parameters"] = params
    out["override"] = True
    if "description" in old:
        out["description"] = old["description"]
    return out


def stale(doc: Mapping[str, Any], root: Path, *, contain: bool = False) -> list[dict[str, Any]]:
    """Warnings for discovered functions of ``doc`` whose code changed:
    ``STALE_FUNCTION`` (signature fingerprint differs: review the bindings;
    or only the body or the line moved: the descriptor's ``source_digest`` /
    ``origin.line`` are out of date, rediscover it), ``MISSING_FUNCTION``
    (the file or the function is gone). Functions without an origin (manual
    descriptors) are not checked. ``contain`` as in :func:`discover`."""
    out: list[dict[str, Any]] = []
    cache: dict[str, dict[str, Any] | str] = {}
    functions = doc.get("functions")
    for i, f in enumerate(cast("list[Any]", functions if isinstance(functions, list) else [])):
        if not isinstance(f, Mapping):
            continue
        f = cast("Mapping[str, Any]", f)
        origin = f.get("origin")
        if not isinstance(origin, dict) or f.get("discovery") == "manual":
            continue
        rel = str(cast("Mapping[str, Any]", origin).get("path"))
        where = f"$.functions[{i}]"
        if rel not in cache:
            try:
                cache[rel] = discover(root, rel, contain=contain)
            except (ValidationError, OSError) as e:
                cache[rel] = str(e)
        found = cache[rel]
        if isinstance(found, str):
            out.append(
                {
                    "code": "MISSING_FUNCTION",
                    "path": where,
                    "function": f.get("id"),
                    "message": f"{f.get('callable')}: {found}",
                    "severity": "warning",
                }
            )
            continue
        now = {x["callable"]: x for x in cast("list[dict[str, Any]]", found["functions"])}
        cur = now.get(str(f.get("callable")))
        if cur is None:
            out.append(
                {
                    "code": "MISSING_FUNCTION",
                    "path": where,
                    "function": f.get("id"),
                    "message": f"{rel} no longer defines {f.get('callable')} at top level",
                    "severity": "warning",
                }
            )
        elif cur["signature_fingerprint"] != f.get("signature_fingerprint"):
            out.append(
                {
                    "code": "STALE_FUNCTION",
                    "path": where,
                    "function": f.get("id"),
                    "message": f"the signature of {f.get('callable')} changed in {rel} "
                    f"(line {cur['origin']['line']}); rediscover it and review its bindings",
                    "severity": "warning",
                }
            )
        elif ("source_digest" in f and cur.get("source_digest") != f.get("source_digest")) or (
            cur["origin"]["line"] != cast("Mapping[str, Any]", origin).get("line")
        ):
            out.append(
                {
                    "code": "STALE_FUNCTION",
                    "path": where,
                    "function": f.get("id"),
                    "message": f"the code of {f.get('callable')} changed in {rel} (now line "
                    f"{cur['origin']['line']}; its signature did not): the descriptor's "
                    "source_digest/origin are out of date; rediscover it",
                    "severity": "warning",
                }
            )
    return out
