"""Dynamic function inspection worker (F05): runs in its own process.

``python -I -m neutralino.development._inspect_worker ROOT REL MODULE``
imports ``MODULE`` (the file ``REL`` below ``ROOT``) and writes one JSON
object to its original standard output: the top-level functions defined in
that module with their signatures as ``inspect`` sees them. Importing runs
the module's code: this is only started after the user approved it, by
``discovery.inspect_dynamic``, which owns the process group, bounds the
output and kills the worker on timeout. A separate process is not a
sandbox: the code runs with the user's rights.

Standard library only: the worker must not depend on what the user's
environment provides. Anything the module prints goes to standard error.
"""

from __future__ import annotations

import dataclasses
import enum
import importlib
import importlib.util
import inspect
import json
import math
import os
import sys
import types
import typing
from typing import Any

MAX_DOC = 4000
_KINDS = {
    inspect.Parameter.POSITIONAL_ONLY: "positional_only",
    inspect.Parameter.POSITIONAL_OR_KEYWORD: "positional_or_keyword",
    inspect.Parameter.VAR_POSITIONAL: "var_positional",
    inspect.Parameter.KEYWORD_ONLY: "keyword_only",
    inspect.Parameter.VAR_KEYWORD: "var_keyword",
}
_NAMES = {"datetime.date": "date", "datetime.datetime": "datetime", "datetime.time": "time"}


def _json_value(v: Any, depth: int = 0) -> tuple[bool, Any]:
    """(known, value) for JSON data; anything else is not known (never repr-ed)."""
    if depth > 32:
        return False, None
    if v is None or isinstance(v, bool | int | str):
        return True, v
    if isinstance(v, float):
        return (True, v) if math.isfinite(v) else (False, None)
    if isinstance(v, list | tuple):
        out: list[Any] = []
        for x in typing.cast("list[Any]", v):
            ok, y = _json_value(x, depth + 1)
            if not ok:
                return False, None
            out.append(y)
        return True, out
    if isinstance(v, dict):
        d: dict[str, Any] = {}
        for k, x in typing.cast("dict[Any, Any]", v).items():
            ok, y = _json_value(x, depth + 1)
            if not isinstance(k, str) or not ok:
                return False, None
            d[k] = y
        return True, d
    return False, None


def type_text(t: Any) -> str:
    """An annotation as the text static discovery would give for it."""
    if t is inspect.Parameter.empty or t is inspect.Signature.empty:
        return ""
    if isinstance(t, str):
        return t
    if t is type(None) or t is None:
        return "None"
    origin = typing.get_origin(t)
    args = typing.get_args(t)
    if origin is typing.Union or origin is types.UnionType:
        return " | ".join(type_text(a) for a in args)
    if origin is typing.Literal:
        return "Literal[" + ", ".join(json.dumps(a) for a in args) + "]"
    if origin is not None:
        inner = ", ".join("..." if a is Ellipsis else type_text(a) for a in args)
        return f"{type_text(origin)}[{inner}]" if args else type_text(origin)
    if isinstance(t, type):
        return _NAMES.get(f"{t.__module__}.{t.__qualname__}", t.__qualname__)
    return inspect.formatannotation(t)


def _core(t: Any) -> Any:
    """``X`` of ``X | None`` / ``Optional[X]``; else ``t``."""
    if typing.get_origin(t) in (typing.Union, types.UnionType):
        rest = [a for a in typing.get_args(t) if a is not type(None)]
        if len(rest) == 1:
            return rest[0]
    return t


def _structure(p: dict[str, Any], t: Any, module: str, depth: int) -> None:
    core: Any = _core(t)
    if typing.get_origin(core) is typing.Literal:
        p["constraints"] = {"options": list(typing.get_args(core))}
        return
    if not isinstance(core, type) or core.__module__ != module:
        return  # only classes of the inspected module can be constructed by name
    core = typing.cast("type[Any]", core)
    if issubclass(core, enum.Enum):
        values = [m.value for m in core]
        if all(_json_value(v)[0] and not isinstance(v, list | dict) for v in values):
            p["structure"] = "enum"
            p["constraints"] = {"options": values}
    elif dataclasses.is_dataclass(core) and depth < 3:
        try:
            hints = typing.get_type_hints(core)
        except Exception:
            hints = {}
        fields: list[dict[str, Any]] = []
        for f in dataclasses.fields(core):
            ft = hints.get(f.name, f.type)
            item: dict[str, Any] = {"name": f.name, "type": type_text(ft), "required": True}
            if f.default is not dataclasses.MISSING:
                ok, v = _json_value(f.default)
                item["required"] = False
                item["default_known"] = ok
                if ok:
                    item["default"] = v
            elif f.default_factory is not dataclasses.MISSING:
                item["required"] = False
                item["default_known"] = False
            _structure(item, ft, module, depth + 1)
            fields.append(item)
        p["structure"] = "dataclass"
        p["fields"] = fields


def describe(fn: Any, module: str) -> dict[str, Any]:
    target = inspect.unwrap(fn)
    try:
        hints = typing.get_type_hints(target)
    except Exception:
        hints = {}
    sig = inspect.signature(fn)
    params: list[dict[str, Any]] = []
    for p in sig.parameters.values():
        ann = hints.get(p.name, p.annotation)
        item: dict[str, Any] = {
            "name": p.name,
            "kind": _KINDS[p.kind],
            "type": type_text(ann),
            "required": p.default is inspect.Parameter.empty
            and p.kind not in (inspect.Parameter.VAR_POSITIONAL, inspect.Parameter.VAR_KEYWORD),
        }
        if p.default is not inspect.Parameter.empty:
            ok, v = _json_value(p.default)
            item["default_known"] = ok
            if ok:
                item["default"] = v
        if p.kind not in (inspect.Parameter.VAR_POSITIONAL, inspect.Parameter.VAR_KEYWORD):
            _structure(item, ann, module, 0)
        params.append(item)
    if inspect.isasyncgenfunction(target):
        execution = "async_generator"
    elif inspect.iscoroutinefunction(target):
        execution = "async"
    elif inspect.isgeneratorfunction(target):
        execution = "generator"
    else:
        execution = "sync"
    out: dict[str, Any] = {
        "callable": fn.__name__,
        "execution": execution,
        "parameters": params,
        "returns": type_text(hints.get("return", sig.return_annotation)),
        "line": getattr(getattr(target, "__code__", None), "co_firstlineno", 1),
        "wrapped": target is not fn,
    }
    doc = inspect.getdoc(fn)
    if doc:
        out["description"] = doc[:MAX_DOC]
    return out


def inspect_module(root: str, rel: str, name: str) -> dict[str, Any]:
    path = os.path.realpath(os.path.join(root, rel))  # noqa: PTH118 (strings throughout)
    sys.path.insert(0, root)
    try:
        module: Any = None
        if all(part.isidentifier() for part in name.split(".")):
            # As a package module, so its relative imports work.
            spec = importlib.util.find_spec(name)
            if spec is not None and os.path.realpath(spec.origin or "") == path:
                module = importlib.import_module(name)
        if module is None:  # a loose file: load it by path
            spec = importlib.util.spec_from_file_location(name, path)
            if spec is None or spec.loader is None:
                return {"error": f"cannot load {rel}"}
            module = importlib.util.module_from_spec(spec)
            sys.modules[name] = module
            spec.loader.exec_module(module)
    except BaseException as e:  # the module's own error, SystemExit included
        return {"error": f"importing {rel} failed: {type(e).__name__}: {e}"}
    functions: list[dict[str, Any]] = []
    errors: list[str] = []
    members = typing.cast("dict[str, Any]", vars(module))
    for attr, obj in sorted(members.items()):
        if attr.startswith("_") or not inspect.isfunction(obj):
            continue
        if getattr(inspect.unwrap(obj), "__module__", None) != module.__name__:
            continue  # imported from elsewhere
        try:
            functions.append(describe(obj, module.__name__))
        except Exception as e:
            errors.append(f"{attr}: {type(e).__name__}: {e}")
    return {"functions": functions, "errors": errors}


def main(argv: list[str]) -> int:
    # The result goes to the original stdout; everything else (the module's
    # prints included) goes to stderr.
    out = os.fdopen(os.dup(1), "w", encoding="utf-8")
    os.dup2(2, 1)
    sys.stdout = sys.stderr
    if len(argv) != 3:
        result: dict[str, Any] = {"error": "usage: _inspect_worker ROOT REL MODULE"}
    else:
        result = inspect_module(*argv)
    out.write(json.dumps(result, ensure_ascii=False))
    out.flush()
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
