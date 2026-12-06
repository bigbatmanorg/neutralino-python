"""Functions and bindings of a design document (spec 06): validation of the
descriptors and of every binding against the page's nodes, the contracts'
events and props, and the function's parameters. Code generation for them is
in ``emitter.py``; there is no runtime interpreter.

The descriptor and binding shapes are frozen in
``reports/final-cycle/F05/DESIGN.md`` and
``final-cycle/contracts/design.schema.json``. A parameter named ``ctx`` is the
call context (``neutralino.ui.CallContext``): the generated code passes it,
a binding never binds it.
"""

from __future__ import annotations

import ast
import math
import re
from collections.abc import Callable, Mapping
from typing import Any, cast

from .design import Diagnostic, _objs, contracts  # pyright: ignore[reportPrivateUsage]

__all__ = [
    "CONCURRENCY",
    "CONVERSIONS",
    "EXECUTIONS",
    "INTENTS",
    "PARAMETER_KINDS",
    "SOURCE_KINDS",
    "annotation_kind",
    "check_bindings",
]

_ID = re.compile(r"[A-Za-z][A-Za-z0-9_-]{0,63}")
_DOTTED = re.compile(r"[A-Za-z_][A-Za-z0-9_]*(?:\.[A-Za-z_][A-Za-z0-9_]*)*")
_HEX64 = re.compile(r"[0-9a-f]{64}")
_ROUTE = re.compile(r"/|(/[a-z0-9][a-z0-9_-]*)+")
EXECUTIONS = ("sync", "async", "generator", "async_generator")
PARAMETER_KINDS = (
    "positional_only",
    "positional_or_keyword",
    "keyword_only",
    "var_positional",
    "var_keyword",
)
SOURCE_KINDS = ("literal", "component", "state", "event", "selection", "fields")
CONCURRENCY = ("single_flight", "latest_wins", "parallel")
INTENTS = ("none", "file", "directory", "save_file", "secret")
CONVERSIONS = ("int", "float", "str", "bool", "date")
DISCOVERY = ("static", "dynamic", "manual")
STRUCTURES = ("enum", "dataclass")
NOTIFY_LEVELS = ("info", "success", "warning", "error")
CONTEXT_PARAMETER = "ctx"
# Components whose output is appended, not set: type -> pseudo-property.
APPEND_TYPES = {"LogViewer": "log"}
_FUNCTION_KEYS = {
    "id",
    "module",
    "callable",
    "execution",
    "parameters",
    "returns",
    "source_digest",
    "description",
    "origin",
    "signature_fingerprint",
    "discovery",
    "override",
}
_PARAM_KEYS = {
    "name",
    "kind",
    "type",
    "required",
    "default",
    "secret",
    "default_known",
    "intent",
    "constraints",
    "widget",
    "structure",
    "fields",
}
_FIELD_KEYS = _PARAM_KEYS - {"kind"}
_CONSTRAINT_KEYS = {"min", "max", "options", "min_length", "max_length"}
_BINDING_KEYS = {
    "id",
    "page",
    "trigger",
    "function",
    "arguments",
    "result",
    "outputs",
    "concurrency",
    "loading",
    "progress",
    "error",
    "cancel",
}
_TRANSFORM_KEYS = {"path", "convert"}
_MAX_FIELD_DEPTH = 4

Err = Callable[..., None]


def _props_of(ctype: str) -> dict[str, str]:
    """prop name -> prop kind of a contract type."""
    c = contracts().get(ctype) or {}
    return {p["name"]: str(p.get("kind")) for p in _objs(c.get("props"))}


def _events_of(ctype: str) -> set[str]:
    c = contracts().get(ctype) or {}
    return {e["name"] for e in _objs(c.get("events"))}


# ------------------------------------------------------------ annotations
_NAMES = {
    "str": "str",
    "int": "int",
    "float": "float",
    "bool": "bool",
    "Path": "path",
    "pathlib.Path": "path",
    "PurePath": "path",
    "date": "date",
    "datetime.date": "date",
    "datetime": "datetime",
    "datetime.datetime": "datetime",
    "time": "time",
    "datetime.time": "time",
    "dict": "dict",
    "Mapping": "dict",
    "list": "list",
    "Sequence": "list",
    "tuple": "list",
    "set": "list",
}
# Which prop kinds give a value of each annotation kind.
_ACCEPTS: dict[str, set[str]] = {
    "str": {"string", "enum", "color", "url", "icon", "any_scalar"},
    "path": {"string", "any_scalar"},
    "int": {"integer", "number", "any_scalar"},
    "float": {"number", "integer", "any_scalar"},
    "bool": {"boolean", "any_scalar"},
    "date": {"date", "dates"},
    "datetime": {"datetime", "datetimes"},
    "time": {"time"},
    "list_str": {"string_list", "json"},
    "list": {"records", "string_list", "number_list", "json", "dates", "datetimes"},
    "dict": {"json"},
}


def _dotted(n: ast.expr) -> str | None:
    if isinstance(n, ast.Name):
        return n.id
    if isinstance(n, ast.Attribute):
        base = _dotted(n.value)
        return None if base is None else f"{base}.{n.attr}"
    return None


def annotation_kind(text: Any) -> tuple[str | None, bool]:
    """(kind, optional) of an annotation text: kind is one of ``str int float
    bool path date datetime time list_str list dict`` or None when it is not
    resolved statically (``Any``, a class, a string, a syntax error);
    ``optional`` when ``None`` is allowed. Only the text is parsed: nothing is
    imported or evaluated."""
    if not isinstance(text, str) or not text.strip() or len(text) > 500:
        return None, False
    try:
        node = ast.parse(text, mode="eval").body
    except SyntaxError:
        return None, False
    optional = False
    parts: list[ast.expr] = []

    def split(n: ast.expr) -> None:
        if isinstance(n, ast.BinOp) and isinstance(n.op, ast.BitOr):
            split(n.left)
            split(n.right)
        else:
            parts.append(n)

    split(node)
    if (
        len(parts) == 1
        and isinstance(node, ast.Subscript)
        and _dotted(node.value) in ("Optional", "typing.Optional")
    ):
        parts = [node.slice]
        optional = True
    rest = [p for p in parts if not (isinstance(p, ast.Constant) and p.value is None)]
    optional = optional or len(rest) != len(parts)
    if len(rest) != 1:
        return None, optional
    n = rest[0]
    if isinstance(n, ast.Subscript):
        base = _dotted(n.value)
        if base in ("Literal", "typing.Literal"):
            elts = n.slice.elts if isinstance(n.slice, ast.Tuple) else [n.slice]
            values = [e.value for e in elts if isinstance(e, ast.Constant)]
            if len(values) != len(elts):
                return None, optional
            if all(isinstance(v, str) for v in values):
                return "str", optional
            if all(isinstance(v, int) and not isinstance(v, bool) for v in values):
                return "int", optional
            return None, optional
        kind = _NAMES.get(base or "")
        if kind == "list" and _dotted(n.slice) == "str":
            return "list_str", optional
        return (kind if kind in ("list", "dict") else None), optional
    return _NAMES.get(_dotted(n) or ""), optional


def _value_kind(value: Any) -> str:
    if value is None:
        return "null"
    if isinstance(value, bool):
        return "bool"
    if isinstance(value, int):
        return "int"
    if isinstance(value, float):
        return "float"
    if isinstance(value, str):
        return "str"
    if isinstance(value, list):
        items = cast("list[Any]", value)
        return "list_str" if all(isinstance(v, str) for v in items) else "list"
    return "dict"


def _literal_fits(value_kind: str, kind: str) -> bool:
    if value_kind == kind:
        return True
    return (value_kind, kind) in {
        ("int", "float"),
        ("str", "path"),
        ("list_str", "list"),
        ("list", "list_str"),  # an empty list
    }


def _param_kind(p: Mapping[str, Any]) -> tuple[str | None, bool]:
    kind, optional = annotation_kind(p.get("type"))
    if p.get("structure") == "dataclass":
        return "dict", optional
    if p.get("structure") == "enum":
        constraints = cast("Mapping[str, Any]", p.get("constraints") or {})
        options = cast("list[Any]", constraints.get("options") or [])
        kinds = {_value_kind(o) for o in options}
        return (kinds.pop() if len(kinds) == 1 else None), optional
    return kind, optional


# ------------------------------------------------------------ descriptors
def _check_number(value: Any) -> bool:
    return isinstance(value, int | float) and not isinstance(value, bool) and math.isfinite(value)


def _check_param(p: Any, pp: str, err: Err, *, field: bool, depth: int = 0) -> str | None:
    """Problems of one parameter (or dataclass field); returns its name."""
    if not isinstance(p, dict):
        err("INVALID_ARGUMENT", pp, "a parameter must be an object")
        return None
    p = cast("dict[str, Any]", p)
    for k in sorted(set(p) - (_FIELD_KEYS if field else _PARAM_KEYS)):
        err("UNKNOWN_KEY", f"{pp}.{k}", f"unknown key {k!r}")
    name = p.get("name")
    if not isinstance(name, str) or not name.isidentifier():
        err("INVALID_ARGUMENT", f"{pp}.name", "parameter name must be a Python identifier")
        name = None
    if not field and p.get("kind") not in PARAMETER_KINDS:
        err("INVALID_ARGUMENT", f"{pp}.kind", f"kind is one of {', '.join(PARAMETER_KINDS)}")
    if not isinstance(p.get("required"), bool):
        err("INVALID_ARGUMENT", f"{pp}.required", "required must be true or false")
    if not isinstance(p.get("type"), str):
        err("INVALID_ARGUMENT", f"{pp}.type", "type must be a string (an annotation as text)")
    for key in ("secret", "default_known"):
        if key in p and not isinstance(p[key], bool):
            err("INVALID_ARGUMENT", f"{pp}.{key}", f"{key} must be true or false")
    if "intent" in p and p["intent"] not in INTENTS:
        err("INVALID_ARGUMENT", f"{pp}.intent", f"intent is one of {', '.join(INTENTS)}")
    if "widget" in p and str(p["widget"]) not in contracts():
        err("NOT_FOUND", f"{pp}.widget", f"{p['widget']!r} is not a component type")
    if "structure" in p and p["structure"] not in STRUCTURES:
        err("INVALID_ARGUMENT", f"{pp}.structure", f"structure is one of {', '.join(STRUCTURES)}")
    if "constraints" in p:
        _check_constraints(p["constraints"], f"{pp}.constraints", err)
    if "fields" in p:
        fields = p["fields"]
        if p.get("structure") != "dataclass":
            err("NOT_ALLOWED", f"{pp}.fields", "fields describe a dataclass (structure dataclass)")
        if depth >= _MAX_FIELD_DEPTH:
            err("LIMIT", f"{pp}.fields", f"dataclasses nested deeper than {_MAX_FIELD_DEPTH}")
        elif not isinstance(fields, list):
            err("INVALID_ARGUMENT", f"{pp}.fields", "fields must be a list")
        else:
            seen: set[str] = set()
            for j, f in enumerate(cast("list[Any]", fields)):
                fname = _check_param(f, f"{pp}.fields[{j}]", err, field=True, depth=depth + 1)
                if fname in seen:
                    err("DUPLICATE", f"{pp}.fields[{j}].name", f"field {fname!r} is listed twice")
                if fname:
                    seen.add(fname)
    return name


def _check_constraints(c: Any, path: str, err: Err) -> None:
    if not isinstance(c, dict):
        err("INVALID_ARGUMENT", path, "constraints must be an object")
        return
    c = cast("dict[str, Any]", c)
    for k in sorted(set(c) - _CONSTRAINT_KEYS):
        err("UNKNOWN_KEY", f"{path}.{k}", f"unknown key {k!r}")
    for k in ("min", "max"):
        if k in c and not _check_number(c[k]):
            err("INVALID_ARGUMENT", f"{path}.{k}", f"{k} must be a finite number")
    for k in ("min_length", "max_length"):
        v = c.get(k)
        if k in c and (not isinstance(v, int) or isinstance(v, bool) or v < 0):
            err("INVALID_ARGUMENT", f"{path}.{k}", f"{k} must be an integer >= 0")
    if "options" in c:
        opts = c["options"]
        if not isinstance(opts, list) or not all(
            v is None or isinstance(v, str | bool) or _check_number(v)
            for v in cast("list[Any]", opts)
        ):
            err("INVALID_ARGUMENT", f"{path}.options", "options must be a list of JSON scalars")


def _check_function(f: dict[str, Any], fp: str, err: Err) -> None:
    for k in sorted(set(f) - _FUNCTION_KEYS):
        err("UNKNOWN_KEY", f"{fp}.{k}", f"unknown key {k!r}")
    if not isinstance(f.get("module"), str) or not _DOTTED.fullmatch(f["module"]):
        err("INVALID_ARGUMENT", f"{fp}.module", "module must be a dotted Python module name")
    if not isinstance(f.get("callable"), str) or not f["callable"].isidentifier():
        err("INVALID_ARGUMENT", f"{fp}.callable", "callable must be a Python identifier")
    if f.get("execution") not in EXECUTIONS:
        err("INVALID_ARGUMENT", f"{fp}.execution", f"execution is one of {', '.join(EXECUTIONS)}")
    for key in ("source_digest", "signature_fingerprint"):
        if key in f and (not isinstance(f[key], str) or not _HEX64.fullmatch(f[key])):
            err("INVALID_ARGUMENT", f"{fp}.{key}", f"{key} must be 64 lowercase hex digits")
    if "discovery" in f and f["discovery"] not in DISCOVERY:
        err("INVALID_ARGUMENT", f"{fp}.discovery", f"discovery is one of {', '.join(DISCOVERY)}")
    if "override" in f and not isinstance(f["override"], bool):
        err("INVALID_ARGUMENT", f"{fp}.override", "override must be true or false")
    if "description" in f and not isinstance(f["description"], str):
        err("INVALID_ARGUMENT", f"{fp}.description", "description must be a string")
    if "origin" in f:
        o = f["origin"]
        ok = isinstance(o, dict) and set(cast("dict[str, Any]", o)) == {"path", "line"}
        if ok:
            o = cast("dict[str, Any]", o)
            path, line = o["path"], o["line"]
            ok = (
                isinstance(path, str)
                and bool(path)
                and not path.startswith("/")
                and "\\" not in path
                and ".." not in path.split("/")
                and isinstance(line, int)
                and not isinstance(line, bool)
                and line >= 1
            )
        if not ok:
            err(
                "INVALID_ARGUMENT",
                f"{fp}.origin",
                "origin is {path: a project-relative POSIX path, line: an integer >= 1}",
            )


# --------------------------------------------------------------- bindings
def check_bindings(
    doc: Mapping[str, Any], nodes: Mapping[str, Mapping[str, Mapping[str, Any]]]
) -> list[Diagnostic]:
    """Problems of ``doc["functions"]`` and ``doc["bindings"]``; ``nodes`` maps
    page id -> node id -> node (from the structural validation)."""
    diags: list[Diagnostic] = []

    def err(
        code: str, path: str, msg: str, node: str | None = None, severity: str = "error"
    ) -> None:
        diags.append(Diagnostic(code, path, msg, node, severity))

    functions: dict[str, Mapping[str, Any]] = {}
    for i, f in enumerate(cast("list[Any]", doc.get("functions") or [])):
        fp = f"$.functions[{i}]"
        if not isinstance(f, dict):
            err("INVALID_ARGUMENT", fp, "a function descriptor must be an object")
            continue
        f = cast("dict[str, Any]", f)
        fid = f.get("id")
        if not isinstance(fid, str) or not _ID.fullmatch(fid):
            err(
                "INVALID_ARGUMENT", f"{fp}.id", "function id must match [A-Za-z][A-Za-z0-9_-]{0,63}"
            )
            continue
        if fid in functions:
            err("DUPLICATE", f"{fp}.id", f"function id {fid!r} is used twice")
        functions[fid] = f
        _check_function(f, fp, err)
        params = f.get("parameters")
        if not isinstance(params, list):
            err("INVALID_ARGUMENT", f"{fp}.parameters", "parameters must be a list")
            continue
        names: set[str] = set()
        for j, p in enumerate(cast("list[Any]", params)):
            pp = f"{fp}.parameters[{j}]"
            name = _check_param(p, pp, err, field=False)
            if name in names:
                err("DUPLICATE", f"{pp}.name", f"parameter {name!r} is listed twice")
            elif name:
                names.add(name)

    routes = {str(p.get("route")) for p in _objs(doc.get("pages"))}
    bound: set[str] = set()
    for i, b in enumerate(cast("list[Any]", doc.get("bindings") or [])):
        bp = f"$.bindings[{i}]"
        if not isinstance(b, dict):
            err("INVALID_ARGUMENT", bp, "a binding must be an object")
            continue
        b = cast("dict[str, Any]", b)
        for k in sorted(set(b) - _BINDING_KEYS):
            err("UNKNOWN_KEY", f"{bp}.{k}", f"unknown key {k!r}")
        bid = b.get("id")
        if not isinstance(bid, str) or not _ID.fullmatch(bid):
            err("INVALID_ARGUMENT", f"{bp}.id", "binding id must match [A-Za-z][A-Za-z0-9_-]{0,63}")
            continue
        if bid in bound:
            err("DUPLICATE", f"{bp}.id", f"binding id {bid!r} is used twice")
        bound.add(bid)
        page_nodes = nodes.get(str(b.get("page")))
        if page_nodes is None:
            err("NOT_FOUND", f"{bp}.page", f"no page {b.get('page')!r}")
            continue
        _check_trigger(b.get("trigger"), f"{bp}.trigger", page_nodes, err)
        f = functions.get(str(b.get("function")))
        if f is None:
            err("NOT_FOUND", f"{bp}.function", f"no function {b.get('function')!r}")
            continue
        _check_arguments(b, bp, f, page_nodes, doc, err)
        _check_outputs(b, bp, page_nodes, doc, routes, err)
        if b.get("concurrency", "single_flight") not in CONCURRENCY:
            err(
                "INVALID_ARGUMENT",
                f"{bp}.concurrency",
                f"concurrency is one of {', '.join(CONCURRENCY)}",
            )
        _check_states(b, bp, f, page_nodes, err)
    return diags


def _check_trigger(
    trig: Any, path: str, page_nodes: Mapping[str, Mapping[str, Any]], err: Err
) -> None:
    if isinstance(trig, dict) and set(cast("dict[str, Any]", trig)) == {"lifecycle"}:
        if cast("dict[str, Any]", trig)["lifecycle"] != "page_build":
            err("INVALID_ARGUMENT", f"{path}.lifecycle", "the only lifecycle trigger is page_build")
        return
    if not isinstance(trig, dict) or set(cast("dict[str, Any]", trig)) != {"node", "event"}:
        err("INVALID_ARGUMENT", path, 'trigger is {node, event} or {lifecycle: "page_build"}')
        return
    trig = cast("dict[str, Any]", trig)
    _check_event(trig, path, page_nodes, err)


def _check_event(
    ref: Mapping[str, Any], path: str, page_nodes: Mapping[str, Mapping[str, Any]], err: Err
) -> None:
    tn = page_nodes.get(str(ref["node"]))
    if tn is None:
        err("NOT_FOUND", f"{path}.node", f"no node {ref['node']!r} on this page")
    elif ref["event"] not in _events_of(str(tn["type"])):
        err(
            "NOT_ALLOWED",
            f"{path}.event",
            f"{tn['type']} has no event {ref['event']!r}",
            str(ref["node"]),
        )


def _check_arguments(
    b: Mapping[str, Any],
    bp: str,
    f: Mapping[str, Any],
    page_nodes: Mapping[str, Mapping[str, Any]],
    doc: Mapping[str, Any],
    err: Err,
) -> None:
    params = {str(p.get("name")): p for p in _objs(f.get("parameters"))}
    args = b.get("arguments")
    if not isinstance(args, dict):
        err("INVALID_ARGUMENT", f"{bp}.arguments", "arguments must be an object")
        return
    args = cast("dict[str, Any]", args)
    for name in sorted(args):
        ap = f"{bp}.arguments.{name}"
        if name not in params:
            err("NOT_FOUND", ap, f"{f.get('callable')} has no parameter {name!r}")
        elif name == CONTEXT_PARAMETER:
            err("NOT_ALLOWED", ap, "ctx receives the call context; it is never bound")
        elif params[name].get("kind") in ("var_positional", "var_keyword"):
            err("UNSUPPORTED", ap, "variadic parameters need a wrapper function")
        ok = _check_source(args[name], ap, page_nodes, doc, err, params.get(name))
        if ok and name in params:
            _check_type(args[name], ap, params[name], page_nodes, err)
    for name, p in params.items():
        if (
            p.get("required")
            and name not in args
            and name != CONTEXT_PARAMETER
            and p.get("kind") not in ("var_positional", "var_keyword")
        ):
            err(
                "MISSING",
                f"{bp}.arguments",
                f"required parameter {name!r} of {f.get('callable')} is not bound",
            )


def _check_target(
    ref: Any,
    path: str,
    keys: set[str],
    page_nodes: Mapping[str, Mapping[str, Any]],
    err: Err,
    *,
    output: bool = False,
) -> Mapping[str, Any] | None:
    """A {node, property, ...} reference: its node, or None (reported). An
    ``output`` may name the pseudo-property ``log`` of an append-only
    component (:data:`APPEND_TYPES`): each value becomes one record."""
    if not isinstance(ref, dict) or not {"node", "property"} <= set(cast("dict[str, Any]", ref)):
        err("INVALID_ARGUMENT", path, "expected {node, property}")
        return None
    ref = cast("dict[str, Any]", ref)
    for k in sorted(set(ref) - keys):
        err("UNKNOWN_KEY", f"{path}.{k}", f"unknown key {k!r}")
    n = page_nodes.get(str(ref["node"]))
    if n is None:
        err("NOT_FOUND", f"{path}.node", f"no node {ref['node']!r} on this page")
        return None
    if output and ref["property"] == APPEND_TYPES.get(str(n["type"])):
        return n
    if ref["property"] not in _props_of(str(n["type"])):
        err(
            "NOT_FOUND",
            f"{path}.property",
            f"{n['type']} has no prop {ref['property']!r}",
            str(ref["node"]),
        )
        return None
    return n


def _check_path(p: Any, path: str, err: Err) -> None:
    if not isinstance(p, list) or not all(
        (isinstance(x, str) and x != "") or (isinstance(x, int) and not isinstance(x, bool))
        for x in cast("list[Any]", p)
    ):
        err("INVALID_ARGUMENT", path, "path is a list of keys (strings) and indexes (integers)")


def _check_outputs(
    b: Mapping[str, Any],
    bp: str,
    page_nodes: Mapping[str, Mapping[str, Any]],
    doc: Mapping[str, Any],
    routes: set[str],
    err: Err,
) -> None:
    res = b.get("result")
    if res is not None:
        ok = _check_target(
            res, f"{bp}.result", {"node", "property", "path"}, page_nodes, err, output=True
        )
        if ok is not None and "path" in res:
            _check_path(res["path"], f"{bp}.result.path", err)
    outs = b.get("outputs")
    if outs is None:
        return
    if not isinstance(outs, list):
        err("INVALID_ARGUMENT", f"{bp}.outputs", "outputs must be a list")
        return
    for j, o in enumerate(cast("list[Any]", outs)):
        op = f"{bp}.outputs[{j}]"
        kind = cast("dict[str, Any]", o).get("kind") if isinstance(o, dict) else None
        if kind == "component":
            node = _check_target(
                o, op, {"kind", "node", "property", "path"}, page_nodes, err, output=True
            )
            if node is not None and "path" in o:
                _check_path(o["path"], f"{op}.path", err)
        elif kind == "state":
            o = cast("dict[str, Any]", o)
            for k in sorted(set(o) - {"kind", "key", "path"}):
                err("UNKNOWN_KEY", f"{op}.{k}", f"unknown key {k!r}")
            if o.get("key") not in (doc.get("state") or {}):
                err("NOT_FOUND", f"{op}.key", f"no state {o.get('key')!r}")
            if "path" in o:
                _check_path(o["path"], f"{op}.path", err)
        elif kind == "notify":
            o = cast("dict[str, Any]", o)
            for k in sorted(set(o) - {"kind", "level"}):
                err("UNKNOWN_KEY", f"{op}.{k}", f"unknown key {k!r}")
            if "level" in o and o["level"] not in NOTIFY_LEVELS:
                err(
                    "INVALID_ARGUMENT", f"{op}.level", f"level is one of {', '.join(NOTIFY_LEVELS)}"
                )
        elif kind == "navigate":
            o = cast("dict[str, Any]", o)
            for k in sorted(set(o) - {"kind", "route"}):
                err("UNKNOWN_KEY", f"{op}.{k}", f"unknown key {k!r}")
            route = o.get("route")
            if not isinstance(route, str) or not _ROUTE.fullmatch(route):
                err("INVALID_ARGUMENT", f"{op}.route", "route must look like / or /name/sub")
            elif route not in routes:
                err("NOT_FOUND", f"{op}.route", f"no page has the route {route!r}")
        else:
            err(
                "INVALID_ARGUMENT",
                op,
                "an output is an object with kind component, state, notify or navigate",
            )


def _check_states(
    b: Mapping[str, Any],
    bp: str,
    f: Mapping[str, Any],
    page_nodes: Mapping[str, Mapping[str, Any]],
    err: Err,
) -> None:
    """loading, progress, error and cancel of a binding."""
    if "loading" in b:
        lo = b["loading"]
        if not isinstance(lo, dict) or set(cast("dict[str, Any]", lo)) != {"node"}:
            err("INVALID_ARGUMENT", f"{bp}.loading", "loading is {node}")
        else:
            nid = str(cast("dict[str, Any]", lo)["node"])
            n = page_nodes.get(nid)
            if n is None:
                err("NOT_FOUND", f"{bp}.loading.node", f"no node {nid!r} on this page")
            elif not {"loading", "disabled"} & set(_props_of(str(n["type"]))):
                err(
                    "NOT_ALLOWED",
                    f"{bp}.loading.node",
                    f"{n['type']} has neither a loading nor a disabled prop",
                    nid,
                )
    if "progress" in b:
        _check_target(b["progress"], f"{bp}.progress", {"node", "property"}, page_nodes, err)
        if f.get("execution") not in ("generator", "async_generator"):
            err(
                "NOT_ALLOWED",
                f"{bp}.progress",
                "progress comes from the items of a generator; this function is not one",
            )
    if "error" in b:
        e = b["error"]
        kind = cast("dict[str, Any]", e).get("kind") if isinstance(e, dict) else None
        if kind == "notify":
            for k in sorted(set(cast("dict[str, Any]", e)) - {"kind"}):
                err("UNKNOWN_KEY", f"{bp}.error.{k}", f"unknown key {k!r}")
        elif kind == "component":
            _check_target(e, f"{bp}.error", {"kind", "node", "property"}, page_nodes, err)
        else:
            err(
                "INVALID_ARGUMENT",
                f"{bp}.error",
                "error is {kind: notify} or {kind: component, node, property}",
            )
    if "cancel" in b:
        c = b["cancel"]
        if not isinstance(c, dict) or set(cast("dict[str, Any]", c)) != {"node", "event"}:
            err("INVALID_ARGUMENT", f"{bp}.cancel", "cancel is {node, event}")
        else:
            _check_event(cast("dict[str, Any]", c), f"{bp}.cancel", page_nodes, err)


def _check_source(
    src: Any,
    path: str,
    page_nodes: Mapping[str, Mapping[str, Any]],
    doc: Mapping[str, Any],
    outer: Err,
    param: Mapping[str, Any] | None,
    depth: int = 0,
) -> bool:
    """Problems of one source; True when its shape is valid."""
    if not isinstance(src, dict) or cast("dict[str, Any]", src).get("kind") not in SOURCE_KINDS:
        outer(
            "INVALID_ARGUMENT",
            path,
            f"a source is an object with kind one of {', '.join(SOURCE_KINDS)}",
        )
        return False
    src = cast("dict[str, Any]", src)
    problems = 0

    def err(*args: Any) -> None:  # counts this source's problems
        nonlocal problems
        problems += 1
        outer(*args)

    kind = src["kind"]
    allowed = {
        "literal": {"kind", "value"},
        "component": {"kind", "node", "property", "transform"},
        "state": {"kind", "name", "transform"},
        "event": {"kind", "path", "transform"},
        "selection": {"kind", "node", "path", "transform"},
        "fields": {"kind", "fields"},
    }[kind]
    for k in sorted(set(src) - allowed):
        err("UNKNOWN_KEY", f"{path}.{k}", f"unknown key {k!r}")
    if kind == "literal" and "value" not in src:
        err("MISSING", f"{path}.value", "a literal source needs value (null means unset)")
    if kind in ("component", "selection"):
        n = page_nodes.get(str(src.get("node")))
        if n is None:
            err("NOT_FOUND", f"{path}.node", f"no node {src.get('node')!r} on this page")
        elif kind == "component" and src.get("property") not in _props_of(str(n["type"])):
            err(
                "NOT_FOUND",
                f"{path}.property",
                f"{n['type']} has no prop {src.get('property')!r}",
                str(src.get("node")),
            )
        elif kind == "selection":
            from .. import ui

            cls = getattr(ui, str(n["type"]), None)
            if not (isinstance(cls, type) and issubclass(cls, ui.TableComponent)):
                err("NOT_ALLOWED", f"{path}.node", f"{n['type']} has no row selection")
    if kind == "state" and src.get("name") not in (doc.get("state") or {}):
        err("NOT_FOUND", f"{path}.name", f"no state {src.get('name')!r}")
    if kind in ("event", "selection"):
        p = src.get("path")
        if not isinstance(p, list) or not all(
            isinstance(x, str) and x.isidentifier() for x in cast("list[Any]", p)
        ):
            err("INVALID_ARGUMENT", f"{path}.path", "path is a list of identifiers")
    if "transform" in src:
        t = src["transform"]
        if not isinstance(t, dict):
            err("INVALID_ARGUMENT", f"{path}.transform", "transform is {path?, convert?}")
        else:
            t = cast("dict[str, Any]", t)
            for k in sorted(set(t) - _TRANSFORM_KEYS):
                err("UNKNOWN_KEY", f"{path}.transform.{k}", f"unknown key {k!r}")
            if "path" in t:
                _check_path(t["path"], f"{path}.transform.path", err)
            if "convert" in t and t["convert"] not in CONVERSIONS:
                err(
                    "INVALID_ARGUMENT",
                    f"{path}.transform.convert",
                    f"convert is one of {', '.join(CONVERSIONS)}",
                )
    if kind == "fields":
        _check_fields_source(src, path, page_nodes, doc, outer, param, depth)
    return problems == 0


def _check_fields_source(
    src: Mapping[str, Any],
    path: str,
    page_nodes: Mapping[str, Mapping[str, Any]],
    doc: Mapping[str, Any],
    err: Err,
    param: Mapping[str, Any] | None,
    depth: int,
) -> None:
    fields = src.get("fields")
    if param is None or param.get("structure") != "dataclass":
        err(
            "NOT_ALLOWED", path, "a fields source fills a dataclass parameter (structure dataclass)"
        )
        return
    if not isinstance(fields, dict) or depth >= _MAX_FIELD_DEPTH:
        err("INVALID_ARGUMENT", f"{path}.fields", "fields maps field names to sources")
        return
    declared = {str(x.get("name")): x for x in _objs(param.get("fields"))}
    fields = cast("dict[str, Any]", fields)
    for name in sorted(fields):
        fp = f"{path}.fields.{name}"
        if name not in declared:
            err("NOT_FOUND", fp, f"{param.get('type')} has no field {name!r}")
            continue
        if _check_source(fields[name], fp, page_nodes, doc, err, declared[name], depth + 1):
            _check_type(fields[name], fp, declared[name], page_nodes, err)
    for name, x in declared.items():
        if x.get("required") and name not in fields:
            err("MISSING", f"{path}.fields", f"required field {name!r} is not bound")


def _check_type(
    src: Mapping[str, Any],
    path: str,
    param: Mapping[str, Any],
    page_nodes: Mapping[str, Mapping[str, Any]],
    err: Err,
) -> None:
    """``TYPE_MISMATCH``: an error when the source's value kind cannot be the
    parameter's annotation; a warning when the annotation is not resolved
    statically (the value is then checked only when the function runs)."""
    kind = src["kind"]
    if kind == "fields":
        return
    want, optional = _param_kind(param)
    transform = cast("Mapping[str, Any]", src.get("transform") or {})
    if want is None:
        ann = str(param.get("type") or "")
        if ann and ann not in ("Any", "object", "typing.Any"):
            err(
                "TYPE_MISMATCH",
                path,
                f"the annotation {ann!r} is not resolved statically; the value is not checked",
                None,
                "warning",
            )
        return
    if transform.get("path"):
        return  # a field of the value: its kind is not known statically
    if "convert" in transform:
        got = {"int": "int", "float": "float", "str": "str", "bool": "bool", "date": "date"}[
            str(transform["convert"])
        ]
        if not _literal_fits(got, want):
            err("TYPE_MISMATCH", path, f"converted to {got}, but {param.get('name')} is {want}")
        return
    if kind == "literal":
        vk = _value_kind(src.get("value"))
        if vk == "null":
            if not optional and param.get("required"):
                err(
                    "TYPE_MISMATCH",
                    path,
                    f"null (unset) for {param.get('name')}, which is not optional",
                )
        elif not _literal_fits(vk, want):
            err("TYPE_MISMATCH", path, f"a {vk} literal for {param.get('name')} ({want})")
        return
    if kind == "component":
        n = page_nodes[str(src["node"])]
        pk = _props_of(str(n["type"])).get(str(src["property"]))
        if pk is not None and pk not in _ACCEPTS.get(want, set()):
            err(
                "TYPE_MISMATCH",
                path,
                f"{n['type']}.{src['property']} is a {pk} prop; {param.get('name')} is {want}",
                str(src["node"]),
            )
        return
    if kind == "selection" and want not in ("list", "list_str"):
        err("TYPE_MISMATCH", path, f"a selection is a list; {param.get('name')} is {want}")
