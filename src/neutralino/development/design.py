"""The design document (authoring model v1) and its typed commands (spec 04).

A design document is plain JSON, tracked in Git as ``design/project.json``.
It describes pages as trees of nodes with stable ids, using the SDK's own
component vocabulary and snake_case props; it never holds runtime wire ids or
code. Validation is strict (unknown keys fail) and uses the canonical UI
contracts for types, props, children and slots, and the real SDK component
classes for prop values (no second prop validator).

Commands are pure: :func:`apply_commands` returns a new document (or raises
``DesignError`` with a path) and never touches files; the project service
(``project.py``) persists the result in a transaction.
"""

from __future__ import annotations

import copy
import functools
import hashlib
import json
import re
import uuid
from collections.abc import Callable, Iterator, Mapping
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, cast

from ..errors import ValidationError

__all__ = [
    "ASSET_KINDS",
    "LIMITS",
    "SCHEMA_VERSION",
    "DesignError",
    "Diagnostic",
    "apply_commands",
    "asset_name",
    "asset_refs",
    "build_page",
    "check_asset_files",
    "contract_digest",
    "contracts",
    "errors",
    "new_design",
    "validate_design",
    "walk",
]

SCHEMA_VERSION = 1
_ID = re.compile(r"[A-Za-z][A-Za-z0-9_-]{0,63}")
_ROUTE = re.compile(r"/(?:[A-Za-z0-9_-]+(?:/[A-Za-z0-9_-]+)*)?")
LIMITS = {
    "nodes": 5000,
    "depth": 48,
    "pages": 200,
    "commands": 500,
    "document_bytes": 8 * 1024 * 1024,
    "string_bytes": 256 * 1024,
}
_TOP = {
    "schema_version",
    "project_id",
    "revision",
    "sdk_version",
    "contract_digest",
    "windows",
    "pages",
    "functions",
    "bindings",
    "state",
    "theme",
    "assets",
}
_NODE = {"id", "type", "alias", "props", "children", "slots"}
_PAGE = {"id", "route", "title", "root"}
# Theme keys a design may set: the SDK theme's (ui.theme), checked by normalize_theme.
_THEME = {"color_scheme", "primary_color", "font_family", "radius", "spacing", "font_sizes"}


@dataclass(frozen=True)
class Diagnostic:
    """One problem: ``path`` is a JSON path into the document."""

    code: str
    path: str
    message: str
    node: str | None = None
    severity: str = "error"

    def as_dict(self) -> dict[str, Any]:
        out = {"code": self.code, "path": self.path, "message": self.message}
        if self.node is not None:
            out["node"] = self.node
        if self.severity != "error":
            out["severity"] = self.severity
        return out


class DesignError(ValidationError):
    """An invalid document or command; ``diagnostics`` lists every problem."""

    def __init__(self, diagnostics: list[Diagnostic], code: str = "INVALID_ARGUMENT") -> None:
        first = diagnostics[0] if diagnostics else Diagnostic(code, "$", "invalid design")
        more = f" (+{len(diagnostics) - 1} more)" if len(diagnostics) > 1 else ""
        super().__init__(f"{first.path}: {first.message}{more}")
        self.code = code
        self.diagnostics = diagnostics


# ------------------------------------------------------------------ contracts
@functools.cache
def _load_contracts() -> tuple[dict[str, dict[str, Any]], str]:
    from .catalogue import data_dir

    raw = (data_dir() / "ui" / "contracts.json").read_bytes()
    data = json.loads(raw)
    comps = {str(c["name"]): c for c in _objs(data["components"])}
    return comps, hashlib.sha256(raw).hexdigest()


def contracts() -> dict[str, dict[str, Any]]:
    """Component contracts by name (the canonical ``_data/ui/contracts.json``)."""
    return _load_contracts()[0]


def contract_digest() -> str:
    return _load_contracts()[1]


# ------------------------------------------------------------------ document
def new_design(*, title: str = "Main", project_id: str | None = None) -> dict[str, Any]:
    """A minimal valid document: one window with one page holding a Stack."""
    from .. import __version__

    return {
        "schema_version": SCHEMA_VERSION,
        "project_id": project_id or str(uuid.uuid4()),
        "revision": 0,
        "sdk_version": __version__,
        "contract_digest": contract_digest(),
        "windows": [{"id": "main", "title": title, "pages": ["main"]}],
        "pages": [
            {
                "id": "main",
                "route": "/",
                "title": title,
                "root": {"id": "root", "type": "Stack", "props": {"gap": "md", "p": "md"}},
            }
        ],
        "functions": [],
        "bindings": [],
        "state": {},
        "theme": {},
        "assets": [],
    }


def walk(node: Mapping[str, Any], path: str = "") -> Iterator[tuple[Mapping[str, Any], str, int]]:
    """(node, json path, depth) of a subtree, parents first, in document order.
    Malformed entries (not objects, children or slots of the wrong type) are
    yielded but not descended into: the validator reports them."""
    stack: list[tuple[Mapping[str, Any], str, int]] = [(node, path, 0)]
    while stack:
        n, p, d = stack.pop()
        yield n, p, d
        if not isinstance(n, dict):
            continue
        kids: list[tuple[Mapping[str, Any], str, int]] = []
        children = n.get("children")
        if isinstance(children, list):
            for i, c in enumerate(cast("list[Any]", children)):
                kids.append((c, f"{p}.children[{i}]", d + 1))
        slots = n.get("slots")
        if isinstance(slots, dict):
            for slot, items in cast("dict[str, Any]", slots).items():
                if isinstance(items, list):
                    for i, c in enumerate(cast("list[Any]", items)):
                        kids.append((c, f"{p}.slots.{slot}[{i}]", d + 1))
        stack.extend(reversed(kids))


def _is_obj(v: Any) -> bool:
    return isinstance(v, dict)


def _objs(v: Any) -> list[dict[str, Any]]:
    """The object entries of a list-valued key (anything else is skipped;
    validation reports it)."""
    items = cast("list[Any]", v) if isinstance(v, list) else []
    return [cast("dict[str, Any]", x) for x in items if isinstance(x, dict)]


def validate_design(doc: Any, *, check_values: bool = True) -> list[Diagnostic]:
    """Every problem of ``doc``; it is valid when none has severity
    ``error`` (:func:`errors`). ``check_values`` builds each page with the
    real SDK classes to validate prop values and composition."""
    diags: list[Diagnostic] = []

    def err(code: str, path: str, msg: str, node: str | None = None) -> None:
        diags.append(Diagnostic(code, path, msg, node))

    if not _is_obj(doc):
        return [Diagnostic("INVALID_ARGUMENT", "$", "the design must be a JSON object")]
    d = cast("dict[str, Any]", doc)
    size = len(json.dumps(d, ensure_ascii=False).encode())
    if size > LIMITS["document_bytes"]:
        return [
            Diagnostic("LIMIT", "$", f"document is {size} bytes (limit {LIMITS['document_bytes']})")
        ]
    for k in sorted(set(d) - _TOP):
        err("UNKNOWN_KEY", f"$.{k}", f"unknown key {k!r}")
    for k in (
        "schema_version",
        "project_id",
        "revision",
        "sdk_version",
        "contract_digest",
        "pages",
    ):
        if k not in d:
            err("MISSING", f"$.{k}", f"{k} is required")
    if d.get("schema_version") not in (None, SCHEMA_VERSION):
        err(
            "UNSUPPORTED",
            "$.schema_version",
            f"schema version {d.get('schema_version')!r} is not supported "
            f"(this SDK reads {SCHEMA_VERSION})",
        )
    if "project_id" in d:
        try:
            uuid.UUID(str(d["project_id"]))
        except ValueError:
            err("INVALID_ARGUMENT", "$.project_id", "project_id must be a UUID")
    rev = d.get("revision")
    if "revision" in d and (not isinstance(rev, int) or isinstance(rev, bool) or rev < 0):
        err("INVALID_ARGUMENT", "$.revision", "revision must be a non-negative integer")
    if diags:
        return diags

    comps = contracts()
    pages = d.get("pages")
    if not isinstance(pages, list) or not pages:
        err("INVALID_ARGUMENT", "$.pages", "pages must be a non-empty list")
        return diags
    if len(cast("list[Any]", pages)) > LIMITS["pages"]:
        err("LIMIT", "$.pages", f"more than {LIMITS['pages']} pages")
    page_ids: set[str] = set()
    routes: set[str] = set()
    total = 0
    node_pages: dict[str, dict[str, Mapping[str, Any]]] = {}
    for pi, page in enumerate(cast("list[Any]", pages)):
        pp = f"$.pages[{pi}]"
        if not _is_obj(page):
            err("INVALID_ARGUMENT", pp, "a page must be an object")
            continue
        page = cast("dict[str, Any]", page)
        for k in sorted(set(page) - _PAGE):
            err("UNKNOWN_KEY", f"{pp}.{k}", f"unknown key {k!r}")
        pid = page.get("id")
        if not isinstance(pid, str) or not _ID.fullmatch(pid):
            err("INVALID_ARGUMENT", f"{pp}.id", "page id must match [A-Za-z][A-Za-z0-9_-]{0,63}")
            continue
        if pid.lower() in {p.lower() for p in page_ids}:
            err(
                "DUPLICATE", f"{pp}.id", f"page id {pid!r} is used twice (ids are case-insensitive)"
            )
        page_ids.add(pid)
        route = page.get("route")
        if not isinstance(route, str) or not _ROUTE.fullmatch(route):
            err("INVALID_ARGUMENT", f"{pp}.route", "route must look like / or /name/sub")
        elif route in routes:
            err("DUPLICATE", f"{pp}.route", f"route {route!r} is used twice")
        else:
            routes.add(route)
        if "title" in page and not isinstance(page["title"], str):
            err("INVALID_ARGUMENT", f"{pp}.title", "title must be a string")
        root = page.get("root")
        if not _is_obj(root):
            err("INVALID_ARGUMENT", f"{pp}.root", "root must be a node object")
            continue
        ids: dict[str, Mapping[str, Any]] = {}
        node_pages[pid] = ids
        page_errors = len(diags)
        for node, np, depth in walk(cast("dict[str, Any]", root), f"{pp}.root"):
            total += 1
            if total > LIMITS["nodes"]:
                err("LIMIT", np, f"more than {LIMITS['nodes']} nodes")
                return diags
            if depth > LIMITS["depth"]:
                err("LIMIT", np, f"nesting deeper than {LIMITS['depth']}")
                return diags
            _check_node(node, np, comps, ids, err)
        if len(diags) == page_errors:
            from .structure import check_page

            check_page(cast("dict[str, Any]", root), f"{pp}.root", err)
        if check_values and len(diags) == page_errors:
            try:
                build_page(cast("dict[str, Any]", root), f"{pp}.root")
            except DesignError as e:
                diags.extend(e.diagnostics)
    windows = d.get("windows", [])
    if not isinstance(windows, list):
        err("INVALID_ARGUMENT", "$.windows", "windows must be a list")
    else:
        _check_windows(cast("list[Any]", windows), page_ids, err)
    theme = d.get("theme", {})
    if not _is_obj(theme):
        err("INVALID_ARGUMENT", "$.theme", "theme must be an object")
    else:
        _check_theme(cast("dict[str, Any]", theme), err)
    for key in ("functions", "bindings", "assets"):
        if key in d and not isinstance(d[key], list):
            err("INVALID_ARGUMENT", f"$.{key}", f"{key} must be a list")
    if isinstance(d.get("assets", []), list):
        _check_assets(d, err)
    if "state" in d and not _is_obj(d["state"]):
        err("INVALID_ARGUMENT", "$.state", "state must be an object")
    if not diags:
        from .bindings import check_bindings  # functions and bindings (spec 06)

        diags.extend(check_bindings(d, node_pages))
    if d.get("contract_digest") != contract_digest():
        diags.append(
            Diagnostic(
                "CONTRACT_DRIFT",
                "$.contract_digest",
                "the design was made against other UI contracts than this SDK's; it was "
                "validated against this SDK's (review it, then save to record the new digest)",
                severity="warning",
            )
        )
    return diags


def errors(diagnostics: list[Diagnostic]) -> list[Diagnostic]:
    return [x for x in diagnostics if x.severity == "error"]


def _check_node(
    node: Mapping[str, Any],
    path: str,
    comps: Mapping[str, Mapping[str, Any]],
    ids: dict[str, Mapping[str, Any]],
    err: Callable[..., None],
) -> None:
    if not _is_obj(node):
        err("INVALID_ARGUMENT", path, "a node must be an object")
        return
    for k in sorted(set(node) - _NODE):
        err("UNKNOWN_KEY", f"{path}.{k}", f"unknown key {k!r}")
    nid = node.get("id")
    if not isinstance(nid, str) or not _ID.fullmatch(nid):
        err("INVALID_ARGUMENT", f"{path}.id", "node id must match [A-Za-z][A-Za-z0-9_-]{0,63}")
        return
    if nid in ids:
        err("DUPLICATE", f"{path}.id", f"node id {nid!r} is used twice on this page", nid)
        return
    ids[nid] = node
    alias = node.get("alias")
    if alias is not None and (not isinstance(alias, str) or not _ID.fullmatch(alias)):
        err(
            "INVALID_ARGUMENT", f"{path}.alias", "alias must match [A-Za-z][A-Za-z0-9_-]{0,63}", nid
        )
    ctype = node.get("type")
    contract = comps.get(ctype) if isinstance(ctype, str) else None
    if contract is None:
        err(
            "UNSUPPORTED",
            f"{path}.type",
            f"unknown component {ctype!r} (see neutralino components list)",
            nid,
        )
        return
    props = node.get("props")
    if not _is_obj(props):
        err("INVALID_ARGUMENT", f"{path}.props", "props must be an object", nid)
        return
    props = cast("dict[str, Any]", props)
    known = {p["name"] for p in _objs(contract.get("props"))}
    for k in sorted(props):
        if k not in known:
            err("UNKNOWN_PROP", f"{path}.props.{k}", f"{ctype} has no prop {k!r}", nid)
        elif isinstance(props[k], str) and len(props[k].encode()) > LIMITS["string_bytes"]:
            err("LIMIT", f"{path}.props.{k}", "string longer than the limit", nid)
    children = node.get("children")
    if children is not None:
        if not isinstance(children, list):
            err("INVALID_ARGUMENT", f"{path}.children", "children must be a list", nid)
        elif children and not contract.get("children"):
            err("NOT_ALLOWED", f"{path}.children", f"{ctype} takes no children", nid)
    slots = node.get("slots")
    if slots is not None:
        if not _is_obj(slots):
            err("INVALID_ARGUMENT", f"{path}.slots", "slots must be an object", nid)
        else:
            declared = {s["name"]: s for s in _objs(contract.get("slots"))}
            for name, items in cast("dict[str, Any]", slots).items():
                spec = declared.get(name)
                if spec is None:
                    err("NOT_ALLOWED", f"{path}.slots.{name}", f"{ctype} has no slot {name!r}", nid)
                elif not isinstance(items, list):
                    err(
                        "INVALID_ARGUMENT",
                        f"{path}.slots.{name}",
                        "a slot holds a list of nodes",
                        nid,
                    )
                elif len(cast("list[Any]", items)) > 1 and not spec.get("multiple"):
                    err(
                        "NOT_ALLOWED",
                        f"{path}.slots.{name}",
                        f"slot {name!r} of {ctype} holds one node",
                        nid,
                    )


class _BuildError(Exception):
    def __init__(self, path: str, node: str, message: str) -> None:
        super().__init__(message)
        self.path, self.node, self.message = path, node, message


def build_page(root: Mapping[str, Any], path: str = "$") -> Any:
    """Construct a structurally valid page tree with the real SDK classes
    (detached, never shown) and return the root component. The SDK checks
    prop values (``update``/constructors) and composition (``add`` with the
    slot); its error becomes a ``DesignError`` naming the node."""
    try:
        return _build(root, path)
    except _BuildError as e:
        raise DesignError([Diagnostic("INVALID_VALUE", e.path, e.message, e.node)]) from None


_SDK_ERRORS = (ValidationError, TypeError, ValueError)


def _build(node: Mapping[str, Any], path: str) -> Any:
    from .. import ui

    nid = str(node["id"])
    cls = getattr(ui, str(node["type"]), None)
    if cls is None:
        raise _BuildError(f"{path}.type", nid, f"{node['type']} is not available in this SDK")
    try:
        with ui.detached():
            comp = cls(**dict(cast("Mapping[str, Any]", node.get("props") or {})))
    except _SDK_ERRORS as e:
        raise _BuildError(f"{path}.props", nid, str(e)) from None
    parts: list[tuple[str, str, list[Any]]] = [
        ("children", f"{path}.children", cast("list[Any]", node.get("children") or []))
    ]
    for slot, items in cast("dict[str, Any]", node.get("slots") or {}).items():
        parts.append((slot, f"{path}.slots.{slot}", cast("list[Any]", items)))
    for slot, at, items in parts:
        for i, child in enumerate(items):
            built = _build(child, f"{at}[{i}]")
            try:
                comp.add(built, slot=slot)
            except _SDK_ERRORS as e:
                raise _BuildError(f"{at}[{i}]", str(child["id"]), str(e)) from None
    return comp


def _check_windows(windows: list[Any], page_ids: set[str], err: Callable[..., None]) -> None:
    seen: set[str] = set()
    for i, w in enumerate(windows):
        wp = f"$.windows[{i}]"
        if not _is_obj(w):
            err("INVALID_ARGUMENT", wp, "a window must be an object")
            continue
        w = cast("dict[str, Any]", w)
        for k in sorted(set(w) - {"id", "title", "width", "height", "pages"}):
            err("UNKNOWN_KEY", f"{wp}.{k}", f"unknown key {k!r}")
        wid = w.get("id")
        if not isinstance(wid, str) or not _ID.fullmatch(wid):
            err("INVALID_ARGUMENT", f"{wp}.id", "window id must match [A-Za-z][A-Za-z0-9_-]{0,63}")
        elif wid in seen:
            err("DUPLICATE", f"{wp}.id", f"window id {wid!r} is used twice")
        else:
            seen.add(wid)
        for key, lo, hi in (("width", 200, 10000), ("height", 150, 10000)):
            v = w.get(key)
            if v is not None and (
                not isinstance(v, int) or isinstance(v, bool) or not lo <= v <= hi
            ):
                err("INVALID_ARGUMENT", f"{wp}.{key}", f"{key} must be an integer {lo}-{hi}")
        pages = w.get("pages", [])
        if not isinstance(pages, list) or not all(
            isinstance(p, str) for p in cast("list[Any]", pages)
        ):
            err("INVALID_ARGUMENT", f"{wp}.pages", "pages must be a list of page ids")
            continue
        for p in cast("list[str]", pages):
            if p not in page_ids:
                err("NOT_FOUND", f"{wp}.pages", f"window {wid!r} names unknown page {p!r}")


def _check_theme(theme: dict[str, Any], err: Callable[..., None]) -> None:
    for k in sorted(set(theme) - _THEME):
        err("UNKNOWN_KEY", f"$.theme.{k}", f"unknown theme key {k!r}")
    cs = theme.get("color_scheme")
    if cs is not None and cs not in ("light", "dark", "auto"):
        err("INVALID_ARGUMENT", "$.theme.color_scheme", "color_scheme is light, dark or auto")
    for k in ("primary_color", "font_family", "radius"):
        if k in theme and not isinstance(theme[k], str):
            err("INVALID_ARGUMENT", f"$.theme.{k}", f"{k} must be a string")
    known = {k: v for k, v in theme.items() if k in _THEME}
    if cs == "auto":
        known["color_scheme"] = "system"  # the design's "auto" is the SDK's "system"
    from ..ui._theme import normalize_theme  # the SDK checks the values (one validator)

    try:
        normalize_theme(known, partial=True)
    except ValidationError as e:
        err("INVALID_VALUE", "$.theme", str(e))


ASSET_KINDS = ("image", "icon", "font", "file")
ASSET_PREFIX = "asset:"
_ASSET_KEYS = {"id", "path", "kind"}
_ASSET_PATH = re.compile(r"[A-Za-z0-9_. -]+(?:/[A-Za-z0-9_. -]+)*")
_ASSET_SUFFIX = re.compile(r"\.[A-Za-z0-9]{1,10}")


def asset_name(asset: Mapping[str, Any]) -> str:
    """The name an asset is shipped under (``app.add_asset(path, name)``):
    its id plus the file's suffix, so the page URL is
    ``custom/files/<name>``."""
    suffix = re.search(r"\.[^./]*$", str(asset["path"]))
    ext = suffix.group(0) if suffix and _ASSET_SUFFIX.fullmatch(suffix.group(0)) else ""
    return f"{asset['id']}{ext}"


def asset_refs(node: Mapping[str, Any]) -> Iterator[tuple[str, str, str]]:
    """(node id, prop, asset id) of every ``"asset:<id>"`` prop value in a subtree."""
    for n, _, _ in walk(node):
        props = n.get("props") if isinstance(n, dict) else None
        if isinstance(props, dict):
            for k, v in cast("dict[str, Any]", props).items():
                if isinstance(v, str) and v.startswith(ASSET_PREFIX):
                    yield str(n.get("id")), str(k), v[len(ASSET_PREFIX) :]


def _check_assets(d: dict[str, Any], err: Callable[..., None]) -> None:
    seen: set[str] = set()
    for i, a in enumerate(cast("list[Any]", d.get("assets") or [])):
        ap = f"$.assets[{i}]"
        if not _is_obj(a):
            err("INVALID_ARGUMENT", ap, "an asset must be an object")
            continue
        a = cast("dict[str, Any]", a)
        for k in sorted(set(a) - _ASSET_KEYS):
            err("UNKNOWN_KEY", f"{ap}.{k}", f"unknown key {k!r}")
        aid = a.get("id")
        if not isinstance(aid, str) or not _ID.fullmatch(aid):
            err("INVALID_ARGUMENT", f"{ap}.id", "asset id must match [A-Za-z][A-Za-z0-9_-]{0,63}")
        elif aid in seen:
            err("DUPLICATE", f"{ap}.id", f"asset id {aid!r} is used twice")
        else:
            seen.add(aid)
        path = a.get("path")
        if (
            not isinstance(path, str)
            or len(path) > 500
            or not _ASSET_PATH.fullmatch(path)
            or ".." in path.split("/")
        ):
            err(
                "INVALID_ARGUMENT",
                f"{ap}.path",
                "path must be relative to the package, with / separators and no '..'",
            )
        if a.get("kind") not in ASSET_KINDS:
            err("INVALID_ARGUMENT", f"{ap}.kind", f"kind is one of {', '.join(ASSET_KINDS)}")
    for pi, page in enumerate(_objs(d.get("pages"))):
        for nid, prop, ref in asset_refs(cast("dict[str, Any]", page.get("root") or {})):
            if ref not in seen:
                err(
                    "NOT_FOUND",
                    f"$.pages[{pi}]",
                    f"prop {prop!r} names asset {ref!r}, which the design does not list",
                    nid,
                )


def check_asset_files(doc: Mapping[str, Any], package_dir: Path) -> list[Diagnostic]:
    """The design's asset files on disk, by ``ui._assets.check_app_path``
    rules (relative to the package, inside it, existing) and no symlink on
    the way: what ``app.add_asset`` will accept at run time."""
    from ..ui._assets import check_app_path

    out: list[Diagnostic] = []
    for i, a in enumerate(_objs(doc.get("assets"))):
        at = f"$.assets[{i}].path"
        rel = str(a.get("path", ""))
        try:
            real = check_app_path(rel, [package_dir], "asset")
            p = package_dir
            for part in rel.split("/"):
                p = p / part
                if p.is_symlink():
                    raise ValidationError(f"asset {rel!r}: {part!r} is a symbolic link")
            if not real.is_file():
                raise ValidationError(f"asset {rel!r} is not a regular file")
        except ValidationError as e:
            out.append(Diagnostic("INVALID_VALUE", at, str(e)))
    return out


# ------------------------------------------------------------------ commands
Command = Mapping[str, Any]


@dataclass
class _Doc:
    """A mutable working copy with page and node lookups."""

    data: dict[str, Any]
    touched: set[str] = field(default_factory=set[str])
    id_maps: list[dict[str, str]] = field(default_factory=list[dict[str, str]])
    assets_changed: bool = False

    def page(self, pid: Any, at: str) -> dict[str, Any]:
        for p in self.data["pages"]:
            if p["id"] == pid:
                return p
        raise DesignError([Diagnostic("NOT_FOUND", at, f"no page {pid!r}")], "NOT_FOUND")

    def find(
        self, page: dict[str, Any], nid: Any, at: str
    ) -> tuple[dict[str, Any], dict[str, Any] | None, str, int]:
        """(node, parent, slot, index); slot is "children" or a slot name."""
        root = cast("dict[str, Any]", page["root"])
        if root["id"] == nid:
            return root, None, "", 0
        stack = [root]
        while stack:
            n = stack.pop()
            for i, c in enumerate(_objs(n.get("children"))):
                if c["id"] == nid:
                    return c, n, "children", i
                stack.append(c)
            slots = cast("dict[str, Any]", n.get("slots") or {})
            for slot, items in slots.items():
                for i, c in enumerate(_objs(items)):
                    if c["id"] == nid:
                        return c, n, slot, i
                    stack.append(c)
        raise DesignError(
            [Diagnostic("NOT_FOUND", at, f"no node {nid!r} on page {page['id']!r}", str(nid))],
            "NOT_FOUND",
        )


def _container(parent: dict[str, Any], slot: str) -> list[dict[str, Any]]:
    if slot == "children":
        return parent.setdefault("children", [])
    return parent.setdefault("slots", {}).setdefault(slot, [])


def _prune(parent: dict[str, Any]) -> None:
    if parent.get("children") == []:
        del parent["children"]
    slots = parent.get("slots")
    if slots is not None:
        for k in [k for k, v in slots.items() if v == []]:
            del slots[k]
        if not slots:
            del parent["slots"]


def _ids(node: Mapping[str, Any]) -> set[str]:
    return {str(n["id"]) for n, _, _ in walk(node)}


def _require(cmd: Command, at: str, *keys: str) -> None:
    missing = [k for k in keys if k not in cmd]
    if missing:
        raise DesignError(
            [Diagnostic("MISSING", f"{at}.{missing[0]}", f"{cmd.get('op')} needs {missing[0]!r}")]
        )


def _index(value: Any, size: int, at: str) -> int:
    if not isinstance(value, int) or isinstance(value, bool) or not 0 <= value <= size:
        raise DesignError(
            [Diagnostic("INVALID_ARGUMENT", f"{at}.index", f"index must be 0-{size}")]
        )
    return value


def _references(doc: dict[str, Any], page: str, ids: set[str]) -> list[str]:
    """Binding ids that refer to any of ``ids`` on ``page``."""
    hits: list[str] = []
    for b in _objs(doc.get("bindings")):
        if b.get("page") != page:
            continue
        refs: set[Any] = set()
        for part in (b.get("trigger"), b.get("result")):
            if isinstance(part, dict):
                refs.add(cast("dict[str, Any]", part).get("node"))
        args = b.get("arguments")
        if isinstance(args, dict):
            refs |= {s.get("node") for s in _objs(list(cast("dict[str, Any]", args).values()))}
        if refs & ids:
            hits.append(str(b.get("id")))
    return hits


def remap_ids(node: dict[str, Any], taken: set[str]) -> dict[str, str]:
    """Give every node of a pasted/duplicated subtree a fresh id not in
    ``taken``; returns old -> new."""
    mapping: dict[str, str] = {}
    for n, _, _ in walk(node):
        old = str(n["id"])
        base = re.sub(r"(_\d+)$", "", old)[:56] or "node"
        i = 2
        new = f"{base}_{i}"
        while new in taken or new in mapping.values():
            i += 1
            new = f"{base}_{i}"
        mapping[old] = new
        cast("dict[str, Any]", n)["id"] = new
    return mapping


def _op_insert(d: _Doc, cmd: Command, at: str) -> None:
    _require(cmd, at, "page", "parent", "slot", "index", "node")
    page = d.page(cmd["page"], f"{at}.page")
    parent, *_ = d.find(page, cmd["parent"], f"{at}.parent")
    node = copy.deepcopy(dict(cmd["node"])) if _is_obj(cmd["node"]) else None
    if node is None:
        raise DesignError([Diagnostic("INVALID_ARGUMENT", f"{at}.node", "node must be an object")])
    new_ids: set[str] = _ids(node) if "id" in node else set()
    clash = sorted(new_ids & _ids(page["root"]))
    if clash:
        raise DesignError(
            [
                Diagnostic(
                    "DUPLICATE",
                    f"{at}.node",
                    f"node id {clash[0]!r} is already used on this page",
                    clash[0],
                )
            ],
            "CONFLICT",
        )
    items = _container(parent, str(cmd["slot"]))
    items.insert(_index(cmd["index"], len(items), at), node)


def _op_move(d: _Doc, cmd: Command, at: str) -> None:
    _require(cmd, at, "page", "node", "parent", "slot", "index")
    page = d.page(cmd["page"], f"{at}.page")
    node, old_parent, old_slot, old_index = d.find(page, cmd["node"], f"{at}.node")
    if old_parent is None:
        raise DesignError(
            [
                Diagnostic(
                    "NOT_ALLOWED", f"{at}.node", "the page root cannot be moved", str(cmd["node"])
                )
            ]
        )
    if cmd["parent"] in _ids(node):
        raise DesignError(
            [
                Diagnostic(
                    "NOT_ALLOWED",
                    f"{at}.parent",
                    "a node cannot move into itself or its descendants",
                    str(cmd["node"]),
                )
            ]
        )
    new_parent, *_ = d.find(page, cmd["parent"], f"{at}.parent")
    _container(old_parent, old_slot).pop(old_index)
    items = _container(new_parent, str(cmd["slot"]))
    items.insert(_index(cmd["index"], len(items), at), node)
    _prune(old_parent)


def _op_update_props(d: _Doc, cmd: Command, at: str) -> None:
    _require(cmd, at, "page", "node", "props")
    page = d.page(cmd["page"], f"{at}.page")
    node, *_ = d.find(page, cmd["node"], f"{at}.node")
    if not _is_obj(cmd["props"]):
        raise DesignError(
            [Diagnostic("INVALID_ARGUMENT", f"{at}.props", "props must be an object")]
        )
    node["props"].update(copy.deepcopy(dict(cmd["props"])))


def _op_unset_props(d: _Doc, cmd: Command, at: str) -> None:
    _require(cmd, at, "page", "node", "properties")
    page = d.page(cmd["page"], f"{at}.page")
    node, *_ = d.find(page, cmd["node"], f"{at}.node")
    for k in cmd["properties"]:
        node["props"].pop(k, None)


def _op_set_alias(d: _Doc, cmd: Command, at: str) -> None:
    _require(cmd, at, "page", "node")
    page = d.page(cmd["page"], f"{at}.page")
    node, *_ = d.find(page, cmd["node"], f"{at}.node")
    if cmd.get("alias") is None:
        node.pop("alias", None)
    else:
        node["alias"] = cmd["alias"]


def _op_remove(d: _Doc, cmd: Command, at: str) -> None:
    _require(cmd, at, "page", "node")
    page = d.page(cmd["page"], f"{at}.page")
    node, parent, slot, index = d.find(page, cmd["node"], f"{at}.node")
    if parent is None:
        raise DesignError(
            [
                Diagnostic(
                    "NOT_ALLOWED",
                    f"{at}.node",
                    "the page root cannot be removed (remove the page)",
                    str(cmd["node"]),
                )
            ]
        )
    refs = _references(d.data, page["id"], _ids(node))
    if refs and not cmd.get("remove_references"):
        raise DesignError(
            [
                Diagnostic(
                    "REFERENCED",
                    f"{at}.node",
                    f"bindings {', '.join(refs)} refer to this subtree; "
                    "remove them or pass remove_references",
                    str(cmd["node"]),
                )
            ],
            "CONFLICT",
        )
    d.data["bindings"] = [b for b in _objs(d.data.get("bindings")) if b.get("id") not in refs]
    _container(parent, slot).pop(index)
    _prune(parent)


def _op_duplicate(d: _Doc, cmd: Command, at: str) -> None:
    _require(cmd, at, "page", "node")
    page = d.page(cmd["page"], f"{at}.page")
    node, parent, slot, index = d.find(page, cmd["node"], f"{at}.node")
    if parent is None:
        raise DesignError(
            [
                Diagnostic(
                    "NOT_ALLOWED",
                    f"{at}.node",
                    "the page root cannot be duplicated",
                    str(cmd["node"]),
                )
            ]
        )
    clone = copy.deepcopy(node)
    mapping = remap_ids(clone, _ids(page["root"]))
    _container(parent, slot).insert(index + 1, clone)
    _copy_bindings(d, str(page["id"]), mapping)
    d.id_maps.append(mapping)


def _copy_bindings(d: _Doc, page: str, mapping: dict[str, str]) -> None:
    """Copy the bindings triggered inside a copied subtree (``mapping``: old
    node id -> new) so they follow the copies: node references inside the
    subtree point to the copies, references outside it stay."""
    bindings = _objs(d.data.get("bindings"))
    taken = {str(b.get("id")) for b in bindings}
    copies: list[dict[str, Any]] = []
    for b in bindings:
        trigger = b.get("trigger")
        if b.get("page") != page or not _is_obj(trigger):
            continue
        if cast("dict[str, Any]", trigger).get("node") not in mapping:
            continue
        new = copy.deepcopy(b)
        for part in (new.get("trigger"), new.get("result")):
            if isinstance(part, dict):
                ref = cast("dict[str, Any]", part)
                old = str(ref.get("node"))
                ref["node"] = mapping.get(old, ref.get("node"))
        args = new.get("arguments")
        for src in _objs(list(cast("dict[str, Any]", args).values()) if _is_obj(args) else []):
            if "node" in src:
                src["node"] = mapping.get(src["node"], src["node"])
        base = re.sub(r"(_\d+)$", "", str(b.get("id")))[:56] or "binding"
        i = 2
        while f"{base}_{i}" in taken:
            i += 1
        new["id"] = f"{base}_{i}"
        taken.add(new["id"])
        copies.append(new)
    if copies:
        d.data["bindings"] = [*bindings, *copies]


def _op_paste(d: _Doc, cmd: Command, at: str) -> None:
    _require(cmd, at, "page", "parent", "slot", "index", "nodes")
    page = d.page(cmd["page"], f"{at}.page")
    parent, *_ = d.find(page, cmd["parent"], f"{at}.parent")
    nodes = cmd["nodes"]
    if not isinstance(nodes, list) or not nodes or not all(map(_is_obj, cast("list[Any]", nodes))):
        raise DesignError(
            [Diagnostic("INVALID_ARGUMENT", f"{at}.nodes", "nodes must be a non-empty node list")]
        )
    items = _container(parent, str(cmd["slot"]))
    index = _index(cmd["index"], len(items), at)
    taken = _ids(page["root"])
    mapping: dict[str, str] = {}
    copies: list[dict[str, Any]] = []
    for i, raw in enumerate(cast("list[dict[str, Any]]", nodes)):
        node = copy.deepcopy(dict(raw))
        for n, p, _ in walk(node, f"{at}.nodes[{i}]"):
            if not _is_obj(n) or not isinstance(n.get("id"), str):
                raise DesignError([Diagnostic("INVALID_ARGUMENT", f"{p}.id", "a node needs an id")])
        part = remap_ids(node, taken | set(mapping.values()))
        if set(part) & set(mapping):
            raise DesignError(
                [Diagnostic("DUPLICATE", f"{at}.nodes[{i}]", "a node id is used twice in nodes")]
            )
        mapping.update(part)
        copies.append(node)
    items[index:index] = copies
    _copy_bindings(d, str(page["id"]), mapping)
    d.id_maps.append(mapping)


def _op_set_asset(d: _Doc, cmd: Command, at: str) -> None:
    _require(cmd, at, "asset")
    a = copy.deepcopy(dict(cmd["asset"])) if _is_obj(cmd["asset"]) else None
    if a is None:
        raise DesignError(
            [Diagnostic("INVALID_ARGUMENT", f"{at}.asset", "asset must be an object")]
        )
    rest = [x for x in d.data.setdefault("assets", []) if x.get("id") != a.get("id")]
    d.data["assets"] = [*rest, a]
    d.assets_changed = True


def _op_remove_asset(d: _Doc, cmd: Command, at: str) -> None:
    _require(cmd, at, "id")
    assets = _objs(d.data.get("assets"))
    if not any(a.get("id") == cmd["id"] for a in assets):
        raise DesignError(
            [Diagnostic("NOT_FOUND", f"{at}.id", f"no asset {cmd['id']!r}")], "NOT_FOUND"
        )
    users = [
        f"{p['id']}/{nid}.{prop}"
        for p in _objs(d.data.get("pages"))
        for nid, prop, ref in asset_refs(cast("dict[str, Any]", p["root"]))
        if ref == cmd["id"]
    ]
    if users:
        raise DesignError(
            [
                Diagnostic(
                    "REFERENCED",
                    f"{at}.id",
                    f"asset {cmd['id']!r} is used by {', '.join(users)}; change those props first",
                )
            ],
            "CONFLICT",
        )
    d.data["assets"] = [a for a in assets if a.get("id") != cmd["id"]]


def _op_add_page(d: _Doc, cmd: Command, at: str) -> None:
    _require(cmd, at, "page")
    page = copy.deepcopy(dict(cmd["page"])) if _is_obj(cmd["page"]) else None
    if page is None:
        raise DesignError([Diagnostic("INVALID_ARGUMENT", f"{at}.page", "page must be an object")])
    d.data["pages"].append(page)
    window = cmd.get("window", "main")
    for w in _objs(d.data.get("windows")):
        if w.get("id") == window:
            w.setdefault("pages", []).append(page.get("id"))


def _op_update_page(d: _Doc, cmd: Command, at: str) -> None:
    _require(cmd, at, "page")
    page = d.page(cmd["page"], f"{at}.page")
    for k in ("title", "route"):
        if k in cmd:
            page[k] = cmd[k]


def _op_remove_page(d: _Doc, cmd: Command, at: str) -> None:
    _require(cmd, at, "page")
    page = d.page(cmd["page"], f"{at}.page")
    if len(d.data["pages"]) == 1:
        raise DesignError(
            [Diagnostic("NOT_ALLOWED", f"{at}.page", "a design keeps at least one page")]
        )
    refs = [b.get("id") for b in _objs(d.data.get("bindings")) if b.get("page") == page["id"]]
    if refs and not cmd.get("remove_references"):
        raise DesignError(
            [
                Diagnostic(
                    "REFERENCED",
                    f"{at}.page",
                    f"bindings {', '.join(map(str, refs))} belong to this page",
                    None,
                )
            ],
            "CONFLICT",
        )
    d.data["bindings"] = [b for b in _objs(d.data.get("bindings")) if b.get("page") != page["id"]]
    d.data["pages"].remove(page)
    for w in _objs(d.data.get("windows")):
        w["pages"] = [p for p in w.get("pages", []) if p != page["id"]]


def _op_set_binding(d: _Doc, cmd: Command, at: str) -> None:
    _require(cmd, at, "binding")
    b = copy.deepcopy(dict(cmd["binding"])) if _is_obj(cmd["binding"]) else None
    if b is None:
        raise DesignError(
            [Diagnostic("INVALID_ARGUMENT", f"{at}.binding", "binding must be an object")]
        )
    rest = [x for x in d.data.setdefault("bindings", []) if x.get("id") != b.get("id")]
    d.data["bindings"] = [*rest, b]


def _op_remove_binding(d: _Doc, cmd: Command, at: str) -> None:
    _require(cmd, at, "id")
    before = len(_objs(d.data.get("bindings")))
    d.data["bindings"] = [b for b in _objs(d.data.get("bindings")) if b.get("id") != cmd["id"]]
    if len(d.data["bindings"]) == before:
        raise DesignError(
            [Diagnostic("NOT_FOUND", f"{at}.id", f"no binding {cmd['id']!r}")], "NOT_FOUND"
        )


def _op_set_function(d: _Doc, cmd: Command, at: str) -> None:
    _require(cmd, at, "function")
    f = copy.deepcopy(dict(cmd["function"])) if _is_obj(cmd["function"]) else None
    if f is None:
        raise DesignError(
            [Diagnostic("INVALID_ARGUMENT", f"{at}.function", "function must be an object")]
        )
    rest = [x for x in d.data.setdefault("functions", []) if x.get("id") != f.get("id")]
    d.data["functions"] = [*rest, f]


def _op_remove_function(d: _Doc, cmd: Command, at: str) -> None:
    _require(cmd, at, "id")
    used = [b.get("id") for b in _objs(d.data.get("bindings")) if b.get("function") == cmd["id"]]
    if used and not cmd.get("remove_references"):
        raise DesignError(
            [
                Diagnostic(
                    "REFERENCED",
                    f"{at}.id",
                    f"bindings {', '.join(map(str, used))} call this function",
                )
            ],
            "CONFLICT",
        )
    d.data["bindings"] = [
        b for b in _objs(d.data.get("bindings")) if b.get("function") != cmd["id"]
    ]
    d.data["functions"] = [f for f in _objs(d.data.get("functions")) if f.get("id") != cmd["id"]]


def _op_set_theme(d: _Doc, cmd: Command, at: str) -> None:
    _require(cmd, at, "theme")
    if not _is_obj(cmd["theme"]):
        raise DesignError(
            [Diagnostic("INVALID_ARGUMENT", f"{at}.theme", "theme must be an object")]
        )
    d.data["theme"] = copy.deepcopy(dict(cmd["theme"]))


def _op_set_state(d: _Doc, cmd: Command, at: str) -> None:
    _require(cmd, at, "name")
    state = d.data.setdefault("state", {})
    if cmd.get("remove"):
        state.pop(cmd["name"], None)
    else:
        _require(cmd, at, "value")
        state[cmd["name"]] = copy.deepcopy(cmd["value"])


def _op_set_window(d: _Doc, cmd: Command, at: str) -> None:
    _require(cmd, at, "window")
    w = copy.deepcopy(dict(cmd["window"])) if _is_obj(cmd["window"]) else None
    if w is None:
        raise DesignError(
            [Diagnostic("INVALID_ARGUMENT", f"{at}.window", "window must be an object")]
        )
    rest = [x for x in d.data.setdefault("windows", []) if x.get("id") != w.get("id")]
    d.data["windows"] = [*rest, w]


def _op_remove_window(d: _Doc, cmd: Command, at: str) -> None:
    _require(cmd, at, "id")
    if cmd["id"] == "main":
        raise DesignError(
            [Diagnostic("NOT_ALLOWED", f"{at}.id", "the main window cannot be removed")]
        )
    d.data["windows"] = [w for w in _objs(d.data.get("windows")) if w.get("id") != cmd["id"]]


OPS: dict[str, Callable[[_Doc, Command, str], None]] = {
    "insert_node": _op_insert,
    "move_node": _op_move,
    "update_props": _op_update_props,
    "unset_props": _op_unset_props,
    "set_alias": _op_set_alias,
    "remove_node": _op_remove,
    "duplicate_node": _op_duplicate,
    "add_page": _op_add_page,
    "update_page": _op_update_page,
    "remove_page": _op_remove_page,
    "set_binding": _op_set_binding,
    "remove_binding": _op_remove_binding,
    "set_function": _op_set_function,
    "remove_function": _op_remove_function,
    "set_theme": _op_set_theme,
    "set_state": _op_set_state,
    "set_window": _op_set_window,
    "remove_window": _op_remove_window,
    "paste_nodes": _op_paste,
    "set_asset": _op_set_asset,
    "remove_asset": _op_remove_asset,
}
# The keys each command may carry (besides "op"); anything else is an error.
OP_KEYS: dict[str, frozenset[str]] = {
    "insert_node": frozenset({"page", "parent", "slot", "index", "node"}),
    "move_node": frozenset({"page", "node", "parent", "slot", "index"}),
    "update_props": frozenset({"page", "node", "props"}),
    "unset_props": frozenset({"page", "node", "properties"}),
    "set_alias": frozenset({"page", "node", "alias"}),
    "remove_node": frozenset({"page", "node", "remove_references"}),
    "duplicate_node": frozenset({"page", "node"}),
    "add_page": frozenset({"page", "window"}),
    "update_page": frozenset({"page", "title", "route"}),
    "remove_page": frozenset({"page", "remove_references"}),
    "set_binding": frozenset({"binding"}),
    "remove_binding": frozenset({"id"}),
    "set_function": frozenset({"function"}),
    "remove_function": frozenset({"id", "remove_references"}),
    "set_theme": frozenset({"theme"}),
    "set_state": frozenset({"name", "value", "remove"}),
    "set_window": frozenset({"window"}),
    "remove_window": frozenset({"id"}),
    "paste_nodes": frozenset({"page", "parent", "slot", "index", "nodes"}),
    "set_asset": frozenset({"asset"}),
    "remove_asset": frozenset({"id"}),
}


def apply_commands(
    doc: Mapping[str, Any],
    commands: Any,
    *,
    asset_root: Path | None = None,
    report: list[dict[str, Any]] | None = None,
) -> dict[str, Any]:
    """The document after ``commands`` (all or nothing), validated. The input
    is not modified; ``revision`` is left to the caller.

    ``asset_root`` (the package directory): when the commands set an asset,
    the asset files are checked on disk too (:func:`check_asset_files`).
    ``report`` receives ``{"command": i, "ids": {old: new}}`` for every
    command that copied nodes (paste_nodes, duplicate_node)."""
    if not isinstance(commands, list) or not commands:
        raise DesignError(
            [Diagnostic("INVALID_ARGUMENT", "$.commands", "commands must be a non-empty list")]
        )
    commands = cast("list[Command]", commands)
    if len(commands) > LIMITS["commands"]:
        raise DesignError(
            [Diagnostic("LIMIT", "$.commands", f"more than {LIMITS['commands']} commands")]
        )
    work = _Doc(copy.deepcopy(dict(doc)))
    ids: list[dict[str, Any]] = []
    for i, cmd in enumerate(commands):
        at = f"$.commands[{i}]"
        if not _is_obj(cmd):
            raise DesignError([Diagnostic("INVALID_ARGUMENT", at, "a command must be an object")])
        op = OPS.get(str(cmd.get("op")))
        if op is None:
            raise DesignError(
                [
                    Diagnostic(
                        "UNSUPPORTED",
                        f"{at}.op",
                        f"unknown op {cmd.get('op')!r}; known: {', '.join(sorted(OPS))}",
                    )
                ]
            )
        extra = sorted(set(cmd) - {"op"} - OP_KEYS[str(cmd["op"])])
        if extra:
            raise DesignError(
                [
                    Diagnostic(
                        "UNKNOWN_KEY", f"{at}.{extra[0]}", f"{cmd['op']} has no key {extra[0]!r}"
                    )
                ]
            )
        try:
            op(work, cmd, at)
        except (KeyError, TypeError, AttributeError) as e:  # malformed shapes inside a command
            raise DesignError(
                [Diagnostic("INVALID_ARGUMENT", at, f"malformed command: {e}")]
            ) from None
        if report is not None and len(work.id_maps) > len(ids):
            ids.extend({"command": i, "ids": m} for m in work.id_maps[len(ids) :])
    problems = errors(validate_design(work.data))
    if not problems and asset_root is not None and work.assets_changed:
        problems = check_asset_files(work.data, asset_root)
    if problems:
        raise DesignError(problems)
    if report is not None:
        report.extend(ids)
    return work.data
