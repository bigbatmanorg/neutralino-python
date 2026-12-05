"""Functions and bindings of a design document (spec 06): validation of the
descriptors and of every binding against the page's nodes, the contracts'
events and props, and the function's parameters. Code generation for them is
in ``generator.py``; there is no runtime interpreter."""

from __future__ import annotations

import re
from collections.abc import Mapping
from typing import Any, cast

from .design import Diagnostic, _objs, contracts  # pyright: ignore[reportPrivateUsage]

__all__ = ["EXECUTIONS", "PARAMETER_KINDS", "SOURCE_KINDS", "check_bindings"]

_ID = re.compile(r"[A-Za-z][A-Za-z0-9_-]{0,63}")
_DOTTED = re.compile(r"[A-Za-z_][A-Za-z0-9_]*(?:\.[A-Za-z_][A-Za-z0-9_]*)*")
EXECUTIONS = ("sync", "async", "generator", "async_generator")
PARAMETER_KINDS = (
    "positional_only",
    "positional_or_keyword",
    "keyword_only",
    "var_positional",
    "var_keyword",
)
SOURCE_KINDS = ("literal", "component", "state", "event", "selection")
CONCURRENCY = ("single_flight", "latest_wins", "parallel")
_FUNCTION_KEYS = {
    "id",
    "module",
    "callable",
    "execution",
    "parameters",
    "returns",
    "source_digest",
    "description",
}
_PARAM_KEYS = {"name", "kind", "type", "required", "default", "secret"}
_BINDING_KEYS = {"id", "page", "trigger", "function", "arguments", "result", "concurrency"}


def _props_of(ctype: str) -> set[str]:
    c = contracts().get(ctype) or {}
    return {p["name"] for p in _objs(c.get("props"))}


def _events_of(ctype: str) -> set[str]:
    c = contracts().get(ctype) or {}
    return {e["name"] for e in _objs(c.get("events"))}


def check_bindings(
    doc: Mapping[str, Any], nodes: Mapping[str, Mapping[str, Mapping[str, Any]]]
) -> list[Diagnostic]:
    """Problems of ``doc["functions"]`` and ``doc["bindings"]``; ``nodes`` maps
    page id -> node id -> node (from the structural validation)."""
    diags: list[Diagnostic] = []

    def err(code: str, path: str, msg: str, node: str | None = None) -> None:
        diags.append(Diagnostic(code, path, msg, node))

    functions: dict[str, Mapping[str, Any]] = {}
    for i, f in enumerate(cast("list[Any]", doc.get("functions") or [])):
        fp = f"$.functions[{i}]"
        if not isinstance(f, dict):
            err("INVALID_ARGUMENT", fp, "a function descriptor must be an object")
            continue
        f = cast("dict[str, Any]", f)
        for k in sorted(set(f) - _FUNCTION_KEYS):
            err("UNKNOWN_KEY", f"{fp}.{k}", f"unknown key {k!r}")
        fid = f.get("id")
        if not isinstance(fid, str) or not _ID.fullmatch(fid):
            err(
                "INVALID_ARGUMENT", f"{fp}.id", "function id must match [A-Za-z][A-Za-z0-9_-]{0,63}"
            )
            continue
        if fid in functions:
            err("DUPLICATE", f"{fp}.id", f"function id {fid!r} is used twice")
        functions[fid] = f
        if not isinstance(f.get("module"), str) or not _DOTTED.fullmatch(f["module"]):
            err("INVALID_ARGUMENT", f"{fp}.module", "module must be a dotted Python module name")
        if not isinstance(f.get("callable"), str) or not f["callable"].isidentifier():
            err("INVALID_ARGUMENT", f"{fp}.callable", "callable must be a Python identifier")
        if f.get("execution") not in EXECUTIONS:
            err(
                "INVALID_ARGUMENT",
                f"{fp}.execution",
                f"execution is one of {', '.join(EXECUTIONS)}",
            )
        params = f.get("parameters")
        if not isinstance(params, list):
            err("INVALID_ARGUMENT", f"{fp}.parameters", "parameters must be a list")
            continue
        names: set[str] = set()
        for j, p in enumerate(cast("list[Any]", params)):
            pp = f"{fp}.parameters[{j}]"
            if not isinstance(p, dict):
                err("INVALID_ARGUMENT", pp, "a parameter must be an object")
                continue
            p = cast("dict[str, Any]", p)
            for k in sorted(set(p) - _PARAM_KEYS):
                err("UNKNOWN_KEY", f"{pp}.{k}", f"unknown key {k!r}")
            name = p.get("name")
            if not isinstance(name, str) or not name.isidentifier():
                err("INVALID_ARGUMENT", f"{pp}.name", "parameter name must be a Python identifier")
            elif name in names:
                err("DUPLICATE", f"{pp}.name", f"parameter {name!r} is listed twice")
            else:
                names.add(name)
            if p.get("kind") not in PARAMETER_KINDS:
                err(
                    "INVALID_ARGUMENT", f"{pp}.kind", f"kind is one of {', '.join(PARAMETER_KINDS)}"
                )
            if not isinstance(p.get("required"), bool):
                err("INVALID_ARGUMENT", f"{pp}.required", "required must be true or false")
            if not isinstance(p.get("type"), str):
                err(
                    "INVALID_ARGUMENT",
                    f"{pp}.type",
                    "type must be a string (an annotation as text)",
                )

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
        trig = b.get("trigger")
        if not isinstance(trig, dict) or set(cast("dict[str, Any]", trig)) != {"node", "event"}:
            err("INVALID_ARGUMENT", f"{bp}.trigger", "trigger is {node, event}")
        else:
            trig = cast("dict[str, Any]", trig)
            tn = page_nodes.get(str(trig["node"]))
            if tn is None:
                err("NOT_FOUND", f"{bp}.trigger.node", f"no node {trig['node']!r} on this page")
            elif trig["event"] not in _events_of(str(tn["type"])):
                err(
                    "NOT_ALLOWED",
                    f"{bp}.trigger.event",
                    f"{tn['type']} has no event {trig['event']!r}",
                    str(trig["node"]),
                )
        f = functions.get(str(b.get("function")))
        if f is None:
            err("NOT_FOUND", f"{bp}.function", f"no function {b.get('function')!r}")
            continue
        params = {str(p.get("name")): p for p in _objs(f.get("parameters"))}
        args = b.get("arguments")
        if not isinstance(args, dict):
            err("INVALID_ARGUMENT", f"{bp}.arguments", "arguments must be an object")
            continue
        args = cast("dict[str, Any]", args)
        for name in sorted(args):
            if name not in params:
                err(
                    "NOT_FOUND",
                    f"{bp}.arguments.{name}",
                    f"{f.get('callable')} has no parameter {name!r}",
                )
            elif params[name].get("kind") in ("var_positional", "var_keyword"):
                err(
                    "UNSUPPORTED",
                    f"{bp}.arguments.{name}",
                    "variadic parameters need a wrapper function",
                )
            _check_source(args[name], f"{bp}.arguments.{name}", page_nodes, doc, err)
        for name, p in params.items():
            if (
                p.get("required")
                and name not in args
                and p.get("kind") not in ("var_positional", "var_keyword")
            ):
                err(
                    "MISSING",
                    f"{bp}.arguments",
                    f"required parameter {name!r} of {f.get('callable')} is not bound",
                )
        res = b.get("result")
        if res is not None:
            if not isinstance(res, dict) or not {"node", "property"} <= set(
                cast("dict[str, Any]", res)
            ):
                err("INVALID_ARGUMENT", f"{bp}.result", "result is {node, property[, path]}")
            else:
                res = cast("dict[str, Any]", res)
                rn = page_nodes.get(str(res["node"]))
                if rn is None:
                    err("NOT_FOUND", f"{bp}.result.node", f"no node {res['node']!r} on this page")
                elif res["property"] not in _props_of(str(rn["type"])):
                    err(
                        "NOT_FOUND",
                        f"{bp}.result.property",
                        f"{rn['type']} has no prop {res['property']!r}",
                        str(res["node"]),
                    )
        if b.get("concurrency", "single_flight") not in CONCURRENCY:
            err(
                "INVALID_ARGUMENT",
                f"{bp}.concurrency",
                f"concurrency is one of {', '.join(CONCURRENCY)}",
            )
    return diags


def _check_source(
    src: Any,
    path: str,
    page_nodes: Mapping[str, Mapping[str, Any]],
    doc: Mapping[str, Any],
    err: Any,
) -> None:
    if not isinstance(src, dict) or cast("dict[str, Any]", src).get("kind") not in SOURCE_KINDS:
        err(
            "INVALID_ARGUMENT",
            path,
            f"a source is an object with kind one of {', '.join(SOURCE_KINDS)}",
        )
        return
    src = cast("dict[str, Any]", src)
    kind = src["kind"]
    allowed = {
        "literal": {"kind", "value"},
        "component": {"kind", "node", "property"},
        "state": {"kind", "name"},
        "event": {"kind", "path"},
        "selection": {"kind", "node", "path"},
    }[kind]
    for k in sorted(set(src) - allowed):
        err("UNKNOWN_KEY", f"{path}.{k}", f"unknown key {k!r}")
    if kind == "literal" and "value" not in src:
        err("MISSING", f"{path}.value", "a literal source needs value")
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
    if kind == "state" and src.get("name") not in (doc.get("state") or {}):
        err("NOT_FOUND", f"{path}.name", f"no state {src.get('name')!r}")
    if kind in ("event", "selection"):
        p = src.get("path")
        if not isinstance(p, list) or not all(
            isinstance(x, str) and x.isidentifier() for x in cast("list[Any]", p)
        ):
            err("INVALID_ARGUMENT", f"{path}.path", "path is a list of identifiers")
