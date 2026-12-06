"""Native Python source emitter (spec 03, "Planner and native source emitter").

:func:`emit_project` turns a validated design document into ordinary Python
source that builds the pages with the real ``neutralino.ui`` classes:

* ``<package>/ui/<page>.py`` (generated): ``ROUTE``, ``TITLE`` and
  ``build()``, which constructs the page tree with ordinary constructors and
  explicit ``parent.add(child, slot=...)``, then registers one event handler
  per binding after every referenced component exists;
* ``<package>/ui/_state.py`` (generated, only when the design has state):
  one ``ui.State`` per design state entry;
* ``<package>/ui/__init__.py`` (generated): ``SETTINGS`` (``ui.Application``
  arguments: main window, theme) and ``register(app)``. The application
  starter constructs ``ui.Application`` itself, because the SDK takes the
  configuration and asset origin from the file that constructs it;
* ``<package>/functions/...`` (starters, user-owned): typed stubs for the
  functions the design names inside ``<package>.functions``. Functions in
  other modules are imported, never stubbed.

Generated code is built from validated data, never from source text found in
the design: values become literals through :func:`literal` (JSON values only),
names through :class:`Names` (valid, non-keyword, collision-free identifiers
derived from stable ids, independent of node order), type annotations only
from a small allow-list re-rendered from the AST, and every module is compiled
(never executed) by :func:`check_compiles`. The output is formatted here, the
way ``ruff format`` formats it, and the generated application never reads the
design file.

Bindings (F05 DESIGN): each binding becomes a ``ui.CallGroup`` with its
policy, a work function ``<id>_work(ctx, event)`` that reads the sources,
calls the function and writes the outputs, and a handler that starts it
(``ui.CallGroup.start`` runs the work outside the event handler, so a click
during a run reaches the policy at once). ``single_flight`` ignores a call
while one runs; ``latest_wins`` cancels the running call (async work is
cancelled, sync work gets ``ctx.cancelled`` and its result is dropped);
``parallel`` runs every call. A result, generator item, progress or error
is written only while the call is current (``CallGroup.current``): a
cancelled or superseded call never updates the page. Generators are closed
when the call stops being current. ``loading`` is set while a call runs and
reset in ``finally`` (or by cancel); a function's ``ctx`` parameter receives
the ``ui.CallContext``.

Limitations (documented, not silently degraded): sync work cannot be killed
(threads are never stopped: cancel only drops its result and sets
``ctx.cancelled``); Enum conversion applies to top-level parameters (a
dataclass field of an Enum type receives the raw value); a selection with a
path reads the table's local ``rows`` (a provider table has none); extra
windows open at the route of their first page; type annotations outside the
allow-list become ``Any`` in starters.
"""

from __future__ import annotations

import ast
import builtins
import copy
import keyword
import math
import re
import sys
from collections.abc import Generator, Iterable, Mapping, Sequence
from contextlib import contextmanager
from dataclasses import dataclass
from typing import Any, cast

from ..errors import ValidationError
from .bindings import APPEND_TYPES
from .bindings import _props_of as _props_of  # pyright: ignore[reportPrivateUsage]
from .design import ASSET_PREFIX, asset_name, asset_refs, walk

__all__ = [
    "Emitted",
    "Names",
    "Source",
    "check_compiles",
    "emit_project",
    "identifier",
    "literal",
]

LINE_LENGTH = 100
_NON_WORD = re.compile(r"\W+", re.ASCII)
_CAMEL = re.compile(r"(?<=[a-z0-9])(?=[A-Z])")
_SAFE_TEXT = re.compile(r"[A-Za-z0-9_./ -]*")
_MAX_DEPTH = 64
_BUILTINS = frozenset(dir(builtins))
_HEADER = "# Generated from the design document. Do not edit: regeneration overwrites this file."


# ---------------------------------------------------------------- literals
@dataclass(frozen=True)
class _Call:
    func: str
    args: tuple[tuple[str | None, _Expr], ...]


@dataclass(frozen=True)
class _List:
    items: tuple[_Expr, ...]


@dataclass(frozen=True)
class _Dict:
    items: tuple[tuple[_Expr, _Expr], ...]


_Expr = str | _Call | _List | _Dict


def _value(value: Any, depth: int = 0) -> _Expr:
    """The expression for a JSON value; anything else is refused."""
    if depth > _MAX_DEPTH:
        raise ValidationError("value nested too deeply")
    if value is None or isinstance(value, bool | int):
        return repr(value)
    if isinstance(value, float):
        if not math.isfinite(value):
            raise ValidationError(f"{value!r} is not a finite number (JSON has no NaN/Infinity)")
        return repr(value).replace("e+", "e")  # 1e+16 -> 1e16, as ruff format writes it
    if isinstance(value, str):
        return _string(value)
    if isinstance(value, list):
        return _List(tuple(_value(v, depth + 1) for v in cast("list[Any]", value)))
    if isinstance(value, dict):
        items: list[tuple[_Expr, _Expr]] = []
        for k, v in cast("dict[Any, Any]", value).items():
            if not isinstance(k, str):
                raise ValidationError("mapping keys must be strings")
            items.append((_string(k), _value(v, depth + 1)))
        return _Dict(tuple(items))
    raise ValidationError(f"{type(value).__name__} is not a JSON value")


def literal(value: Any) -> str:
    """Python source (one line) for a JSON value: None, bool, int, finite
    float, str, list, dict with str keys. Anything else is refused: a design
    holds data, not objects or code."""
    return _flat(_value(value))


def _string(text: str) -> str:
    """A string literal quoted the way ``ruff format`` quotes it: double
    quotes unless the text holds more double than single quotes. Characters
    that are not printable are escaped (``repr`` style)."""
    quote = "'" if text.count('"') > text.count("'") else '"'
    out: list[str] = []
    for ch in text:
        if ch == "\\":
            out.append("\\\\")
        elif ch == quote:
            out.append("\\" + ch)
        elif ch.isprintable():
            out.append(ch)
        else:
            out.append(repr(ch)[1:-1])  # newline, tab, NUL, line separator, lone surrogates
    return quote + "".join(out) + quote


def _flat(e: _Expr) -> str:
    if isinstance(e, str):
        return e
    if isinstance(e, _Call):
        return f"{e.func}({', '.join(f'{k}={_flat(v)}' if k else _flat(v) for k, v in e.args)})"
    if isinstance(e, _List):
        return "[" + ", ".join(_flat(v) for v in e.items) + "]"
    return "{" + ", ".join(f"{_flat(k)}: {_flat(v)}" for k, v in e.items) + "}"


def _render(e: _Expr, depth: int, prefix: str = "", suffix: str = "") -> list[str]:
    """Lines (indented) for ``prefix + e + suffix``, split the way ``ruff
    format`` (stable style) splits at the last bracket: on one line when it
    fits; a single item goes alone between the brackets (split further if
    needed, no trailing comma); call arguments go together on one indented
    line when they fit; otherwise, and always for list and dict displays,
    one item per line with a trailing comma."""
    indent = "    " * depth
    line = indent + prefix + _flat(e) + suffix
    if len(line) <= LINE_LENGTH or isinstance(e, str):
        return [line]
    if isinstance(e, _Call):
        opener, closer = e.func + "(", ")"
        items = [((f"{k}=" if k else ""), v) for k, v in e.args]
    elif isinstance(e, _List):
        opener, closer = "[", "]"
        items = [("", v) for v in e.items]
    else:
        opener, closer = "{", "}"
        items = [(_flat(k) + ": ", v) for k, v in e.items]
    if not items:
        return [line]
    head, tail = indent + prefix + opener, indent + closer + suffix
    if len(items) == 1:
        return [head, *_render(items[0][1], depth + 1, items[0][0]), tail]
    hugged = "    " * (depth + 1) + ", ".join(p + _flat(v) for p, v in items)
    if isinstance(e, _Call) and len(hugged) <= LINE_LENGTH:
        return [head, hugged, tail]
    out = [head]
    for p, v in items:
        out.extend(_render(v, depth + 1, p, ","))
    out.append(tail)
    return out


# ------------------------------------------------------------------- names
def identifier(text: str, *, prefix: str = "n") -> str:
    """A valid snake_case identifier derived from ``text`` (ASCII only); a
    keyword gets a trailing underscore."""
    base = _NON_WORD.sub("_", _CAMEL.sub("_", text)).strip("_").lower() or prefix
    if base[0].isdigit():
        base = f"{prefix}_{base}"
    if keyword.iskeyword(base) or keyword.issoftkeyword(base):
        base = f"{base}_"
    return base


def _check_identifier(name: Any, what: str) -> str:
    if not isinstance(name, str) or not name.isidentifier() or keyword.iskeyword(name):
        raise ValidationError(f"{what} {name!r} is not a usable Python identifier")
    return name


def _check_module(name: Any, what: str) -> str:
    if not isinstance(name, str) or not name:
        raise ValidationError(f"{what} {name!r} is not a dotted Python module name")
    for part in name.split("."):
        _check_identifier(part, f"{what} {name!r}: part")
    return name


def _safe(text: Any) -> str:
    """Text placed in a docstring or comment: only validated id-like text."""
    if not isinstance(text, str) or not _SAFE_TEXT.fullmatch(text):
        raise ValidationError(f"{text!r} cannot appear in generated comments")
    return text


class Names:
    """Allocates identifiers for stable keys in one namespace.

    :meth:`allocate_all` takes every key of a group at once and allocates
    keys whose preferred text already is its identifier first, then the
    rest, each group in sorted key order. A name therefore depends on the
    set of keys and names, never on the order of nodes in the document.
    Collisions (with reserved names, builtins, or each other) get ``_2``,
    ``_3`` ...
    """

    def __init__(self, reserved: Iterable[str] = ()) -> None:
        self._used: set[str] = set(reserved) | _BUILTINS
        self._names: dict[str, str] = {}

    def allocate_all(self, keys: Iterable[tuple[str, str]]) -> None:
        """``keys``: (stable key, preferred text) pairs."""
        pairs = sorted(set(keys))
        exact = [(k, t) for k, t in pairs if identifier(t) == t]
        for key, text in exact + [p for p in pairs if p not in exact]:
            self.allocate(key, text)

    def allocate(self, key: str, text: str) -> str:
        if key in self._names:
            return self._names[key]
        base = identifier(text)
        name, i = base, 2
        while name in self._used:
            name, i = f"{base}_{i}", i + 1
        self._used.add(name)
        self._names[key] = name
        return name

    def __getitem__(self, key: str) -> str:
        return self._names[key]

    def child(self) -> Names:
        """A nested namespace (a function's locals): it avoids every name
        used here so far."""
        return Names(self._used)


# ------------------------------------------------------------------ source
class Source:
    """Lines of Python with an indentation level."""

    def __init__(self) -> None:
        self._lines: list[str] = []
        self.depth = 0

    def line(self, text: str = "") -> None:
        self._lines.append(("    " * self.depth + text) if text else "")

    def expr(self, e: _Expr, prefix: str = "", suffix: str = "") -> None:
        """A statement ``prefix + e + suffix``, split over lines if too long.
        A too-long assigned atom (a long string) is parenthesized when that
        makes it fit, as ``ruff format`` does."""
        indent = "    " * self.depth
        if (
            isinstance(e, str)
            and prefix.endswith("= ")
            and not suffix
            and len(indent + prefix + e) > LINE_LENGTH
            and len(indent + "    " + e) <= LINE_LENGTH
        ):
            self._lines.extend([indent + prefix + "(", indent + "    " + e, indent + ")"])
            return
        self._lines.extend(_render(e, self.depth, prefix, suffix))

    def blank(self, count: int = 1) -> None:
        self._lines.extend([""] * count)

    @contextmanager
    def block(self, header: str) -> Generator[None]:
        self.line(header)
        self.depth += 1
        try:
            yield
        finally:
            self.depth -= 1

    def text(self) -> str:
        out: list[str] = []
        for ln in self._lines:  # collapse runs of more than two blank lines
            if ln == "" and len(out) >= 2 and out[-1] == "" and out[-2] == "":
                continue
            out.append(ln)
        return "\n".join(out).strip("\n") + "\n"


def check_compiles(source: str, filename: str) -> None:
    """Compile ``source`` (never run it); a SyntaxError is a generator bug."""
    try:
        compile(source, filename, "exec", dont_inherit=True)
    except SyntaxError as err:
        raise AssertionError(f"generated {filename} does not compile: {err}") from err


def _imports(
    src: Source, stdlib: Iterable[str], third: Iterable[str], local: Iterable[str]
) -> None:
    """``from __future__``, then the isort sections, each sorted: plain
    ``import`` lines before ``from`` lines."""

    def key(stmt: str) -> tuple[bool, str, str]:
        mod = stmt.split()[1]
        return (stmt.startswith("from "), mod.lower(), stmt)

    src.line("from __future__ import annotations")
    for section in (stdlib, third):
        lines = sorted(set(section), key=key)
        if lines:
            src.blank()
            for s in lines:
                src.line(s)
    # Relative imports: furthest first (".." before ".").
    lines = sorted(
        set(local), key=lambda s: (-len(s.split()[1]) + len(s.split()[1].lstrip(".")), s)
    )
    if lines:
        src.blank()
        for s in lines:
            src.line(s)


# ----------------------------------------------------------------- emitter
@dataclass(frozen=True)
class Emitted:
    """Project-relative POSIX paths and their bytes."""

    generated: dict[str, bytes]  # owned by the generator
    starters: dict[str, bytes]  # user-owned, written only when absent


def emit_project(doc: Mapping[str, Any], *, package: str) -> Emitted:
    """Generated UI modules and function starters for a validated design."""
    _check_identifier(package, "package")
    pages = [cast("Mapping[str, Any]", p) for p in cast("list[Any]", doc.get("pages") or [])]
    if not pages:
        raise ValidationError("the design has no pages")
    functions: dict[str, Mapping[str, Any]] = {}
    for f in cast("list[Mapping[str, Any]]", doc.get("functions") or []):
        functions[str(f["id"])] = f
    bindings = cast("list[Mapping[str, Any]]", doc.get("bindings") or [])
    state = cast("Mapping[str, Any]", doc.get("state") or {})

    state_names = Names({"annotations", "ui", "Any"})
    state_names.allocate_all((str(k), str(k)) for k in state)

    module_names = Names({"annotations", "ui", "Any", "register", "SETTINGS"})
    module_names.allocate_all((str(p["id"]), str(p["id"])) for p in pages)

    pages = [_with_asset_urls(p, doc) for p in pages]
    generated: dict[str, bytes] = {}
    for page in pages:
        pid = str(page["id"])
        mine = [b for b in bindings if b.get("page") == pid]
        text = _page_module(page, mine, functions, state_names, package)
        generated[f"{package}/ui/{module_names[pid]}.py"] = text.encode()
    if state:
        generated[f"{package}/ui/_state.py"] = _state_module(state, state_names).encode()
    generated[f"{package}/ui/__init__.py"] = _ui_package(doc, pages, module_names).encode()
    starters = {k: v.encode() for k, v in _starters(functions, package).items()}
    for path, data in {**generated, **starters}.items():
        check_compiles(data.decode(), path)
    return Emitted(dict(sorted(generated.items())), dict(sorted(starters.items())))


def _with_asset_urls(page: Mapping[str, Any], doc: Mapping[str, Any]) -> Mapping[str, Any]:
    """The page with every ``"asset:<id>"`` prop value replaced by the URL
    ``app.add_asset`` gives that asset (``custom/files/<name>``)."""
    assets = {str(a["id"]): a for a in cast("list[Mapping[str, Any]]", doc.get("assets") or [])}
    refs = list(asset_refs(cast("Mapping[str, Any]", page["root"])))
    if not refs:
        return page
    out = copy.deepcopy(dict(page))
    for node, _, _ in walk(out["root"]):
        props = cast("dict[str, Any]", node.get("props") or {})
        for k, v in props.items():
            if isinstance(v, str) and v.startswith(ASSET_PREFIX):
                asset = assets.get(v[len(ASSET_PREFIX) :])
                if asset is None:
                    raise ValidationError(f"node {node['id']!r}: {k} names unknown {v!r}")
                props[k] = f"custom/files/{asset_name(asset)}"
    return out


def _nodes(root: Mapping[str, Any]) -> list[tuple[Mapping[str, Any], str | None, str]]:
    """(node, parent id, slot) in document order, parents first."""
    out: list[tuple[Mapping[str, Any], str | None, str]] = []
    stack: list[tuple[Mapping[str, Any], str | None, str]] = [(root, None, "children")]
    while stack:
        node, parent, slot = stack.pop()
        out.append((node, parent, slot))
        nid = str(node["id"])
        kids = [(c, nid, "children") for c in cast("list[Any]", node.get("children") or [])]
        for name, items in cast("dict[str, Any]", node.get("slots") or {}).items():
            kids.extend((c, nid, str(name)) for c in cast("list[Any]", items))
        stack.extend(reversed(kids))
    return out


def _import_for(module: str, package: str, alias: str) -> tuple[str, str]:
    """(section, statement) importing ``module`` as ``alias`` from a module
    of ``<package>.ui``: relative inside the package, absolute outside."""
    parts = module.split(".")
    if parts[0] == package:
        if len(parts) == 1:
            raise ValidationError(
                f"function module {module!r} is the package itself; "
                f"put the function in {package}.functions"
            )
        if parts[1] == "ui":
            raise ValidationError(
                f"function module {module!r} is inside the generated {package}.ui package"
            )
        base = ".." + ".".join(parts[1:-1])  # from <package>.ui.<page>: ".." is <package>
        stmt = f"from {base} import {parts[-1]}"
        return "local", stmt if alias == parts[-1] else f"{stmt} as {alias}"
    section = "stdlib" if parts[0] in sys.stdlib_module_names else "third"
    if len(parts) == 1:
        return section, f"import {module}" if alias == module else f"import {module} as {alias}"
    stmt = f"from {'.'.join(parts[:-1])} import {parts[-1]}"
    return section, stmt if alias == parts[-1] else f"{stmt} as {alias}"


def _page_module(
    page: Mapping[str, Any],
    bindings: list[Mapping[str, Any]],
    functions: Mapping[str, Mapping[str, Any]],
    state_names: Names,
    package: str,
) -> str:
    from .. import ui

    pid = str(page["id"])
    nodes = _nodes(cast("Mapping[str, Any]", page["root"]))
    by_id = {str(n["id"]): n for n, _, _ in nodes}
    for n, _, _ in nodes:
        cls = getattr(ui, str(n["type"]), None)
        if not (isinstance(cls, type) and issubclass(cls, ui.Component)):
            raise ValidationError(f"node {n['id']!r}: {n['type']!r} is not a neutralino.ui class")
    used_functions = sorted({str(b["function"]) for b in bindings})
    for fid in used_functions:
        if fid not in functions:
            raise ValidationError(f"binding names unknown function {fid!r}")
    modules = sorted(
        {_check_module(functions[f]["module"], "function module") for f in used_functions}
    )

    names = Names(
        {"annotations", "threading", "ui", "Any", "ROUTE", "TITLE", "build"}
        | {"result", "event", "call", "_state"}
        | {"ctx", "error", "items", "item", "current", "percent", "window"}
    )
    names.allocate_all(
        (f"node:{nid}", str(n.get("alias") or nid)) for nid, n in sorted(by_id.items())
    )
    names.allocate_all((f"module:{m}", m.rsplit(".", 1)[-1]) for m in modules)
    for b in sorted(bindings, key=lambda b: str(b["id"])):
        bid = str(b["id"])
        names.allocate(f"handler:{bid}", f"on_{bid}")
        names.allocate(f"calls:{bid}", f"{bid}_calls")
        names.allocate(f"work:{bid}", f"{bid}_work")
        if b.get("cancel"):
            names.allocate(f"cancel:{bid}", f"on_{bid}_cancel")

    stdlib: set[str] = set()
    local: set[str] = set()
    third = {"from neutralino import ui"}
    for m in modules:
        section, stmt = _import_for(m, package, names[f"module:{m}"])
        {"local": local, "stdlib": stdlib, "third": third}[section].add(stmt)

    body = Source()
    body.depth = 1
    root_node = nodes[0][0]
    root_var = names[f"node:{root_node['id']}"]
    body.expr(_constructor(root_node), f"{root_var} = ")
    if len(nodes) > 1:
        with body.block("with ui.detached():"):
            for node, parent, slot in nodes[1:]:
                var = names[f"node:{node['id']}"]
                body.expr(_constructor(node), f"{var} = ")
                args: list[tuple[str | None, _Expr]] = [(None, var)]
                if slot != "children":
                    args.append(("slot", _string(slot)))
                body.expr(_Call(f"{names[f'node:{parent}']}.add", tuple(args)))
    for b in bindings:  # document order: handlers register in the designed order
        uses = _binding(body, b, functions[str(b["function"])], names, by_id, state_names)
        if "Any" in uses:
            stdlib.add("from typing import Any")
        if "state" in uses:
            local.add("from . import _state")
    body.line(f"return {root_var}")

    src = Source()
    src.line(_HEADER)
    src.line(f'"""The {_safe(pid)} page (route {_safe(page["route"])})."""')
    src.blank()
    _imports(src, stdlib, third, local)
    src.blank()
    src.expr(_string(str(page["route"])), "ROUTE = ")
    src.expr(_string(str(page.get("title", ""))), "TITLE = ")
    src.blank(2)
    root_cls = f"ui.{root_node['type']}"
    with src.block(f"def build() -> {root_cls}:"):
        src.line('"""Build the page and return its root component.')
        src.blank()
        src.line("In a page builder the root attaches to the page being built; under")
        src.line("``ui.detached()`` the whole tree stays detached.")
        src.line('"""')
    return src.text() + body.text()


def _constructor(node: Mapping[str, Any]) -> _Call:
    """``ui.Type(prop=value, ...)``: props absent in the design are omitted,
    props set to null are passed as ``None``; keys sorted."""
    props = cast("Mapping[str, Any]", node.get("props") or {})
    args: list[tuple[str | None, _Expr]] = []
    for k in sorted(props):
        _check_identifier(k, f"node {node['id']!r}: prop")
        args.append((k, _value(props[k])))
    return _Call(f"ui.{_check_identifier(node['type'], 'component type')}", tuple(args))


def _source(
    src: Mapping[str, Any],
    names: Names,
    by_id: Mapping[str, Mapping[str, Any]],
    state_names: Names,
    uses: set[str],
    param: Mapping[str, Any] | None = None,
    module: str = "",
) -> _Expr:
    """The expression of one source. Component values pass through
    ``ui.CallGroup.value`` (unset -> None); a transform adds its ``path``
    and ``convert``; a ``fields`` source constructs the parameter's
    dataclass (``module`` is the function module's alias)."""
    kind = src.get("kind")
    transform = cast("Mapping[str, Any]", src.get("transform") or {})
    extra = [_key(k) for k in cast("list[Any]", transform.get("path") or [])]

    def wrap(raw: _Expr, path: Sequence[_Expr] = ()) -> _Expr:
        args: list[tuple[str | None, _Expr]] = [(None, raw)]
        keys = [*path, *extra]
        if keys:
            args.append(("path", _tuple(keys)))
        if "convert" in transform:
            conv = transform["convert"]
            if conv not in ("int", "float", "str", "bool", "date"):
                raise ValidationError(f"unknown conversion {conv!r}")
            args.append(("convert", _string(str(conv))))
        return _Call("ui.CallGroup.value", tuple(args))

    if kind == "literal":
        return _value(src.get("value"))
    if kind == "component":
        nid = str(src["node"])
        if nid not in by_id:
            raise ValidationError(f"argument reads unknown node {nid!r}")
        return wrap(
            _Call(f"{names[f'node:{nid}']}.get_prop", ((None, _string(str(src["property"]))),))
        )
    if kind == "state":
        uses.add("state")
        value = f"_state.{state_names[str(src['name'])]}.value"
        return wrap(value) if transform else value
    if kind == "event":
        path = [_string(_check_identifier(p, "event path")) for p in cast("list[Any]", src["path"])]
        return wrap("event", path)
    if kind == "selection":
        from .. import ui

        nid = str(src["node"])
        node = by_id.get(nid)
        cls = getattr(ui, str(node["type"]), None) if node is not None else None
        if not (isinstance(cls, type) and issubclass(cls, ui.TableComponent)):
            raise ValidationError(f"selection source: {nid!r} is not a table on this page")
        table = names[f"node:{nid}"]
        fields = [
            _string(_check_identifier(p, "selection path"))
            for p in cast("list[Any]", src.get("path") or [])
        ]
        value: _Expr = (
            _Call("ui.CallGroup.selected", ((None, table), (None, _tuple(fields))))
            if fields
            else f"{table}.selected_keys"
        )
        return wrap(value) if transform else value
    if kind == "fields":
        if param is None or param.get("structure") != "dataclass":
            raise ValidationError("a fields source fills a dataclass parameter")
        cls_name = _class_of(param)
        declared = {str(f["name"]): f for f in cast("list[Any]", param.get("fields") or [])}
        args: list[tuple[str | None, _Expr]] = []
        for fname, fsrc in cast("Mapping[str, Any]", src.get("fields") or {}).items():
            if fname not in declared:
                raise ValidationError(f"{cls_name} has no field {fname!r}")
            sub = cast("Mapping[str, Any]", fsrc)
            expr = _source(sub, names, by_id, state_names, uses, declared[fname], module)
            args.append((_check_identifier(fname, "field"), expr))
        return _Call(f"{module}.{cls_name}", tuple(args))
    raise ValidationError(f"unknown source kind {kind!r}")


def _key(k: Any) -> _Expr:
    if isinstance(k, bool) or not isinstance(k, str | int):
        raise ValidationError(f"path entry {k!r} is not a key or an index")
    return _string(k) if isinstance(k, str) else repr(k)


def _tuple(items: Sequence[_Expr]) -> _Expr:
    """A tuple display (``("a",)`` for one item)."""
    if len(items) == 1:
        return f"({_flat(items[0])},)"
    return "(" + ", ".join(_flat(i) for i in items) + ")"


def _class_of(param: Mapping[str, Any]) -> str:
    from .discovery import annotation_class

    name = annotation_class(str(param.get("type") or ""))
    if name is None:
        raise ValidationError(
            f"parameter {param.get('name')!r}: {param.get('type')!r} does not name one class"
        )
    return _check_identifier(name, "class")


def _call_args(
    body: Source,
    fn: Mapping[str, Any],
    arguments: Mapping[str, Any],
    names: Names,
    local: Names,
    by_id: Mapping[str, Mapping[str, Any]],
    state_names: Names,
    uses: set[str],
    module: str,
) -> tuple[tuple[str | None, _Expr], ...]:
    """Emit one local variable per bound parameter (with the required check
    and the Enum conversion) and return the call's arguments: positional-only
    parameters by position (in order, no gaps), every other bound parameter
    by keyword, ``ctx`` as the call context; unbound optional ones are
    omitted (the function's default applies)."""
    from .bindings import CONTEXT_PARAMETER, annotation_kind

    args: list[tuple[str | None, _Expr]] = []
    params = cast("list[Mapping[str, Any]]", fn.get("parameters") or [])
    gap: str | None = None
    for p in params:
        name = _check_identifier(p["name"], "parameter")
        kind = p.get("kind")
        if name == CONTEXT_PARAMETER and name not in arguments:
            if kind in ("positional_only", "var_positional", "var_keyword"):
                raise ValidationError(f"{fn.get('callable')}: ctx must be a keyword parameter")
            args.append((name, "ctx"))
            continue
        if name not in arguments:
            if kind == "positional_only":
                gap = name
            continue
        if kind in ("var_positional", "var_keyword"):
            raise ValidationError(f"variadic parameter {name!r} cannot be bound; use a wrapper")
        src = cast("Mapping[str, Any]", arguments[name])
        var = local.allocate(f"arg:{name}", name)
        body.expr(_source(src, names, by_id, state_names, uses, p, module), f"{var} = ")
        optional = annotation_kind(p.get("type"))[1]
        if p.get("required") and not optional and src.get("kind") in ("component", "state"):
            with body.block(f"if {var} is None:"):
                body.expr(_Call("raise ValueError", ((None, _string(f"{name} is required")),)))
        if p.get("structure") == "enum":
            with body.block(f"if {var} is not None:"):
                body.line(f"{var} = {module}.{_class_of(p)}({var})")
        if kind == "positional_only":
            if gap is not None:
                raise ValidationError(
                    f"positional-only parameter {name!r} is bound but {gap!r} before it is not"
                )
            args.append((None, var))
        else:
            args.append((name, var))
    unknown = sorted(set(arguments) - {str(p["name"]) for p in params})
    if unknown:
        raise ValidationError(f"{fn.get('callable')} has no parameter {unknown[0]!r}")
    return tuple(args)


def _binding(
    body: Source,
    b: Mapping[str, Any],
    fn: Mapping[str, Any],
    names: Names,
    by_id: Mapping[str, Mapping[str, Any]],
    state_names: Names,
) -> set[str]:
    """The call group, work function and handlers of one binding (registered
    right after it); returns the imports it needs."""
    uses: set[str] = {"Any"}
    bid = str(b["id"])
    trig = cast("Mapping[str, Any]", b["trigger"])
    lifecycle = "lifecycle" in trig
    if not lifecycle and str(trig["node"]) not in by_id:
        raise ValidationError(f"binding {bid!r}: unknown trigger node {trig['node']!r}")
    module = str(fn["module"])
    alias = names[f"module:{module}"]
    callee = f"{alias}.{_check_identifier(fn['callable'], 'callable')}"
    execution = fn.get("execution", "sync")
    conc = b.get("concurrency", "single_flight")
    if conc not in ("single_flight", "latest_wins", "parallel"):
        raise ValidationError(f"binding {bid!r}: unknown concurrency {conc!r}")
    if execution not in ("sync", "async", "generator", "async_generator"):
        raise ValidationError(f"binding {bid!r}: unknown execution {execution!r}")
    is_async = execution in ("async", "async_generator")
    is_gen = execution in ("generator", "async_generator")
    calls, work = names[f"calls:{bid}"], names[f"work:{bid}"]

    def node_var(nid: Any, what: str) -> str:
        if str(nid) not in by_id:
            raise ValidationError(f"binding {bid!r}: unknown {what} node {nid!r}")
        return names[f"node:{nid}"]

    outputs = [dict(o) for o in cast("list[Mapping[str, Any]]", b.get("outputs") or [])]
    if b.get("result") is not None:
        outputs.insert(0, {"kind": "component", **cast("Mapping[str, Any]", b["result"])})
    loading = cast("Mapping[str, Any] | None", b.get("loading"))
    loading_var = loading_prop = ""
    if loading is not None:
        loading_var = node_var(loading["node"], "loading")
        props = _props_of(str(by_id[str(loading["node"])]["type"]))
        loading_prop = "loading" if "loading" in props else "disabled"
    progress = cast("Mapping[str, Any] | None", b.get("progress"))
    error = cast("Mapping[str, Any] | None", b.get("error"))

    def writes(value: str) -> None:
        """The output statements for ``value`` (``result`` or ``item``)."""
        window: list[tuple[str, _Expr]] = []
        for o in outputs:
            path = [_key(k) for k in cast("list[Any]", o.get("path") or [])]
            v: _Expr = (
                _Call("ui.CallGroup.value", ((None, value), ("path", _tuple(path))))
                if path
                else value
            )
            if o["kind"] == "component":
                var = node_var(o["node"], "output")
                ctype = str(by_id[str(o["node"])]["type"])
                prop = str(o["property"])
                if APPEND_TYPES.get(ctype) == prop:
                    text = _Call("ui.CallGroup.to_prop", ((None, v), (None, '"string"')))
                    body.expr(_Call(f"{var}.{prop}", ((None, text),)))
                    continue
                kind = _props_of(ctype).get(prop, "")
                shaped = _Call("ui.CallGroup.to_prop", ((None, v), (None, _string(kind))))
                body.expr(_Call(f"{var}.set_prop", ((None, _string(prop)), (None, shaped))))
            elif o["kind"] == "state":
                uses.add("state")
                body.expr(v, f"_state.{state_names[str(o['key'])]}.value = ")
            elif o["kind"] == "notify":
                text = _Call("ui.CallGroup.to_prop", ((None, v), (None, '"string"')))
                color = _NOTIFY_COLORS[str(o.get("level", "info"))]
                window.append(("notify", _Call("window.notify", ((None, text), ("color", color)))))
            elif o["kind"] == "navigate":
                route = _string(str(o["route"]))
                window.append(("navigate", _Call("window.navigate", ((None, route),))))
            else:
                raise ValidationError(f"binding {bid!r}: unknown output kind {o['kind']!r}")
        if window:
            body.line("window = ui.current_window()")
            with body.block("if window is not None:"):
                for _, call in window:
                    body.expr(call)

    def set_loading(value: bool) -> None:
        body.expr(
            _Call(f"{loading_var}.set_prop", ((None, _string(loading_prop)), (None, str(value))))
        )

    body.blank()
    body.expr(_Call("ui.CallGroup", ((None, _string(str(conc))),)), f"{calls} = ")
    body.blank()
    when = (
        "when the page is built"
        if lifecycle
        else f"on {_safe(trig['event'])} of {_safe(trig['node'])}"
    )
    header = f"{'async ' if is_async else ''}def {work}(ctx: ui.CallContext, event: Any) -> None:"
    with body.block(header):
        body.line(f'"""Binding {_safe(bid)}: call {_safe(fn["callable"])} {when}."""')
        if loading_var:
            set_loading(True)
        with body.block("try:"):
            local = names.child()
            args = _call_args(
                body,
                fn,
                cast("Mapping[str, Any]", b.get("arguments") or {}),
                names,
                local,
                by_id,
                state_names,
                uses,
                alias,
            )
            call = _Call(callee, args)
            if is_gen:
                body.expr(call, "items = ")
                with body.block("try:"):
                    loop = "async for" if execution == "async_generator" else "for"
                    with body.block(f"{loop} item in items:"):
                        with body.block(f"with {calls}.current(ctx) as current:"):
                            with body.block("if not current:"):
                                body.line("break  # cancelled or superseded: stop the generator")
                            if progress is not None:
                                bar = node_var(progress["node"], "progress")
                                body.line("percent = ui.CallGroup.progress(item)")
                                with body.block("if percent is not None:"):
                                    body.expr(
                                        _Call(
                                            f"{bar}.set_prop",
                                            (
                                                (None, _string(str(progress["property"]))),
                                                (None, "percent"),
                                            ),
                                        )
                                    )
                                    body.line("continue")
                            writes("item")
                with body.block("finally:"):
                    body.line("await items.aclose()" if is_async else "items.close()")
            elif outputs:
                body.expr(call, "result = await " if is_async else "result = ")
                with body.block(f"with {calls}.current(ctx) as current:"):
                    with body.block("if current:"):
                        writes("result")
            else:
                body.expr(call, "await " if is_async else "")
        if error is not None:
            with body.block("except Exception as error:"):
                with body.block(f"with {calls}.current(ctx) as current:"):
                    with body.block("if current:"):
                        if error["kind"] == "component":
                            evar = node_var(error["node"], "error")
                            ekind = _props_of(str(by_id[str(error["node"])]["type"])).get(
                                str(error["property"]), ""
                            )
                            shaped = _Call(
                                "ui.CallGroup.to_prop",
                                ((None, "str(error)"), (None, _string(ekind))),
                            )
                            body.expr(
                                _Call(
                                    f"{evar}.set_prop",
                                    ((None, _string(str(error["property"]))), (None, shaped)),
                                )
                            )
                        else:
                            body.line("window = ui.current_window()")
                            with body.block("if window is not None:"):
                                body.line('window.notify(str(error), title="Error", color="red")')
        with body.block("finally:"):
            if loading_var:
                with body.block(f"if {calls}.finish(ctx):"):
                    set_loading(False)
            else:
                body.line(f"{calls}.finish(ctx)")
    body.blank()
    if lifecycle:
        body.line(f"{calls}.start({work}, None)  # page_build: runs once, now")
    else:
        handler = names[f"handler:{bid}"]
        with body.block(f"def {handler}(event: Any) -> None:"):
            body.line(f'"""Start binding {_safe(bid)} ({_safe(conc)})."""')
            body.line(f"{calls}.start({work}, event)")
        body.blank()
        trigger = names["node:" + str(trig["node"])]
        body.expr(_Call(f"{trigger}.on", ((None, _string(str(trig["event"]))), (None, handler))))
    cancel = cast("Mapping[str, Any] | None", b.get("cancel"))
    if cancel is not None:
        stop = node_var(cancel["node"], "cancel")
        on_cancel = names[f"cancel:{bid}"]
        body.blank()
        with body.block(f"def {on_cancel}(event: Any) -> None:"):
            body.line(f'"""Cancel the running calls of binding {_safe(bid)}."""')
            if loading_var:
                with body.block(f"if {calls}.cancel():"):
                    set_loading(False)
            else:
                body.line(f"{calls}.cancel()")
        body.blank()
        body.expr(_Call(f"{stop}.on", ((None, _string(str(cancel["event"]))), (None, on_cancel))))
    return uses


_NOTIFY_COLORS = {"info": '"blue"', "success": '"green"', "warning": '"yellow"', "error": '"red"'}


def _state_module(state: Mapping[str, Any], state_names: Names) -> str:
    src = Source()
    src.line(_HEADER)
    src.line('"""The design\'s state: one ``ui.State`` per entry, shared by every page."""')
    src.blank()
    _imports(src, ["from typing import Any"], ["from neutralino import ui"], [])
    src.blank()
    for name in sorted(state, key=lambda k: state_names[str(k)]):
        var = state_names[str(name)]
        src.expr(_Call("ui.State", ((None, _value(state[name])),)), f"{var}: ui.State[Any] = ")
    return src.text()


def _ui_package(doc: Mapping[str, Any], pages: list[Mapping[str, Any]], module_names: Names) -> str:
    windows = cast("list[Mapping[str, Any]]", doc.get("windows") or [])
    routes = {str(p["id"]): str(p["route"]) for p in pages}
    settings: dict[str, Any] = {}
    if windows:
        main = windows[0]
        for k in ("title", "width", "height"):
            if k in main:
                settings[k] = main[k]
    theme = dict(cast("Mapping[str, Any]", doc.get("theme") or {}))
    if theme.get("color_scheme") == "auto":
        theme["color_scheme"] = "system"  # the design's "auto" is the SDK's "system"
    if theme:
        settings["theme"] = {k: theme[k] for k in sorted(theme)}

    src = Source()
    src.line(_HEADER)
    src.line('"""The designed pages and windows.')
    src.blank()
    src.line("The application module creates the application (``ui.Application`` takes")
    src.line("its configuration and asset origin from the file that calls it) and")
    src.line("registers the pages::")
    src.blank()
    src.line('    app = ui.Application(**SETTINGS, app_id=META.id, profile="restricted")')
    src.line("    register(app)")
    src.line('"""')
    src.blank()
    mods = sorted(module_names[str(p["id"])] for p in pages)
    _imports(
        src,
        ["from typing import Any"],
        ["from neutralino import ui"],
        [f"from . import {', '.join(mods)}"],
    )
    src.blank()
    src.line('__all__ = ["SETTINGS", "register"]')
    src.blank()
    src.expr(_value(settings), "SETTINGS: dict[str, Any] = ")
    src.line('"""``ui.Application`` arguments from the design (main window, theme)."""')
    src.blank(2)
    with src.block("def register(app: ui.Application) -> None:"):
        src.line('"""Register every designed page with ``app`` and open the extra windows."""')
        for a in cast("list[Mapping[str, Any]]", doc.get("assets") or []):
            # path relative to the package (the directory of the application module)
            src.expr(
                _Call(
                    "app.add_asset",
                    ((None, _string(str(a["path"]))), (None, _string(asset_name(a)))),
                )
            )
        for p in sorted(pages, key=lambda p: str(p["route"])):
            mod = module_names[str(p["id"])]
            src.line(f"app.page({mod}.ROUTE)({mod}.build)")
        for w in windows[1:]:
            wpages = cast("list[Any]", w.get("pages") or [])
            if not wpages:
                continue
            args: list[tuple[str | None, _Expr]] = [(None, _string(routes[str(wpages[0])]))]
            args.extend((k, _value(w[k])) for k in ("title", "width", "height") if k in w)
            src.expr(_Call("app.window", tuple(args)))
    return src.text()


# ---------------------------------------------------------------- starters
_TYPE_NAMES = frozenset(
    {
        "str",
        "int",
        "float",
        "bool",
        "bytes",
        "list",
        "dict",
        "tuple",
        "set",
        "frozenset",
        "object",
        "Any",
    }
)


def _annotation(text: Any) -> str:
    """A type annotation from the allow-list (builtin types, ``Any``,
    subscripts, ``|``, ``None``, ``...``), re-rendered from its AST so no
    design text reaches the source; anything else becomes ``Any``."""
    if not isinstance(text, str) or len(text) > 200:
        return "Any"
    try:
        tree = ast.parse(text, mode="eval")
    except SyntaxError:
        return "Any"

    def ok(n: ast.AST) -> bool:
        if isinstance(n, ast.Name):
            return n.id in _TYPE_NAMES
        if isinstance(n, ast.Constant):
            return n.value is None or n.value is Ellipsis
        if isinstance(n, ast.Subscript):
            return ok(n.value) and ok(n.slice)
        if isinstance(n, ast.Tuple):
            return all(ok(e) for e in n.elts)
        if isinstance(n, ast.BinOp):
            return isinstance(n.op, ast.BitOr) and ok(n.left) and ok(n.right)
        return False

    return ast.unparse(tree.body) if ok(tree.body) else "Any"


def _stub(fn: Mapping[str, Any], uses: set[str]) -> list[str]:
    name = _check_identifier(fn["callable"], "callable")
    execution = fn.get("execution", "sync")
    groups: dict[str, list[str]] = {k: [] for k in ("po", "pk", "vp", "ko", "vk")}
    seen_default = False
    for p in cast("list[Mapping[str, Any]]", fn.get("parameters") or []):
        pname = _check_identifier(p["name"], "parameter")
        ann = _annotation(p.get("type"))
        kind = p.get("kind")
        if kind in ("var_positional", "var_keyword"):
            star = "*" if kind == "var_positional" else "**"
            groups["vp" if star == "*" else "vk"].append(f"{star}{pname}: {ann}")
            continue
        default: _Expr | None = None
        if "default" in p:
            d = p["default"]
            default = "None" if isinstance(d, list | dict) else _value(d)  # no mutable defaults
        elif not p.get("required"):
            default = "None"
        if default == "None" and ann != "Any" and "None" not in ann:
            ann = f"{ann} | None"
        if "Any" in ann:
            uses.add("Any")
        piece = f"{pname}: {ann}" + (f" = {_flat(default)}" if default is not None else "")
        if kind in ("positional_only", "positional_or_keyword"):
            if default is None and seen_default:
                raise ValidationError(
                    f"{name}: required parameter {pname!r} follows a parameter with a default"
                )
            seen_default = seen_default or default is not None
            groups["po" if kind == "positional_only" else "pk"].append(piece)
        elif kind == "keyword_only":
            groups["ko"].append(piece)
        else:
            raise ValidationError(f"{name}: unknown parameter kind {kind!r}")
    params = list(groups["po"]) + (["/"] if groups["po"] else []) + groups["pk"]
    if groups["vp"]:
        params.extend(groups["vp"])
    elif groups["ko"]:
        params.append("*")
    params += groups["ko"] + groups["vk"]
    if any("Any" in p for p in groups["vp"] + groups["vk"]):
        uses.add("Any")
    ret = _annotation(fn.get("returns"))
    if "Any" in ret:
        uses.add("Any")
    if execution == "generator":
        uses.add("Iterator")
        ret, prefix = f"Iterator[{ret}]", "def"
    elif execution == "async_generator":
        uses.add("AsyncIterator")
        ret, prefix = f"AsyncIterator[{ret}]", "async def"
    elif execution == "async":
        prefix = "async def"
    else:
        prefix = "def"
    head = f"{prefix} {name}({', '.join(params)}) -> {ret}:"
    if len(head) > LINE_LENGTH:
        lines = [f"{prefix} {name}("]
        for p in params:
            lines.append(f"    {p},")
        lines.append(f") -> {ret}:")
    else:
        lines = [head]
    lines.append('    """Called by the generated UI. Replace this stub with your code."""')
    lines.append(f'    raise NotImplementedError("{name} is not written yet")')
    if execution in ("generator", "async_generator"):
        lines.append("    yield  # makes this function a generator")
    return lines


def _starters(functions: Mapping[str, Mapping[str, Any]], package: str) -> dict[str, str]:
    """User-owned files: ``functions/__init__.py`` and a stub module for each
    function module inside ``<package>.functions`` (with every package level)."""
    root = f"{package}.functions"
    by_module: dict[str, dict[str, Mapping[str, Any]]] = {root: {}}
    for f in functions.values():
        module = _check_module(f["module"], "function module")
        if module != root and not module.startswith(root + "."):
            continue
        parts = module.split(".")
        for i in range(3, len(parts)):  # intermediate packages
            by_module.setdefault(".".join(parts[:i]), {})
        stubs = by_module.setdefault(module, {})
        name = _check_identifier(f["callable"], "callable")
        other = stubs.get(name)
        if other is not None and (
            other.get("parameters"),
            other.get("execution"),
            other.get("returns"),
        ) != (f.get("parameters"), f.get("execution"), f.get("returns")):
            raise ValidationError(f"{module}.{name} is described twice with different signatures")
        stubs.setdefault(name, f)
    packages = {m.rsplit(".", 1)[0] for m in by_module if m != root} | {root}
    out: dict[str, str] = {}
    for module in sorted(by_module):
        rel = module.replace(".", "/")
        path = f"{rel}/__init__.py" if module in packages else f"{rel}.py"
        uses: set[str] = set()
        bodies = [_stub(by_module[module][n], uses) for n in sorted(by_module[module])]
        src = Source()
        if module == root:
            src.line('"""Your functions, called by the generated UI.')
        else:
            src.line('"""Functions called by the generated UI.')
        src.blank()
        src.line("This file is yours: the generator creates it once and never overwrites it.")
        src.line('"""')
        if bodies:
            src.blank()
            stdlib: list[str] = []
            if "Any" in uses:
                stdlib.append("from typing import Any")
            abc = sorted(n for n in ("AsyncIterator", "Iterator") if n in uses)
            if abc:
                stdlib.append(f"from collections.abc import {', '.join(abc)}")
            _imports(src, stdlib, [], [])
            for lines in bodies:
                src.blank(2)
                for ln in lines:
                    src.line(ln)
        out[path] = src.text()
    return out
