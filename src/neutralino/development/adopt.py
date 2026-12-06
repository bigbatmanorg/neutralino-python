"""Source adoption: read the static UI code of a project into a design
document (F04, spec 04 "Migrations and ownership").

Only ``ast.parse`` and ``ast.literal_eval`` on syntax nodes: project code is
never imported, compiled to code or run. Accepted, inside a page:

* literal ``ui.<Type>(...)`` calls (positional args the contract names,
  keyword props, slot keywords holding ``ui`` calls), as statements or
  assigned to a name (the name becomes the node id);
* ``with ui.<Container>(...) [as name]:`` blocks and ``with ui.detached():``;
* ``parent.add(child)`` and ``parent.add(child, slot="...")``;
* a final ``return name``, docstrings and ``pass``.

Pages: functions decorated ``@<app>.page("/route")``, module-level
``with <app>.page("/route"):`` blocks, and modules with ``ROUTE = "/route"``
(``TITLE = "..."``) and ``def build()`` (the emitter's form). Every other
construct (loops, comprehensions, conditionals, non-literal arguments,
unknown keywords, callbacks, nested functions) gives a diagnostic with file
and line and leaves that page code-managed: a page is adopted only when every
node in it is accepted and the result validates. Nothing is silently dropped.
"""

from __future__ import annotations

import ast
import copy
import re
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, cast

from ..errors import ValidationError

__all__ = ["MAX_FILES", "MAX_FILE_BYTES", "adopt", "read_sources"]

MAX_FILE_BYTES = 1024 * 1024
MAX_FILES = 500
_ID = re.compile(r"[A-Za-z][A-Za-z0-9_-]{0,63}")
_DETACHED = object()


@dataclass
class _Node:
    type: str
    props: dict[str, Any]
    line: int
    id: str = ""
    children: list[_Node] = field(default_factory=list["_Node"])
    slots: dict[str, list[_Node]] = field(default_factory=dict[str, list["_Node"]])
    parent: _Node | None = None
    slot: str = "children"

    def as_design(self) -> dict[str, Any]:
        out: dict[str, Any] = {"id": self.id, "type": self.type, "props": self.props}
        if self.children:
            out["children"] = [c.as_design() for c in self.children]
        slots = {k: [c.as_design() for c in v] for k, v in self.slots.items() if v}
        if slots:
            out["slots"] = slots
        return out


@dataclass
class _Page:
    route: str
    title: str
    file: str
    line: int
    id: str
    body: list[ast.stmt]
    diagnostics: list[dict[str, Any]] = field(default_factory=list[dict[str, Any]])
    root: dict[str, Any] | None = None


class _Unsupported(Exception):
    def __init__(self, node: ast.AST, code: str, message: str) -> None:
        super().__init__(message)
        self.line, self.code, self.message = getattr(node, "lineno", 0), code, message


def _what(stmt: ast.AST) -> str:
    kinds = {
        ast.For: "a loop",
        ast.AsyncFor: "a loop",
        ast.While: "a loop",
        ast.If: "a conditional",
        ast.Try: "a try block",
        ast.Match: "a match statement",
        ast.FunctionDef: "a nested function (a callback?)",
        ast.AsyncFunctionDef: "a nested function (a callback?)",
        ast.ClassDef: "a class",
        ast.Lambda: "a lambda (a callback?)",
        ast.ListComp: "a comprehension",
        ast.GeneratorExp: "a comprehension",
        ast.IfExp: "a conditional expression",
    }
    for kind, text in kinds.items():
        if isinstance(stmt, kind):
            return text
    return f"a {type(stmt).__name__} statement"


class _Reader:
    """Reads one page body with the SDK's composition rules: a component made
    inside ``with parent`` joins that parent; under ``ui.detached()`` it is
    free until ``.add``; at the top it belongs to the page."""

    def __init__(self, contracts: dict[str, dict[str, Any]]) -> None:
        self.contracts = contracts
        self.names: dict[str, _Node] = {}
        self.top: list[_Node] = []
        self.free: list[_Node] = []
        self.returned: _Node | None = None
        self.nodes: list[_Node] = []
        self.problems: list[_Unsupported] = []

    # ------------------------------------------------------------ statements
    def body(self, stmts: list[ast.stmt], ctx: list[Any]) -> None:
        """Read every statement; a refused one is recorded in ``problems``
        and the reading goes on, so every problem of a page is reported."""
        for i, stmt in enumerate(stmts):
            try:
                self._statement(stmt, i == len(stmts) - 1, ctx)
            except _Unsupported as e:
                self.problems.append(e)

    def _statement(self, stmt: ast.stmt, last: bool, ctx: list[Any]) -> None:
        if isinstance(stmt, ast.Pass):
            return
        if (
            isinstance(stmt, ast.Expr)
            and isinstance(stmt.value, ast.Constant)
            and isinstance(stmt.value.value, str)
        ):
            return  # docstring
        if isinstance(stmt, ast.Expr) and isinstance(stmt.value, ast.Call):
            if self._is_add(stmt.value):
                self._add(stmt.value)
            else:
                self._create(stmt.value, ctx, None)
            return
        if isinstance(stmt, (ast.Assign, ast.AnnAssign)):
            targets = stmt.targets if isinstance(stmt, ast.Assign) else [stmt.target]
            if (
                len(targets) != 1
                or not isinstance(targets[0], ast.Name)
                or not isinstance(stmt.value, ast.Call)
            ):
                raise _Unsupported(
                    stmt, "UNSUPPORTED", "only `name = ui.Type(...)` assignments are adopted"
                )
            self._create(stmt.value, ctx, targets[0].id)
            return
        if isinstance(stmt, ast.With):
            self._with(stmt, ctx)
            return
        if isinstance(stmt, ast.Return) and last and not ctx:
            if stmt.value is None:
                return
            if isinstance(stmt.value, ast.Name) and stmt.value.id in self.names:
                self.returned = self.names[stmt.value.id]
                return
            raise _Unsupported(stmt, "UNSUPPORTED", "return of something else than a component")
        raise _Unsupported(stmt, "UNSUPPORTED", f"{_what(stmt)} is code-managed")

    def _with(self, stmt: ast.With, ctx: list[Any]) -> None:
        if len(stmt.items) != 1 or not isinstance(stmt.items[0].context_expr, ast.Call):
            raise _Unsupported(
                stmt, "UNSUPPORTED", "a with block of something else than ui.Type(...)"
            )
        item = stmt.items[0]
        call = cast("ast.Call", item.context_expr)
        if _ui_name(call.func) == "detached" and not call.args and not call.keywords:
            if item.optional_vars is not None:
                raise _Unsupported(stmt, "UNSUPPORTED", "`with ui.detached() as ...`")
            self.body(stmt.body, [*ctx, _DETACHED])
            return
        name: str | None = None
        if item.optional_vars is not None:
            if not isinstance(item.optional_vars, ast.Name):
                raise _Unsupported(stmt, "UNSUPPORTED", "`with ... as` needs a plain name")
            name = item.optional_vars.id
        node = self._create(call, ctx, name)
        self.body(stmt.body, [*ctx, node])

    # ----------------------------------------------------------- components
    def _create(self, call: ast.Call, ctx: list[Any], name: str | None) -> _Node:
        node = self._component(call)
        if name is not None:
            self.names[name] = node
            if _ID.fullmatch(name) and name not in {n.id for n in self.nodes}:
                node.id = name
        if ctx and ctx[-1] is _DETACHED:
            self.free.append(node)
        elif ctx:
            self._attach(node, cast("_Node", ctx[-1]), "children")
        else:
            self.top.append(node)
        return node

    def _component(self, call: ast.Call) -> _Node:
        ctype = _ui_name(call.func)
        if ctype is None:
            raise _Unsupported(call, "UNSUPPORTED", "a call of something else than ui.Type(...)")
        contract = self.contracts.get(ctype)
        if contract is None:
            raise _Unsupported(call, "UNKNOWN_COMPONENT", f"ui.{ctype} is not a UI component")
        props_known = {str(p["name"]) for p in cast("list[dict[str, Any]]", contract["props"])}
        slots = {str(s["name"]) for s in cast("list[dict[str, Any]]", contract.get("slots") or [])}
        if contract.get("children"):
            slots.add("children")
        events = {
            str(e["name"]) for e in cast("list[dict[str, Any]]", contract.get("events") or [])
        }
        node = _Node(ctype, {}, call.lineno)
        self.nodes.append(node)
        positional = cast("list[str]", contract.get("positional") or [])
        if len(call.args) > len(positional):
            self.problems.append(
                _Unsupported(
                    call, "UNSUPPORTED", f"ui.{ctype} takes {len(positional)} positional args"
                )
            )
        for pname, arg in zip(positional, call.args, strict=False):
            try:
                node.props[pname] = _literal(arg, f"ui.{ctype} argument {pname!r}")
            except _Unsupported as e:
                self.problems.append(e)
        for kw in call.keywords:
            try:
                self._keyword(node, kw, props_known, slots, events)
            except _Unsupported as e:
                self.problems.append(e)
        return node

    def _keyword(
        self, node: _Node, kw: ast.keyword, props_known: set[str], slots: set[str], events: set[str]
    ) -> None:
        ctype = node.type
        if kw.arg is None:
            raise _Unsupported(kw.value, "NOT_LITERAL", "**kwargs are code-managed")
        if kw.arg in props_known:
            node.props[kw.arg] = _literal(kw.value, f"ui.{ctype}({kw.arg}=...)")
        elif kw.arg in slots:
            calls = kw.value.elts if isinstance(kw.value, (ast.List, ast.Tuple)) else [kw.value]
            for c in calls:
                if not isinstance(c, ast.Call):
                    raise _Unsupported(c, "NOT_LITERAL", f"slot {kw.arg!r} takes ui.Type(...)")
                self._attach(self._component(c), node, kw.arg)
        elif kw.arg.startswith("on_") or kw.arg in events:
            raise _Unsupported(
                kw.value, "CALLBACK", f"ui.{ctype}({kw.arg}=...): callbacks are code-managed"
            )
        else:
            raise _Unsupported(kw.value, "UNKNOWN_KEYWORD", f"ui.{ctype} has no prop {kw.arg!r}")

    def _is_add(self, call: ast.Call) -> bool:
        f = call.func
        return isinstance(f, ast.Attribute) and f.attr == "add" and isinstance(f.value, ast.Name)

    def _add(self, call: ast.Call) -> None:
        f = cast("ast.Attribute", call.func)
        parent = self.names.get(cast("ast.Name", f.value).id)
        if parent is None:
            raise _Unsupported(
                call, "UNSUPPORTED", f"{cast('ast.Name', f.value).id}.add: not a component here"
            )
        if len(call.args) != 1:
            raise _Unsupported(call, "UNSUPPORTED", "add takes one component")
        arg = call.args[0]
        slot = "children"
        for kw in call.keywords:
            if kw.arg != "slot" or not isinstance(kw.value, ast.Constant):
                raise _Unsupported(call, "UNSUPPORTED", 'add(child, slot="...") only')
            slot = str(kw.value.value)
        if isinstance(arg, ast.Name) and arg.id in self.names:
            child = self.names[arg.id]
        elif isinstance(arg, ast.Call):
            child = self._component(arg)
        else:
            raise _Unsupported(call, "NOT_LITERAL", "add needs a component name or ui.Type(...)")
        self._attach(child, parent, slot)

    def _attach(self, child: _Node, parent: _Node, slot: str) -> None:
        if child.parent is not None:
            old = (
                child.parent.children
                if child.slot == "children"
                else child.parent.slots[child.slot]
            )
            old.remove(child)
        for pool in (self.top, self.free):
            if child in pool:
                pool.remove(child)
        child.parent, child.slot = parent, slot
        (parent.children if slot == "children" else parent.slots.setdefault(slot, [])).append(child)


def _ui_name(func: ast.expr) -> str | None:
    if (
        isinstance(func, ast.Attribute)
        and isinstance(func.value, ast.Name)
        and func.value.id == "ui"
    ):
        return func.attr
    return None


def _literal(value: ast.expr, what: str) -> Any:
    try:
        return ast.literal_eval(value)  # a syntax node: evaluates literals only, runs nothing
    except (ValueError, TypeError, SyntaxError, MemoryError, RecursionError):
        raise _Unsupported(value, "NOT_LITERAL", f"{what} is not a literal value") from None


def _str_const(node: ast.expr | None) -> str | None:
    if isinstance(node, ast.Constant) and isinstance(node.value, str):
        return node.value
    return None


def _page_call(expr: ast.expr) -> str | None:
    """The route of ``<name>.page("/route")``."""
    if (
        isinstance(expr, ast.Call)
        and isinstance(expr.func, ast.Attribute)
        and expr.func.attr == "page"
        and isinstance(expr.func.value, ast.Name)
        and len(expr.args) == 1
        and not expr.keywords
    ):
        return _str_const(expr.args[0])
    return None


def _id_from(text: str, fallback: str) -> str:
    out = re.sub(r"[^A-Za-z0-9_-]+", "_", text).strip("_-")
    return out if _ID.fullmatch(out) else fallback


def _pages_of(tree: ast.Module, rel: str) -> tuple[list[_Page], dict[str, Any]]:
    """The pages of one module and its application settings (main window
    title/size and theme, from literal ``SETTINGS`` or ``ui.Application``)."""
    pages: list[_Page] = []
    settings: dict[str, Any] = {}
    consts: dict[str, Any] = {}
    build: ast.FunctionDef | None = None
    stem = rel.rsplit("/", 1)[-1].removesuffix(".py")
    for stmt in tree.body:
        if isinstance(stmt, (ast.Assign, ast.AnnAssign)):
            target = stmt.targets[0] if isinstance(stmt, ast.Assign) else stmt.target
            if isinstance(target, ast.Name) and stmt.value is not None:
                try:
                    consts[target.id] = ast.literal_eval(stmt.value)
                except (ValueError, TypeError, SyntaxError, MemoryError, RecursionError):
                    value = stmt.value
                    if isinstance(value, ast.Call) and _ui_name(value.func) == "Application":
                        settings.update(_app_kwargs(value))
        elif isinstance(stmt, ast.FunctionDef):
            for deco in stmt.decorator_list:
                route = _page_call(deco)
                if route is not None:
                    title = stmt.name.replace("_", " ").strip().capitalize() or route
                    pid = _id_from(stmt.name, "page")
                    pages.append(_Page(route, title, rel, stmt.lineno, pid, stmt.body))
            if stmt.name == "build":
                build = stmt
        elif isinstance(stmt, ast.With) and len(stmt.items) == 1:
            route = _page_call(stmt.items[0].context_expr)
            if route is not None:
                pid = _id_from(route.strip("/").replace("/", "_"), "main")
                pages.append(_Page(route, pid.capitalize(), rel, stmt.lineno, pid, stmt.body))
    route = consts.get("ROUTE")
    if build is not None and isinstance(route, str):
        title = consts.get("TITLE")
        pages.append(
            _Page(
                route,
                title if isinstance(title, str) else stem,
                rel,
                build.lineno,
                _id_from(stem, "page"),
                build.body,
            )
        )
    raw = consts.get("SETTINGS")
    if isinstance(raw, dict):
        settings.update(
            {
                k: v
                for k, v in cast("dict[str, Any]", raw).items()
                if k in ("title", "width", "height", "theme")
            }
        )
    return pages, settings


def _app_kwargs(call: ast.Call) -> dict[str, Any]:
    out: dict[str, Any] = {}
    for kw in call.keywords:
        if kw.arg in ("title", "width", "height", "theme"):
            try:
                out[kw.arg] = ast.literal_eval(kw.value)
            except (ValueError, TypeError, SyntaxError, MemoryError, RecursionError):
                continue  # not literal: the design keeps its default
    return out


def read_sources(package_dir: Path) -> tuple[dict[str, str], list[dict[str, Any]]]:
    """The Python files of a package (relative posix path -> text), without
    ``functions/``, hidden folders, caches and links; problems as diagnostics."""
    files: dict[str, str] = {}
    diags: list[dict[str, Any]] = []
    for path in sorted(package_dir.rglob("*.py")):
        rel = path.relative_to(package_dir).as_posix()
        parts = rel.split("/")
        if parts[0] == "functions" or any(p.startswith((".", "__pycache__")) for p in parts):
            continue
        if any(p.is_symlink() for p in [path, *path.parents] if p.is_relative_to(package_dir)):
            diags.append({"code": "SKIPPED", "file": rel, "line": 0, "message": "a symbolic link"})
            continue
        if len(files) >= MAX_FILES:
            diags.append(
                {"code": "LIMIT", "file": rel, "line": 0, "message": f"more than {MAX_FILES} files"}
            )
            break
        try:
            if path.stat().st_size > MAX_FILE_BYTES:
                raise ValidationError(f"larger than {MAX_FILE_BYTES} bytes")
            files[rel] = path.read_text("utf-8")
        except (OSError, UnicodeDecodeError, ValidationError) as e:
            diags.append({"code": "UNREADABLE", "file": rel, "line": 0, "message": str(e)})
    return files, diags


def adopt(project: Path, *, dry_run: bool = True) -> dict[str, Any]:
    """Adopt the static pages of the uv package project ``project``:
    ``{pages: [{route, title, file, adopted, diagnostics}], design, diagnostics}``.
    With ``dry_run`` false the design is written into the project (it must
    have no ``design/`` yet), as a new designer project around its code."""
    from .design import contracts, errors, new_design, validate_design
    from .generator import _uv_package_dir  # pyright: ignore[reportPrivateUsage]

    root = project.expanduser().resolve()
    pkg, _dist, pdiags = _uv_package_dir(root)
    if pkg is None:
        msg = pdiags[0].message if pdiags else "no pyproject.toml (a uv package project)"
        raise ValidationError(f"{root}: {msg}")
    prefix = pkg.relative_to(root).as_posix()
    files, diagnostics = read_sources(pkg)
    comps = contracts()
    pages: list[_Page] = []
    settings: dict[str, Any] = {}
    for rel, text in files.items():
        where = f"{prefix}/{rel}"
        try:
            tree = ast.parse(text, filename=where)  # syntax only: nothing is compiled or run
        except SyntaxError as e:
            diagnostics.append(
                {"code": "SYNTAX", "file": where, "line": e.lineno or 0, "message": str(e.msg)}
            )
            continue
        found, conf = _pages_of(tree, where)
        pages += found
        settings.update(conf)
    used_ids: set[str] = set()
    routes: set[str] = set()
    for page in pages:

        def diag(code: str, line: int, message: str, page: _Page = page) -> None:
            page.diagnostics.append(
                {"code": code, "file": page.file, "line": line, "message": message}
            )

        base, n = page.id, 2
        while page.id.lower() in used_ids:
            page.id, n = f"{base}_{n}", n + 1
        used_ids.add(page.id.lower())
        if page.route in routes:
            diag("DUPLICATE", page.line, f"route {page.route!r} is registered twice")
            continue
        routes.add(page.route)
        reader = _Reader(comps)
        reader.body(page.body, [])
        if reader.problems:
            for e in sorted(reader.problems, key=lambda e: e.line):
                diag(e.code, e.line, e.message)
            continue
        for node in reader.nodes:
            if not node.id:
                base_id = re.sub(r"(?<=[a-z0-9])(?=[A-Z])", "_", node.type).lower()
                cand, k = base_id, 1
                taken = {x.id for x in reader.nodes}
                while cand in taken:
                    k += 1
                    cand = f"{base_id}_{k}"
                node.id = cand
        if reader.free:
            for node in reader.free:
                diag(
                    "UNSUPPORTED", node.line, f"ui.{node.type} is made but never added to the page"
                )
            continue
        if len(reader.top) != 1 or (
            reader.returned is not None and reader.returned is not reader.top[0]
        ):
            diag(
                "NO_ROOT",
                page.line,
                f"a page needs exactly one root component (found {len(reader.top)}); "
                "wrap them in ui.Stack(...)",
            )
            continue
        page.root = reader.top[0].as_design()

    window = {k: v for k, v in settings.items() if k in ("title", "width", "height")}
    title = window.get("title")
    doc = new_design(title=title if isinstance(title, str) and title else "Main")
    doc["windows"][0].update(window)
    theme = settings.get("theme")
    if isinstance(theme, dict):
        t = dict(cast("dict[str, Any]", theme))
        if t.get("color_scheme") == "system":
            t["color_scheme"] = "auto"
        doc["theme"] = t
    adopted = [p for p in pages if p.root is not None]
    while adopted:
        doc["pages"] = [
            {"id": p.id, "route": p.route, "title": p.title, "root": copy.deepcopy(p.root)}
            for p in adopted
        ]
        doc["windows"][0]["pages"] = [p.id for p in adopted]
        problems = errors(validate_design(doc))
        if not problems:
            break
        bad: set[int] = set()
        for d in problems:
            m = re.match(r"\$\.pages\[(\d+)\]", d.path)
            if m:
                i = int(m.group(1))
                bad.add(i)
                adopted[i].diagnostics.append(
                    {
                        "code": d.code,
                        "file": adopted[i].file,
                        "line": adopted[i].line,
                        "message": f"{d.path}: {d.message}",
                    }
                )
            else:
                diagnostics.append(
                    {
                        "code": d.code,
                        "file": "design",
                        "line": 0,
                        "message": f"{d.path}: {d.message}",
                    }
                )
        if not bad:  # a problem outside the pages (window, theme): adopt no theme
            if doc.get("theme"):
                doc["theme"] = {}
                continue
            adopted = []
            break
        for i in sorted(bad, reverse=True):
            adopted[i].root = None
            del adopted[i]
    result: dict[str, Any] = {
        "pages": [
            {
                "route": p.route,
                "title": p.title,
                "file": p.file,
                "adopted": p.root is not None,
                "diagnostics": p.diagnostics,
            }
            for p in pages
        ],
        "design": doc if adopted else None,
        "diagnostics": diagnostics,
    }
    if not dry_run:
        result["written"] = _write(root, doc if adopted else None)
    return result


def _write(root: Path, doc: dict[str, Any] | None) -> list[str]:
    from .design_project import DesignProject, is_design_project
    from .project import ProjectError

    if doc is None:
        raise ValidationError("no page could be adopted; nothing was written")
    if is_design_project(root) or (root / "design").exists():
        raise ProjectError("CONFLICT", f"{root} already has design/; nothing was written")
    dp = DesignProject(root)
    for name in dp.generated_paths(doc):
        if (root / name).exists():
            raise ProjectError(
                "CONFLICT",
                f"{name} exists and would be replaced by the generated code; nothing was written",
            )
    return list(dp.create(doc).get("written", []))
